"""Finding a document the way Drive does (17 Dec 2026).

One ranking for every place a file is searched — Files, Docs, Sheets and the
global search — built on the global search's scoring (whole word, start of a
word, typos, synonyms, meaning) rather than beside it. Before this the Files
screen ran a plain LIKE '%query%', which needs the words in that exact order
and spelling, ranked nothing (favourites and dates decided the order), and
never looked at the file name or the folder; Docs and Sheets only filtered by
title in the browser.

What a query can say, as in Drive:

  * words, in any order, with typos and synonyms          rent agreemnt 2024
  * "an exact phrase" — required                          "rental agreement"
  * -word — leave out anything that says it               invoice -amazon
  * a type — pdf, excel, word, slides, image, zip …        insurance pdf

Each document is read through: title, file name, number, category, type, the
folders it sits in, notes, and the words inside the file (OCR for scans and
pictures, the text of Word, Excel, PowerPoint and text files — see
indexer.index_ocr_doc). A word found many times inside a file counts a little
more than one found once. Every result says why it matched and, when it was
inside the file, shows the words around it.
"""
from __future__ import annotations

import re
from collections import Counter

from .models import Document, DocumentFolder

#: Words in the file that are scored. More than enough to find a document by
#: what it says; the indexer stores at most 60 KB.
CONTENT_CHARS = 20000
#: Characters of context in a snippet around the first match.
SNIPPET_BEFORE, SNIPPET_AFTER = 60, 100
#: What a word found inside the file again and again can add, at most.
TF_MOST = 0.25
#: An exact phrase in the title or file name.
PHRASE_HEADLINE = 0.5
#: Starred files rise a little among equals; never past a better match.
FAVOURITE = 0.04

#: Words people use for a kind of file, by extension.
_TYPE_WORDS = [
    ({"pdf"}, "pdf"),
    ({"xlsx", "xls", "xlsm", "ods", "csv", "tsv"},
     "excel sheet sheets spreadsheet spreadsheets xlsx xls csv"),
    ({"docx", "doc", "odt", "rtf"}, "word doc docx"),
    ({"pptx", "ppt", "odp"}, "powerpoint ppt pptx slides presentation deck"),
    ({"jpg", "jpeg", "png", "webp", "heic", "heif", "bmp", "gif"},
     "image images picture photo scan jpg jpeg png"),
    ({"txt", "md", "log"}, "text txt"),
    ({"zip", "rar", "7z", "gz", "tar"}, "zip archive compressed"),
    ({"mp4", "mov", "mkv", "webm", "avi"}, "video"),
    ({"mp3", "m4a", "wav", "aac", "ogg", "flac"}, "audio music song"),
]
TYPE_WORDS = {e: words for exts, words in _TYPE_WORDS for e in exts}

_QUOTED = re.compile(r'"([^"]+)"')

#: The most of a query that is read, and the most words, phrases and
#: exclusions kept from it (see parse).
MAX_QUERY_CHARS = 200
MAX_TERMS = 12


def _gs():
    # The global search owns the shared scoring. Imported late: it imports this
    # module for its own documents group.
    from .routers import search
    return search


def parse(query: str) -> dict:
    """Words, required phrases and excluded words out of what was typed."""
    gs = _gs()
    # Bounded: every term is matched against every file (up to 2000), with
    # typo tolerance, so a pasted page of text as the "query" was minutes of
    # work for one request. Nobody searches with more than a sentence.
    raw = (query or "").strip()[:MAX_QUERY_CHARS]
    phrases = [p for p in (" ".join(gs._WORD.findall(gs._norm(m)))
                           for m in _QUOTED.findall(raw)) if p]
    rest = _QUOTED.sub(" ", raw)
    excludes, words = [], []
    for tok in rest.split():
        if tok.startswith("-") and len(tok) > 2:
            excludes += gs._WORD.findall(gs._norm(tok[1:]))
        else:
            words += gs._WORD.findall(gs._norm(tok))
    for p in phrases:                 # a phrase's words are also words to match
        words += p.split()
    terms: list[str] = []
    for w in re.sub(r"(?<=\d),(?=\d)", "", " ".join(words)).split():
        if w in gs.STOP and w not in ("last", "year", "month"):
            continue
        if len(w) < 2 and not w.isdigit():
            continue
        if w not in terms:
            terms.append(w)
    return {"text": raw, "terms": terms[:MAX_TERMS], "phrases": phrases[:MAX_TERMS],
            "excludes": excludes[:MAX_TERMS]}


def folder_paths(db, uid: int) -> dict[int, str]:
    """Every folder's full path ("Home / Insurance / 2024"), in one query."""
    rows = (db.query(DocumentFolder.id, DocumentFolder.name, DocumentFolder.parent_id)
            .filter(DocumentFolder.user_id == uid, DocumentFolder.is_trashed == 0).all())
    by_id = {r.id: r for r in rows}
    out: dict[int, str] = {}
    for r in rows:
        names, seen, cur = [], set(), r
        while cur is not None and cur.id not in seen and len(names) < 20:
            seen.add(cur.id)
            names.append(cur.name or "")
            cur = by_id.get(cur.parent_id)
        out[r.id] = " / ".join(reversed(names))
    return out


def _stem(name) -> str:
    name = str(name or "")
    return name.rsplit(".", 1)[0] if "." in name else name


