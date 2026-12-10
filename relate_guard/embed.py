"""Offline text embeddings for incident similarity search.

Default: a deterministic hashed bag of word unigrams, bigrams and character
trigrams (256 dims, L2-normalised). No model download, no network, same vector
on every machine, so the committed store is reproducible. It captures lexical
overlap ("one cent", "rounding", "checkout total"), which is what postmortem
titles mostly share.

The vectors live in Relate as `Incident.embedding` behind a cosine VECTOR INDEX.
Optional: `seed --embedder bge-small` uses a small neural model (BAAI/bge-small-en-v1.5,
384 dims, ONNX on CPU via `fastembed`, no PyTorch). It matches paraphrases that share no
words ("charged a penny less" -> "totals off by one cent"). The store records which
embedder built it (Snapshot.embedder), and every query and new incident uses the same one.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from pathlib import Path

DIM = 256
_STOP = set("a an the of to in on for by and or is are was were be been it its this that with as at from "
            "after before into than then so not no".split())


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _features(text: str):
    words = [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]
    for w in words:
        yield "w:" + w, 1.0
        padded = f"#{w}#"
        for i in range(len(padded) - 2):
            yield "c:" + padded[i:i + 3], 0.3
    for a, b in zip(words, words[1:]):
        yield f"b:{a}_{b}", 0.7


def embed(text: str) -> list[float]:
    v = [0.0] * DIM
    for feat, weight in _features(text):
        h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
        v[h % DIM] += weight if (h >> 32) & 1 else -weight
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


# ----------------------------------------------------------------- embedders

MODEL_CACHE = Path(__file__).resolve().parents[1] / ".cache" / "fastembed"
_NEURAL = {"bge-small": ("BAAI/bge-small-en-v1.5", 384)}
EMBEDDERS = ["hash", *_NEURAL]
_loaded = {}


def dim(name: str = "hash") -> int:
    return DIM if name == "hash" else _NEURAL[name][1]


def embed_with(name: str, texts: list[str]) -> list[list[float]]:
    """Embed a batch with the named embedder. Neural models load once per process."""
    if name == "hash":
        return [embed(t) for t in texts]
    if name not in _NEURAL:
        raise ValueError(f"unknown embedder {name!r}; choose from {', '.join(EMBEDDERS)}")
    if name not in _loaded:
        try:
            from fastembed import TextEmbedding
        except ImportError:
            raise SystemExit(f"embedder {name!r} needs fastembed: pip install fastembed") from None
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        _loaded[name] = TextEmbedding(_NEURAL[name][0], cache_dir=str(MODEL_CACHE))
    return [[float(x) for x in v] for v in _loaded[name].embed(texts)]


def incident_text(i: dict) -> str:
    return " ".join(i.get(k, "") for k in ("title", "summary", "root_cause", "resolution"))
