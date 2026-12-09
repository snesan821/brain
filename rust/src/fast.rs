use std::{collections::HashSet, path::Path, sync::LazyLock};

use anyhow::{Context, Result};
use tantivy::{
    Index, IndexReader, ReloadPolicy, Searcher, Term,
    collector::TopDocs,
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
        let index = Index::create_in_dir(directory, schema.build())?;
        index.tokenizers().register(ANALYZER, ANALYZER_IMPL.clone());
        // One writer preserves the input order within each segment.
        let writer = index.writer_with_num_threads(1, 96_000_000)?;
        Ok(Self {
            writer,
            body,
            passage_id,
        })
    }

    pub fn add(&self, id: u64, text: &str) -> Result<()> {
        self.writer.add_document(doc!(
            self.passage_id => id,
            self.body => text,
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

pub struct Keyword {
    searcher: Searcher,
    ids: Vec<Column<u64>>,
    body: Field,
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
        Ok(Self {
            searcher,
            ids,
            body,
        })
    }

    pub fn search(&self, text: &str, limit: usize) -> Result<Vec<Ranked>> {
        self.search_with(text, limit, Lexical::default())
    }

    pub fn search_with(&self, text: &str, limit: usize, config: Lexical) -> Result<Vec<Ranked>> {
        let terms = terms(text);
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
        let max = hits.first().map_or(1.0, |hit| hit.0.max(f32::MIN_POSITIVE));
        let query = rerank.then(|| {
            terms
                .windows(2)
                .map(|pair| (pair[0].as_str(), pair[1].as_str()))
                .collect()
        });
        let mut ranked = hits
            .into_iter()
            .map(|(score, address)| {
                let id = self.ids[address.segment_ord as usize]
                    .first(address.doc_id)
                    .context("missing passage ID")?;
                let score = if let Some(query) = &query {
                    let document: tantivy::TantivyDocument = self.searcher.doc(address)?;
                    let body = document
                        .get_first(self.body)
                        .and_then(|value| value.as_str())
                        .context("missing passage body")?;
                    (1.0 - config.phrase_weight) * score / max
                        + config.phrase_weight * bigram_coverage(query, body)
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
        Ok(ranked)
    }
}

fn bigram_coverage(query: &HashSet<(&str, &str)>, text: &str) -> f32 {
    let words = terms(text);
    let passage: HashSet<_> = words
        .windows(2)
        .map(|pair| (pair[0].as_str(), pair[1].as_str()))
        .collect();
    if query.is_empty() {
        0.0
    } else {
        query.intersection(&passage).count() as f32 / query.len() as f32
    }
}

fn terms(text: &str) -> Vec<String> {
    let mut analyzer = ANALYZER_IMPL.clone();
    let mut stream = analyzer.token_stream(text);
    let mut terms = Vec::new();
    while stream.advance() && terms.len() < MAX_QUERY_TOKENS {
        terms.push(stream.token().text.clone());
    }
    terms
}
