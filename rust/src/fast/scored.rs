//! BM25 document-ordered traversal over memory-mapped posting lists.
//!
//! Per-block upper bounds follow Ding and Suel (SIGIR 2011). The cursor
//! ordering, bound values and threshold update schedule are part of the
//! floating-point ranking contract with existing keyword snapshots.

use std::{
    cmp::Ordering,
    collections::HashMap,
    io::{self, BufWriter, Seek, Write},
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, ensure};
use bitpacking::{BitPacker, BitPacker4x};
use tantivy::{
    DocAddress, Searcher, SegmentReader, TERMINATED,
    directory::{Directory, MmapDirectory, OwnedBytes},
    index::SegmentId,
    query::{Bm25StatisticsProvider, Bm25Weight},
    schema::{Field, IndexRecordOption},
};

use super::MAX_QUERY_TOKENS;

const MAGIC: &[u8; 8] = b"BRNWAND\x02";
const LEGACY_MAGIC: &[u8; 8] = b"BRNWAND\x01";
const HEADER: usize = 32;
const TERM: usize = 32;
const BOUND: usize = 8;
const BLOCK_LEN: usize = BitPacker4x::BLOCK_LEN;
const BUFFER_DOCS: usize = 4096;

pub(super) type Hit = (f32, DocAddress);
type Passage = (f32, u32);

pub(super) fn name(segment: SegmentId) -> PathBuf {
    PathBuf::from(format!("{}.scored-v2", segment.uuid_string()))
}

