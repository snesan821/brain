use std::{collections::HashMap, fs, path::Path};

use anyhow::{Context, Result, anyhow, ensure};
use safetensors::{Dtype, SafeTensors};
use sha2::{Digest, Sha256};
use tokenizers::Tokenizer;
use usearch::{Index, IndexOptions, MetricKind, ScalarKind};

use crate::fast::{Keyword, Lexical, Ranked};

pub const MODEL: &str = "minishlab/potion-base-8M";
pub const DIM: usize = 256;
pub const VECTOR_FILE: &str = "passages.usearch";
const WEIGHTS_SHA256: &str = "f65d0f325faadc1e121c319e2faa41170d3fa07d8c89abd48ca5358d9a223de2";
const TOKENIZER_SHA256: &str = "e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50";

pub struct Encoder {
    tokenizer: Tokenizer,
    weights: Vec<f32>,
}

impl Encoder {
    pub fn open(directory: &Path) -> Result<Self> {
        let tokens = verified_file(directory, "tokenizer.json", TOKENIZER_SHA256)?;
        let mut tokenizer = Tokenizer::from_bytes(tokens).map_err(|error| anyhow!("{error}"))?;
        tokenizer.with_padding(None);
        tokenizer
            .with_truncation(None)
            .map_err(|error| anyhow!("{error}"))?;
        let weights = verified_file(directory, "model.safetensors", WEIGHTS_SHA256)?;
        let tensors = SafeTensors::deserialize(&weights)?;
        let tensor = tensors.tensor("embeddings")?;
        ensure!(
            tensor.dtype() == Dtype::F32 && tensor.shape().len() == 2 && tensor.shape()[1] == DIM,
            "unexpected embedding weight type or dimensions"
        );
        let weights = tensor
            .data()
            .as_chunks::<4>()
            .0
            .iter()
            .copied()
            .map(f32::from_le_bytes)
            .collect();
        Ok(Self { tokenizer, weights })
    }

    pub fn encode(&self, text: &str) -> Result<[f32; DIM]> {
        let tokens = self
            .tokenizer
            .encode(text, false)
            .map_err(|error| anyhow!("{error}"))?;
        let mut vector = [0.0; DIM];
        for &id in tokens.get_ids() {
            let row = id as usize * DIM;
            let weights = self
                .weights
                .get(row..row + DIM)
                .context("missing token weights")?;
            for (value, weight) in vector.iter_mut().zip(weights) {
                *value += weight;
            }
        }
        let norm = dot(&vector, &vector).sqrt();
        if norm > 0.0 {
            for value in &mut vector {
                *value /= norm;
            }
        }
        Ok(vector)
    }
}

fn verified_file(directory: &Path, name: &str, digest: &str) -> Result<Vec<u8>> {
    let path = directory.join(name);
    let bytes = fs::read(&path).with_context(|| format!("read {}", path.display()))?;
    ensure!(
        format!("{:x}", Sha256::digest(&bytes)) == digest,
        "{name} differs from the pinned Potion model"
    );
    Ok(bytes)
}

fn dot(left: &[f32; DIM], right: &[f32; DIM]) -> f32 {
    left.iter().zip(right).map(|(a, b)| a * b).sum()
}

pub struct Neighbors {
    index: Index,
}

impl Neighbors {
    pub fn create(count: usize, threads: usize) -> Result<Self> {
        let index = Index::new(&IndexOptions {
            dimensions: DIM,
            metric: MetricKind::Cos,
            quantization: ScalarKind::F16,
            connectivity: 16,
            expansion_add: 96,
            ..IndexOptions::default()
        })?;
        index.reserve_capacity_and_threads(count, threads)?;
        Ok(Self { index })
    }

    pub fn add(&self, id: u64, vector: &[f32; DIM]) -> Result<bool> {
        if dot(vector, vector) == 0.0 {
            return Ok(false);
        }
        self.index.add(id, vector)?;
        Ok(true)
    }

    pub fn save(&self, path: &Path) -> Result<()> {
        self.index
            .save(path.to_str().context("vector index path is not UTF-8")?)?;
        Ok(())
    }

    pub fn open(path: &Path, expansion: usize) -> Result<Self> {
        let index = Index::new(&IndexOptions::default())?;
        index.view(path.to_str().context("vector index path is not UTF-8")?)?;
        ensure!(
            index.dimensions() == DIM,
            "unexpected vector index dimensions"
        );
        index.change_expansion_search(expansion);
        Ok(Self { index })
    }

