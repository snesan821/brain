mod rerank;
mod scored;

use std::{
    path::{Path, PathBuf},
    sync::LazyLock,
};

use anyhow::{Context, Result};
use tantivy::{
    Index, IndexReader, ReloadPolicy, Searcher, Term,
    collector::TopDocs,
    columnar::BytesColumn,
    directory::MmapDirectory,
    doc,
    fastfield::Column,
    query::{BooleanQuery, Occur, TermQuery},
    schema::{FAST, Field, IndexRecordOption, Schema, TextFieldIndexing, TextOptions, Value},
    tokenizer::{
        Language, LowerCaser, Stemmer, StopWordFilter, TextAnalyzer, Token, TokenStream, Tokenizer,
    },
};
use unicode_segmentation::UnicodeSegmentation;

const TEXT: &str = "body";
const RERANK_WORDS: &str = "rerank_words";
const ID: &str = "passage_id";
const ANALYZER: &str = "brain_english";
const MAX_QUERY_TOKENS: usize = 64;

static ANALYZER_IMPL: LazyLock<TextAnalyzer> = LazyLock::new(|| {
    TextAnalyzer::builder(Words::default())
        .filter(LowerCaser)
        .filter(StopWordFilter::new(Language::English).expect("English stop words"))
        .filter(Stemmer::new(Language::English))
        .build()
});

#[derive(Clone, Default)]
struct Words {
    token: Token,
}

struct WordStream<'a> {
    words: unicode_segmentation::UWordBoundIndices<'a>,
    token: &'a mut Token,
}

impl Tokenizer for Words {
    type TokenStream<'a> = WordStream<'a>;

    fn token_stream<'a>(&'a mut self, text: &'a str) -> Self::TokenStream<'a> {
        self.token.reset();
        WordStream {
            words: text.split_word_bound_indices(),
            token: &mut self.token,
        }
    }
}