pub(super) fn legacy_name(segment: SegmentId) -> PathBuf {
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

fn write_block(out: &mut impl Write, initial: u32, docs: &[u32]) -> io::Result<usize> {
    if docs.len() == BLOCK_LEN {
        let codec = BitPacker4x::new();
        let width = codec.num_bits_sorted(initial, docs);
        let mut buf = [0; BLOCK_LEN * 4];
        let size = codec.compress_sorted(initial, docs, &mut buf, width);
        out.write_all(&buf[..size])?;
        Ok(size)
    } else {
        for &doc in docs {
            put(out, doc)?;
        }
        Ok(docs.len() * 4)
    }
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
        let mut offsets = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut doc_bytes = 0u32;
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
            let mut initial = 0;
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
                let docs = postings.docs();
                put(&mut offsets, doc_bytes)?;
                doc_bytes = doc_bytes
                    .checked_add(write_block(&mut doc_ids, initial, docs)? as u32)
                    .context("packed document section exceeds 4 GiB")?;
                initial = last;
                for (i, &doc) in docs.iter().enumerate() {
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
        put(&mut offsets, doc_bytes)?;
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
                doc_bytes,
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
            for section in [bounds, offsets, doc_ids, scores] {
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

#[derive(Clone, Copy, Default)]
struct RankWord {
    present: u64,
    before: u32,
}

pub(super) struct Segment {
    ranks: HashMap<usize, Box<[RankWord]>>,
    observed: Option<Pruning>,
    bytes: OwnedBytes,
    keys: usize,
    bounds: usize,
    offsets: usize,
    docs: usize,
    scores: usize,
}

struct Pruning {
    docs: Vec<u32>,
    terms: Vec<f32>,
    blocks: Vec<f32>,
}

#[derive(Clone, Copy)]
struct List<'a> {
    rank: &'a [RankWord],
    cached_docs: &'a [u32],
    docs: &'a [u8],
    offsets: &'a [[u8; 4]],
    scores: &'a [[u8; 4]],
    bounds: &'a [[u8; BOUND]],
    max: f32,
    observed_max: f32,
    observed_blocks: &'a [f32],
}

impl List<'_> {
    const EMPTY: Self = Self {
        rank: &[],
        cached_docs: &[],
        docs: &[],
        offsets: &[],
        scores: &[],
        bounds: &[],
        max: 0.0,
        observed_max: f32::INFINITY,
        observed_blocks: &[],
    };

    // Number of postings strictly before target, also the insertion ordinal.
    #[inline(always)]
    fn ordinal(&self, target: u32) -> usize {
        let Some(word) = self.rank.get(target as usize / 64) else {
            return self.scores.len();
        };
        let below = (1u64 << (target % 64)) - 1;
        (word.before + (word.present & below).count_ones()) as usize
    }
}

#[derive(Clone, Copy)]
struct Cursor<'a> {
    list: List<'a>,
    pos: usize,
    bound: usize,
    doc: u32,
    last: u32,
    block_max: f32,
    // WAND may move the bound without materializing the target block.
    decoded_block: usize,
    decoded: [u32; BLOCK_LEN],
}

impl<'a> Cursor<'a> {
    const EMPTY: Self = Self {
        list: List::EMPTY,
        pos: 0,
        bound: 0,
        doc: TERMINATED,
        last: TERMINATED,
        block_max: 0.0,
        decoded_block: usize::MAX,
        decoded: [0; BLOCK_LEN],
    };

    fn new(list: List<'a>) -> Self {
        let mut cursor = Self {
            list,
            ..Self::EMPTY
        };
        cursor.set_block(0);
        cursor.load(0);
        cursor.doc = cursor.block_docs()[0];
        cursor
    }

    #[inline]
    fn block_docs(&self) -> &[u32] {
        if self.list.cached_docs.is_empty() {
            &self.decoded
        } else {
            &self.list.cached_docs[self.pos / BLOCK_LEN * BLOCK_LEN..]
        }
    }

    #[inline(never)]
    fn load(&mut self, index: usize) {
        if !self.list.cached_docs.is_empty() || self.decoded_block == index {
            return;
        }
        self.decoded_block = index;
        let start = index * BLOCK_LEN;
        let len = (self.list.scores.len() - start).min(BLOCK_LEN);
        let data = if self.list.offsets.is_empty() {
            &self.list.docs[start * 4..(start + len) * 4]
        } else {
            let range = &self.list.offsets[index..=index + 1];
            let bytes = &self.list.docs
                [u32::from_le_bytes(range[0]) as usize..u32::from_le_bytes(range[1]) as usize];
            if len == BLOCK_LEN {
                let initial = if index == 0 {
                    0
                } else {
                    word(&self.list.bounds[index - 1], 0)
                };
                let width = (bytes.len() / (BLOCK_LEN / 8)) as u8;
                BitPacker4x::new().decompress_sorted(initial, bytes, &mut self.decoded, width);
                return;
            }
            bytes
        };
        for (dst, src) in self.decoded.iter_mut().zip(data.as_chunks::<4>().0) {
            *dst = u32::from_le_bytes(*src);
        }
    }

    fn set_block(&mut self, index: usize) {
        let block = &self.list.bounds[index];
        self.bound = index;
        self.last = word(block, 0);
        self.block_max = f32::from_bits(word(block, 4));
    }

    fn last(&self) -> u32 {
        self.last
    }

    fn upper(&self) -> f32 {
        if self.last() != TERMINATED || self.bound == self.pos / BLOCK_LEN {
            self.block_max
        } else {
            self.list.max
        }
    }

    fn observed_upper(&self) -> f32 {
        self.list
            .observed_blocks
            .get(self.bound)
            .copied()
            .unwrap_or(f32::INFINITY)
    }

    #[inline(always)]
    fn shallow_seek(&mut self, target: u32) {
        if self.last() < target {
            if !self.list.rank.is_empty() {
                self.set_block(self.list.ordinal(target) / BLOCK_LEN);
                return;
            }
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

    // A shallow seek can leave the bound ahead of the posting. Never
    // search below either position, even when the next pivot is earlier.
    #[inline(always)]
    fn seek_cached(&mut self, target: u32) {
        let start = self.pos.max(self.bound * BLOCK_LEN);
        let docs = self.list.cached_docs;
        let pos = if !self.list.rank.is_empty() {
            self.list.ordinal(target).max(start)
        } else {
            start + Self::cached_offset(&docs[start..], target)
        };
        self.set_position(pos, target);
    }

    // Short skips usually end in the next four IDs. Bound the linear work
    // on longer sparse jumps before switching to binary search.
    #[inline(always)]
    fn cached_offset(docs: &[u32], target: u32) -> usize {
        let mut p = 0;
        while let Some(group) = docs[p..].first_chunk::<4>() {
            if group[3] >= target {
                return p + prefix_len(group, target);
            }
            p += 4;
            if p >= 16 {
                break;
            }
        }
        p + docs[p..].partition_point(|&d| d < target)
    }

    #[inline(always)]
    fn set_position(&mut self, pos: usize, target: u32) {
        self.pos = pos;
        self.doc = self
            .list
            .cached_docs
            .get(pos)
            .copied()
            .unwrap_or(TERMINATED);
        if self.last < target {
            self.set_block(pos / BLOCK_LEN);
        }
    }

    #[inline(always)]
    fn skip_cached(&mut self, target: u32) {
        // A rejected block always moves strictly past the current document.
        let start = self.pos + 1;
        if let Some(group) = self.list.cached_docs[start..].first_chunk::<4>()
            && group[3] >= target
            && self.bound == self.pos / BLOCK_LEN
        {
            self.set_position(start + prefix_len(group, target), target);
        } else {
            self.seek_cached(target);
        }
    }

    #[inline]
    fn seek(&mut self, target: u32) {
        if !self.list.cached_docs.is_empty() {
            self.seek_cached(target);
            return;
        }
        self.shallow_seek(target);
        self.load(self.bound);
        let start = self.bound * BLOCK_LEN;
        let low = self.pos.saturating_sub(start);
        let len = (self.list.scores.len() - start).min(BLOCK_LEN);
        let remaining = &self.decoded[low..len];
        let offset =
            if !self.list.rank.is_empty() && remaining.get(3).is_some_and(|&doc| doc < target) {
                self.list.ordinal(target) - start
            } else {
                low + posting_position(remaining, target)
            };
        self.pos = start + offset;
        self.doc = if offset < len {
            self.decoded[offset]
        } else {
            TERMINATED
        };
    }

    #[inline(always)]
    fn advance(&mut self) {
        self.pos += 1;
        if self.pos == self.list.scores.len() {
            self.doc = TERMINATED;
            return;
        }
        if !self.list.cached_docs.is_empty() {
            self.doc = self.list.cached_docs[self.pos];
            if self.bound != self.pos / BLOCK_LEN {
                self.set_block(self.pos / BLOCK_LEN);
            }
            return;
        }
        let offset = self.pos % BLOCK_LEN;
        let block = self.pos / BLOCK_LEN;
        if block != self.bound || offset == 0 {
            self.set_block(block);
            self.load(block);
        }
        self.doc = self.block_docs()[offset];
    }

    fn score(&self) -> f32 {
        f32::from_le_bytes(self.list.scores[self.pos])
    }
}

// The fourth ID is known to reach the target.
#[inline(always)]
fn prefix_len(group: &[u32; 4], target: u32) -> usize {
    usize::from(group[0] < target) + usize::from(group[1] < target) + usize::from(group[2] < target)
}

#[inline]
fn posting_position(block: &[u32], target: u32) -> usize {
    if block.first().is_some_and(|doc| *doc >= target) {
        return 0;
    }
    let passed = if let Some(group) = block.first_chunk::<4>() {
        if group[3] >= target {
            return prefix_len(group, target);
        }
        4
    } else {
        return block.partition_point(|doc| *doc < target);
    };
    passed + block[passed..].partition_point(|doc| *doc < target)
}

impl Segment {
    pub(super) fn open(
        directory: &MmapDirectory,
        reader: &SegmentReader,
        prune: bool,
    ) -> Result<Option<Self>> {
        let path = name(reader.segment_id());
        let packed = directory.exists(&path)?;
        let path = if packed {
            path
        } else {
            let legacy = legacy_name(reader.segment_id());
            if !directory.exists(&legacy)? {
                return Ok(None);
            }
            legacy
        };
        let magic = if packed { MAGIC } else { LEGACY_MAGIC };
        let bytes = directory.open_read(&path)?.read_bytes()?;
        let raw = bytes.as_slice();
        ensure!(
            raw.len() >= HEADER && &raw[..8] == magic && word(raw, 8) == reader.max_doc(),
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
        let blocks = word(raw, 24);
        let offsets = offset(bounds, blocks, BOUND)?;
        let (docs, scores) = if packed {
            let docs = offset(offset(offsets, 1, 4)?, blocks, 4)?;
            (docs, offset(docs, word(raw, 28), 1)?)
        } else {
            (offsets, offset(offsets, word(raw, 20), 4)?)
        };
        ensure!(
            raw.len() == offset(scores, word(raw, 20), 4)?,
            "invalid scored postings length"
        );
        if packed {
            // Validate once at open so decoding needs no per-query format scan.
            let positions = raw[offsets..docs].as_chunks::<4>().0;
            ensure!(
                word(raw, offsets) == 0 && word(raw, docs - 4) == word(raw, 28),
                "invalid packed document offsets"
            );
            for entry in raw[HEADER..keys].as_chunks::<TERM>().0 {
                let count = word(entry, 20)
                    .checked_sub(word(entry, 16))
                    .context("invalid scored posting count")? as usize;
                let first = word(entry, 24) as usize;
                let blocks = positions
                    .get(first..)
                    .and_then(|p| p.get(..count / BLOCK_LEN + 2))
                    .context("invalid packed block directory")?;
                for (i, pair) in blocks.windows(2).enumerate() {
                    let size = u32::from_le_bytes(pair[1])
                        .checked_sub(u32::from_le_bytes(pair[0]))
                        .context("invalid packed block offsets")?
                        as usize;
                    let len = (count - i * BLOCK_LEN).min(BLOCK_LEN);
                    ensure!(
                        u32::from_le_bytes(pair[1]) <= word(raw, 28)
                            && if len == BLOCK_LEN {
                                size <= len * 4 && size.is_multiple_of(BLOCK_LEN / 8)
                            } else {
                                size == len * 4
                            },
                        "invalid packed block length"
                    );
                }
            }
        }
        let mut segment = Self {
            ranks: HashMap::new(),
            observed: None,
            bytes,
            keys,
            bounds,
            offsets,
            docs,
            scores,
        };
        segment.prepare(reader.max_doc(), prune)?;
        Ok(Some(segment))
    }

    fn prepare(&mut self, max_doc: u32, prune: bool) -> Result<()> {
        let raw = self.bytes.as_slice();
        let entries = raw[HEADER..self.keys].as_chunks::<TERM>().0;
        let words = (max_doc as usize).div_ceil(64);
        let mut ranks = HashMap::new();
        // Align IDs with the existing score ordinals. The pruned reader visits
        // every block once at open, sharing its decode with the dense ranks.
        let mut observed = prune.then(|| Pruning {
            terms: Vec::with_capacity(entries.len()),
            blocks: vec![0.0; (self.offsets - self.bounds) / BOUND],
            docs: vec![0; (raw.len() - self.scores) / 4],
        });
        for (ordinal, entry) in entries.iter().enumerate() {
            let start = word(entry, 16) as usize;
            let end = word(entry, 20) as usize;
            let count = end
                .checked_sub(start)
                .context("invalid scored posting count")?;
            let dense = count >= words.max(512);
            if !dense && !prune {
                continue;
            }
            ensure!(count != 0, "invalid scored posting list");
            ensure!(
                word(entry, 8) <= word(entry, 12)
                    && word(entry, 12) as usize <= self.bounds - self.keys,
                "invalid scored posting term key"
            );
            let list = self.postings(ordinal, entry)?;
            let mut cursor = Cursor::new(list);
            let mut directory = vec![RankWord::default(); if dense { words } else { 0 }];
            let mut max = 0.0f32;
            for (i, scores) in list.scores.chunks(BLOCK_LEN).enumerate() {
                cursor.load(i);
                let docs = &cursor.decoded[..scores.len()];
                if let Some(cache) = &mut observed {
                    let offset = start + i * BLOCK_LEN;
                    cache.docs[offset..offset + docs.len()].copy_from_slice(docs);
                    // Nonnegative BM25 scores have the same IEEE-754 bit and numeric order.
                    let bits = scores
                        .iter()
                        .copied()
                        .map(u32::from_le_bytes)
                        .max()
                        .unwrap();
                    let upper = f32::from_bits(bits);
                    cache.blocks[word(entry, 24) as usize + i] = upper;
                    max = max.max(upper);
                }
                if dense {
                    for &doc in docs {
                        let slot = directory
                            .get_mut(doc as usize / 64)
                            .context("scored document outside segment")?;
                        slot.present |= 1u64 << (doc % 64);
                    }
                }
            }
            if let Some(cache) = &mut observed {
                cache.terms.push(max);
            }
            if dense {
                let mut total = 0;
                for slot in &mut directory {
                    slot.before = total;
                    total += slot.present.count_ones();
                }
                ensure!(total as usize == count, "invalid scored document ordinals");
                ranks.insert(start, directory.into_boxed_slice());
            }
        }
        self.ranks = ranks;
        self.observed = observed;
        Ok(())
    }

    fn list(&self, term: &[u8]) -> Result<List<'_>> {
        let raw = self.bytes.as_slice();
        let hash = hash(term);
        let entries = raw[HEADER..self.keys].as_chunks::<TERM>().0;
        let first = entries.partition_point(|entry| wide(entry, 0) < hash);
        let keys = &raw[self.keys..self.bounds];
        for (ordinal, entry) in entries.iter().enumerate().skip(first) {
            if wide(entry, 0) != hash {
                break;
            }
            let key = keys
                .get(word(entry, 8) as usize..word(entry, 12) as usize)
                .context("invalid scored posting term key")?;
            if key == term {
                return self.postings(ordinal, entry);
            }
        }
        Ok(List::EMPTY)
    }

    fn postings(&self, ordinal: usize, entry: &[u8; TERM]) -> Result<List<'_>> {
        let raw = self.bytes.as_slice();
        let bounds = raw[self.bounds..self.offsets].as_chunks::<BOUND>().0;
        let offsets = raw[self.offsets..self.docs].as_chunks::<4>().0;
        let docs = &raw[self.docs..self.scores];
        let scores = raw[self.scores..].as_chunks::<4>().0;
        let range = word(entry, 16) as usize..word(entry, 20) as usize;
        let scores = scores
            .get(range.clone())
            .context("invalid scored posting list")?;
        let first = word(entry, 24) as usize;
        let blocks = scores.len() / BLOCK_LEN + 1;
        let bounds = bounds
            .get(first..)
            .and_then(|tail| tail.get(..blocks))
            .context("invalid scored block bounds")?;
        let (docs, offsets) = if offsets.is_empty() {
            (&docs[range.start * 4..range.end * 4], &[][..])
        } else {
            (docs, &offsets[first..=first + blocks])
        };
        let max = f32::from_bits(word(entry, 28));
        let dense = self.ranks.get(&range.start);
        Ok(List {
            rank: dense.map_or(&[], Box::as_ref),
            cached_docs: self.observed.as_ref().map_or(&[], |m| &m.docs[range]),
            docs,
            offsets,
            scores,
            bounds,
            max,
            observed_max: self
                .observed
                .as_ref()
                .map_or(f32::INFINITY, |m| m.terms[ordinal]),
            observed_blocks: self
                .observed
                .as_ref()
                .map_or(&[], |m| &m.blocks[first..first + blocks]),
        })
    }

    pub(super) fn retrieve<'a>(
        &self,
        terms: &[String],
        scratch: &'a mut [Passage],
        simd_scores: bool,
    ) -> Result<&'a [Passage]> {
        let mut cursors = [Cursor::EMPTY; MAX_QUERY_TOKENS];
        let mut len = 0;
        for term in terms {
            let list = self.list(term.as_bytes())?;
            if !list.scores.is_empty() {
                cursors[len] = Cursor::new(list);
                len += 1;
            }
        }
        let mut collector = Collector::new(scratch);
        let cursors = &mut cursors[..len];
        if len == 1 {
            if simd_scores {
                visit_single::<true>(cursors[0], &mut collector);
            } else {
                visit_single::<false>(cursors[0], &mut collector);
            }
        } else if len < terms.len() {
            visit_buffered(cursors, &mut collector);
        } else if simd_scores {
            visit_wand::<true>(cursors, &mut collector);
        } else {
            visit_wand::<false>(cursors, &mut collector);
        }
        Ok(collector.finish())
    }
}

