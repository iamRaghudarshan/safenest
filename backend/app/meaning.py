"""Match records by what they mean, not only by the words they share.

A small sentence model (all-MiniLM-L6-v2, quantised, 22 MB, Apache-2.0) turns
a record's headline text and the query into vectors; their cosine is how close
the meanings are. "mortgage" finds "SBI home loan EMI schedule", "heart doctor"
finds "Doctor appointment cardiology", with no synonym table entry for either.

Measured on 30 household records and 36 queries (8 Dec 2026): the right record
was in the top 3 for 34 queries, against 29 for words and synonyms alone, and
twelve unrelated queries ("pizza recipe", "plumber") matched nothing at FLOOR.

Optional like every model here: no files, no onnxruntime, any failure, and
`similarities` returns None, so search falls back to words exactly as before.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict

import numpy as np

from .vision import MODELS

log = logging.getLogger(__name__)

TEXT_DIR = MODELS / "text"
#: Below this, a meaning-only match is noise (unrelated queries stay under it).
FLOOR = 0.35
#: Record vectors kept in memory: 384 floats each, so about 30 MB at the cap.
CACHE_MOST = 20000
BATCH = 64

_lock = threading.Lock()
_state: dict = {}
_cache: "OrderedDict[str, np.ndarray]" = OrderedDict()


def _load():
    if "sess" in _state:
        return _state["sess"]
    sess = None
    try:
        model, tok = TEXT_DIR / "model_quantized.onnx", TEXT_DIR / "tokenizer.json"
        if model.exists() and tok.exists():
            import onnxruntime as ort
            from tokenizers import Tokenizer
            t = Tokenizer.from_file(str(tok))
            t.enable_padding(pad_id=0, pad_token="[PAD]")
            t.enable_truncation(128)
            s = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
            sess = (s, t, {i.name for i in s.get_inputs()})
    except Exception:  # an optional model: log it, search still works on words
        log.exception("meaning model unavailable")
        sess = None
    _state["sess"] = sess
    return sess


def available() -> bool:
    with _lock:
        return _load() is not None


def _embed(sess, texts: list[str]) -> np.ndarray:
    s, tok, names = sess
    out = []
    for i in range(0, len(texts), BATCH):
        enc = tok.encode_batch(texts[i:i + BATCH])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in names:
            feed["token_type_ids"] = np.zeros_like(ids)
        h = s.run(None, feed)[0]
        v = (h * mask[..., None]).sum(1) / np.maximum(mask.sum(1, keepdims=True), 1)
        out.append(v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9))
    return np.vstack(out).astype(np.float32) if out else np.zeros((0, 384), np.float32)


def similarities(query: str, texts: list[str]) -> list[float] | None:
    """Cosine of the query against each text, or None when the model is absent."""
    query = (query or "").strip()
    if not query or not texts:
        return None
    with _lock:
        sess = _load()
        if sess is None:
            return None
        try:
            missing = list({t for t in texts if t not in _cache})
            if missing:
                for t, v in zip(missing, _embed(sess, missing)):
                    _cache[t] = v
                while len(_cache) > CACHE_MOST:
                    _cache.popitem(last=False)
            q = _embed(sess, [query])[0]
            vecs = []
            for t in texts:
                v = _cache.get(t)
                if v is None:  # evicted by this very call on a huge batch
                    v = _embed(sess, [t])[0]
                else:
                    _cache.move_to_end(t)
                vecs.append(v)
            return (np.vstack(vecs) @ q).tolist()
        except Exception:  # never let the optional tier break search
            log.exception("meaning match failed")
            return None
