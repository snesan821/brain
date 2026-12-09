//! BM25 document-ordered traversal over memory-mapped posting lists.
//!
//! Per-block upper bounds follow Ding and Suel (SIGIR 2011). The cursor
//! ordering, bound values and threshold update schedule are part of the
//! floating-point ranking contract with existing keyword snapshots.

use std::{
    cmp::Ordering,
    io::{self, BufWriter, Seek, Write},
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, ensure};
use tantivy::{
    DocAddress, Searcher, SegmentReader, TERMINATED,
    directory::{Directory, MmapDirectory, OwnedBytes},
    index::SegmentId,
    query::{Bm25StatisticsProvider, Bm25Weight},
    schema::{Field, IndexRecordOption},
};

use super::MAX_QUERY_TOKENS;

const MAGIC: &[u8; 8] = b"BRNWAND\x01";
const HEADER: usize = 32;
const TERM: usize = 32;
const BOUND: usize = 8;
const BLOCK_LEN: usize = 128;
const BUFFER_DOCS: usize = 4096;

pub(super) type Hit = (f32, DocAddress);
type Passage = (f32, u32);

pub(super) fn name(segment: SegmentId) -> PathBuf {
    PathBuf::from(format!("{}.scored-v1", segment.uuid_string()))
}

fn hash(term: &[u8]) -> u64 {
    term.iter().fold(0xcbf29ce484222325, |hash, byte| {
        (hash ^ u64::from(*byte)).wrapping_mul(0x100000001b3)
    })
}

fn word(bytes: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap())
}

fn wide(bytes: &[u8], offset: usize) -> u64 {
    u64::from_le_bytes(bytes[offset..offset + 8].try_into().unwrap())
}

fn put(out: &mut impl Write, value: u32) -> io::Result<()> {
    out.write_all(&value.to_le_bytes())
}

struct Entry {
    hash: u64,
    fields: [u32; 6],
}

pub(super) fn build(directory: &Path, searcher: &Searcher, field: Field) -> Result<()> {
    let segments = searcher.segment_readers();
    let inverted = segments
        .iter()
        .map(|reader| reader.inverted_index(field))
        .collect::<tantivy::Result<Vec<_>>>()?;
    let corpus_docs = searcher.total_num_docs()?;
    let average = searcher.total_num_tokens(field)? as f32 / corpus_docs as f32;
    for (segment, reader) in segments.iter().enumerate() {
        ensure!(
            reader.num_deleted_docs() == 0,
            "scored postings require an immutable live segment"
        );
        let index = &inverted[segment];
        let norms = reader.get_fieldnorms_reader(field)?;
        let mut terms = index.terms().stream()?;
        let mut entries = Vec::new();
        let mut keys = Vec::new();
        let mut doc_ids = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut scores = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut bounds = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut posting_count = 0u32;
        let mut bound_count = 0u32;

        while terms.advance() {
            let term = terms.key();
            let info = terms.value();
            let mut global_df = u64::from(info.doc_freq);
            for (other, index) in inverted.iter().enumerate() {
                if other != segment
                    && let Some(info) = index.terms().get(term)?
                {
                    global_df += u64::from(info.doc_freq);
                }
            }
            let weight = Bm25Weight::for_one_term_without_explain(global_df, corpus_docs, average);
            let global_max = weight.max_score();
            let mut postings =
                index.read_block_postings_from_terminfo(info, IndexRecordOption::WithFreqs)?;
            let first_bound = bound_count;
            let first_posting = posting_count;
            loop {
                let len = postings.block_len();
                let max = postings.block_max_score(&norms, &weight);
                let last = if len == BLOCK_LEN {
                    postings.doc(len - 1)
                } else {
                    TERMINATED
                };
                put(&mut bounds, last)?;
                put(&mut bounds, max.to_bits())?;
                bound_count = bound_count
                    .checked_add(1)
                    .context("too many scored blocks")?;
                for i in 0..len {
                    let doc = postings.doc(i);
                    put(&mut doc_ids, doc)?;
                    put(
                        &mut scores,
                        weight
                            .score(norms.fieldnorm_id(doc), postings.freq(i))
                            .to_bits(),
                    )?;
                }
                posting_count = posting_count
                    .checked_add(len as u32)
                    .context("too many scored postings")?;
                if len != BLOCK_LEN {
                    break;
                }
                postings.advance();
            }
            let key_start = u32::try_from(keys.len())?;
            keys.extend_from_slice(term);
            entries.push(Entry {
                hash: hash(term),
                fields: [
                    key_start,
                    u32::try_from(keys.len())?,
                    first_posting,
                    posting_count,
                    first_bound,
                    global_max.to_bits(),
                ],
            });
        }
        entries.sort_unstable_by_key(|entry| entry.hash);
        let mut output = tempfile::NamedTempFile::new_in(directory)?;
        {
            let mut out = BufWriter::new(output.as_file_mut());
            out.write_all(MAGIC)?;
            for field in [
                reader.max_doc(),
                u32::try_from(entries.len())?,
                u32::try_from(keys.len())?,
                posting_count,
                bound_count,
                0,
            ] {
                put(&mut out, field)?;
            }
            for entry in entries {
                out.write_all(&entry.hash.to_le_bytes())?;
                for field in entry.fields {
                    put(&mut out, field)?;
                }
            }
            out.write_all(&keys)?;
            for section in [bounds, doc_ids, scores] {
                let mut file = section.into_inner()?;
                file.rewind()?;
                io::copy(&mut file, &mut out)?;
            }
            out.flush()?;
        }
        output.persist(directory.join(name(reader.segment_id())))?;
    }
    Ok(())
}