    fn search(&self, vector: &[f32; DIM], limit: usize) -> Result<Vec<Ranked>> {
        if dot(vector, vector) == 0.0 || limit == 0 || self.index.size() == 0 {
            return Ok(Vec::new());
        }
        let hits = self.index.search(vector, limit)?;
        Ok(hits
            .keys
            .into_iter()
            .zip(hits.distances)
            .map(|(id, distance)| Ranked {
                id,
                score: 1.0 - distance,
            })
            .collect())
    }

    fn similarity(&self, query: &[f32; DIM], id: u64) -> Result<f32> {
        let mut vector = [0.0; DIM];
        if self.index.get(id, &mut vector)? == 0 {
            return Ok(0.0);
        }
        Ok(dot(query, &vector) / dot(&vector, &vector).sqrt())
    }
}

pub const SEARCH_EXPANSION: usize = 64;

#[derive(Clone, Copy)]
pub struct Fusion {
    pub candidates: usize,
    pub dense_weight: f32,
    pub rank_weight: f32,
}

impl Default for Fusion {
    fn default() -> Self {
        Self {
            candidates: 32,
            dense_weight: 0.68,
            rank_weight: 0.0,
        }
    }
}

pub struct Hybrid<'a> {
    pub keyword: &'a Keyword,
    pub encoder: &'a Encoder,
    pub neighbors: &'a Neighbors,
}

#[derive(Clone, Copy, Default)]
struct Signal {
    lexical: f32,
    dense: f32,
    lexical_rank: f32,
    dense_rank: f32,
}

impl Hybrid<'_> {
    pub fn search(&self, text: &str, limit: usize, config: Fusion) -> Result<Vec<Ranked>> {
        let pool = limit.max(config.candidates);
        let lexical = self.keyword.search_with(text, pool, Lexical::BM25)?;
        let vector = self.encoder.encode(text)?;
        let dense = self.neighbors.search(&vector, pool)?;
        let max = lexical
            .first()
            .map_or(1.0, |hit| hit.score.max(f32::MIN_POSITIVE));
        let mut signals = HashMap::<u64, Signal>::with_capacity(lexical.len() + dense.len());

        for (rank, hit) in dense.into_iter().enumerate() {
            let signal = signals.entry(hit.id).or_default();
            signal.dense = hit.score;
            signal.dense_rank = 1.0 / (rank as f32 + 1.0);
        }
        for (rank, hit) in lexical.into_iter().enumerate() {
            let signal = signals.entry(hit.id).or_default();
            signal.lexical = hit.score / max;
            signal.lexical_rank = 1.0 / (rank as f32 + 1.0);
            if signal.dense_rank == 0.0 {
                signal.dense = self.neighbors.similarity(&vector, hit.id)?;
            }
        }
        let mut hits: Vec<_> = signals
            .into_iter()
            .map(|(id, signal)| {
                let score = (1.0 - config.dense_weight) * signal.lexical
                    + config.dense_weight * signal.dense
                    + config.rank_weight * (signal.lexical_rank + signal.dense_rank);
                Ranked { id, score }
            })
            .collect();
        hits.sort_unstable_by(|a, b| b.score.total_cmp(&a.score).then(a.id.cmp(&b.id)));
        hits.truncate(limit);
        Ok(hits)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quantized_snapshot_preserves_keys_and_cosine_rank() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let path = tmp.path().join(VECTOR_FILE);
        let neighbors = Neighbors::create(3, 1)?;
        let mut north = [0.0; DIM];
        let mut east = [0.0; DIM];
        north[0] = 1.0;
        east[1] = 1.0;
        assert!(neighbors.add(42, &north)?);
        assert!(neighbors.add(81, &east)?);
        assert!(!neighbors.add(100, &[0.0; DIM])?);
        neighbors.save(&path)?;
        let neighbors = Neighbors::open(&path, SEARCH_EXPANSION)?;
        assert_eq!(neighbors.search(&north, 3)?[0].id, 42);
        assert_eq!(neighbors.search(&east, 1)?[0].id, 81);
        assert_eq!(neighbors.similarity(&north, 81)?, 0.0);
        assert!(neighbors.search(&[0.0; DIM], 3)?.is_empty());
        Ok(())
    }
}
