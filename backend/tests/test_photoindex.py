"""The photo index: exact for a household library, a summary plus exact
re-scoring for a very large one, and current without rebuilding.

No CLIP model is needed: the vectors are made up, with the low-dimensional
shape real embeddings have (which is what makes a 128-number summary work).

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_photoindex.py -q
"""
from __future__ import annotations

import numpy as np
import pytest

from app import ist, photoindex, vision
from app.models import PhotoVector

UID = 7
RNG = np.random.default_rng(11)
_MIX = RNG.normal(size=(40, vision.CLIP_DIM)).astype(np.float32)


def _vectors(n: int) -> np.ndarray:
    x = RNG.normal(size=(n, 40)).astype(np.float32) @ _MIX
    x += 0.05 * RNG.normal(size=x.shape).astype(np.float32)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


LABELS = _vectors(30)


def _store(db, vecs: np.ndarray, first_id: int = 1, uid: int = UID) -> list[int]:
    ids = list(range(first_id, first_id + len(vecs)))
    db.bulk_save_objects([
        PhotoVector(photo_id=i, user_id=uid, model="test", vec=vision.pack(v),
                    created_at=ist.now()) for i, v in zip(ids, vecs)])
    db.commit()
    return ids


def _exact(vecs: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Margins straight from the definition, on the float16 the index stores."""
    v = vecs.astype(np.float16).astype(np.float32)
    return v @ q - np.median(v @ LABELS.T, axis=1)


@pytest.fixture(autouse=True)
def _fake_model(monkeypatch):
    """A query IS its vector here: tests register one under a name."""
    queries: dict[str, np.ndarray] = {}
    monkeypatch.setattr(vision, "clip_available", lambda: True)
    monkeypatch.setattr(photoindex, "_embed", lambda q: queries.get(q))
    monkeypatch.setattr(photoindex, "_label_field", lambda: LABELS)
    monkeypatch.setattr(photoindex, "query_quality", lambda q: "ok")
    photoindex.invalidate()
    yield queries
    photoindex.invalidate()


def test_exact_tier_matches_the_definition(db, _fake_model):
    vecs = _vectors(400)
    ids = _store(db, vecs)
    q = vecs[123]
    _fake_model["this one"] = q
    want = _exact(vecs, q)
    got = photoindex.search(db, UID, "this one", limit=50, floor=-1.0)
    assert got[0][0] == ids[123]
    order = np.argsort(-want)[:50]
    assert [pid for pid, _ in got] == [ids[i] for i in order]
    assert got[0][1] == pytest.approx(float(want[123]), abs=1e-3)
    assert photoindex.status()[UID]["tier"] == "exact"


def test_only_photos_over_the_line_come_back(db, _fake_model):
    vecs = _vectors(300)
    _store(db, vecs)
    _fake_model["q"] = vecs[5]
    want = _exact(vecs, vecs[5])
    got = photoindex.search(db, UID, "q", limit=300)
    assert len(got) == int((want >= photoindex.MATCH_MARGIN).sum())
    assert all(m >= photoindex.MATCH_MARGIN for _, m in got)


def test_a_query_the_model_cannot_read_finds_nothing(db, _fake_model, monkeypatch):
    vecs = _vectors(50)
    _store(db, vecs)
    _fake_model["mnbvcx"] = vecs[0]
    monkeypatch.setattr(photoindex, "query_quality", lambda q: "junk")
    assert photoindex.search(db, UID, "mnbvcx") == []
    assert photoindex.margins(db, UID, "mnbvcx", [1, 2]) == {}


def test_a_half_known_word_needs_a_stronger_match(monkeypatch):
    monkeypatch.setattr(photoindex, "query_quality", lambda q: "rare")
    assert photoindex.threshold("kolam") == photoindex.RARE_MARGIN > photoindex.MATCH_MARGIN


def test_summary_tier_finds_what_the_exact_scan_finds(db, _fake_model, monkeypatch):
    monkeypatch.setattr(photoindex, "EXACT_MAX", 500)
    monkeypatch.setattr(photoindex, "FIT_SAMPLE", 1500)
    vecs = _vectors(6000)
    ids = _store(db, vecs)
    recalls = []
    for k in (17, 2048, 5999):
        _fake_model["q"] = vecs[k]
        got = photoindex.search(db, UID, "q", limit=20, floor=-1.0)
        want = _exact(vecs, vecs[k])
        best = [ids[i] for i in np.argsort(-want)[:20]]
        assert got[0][0] == ids[k]
        # What it returns is scored exactly, not by the summary.
        assert got[0][1] == pytest.approx(float(want[k]), abs=1e-3)
        recalls.append(len({p for p, _ in got} & set(best)) / 20)
    assert photoindex.status()[UID]["tier"] == "summary"
    assert min(recalls) >= 0.95


def test_search_within_a_set_of_photos(db, _fake_model):
    vecs = _vectors(200)
    ids = _store(db, vecs)
    _fake_model["q"] = vecs[10]
    inside = set(ids[100:150])
    got = photoindex.search(db, UID, "q", limit=30, within=inside, floor=-1.0)
    assert got and {pid for pid, _ in got} <= inside
    assert photoindex.search(db, UID, "q", within=set(), floor=-1.0) == []


def test_new_changed_and_deleted_photos_without_a_rebuild(db, _fake_model, monkeypatch):
    vecs = _vectors(120)
    ids = _store(db, vecs[:100])
    _fake_model["q"] = vecs[110]
    assert ids[0] in dict(photoindex.search(db, UID, "q", limit=200, floor=-1.0))
    builds = []
    real = photoindex._Index.build
    monkeypatch.setattr(photoindex._Index, "build",
                        lambda self, d: (builds.append(1), real(self, d))[1])

    # Told about a new photo: there on the next search.
    new = _store(db, vecs[110:111], first_id=500)[0]
    photoindex.note_changed(UID, new)
    assert photoindex.search(db, UID, "q", limit=5, floor=-1.0)[0][0] == new

    # Not told (another process wrote it): found at the next sync.
    quiet = _store(db, vecs[111:112], first_id=600)[0]
    photoindex._indexes[UID].synced_at = 0
    assert quiet in dict(photoindex.search(db, UID, "q", limit=200, floor=-1.0))

    # Re-embedded: the new vector answers, the old one does not linger.
    db.merge(PhotoVector(photo_id=ids[3], user_id=UID, model="test",
                         vec=vision.pack(vecs[110]), created_at=ist.now()))
    db.commit()
    photoindex.note_changed(UID, ids[3])
    top = [p for p, _ in photoindex.search(db, UID, "q", limit=3, floor=-1.0)]
    assert ids[3] in top and top.count(ids[3]) == 1

    # Deleted for good.
    db.query(PhotoVector).filter(PhotoVector.photo_id == new).delete()
    db.commit()
    photoindex.forget(UID, [new])
    photoindex._indexes[UID].synced_at = 0
    assert new not in dict(photoindex.search(db, UID, "q", limit=200, floor=-1.0))
    assert builds == []


def test_the_tail_folds_into_the_main_arrays(db, _fake_model, monkeypatch):
    monkeypatch.setattr(photoindex, "TAIL_MAX", 10)
    vecs = _vectors(80)
    _store(db, vecs[:50])
    _fake_model["q"] = vecs[70]
    photoindex.search(db, UID, "q", floor=-1.0)
    more = _store(db, vecs[50:], first_id=1000)
    for pid in more:
        photoindex.note_changed(UID, pid)
    got = photoindex.search(db, UID, "q", limit=80, floor=-1.0)
    idx = photoindex._indexes[UID]
    assert idx.tail_ids == [] and len(idx.ids) == 80
    assert got[0][0] == more[20] and len(got) == 80


def test_rows_removed_behind_its_back_force_a_rebuild(db, _fake_model):
    vecs = _vectors(60)
    ids = _store(db, vecs)
    _fake_model["q"] = vecs[7]
    assert photoindex.search(db, UID, "q", limit=1, floor=-1.0)[0][0] == ids[7]
    db.query(PhotoVector).filter(PhotoVector.photo_id == ids[7]).delete()
    db.commit()
    photoindex._indexes[UID].synced_at = 0
    assert ids[7] not in dict(photoindex.search(db, UID, "q", limit=60, floor=-1.0))


def test_a_very_large_library_is_built_in_the_background(db, _fake_model, monkeypatch):
    monkeypatch.setattr(photoindex, "BACKGROUND_MIN", 30)
    vecs = _vectors(60)
    ids = _store(db, vecs)
    _fake_model["q"] = vecs[9]
    # Not ready yet: nothing by look, and nothing waited for.
    assert photoindex.search(db, UID, "q", floor=-1.0) == []
    assert photoindex.margins(db, UID, "q", ids[:3]) == {}
    thread = photoindex._indexes[UID].building
    if thread is not None:
        thread.join(10)
    assert photoindex.search(db, UID, "q", limit=1, floor=-1.0)[0][0] == ids[9]


def test_a_large_library_rebuilds_beside_the_old_index(db, _fake_model, monkeypatch):
    vecs = _vectors(80)
    ids = _store(db, vecs)
    _fake_model["q"] = vecs[3]
    assert photoindex.search(db, UID, "q", limit=1, floor=-1.0)[0][0] == ids[3]
    old = photoindex._indexes[UID]
    monkeypatch.setattr(photoindex, "BACKGROUND_MIN", 30)
    # Rows removed behind its back: the count no longer adds up.
    db.query(PhotoVector).filter(PhotoVector.photo_id == ids[3]).delete()
    db.commit()
    old.synced_at = 0
    photoindex.search(db, UID, "q", floor=-1.0)          # answered by the old index
    if old.building is not None:
        old.building.join(10)
    fresh = photoindex._indexes[UID]
    assert fresh is not old and fresh.built
    assert ids[3] not in dict(photoindex.search(db, UID, "q", limit=80, floor=-1.0))


def test_one_user_never_sees_anothers_photos(db, _fake_model):
    vecs = _vectors(40)
    mine = _store(db, vecs[:20])
    _store(db, vecs[20:], first_id=900, uid=UID + 1)
    _fake_model["q"] = vecs[30]
    got = photoindex.search(db, UID, "q", limit=100, floor=-1.0)
    assert {p for p, _ in got} == set(mine)


def test_margins_for_particular_photos(db, _fake_model):
    vecs = _vectors(90)
    ids = _store(db, vecs)
    _fake_model["q"] = vecs[4]
    want = _exact(vecs, vecs[4])
    got = photoindex.margins(db, UID, "q", [ids[4], ids[50], 99999])
    assert set(got) == {ids[4], ids[50]}
    assert got[ids[50]] == pytest.approx(float(want[50]), abs=1e-3)


def test_a_damaged_vector_is_skipped_not_fatal(db, _fake_model):
    vecs = _vectors(10)
    ids = _store(db, vecs)
    db.add(PhotoVector(photo_id=777, user_id=UID, model="test", vec=b"\x00" * 10,
                       created_at=ist.now()))
    db.commit()
    _fake_model["q"] = vecs[2]
    got = photoindex.search(db, UID, "q", limit=20, floor=-1.0)
    assert got[0][0] == ids[2] and 777 not in dict(got)


@pytest.mark.skipif(not vision.CLIP_TEXT.exists(), reason="CLIP model not installed")
def test_keyboard_noise_is_recognised_by_the_real_tokeniser(monkeypatch):
    monkeypatch.undo()                       # the real query_quality
    if not vision.clip_available():
        pytest.skip("CLIP unavailable")
    for word in ("beach", "food", "red car", "birthday cake", "temple"):
        assert photoindex.query_quality(word) == "ok", word
    for word in ("dosa", "kolam", "mehndi"):
        assert photoindex.query_quality(word) == "rare", word
    for word in ("qwertyuiop", "mnbvcx", "xkcd blorf", "fjdkslah", "plm okn"):
        assert photoindex.query_quality(word) == "junk", word


def test_a_description_is_split_into_the_things_it_asks_for():
    assert photoindex.parts("beach") == ["beach"]
    assert photoindex.parts("red car") == ["red car"]
    assert photoindex.parts("people at a temple") == ["people", "temple"]
    assert photoindex.parts("wedding jewellery") == ["wedding", "jewellery"]
    assert photoindex.parts("child in a red shirt at the beach") == ["child", "red shirt", "beach"]
    assert photoindex.parts("group of people eating ice cream") == ["group of people", "ice cream", "eating"]


def test_several_things_rank_by_the_one_shown_least(db, _fake_model):
    vecs = _vectors(300)
    ids = _store(db, vecs)
    a, b = vecs[10], vecs[20]
    both = (a + b) / np.linalg.norm(a + b)
    pair = _store(db, both[None, :], first_id=5000)[0]
    _fake_model["temple"] = a
    _fake_model["people"] = b
    _fake_model["people at a temple"] = both
    got = [p for p, _ in photoindex.search(db, UID, "people at a temple", limit=5, floor=-1.0)]
    # The photo with BOTH leads, ahead of one that is only a temple.
    assert got[0] == pair
    assert got.index(pair) < (got.index(ids[10]) if ids[10] in got else 99)
    m = photoindex.margins(db, UID, "people at a temple", [pair, ids[10], ids[30]])
    assert set(m) == {pair, ids[10], ids[30]} and m[pair] > m[ids[10]]
