"""Search photos by what is in them — fast at a million, and calibrated.

WHAT THIS REPLACES
`indexer.search` read every CLIP vector out of the database on every query and
ranked by raw cosine. Two things were wrong with that:

  * Speed. A million photos is a gigabyte of blobs per keystroke.
  * Accuracy. A raw CLIP score is not comparable between queries or between
    photos. Measured on a real 1,800-photo library, "qwertyuiop" scored
    exactly what "food" did (0.259) and above "dog" (0.242), and a busy
    photo scores well against anything.

HOW IT SCORES — the margin
Every photo has a baseline: the median of its scores against the indexer's
label vocabulary ("dog", "beach", "receipt"…), which is how well it matches a
typical description. A query's score is reported as its MARGIN over that
baseline. It is the same test `vision.label_image` already uses to label a
photo, so "found by search" and "labelled by the indexer" agree.

Measured on that library, top 20 correct against the indexer's own labels:

    query        raw cosine   margin
    flowers         0.50       0.95
    car             0.40       0.60
    screenshot      0.65       0.95
    beach           0.80       1.00
    receipt         0.90       1.00

and of the photos at margin >= 0.03, 93-100% carry the label asked for. So
0.03 is the line between "matches" and "does not", not a guess.

Centring on the QUERY's side as well (subtracting its median over the
library) was measured and rejected: it cannot tell a query that matches
everything by accident from one that matches a third of the library because a
third of the library really is temples, and it halved precision for "food".

WORDS THE MODEL DOES NOT KNOW
CLIP cannot refuse: asked for "mnbvcx" it returns its 50 nearest photos with
perfectly respectable margins. But its tokeniser knows. A word the model has
seen is one token, sometimes two ("dosa", "kolam"); keyboard noise shatters
into three or more. `query_quality` reads that, and search declines noise
rather than answering it. A two-token word gets a stricter line (0.04), since
the model's idea of it is vaguer.

HOW IT SCALES
Up to EXACT_MAX photos every vector is held whole (float16, 1 KB each) and the
answer is exact. Above that the index keeps a 128-number summary per photo
(PCA, int8) — 128 MB for a million, scanned in about 170 ms — then re-scores
the best few hundred against their full vectors from the database. Measured:
the summary's top 200 contain 99.8% of the exact top 30.

New photos land in a small exact "tail" and are folded in when it grows, so
indexing a camera roll does not rebuild anything.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from . import vision
from .models import PhotoVector

#: Hold whole vectors, and answer exactly, up to this many photos (20 MB).
EXACT_MAX = 20_000
#: Numbers kept per photo above that.
COARSE_DIM = 128
#: How many of the summary's best are re-scored against their full vectors.
RERANK = 400
#: Vectors used to fit the summary's projection.
FIT_SAMPLE = 20_000
#: New photos held aside before being folded into the main arrays.
TAIL_MAX = 2_000
#: At most this often, ask the database whether vectors appeared or went
#: behind our back (another process, a restore).
SYNC_SECONDS = 30.0
#: Rows per read while building, so a million vectors never sit in one list.
CHUNK = 5_000
#: From this many photos the first build runs in the background: reading a
#: million vectors takes a while, and a search must not wait on it. Until it
#: is ready, photos are found by their words only.
BACKGROUND_MIN = 100_000

#: A photo matches a description at this margin over its own baseline.
MATCH_MARGIN = 0.03
#: …and at this one for a word the model only half knows.
RARE_MARGIN = 0.04

_DIM = vision.CLIP_DIM
_BLOB = _DIM * 2                       # float16

_lock = threading.Lock()
_indexes: dict[int, "_Index"] = {}


# ── the query ────────────────────────────────────────────────────────────────

def query_quality(query: str) -> str:
    """"ok", "rare" (a word the model half knows) or "junk" (keyboard noise).

    Judged by how the tokeniser breaks each word. Measured: every common
    English word tried was 1 token; Indian household words ("dosa", "mehndi",
    "rangoli") 2; "qwertyuiop" 6, "mnbvcx" 3, "xkcd" 3.
    """
    words = [w for w in (query or "").lower().split() if w]
    if not words or not vision.clip_available():
        return "junk"
    try:
        _, tok = vision._clip_text()
        # A bare number describes nothing a camera could have seen.
        if all(w.isdigit() for w in words):
            return "junk"
        worst = "ok"
        for w in words:
            if w.isdigit():
                continue
            n = len(tok(w, add_special_tokens=False)["input_ids"])
            if n >= 4 or (n >= 3 and len(w) <= 7) or 2 * n > len(w) > 1:
                return "junk"
            if n >= 2:
                worst = "rare"
        return worst
    except Exception:  # noqa: BLE001 — a tokeniser fault must not stop a search
        return "ok"


_embedded: dict[str, "np.ndarray"] = {}


def _embed(query: str):
    """The query as a vector. "a photo of …" because that is the sentence the
    labels were embedded with, and the margin compares against those.

    Remembered, since a search box asks the same thing on every keystroke —
    but a failure is not, or one bad moment would silence that query for good.
    """
    vec = _embedded.get(query)
    if vec is None:
        vec = vision.embed_text("a photo of " + query)
        if vec is not None:
            if len(_embedded) >= 512:
                _embedded.pop(next(iter(_embedded)))
            _embedded[query] = vec
    return vec


def _label_field():
    _, mat = vision._label_matrix()
    return mat


def _baseline(vecs: "np.ndarray") -> "np.ndarray":
    """Per photo: its median score across the label vocabulary."""
    field = _label_field()
    if field is None or not len(vecs):
        return np.zeros(len(vecs), np.float32)
    return np.median(vecs.astype(np.float32) @ field.T, axis=1).astype(np.float32)


def _decode(blobs: list[bytes]) -> "np.ndarray":
    return np.frombuffer(b"".join(blobs), np.float16).reshape(len(blobs), _DIM)


# ── one user's index ─────────────────────────────────────────────────────────

class _Index:
    """Arrays are replaced, never edited in place, so a search running on one
    thread keeps a consistent set while another thread adds photos."""

    def __init__(self, uid: int):
        self.uid = uid
        self.ids = np.empty(0, np.int64)
        self.base = np.empty(0, np.float32)
        self.full: "np.ndarray | None" = np.empty((0, _DIM), np.float16)
        self.coarse: "np.ndarray | None" = None
        self.proj = None                     # (mean, basis, scale) when coarse
        self.tail_ids: list[int] = []
        self.tail_vecs: list["np.ndarray"] = []
        self.dirty: set[int] = set()         # re-read these before answering
        self.gone: set[int] = set()
        self.seen_count = 0
        self.seen_max = 0
        self.synced_at = 0.0
        self.built = False
        self.building: "threading.Thread | None" = None
        self.lock = threading.Lock()

    # -- reading the database ------------------------------------------------
    def _stream(self, db, after: int = 0, stride: int = 1, cap: int | None = None):
        """(ids, float16 matrix) in id order, CHUNK rows at a time."""
        got = 0
        while True:
            q = (db.query(PhotoVector.photo_id, PhotoVector.vec)
                 .filter(PhotoVector.user_id == self.uid, PhotoVector.photo_id > after))
            if stride > 1:
                q = q.filter(PhotoVector.photo_id % stride == 0)
            rows = q.order_by(PhotoVector.photo_id).limit(CHUNK).all()
            if not rows:
                return
            after = rows[-1][0]
            # A truncated blob — a crash mid-write, or a row from another
            # model — would break the reshape and take the search down.
            good = [(i, v) for i, v in rows if v and len(v) == _BLOB]
            if good:
                yield (np.fromiter((i for i, _ in good), np.int64, len(good)),
                       _decode([v for _, v in good]))
                got += len(good)
                if cap and got >= cap:
                    return
            if len(rows) < CHUNK:
                return

    def _fetch(self, db, ids) -> tuple["np.ndarray", "np.ndarray"]:
        ids = [int(i) for i in ids]
        out_ids, blobs = [], []
        for i in range(0, len(ids), 900):
            for pid, v in (db.query(PhotoVector.photo_id, PhotoVector.vec)
                           .filter(PhotoVector.user_id == self.uid,
                                   PhotoVector.photo_id.in_(ids[i:i + 900]))):
                if v and len(v) == _BLOB:
                    out_ids.append(pid)
                    blobs.append(v)
        if not blobs:
            return np.empty(0, np.int64), np.empty((0, _DIM), np.float16)
        return np.array(out_ids, np.int64), _decode(blobs)

    def _signature(self, db) -> tuple[int, int]:
        from sqlalchemy import func
        n, top = (db.query(func.count(PhotoVector.photo_id), func.max(PhotoVector.photo_id))
                  .filter(PhotoVector.user_id == self.uid).one())
        return int(n or 0), int(top or 0)

    # -- building ------------------------------------------------------------
    def build(self, db):
        n, top = self._signature(db)
        if n <= EXACT_MAX:
            ids, mats, bases = [], [], []
            for i, m in self._stream(db):
                ids.append(i); mats.append(m); bases.append(_baseline(m))
            self.ids = np.concatenate(ids) if ids else np.empty(0, np.int64)
            self.full = np.concatenate(mats) if mats else np.empty((0, _DIM), np.float16)
            self.base = np.concatenate(bases) if bases else np.empty(0, np.float32)
            self.coarse, self.proj = None, None
        else:
            self._fit(db, n)
            ids, parts, bases = [], [], []
            for i, m in self._stream(db):
                ids.append(i); parts.append(self._project(m)); bases.append(_baseline(m))
            self.ids = np.concatenate(ids)
            self.coarse = np.concatenate(parts)
            self.base = np.concatenate(bases)
            self.full = None
        self.tail_ids, self.tail_vecs = [], []
        self.dirty, self.gone = set(), set()
        self.seen_count, self.seen_max = n, top
        self.synced_at = time.monotonic()
        self.built = True

    def _fit(self, db, n: int):
        """Principal directions of a spread sample of this library's vectors."""
        stride = max(1, n // FIT_SAMPLE)
        sample = [m for _, m in self._stream(db, stride=stride, cap=FIT_SAMPLE)]
        x = np.concatenate(sample).astype(np.float32)
        mean = x.mean(axis=0)
        _, vecs = np.linalg.eigh(np.cov((x - mean).T))
        basis = np.ascontiguousarray(vecs[:, -COARSE_DIM:]).astype(np.float32)
        # Headroom over the sample's largest value; anything beyond clips.
        scale = 127.0 / (float(np.abs((x - mean) @ basis).max()) * 1.15 or 1.0)
        self.proj = (mean.astype(np.float32), basis, scale)

    def _project(self, mat: "np.ndarray") -> "np.ndarray":
        mean, basis, scale = self.proj
        p = (mat.astype(np.float32) - mean) @ basis
        return np.clip(np.rint(p * scale), -127, 127).astype(np.int8)

    # -- staying current -----------------------------------------------------
    def sync(self, db):
        """Fold in what changed. Cheap when nothing did."""
        if not self.built:
            self.build(db)
            return
        now = time.monotonic()
        if now - self.synced_at >= SYNC_SECONDS:
            self.synced_at = now
            n, top = self._signature(db)
            have = len(self.ids) + len(self.tail_ids) - len(self.gone)
            if top > self.seen_max:
                # Vectors written by something that did not tell us.
                for i, m in self._stream(db, after=self.seen_max):
                    self._append(i, m)
                self.seen_max = top
                have = len(self.ids) + len(self.tail_ids) - len(self.gone)
            if n < have or n > have + len(self.dirty):
                # Rows went (a purge, a restore) or the count cannot be
                # explained: start again rather than serve ids that are not there.
                if n >= BACKGROUND_MIN:
                    # A million rows is far too long to hold a request for:
                    # rebuild beside this index and swap it in when ready.
                    _rebuild_apart(self)
                else:
                    self.build(db)
                return
            self.seen_count = n
        if self.dirty:
            pending, self.dirty = self.dirty, set()
            ids, mat = self._fetch(db, pending)
            self._append(ids, mat)
            self.seen_max = max(self.seen_max, int(ids.max()) if len(ids) else 0)
        if len(self.tail_ids) > TAIL_MAX:
            self._fold(db)

    def _append(self, ids: "np.ndarray", mat: "np.ndarray"):
        """Into the tail. A re-embedded photo replaces its old vector."""
        known = set(self.tail_ids)
        for pid, row in zip(ids.tolist(), mat):
            if pid in known:
                self.tail_vecs[self.tail_ids.index(pid)] = row
            else:
                if self._in_main(pid):
                    self.gone.add(pid)          # superseded in the main arrays
                self.tail_ids.append(pid)
                self.tail_vecs.append(row)
                known.add(pid)

    def _in_main(self, pid: int) -> bool:
        n = len(self.ids)
        if not n:
            return False
        k = int(np.searchsorted(self.ids, pid))
        return k < n and int(self.ids[k]) == pid

    def _fold(self, db):
        """Merge the tail into the main arrays, dropping what was superseded."""
        tail_ids = np.array(self.tail_ids, np.int64)
        tail = np.stack(self.tail_vecs) if self.tail_vecs else np.empty((0, _DIM), np.float16)
        keep = ~np.isin(self.ids, list(self.gone)) if self.gone else np.ones(len(self.ids), bool)
        total = int(keep.sum()) + len(tail_ids)
        if self.full is not None and total > EXACT_MAX:
            self.build(db)                       # outgrew the exact tier
            return
        ids = np.concatenate([self.ids[keep], tail_ids])
        base = np.concatenate([self.base[keep], _baseline(tail)])
        order = np.argsort(ids, kind="stable")
        if self.full is not None:
            self.full = np.concatenate([self.full[keep], tail])[order]
        else:
            self.coarse = np.concatenate([self.coarse[keep], self._project(tail)])[order]
        self.ids, self.base = ids[order], base[order]
        self.tail_ids, self.tail_vecs, self.gone = [], [], set()

    # -- answering -----------------------------------------------------------
    def margins_all(self, db, q: "np.ndarray", within: "np.ndarray | None", limit: int):
        """[(photo id, margin)] best first — exact for everything returned."""
        found: list[tuple[int, float]] = []
        n = len(self.ids)
        if n:
            mask = np.ones(n, bool)
            if self.gone:
                mask &= ~np.isin(self.ids, list(self.gone))
            if within is not None:
                mask &= np.isin(self.ids, within)
            if self.full is not None:
                score = np.empty(n, np.float32)
                for i in range(0, n, 65_536):
                    score[i:i + 65_536] = self.full[i:i + 65_536].astype(np.float32) @ q
                marg = np.where(mask, score - self.base, -np.inf)
                top = _top(marg, limit)
                found += [(int(self.ids[i]), float(marg[i])) for i in top if np.isfinite(marg[i])]
            else:
                mean, basis, scale = self.proj
                qp = (basis.T @ q) / scale
                score = np.empty(n, np.float32)
                for i in range(0, n, 131_072):
                    score[i:i + 131_072] = self.coarse[i:i + 131_072].astype(np.float32) @ qp
                approx = np.where(mask, score + float(mean @ q) - self.base, -np.inf)
                cand = [i for i in _top(approx, max(RERANK, limit)) if np.isfinite(approx[i])]
                ids, mat = self._fetch(db, self.ids[cand])
                if len(ids):
                    pos = np.searchsorted(self.ids, ids)
                    exact = mat.astype(np.float32) @ q - self.base[pos]
                    found += list(zip(ids.tolist(), exact.tolist()))
        if self.tail_ids:
            tail = np.stack(self.tail_vecs)
            t_ids = np.array(self.tail_ids, np.int64)
            marg = tail.astype(np.float32) @ q - _baseline(tail)
            ok = np.ones(len(t_ids), bool) if within is None else np.isin(t_ids, within)
            found += [(int(i), float(m)) for i, m, k in zip(t_ids, marg, ok) if k]
        found.sort(key=lambda x: -x[1])
        return found[:limit]

    def margins_for(self, db, q: "np.ndarray", ids) -> dict[int, float]:
        """Exact margin for these particular photos (those that have a vector)."""
        want = np.array(sorted({int(i) for i in ids}), np.int64)
        out: dict[int, float] = {}
        if not len(want):
            return out
        if self.tail_ids:
            tail = dict(zip(self.tail_ids, self.tail_vecs))
            hit = [i for i in want.tolist() if i in tail]
            if hit:
                mat = np.stack([tail[i] for i in hit])
                for i, m in zip(hit, (mat.astype(np.float32) @ q - _baseline(mat)).tolist()):
                    out[i] = m
        rest = np.array([i for i in want.tolist() if i not in out and i not in self.gone], np.int64)
        if len(rest) and len(self.ids):
            pos = np.searchsorted(self.ids, rest)
            pos[pos >= len(self.ids)] = 0
            have = self.ids[pos] == rest
            rest, pos = rest[have], pos[have]
            if len(rest):
                if self.full is not None:
                    score = self.full[pos].astype(np.float32) @ q
                    for i, m in zip(rest.tolist(), (score - self.base[pos]).tolist()):
                        out[i] = m
                else:
                    f_ids, mat = self._fetch(db, rest)
                    if len(f_ids):
                        p = np.searchsorted(self.ids, f_ids)
                        for i, m in zip(f_ids.tolist(),
                                        (mat.astype(np.float32) @ q - self.base[p]).tolist()):
                            out[i] = m
        return out


def _top(values: "np.ndarray", k: int) -> "np.ndarray":
    """Indices of the k largest, best first, without sorting the rest."""
    k = min(k, len(values))
    if k <= 0:
        return np.empty(0, np.int64)
    part = np.argpartition(-values, k - 1)[:k]
    return part[np.argsort(-values[part])]


# ── the module's surface ─────────────────────────────────────────────────────

def _index(db, uid: int) -> "_Index | None":
    """This user's index, current — or None while a large one is being built."""
    with _lock:
        idx = _indexes.get(uid)
        if idx is None:
            idx = _indexes[uid] = _Index(uid)
    if not idx.built:
        if idx.building is not None:
            return None
        if idx._signature(db)[0] >= BACKGROUND_MIN:
            with _lock:
                if idx.building is None:
                    idx.building = threading.Thread(
                        target=_build_apart, args=(idx,), daemon=True,
                        name=f"photoindex-{uid}")
                    idx.building.start()
            return None
    with idx.lock:
        idx.sync(db)
    return idx


def _build_apart(idx: _Index) -> None:
    """First build of a large library, on its own thread and its own session."""
    from .database import SessionLocal
    db = SessionLocal()
    try:
        with idx.lock:
            if not idx.built:
                idx.build(db)
    except Exception as e:  # noqa: BLE001 — the next search will try again
        print(f"[photoindex] build failed for user {idx.uid}: {e}")
    finally:
        idx.building = None
        db.close()


def _rebuild_apart(old: _Index) -> None:
    """Build a fresh index for a large library on its own thread, keep
    answering from `old` meanwhile, then swap. Called with old.lock held."""
    if old.building is not None:
        return
    fresh = _Index(old.uid)

    def run():
        from .database import SessionLocal
        db = SessionLocal()
        try:
            fresh.build(db)
            with old.lock:
                # Changes the indexer reported while the build ran. One the
                # build already read is harmless: it is folded as a re-embed.
                fresh.dirty |= old.dirty
                with _lock:
                    if _indexes.get(old.uid) is old:
                        _indexes[old.uid] = fresh
        except Exception as e:  # noqa: BLE001 — the old index keeps serving
            print(f"[photoindex] rebuild failed for user {old.uid}: {e}")
        finally:
            old.building = None
            db.close()

    old.building = threading.Thread(target=run, daemon=True,
                                    name=f"photoindex-rebuild-{old.uid}")
    old.building.start()


def threshold(query: str) -> float | None:
    """The margin a photo must reach for this query, or None to decline it."""
    quality = query_quality(query)
    if quality == "junk":
        return None
    return RARE_MARGIN if quality == "rare" else MATCH_MARGIN


# ── descriptions with several things in them ────────────────────────────────
#
# CLIP reads "people at a temple" as one blurred idea, and a photo strong on
# one half wins over one that has both. Scoring each part on its own and
# keeping the WEAKEST is a soft AND: a photo ranks by the part it shows least.
# Measured on a real 25k-photo library, 8 Dec 2026 (share of the top 30
# carrying both labels): "people at a temple" 0.30 → 0.57, "wedding
# jewellery" 0.63 → 0.97, "birthday cake" 0.90 → 0.97; none got worse.
# A little of the whole phrase is kept (PHRASE_SHARE) so a compound the
# split tears apart ("ice cream") is not lost entirely.

#: Words that join parts and describe nothing.
_JOIN = {"a", "an", "the", "at", "in", "on", "with", "and", "near", "by", "of",
         "for", "from", "to", "my", "our", "his", "her", "their", "some", "while",
         "under", "inside", "outside", "beside", "next", "having", "wearing"}
#: Words that describe the next word rather than standing alone.
_DESCRIBES = {"red", "blue", "green", "yellow", "black", "white", "pink", "orange",
              "purple", "brown", "grey", "gray", "golden", "silver", "big", "small",
              "little", "old", "new", "young", "cute", "happy", "dark", "bright",
              "tall", "long", "short"}
#: Parts that are one thing although they are several words.
_WHOLE = ("group of people", "birthday party", "swimming pool", "ice cream",
          "christmas tree", "sea shore", "living room", "south indian")
PHRASE_SHARE = 0.25
MAX_PARTS = 4


def parts(query: str) -> list[str]:
    """The separate things a description asks for. One part means "treat it
    whole", which is what every one-idea query ("beach", "red car") gets."""
    q = " ".join((query or "").lower().split())
    keep: list[str] = []
    for w in _WHOLE:
        if w in q:
            keep.append(w)
            q = q.replace(w, " ")
    words = [w for w in q.split() if w not in _JOIN]
    out, pending = [], []
    for k, w in enumerate(words):
        if w in _DESCRIBES and k + 1 < len(words):
            pending.append(w)
            continue
        out.append(" ".join(pending + [w]))
        pending = []
    out += pending
    out = keep + out
    return out[:MAX_PARTS] if len(out) > 1 else [" ".join((query or "").lower().split())]


def _composite(idx, db, query: str, pieces: list[str], ids=None, limit: int = 300):
    """{photo id: combined margin} for a several-part description, over
    `ids` when given, else over the best candidates of each part."""
    qf = _embed(query)
    qs = [(p, _embed(p)) for p in pieces if threshold(p) is not None]
    qs = [(p, v) for p, v in qs if v is not None]
    if qf is None or len(qs) < 2:
        return None
    if ids is None:
        cand: set[int] = set()
        for _, v in qs:
            cand |= {pid for pid, _ in idx.margins_all(db, v, None, max(limit, 400))}
        cand |= {pid for pid, _ in idx.margins_all(db, qf, None, max(limit, 400))}
        ids = sorted(cand)
    full = idx.margins_for(db, qf, ids)
    each = [idx.margins_for(db, v, ids) for _, v in qs]
    out = {}
    for pid in ids:
        if pid not in full:
            continue
        weakest = min(m.get(pid, -1.0) for m in each)
        out[pid] = PHRASE_SHARE * full[pid] + (1 - PHRASE_SHARE) * weakest
    return out


def search(db, uid: int, query: str, limit: int = 300, within=None,
           floor: float | None = None) -> list[tuple[int, float]]:
    """Photos that look like `query`: [(photo id, margin)], best first.

    Only photos over the match line are returned, so an empty list means
    "nothing looks like that" — which raw nearest-neighbour could never say.
    `within` restricts the search to those photo ids. `floor` overrides the line.
    """
    query = " ".join((query or "").lower().split())
    if not query or not vision.clip_available():
        return []
    line = floor if floor is not None else threshold(query)
    if line is None:
        return []
    q = _embed(query)
    # No label vocabulary means no baseline, and a margin over nothing is a
    # raw score every photo would pass.
    if q is None or _label_field() is None:
        return []
    inside = None if within is None else np.array(sorted({int(i) for i in within}), np.int64)
    if inside is not None and not len(inside):
        return []
    idx = _index(db, uid)
    if idx is None:
        return []
    pieces = parts(query)
    with idx.lock:
        if len(pieces) > 1:
            ids = None if inside is None else [int(i) for i in inside]
            mixed = _composite(idx, db, query, pieces, ids=ids, limit=limit)
            if mixed is not None:
                ranked = sorted(mixed.items(), key=lambda kv: -kv[1])[:limit]
                return [(pid, round(m, 4)) for pid, m in ranked if m >= line]
        ranked = idx.margins_all(db, q, inside, limit)
    return [(pid, round(m, 4)) for pid, m in ranked if m >= line]


def margins(db, uid: int, query: str, ids) -> dict[int, float]:
    """How well each of these photos looks like `query` — for ranking photos
    already found by their words. Empty when the query means nothing to CLIP."""
    query = " ".join((query or "").lower().split())
    if not query or not vision.clip_available() or threshold(query) is None:
        return {}
    q = _embed(query)
    if q is None or _label_field() is None:
        return {}
    idx = _index(db, uid)
    if idx is None:
        return {}
    pieces = parts(query)
    with idx.lock:
        if len(pieces) > 1:
            mixed = _composite(idx, db, query, pieces, ids=[int(i) for i in ids])
            if mixed is not None:
                return mixed
        return idx.margins_for(db, q, ids)


def note_changed(uid: int, photo_id: int) -> None:
    """The indexer wrote (or rewrote) this photo's vector."""
    with _lock:
        idx = _indexes.get(uid)
    if idx is not None and idx.built:
        with idx.lock:
            idx.dirty.add(int(photo_id))


def forget(uid: int, photo_ids) -> None:
    """These photos were deleted for good."""
    with _lock:
        idx = _indexes.get(uid)
    if idx is not None and idx.built:
        with idx.lock:
            ids = {int(i) for i in photo_ids}
            idx.dirty -= ids
            for pid in ids:
                # `gone` only ever names ids held in the main arrays, so the
                # count the sync check compares against stays exact.
                if idx._in_main(pid):
                    idx.gone.add(pid)
                if pid in idx.tail_ids:
                    k = idx.tail_ids.index(pid)
                    del idx.tail_ids[k]; del idx.tail_vecs[k]


def invalidate(uid: int | None = None) -> None:
    """Throw the index away; the next search rebuilds it."""
    with _lock:
        if uid is None:
            _indexes.clear()
        else:
            _indexes.pop(uid, None)


def status() -> dict:
    with _lock:
        return {uid: ({"photos": len(i.ids) + len(i.tail_ids) - len(i.gone),
                       "tier": "exact" if i.full is not None else "summary",
                       "tail": len(i.tail_ids)} if i.built else {"tier": "building"})
                for uid, i in _indexes.items() if i.built or i.building is not None}