pub(super) struct Segment {
    bytes: OwnedBytes,
    keys: usize,
    bounds: usize,
    docs: usize,
    scores: usize,
}

#[derive(Clone, Copy)]
struct List<'a> {
    docs: &'a [[u8; 4]],
    scores: &'a [[u8; 4]],
    bounds: &'a [[u8; BOUND]],
    max: f32,
}

impl List<'_> {
    const EMPTY: Self = Self {
        docs: &[],
        scores: &[],
        bounds: &[],
        max: 0.0,
    };
}

#[derive(Clone, Copy)]
struct Cursor<'a> {
    list: List<'a>,
    pos: usize,
    bound: usize,
    doc: u32,
    last: u32,
    block_max: f32,
}

impl<'a> Cursor<'a> {
    const EMPTY: Self = Self {
        list: List::EMPTY,
        pos: 0,
        bound: 0,
        doc: TERMINATED,
        last: TERMINATED,
        block_max: 0.0,
    };

    fn new(list: List<'a>) -> Self {
        let doc = match list.docs.first() {
            Some(first) => u32::from_le_bytes(*first),
            None => TERMINATED,
        };
        let mut cursor = Self {
            list,
            doc,
            ..Self::EMPTY
        };
        cursor.set_block(0);
        cursor
    }

    fn set_block(&mut self, index: usize) {
        let block = &self.list.bounds[index];
        self.bound = index;
        self.last = word(block, 0);
        self.block_max = f32::from_bits(word(block, 4));
    }

    fn last(self) -> u32 {
        self.last
    }

    fn upper(self) -> f32 {
        if self.last() != TERMINATED || self.bound == self.pos / BLOCK_LEN {
            self.block_max
        } else {
            self.list.max
        }
    }

    #[inline]
    fn shallow_seek(&mut self, target: u32) {
        if self.last() < target {
            let next = self.bound + 1;
            let rest = &self.list.bounds[next..];
            if word(&rest[0], 0) >= target {
                self.set_block(next);
                return;
            }
            let mut end = 2;
            while end < rest.len() && word(&rest[end - 1], 0) < target {
                end *= 2;
            }
            let start = end / 2;
            let offset =
                rest[start..end.min(rest.len())].partition_point(|entry| word(entry, 0) < target);
            self.set_block(next + start + offset);
        }
    }

    #[inline]
    fn seek(&mut self, target: u32) {
        self.shallow_seek(target);
        let low = self.pos.max(self.bound * BLOCK_LEN);
        let high = self.list.docs.len().min((self.bound + 1) * BLOCK_LEN);
        let block = &self.list.docs[low..high];
        self.pos = low + posting_position(block, target);
        self.doc = self
            .list
            .docs
            .get(self.pos)
            .copied()
            .map_or(TERMINATED, u32::from_le_bytes);
    }

