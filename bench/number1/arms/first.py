"""Brain with the changes of this branch, and its control: mcp HISTORY SETUP

SETUP is made of words joined by "-": `sqlite` for the control (../arms/sqlite.py: the same server, texts, inputs, index and limits
with SQLite's BM25 as the ranking), `two` to serve recall and read_note, `dev` to run the working copy instead of the frozen one,
`fixed` for the version with the first fixes of December 23, 2026, `again` for the one after the second review,
`rows` for the one after the third.
Without words: Brain as installed, with its default tools. The index is the one that Brain 66924cf built; its format is the same.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

if __name__ == "__main__":
    if sys.argv[1] == "serve":
        import sqlite
        sqlite.serve()
    import brain
    words = sys.argv[3].split("-") if len(sys.argv) > 3 else []
    env = brain.settings(sys.argv[2])
    if "two" in words:
        env["BRAIN_MCP_TOOLS"] = '["recall", "read_note"]'
    if "one" in words:
        env["BRAIN_MCP_TOOLS"] = '["recall"]'
    if snap := next((word for word in words if word.startswith("snap")), None):  # practice: a copy of src/ as it was at some moment
        words.append("dev")
        env["PYTHONPATH"] = str(brain.RUN / "snaps" / snap)
    home = brain.RUN / "envs" / next((word for word in ("dev", "fixed", "again", "rows") if word in words), "first") / "bin"
    print(json.dumps(dict(command=str(home / "python"), args=[str(Path(__file__).resolve()), "serve"], env=env) if "sqlite" in words else
                     dict(command=str(home / "brain"), args=["mcp"], env=env)))
