use std::{env, fs, io, path::PathBuf};

fn main() -> io::Result<()> {
    let source =
        PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").unwrap()).join("../examples/notes");
    println!("cargo:rerun-if-changed={}", source.display());
    let mut notes = fs::read_dir(source)?.collect::<io::Result<Vec<_>>>()?;
    notes.sort_by_key(|note| note.file_name());
    let mut corpus = String::from("&[\n");
    for note in notes {
        if note.path().extension().is_some_and(|ext| ext == "md") {
            corpus.push_str(&format!(
                "({:?}, include_bytes!({:?})),\n",
                note.file_name().to_str().unwrap(),
                note.path().to_str().unwrap()
            ));
        }
    }
    corpus.push_str("]\n");
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("demo_notes.rs"),
        corpus,
    )
}