    #[inline]
    fn advance(&mut self) {
        self.pos += 1;
        let block = self.pos / BLOCK_LEN;
        if block != self.bound {
            self.set_block(block);
        }
        self.doc = self
            .list
            .docs
            .get(self.pos)
            .copied()
            .map_or(TERMINATED, u32::from_le_bytes);
    }

    fn score(self) -> f32 {
        f32::from_le_bytes(self.list.scores[self.pos])
    }
}

#[inline]
fn posting_position(block: &[[u8; 4]], target: u32) -> usize {
    if block
        .first()
        .is_some_and(|doc| u32::from_le_bytes(*doc) >= target)
    {
        return 0;
    }
    let passed = if let Some([_, second, third, fourth]) = block.first_chunk::<4>() {
        if u32::from_le_bytes(*fourth) >= target {
            return 1
                + usize::from(u32::from_le_bytes(*second) < target)
                + usize::from(u32::from_le_bytes(*third) < target);
        }
        4
    } else {
        return block.partition_point(|doc| u32::from_le_bytes(*doc) < target);
    };
    passed + block[passed..].partition_point(|doc| u32::from_le_bytes(*doc) < target)
}

impl Segment {
    pub(super) fn open(directory: &MmapDirectory, reader: &SegmentReader) -> Result<Option<Self>> {
        let path = name(reader.segment_id());
        if !directory.exists(&path)? {
            return Ok(None);
        }
        let bytes = directory.open_read(&path)?.read_bytes()?;
        let raw = bytes.as_slice();
        ensure!(
            raw.len() >= HEADER && &raw[..8] == MAGIC && word(raw, 8) == reader.max_doc(),
            "invalid scored postings header"
        );
        let offset = |start: usize, n: u32, unit: usize| {
            (n as usize)
                .checked_mul(unit)
                .and_then(|len| start.checked_add(len))
                .context("scored posting section exceeds address space")
        };
        let keys = offset(HEADER, word(raw, 12), TERM)?;
        let bounds = offset(keys, word(raw, 16), 1)?;
        let docs = offset(bounds, word(raw, 24), BOUND)?;
        let scores = offset(docs, word(raw, 20), 4)?;
        ensure!(
            raw.len() == offset(scores, word(raw, 20), 4)?,
            "invalid scored postings length"
        );
        Ok(Some(Self {
            bytes,
            keys,
            bounds,
            docs,
            scores,
        }))
    }

    fn list(&self, term: &[u8]) -> Result<List<'_>> {
        let raw = self.bytes.as_slice();
        let hash = hash(term);
        let entries = raw[HEADER..self.keys].as_chunks::<TERM>().0;
        let first = entries.partition_point(|entry| wide(entry, 0) < hash);
        let keys = &raw[self.keys..self.bounds];
        let bounds = raw[self.bounds..self.docs].as_chunks::<BOUND>().0;
        let docs = raw[self.docs..self.scores].as_chunks::<4>().0;
        let scores = raw[self.scores..].as_chunks::<4>().0;
        for entry in &entries[first..] {
            if wide(entry, 0) != hash {
                break;
            }
            let key = keys
                .get(word(entry, 8) as usize..word(entry, 12) as usize)
                .context("invalid scored posting term key")?;
            if key == term {
                let range = word(entry, 16) as usize..word(entry, 20) as usize;
                let docs = docs
                    .get(range.clone())
                    .context("invalid scored posting list")?;
                let scores = &scores[range];
                let bounds = bounds
                    .get(word(entry, 24) as usize..)
                    .and_then(|tail| tail.get(..docs.len() / BLOCK_LEN + 1))
                    .context("invalid scored block bounds")?;
                let max = f32::from_bits(word(entry, 28));
                return Ok(List {
                    docs,
                    scores,
                    bounds,
                    max,
                });
            }
        }
        Ok(List::EMPTY)
    }

    pub(super) fn retrieve<'a>(
        &self,
        terms: &[String],
        scratch: &'a mut [Passage],
    ) -> Result<&'a [Passage]> {
        let mut cursors = [Cursor::EMPTY; MAX_QUERY_TOKENS];
        let mut len = 0;
        for term in terms {
            let list = self.list(term.as_bytes())?;
            if !list.docs.is_empty() {
                cursors[len] = Cursor::new(list);
                len += 1;
            }
        }
        let mut collector = Collector::new(scratch);
        if len == 1 {
            visit_single(cursors[0], &mut collector);
        } else if len < terms.len() {
            visit_buffered(&mut cursors[..len], &mut collector);
        } else {
            visit_wand(&mut cursors[..len], &mut collector);
        }
        Ok(collector.finish())
    }
}