impl TokenStream for WordStream<'_> {
    fn advance(&mut self) -> bool {
        for (start, word) in self.words.by_ref() {
            if word.len() > 255 || !word.chars().any(char::is_alphanumeric) {
                continue;
            }
            self.token.position = self.token.position.wrapping_add(1);
            self.token.offset_from = start;
            self.token.offset_to = start + word.len();
            self.token.text.clear();
            let token = word
                .strip_suffix(['s', 'S'])
                .and_then(|stem| stem.strip_suffix(['\'', '’', '＇']))
                .unwrap_or(word);
            self.token.text.push_str(token);
            return true;
        }
        false
    }

    fn token(&self) -> &Token {
        self.token
    }

    fn token_mut(&mut self) -> &mut Token {
        self.token
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Ranked {
    pub id: u64,
    pub score: f32,
}

pub struct Builder {
    writer: tantivy::IndexWriter,
    directory: PathBuf,
    index: Index,
    body: Field,
    passage_id: Field,
    rerank_words: Field,
}

impl Builder {
    pub fn create(directory: &Path) -> Result<Self> {
        let mut schema = Schema::builder();
        let body = schema.add_text_field(
            TEXT,
            TextOptions::default().set_stored().set_indexing_options(
                TextFieldIndexing::default()
                    .set_tokenizer(ANALYZER)
                    .set_index_option(IndexRecordOption::WithFreqs),
            ),
        );
        let passage_id = schema.add_u64_field(ID, FAST);
        let rerank_words = schema.add_bytes_field(RERANK_WORDS, FAST);
        let index = Index::create_in_dir(directory, schema.build())?;
        index.tokenizers().register(ANALYZER, ANALYZER_IMPL.clone());
        // One writer preserves the input order within each segment.
        let writer = index.writer_with_num_threads(1, 96_000_000)?;
        Ok(Self {
            writer,
            directory: directory.to_owned(),
            index,
            body,
            passage_id,
            rerank_words,
        })
    }

    pub fn add(&self, id: u64, text: &str) -> Result<()> {
        let words = terms(text).join("\0");
        self.writer.add_document(doc!(
            self.passage_id => id,
            self.body => text,
            self.rerank_words => words.into_bytes(),
        ))?;
        Ok(())
    }

    pub fn commit(mut self) -> Result<()> {
        self.writer.commit()?;
        self.writer.wait_merging_threads()?;
        let reader: IndexReader = self
            .index
            .reader_builder()
            .reload_policy(ReloadPolicy::Manual)
            .try_into()?;
        for segment in reader.searcher().segment_readers() {
            rerank::build(&self.directory, segment, RERANK_WORDS)?;
        }
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub struct Lexical {
    pub candidates: usize,
    pub phrase_weight: f32,
}

impl Lexical {
    pub const BM25: Self = Self {
        candidates: 0,
        phrase_weight: 0.0,
    };
}

impl Default for Lexical {
    fn default() -> Self {
        Self {
            candidates: 24,
            phrase_weight: 0.035,
        }
    }
}

pub fn has_mapped_rerank(directory: &Path) -> bool {
    Index::open_in_dir(directory).is_ok_and(|index| {
        let schema = index.schema();
        schema
            .get_field(RERANK_WORDS)
            .is_ok_and(|field| schema.get_field_entry(field).is_fast())
            && index.searchable_segment_ids().is_ok_and(|segments| {
                segments
                    .into_iter()
                    .all(|segment| directory.join(rerank::name(segment)).is_file())
            })
    })
}

pub fn has_scored_bm25(directory: &Path) -> bool {
    Index::open_in_dir(directory).is_ok_and(|index| {
        index.searchable_segment_ids().is_ok_and(|segments| {
            segments.into_iter().all(|segment| {
                directory.join(scored::name(segment)).is_file()
                    || directory.join(scored::legacy_name(segment)).is_file()
            })
        })
    })
}

enum RerankTokens {
    Mapped(rerank::Passages),
    Column(BytesColumn),
    StoredPassage,
}

pub struct Keyword {
    searcher: Searcher,
    ids: Vec<Column<u64>>,
    body: Field,
    rerank_tokens: Vec<RerankTokens>,
    scored: Option<Vec<scored::Segment>>,
    simd_scores: bool,
}

/// Build the scored posting lists for an immutable keyword snapshot.
pub fn build_scored_bm25(directory: &Path) -> Result<()> {
    let index = Index::open_in_dir(directory)?;
    let reader: IndexReader = index
        .reader_builder()
        .reload_policy(ReloadPolicy::Manual)
        .try_into()?;
    scored::build(
        directory,
        &reader.searcher(),
        index.schema().get_field(TEXT)?,
    )
}

impl Keyword {
    pub fn open(directory: &Path) -> Result<Self> {
        Self::open_with_backend(directory, false, false)
    }

    pub fn open_scored_bm25(directory: &Path) -> Result<Self> {
        Self::open_with_backend(directory, true, false)
    }

    /// Use observed score bounds to skip postings in single-term ranges.
    pub fn open_pruned_bm25(directory: &Path) -> Result<Self> {
        Self::open_with_backend(directory, true, true)
    }

    fn open_with_backend(directory: &Path, scored_bm25: bool, prune: bool) -> Result<Self> {
        let index = Index::open_in_dir(directory)?;
        let body = index.schema().get_field(TEXT)?;
        let reader: IndexReader = index
            .reader_builder()
            .reload_policy(ReloadPolicy::Manual)
            .try_into()?;
        let searcher = reader.searcher();
        let ids = searcher
            .segment_readers()
            .iter()
            .map(|segment| segment.fast_fields().u64(ID))
            .collect::<tantivy::Result<_>>()?;
        let directory = MmapDirectory::open(directory)?;
        let scored = if scored_bm25 {
            Some(
                searcher
                    .segment_readers()
                    .iter()
                    .map(|reader| {
                        scored::Segment::open(&directory, reader, prune)?
                            .context("scored BM25 index missing")
                    })
                    .collect::<Result<_>>()?,
            )
        } else {
            None
        };
        let rerank_tokens = searcher
            .segment_readers()
            .iter()
            .map(|reader| {
                if let Some(mapped) = rerank::Passages::open(&directory, reader)? {
                    return Ok(RerankTokens::Mapped(mapped));
                }
                Ok(reader
                    .fast_fields()
                    .bytes(RERANK_WORDS)?
                    .map_or(RerankTokens::StoredPassage, RerankTokens::Column))
            })
            .collect::<Result<_>>()?;
        Ok(Self {
            searcher,
            ids,
            body,
            rerank_tokens,
            scored,
            simd_scores: false,
        })
    }

    /// Compare four stored scores at once in single-term ranges of the scored index.
    pub fn with_simd_scores(mut self, enabled: bool) -> Self {
        self.simd_scores = enabled;
        self
    }

    fn bm25(&self, terms: &[String], pool: usize) -> Result<Vec<scored::Hit>> {
        if let Some(segments) = &self.scored {
            let mut local = [(0.0, 0); 128];
            let mut large;
            let scratch = if 2 * pool <= local.len() {
                &mut local[..2 * pool]
            } else {
                large = vec![(0.0, 0); 2 * pool];
                &mut large
            };
            let mut top: Vec<scored::Hit> = Vec::with_capacity(pool);
            for (segment, reader) in segments.iter().enumerate() {
                for &(score, doc) in reader.retrieve(terms, scratch, self.simd_scores)? {
                    let address = tantivy::DocAddress::new(segment as u32, doc);
                    let index = top.partition_point(|&hit| {
                        hit.0 > score || (hit.0 == score && hit.1 < address)
                    });
                    if index == pool {
                        break;
                    }
                    if top.len() == pool {
                        top.pop();
                    }
                    top.insert(index, (score, address));
                }
            }
            return Ok(top);
        }
        let clauses = terms
            .iter()
            .map(|token| {
                let term = Term::from_field_text(self.body, token);
                (
                    Occur::Should,
                    Box::new(TermQuery::new(term, IndexRecordOption::WithFreqs)) as Box<_>,
                )
            })
            .collect();
        let hits = self
            .searcher
            .search(&BooleanQuery::new(clauses), &TopDocs::with_limit(pool))?;
        Ok(hits)
    }

    pub fn search(&self, text: &str, limit: usize) -> Result<Vec<Ranked>> {
        self.search_with(text, limit, Lexical::default())
    }

    pub fn search_with(&self, text: &str, limit: usize, config: Lexical) -> Result<Vec<Ranked>> {
        self.search_profiled(text, limit, config, |_| {})
    }

    #[doc(hidden)]
    pub fn search_profiled(
        &self,
        text: &str,
        limit: usize,
        config: Lexical,
        mut checkpoint: impl FnMut(&'static str),
    ) -> Result<Vec<Ranked>> {
        let terms = terms(text);
        checkpoint("analysis");
        let rerank = config.phrase_weight != 0.0 && terms.len() > 1;
        if terms.is_empty() || limit == 0 {
            return Ok(Vec::new());
        }
        let pool = if rerank {
            limit.max(config.candidates)
        } else {
            limit
        };
        let hits = self.bm25(&terms, pool)?;
        checkpoint("bm25");
        let max = hits.first().map_or(1.0, |hit| hit.0.max(f32::MIN_POSITIVE));
        let query = rerank.then(|| query_bigrams(&terms));
        let mut analyzer = rerank.then(|| ANALYZER_IMPL.clone());
        let mut previous = String::new();
        let mut encoded = Vec::new();
        let mut ranked = hits
            .into_iter()
            .map(|(score, address)| {
                let id = self.ids[address.segment_ord as usize]
                    .first(address.doc_id)
                    .context("missing passage ID")?;
                checkpoint("ids");
                let score = if let Some((query, analyzer)) = query.as_ref().zip(analyzer.as_mut()) {
                    let ordinal = address.segment_ord as usize;
                    let coverage = match &self.rerank_tokens[ordinal] {
                        RerankTokens::Mapped(passages) => {
                            let words = passages.get(address.doc_id)?;
                            checkpoint("passage_fetch");
                            encoded_coverage(query, words)
                        }
                        RerankTokens::Column(column) => {
                            let ord = column
                                .ords()
                                .first(address.doc_id)
                                .context("missing rerank tokens")?;
                            anyhow::ensure!(
                                column.ord_to_bytes(ord, &mut encoded)?,
                                "invalid rerank token ordinal"
                            );
                            checkpoint("passage_fetch");
                            encoded_coverage(query, &encoded)
                        }
                        RerankTokens::StoredPassage => {
                            let document: tantivy::TantivyDocument = self.searcher.doc(address)?;
                            let body = document
                                .get_first(self.body)
                                .and_then(|value| value.as_str())
                                .context("missing passage body")?;
                            checkpoint("passage_fetch");
                            bigram_coverage(query, body, analyzer, &mut previous)
                        }
                    };
                    checkpoint("bigram_coverage");
                    (1.0 - config.phrase_weight) * score / max + config.phrase_weight * coverage
                } else {
                    score
                };
                Ok(Ranked { id, score })
            })
            .collect::<Result<Vec<_>>>()?;
        if rerank {
            ranked.sort_by(|a, b| b.score.total_cmp(&a.score));
            ranked.truncate(limit);
        }
        checkpoint("sort");
        Ok(ranked)
    }
}

struct QueryBigrams<'a> {
    pairs: Vec<(&'a str, &'a str)>,
    first_bytes: u64,
}

fn first_byte_bit(word: &[u8]) -> u64 {
    word.first().map_or(0, |byte| 1 << (byte & 63))
}

fn query_bigrams(words: &[String]) -> QueryBigrams<'_> {
    let mut bigrams: Vec<_> = words
        .windows(2)
        .map(|pair| (pair[0].as_str(), pair[1].as_str()))
        .collect();
    bigrams.sort_unstable();
    bigrams.dedup();
    let first_bytes = bigrams.iter().fold(0, |bits, (first, _)| {
        bits | first_byte_bit(str::as_bytes(first))
    });
    QueryBigrams {
        pairs: bigrams,
        first_bytes,
    }
}

fn encoded_coverage(query: &QueryBigrams<'_>, encoded: &[u8]) -> f32 {
    let mut words = encoded.split(|byte| *byte == 0);
    let mut previous = words.next().unwrap_or_default();
    let mut matched = 0u64;
    let complete = (1 << query.pairs.len()) - 1;
    for current in words {
        if first_byte_bit(previous) & query.first_bytes != 0
            && let Ok(index) = query.pairs.binary_search_by(|(first, second)| {
                (str::as_bytes(first), str::as_bytes(second)).cmp(&(previous, current))
            })
        {
            matched |= 1 << index;
            if matched == complete {
                return 1.0;
            }
        }
        previous = current;
    }
    matched.count_ones() as f32 / query.pairs.len() as f32
}

fn bigram_coverage(
    query: &QueryBigrams<'_>,
    text: &str,
    analyzer: &mut TextAnalyzer,
    previous: &mut String,
) -> f32 {
    previous.clear();
    let mut stream = analyzer.token_stream(text);
    let mut matched = 0u64;
    let complete = (1 << query.pairs.len()) - 1;
    for _ in 0..MAX_QUERY_TOKENS {
        if !stream.advance() {
            break;
        }
        let current = stream.token().text.as_str();
        if let Ok(index) = query.pairs.binary_search(&(previous.as_str(), current)) {
            matched |= 1 << index;
            if matched == complete {
                return 1.0;
            }
        }
        previous.clear();
        previous.push_str(current);
    }
    matched.count_ones() as f32 / query.pairs.len() as f32
}

pub fn analyze(text: &str, limit: usize) -> Vec<String> {
    let mut analyzer = ANALYZER_IMPL.clone();
    let mut stream = analyzer.token_stream(text);
    let mut terms = Vec::new();
    while terms.len() < limit && stream.advance() {
        terms.push(stream.token().text.clone());
    }
    terms
}

fn terms(text: &str) -> Vec<String> {
    analyze(text, MAX_QUERY_TOKENS)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preanalyzed_bigrams_match_the_streaming_fallback() {
        let mut analyzer = ANALYZER_IMPL.clone();
        let mut previous = String::new();
        for (query, passage) in [
            ("dog cat dog cat", "Cats and dogs, cats and dogs"),
            ("naïve fox", "A naïve fox’s den"),
            ("cat dog", ""),
            ("cat dog", "cats dog"),
            ("cat dog", "dogs cats"),
        ] {
            let terms = terms(query);
            let bigrams = query_bigrams(&terms);
            let encoded = super::terms(passage).join("\0");
            assert_eq!(
                encoded_coverage(&bigrams, encoded.as_bytes()),
                bigram_coverage(&bigrams, passage, &mut analyzer, &mut previous)
            );
        }
        let passage = format!("{}dog", "cat ".repeat(MAX_QUERY_TOKENS));
        let terms = terms("cat dog");
        let bigrams = query_bigrams(&terms);
        let encoded = super::terms(&passage).join("\0");
        assert_eq!(encoded_coverage(&bigrams, encoded.as_bytes()), 0.0);
        assert_eq!(
            bigram_coverage(&bigrams, &passage, &mut analyzer, &mut previous),
            0.0
        );
    }

    #[test]
    fn keyword_ranking_matches_across_rerank_formats() -> Result<()> {
        let old = tempfile::tempdir()?;
        let new = tempfile::tempdir()?;
        let mut schema = Schema::builder();
        let body = schema.add_text_field(
            TEXT,
            TextOptions::default().set_stored().set_indexing_options(
                TextFieldIndexing::default()
                    .set_tokenizer(ANALYZER)
                    .set_index_option(IndexRecordOption::WithFreqs),
            ),
        );
        let id = schema.add_u64_field(ID, FAST);
        let index = Index::create_in_dir(old.path(), schema.build())?;
        index.tokenizers().register(ANALYZER, ANALYZER_IMPL.clone());
        let mut writer = index.writer_with_num_threads(1, 15_000_000)?;
        let builder = Builder::create(new.path())?;
        for (key, text) in [
            (1u64, "are foxes cunning"),
            (2, "cunning fox cunning fox"),
            (3, "fox hunting"),
            (4, "the"),
        ] {
            writer.add_document(doc!(id => key, body => text))?;
            builder.add(key, text)?;
        }
        writer.commit()?;
        writer.wait_merging_threads()?;
        builder.commit()?;
        assert!(!has_mapped_rerank(old.path()));
        assert!(has_mapped_rerank(new.path()));
        let queries = ["cunning fox", "fox hunting", "cunning", "the", ""];
        let old = Keyword::open(old.path())?;
        let mapped = Keyword::open(new.path())?;
        let expected = queries
            .iter()
            .map(|query| mapped.search(query, 3))
            .collect::<Result<Vec<_>>>()?;
        let segments = mapped
            .searcher
            .segment_readers()
            .iter()
            .map(|segment| segment.segment_id())
            .collect::<Vec<_>>();
        drop(mapped);
        for segment in segments {
            std::fs::remove_file(new.path().join(rerank::name(segment)))?;
        }
        assert!(!has_mapped_rerank(new.path()));
        let column = Keyword::open(new.path())?;
        for (query, expected) in queries.into_iter().zip(expected) {
            assert_eq!(old.search(query, 3)?, expected);
            assert_eq!(column.search(query, 3)?, expected);
        }
        Ok(())
    }

    #[test]
    fn pruned_pivots_preserve_scores_across_sparse_and_dense_blocks() -> Result<()> {
        let directory = tempfile::tempdir()?;
        let builder = Builder::create(directory.path())?;
        // Equal-frequency sparse lists cross multiple blocks and periodically
        // share a document with the dense prefix. Reverse the external IDs.
        for doc in 0..8192 {
            let mut text = String::from("deer ");
            for (term, period, offset) in [
                ("hare ", 3, 0),
                ("goat ", 5, 0),
                ("bear ", 7, 1),
                ("finch ", 32, 0),
                ("raven ", 32, 3),
                ("fox ", 29, 0),
            ] {
                if doc % period == offset {
                    text.push_str(term);
                }
            }
            builder.add(8192 - doc, &text)?;
        }
        builder.commit()?;
        build_scored_bm25(directory.path())?;
        let reference = Keyword::open(directory.path())?;
        let pruned = Keyword::open_pruned_bm25(directory.path())?.with_simd_scores(true);
        for query in [
            "raven finch fox",
            "hare deer bear goat raven finch fox",
            "raven goat bear raven deer finch",
            "hare finch raven fox unknown",
        ] {
            for limit in [1, 11, 32] {
                let bits = |hit: &Ranked| (hit.id, hit.score.to_bits());
                let expected = reference.search_with(query, limit, Lexical::BM25)?;
                let actual = pruned.search_with(query, limit, Lexical::BM25)?;
                assert!(
                    actual.iter().map(bits).eq(expected.iter().map(bits)),
                    "{query} at {limit}"
                );
            }
        }
        Ok(())
    }

    #[test]
    fn scored_index_preserves_bm25_and_keyword_scores() -> Result<()> {
        let directory = tempfile::tempdir()?;
        let mut builder = Builder::create(directory.path())?;
        builder
            .writer
            .set_merge_policy(Box::new(tantivy::merge_policy::NoMergePolicy));
        let mut state = 42u64;
        let vocabulary = ["ant", "bear", "crow", "deer", "emu", "fox", "goat", "hare"];
        for doc in 0..6_500 {
            if doc == 3_000 {
                builder.writer.commit()?;
            }
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            let mut text = String::new();
            for (index, word) in vocabulary.iter().enumerate() {
                for _ in 0..((state >> (index * 4)) & 3) {
                    text.push_str(word);
                    text.push(' ');
                }
            }
            // Passage IDs are deliberately unrelated to the document-order tie breaker.
            builder.add(6_500 - doc, &text)?;
        }
        builder.commit()?;
        assert!(Keyword::open_scored_bm25(directory.path()).is_err());
        build_scored_bm25(directory.path())?;
        let reference = Keyword::open(directory.path())?;
        assert_eq!(reference.searcher.segment_readers().len(), 2);
        let scored = Keyword::open_scored_bm25(directory.path())?;
        let pruned = Keyword::open_pruned_bm25(directory.path())?;
        let simd = Keyword::open_scored_bm25(directory.path())?.with_simd_scores(true);
        let combined = Keyword::open_pruned_bm25(directory.path())?.with_simd_scores(true);
        for query in [
            "",
            "the",
            "unknown",
            "ant",
            "bear fox",
            "bear unknown fox",
            "bear fox bear",
            "hare goat ant deer emu",
            "hare goat ant deer emu fox bear crow",
            &"ant bear ".repeat(45),
        ] {
            for limit in [0, 1, 10, 24, 65, 200] {
                for config in [Lexical::BM25, Lexical::default()] {
                    let expected = reference.search_with(query, limit, config)?;
                    let bits = |hit: &Ranked| (hit.id, hit.score.to_bits());
                    for engine in [&scored, &pruned, &simd, &combined] {
                        let result = engine.search_with(query, limit, config)?;
                        assert!(
                            result.iter().map(bits).eq(expected.iter().map(bits)),
                            "{query} at {limit}",
                        );
                    }
                }
            }
        }
        let segment = &reference.searcher.segment_readers()[0];
        let path = directory.path().join(scored::name(segment.segment_id()));
        drop(scored);
        drop(pruned);
        drop(simd);
        drop(combined);
        std::fs::OpenOptions::new()
            .write(true)
            .open(path)?
            .set_len(12)?;
        assert!(Keyword::open_scored_bm25(directory.path()).is_err());
        Ok(())
    }
}
