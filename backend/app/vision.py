"""Local image understanding: face detection/recognition and CLIP embeddings.

Everything runs in-process on the CPU. Nothing is uploaded anywhere — the whole
point of the app is that the photos stay on the machine that owns them, and an
image-understanding feature that phoned home would quietly undo that.

Models live in backend/models and are loaded lazily on first use, because most
requests never touch them and they cost ~190 MB of RAM once resident:

    face_detection_yunet_2023mar.onnx     0.2 MB   finds faces
    face_recognition_sface_2021dec.onnx    39 MB   128-d identity vector
    clip/vision_model_quantized.onnx       85 MB   512-d image vector
    clip/text_model_quantized.onnx         62 MB   512-d text vector

If a model file is absent the corresponding feature reports itself unavailable
rather than raising — a fresh checkout without the models must still run.
"""
import os
import sys
import threading
from pathlib import Path

import numpy as np

from .config import BACKEND_DIR


def _resolve_models_dir() -> "Path":
    """Find the models wherever the build actually put them.

    A packaged app does NOT keep data beside the code. PyInstaller drops `datas`
    into `_internal` on Windows and into `Contents/Resources` on a macOS .app,
    while the compiled code lives in `Contents/Frameworks`. So `BACKEND_DIR/models`
    — derived from the module's __file__ — points at neither in a frozen build.
    Guessing one path is exactly how face grouping stayed dead on every customer
    copy: the models were bundled (3.29) but `faces_available()` still looked in
    the wrong place. This SEARCHES the places they can be and returns the one that
    actually holds them.
    """
    marker = "face_detection_yunet_2023mar.onnx"
    cands: list[Path] = []
    env = os.environ.get("MODELS_DIR")
    if env:
        cands.append(Path(env))
    cands.append(BACKEND_DIR / "models")
    if getattr(sys, "frozen", False):
        meip = getattr(sys, "_MEIPASS", "")
        if meip:
            m = Path(meip)
            cands.append(m / "backend" / "models")                      # Win _internal
            cands.append(m.parent / "Resources" / "backend" / "models")  # .app: Frameworks -> Resources
        exe = Path(sys.executable).resolve()
        cands.append(exe.parent / "_internal" / "backend" / "models")
        cands.append(exe.parent.parent / "Resources" / "backend" / "models")  # Contents/MacOS -> Contents/Resources
    for c in cands:
        try:
            if (c / marker).is_file():
                return c
        except OSError:
            pass
    return BACKEND_DIR / "models"


MODELS = _resolve_models_dir()
CLIP_DIR = MODELS / "clip"

YUNET = MODELS / "face_detection_yunet_2023mar.onnx"
SFACE = MODELS / "face_recognition_sface_2021dec.onnx"
CLIP_VISION = CLIP_DIR / "vision_model_quantized.onnx"
CLIP_TEXT = CLIP_DIR / "text_model_quantized.onnx"

# SFace produces 128 floats; CLIP ViT-B/32 produces 512.
FACE_DIM, CLIP_DIM = 128, 512
# Faces are detected on a copy no larger than this; see detect_faces.
DETECT_MAX_SIDE = 1920

# CLIP's published preprocessing constants — the model is only accurate on input
# normalised exactly the way it was trained.
_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
_STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
_SIDE = 224

# Reentrant on purpose: the lazy loaders nest. Building the prompt matrix holds
# this lock and then calls embed_text(), which loads the text model and takes it
# again — a plain Lock deadlocks there, freezing the indexer on the first photo
# that contains a face.
_lock = threading.RLock()
_state: dict = {}


def faces_available() -> bool:
    return YUNET.is_file() and SFACE.is_file()


def clip_available() -> bool:
    return CLIP_VISION.is_file() and CLIP_TEXT.is_file() and (CLIP_DIR / "tokenizer.json").is_file()


def status() -> dict:
    return {"faces": faces_available(), "clip": clip_available()}


# --------------------------------------------------------------------- faces
def _face_models():
    """(detector, recogniser), created once. Guarded because FastAPI serves from a
    thread pool and two concurrent uploads would otherwise both build them."""
    if "face" not in _state:
        with _lock:
            if "face" not in _state:
                import cv2
                det = cv2.FaceDetectorYN.create(str(YUNET), "", (320, 320), 0.6, 0.3, 5000)
                rec = cv2.FaceRecognizerSF.create(str(SFACE), "")
                _state["face"] = (det, rec)
    return _state["face"]