fn visit_single(mut cursor: Cursor<'_>, collector: &mut Collector<'_>) {
    while cursor.doc != TERMINATED {
        let end = cursor.list.docs.len().min((cursor.bound + 1) * BLOCK_LEN);
        if cursor.upper() >= collector.threshold {
            for i in cursor.pos..end {
                let score = f32::from_le_bytes(cursor.list.scores[i]);
                if score > collector.threshold {
                    collector.offer(score, u32::from_le_bytes(cursor.list.docs[i]));
                }
            }
        }
        cursor.pos = end;
        let block = end / BLOCK_LEN;
        if block != cursor.bound {
            cursor.set_block(block);
        }
        cursor.doc = cursor
            .list
            .docs
            .get(end)
            .copied()
            .map_or(TERMINATED, u32::from_le_bytes);
    }
}

fn visit_buffered(cursors: &mut [Cursor<'_>], collector: &mut Collector<'_>) {
    let mut len = cursors.len();
    while let Some(base) = cursors[..len].iter().map(|c| c.doc).min() {
        let end = base + BUFFER_DOCS as u32;
        let mut scores = [0.0; BUFFER_DOCS];
        let mut seen = [0u64; BUFFER_DOCS / 64];
        let mut i = 0;
        while i < len {
            let cursor = &mut cursors[i];
            while cursor.doc < end {
                let offset = (cursor.doc - base) as usize;
                scores[offset] += cursor.score();
                seen[offset / 64] |= 1 << (offset % 64);
                cursor.advance();
            }
            if cursor.doc == TERMINATED {
                len -= 1;
                cursors[i] = cursors[len];
            } else {
                i += 1;
            }
        }
        for (word, mut mask) in seen.into_iter().enumerate() {
            while mask != 0 {
                let offset = word * 64 + mask.trailing_zeros() as usize;
                mask &= mask - 1;
                if scores[offset] > collector.threshold {
                    collector.offer(scores[offset], base + offset as u32);
                }
            }
        }
    }
}

fn exclusive(cursor: &mut Cursor<'_>, fence: u32, collector: &mut Collector<'_>) -> bool {
    while cursor.doc < fence && cursor.list.max > collector.threshold {
        let end = cursor.list.docs.len().min((cursor.bound + 1) * BLOCK_LEN);
        let maximum = cursor.upper();
        if maximum <= collector.threshold {
            let last = cursor.last();
            let next = if last == TERMINATED {
                fence
            } else {
                fence.min(last + 1)
            };
            cursor.seek(next);
            continue;
        }
        for i in cursor.pos..end {
            let doc = u32::from_le_bytes(cursor.list.docs[i]);
            if doc >= fence {
                cursor.pos = i;
                cursor.doc = doc;
                return false;
            }
            let score = f32::from_le_bytes(cursor.list.scores[i]);
            if score > collector.threshold {
                collector.offer(score, doc);
                if maximum <= collector.threshold || cursor.list.max <= collector.threshold {
                    cursor.pos = i;
                    cursor.advance();
                    if cursor.doc == TERMINATED {
                        return true;
                    }
                    break;
                }
            }
            if i + 1 == end {
                cursor.pos = i;
                cursor.advance();
                if cursor.doc == TERMINATED {
                    return true;
                }
            }
        }
    }
    false
}

#[derive(Clone, Copy)]
struct Head {
    cursor: usize,
    doc: u32,
    max: f32,
}

fn visit_wand(cursors: &mut [Cursor<'_>], collector: &mut Collector<'_>) {
    let mut order = [Head {
        cursor: 0,
        doc: TERMINATED,
        max: 0.0,
    }; MAX_QUERY_TOKENS];
    let mut len = cursors.len();
    for (i, (head, cursor)) in order.iter_mut().zip(cursors.iter()).enumerate() {
        *head = Head {
            cursor: i,
            doc: cursor.doc,
            max: cursor.list.max,
        };
    }
    sort_docs(&mut order[..len]);
    loop {
        let mut limit = 0.0;
        let Some(first) = order[..len].iter().position(|head| {
            limit += head.max;
            limit > collector.threshold
        }) else {
            return;
        };
        let target = order[first].doc;
        if target == TERMINATED {
            return;
        }
        let mut count = first + 1;
        while count < len && order[count].doc == target {
            count += 1;
        }
        let fence = if count < len {
            order[count].doc
        } else {
            TERMINATED
        };
        if count == 1 {
            let cursor = &mut cursors[order[0].cursor];
            let ended = exclusive(cursor, fence, collector);
            order[0].doc = cursor.doc;
            if ended {
                len = remove_stopped(&mut order[..len]);
                sort_docs(&mut order[..len]);
            } else {
                reposition(&mut order[..len], 0);
            }
            continue;
        }

        let mut cap = 0.0;
        for head in &order[..count] {
            let cursor = &mut cursors[head.cursor];
            cursor.shallow_seek(target);
            cap += cursor.upper();
        }
        if cap <= collector.threshold {
            let mut next = fence;
            let mut strongest = count - 1;
            for (j, head) in order[..count].iter().enumerate().rev() {
                let end = cursors[head.cursor].last();
                if end != TERMINATED {
                    next = next.min(end + 1);
                }
                if head.max > order[strongest].max {
                    strongest = j;
                }
            }
            let head = &mut order[strongest];
            let cursor = &mut cursors[head.cursor];
            cursor.seek(next);
            head.doc = cursor.doc;
            reposition(&mut order[..len], strongest);
            continue;
        }

        let missed = (0..first).rev().find(|&j| {
            let head = &mut order[j];
            let cursor = &mut cursors[head.cursor];
            cursor.seek(target);
            head.doc = cursor.doc;
            head.doc != target
        });
        if let Some(j) = missed {
            if order[j].doc == TERMINATED {
                len -= 1;
                order[j] = order[len];
            }
            reposition(&mut order[..len], j);
            continue;
        }

        let mut score = 0.0;
        let mut ended = false;
        for head in &mut order[..count] {
            let cursor = &mut cursors[head.cursor];
            score += cursor.score();
            cursor.advance();
            head.doc = cursor.doc;
            ended |= head.doc == TERMINATED;
        }
        if score > collector.threshold {
            collector.offer(score, target);
        }
        if ended {
            len = remove_stopped(&mut order[..len]);
            sort_docs(&mut order[..len]);
        } else {
            for j in (0..count).rev() {
                reposition(&mut order[..len], j);
            }
        }
    }
}

fn remove_stopped(order: &mut [Head]) -> usize {
    let mut len = order.len();
    let mut j = 0;
    while j < len {
        if order[j].doc == TERMINATED {
            len -= 1;
            order[j] = order[len];
        } else {
            j += 1;
        }
    }
    len
}

#[inline]
fn reposition(order: &mut [Head], changed: usize) {
    if changed >= order.len() {
        return;
    }
    let key = order[changed];
    let mut j = changed;
    while j + 1 < order.len() && order[j + 1].doc < key.doc {
        order[j] = order[j + 1];
        j += 1;
    }
    order[j] = key;
}

#[inline]
fn sort_docs(order: &mut [Head]) {
    for i in 1..order.len() {
        let key = order[i];
        let mut j = i;
        while j != 0 && order[j - 1].doc > key.doc {
            order[j] = order[j - 1];
            j -= 1;
        }
        order[j] = key;
    }
}

struct Collector<'a> {
    scratch: &'a mut [Passage],
    len: usize,
    limit: usize,
    threshold: f32,
}

fn rank(a: &Passage, b: &Passage) -> Ordering {
    b.0.total_cmp(&a.0).then_with(|| a.1.cmp(&b.1))
}

impl<'a> Collector<'a> {
    fn new(scratch: &'a mut [Passage]) -> Self {
        Self {
            limit: scratch.len() / 2,
            scratch,
            len: 0,
            threshold: f32::MIN,
        }
    }

    fn offer(&mut self, score: f32, doc: u32) {
        if self.len == self.scratch.len() {
            let (_, first_dropped, _) = self.scratch.select_nth_unstable_by(self.limit, rank);
            self.threshold = first_dropped.0;
            self.len = self.limit;
        }
        self.scratch[self.len] = (score, doc);
        self.len += 1;
    }

    fn finish(self) -> &'a [Passage] {
        let top = &mut self.scratch[..self.len];
        if top.len() > self.limit {
            top.select_nth_unstable_by(self.limit, rank);
        }
        let result = &mut top[..self.limit.min(self.len)];
        result.sort_unstable_by(rank);
        result
    }
}

