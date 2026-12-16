"""Verify the ordered Quora top 10 against an earlier field benchmark run."""

import argparse
import hashlib
import json
from pathlib import Path

from field import normalize_results, quality
from quora_splits import load_split


def rankings(run, queries, engine):
    if (run["dataset"], run["split"]) != ("BEIR Quora", "test"):
        raise ValueError("Expected raw field results for the Quora test split")
    return normalize_results({engine: run}, queries, True)[engine, 10]


def evidence_for(ranks, queries, engine, expected):
    fingerprint = hashlib.sha256(json.dumps(ranks, separators=(",", ":")).encode()).hexdigest()
    evidence = {"queries": len(queries), "identical": len(ranks),
                "ndcg_at_10": f"{quality(ranks, queries)[0]:.6f}", "rankings_sha256": fingerprint}
    if expected is not None and evidence != expected[engine]:
        raise ValueError(f"{engine}: results differ from the committed Quora fingerprint")
    return evidence


def verify_run(run, queries, engine, expected):
    return evidence_for(rankings(run, queries, engine), queries, engine, expected)


def compare(before, after, queries, engine, *, expected=None):
    old, new = (rankings(run, queries, engine) for run in (before, after))
    mismatches = [query["id"] for a, b, query in zip(old, new, queries, strict=True) if a != b]
    old_ndcg, new_ndcg = (f"{quality(ranks, queries)[0]:.6f}" for ranks in (old, new))
    if mismatches or old_ndcg != new_ndcg:
        raise ValueError(f"{engine}: {len(mismatches)} ranking changes, NDCG@10 {old_ndcg} -> {new_ndcg}")
    return evidence_for(new, queries, engine, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="directory with the original corpus and query input")
    parser.add_argument("before", type=Path, help="raw output directory from the reference build")
    parser.add_argument("after", type=Path, help="raw output directory from the candidate build")
    parser.add_argument("--engines", nargs="+", default=["brain-bm25", "brain"])
    parser.add_argument("--reference-suffix", default="", help="suffix on reference engine files")
    parser.add_argument("--candidate-suffix", default="",
                        help="suffix on candidate engine files, such as -scored")
    parser.add_argument("--expected", type=Path,
                        help="committed fingerprints from an earlier exact Quora run")
    args = parser.parse_args()
    queries = load_split(args.data, "test", verify_corpus=True)
    expected = json.loads(args.expected.read_text(encoding="utf-8")) if args.expected else None
    evidence = {}
    for engine in args.engines:
        before = json.loads(
            (args.before / f"{engine}{args.reference_suffix}.json").read_text(encoding="utf-8")
        )
        after = json.loads(
            (args.after / f"{engine}{args.candidate_suffix}.json").read_text(encoding="utf-8")
        )
        evidence[engine] = compare(before, after, queries, engine, expected=expected)
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
