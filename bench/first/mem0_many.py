"""Load many histories into Mem0 side by side: python mem0_many.py THREADS HISTORY...

The settings, batches and receipts are those of ../number1/arms/mem0.py, whose load() handles one history a process. Here one
process shares the embedder between histories, because one copy for each would not fit in memory. A history is still loaded in
time order, one call after the other. Runs with Mem0's own Python, see there.
"""
import functools
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NUMBER1 = Path(__file__).resolve().parent.parent / "number1"
sys.path[0] = str(NUMBER1)
import importlib.util

spec = importlib.util.spec_from_file_location("mem0_arm", NUMBER1 / "arms/mem0.py")
arm = importlib.util.module_from_spec(spec)
sys.modules["mem0_arm"] = arm
spec.loader.exec_module(arm)
if Path(sys.prefix) != arm.HOME / "venv" or os.environ.get("MEM0_TELEMETRY") != "False":
    os.execve(arm.PYTHON, [str(arm.PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]], {**os.environ, **arm.ENV})

here = threading.local()


class Tagged(arm.ClaudeLLM):
    @property
    def tag(self):
        return f"mem0-{here.history}"


arm.ClaudeLLM = Tagged


def main():
    import mem0
    import mem0.memory.main as inner
    from qdrant_client import models
    embedder = arm.memory(arm.HOME / "warm").embedding_model
    # Mem0 embeds the same names and facts many times over. A repeated text gets the vector it got before.
    known, one_text, many_texts = {}, embedder.embed, embedder.embed_batch

    def embed(text, memory_action=None):
        if text not in known:
            known[text] = one_text(text, memory_action)
        return known[text]

    def embed_batch(texts, memory_action="add"):
        fresh = list(dict.fromkeys(text for text in texts if text not in known))
        if fresh:
            known.update(zip(fresh, many_texts(fresh, memory_action)))
        return [known[text] for text in texts]

    embedder.embed, embedder.embed_batch = embed, embed_batch
    build = inner.generate_additive_extraction_prompt
    inner.generate_additive_extraction_prompt = lambda *args, **options: build(*args, **{**options, "timestamp": here.day, "current_date": here.day})
    opening = threading.Lock()

    def load(history):
        here.history = history
        folder, receipt = arm.STORES / history, arm.STORES / f"{history}.json"
        folder.mkdir(parents=True, exist_ok=True)
        if receipt.exists():
            return
        kind = json.loads((arm.RUN / f"corpora/{history}/meta.json").read_text())["kind"]
        todo, file = list(arm.batches(history, kind)), folder / "state.json"
        state = json.loads(file.read_text()) if file.exists() else dict(done=0, seconds=0, memories=0)
        with opening:
            store = arm.memory(folder, embedder)
        # A batch that was cut off half-way is taken out before it is loaded again.
        store.vector_store.client.delete(store.collection_name, models.FilterSelector(filter=models.Filter(
            must=[models.FieldCondition(key="batch", match=models.MatchValue(value=state["done"]))])))
        for number in range(state["done"], len(todo)):
            start = time.perf_counter()
            here.day, messages = todo[number]
            added = store.add(messages, user_id=arm.USER, metadata={"created_at": here.day, "batch": number})["results"]
            took = time.perf_counter() - start
            state = dict(done=number + 1, seconds=state["seconds"] + took, memories=state["memories"] + len(added))
            file.write_text(json.dumps(state))
            print(f"{time.strftime('%T')} {history} {number + 1}/{len(todo)} {here.day} +{len(added)} memories, {took:.0f} s", flush=True)
        store.close()
        store.vector_store.client.close()
        calls = [json.loads(line) for line in (arm.RUN / f"logs/calls-mem0-{history}.jsonl").open()]
        used = [call["usage"] for call in calls if call["usage"]]
        receipt.write_text(json.dumps(dict(
            tool="mem0", version=mem0.__version__, history=history, seconds=round(state["seconds"], 1), llm_calls=len(calls),
            llm_input_tokens=sum(u["input_tokens"] for u in used), llm_output_tokens=sum(u["output_tokens"] for u in used),
            adds=len(todo), memories=state["memories"], settings="as in number1/arms/mem0.py, embedder shared between histories"), indent=1))
        print(history, "READY", flush=True)

    def one(history):
        for attempt in range(3):
            try:
                return load(history)
            except Exception as error:  # noqa: BLE001 - one history must not stop the others
                print(history, "FAILED", repr(error)[:400], flush=True)
                time.sleep(30)

    with ThreadPoolExecutor(int(sys.argv[1])) as pool:
        list(pool.map(one, sys.argv[2:]))


main()