#[cfg(test)]
mod tests {
    use std::{
        alloc::{GlobalAlloc, Layout, System},
        cell::Cell,
    };

    use super::*;

    thread_local! {
        static ALLOCATIONS: Cell<Option<usize>> = const { Cell::new(None) };
    }

    struct CountingAllocator;

    #[global_allocator]
    static ALLOCATOR: CountingAllocator = CountingAllocator;

    unsafe impl GlobalAlloc for CountingAllocator {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            let _ = ALLOCATIONS.try_with(|count| {
                if let Some(n) = count.get() {
                    count.set(Some(n.saturating_add(1)));
                }
            });
            // The allocator forwards the caller's layout unchanged.
            unsafe { System.alloc(layout) }
        }

        unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
            // The pointer and layout came from the same underlying allocator.
            unsafe { System.dealloc(ptr, layout) }
        }
    }

    #[test]
    fn seek_matches_lower_bound_across_postings_blocks() {
        let docs: Vec<_> = (0..(3 * BLOCK_LEN + 7) as u32)
            .map(|i| i * 7 + i / 10)
            .collect();
        let encoded: Vec<_> = docs.iter().map(|doc| doc.to_le_bytes()).collect();
        let bounds: Vec<_> = docs
            .chunks(BLOCK_LEN)
            .map(|block| {
                let last = if block.len() == BLOCK_LEN {
                    *block.last().unwrap()
                } else {
                    TERMINATED
                };
                let mut bound = [0; BOUND];
                bound[..4].copy_from_slice(&last.to_le_bytes());
                bound[4..].copy_from_slice(&1.0f32.to_le_bytes());
                bound
            })
            .collect();
        let list = List {
            docs: &encoded,
            bounds: &bounds,
            ..List::EMPTY
        };
        for first in [0, 1, 40, 127, 128, 129, 200, 383, 384, 390] {
            let mut cursor = Cursor::new(list);
            cursor.seek(docs[first]);
            for target in (docs[first]..=docs[docs.len() - 1] + 1).chain([TERMINATED]) {
                let mut seeker = cursor;
                seeker.seek(target);
                let expected = docs.partition_point(|&doc| doc < target);
                assert_eq!(seeker.pos, expected, "start {first}, target {target}");
                assert_eq!(
                    seeker.doc,
                    docs.get(expected).copied().unwrap_or(TERMINATED)
                );
            }
        }
    }

    #[test]
    fn traversal_does_not_allocate_after_preparation() -> Result<()> {
        let directory = tempfile::tempdir()?;
        let builder = super::super::Builder::create(directory.path())?;
        for id in 0..5_000 {
            builder.add(
                id,
                if id % 3 == 0 {
                    "deer crow fox"
                } else {
                    "deer goat"
                },
            )?;
        }
        builder.commit()?;
        super::super::build_scored_bm25(directory.path())?;
        let keyword = super::super::Keyword::open_scored_bm25(directory.path())?;
        let segment = &keyword.scored.as_ref().unwrap()[0];
        for query in ["deer", "deer goat crow deer", "deer goat crow absent"] {
            let terms = super::super::terms(query);
            let mut scratch = [(0.0, 0); 20];
            ALLOCATIONS.with(|count| count.set(Some(0)));
            let result = segment.retrieve(&terms, &mut scratch);
            let count = ALLOCATIONS.with(|count| count.replace(None));
            assert_eq!(count, Some(0), "{query}");
            assert_eq!(result?.len(), 10);
        }
        Ok(())
    }
}