// A set bit identifies a stored score strictly above the cutoff at group entry.
#[inline]
fn score_mask(scores: &[[u8; 4]; 4], cutoff: f32) -> u32 {
    #[cfg(target_arch = "x86_64")]
    {
        use std::arch::x86_64::{_mm_cmpgt_ps, _mm_loadu_ps, _mm_movemask_ps, _mm_set1_ps};
        // SSE is available on x86-64. loadu reads exactly the 16 little-endian
        // bytes in the array and does not require alignment.
        unsafe {
            let lanes = _mm_loadu_ps(scores.as_ptr().cast());
            _mm_movemask_ps(_mm_cmpgt_ps(lanes, _mm_set1_ps(cutoff))) as u32
        }
    }
    #[cfg(not(target_arch = "x86_64"))]
    {
        scores.iter().enumerate().fold(0, |mask, (i, &bytes)| {
            mask | (u32::from(f32::from_le_bytes(bytes) > cutoff) << i)
        })
    }
}

// Consume consecutive postings up to the fence, or through the offer that
// raises the cutoff to the block/term maximum. Only the caller moves the cursor.
#[inline]
fn collect_block<const SIMD: bool>(
    docs: &[u32],
    scores: &[[u8; 4]],
    fence: u32,
    maximum: f32,
    collector: &mut Collector<'_>,
) -> usize {
    let mut pos = 0;
    while pos < scores.len() {
        if SIMD
            && let Some(group) = scores[pos..].first_chunk::<4>()
            && docs[pos + 3] < fence
        {
            let mask = score_mask(group, collector.threshold);
            if mask == 0 {
                pos += 4;
                continue;
            }
            // Only the prefix before the first offer is safe to discard. Compacting
            // the collector can move the cutoff in either direction.
            pos += mask.trailing_zeros() as usize;
        }
        if docs[pos] >= fence {
            break;
        }
        let score = f32::from_le_bytes(scores[pos]);
        let doc = docs[pos];
        pos += 1;
        if score > collector.threshold {
            collector.offer(score, doc);
            if maximum <= collector.threshold {
                break;
            }
        }
    }
    pos
}

