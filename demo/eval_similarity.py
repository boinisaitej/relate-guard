"""How well does `similar` match symptoms that share no key words with the incident?

    python demo/eval_similarity.py                 # offline hash embedder vs neural (bge-small)

Seeds two scratch stores from examples/shopfront (one per embedder) and runs the 12 paraphrased
symptom reports in examples/shopfront/history/paraphrases.json through the same vector index query.
The committed stores are not touched. The neural column needs `pip install fastembed`.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from relate_guard import graph, ingest  # noqa: E402
from relate_guard.embed import EMBEDDERS, embed_with  # noqa: E402

FIXTURE = ROOT / "examples" / "shopfront"
QUERIES = json.loads((FIXTURE / "history" / "paraphrases.json").read_text(encoding="utf-8"))["queries"]


def evaluate(embedder: str, tmp: Path) -> dict:
    store = tmp / f"{embedder}.rl"
    ingest.seed(store, FIXTURE, FIXTURE / "history", False, None, embedder=embedder)
    db = graph.connect(store)
    vectors = embed_with(embedder, [q["text"] for q in QUERIES])
    hits, rows = 0, []
    for q, v in zip(QUERIES, vectors):
        top = graph.run_named(db, "similar_incidents", {"vector": v, "k": 2, "days": 14})
        ok = top[0]["incident"] == q["expect"]
        margin = top[0]["similarity"] - top[1]["similarity"]
        hits += ok
        rows.append((ok, top[0]["incident"], round(margin, 3)))
    db.close()
    return {"top1": hits, "rows": rows}


def main():
    names = ["hash"]
    try:
        import fastembed  # noqa: F401
        names += [n for n in EMBEDDERS if n != "hash"]
    except ImportError:
        print("(fastembed not installed: showing the offline hash embedder only)\n")
    with tempfile.TemporaryDirectory() as tmp:
        res = {n: evaluate(n, Path(tmp)) for n in names}
    print(f"{'symptom (no shared key words)':<56}{'expect':<9}" + "".join(f"  {n:>18}" for n in names))
    for i, q in enumerate(QUERIES):
        cells = ""
        for n in names:
            ok, got, margin = res[n]["rows"][i]
            cell = ("ok" if ok else f"MISS {got}") + f" +{margin:.3f}"
            cells += f"  {cell:>18}"
        print(f"{q['text'][:54]:<56}{q['expect']:<9}{cells}")
    print("\n" + f"{'top-1 correct':<65}" + "".join(f"  {str(res[n]['top1']) + '/' + str(len(QUERIES)):>18}" for n in names))
    print("(+margin = how far the best match leads the runner-up; small margins are coin flips)")


if __name__ == "__main__":
    main()
