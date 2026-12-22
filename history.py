"""Réunions conservées sur ce PC, chiffrées par Windows pour ce compte utilisateur."""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from documents import Document
from engine import Line

FOLDER = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Releve" / "reunions"
SUFFIX = ".releve"
MAX_BYTES = 32 * 1024 * 1024


@dataclass
class Meeting:
    begun: str  # Local time, "2026-12-21 14:05:33".
    seconds: float = 0.0
    lines: list[Line] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    report: str = ""
    context: str = ""
    documents: list[Document] = field(default_factory=list)
    draft: bool = False


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protect(data: bytes, *, undo=False) -> bytes:
    """Windows DPAPI: only this Windows account, on this PC, can read the result."""
    crypt, kernel = ctypes.windll.crypt32, ctypes.windll.kernel32
    call = crypt.CryptUnprotectData if undo else crypt.CryptProtectData
    buffer = ctypes.create_string_buffer(data, len(data))
    source, target = Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p)), Blob()
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):  # 1: never show a prompt.
        raise OSError("Windows n’a pas pu chiffrer ou déchiffrer la réunion.")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(ctypes.c_void_p(target.data))


def save(path: Path, meeting: Meeting):
    data = {"debut": meeting.begun, "duree": meeting.seconds, "noms": meeting.names, "bilan": meeting.report,
            "contexte": meeting.context, "brouillon": meeting.draft,
            "documents": [(doc.name, doc.pages, doc.passages) for doc in meeting.documents],
            "lignes": [(line.source, line.start, line.end, line.text, line.speech) for line in meeting.lines]}
    encrypted = protect(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if len(encrypted) > MAX_BYTES:
        raise OSError("Cette réunion dépasse la taille maximale de l’historique.")
    write_atomic(path, encrypted)


def write_atomic(path: Path, data: bytes):
    """Keep the previous file intact until the new contents reach disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ecriture-", dir=path.parent) as work:
        draft = Path(work) / path.name
        with draft.open("wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())  # On the disk before it replaces the previous version.
        os.replace(draft, path)


def load(path: Path) -> Meeting:
    with path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        if size > MAX_BYTES:
            raise ValueError("Fichier de réunion trop volumineux.")
        encrypted = source.read(size + 1)
    data = json.loads(protect(encrypted, undo=True))
    if (not isinstance(data, dict) or not isinstance(data.get("debut"), str)
            or not isinstance(data.get("duree"), (int, float)) or not isinstance(data.get("lignes"), list)
            or not isinstance(data.get("noms"), dict) or not isinstance(data.get("bilan"), str)):
        raise ValueError("Fichier de réunion illisible.")
    context, draft, documents = data.get("contexte", ""), data.get("brouillon", False), data.get("documents", [])
    if not isinstance(context, str) or not isinstance(draft, bool) or not isinstance(documents, list):
        raise ValueError("Contexte de réunion illisible.")
    attached = []
    for name, pages, passages in documents:
        if not isinstance(name, str) or not isinstance(pages, int) or not isinstance(passages, list):
            raise ValueError("Document de réunion illisible.")
        values = []
        for page, text in passages:
            if not isinstance(page, int) or not isinstance(text, str):
                raise ValueError("Passage de document illisible.")
            values.append((page, text))
        attached.append(Document(name, pages, tuple(values)))
    return Meeting(data["debut"], data["duree"], [Line(*line) for line in data["lignes"]],
                   data["noms"], data["bilan"], context, attached, draft)


def everything() -> list[tuple[Path, Meeting]]:
    """Newest first. A file from another account or PC cannot be read: it is left alone."""
    found = []
    for path in sorted(FOLDER.glob("*" + SUFFIX), reverse=True):
        try:
            found.append((path, load(path)))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return found