def fields(d: Document, paths: dict[int, str]):
    gs = _gs()
    F = gs._Field
    ext = (d.ext or "").lower()
    return [
        F(d.title, 1.0),
        F(_stem(d.orig_name).replace("_", " ").replace("-", " "), 0.85, "file name"),
        F(d.doc_number, 0.9, "number"),
        F(d.category, 0.6, "category"),
        F(f"{ext} {TYPE_WORDS.get(ext, '')} {d.kind or ''}", 0.6, "type"),
        F(paths.get(d.folder_id, "") if d.folder_id else "", 0.55, "folder"),
        F(d.notes, 0.6, "notes"),
        F((d.ocr_text or "")[:CONTENT_CHARS], 0.45, "inside the file"),
    ]


def snippet(text: str, alts: list[set[str]]) -> str | None:
    """The words around the first place any query word appears in the file."""
    if not text:
        return None
    gs = _gs()
    low = gs._norm(text)
    if len(low) != len(text):       # an accent folded away: positions moved
        text = low
    best = None
    for group in alts:
        for a in group:
            m = re.search(r"\b" + re.escape(a), low)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), m.end())
    if best is None:
        return None
    s, e = max(0, best[0] - SNIPPET_BEFORE), min(len(text), best[1] + SNIPPET_AFTER)
    while s > 0 and not text[s - 1].isspace() and best[0] - s < SNIPPET_BEFORE + 15:
        s -= 1
    while e < len(text) and not text[e].isspace() and e - best[1] < SNIPPET_AFTER + 15:
        e += 1
    out = re.sub(r"\s+", " ", text[s:e]).strip()
    return ("… " if s > 0 else "") + out + (" …" if e < len(text) else "")


def _alts(terms: list[str]) -> list[set[str]]:
    syn = _gs()._SYN
    return [(syn.get(t) or {t}) | {t} for t in terms]


def rank(db, uid: int, q: str, query=None, cap: int = 2000):
    """Documents for a query, best first.

    `query` is a Document query already narrowed by the screen (a folder, a
    type, Docs only…); by default all of this person's files outside the bin.
    Returns (hits, relaxed) where each hit is {doc, score, why, snippet}.
    """
    gs = _gs()
    p = parse(q)
    terms, phrases, excludes = p["terms"], p["phrases"], p["excludes"]
    if query is None:
        query = db.query(Document).filter(Document.user_id == uid, Document.is_trashed == 0)
    rows = query.order_by(Document.updated_at.desc(), Document.id.desc()).limit(cap).all()
    if not terms and not excludes:
        return [], False
    paths = folder_paths(db, uid)
    alts = _alts(terms)
    phrase = " ".join(terms)
    ex = set(excludes)

    kept = []
    for i, d in enumerate(rows):
        fs = fields(d, paths)
        if ex and any(ex & f.words for f in fs):
            continue
        if phrases:
            hay = " ".join(" ".join(gs._WORD.findall(f.text)) for f in fs)
            if not all(ph in hay for ph in phrases):
                continue
        kept.append((i, d, fs, gs._score(fs, alts, phrase) if terms else (0.0, 0, None)))

    def score(strict: bool):
        need = len(terms) if strict else max(1, (len(terms) + 1) // 2)
        out = []
        for i, d, fs, (s, m, why) in kept:
            if terms and (m < need or s <= 0):
                continue
            content = fs[-1]
            bonus = 0.0
            if terms and content.text:
                counts = Counter(gs._WORD.findall(content.text))
                for group in alts:
                    tf = sum(counts.get(a, 0) for a in group)
                    if tf:
                        bonus += TF_MOST * tf / (tf + 1.5)
            if phrases and any(ph in f.text for f in fs[:2] for ph in phrases):
                bonus += PHRASE_HEADLINE
            bonus += FAVOURITE * int(d.is_favorite or 0) + 0.05 / (1 + i)
            # The original text for the snippet, not the folded copy scored.
            out.append({"doc": d, "score": s * (1 if strict else 0.6) + bonus,
                        "why": why, "content": (d.ocr_text or "")[:CONTENT_CHARS]})
        return out

    hits, relaxed = score(True), False
    if not hits and len(terms) > 1:
        hits, relaxed = score(False), True
    if not hits and terms:
        # No shared word at all: the meaning model ("mortgage" → home loan).
        sims = gs._meanings(" ".join(terms), kept)
        if sims:
            for k, (i, d, fs, _s) in enumerate(kept):
                if sims[k] >= gs.meaning.FLOOR:
                    hits.append({"doc": d, "score": sims[k] + 0.05 / (1 + i),
                                 "why": "similar meaning", "content": ""})
            relaxed = bool(hits)
    hits.sort(key=lambda h: -h["score"])
    for h in hits:
        title = gs._norm(f"{h['doc'].title} {h['doc'].orig_name}")
        # A snippet earns its space when the title alone does not explain it.
        h["snippet"] = (snippet(h.pop("content"), alts)
                        if not all(any(a in title for a in g) for g in alts) else None)
        if h["snippet"] is None:
            h.pop("content", None)
    return hits, relaxed


def rank_folders(db, uid: int, q: str, limit: int = 20) -> list:
    """Folders whose name (or the folders around it) matches."""
    gs = _gs()
    p = parse(q)
    if not p["terms"]:
        return []
    alts = _alts(p["terms"])
    paths = folder_paths(db, uid)
    rows = (db.query(DocumentFolder)
            .filter(DocumentFolder.user_id == uid, DocumentFolder.is_trashed == 0).all())
    out = []
    for f in rows:
        fs = [gs._Field(f.name, 1.0), gs._Field(paths.get(f.id, ""), 0.55, "folder")]
        s, m, _why = gs._score(fs, alts, " ".join(p["terms"]))
        if m >= len(alts) and s > 0 and gs._score(fs[:1], alts, "")[1]:
            out.append((s, f))
    out.sort(key=lambda t: -t[0])
    return [f for _s, f in out[:limit]]
