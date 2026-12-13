"""Document + issuer vector embeddings for gazette entries.

Approach (deployable on static Pages, no server-side model needed):
- Tokenize title/part/department/series text (unicode-aware).
- Signed feature hashing (FNV-1a — implementable identically in JS) into
  DIM buckets with sublinear TF and per-bucket IDF, L2-normalized.
- Quantized to int8 per row (scale = max abs) for browser-side cosine search.
- Issuer embeddings: L2-normalized mean vector per department, stored as
  rounded floats in issuers.json (also used for issuer-similarity display).

Outputs (into a target dir): embeddings.bin (int8 rows, entries order),
embeddings-scales.bin (float32 per row), embeddings-meta.json
{dim, count, idf[], order: "entries ORDER BY date, identifier"},
issuers.json [{issuer, count, vector[dim]}].
"""

import json
import math
import re
import struct
from pathlib import Path

import numpy as np

DIM = 256
TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def tokens(text):
    return [t for t in TOKEN_RE.findall((text or "").lower()) if len(t) >= 2]


def fnv1a(token):
    h = 2166136261
    for b in token.encode("utf-8"):
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def hash_token(token):
    h = fnv1a(token)
    return h % DIM, (-1.0 if (h >> 16) & 1 else 1.0)


def vectorize(texts):
    """texts: list[str] -> (float32 matrix [n,DIM] L2-normalized, idf array)."""
    n = len(texts)
    df = np.zeros(DIM, dtype=np.float64)
    tokenized = []
    for text in texts:
        toks = tokens(text)
        tokenized.append(toks)
        seen = {hash_token(t)[0] for t in toks}
        for b in seen:
            df[b] += 1
    idf = np.log((1.0 + n) / (1.0 + df)) + 1.0
    mat = np.zeros((n, DIM), dtype=np.float64)
    for i, toks in enumerate(tokenized):
        if not toks:
            continue
        counts = {}
        for t in toks:
            b, s = hash_token(t)
            counts[b] = counts.get(b, 0.0) + s
        for b, c in counts.items():
            mat[i, b] = (1.0 + math.log(abs(c))) * (1 if c > 0 else -1) * idf[b] if c else 0.0
        norm = np.linalg.norm(mat[i])
        if norm > 0:
            mat[i] /= norm
    return mat.astype(np.float32), idf


def query_vector(query, idf):
    v = np.zeros(DIM, dtype=np.float64)
    counts = {}
    for t in tokens(query):
        b, s = hash_token(t)
        counts[b] = counts.get(b, 0.0) + s
    for b, c in counts.items():
        if c:
            v[b] = (1.0 + math.log(abs(c))) * (1 if c > 0 else -1) * idf[b]
    norm = np.linalg.norm(v)
    return (v / norm if norm > 0 else v).astype(np.float32)


def build_from_documents(docs, out_dir):
    """docs: list of dicts {text, issuer}. Writes embedding files to out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    texts = [d.get("text", "") for d in docs]
    mat, idf = vectorize(texts)
    scales = np.max(np.abs(mat), axis=1)
    scales[scales == 0] = 1.0
    q = np.round(mat / scales[:, None] * 127).clip(-127, 127).astype(np.int8)
    (out / "embeddings.bin").write_bytes(q.tobytes())
    (out / "embeddings-scales.bin").write_bytes(scales.astype("<f4").tobytes())
    (out / "embeddings-meta.json").write_text(json.dumps({
        "dim": DIM, "count": len(docs), "quantization": "int8-per-row",
        "order": "entries ORDER BY date, identifier",
        "idf": [round(float(x), 5) for x in idf],
    }), encoding="utf-8")

    # Issuer centroids from the same float matrix. Group case-insensitively
    # (source data has "LAW DEPARTMENT" vs "Law Department" variants);
    # display name is the most common original form.
    from collections import Counter
    groups = {}
    for i, d in enumerate(docs):
        issuer = (d.get("issuer") or "").strip()
        if issuer:
            key = " ".join(issuer.upper().split())
            groups.setdefault(key, []).append((issuer, i))
    issuers = []
    for key, pairs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        idxs = [i for _n, i in pairs]
        centroid = mat[idxs].mean(axis=0)
        norm = np.linalg.norm(centroid)
        if norm == 0:
            continue
        centroid = (centroid / norm).astype(np.float32)
        display = Counter(n for n, _i in pairs).most_common(1)[0][0]
        issuers.append({"issuer": display, "count": len(idxs),
                        "vector": [round(float(x), 4) for x in centroid]})
    # All issuers ship (no top-N cap): ~400 departments + gazette parts.
    (out / "issuers.json").write_text(json.dumps(issuers, ensure_ascii=False), encoding="utf-8")
    return {"documents": len(docs), "issuers": len(issuers), "issuer_rows": issuers,
            "embeddings_bytes": (out / "embeddings.bin").stat().st_size}


def build_from_db(db_path, out_dir):
    """TN schema adapter: extraordinary rows (id order) then gazettes (id
    order) — must match the search-index order in scripts/build_site.py
    landing_data() (which also orders by id)."""
    import sqlite3
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    docs = []
    for r in conn.execute("""
            SELECT subject, gazette_number, department, category FROM extraordinary ORDER BY id"""):
        text = " ".join(x for x in [r["subject"] or "", r["gazette_number"] or "",
                                    r["department"] or "", r["category"] or ""] if x)
        docs.append({"text": text, "issuer": r["department"] or "Extraordinary"})
    for r in conn.execute("""
            SELECT part, content FROM gazettes ORDER BY id"""):
        text = " ".join(x for x in [r["part"] or "", (r["content"] or "")[:400]] if x)
        docs.append({"text": text, "issuer": r["part"] or "Gazette"})
    conn.close()
    return build_from_documents(docs, out_dir)
