use std::{
    fs::File,
    io::{BufWriter, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, ensure};
use tantivy::{
    DocId, SegmentReader,
    directory::{Directory, MmapDirectory, OwnedBytes},
    index::SegmentId,
};

const OFFSET_SIZE: usize = 8;

// Each segment contains max_doc + 1 little-endian offsets followed by the
// concatenated token bytes. Equal offsets represent an empty passage.
pub(super) struct Passages {
    bytes: OwnedBytes,
    offset_bytes: usize,
}

pub(super) fn name(segment: SegmentId) -> PathBuf {
    PathBuf::from(format!("{}.words-v1", segment.uuid_string()))
}

pub(super) fn build(directory: &Path, reader: &SegmentReader, field: &str) -> Result<()> {
    let Some(column) = reader.fast_fields().bytes(field)? else {
        return Ok(());
    };
    let table_length = (u64::from(reader.max_doc()) + 1) * OFFSET_SIZE as u64;
    let mut file = BufWriter::new(File::create(directory.join(name(reader.segment_id())))?);
    let mut words = Vec::new();
    let mut offsets = Vec::with_capacity(reader.max_doc() as usize + 1);
    let mut offset = 0u64;
    file.seek(SeekFrom::Start(table_length))?;
    for doc in 0..reader.max_doc() {
        let ordinal = column.ords().first(doc).context("missing rerank tokens")?;
        ensure!(
            column.ord_to_bytes(ordinal, &mut words)?,
            "invalid rerank token ordinal"
        );
        offsets.push(offset);
        file.write_all(&words)?;
        offset += words.len() as u64;
    }
    offsets.push(offset);
    file.seek(SeekFrom::Start(0))?;
    for offset in offsets {
        file.write_all(&offset.to_le_bytes())?;
    }
    file.flush()?;
    Ok(())
}

impl Passages {
    pub(super) fn open(directory: &MmapDirectory, reader: &SegmentReader) -> Result<Option<Self>> {
        let path = name(reader.segment_id());
        if !directory.exists(&path)? {
            return Ok(None);
        }
        let bytes = directory.open_read(&path)?.read_bytes()?;
        let offset_bytes = (reader.max_doc() as usize + 1) * OFFSET_SIZE;
        ensure!(bytes.len() >= offset_bytes, "truncated rerank tokens");
        Ok(Some(Self {
            bytes,
            offset_bytes,
        }))
    }

    pub(super) fn get(&self, doc: DocId) -> Result<&[u8]> {
        let bytes = self.bytes.as_slice();
        let offset = doc as usize * OFFSET_SIZE;
        let offsets = &bytes[..self.offset_bytes];
        let [start, end] = offsets
            .get(offset..offset + 2 * OFFSET_SIZE)
            .and_then(|range| range.as_chunks::<OFFSET_SIZE>().0.try_into().ok())
            .context("missing rerank token offsets")?;
        let start = usize::try_from(u64::from_le_bytes(start))?;
        let end = usize::try_from(u64::from_le_bytes(end))?;
        bytes[self.offset_bytes..]
            .get(start..end)
            .context("invalid rerank token range")
    }
}
