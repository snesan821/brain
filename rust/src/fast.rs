use std::{path::Path, sync::LazyLock};

use anyhow::{Context, Result};
use tantivy::{
    Index, IndexReader, ReloadPolicy, Searcher, Term,
    collector::TopDocs,
    columnar::BytesColumn,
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

pub fn has_rerank_column(directory: &Path) -> bool {
    Index::open_in_dir(directory).is_ok_and(|index| {
        let schema = index.schema();
        schema
            .get_field(RERANK_WORDS)
            .is_ok_and(|field| schema.get_field_entry(field).is_fast())
    })
}

pub struct Keyword {
    searcher: Searcher,
    ids: Vec<Column<u64>>,
    body: Field,
    rerank_words: Vec<Option<BytesColumn>>,
}

impl Keyword {
    pub fn open(directory: &Path) -> Result<Self> {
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
        let rerank_words = searcher
            .segment_readers()
            .iter()
            .map(|segment| segment.fast_fields().bytes(RERANK_WORDS))
            .collect::<tantivy::Result<_>>()?;
        Ok(Self {
            searcher,
            ids,
            body,
            rerank_words,
        })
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
        let pool = if rerank {
            limit.max(config.candidates)
        } else {
            limit
        };
        let hits = self
            .searcher
            .search(&BooleanQuery::new(clauses), &TopDocs::with_limit(pool))?;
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
                    let coverage =
                        if let Some(column) = &self.rerank_words[address.segment_ord as usize] {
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
                        } else {
                            let document: tantivy::TantivyDocument = self.searcher.doc(address)?;
                            let body = document
                                .get_first(self.body)
                                .and_then(|value| value.as_str())
                                .context("missing passage body")?;
                            checkpoint("passage_fetch");
                            bigram_coverage(query, body, analyzer, &mut previous)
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

fn query_bigrams(words: &[String]) -> Vec<(&str, &str)> {
    let mut bigrams: Vec<_> = words
        .windows(2)
        .map(|pair| (pair[0].as_str(), pair[1].as_str()))
        .collect();
    bigrams.sort_unstable();
    bigrams.dedup();
    bigrams
}

fn encoded_coverage(query: &[(&str, &str)], encoded: &[u8]) -> f32 {
    let mut words = encoded.split(|byte| *byte == 0);
    let mut previous = words.next().unwrap_or_default();
    let mut matched = 0u64;
    for current in words {
        if let Ok(index) = query.binary_search_by(|(first, second)| {
            (str::as_bytes(first), str::as_bytes(second)).cmp(&(previous, current))
        }) {
            matched |= 1 << index;
        }
        previous = current;
    }
    matched.count_ones() as f32 / query.len() as f32
}

fn bigram_coverage(
    query: &[(&str, &str)],
    text: &str,
    analyzer: &mut TextAnalyzer,
    previous: &mut String,
) -> f32 {
    previous.clear();
    let mut stream = analyzer.token_stream(text);
    let mut matched = 0u64;
    for _ in 0..MAX_QUERY_TOKENS {
        if !stream.advance() {
            break;
        }
        let current = stream.token().text.as_str();
        if let Ok(index) = query.binary_search(&(previous.as_str(), current)) {
            matched |= 1 << index;
        }
        previous.clear();
        previous.push_str(current);
    }
    matched.count_ones() as f32 / query.len() as f32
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
    fn old_keyword_snapshot_ranks_like_the_new_column() -> Result<()> {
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
        assert!(!has_rerank_column(old.path()));
        assert!(has_rerank_column(new.path()));
        let old = Keyword::open(old.path())?;
        let new = Keyword::open(new.path())?;
        for query in ["cunning fox", "fox hunting", "cunning", "the", ""] {
            assert_eq!(old.search(query, 3)?, new.search(query, 3)?);
        }
        Ok(())
    }
}
