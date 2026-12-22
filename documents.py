"""PDF donnés en contexte : lus sur ce PC, et seuls les passages utiles à une demande sont envoyés à l'IA."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from engine import fold

MAX_BYTES = 50_000_000
MAX_PAGES = 400
MAX_CHARS = 1_000_000
PASSAGE = 700


@dataclass(frozen=True)
class Document:
    name: str
    pages: int
    passages: tuple[tuple[int, str], ...]  # Page number and text.

    @cached_property
    def index(self):
        return tuple(terms(text) for _, text in self.passages)


def terms(text: str) -> set[str]:
    """Word beginnings, so that « livraison » also finds « livraisons »."""
    return {word[:7] for word in re.findall(r"[a-z0-9]+", fold(text)) if len(word) > 3 or word.isdigit()}


def read_pdf(path: str | Path) -> Document:
    from pypdf import PdfReader  # Loaded only when a PDF is added.
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Ce PDF dépasse 50 Mo.")
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("Ce PDF est protégé par un mot de passe.")
        count = len(reader.pages)
        if count > MAX_PAGES:
            raise ValueError(f"Ce PDF dépasse {MAX_PAGES} pages.")
        passages, size = [], 0
        for number, page in enumerate(reader.pages, 1):
            text = " ".join((page.extract_text() or "").split())
            size += len(text)
            if size > MAX_CHARS:
                raise ValueError("Ce PDF contient trop de texte.")
            # Cut after a sentence when there is one, always before the limit.
            passages += [(number, part.strip()) for part in re.findall(rf".{{1,{PASSAGE}}}(?:[.!?;](?= )|$|(?= ))|\S{{{PASSAGE}}}", text)
                         if part.strip()]
    except ValueError:
        raise
    except Exception as exc:  # A damaged file can fail anywhere inside the parser.
        raise ValueError("Ce PDF est illisible.") from exc
    if not passages:
        raise ValueError("Ce PDF ne contient pas de texte. C’est sans doute un document scanné.")
    return Document(path.name, count, tuple(passages))


def relevant(documents: list[Document], request: str, limit: int) -> str:
    """The passages sharing the rarest words with the request, in reading order. No AI, no token."""
    passages = [(document.name, page, text) for document in documents for page, text in document.passages]
    words = [found for document in documents for found in document.index]
    spread = Counter(word for found in words for word in found)
    wanted = terms(request)
    scores = [sum(math.log(1 + len(passages) / spread[word]) for word in found & wanted) for found in words]
    chosen, size = [], 0
    for i in sorted(range(len(passages)), key=lambda i: -scores[i]):
        if not scores[i]:
            break
        name, page, text = passages[i]
        formatted = f"[{name}, p. {page}] {text}"
        if size + len(formatted) <= limit:
            chosen.append((i, formatted))
            size += len(formatted) + 1
    return "\n".join(text for _, text in sorted(chosen))
