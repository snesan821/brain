//! Immutable, document-ordered BM25 postings with score bounds and document bitmaps.
//!
//! Fixed document ranges let all terms share a 64-document accumulator. Block-max
//! pruning follows Ding and Suel (SIGIR 2011), with candidate filtering over
//! aligned document ranges as in Mallia et al. (WSDM 2021). See REPORT.md.

use std::{
    io::{self, BufWriter, Seek, Write},
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, ensure};
use tantivy::{
    DocAddress, DocSet, Searcher, SegmentReader, TERMINATED,
    directory::{Directory, MmapDirectory, OwnedBytes},
    index::SegmentId,
    postings::Postings,
    query::{Bm25StatisticsProvider, Bm25Weight},
    schema::{Field, IndexRecordOption},
};

use super::MAX_QUERY_TOKENS;

const MAGIC: &[u8; 8] = b"BRNBM25\x01";
const HEADER: usize = 32;
const TERM: usize = 32;
const BLOCK: usize = 24;
const DOCS: usize = u64::BITS as usize;

pub(super) type Hit = (f32, DocAddress);

pub(super) fn name(segment: SegmentId) -> PathBuf {
    PathBuf::from(format!("{}.bm25-v1", segment.uuid_string()))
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

fn score(bytes: &[u8], offset: usize) -> f32 {
    f32::from_bits(word(bytes, offset))
}

fn write_word(out: &mut impl Write, value: u32) -> io::Result<()> {
    out.write_all(&value.to_le_bytes())
}

#[derive(Clone, Copy, Default)]
struct Block {
    docs: u64,
    window: u32,
    scores: u32,
    max: f32,
}

impl Block {
    fn write(self, out: &mut impl Write) -> io::Result<()> {
        out.write_all(&self.docs.to_le_bytes())?;
        write_word(out, self.window)?;
        write_word(out, self.scores)?;
        write_word(out, self.max.to_bits())?;
        write_word(out, 0)
    }
}

struct Entry {
    hash: u64,
    key_start: u32,
    key_end: u32,
    first: u32,
    end: u32,
    df: u32,
    max: f32,
}

pub(super) fn build(directory: &Path, searcher: &Searcher, field: Field) -> Result<()> {
    let segments = searcher.segment_readers();
    let inverted = segments
        .iter()
        .map(|reader| reader.inverted_index(field))
        .collect::<tantivy::Result<Vec<_>>>()?;
    let docs = searcher.total_num_docs()?;
    let average = searcher.total_num_tokens(field)? as f32 / docs as f32;

    for (ordinal, reader) in segments.iter().enumerate() {
        let index = &inverted[ordinal];
        let norms = reader.get_fieldnorms_reader(field)?;
        let mut terms = index.terms().stream()?;
        let mut entries = Vec::new();
        let mut keys = Vec::new();
        let mut blocks = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut scores = BufWriter::new(tempfile::tempfile_in(directory)?);
        let mut block_count = 0u32;
        let mut score_count = 0u32;
        while terms.advance() {
            let term = terms.key();
            let info = terms.value();
            let mut global_df = u64::from(info.doc_freq);
            for (other, index) in inverted.iter().enumerate() {
                if other != ordinal && let Some(info) = index.terms().get(term)? {
                    global_df += u64::from(info.doc_freq);
                }
            }
            let weight = Bm25Weight::for_one_term_without_explain(global_df, docs, average);
            let mut postings = index.read_postings_from_terminfo(info, IndexRecordOption::WithFreqs)?;
            let first = block_count;
            let mut max = 0.0f32;
            let mut block = Block::default();
            while postings.doc() != TERMINATED {
                let doc = postings.doc();
                if !reader.is_deleted(doc) {
                    let window = doc / DOCS as u32;
                    if block.docs != 0 && block.window != window {
                        block.write(&mut blocks)?;
                        block_count = block_count.checked_add(1).context("too many BM25 blocks")?;
                        block = Block::default();
                    }
                    if block.docs == 0 {
                        block.window = window;
                        block.scores = score_count;
                    }
                    let score = weight.score(norms.fieldnorm_id(doc), postings.term_freq());
                    write_word(&mut scores, score.to_bits())?;
                    score_count = score_count.checked_add(1).context("too many BM25 scores")?;
                    block.docs |= 1 << (doc % DOCS as u32);
                    block.max = block.max.max(score);
                    max = max.max(score);
                }
                postings.advance();
            }
            if block.docs != 0 {
                block.write(&mut blocks)?;
                block_count = block_count.checked_add(1).context("too many BM25 blocks")?;
            }
            if first != block_count {
                let key_start = u32::try_from(keys.len())?;
                keys.extend_from_slice(term);
                entries.push(Entry {
                    hash: hash(term),
                    key_start,
                    key_end: u32::try_from(keys.len())?,
                    first,
                    end: block_count,
                    df: info.doc_freq,
                    max,
                });
            }
        }

        entries.sort_unstable_by_key(|entry| entry.hash);
        let mut file = tempfile::NamedTempFile::new_in(directory)?;
        {
            let mut out = BufWriter::new(file.as_file_mut());
            out.write_all(MAGIC)?;
            for value in [
                reader.max_doc(),
                u32::try_from(entries.len())?,
                u32::try_from(keys.len())?,
                block_count,
                score_count,
                0,
            ] {
                write_word(&mut out, value)?;
            }
            for entry in entries {
                out.write_all(&entry.hash.to_le_bytes())?;
                for value in [
                    entry.key_start,
                    entry.key_end,
                    entry.first,
                    entry.end,
                    entry.df,
                    entry.max.to_bits(),
                ] {
                    write_word(&mut out, value)?;
                }
            }
            out.write_all(&keys)?;
            for stream in [blocks, scores] {
                let mut source = stream.into_inner()?;
                source.rewind()?;
                io::copy(&mut source, &mut out)?;
            }
            out.flush()?;
        }
        file.persist(directory.join(name(reader.segment_id())))?;
    }
    Ok(())
}

pub(super) struct Segment {
    bytes: OwnedBytes,
    keys: usize,
    blocks: usize,
    scores: usize,
    max_doc: u32,
}

#[derive(Clone, Copy)]
struct Cursor<'a> {
    remaining: &'a [[u8; BLOCK]],
    df: u32,
    max: f32,
    order: usize,
}

