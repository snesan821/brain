#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

: "${BENCH_DATA:?Set BENCH_DATA to the directory containing the pinned BEIR Quora inputs}"
: "${BENCH_WORK:?Set BENCH_WORK to a temporary benchmark directory}"
: "${BENCH_LANE:?Set BENCH_LANE to one exclusive CPU lane}"
: "${BENCH_TEMPERATURE:?Set BENCH_TEMPERATURE to the Linux package temperature sensor}"
: "${BENCH_OUTPUT:?Set BENCH_OUTPUT to the raw output directory}"
: "${BENCH_DUCKDB_EXTENSIONS:=$BENCH_WORK/duckdb-extensions}"
export BENCH_DUCKDB_EXTENSIONS

python="${BENCH_PYTHON:-python3}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export IR_DATASETS_HOME="${IR_DATASETS_HOME:-$BENCH_WORK/ir-datasets}"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$BENCH_WORK/target}"

mkdir -p "$BENCH_WORK" "$BENCH_OUTPUT" "$BENCH_DUCKDB_EXTENSIONS"
cargo build --manifest-path rust/Cargo.toml --locked --release --example field --example evaluate
field="$CARGO_TARGET_DIR/release/examples/field"
evaluate="$CARGO_TARGET_DIR/release/examples/evaluate"
version="$(git rev-parse --short HEAD)"
read -r -a engines <<< "${BENCH_ENGINES:-brain brain-bm25 bm25s tantivy pisa lucene infino lance sqlite duckdb meilisearch seekstorm qdrant elastic opensearch}"
read -r -a scale_engines <<< "${BENCH_SCALE_ENGINES:-brain tantivy}"
for engine in "${engines[@]}" "${scale_engines[@]}"; do
    if [[ $engine == duckdb ]]; then
        "$python" -c 'import duckdb,os; c=duckdb.connect(); c.execute("SET extension_directory = ?", [os.environ["BENCH_DUCKDB_EXTENSIONS"]]); c.execute("INSTALL fts")'
        break
    fi
done
quora_engines=("${engines[@]}")
model=()
if [[ -n ${BENCH_MODEL:-} && -n ${BENCH_GRAPH:-} ]]; then
    model=(--model "$BENCH_MODEL" --graph "$BENCH_GRAPH")
    quora_engines+=(brain-hybrid)
fi

common=(--data "$BENCH_DATA" --field "$field" --evaluate "$evaluate"
        --temperature "$BENCH_TEMPERATURE" --brain-version "$version")
run=(taskset -c "$BENCH_LANE" "$python" bench/field.py)
"${run[@]}" "${common[@]}" --work "$BENCH_WORK/quora" --output "$BENCH_OUTPUT/quora" \
    --engines "${quora_engines[@]}" "${model[@]}"

if [[ -n ${BENCH_MSMARCO:-} ]]; then
    "${run[@]}" "${common[@]}" --work "$BENCH_WORK/msmarco" --output "$BENCH_OUTPUT/msmarco" \
        --msmarco "$BENCH_MSMARCO" --passages "${BENCH_MSMARCO_PASSAGES:-8841823}" \
        --engines "${scale_engines[@]}"
    if [[ -n ${BENCH_SUBSET_ENGINES:-} ]]; then
        read -r -a subset_engines <<< "$BENCH_SUBSET_ENGINES"
        "${run[@]}" "${common[@]}" --work "$BENCH_WORK/msmarco-subset" \
            --output "$BENCH_OUTPUT/msmarco-subset" --msmarco "$BENCH_MSMARCO" \
            --passages 2000000 --engines "${subset_engines[@]}"
    fi
fi
"$python" bench/field_chart.py "$BENCH_OUTPUT/quora/results.csv" "$BENCH_OUTPUT/quora-1080x1350.png"
