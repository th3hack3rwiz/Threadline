"""Build the synthetic demo in a throw-away database, run the full analysis and score it against ground truth.

    uv run python scripts/eval_demo.py            # deterministic (no LLM)
    uv run python scripts/eval_demo.py --llm      # with the NVIDIA AI model (needs NVIDIA_API_KEY)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--llm", action="store_true")
ap.add_argument("--keep", help="use this data dir instead of a temp one")
args = ap.parse_args()
os.environ["SOCMINT_DATA_DIR"] = args.keep or tempfile.mkdtemp(prefix="socmint_eval_")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from socmint import evaluation, investigations, pipeline  # noqa: E402
from socmint.db import connect, one, rows  # noqa: E402

inv = investigations.create_demo(use_llm=args.llm)
t = time.time()
pipeline._run(inv, True)
conn = connect()
row = one(conn, "SELECT status, error, analysis_meta FROM investigations WHERE id=?", (inv,))
print(f"status={row['status']} error={row['error']} time={time.time() - t:.1f}s engine={row['analysis_meta'].get('engine')}")
print("warnings:", row["analysis_meta"].get("warnings"))
e = evaluation.evaluate(conn, inv)
for k in ("narratives", "coordination", "origin", "propagation"):
    print(k, json.dumps(e[k], ensure_ascii=False))
print("claims", json.dumps({k: v for k, v in e["claims"].items() if k != "details"}))
for d in e["claims"]["details"]:
    print(f"   {d['expected']:<24} -> {str(d['verdict']):<24} | {d['matched']}")
print("\nnarratives:")
for r in rows(conn, "SELECT id, title, category, size, method FROM narratives WHERE investigation_id=?", (inv,)):
    print(f"  [{r['id']:>2}] {r['size']:>3}  {r['category']:<24} {r['title'][:90]}")
print("data dir:", os.environ["SOCMINT_DATA_DIR"])