def detect_faces(bgr: "np.ndarray") -> list[dict]:
    """Every face in one image, as {embedding, bbox, score}.

    `bgr` is an OpenCV-order array (what cv2.imread returns). Returns [] when the
    models are missing or the image has no faces — callers treat faces as a bonus,
    never a requirement for an upload to succeed.
    """
    if not faces_available() or bgr is None or bgr.size == 0:
        return []
    import cv2
    det, rec = _face_models()
    height, width = bgr.shape[:2]
    # DETECT ON A COPY NO LARGER THAN 1920px, then map the boxes back. YuNet's
    # anchors stop at faces a few hundred pixels wide, so on a 12 MP original
    # a close-up face (1000px+) was simply not found: measured on 250 real
    # photos, the widest face detected at full size was 513px, and only 1 of
    # 970 faces was over 500px; at 1920px it found 37. Small faces are
    # unaffected (980 vs 970 found). Alignment and the embedding still use
    # the ORIGINAL pixels, so identity quality does not drop.
    scale = min(1.0, DETECT_MAX_SIDE / float(max(height, width)))
    small = bgr if scale >= 1.0 else cv2.resize(
        bgr, (max(1, int(width * scale)), max(1, int(height * scale))),
        interpolation=cv2.INTER_AREA)
    # YuNet needs the exact frame size before every detect() call.
    det.setInputSize((small.shape[1], small.shape[0]))
    try:
        _, found = det.detect(small)
    except Exception:
        return []
    if found is None:
        return []
    if scale < 1.0:
        found = found.copy()
        found[:, :14] /= scale   # box (4) + five landmarks (10); not the score

    out = []
    for row in found:
        try:
            aligned = rec.alignCrop(bgr, row)
            vec = rec.feature(aligned).ravel().astype(np.float32)
        except Exception:
            continue  # one unreadable face must not lose the others
        x, y, w, h = (int(v) for v in row[:4])
        out.append({
            "embedding": vec,
            "bbox": [x, y, w, h],
            # The five points YuNet already computed and this threw away:
            # right eye, left eye, nose, right mouth corner, left mouth
            # corner. They are what tells a face looking at the camera from
            # one turned half away — the nose sits midway between the eyes on
            # one and hard against an eye on the other — and that is the
            # difference between a portrait somebody can name and one they
            # cannot.
            "landmarks": [(float(row[4 + i * 2]), float(row[5 + i * 2]))
                          for i in range(5)] if len(row) >= 14 else None,
            "score": float(row[14]) if len(row) > 14 else None,
        })
    return out


def frontality(landmarks) -> float:
    """How square-on a face is, from 0 (profile) to 1 (facing the camera).

    Measured as how central the nose is between the eyes. On a face looking
    at the lens the nose sits midway; as the head turns it slides towards the
    nearer eye until, in profile, it is past it. Nothing else in the five
    points is as reliable — mouth corners move when somebody talks or smiles,
    and eye spacing alone cannot tell a turned head from a narrow one.

    Returns 0.0 when there are no landmarks, so a caller that cannot measure
    ranks a face last rather than treating it as perfect.
    """
    if not landmarks or len(landmarks) < 3:
        return 0.0
    (rx, ry), (lx, ly), (nx, ny) = landmarks[0], landmarks[1], landmarks[2]
    span = abs(lx - rx)
    if span < 1e-6:
        return 0.0
    # 0 when the nose is exactly between the eyes, 1 when it is at one of
    # them. Inverted so bigger is better, and clamped because a nose can
    # sit outside the eye span entirely on a full profile.
    off = abs((nx - (rx + lx) / 2) / span) * 2
    front = max(0.0, 1.0 - off)
    # A steeply tilted head is also a poor portrait even when square-on, and
    # the eye line is what shows it.
    roll = abs(ly - ry) / span
    return front * max(0.0, 1.0 - min(1.0, roll))


def cosine(a, b) -> float:
    """Similarity of two vectors; 0 when either is empty or degenerate."""
    a = np.asarray(a, np.float32).ravel()
    b = np.asarray(b, np.float32).ravel()
    if a.size == 0 or a.size != b.size:
        return 0.0
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(a @ b / (na * nb)) if na and nb else 0.0


# ---------------------------------------------------------------------- CLIP
def _clip_vision():
    if "clip_v" not in _state:
        with _lock:
            if "clip_v" not in _state:
                import onnxruntime as ort
                _state["clip_v"] = ort.InferenceSession(
                    str(CLIP_VISION), providers=["CPUExecutionProvider"])
    return _state["clip_v"]