impl<'a> Cursor<'a> {
    const EMPTY: Self = Self {
        remaining: &[],
        df: 0,
        max: 0.0,
        order: 0,
    };

    fn window(self) -> u32 {
        self.remaining.first().map_or(u32::MAX, |block| word(block, 8))
    }

    fn seek(&mut self, window: u32) {
        if self.window() < window {
            self.remaining = &self.remaining[1..];
            if self.window() < window {
                let mut end = 2;
                while end < self.remaining.len() && word(&self.remaining[end - 1], 8) < window {
                    end *= 2;
                }
                let offset = self.remaining[..end.min(self.remaining.len())]
                    .partition_point(|b| word(b, 8) < window);
                self.remaining = &self.remaining[offset..];
            }
        }
    }

    fn take(&mut self) -> Block {
        let (head, rest) = self.remaining.split_first().expect("cursor at current window");
        self.remaining = rest;
        Block {
            docs: wide(head, 0),
            window: word(head, 8),
            scores: word(head, 12),
            max: score(head, 16),
        }
    }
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
            raw.len() >= HEADER && &raw[..MAGIC.len()] == MAGIC && word(raw, 8) == reader.max_doc(),
            "invalid BM25 index header"
        );
        let offset = |start: usize, n: u32, unit: usize| {
            (n as usize).checked_mul(unit).and_then(|len| start.checked_add(len))
                .context("BM25 index section exceeds address space")
        };
        let keys = offset(HEADER, word(raw, 12), TERM)?;
        let blocks = offset(keys, word(raw, 16), 1)?;
        let scores = offset(blocks, word(raw, 20), BLOCK)?;
        ensure!(raw.len() == offset(scores, word(raw, 24), 4)?, "invalid BM25 index length");
        Ok(Some(Self { bytes, keys, blocks, scores, max_doc: reader.max_doc() }))
    }

    fn cursor(&self, term: &[u8], hash: u64, order: usize) -> Result<Option<Cursor<'_>>> {
        let raw = self.bytes.as_slice();
        let entries = raw[HEADER..self.keys].as_chunks::<TERM>().0;
        let first = entries.partition_point(|entry| wide(entry, 0) < hash);
        let blocks = raw[self.blocks..self.scores].as_chunks::<BLOCK>().0;
        let keys = &raw[self.keys..self.blocks];
        for entry in &entries[first..] {
            if wide(entry, 0) != hash {
                break;
            }
            let key = keys.get(word(entry, 8) as usize..word(entry, 12) as usize)
                .context("invalid BM25 term key")?;
            if key == term {
                let remaining = blocks.get(word(entry, 16) as usize..word(entry, 20) as usize)
                    .context("invalid BM25 block range")?;
                let max = score(entry, 28);
                ensure!(max.is_finite() && max >= 0.0, "invalid BM25 term maximum");
                return Ok(Some(Cursor { remaining, df: word(entry, 24), max, order }));
            }
        }
        Ok(None)
    }

    pub(super) fn retrieve(
        &self,
        terms: &[String],
        ordinal: u32,
        top: &mut Top<'_>,
    ) -> Result<()> {
        #[cfg(target_arch = "x86_64")]
        if std::arch::is_x86_feature_detected!("popcnt") && std::arch::is_x86_feature_detected!("bmi1")
        {
            // The runtime checks cover every extra feature used by this entry point.
            return unsafe { self.retrieve_x86(terms, ordinal, top) };
        }
        self.retrieve_inner(terms, ordinal, top)
    }

    #[cfg(target_arch = "x86_64")]
    #[target_feature(enable = "popcnt,bmi1")]
    unsafe fn retrieve_x86(&self, terms: &[String], ordinal: u32, top: &mut Top<'_>) -> Result<()> {
        self.retrieve_inner(terms, ordinal, top)
    }

    #[inline(always)]
    fn retrieve_inner(&self, terms: &[String], ordinal: u32, top: &mut Top<'_>) -> Result<()> {
        let mut cursors = [Cursor::EMPTY; MAX_QUERY_TOKENS];
        let mut len = 0;
        for (order, term) in terms.iter().enumerate() {
            if let Some(cursor) = self.cursor(term.as_bytes(), hash(term.as_bytes()), order)? {
                cursors[len] = cursor;
                len += 1;
            }
        }
        let cursors = &mut cursors[..len];
        cursors.sort_unstable_by(|a, b| a.max.total_cmp(&b.max).then_with(|| b.df.cmp(&a.df)));
        let mut prefix = [0.0; MAX_QUERY_TOKENS];
        let mut sum = 0.0;
        for (cursor, bound) in cursors.iter().zip(&mut prefix) {
            sum += cursor.max;
            *bound = sum;
        }
        let scores = self.bytes.as_slice()[self.scores..].as_chunks::<4>().0;
        if let [cursor] = cursors {
            return self.retrieve_single(cursor.remaining, scores, ordinal, top);
        }
        let order: [usize; MAX_QUERY_TOKENS] =
            std::array::from_fn(|i| cursors.iter().position(|c| c.order == i).unwrap_or(len));
        let mut essential = 0;
        let mut required = None;
        let mut last_threshold = f32::NEG_INFINITY;
        let mut active = [Block::default(); MAX_QUERY_TOKENS];
        loop {
            // Allow for both the bound sum and the query sum rounding in f32.
            let threshold = top.threshold() * (1.0 - top.slack);
            while essential < len && prefix[essential] < threshold {
                essential += 1;
            }
            if threshold > last_threshold {
                required = cursors
                    .iter()
                    .enumerate()
                    .filter(|(_, cursor)| sum - cursor.max < threshold)
                    .min_by_key(|(_, cursor)| cursor.df)
                    .map(|(i, _)| i);
                last_threshold = threshold;
            }
            let window = if let Some(i) = required {
                cursors[i].window()
            } else {
                cursors[essential..].iter().map(|c| c.window()).min().unwrap_or(u32::MAX)
            };
            if window == u32::MAX {
                return Ok(());
            }
            ensure!(window <= self.max_doc / DOCS as u32, "invalid BM25 document window");
            let mut bound = 0.0;
            let mut candidates = 0;
            let mut largest = 0.0f32;
            let mut second = 0.0f32;
            let mut one = 0;
            let mut two = 0;
            let mut three = 0;
            for (i, cursor) in cursors.iter_mut().enumerate() {
                cursor.seek(window);
                if cursor.window() == window {
                    let block = cursor.take();
                    active[i] = block;
                    bound += block.max;
                    second = second.max(largest.min(block.max));
                    largest = largest.max(block.max);
                    three |= two & block.docs;
                    two |= one & block.docs;
                    one |= block.docs;
                    if i >= essential {
                        candidates |= block.docs;
                    }
                } else {
                    active[i] = Block::default();
                }
            }
            if bound < threshold {
                continue;
            }
            if largest < threshold {
                candidates &= if largest + second < threshold { three } else { two };
            }
            for block in &active[..len] {
                if bound - block.max < threshold {
                    candidates &= block.docs;
                }
            }
            if candidates == 0 {
                continue;
            }
            let mut totals = [0.0f32; DOCS];
            let mut twice = 0;
            let mut three = 0;
            let mut seen = 0;
            for &i in &order[..terms.len()] {
                if i == len {
                    continue;
                }
                let block = active[i];
                let mut matched = block.docs & candidates;
                if matched == 0 {
                    continue;
                }
                three |= twice & matched;
                twice |= seen & matched;
                seen |= matched;
                let values = scores
                    .get(block.scores as usize..block.scores as usize + block.docs.count_ones() as usize)
                    .context("invalid BM25 score range")?;
                while matched != 0 {
                    let bit = matched.trailing_zeros() as usize;
                    matched &= matched - 1;
                    let rank = (block.docs & ((1 << bit) - 1)).count_ones() as usize;
                    totals[bit] += f32::from_le_bytes(values[rank]);
                }
            }
            while candidates != 0 {
                let bit = candidates.trailing_zeros() as usize;
                candidates &= candidates - 1;
                let doc = window * DOCS as u32 + bit as u32;
                let value = totals[bit];
                ensure!(doc < self.max_doc && value.is_finite() && value >= 0.0,
                        "invalid BM25 posting");
                if value >= threshold {
                    top.offer(value, DocAddress::new(ordinal, doc), three & (1 << bit) != 0);
                }
            }
        }
    }

    #[inline(always)]
    fn retrieve_single(
        &self,
        blocks: &[[u8; BLOCK]],
        scores: &[[u8; 4]],
        ordinal: u32,
        top: &mut Top<'_>,
    ) -> Result<()> {
        for block in blocks {
            // An earlier segment or document already wins any equal-score tie here.
            let max = score(block, 16);
            if max < top.threshold() * (1.0 - top.slack)
                || (top.slack == 2.0 * f32::EPSILON && max == top.threshold() && top.len == top.entries.len()) {
                continue;
            }
            let mut mask = wide(block, 0);
            let window = word(block, 8);
            ensure!(window <= self.max_doc / DOCS as u32, "invalid BM25 document window");
            let start = word(block, 12) as usize;
            let values = scores.get(start..).and_then(|tail| tail.get(..mask.count_ones() as usize))
                .context("invalid BM25 score range")?;
            for value in values {
                let doc = window * DOCS as u32 + mask.trailing_zeros();
                mask &= mask - 1;
                let score = f32::from_le_bytes(*value);
                ensure!(doc < self.max_doc && score.is_finite() && score >= 0.0,
                        "invalid BM25 posting");
                if score >= top.threshold() * (1.0 - top.slack) {
                    top.offer(score, DocAddress::new(ordinal, doc), false);
                }
            }
        }
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub(super) struct Candidate {
    hit: Hit,
    reorderable: bool,
}

impl Candidate {
    pub(super) const EMPTY: Self = Self {
        hit: (0.0, DocAddress { segment_ord: 0, doc_id: 0 }),
        reorderable: false,
    };
}

pub(super) struct Top<'a> {
    entries: &'a mut [Candidate],
    len: usize,
    discarded_exact: f32,
    discarded_rounded: f32,
    slack: f32,
}

