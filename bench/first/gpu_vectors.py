"""Compute Brain's vectors on the graphics card: flock ~/.gpu.lock python gpu_vectors.py SECONDS HISTORY...

The same model file, code and storage as `brain embed`, with ONNX Runtime's CUDA provider in place of the processor. A history is
stored whole or not at all, and none is begun after SECONDS. `check HISTORY` compares with vectors that the processor computed.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import numpy
import onnxruntime
from tokenizers import Tokenizer

from brain_cli import hybrid

RUN = Path(os.environ["NUMBER1_RUN"])
MODEL = RUN / "cache/brain-cache/brain/models" / f"models--{hybrid.MODEL.replace('/', '--')}/snapshots/{hybrid.REVISION}"


class Card(hybrid.Encoder):
    def __init__(self):
        onnxruntime.preload_dlls()
        self.numpy = numpy
        self.model = onnxruntime.InferenceSession(f"{MODEL}/model.onnx", providers=[("CUDAExecutionProvider", {
            "gpu_mem_limit": 2500 * 2**20, "arena_extend_strategy": "kSameAsRequested"})])
        assert "CUDAExecutionProvider" in self.model.get_providers()
        self.tokenizer = Tokenizer.from_file(f"{MODEL}/tokenizer.json")
        self.skipped = [self.tokenizer.encode(mark, add_special_tokens=False).ids[0] for mark in hybrid.PUNCTUATION]


def open_store(history):
    db = sqlite3.connect(RUN / f"stores/brain/{history}/index.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    return db


def main():
    begin, card = time.time(), Card()
    if sys.argv[1] == "check":
        db = open_store(sys.argv[2])
        rows = db.execute("SELECT trim(c.heading || char(10) || c.text, char(10)) AS text, v.vector FROM chunks c JOIN vectors v ON v.chunk = c.id LIMIT 400").fetchall()
        off = [numpy.abs(numpy.frombuffer(mine, "int8").astype(int) - numpy.frombuffer(row["vector"], "int8")).max()
               for mine, row in zip((v for i in range(0, 400, 16) for v in card.passages([r["text"] for r in rows[i:i + 16]])), rows)]
        print("largest difference of any number (of 127):", max(off), "passages over 2:", sum(o > 2 for o in off), "of", len(off))
        return
    hybrid.BATCH_SIZE = 32
    for history in sys.argv[2:]:
        if time.time() - begin > int(sys.argv[1]):
            break
        receipt = RUN / f"stores/brain/{history}.json"
        if receipt.exists():
            continue
        start, db = time.time(), open_store(history)
        with db:
            status = hybrid.embed(db, encoder=card)
        db.close()
        receipt.write_text(json.dumps(dict(tool="brain", version="0.2.0 at 66924cf", history=history, seconds=time.time() - start, llm_calls=0,
                                           llm_input_tokens=0, llm_output_tokens=0, settings="defaults, vectors computed on the graphics card")))
        print(history, status, round(time.time() - start, 1), "s", flush=True)


main()
