"""Anonymity guard: finds the creator's name, email, employer and university in the speech.

Terms live in `style/anonymity.json` (git-ignored). The template is `style/anonymity.example.json`.
This only sees what is SPOKEN. The screen (screenshots, open tabs, badges) still needs a human
look — the `check-anonymity` skill has the list of what to look for.
"""

from __future__ import annotations

import re
import unicodedata

from editor.core import ANONYMITY, read_json, warn

# Spoken email in Portuguese or English: "fulano arroba gmail ponto com" / "john at gmail dot com"
EMAIL = re.compile(r"[\w.+-]+\s*(@|arroba|\bat\b)\s*[\w-]+\s*(\.|ponto|\bdot\b)\s*\w+", re.I)
WINDOW = 6


def _normal(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9@. ]+", " ", t)


def load_terms() -> list[str]:
    path = ANONYMITY
    if not path.exists():
        warn("No style/anonymity.json: copy style/anonymity.example.json and fill in your terms.")
        return []
    return [_normal(t).strip() for t in read_json(path).get("terms", []) if t.strip()]


def find(words: list[dict], terms: list[str] | None = None) -> list[dict]:
    """Return [{first, last, term, start}] for each hit in the transcript."""
    terms = load_terms() if terms is None else [_normal(t).strip() for t in terms]
    normal = [_normal(w["text"]).strip() for w in words]
    hits = []
    for term in terms:
        parts = term.split()
        k = len(parts)
        for i in range(len(normal) - k + 1):
            if normal[i:i + k] == parts:
                hits.append({"first": i, "last": i + k - 1, "term": term, "start": words[i]["start"]})
    for i in range(len(words)):
        chunk = " ".join(w["text"] for w in words[i:i + WINDOW])
        if EMAIL.search(chunk) and not any(h["first"] <= i <= h["last"] for h in hits):
            hits.append({"first": i, "last": min(i + WINDOW, len(words)) - 1, "term": "email", "start": words[i]["start"]})
    return sorted(hits, key=lambda h: h["first"])


def leaks(hits: list[dict], kept_indices: set[int]) -> list[dict]:
    """Hits that are still in the video after the cuts."""
    return [h for h in hits if any(i in kept_indices for i in range(h["first"], h["last"] + 1))]