fn visit_single<const SIMD: bool>(mut cursor: Cursor<'_>, collector: &mut Collector<'_>) {
    for (block, scores) in cursor.list.scores.chunks(BLOCK_LEN).enumerate() {
        if cursor.list.observed_max <= collector.threshold {
            break;
        }
        cursor.set_block(block);
        cursor.pos = block * BLOCK_LEN;
        let maximum = cursor.upper().min(cursor.observed_upper());
        if maximum > collector.threshold {
            cursor.load(block);
            collect_block::<SIMD>(cursor.block_docs(), scores, TERMINATED, maximum, collector);
        }
    }
}

fn visit_buffered(cursors: &mut [Cursor<'_>], collector: &mut Collector<'_>) {
    let mut len = cursors.len();
    while let Some(base) = cursors[..len].iter().map(|c| c.doc).min() {
        let end = base.saturating_add(BUFFER_DOCS as u32);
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

#[inline(never)]
fn exclusive<const SIMD: bool>(
    cursor: &mut Cursor<'_>,
    fence: u32,
    collector: &mut Collector<'_>,
) -> bool {
    while cursor.doc < fence && cursor.list.max > collector.threshold {
        // Other terms can still contribute at or beyond the next cursor.
        if cursor.list.observed_max <= collector.threshold {
            cursor.seek(fence);
            // Match the reference's end-of-list handling. Removing a stopped
            // cursor can change the order of later equal-document heads.
            let last = (cursor.list.scores.len() - 1) / BLOCK_LEN;
            return cursor.doc == TERMINATED
                && f32::from_bits(word(&cursor.list.bounds[last], 4)) > collector.threshold;
        }
        let end = cursor.list.scores.len().min((cursor.bound + 1) * BLOCK_LEN);
        let maximum = cursor.upper();
        if maximum <= collector.threshold || cursor.observed_upper() <= collector.threshold {
            let last = cursor.last();
            let next = if last == TERMINATED {
                fence
            } else {
                fence.min(last + 1)
            };
            cursor.seek(next);
            if cursor.doc == TERMINATED {
                return maximum > collector.threshold;
            }
            continue;
        }
        let consumed = collect_block::<SIMD>(
            &cursor.block_docs()[cursor.pos % BLOCK_LEN..],
            &cursor.list.scores[cursor.pos..end],
            fence,
            maximum.min(cursor.list.max),
            collector,
        );
        // The loop starts strictly before the fence, so at least one doc was consumed.
        cursor.pos += consumed - 1;
        cursor.advance();
        if cursor.doc == TERMINATED {
            return true;
        }
    }
    false
}

#[derive(Clone, Copy)]
struct Head {
    cursor: usize,
    last: u32,
    upper: f32,
    doc: u32,
    max: f32,
}

impl Head {
    // Keep the shallow bounds with the sorted heads. A pivot usually fits in
    // the current block, so its prefix scan need not touch the decode buffers.
    #[inline]
    fn refresh(&mut self, cursor: &Cursor<'_>) {
        self.doc = cursor.doc;
        self.last = cursor.last();
        self.upper = cursor.upper();
    }
}

// Bounds for the sorted prefix before the WAND pivot. A snapshot can
// be extended through the pivot and its ties without altering the prefix.
#[derive(Clone, Copy)]
struct Prefix {
    upper: f32,
    last: u32,
    strongest: usize,
    max: f32,
}

impl Prefix {
    const EMPTY: Self = Self {
        upper: 0.0,
        last: TERMINATED,
        strongest: 0,
        max: 0.0,
    };

    #[inline(always)]
    fn include(&mut self, i: usize, head: Head) {
        self.upper += head.upper;
        self.last = self.last.min(head.last);
        // WAND picks the rightmost head on ties.
        if head.max >= self.max {
            self.strongest = i;
            self.max = head.max;
        }
    }

    #[inline]
    fn refresh(&mut self, heads: &mut [Head], cursors: &mut [Cursor<'_>], target: u32) {
        self.upper = 0.0;
        self.last = TERMINATED;
        for head in heads {
            if head.last < target {
                let cursor = &mut cursors[head.cursor];
                cursor.shallow_seek(target);
                head.refresh(cursor);
            }
            self.upper += head.upper;
            self.last = self.last.min(head.last);
        }
    }
}

fn visit_wand<const SIMD: bool>(cursors: &mut [Cursor<'_>], collector: &mut Collector<'_>) {
    // All lists come from the same segment and share its preparation mode.
    let cached = cursors
        .first()
        .is_some_and(|c| !c.list.cached_docs.is_empty());
    if cached {
        #[cfg(target_arch = "x86_64")]
        if is_x86_feature_detected!("popcnt") {
            // The feature check covers the dense rank probes in this traversal.
            return unsafe { visit_popcnt::<SIMD>(cursors, collector) };
        }
        wand::<SIMD, true>(cursors, collector);
    } else {
        wand::<SIMD, false>(cursors, collector);
    }
}

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "popcnt")]
unsafe fn visit_popcnt<const SIMD: bool>(
    cursors: &mut [Cursor<'_>],
    collector: &mut Collector<'_>,
) {
    wand::<SIMD, true>(cursors, collector);
}

#[inline(always)]
fn wand<const SIMD: bool, const CACHED: bool>(
    cursors: &mut [Cursor<'_>],
    collector: &mut Collector<'_>,
) {
    let mut order = [Head {
        cursor: 0,
        last: TERMINATED,
        upper: 0.0,
        doc: TERMINATED,
        max: 0.0,
    }; MAX_QUERY_TOKENS];
    let mut len = cursors.len();
    for (i, (head, cursor)) in order.iter_mut().zip(cursors.iter()).enumerate() {
        *head = Head {
            cursor: i,
            last: cursor.last(),
            upper: cursor.upper(),
            doc: cursor.doc,
            max: cursor.list.max,
        };
    }
    sort_docs(&mut order[..len]);
    'pivot: loop {
        // The heads before first cannot beat the cutoff by themselves.
        // Accumulate both bounds in head order, including every rounded add.
        let mut prefix_max = 0.0;
        let mut prefix = Prefix::EMPTY;
        let mut first = 0;
        loop {
            if first == len {
                return;
            }
            let head = order[first];
            let sum = prefix_max + head.max;
            if sum <= collector.threshold {
                prefix_max = sum;
                prefix.include(first, head);
                first += 1;
                continue;
            }
            let target = head.doc;
            if target == TERMINATED {
                return;
            }
            let mut count = first + 1;
            let mut fence = if count < len {
                order[count].doc
            } else {
                TERMINATED
            };
            if count == 1 && fence != target {
                let cursor = &mut cursors[head.cursor];
                let ended = exclusive::<SIMD>(cursor, fence, collector);
                order[0].refresh(cursor);
                if ended {
                    len = remove_stopped(&mut order[..len]);
                    sort_docs(&mut order[..len]);
                } else {
                    reposition(&mut order[..len], 0);
                }
                continue 'pivot;
            }

            if prefix.last < target {
                prefix.refresh(&mut order[..first], cursors, target);
            }
            let mut bounds = prefix;
            bounds.include(first, head);
            while fence == target {
                bounds.include(count, order[count]);
                count += 1;
                fence = if count < len {
                    order[count].doc
                } else {
                    TERMINATED
                };
            }
            if bounds.upper <= collector.threshold {
                let next = fence.min(bounds.last + 1);
                let strongest_index = bounds.strongest;
                let item = &mut order[strongest_index];
                let cursor = &mut cursors[item.cursor];
                if CACHED {
                    cursor.skip_cached(next);
                } else {
                    cursor.seek(next);
                }
                item.refresh(cursor);
                reposition(&mut order[..len], strongest_index);
                // Moving a head right from the pivot or later cannot change
                // the prefix, and no offer changed the cutoff. Keep both sums.
                if strongest_index >= first {
                    continue;
                }
                continue 'pivot;
            }

            for j in (0..first).rev() {
                let head = &mut order[j];
                let cursor = &mut cursors[head.cursor];
                if CACHED {
                    cursor.seek_cached(target);
                } else {
                    cursor.seek(target);
                }
                head.refresh(cursor);
                if head.doc != target {
                    if head.doc == TERMINATED {
                        len -= 1;
                        order[j] = order[len];
                    }
                    reposition(&mut order[..len], j);
                    continue 'pivot;
                }
            }

            let mut score = 0.0;
            let mut ended = false;
            for head in &mut order[..count] {
                let cursor = &mut cursors[head.cursor];
                score += cursor.score();
                cursor.advance();
                head.refresh(cursor);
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
            continue 'pivot;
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
    fn score_groups_preserve_scalar_offers_and_cursor_position() {
        // Equal scores, new cutoffs in the middle of a group, and a partial tail.
        let scores =
            [8.0_f32, 8.0, 3.0, 4.0, 9.0, 1.0, 8.0, 7.0, 10.0, 9.0, 3.0].map(f32::to_le_bytes);
        let docs = [1, 3, 4, 5, 8, 9, 10, 12, 16, 18, 21];
        for limit in 1..=4 {
            for fence in 0..=22 {
                for maximum in [8.0, 9.0, f32::INFINITY] {
                    let mut scalar = vec![(0.0, 0); 2 * limit];
                    let mut expected = Collector::new(&mut scalar);
                    let mut count = 0;
                    for (&doc, bytes) in docs.iter().zip(scores) {
                        if doc >= fence {
                            break;
                        }
                        count += 1;
                        let score = f32::from_le_bytes(bytes);
                        if score > expected.threshold {
                            expected.offer(score, doc);
                            if maximum <= expected.threshold {
                                break;
                            }
                        }
                    }
                    let mut batched = vec![(0.0, 0); 2 * limit];
                    let mut actual = Collector::new(&mut batched);
                    assert_eq!(
                        collect_block::<true>(&docs, &scores, fence, maximum, &mut actual),
                        count
                    );
                    assert_eq!(actual.threshold.to_bits(), expected.threshold.to_bits());
                    assert_eq!(actual.len, expected.len);
                    assert_eq!(actual.scratch, expected.scratch);
                }
            }
        }
    }

    #[test]
    fn score_group_rechecks_later_lanes_when_compaction_lowers_cutoff() {
        let mut scratch = [(0.0, 0); 2];
        let mut collector = Collector::new(&mut scratch);
        for (doc, score) in [10.0, 9.0, 1.0].into_iter().enumerate() {
            collector.offer(score, doc as u32);
        }
        assert_eq!(collector.threshold, 9.0);
        // Offering 12 retains 10 and sets the cutoff to 1. The next lane (5)
        // must be offered too, even though it failed the initial SIMD comparison.
        let scores = [12.0_f32, 5.0, 0.0, 0.0].map(f32::to_le_bytes);
        collect_block::<true>(
            &[3, 4, 5, 6],
            &scores,
            TERMINATED,
            f32::INFINITY,
            &mut collector,
        );
        assert_eq!(collector.threshold, 10.0);
        assert_eq!(collector.scratch, &[(12.0, 3), (5.0, 4)]);
    }

    #[test]
    fn seek_matches_lower_bound_across_postings_blocks() {
        let docs: Vec<_> = (0..(3 * BLOCK_LEN + 7) as u32)
            .map(|i| i * 7 + i / 10)
            .collect();
        let mut encoded = Vec::new();
        let mut offsets = Vec::new();
        let mut initial = 0;
        for block in docs.chunks(BLOCK_LEN) {
            offsets.push((encoded.len() as u32).to_le_bytes());
            write_block(&mut encoded, initial, block).unwrap();
            initial = *block.last().unwrap();
        }
        offsets.push((encoded.len() as u32).to_le_bytes());
        let scores = vec![[0u8; 4]; docs.len()];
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
            offsets: &offsets,
            scores: &scores,
            bounds: &bounds,
            ..List::EMPTY
        };
        let mut directory = vec![RankWord::default(); (docs[docs.len() - 1] as usize / 64) + 1];
        for &doc in &docs {
            directory[doc as usize / 64].present |= 1u64 << (doc % 64);
        }
        let mut before = 0;
        for word in &mut directory {
            word.before = before;
            before += word.present.count_ones();
        }
        for list in [
            list,
            List {
                rank: &directory,
                ..list
            },
            List {
                cached_docs: &docs,
                ..list
            },
            List {
                rank: &directory,
                cached_docs: &docs,
                ..list
            },
        ] {
            // A WAND probe may leave the shallow bound ahead of the current doc.
            let mut cursor = Cursor::new(list);
            cursor.shallow_seek(docs[2 * BLOCK_LEN]);
            assert_eq!(cursor.doc, docs[0]);
            cursor.seek(docs[1]);
            assert_eq!(
                (cursor.pos, cursor.doc),
                (2 * BLOCK_LEN, docs[2 * BLOCK_LEN])
            );
            cursor.advance();
            assert_eq!(cursor.doc, docs[2 * BLOCK_LEN + 1]);

            for first in [0, 1, 40, 127, 128, 129, 200, 383, 384, 390] {
                let mut cursor = Cursor::new(list);
                cursor.seek(docs[first]);
                for target in (docs[first]..=docs[docs.len() - 1] + 1).chain([TERMINATED]) {
                    let mut seeker = cursor;
                    seeker.seek(target);
                    let expected = docs.partition_point(|&doc| doc < target);
                    assert_eq!(seeker.pos, expected, "start {first}, target {target}");
                    if !list.cached_docs.is_empty() && target > cursor.doc {
                        let mut skipped = cursor;
                        skipped.skip_cached(target);
                        assert_eq!(
                            (skipped.pos, skipped.doc, skipped.bound),
                            (expected, seeker.doc, expected / BLOCK_LEN)
                        );
                    }
                    assert_eq!(
                        seeker.doc,
                        docs.get(expected).copied().unwrap_or(TERMINATED)
                    );
                }
            }
        }
    }

    struct TestPostings {
        docs: Vec<u8>,
        scores: Vec<[u8; 4]>,
        bounds: Vec<[u8; BOUND]>,
        block_maxima: Vec<f32>,
    }

    impl TestPostings {
        fn new(postings: &[(u32, f32)]) -> Self {
            let mut list = Self {
                docs: postings
                    .iter()
                    .flat_map(|(doc, _)| doc.to_le_bytes())
                    .collect(),
                scores: postings
                    .iter()
                    .map(|(_, score)| score.to_le_bytes())
                    .collect(),
                bounds: Vec::new(),
                block_maxima: Vec::new(),
            };
            for block in 0..=postings.len() / BLOCK_LEN {
                let start = block * BLOCK_LEN;
                let chunk = &postings[start..(start + BLOCK_LEN).min(postings.len())];
                let last = if chunk.len() == BLOCK_LEN {
                    chunk[BLOCK_LEN - 1].0
                } else {
                    TERMINATED
                };
                let mut bound = [0; BOUND];
                bound[..4].copy_from_slice(&last.to_le_bytes());
                bound[4..].copy_from_slice(&4.0f32.to_le_bytes());
                list.bounds.push(bound);
                list.block_maxima
                    .push(chunk.iter().map(|row| row.1).fold(0.0, f32::max));
            }
            list
        }

        fn cursor(&self) -> Cursor<'_> {
            Cursor::new(List {
                docs: &self.docs,
                scores: &self.scores,
                bounds: &self.bounds,
                max: 4.0,
                observed_max: self.block_maxima.iter().copied().fold(0.0, f32::max),
                observed_blocks: &self.block_maxima,
                ..List::EMPTY
            })
        }
    }

    #[test]
    fn low_max_term_can_still_put_an_overlap_in_the_top_ten() {
        let strong = (0..25)
            .map(|doc| (doc, 2.0))
            .chain([(301, 2.0)])
            .collect::<Vec<_>>();
        let weak = (25..350).map(|doc| (doc, 1.0)).collect::<Vec<_>>();
        let strong = TestPostings::new(&strong);
        let weak = TestPostings::new(&weak);

        let mut scratch = [(0.0, 0); 20];
        let mut collector = Collector::new(&mut scratch);
        visit_wand::<true>(&mut [strong.cursor(), weak.cursor()], &mut collector);

        let expected = [(3.0, 301)].into_iter().chain((0..9).map(|doc| (2.0, doc)));
        assert!(collector.finish().iter().copied().eq(expected));
    }

    #[test]
    fn single_term_search_uses_block_bounds_and_keeps_earlier_ties() {
        for len in [BLOCK_LEN * 3, BLOCK_LEN * 3 + 1] {
            let postings = (0..len as u32)
                .map(|doc| {
                    (
                        doc,
                        if doc == (BLOCK_LEN * 2) as u32 {
                            3.0
                        } else {
                            2.0
                        },
                    )
                })
                .collect::<Vec<_>>();
            let list = TestPostings::new(&postings);
            let mut scratch = [(0.0, 0); 20];
            let mut collector = Collector::new(&mut scratch);
            visit_single::<true>(list.cursor(), &mut collector);

            let mut exhaustive = postings
                .iter()
                .map(|&(doc, score)| (score, doc))
                .collect::<Vec<_>>();
            exhaustive.sort_unstable_by(rank);
            assert_eq!(collector.finish(), &exhaustive[..10]);
        }
    }

    #[test]
    fn exclusive_block_skips_keep_cursor_at_the_next_overlap() {
        let postings = (0..(BLOCK_LEN * 3) as u32)
            .map(|doc| (doc, if doc == 300 { 3.0 } else { 1.0 }))
            .collect::<Vec<_>>();
        let list = TestPostings::new(&postings);
        let mut cursor = list.cursor();
        let mut scratch = [(0.0, 0); 20];
        let mut collector = Collector::new(&mut scratch);
        collector.threshold = 2.0;

        assert!(!exclusive::<true>(&mut cursor, 270, &mut collector));
        assert_eq!(cursor.doc, 270);
        assert!(collector.finish().is_empty());
    }

    #[test]
    fn opens_legacy_postings_and_rejects_invalid_packed_offsets() -> Result<()> {
        use super::super::{Builder, Keyword, Lexical, build_scored_bm25, has_scored_bm25};

        let directory = tempfile::tempdir()?;
        let root = directory.path();
        let builder = Builder::create(root)?;
        builder.add(7, "deer goat")?;
        builder.add(13, "deer crow fox")?;
        for id in 20..28 {
            builder.add(id, "deer")?;
        }
        builder.commit()?;
        build_scored_bm25(root)?;
        let keyword = Keyword::open(root)?;
        let expected = keyword.search_with("deer goat", 10, Lexical::BM25)?;
        let id = keyword.searcher.segment_readers()[0].segment_id();
        let path = root.join(name(id));
        let mut bytes = std::fs::read(&path)?;
        let blocks = word(&bytes, 24) as usize;
        let offsets =
            HEADER + word(&bytes, 12) as usize * TERM + word(&bytes, 16) as usize + blocks * BOUND;
        // Every list here is partial. Its doc IDs have the same bytes in both formats.
        let mut legacy = bytes.clone();
        legacy[..8].copy_from_slice(LEGACY_MAGIC);
        legacy[28..32].fill(0);
        legacy.drain(offsets..offsets + (blocks + 1) * 4);
        std::fs::write(root.join(legacy_name(id)), legacy)?;
        std::fs::remove_file(&path)?;
        assert!(has_scored_bm25(root));
        for keyword in [
            Keyword::open_scored_bm25(root)?,
            Keyword::open_pruned_bm25(root)?,
        ] {
            assert_eq!(
                keyword.search_with("deer goat", 10, Lexical::BM25)?,
                expected
            );
        }

        assert_eq!(
            Keyword::open_scored_bm25(root)?
                .with_simd_scores(true)
                .search_with("deer", 3, Lexical::BM25)?,
            keyword.search_with("deer", 3, Lexical::BM25)?
        );

        bytes[offsets + 4..offsets + 8].copy_from_slice(&u32::MAX.to_le_bytes());
        std::fs::write(path, bytes)?;
        assert!(Keyword::open_scored_bm25(root).is_err());
        Ok(())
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
        for keyword in [
            super::super::Keyword::open_scored_bm25(directory.path())?,
            super::super::Keyword::open_pruned_bm25(directory.path())?,
        ] {
            let segment = &keyword.scored.as_ref().unwrap()[0];
            for query in ["deer", "deer goat crow deer", "deer goat crow absent"] {
                let terms = super::super::terms(query);
                let mut scratch = [(0.0, 0); 20];
                for simd_scores in [false, true] {
                    ALLOCATIONS.with(|count| count.set(Some(0)));
                    let result = segment.retrieve(&terms, &mut scratch, simd_scores);
                    let count = ALLOCATIONS.with(|count| count.replace(None));
                    assert_eq!(count, Some(0), "{query}");
                    assert_eq!(result?.len(), 10);
                }
            }
        }
        Ok(())
    }
}