def _clip_text():
    if "clip_t" not in _state:
        with _lock:
            if "clip_t" not in _state:
                import onnxruntime as ort
                # The `tokenizers` library reads the same tokenizer.json that
                # transformers' CLIPTokenizerFast wraps, and gives identical ids
                # (checked on 12 queries incl. Kannada, Hindi, emoji, 400 chars).
                # Importing transformers cost 2.7 s and a lot of memory on the
                # first search after every restart; this loads in 0.1 s.
                from tokenizers import Tokenizer
                # An unpadded copy, for counting the pieces a word breaks into.
                _state["clip_tok_plain"] = Tokenizer.from_file(str(CLIP_DIR / "tokenizer.json"))
                tok = Tokenizer.from_file(str(CLIP_DIR / "tokenizer.json"))
                pad = "<|endoftext|>"
                tok.enable_truncation(77)
                tok.enable_padding(length=77, pad_id=tok.token_to_id(pad), pad_token=pad)
                _state["clip_t"] = (
                    ort.InferenceSession(str(CLIP_TEXT), providers=["CPUExecutionProvider"]),
                    tok,
                )
    return _state["clip_t"]


def _preprocess(pil) -> "np.ndarray":
    """Resize short side to 224, centre-crop, normalise — CLIP's exact recipe."""
    image = pil.convert("RGB")
    w, h = image.size
    scale = _SIDE / min(w, h)
    image = image.resize((max(_SIDE, round(w * scale)), max(_SIDE, round(h * scale))))
    w, h = image.size
    left, top = (w - _SIDE) // 2, (h - _SIDE) // 2
    arr = np.asarray(image.crop((left, top, left + _SIDE, top + _SIDE)), np.float32) / 255.0
    return ((arr - _MEAN) / _STD).transpose(2, 0, 1)[None]


def embed_image(pil) -> "np.ndarray | None":
    """512-d unit vector describing what is in the picture, or None."""
    if not clip_available():
        return None
    try:
        raw = _clip_vision().run(None, {"pixel_values": _preprocess(pil)})[0]
    except Exception:
        return None
    return _unit(raw.ravel().astype(np.float32))


def clip_token_count(word: str) -> int:
    """How many CLIP tokens a word breaks into, without the start/end markers."""
    _clip_text()
    return len(_state["clip_tok_plain"].encode(word, add_special_tokens=False).ids)


def embed_text(query: str) -> "np.ndarray | None":
    """512-d unit vector in the SAME space as embed_image, so a dot product between
    them is a relevance score."""
    if not clip_available() or not (query or "").strip():
        return None
    session, tokeniser = _clip_text()
    try:
        ids = np.array([tokeniser.encode(query.strip()).ids], dtype=np.int64)
        raw = session.run(None, {"input_ids": ids})[0]
    except Exception:
        return None
    return _unit(raw.ravel().astype(np.float32))


# Zero-shot check for "is this a picture OF someone, or a picture of a thing that
# happens to contain a face?" — a scanned ID card, a screenshot of a chat, a poster.
# Those faces must not become People: the ID photo on a driving licence is not a
# person you took a photo of.
_PERSON_PROMPTS = [
    "a photo of a person", "a portrait photograph of a person",
    "a candid snapshot of people", "a selfie",
]
_DOCUMENT_PROMPTS = [
    "a screenshot of a phone or computer screen", "a scanned paper document",
    "a page of printed text", "an identity card or licence card",
    "a receipt or an invoice", "a chart or a diagram",
]
# Measured, not guessed: over 40 real portraits the person-minus-document margin
# never fell below -0.011, while synthetic documents, ID cards, screenshots and
# receipts all sat at -0.024 or lower. -0.02 is the gap between those two, and it
# errs towards keeping people — wrongly dropping a real face is worse than letting
# the odd document through.
DOCUMENT_MARGIN = -0.02


def _prompt_matrix():
    if "prompts" not in _state:
        with _lock:
            if "prompts" not in _state:
                _state["prompts"] = (
                    np.array([embed_text(t) for t in _PERSON_PROMPTS]),
                    np.array([embed_text(t) for t in _DOCUMENT_PROMPTS]),
                )
    return _state["prompts"]


def looks_like_document(image_vec: "np.ndarray | None") -> bool:
    """True when the picture is a document/screenshot rather than a photo of people.

    Takes the CLIP vector the indexer already computed, so this costs one small
    matrix multiply rather than another model run.
    """
    if image_vec is None or not clip_available():
        return False
    try:
        person, document = _prompt_matrix()
        margin = float((person @ image_vec).max()) - float((document @ image_vec).max())
    except Exception:
        return False
    return margin < DOCUMENT_MARGIN