impl<'a> Top<'a> {
    pub(super) fn new(entries: &'a mut [Candidate], terms: usize) -> Self {
        Self {
            entries, len: 0, discarded_exact: 0.0, discarded_rounded: 0.0,
            slack: 2.0 * f32::EPSILON * terms as f32,
        }
    }

    fn threshold(&self) -> f32 {
        if self.len == self.entries.len() { self.entries[self.len - 1].hit.0 } else { 0.0 }
    }

    fn offer(&mut self, score: f32, address: DocAddress, reorderable: bool) {
        let entry = Candidate { hit: (score, address), reorderable };
        if self.len == self.entries.len() {
            let last = self.entries[self.len - 1];
            if score < last.hit.0 || (score == last.hit.0 && address >= last.hit.1) {
                self.discard(entry);
                return;
            }
            self.discard(last);
        }
        let index = self.entries[..self.len].partition_point(|other| {
            other.hit.0 > score || (other.hit.0 == score && other.hit.1 < address)
        });
        let end = self.len.min(self.entries.len() - 1);
        self.entries.copy_within(index..end, index + 1);
        self.entries[index] = entry;
        self.len = (self.len + 1).min(self.entries.len());
    }

    fn discard(&mut self, entry: Candidate) {
        if entry.reorderable {
            self.discarded_rounded = self.discarded_rounded.max(entry.hit.0);
        } else {
            self.discarded_exact = self.discarded_exact.max(entry.hit.0);
        }
    }

    pub(super) fn definitive(&self) -> bool {
        let hits = &self.entries[..self.len];
        let separated = |left: Candidate, right: f32, may_round: bool| {
            !(left.reorderable || may_round) || left.hit.0 * (1.0 - self.slack) > right
        };
        hits.windows(2).all(|pair| {
            let [left, right] = [pair[0], pair[1]];
            separated(left, right.hit.0 * (1.0 + self.slack), right.reorderable)
        }) && hits.last().is_none_or(|last| {
            (self.discarded_exact == 0.0 || separated(*last, self.discarded_exact, false))
                && (self.discarded_rounded == 0.0
                    || separated(*last, self.discarded_rounded * (1.0 + self.slack), true))
        })
    }

    pub(super) fn hits(&self) -> impl Iterator<Item = Hit> + '_ {
        self.entries[..self.len].iter().map(|entry| entry.hit)
    }
}