#: The things worth being able to BROWSE, as opposed to search for.
#:
#: Zero-shot against CLIP: each label is turned into a text embedding once and
#: compared with the photo vector the indexer already computed, so labelling a
#: photo costs one small matrix multiply and no second model. That is real
#: classification — the same mechanism looks_like_document() already uses —
#: and not a keyword rule pretending to be vision.
#:
#: Deliberately a short, concrete list. CLIP scores anything you ask it, so a
#: vocabulary of five hundred abstractions would produce five hundred confident
#: wrong answers; these are categories a household actually sorts by.
LABELS: tuple[str, ...] = (
    "dog", "cat", "bird", "flowers", "tree", "mountain", "beach", "sunset",
    "sky", "snow", "water", "boat", "car", "bicycle", "motorbike", "train",
    "aeroplane", "road", "building", "temple", "church", "bridge", "city",
    "food", "drink", "cake", "restaurant", "kitchen", "market",
    "baby", "child", "group of people", "wedding", "birthday party",
    "concert", "sports", "swimming pool", "garden", "forest", "desert",
    "night", "fireworks", "book", "computer", "phone", "handwriting",
    "whiteboard", "receipt", "screenshot", "map", "chart", "jewellery",
    "clothing", "shoes", "furniture", "painting", "statue",
)

#: A label is kept only well clear of the field. CLIP's raw scores are not
#: probabilities and their absolute value drifts with the prompt, so the test
#: is relative: how far above the MEDIAN label this one scored. An absolute
#: threshold would be tuned to one machine's photos and would ship a
#: classifier that labels everything "sky".
#:
#: MEASURED, not chosen. The first value here was 0.045, picked by eye, and it
#: rejected every correct label on two of three test images — the model was
#: discriminating perfectly and the cut was simply above the signal. Observed
#: margins on the test images in verify_labels.py:
#:
#:     forest image   forest +0.038  tree +0.028  garden +0.028
#:                    ...then noise: mountain +0.018, bridge +0.018
#:     night image    night  +0.032  city +0.031  building +0.026
#:                    ...then noise: screenshot +0.022, fireworks +0.015
#:
#: so the true labels sit around +0.026 to +0.038 and the noise below +0.022.
#: 0.025 separates them with a little room either side.
#:
#: THE LIMIT OF THAT MEASUREMENT: those are drawn images, not photographs,
#: because there is no photo library on the machine this was tuned on. A real
#: camera roll may well sit differently and this number should be re-measured
#: against one. It is a starting point with a stated basis, not a final value.
LABEL_MARGIN = 0.025

#: And never more than this many per photo. A picture is about two or three
#: things; a list of twelve is noise that makes the category browser useless.
LABEL_MAX = 5


def _label_matrix():
    if "labels" not in _state:
        with _lock:
            if "labels" not in _state:
                vecs = [embed_text("a photo of " + t) for t in LABELS]
                keep = [(t, v) for t, v in zip(LABELS, vecs) if v is not None]
                _state["labels"] = (
                    [t for t, _ in keep],
                    np.array([v for _, v in keep]) if keep else None,
                )
    return _state["labels"]


def label_image(image_vec: "np.ndarray | None") -> list[tuple[str, float]]:
    """What is in this picture, as (label, score), strongest first.

    Takes the CLIP vector the indexer already computed. Returns [] rather than
    guessing when nothing stands out, which is the common and correct answer
    for a photo of a wall.
    """
    if image_vec is None or not clip_available():
        return []
    try:
        names, mat = _label_matrix()
        if mat is None or not len(names):
            return []
        scores = mat @ image_vec
        median = float(np.median(scores))
        out = [(names[i], float(scores[i])) for i in range(len(names))
               if float(scores[i]) - median >= LABEL_MARGIN]
        out.sort(key=lambda x: -x[1])
        return out[:LABEL_MAX]
    except Exception:
        return []


def _unit(vec: "np.ndarray") -> "np.ndarray":
    norm = np.linalg.norm(vec)
    return vec / norm if norm else vec


# Vectors are stored as float16: half the bytes for a similarity difference far
# below what any ranking would notice (5,000 photos ≈ 5 MB instead of 10 MB).
def pack(vec: "np.ndarray") -> bytes:
    return np.asarray(vec, np.float16).tobytes()


def unpack(blob: bytes, dim: int = CLIP_DIM) -> "np.ndarray":
    arr = np.frombuffer(blob, np.float16).astype(np.float32)
    return arr if arr.size == dim else np.zeros(dim, np.float32)
