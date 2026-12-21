"""Mise à jour depuis les versions publiques GitHub, sans compte ni jeton."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "2.1.0"
REPO = "janjawish/releve"
ASSET = "Releve.zip"
FOLDER = Path(__file__).resolve().parent
MAX_BYTES = 50_000_000


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str


def numbers(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
        raise ValueError(f"Version illisible : {version}")
    return tuple(map(int, version.removeprefix("v").split(".")))


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Releve"})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Le fichier de mise à jour est trop volumineux.")
    return data


def check() -> Release | None:
    """Return the latest published version when it is newer than this one."""
    if (FOLDER / ".git").exists():
        return None  # Development copy: an update would overwrite uncommitted work.
    data = json.loads(download(f"https://api.github.com/repos/{REPO}/releases/latest"))
    if numbers(data["tag_name"]) <= numbers(VERSION):
        return None
    asset = next(item for item in data["assets"] if item["name"] == ASSET)
    url, digest = asset["browser_download_url"], asset["digest"]
    if not url.startswith(f"https://github.com/{REPO}/releases/download/") or not digest.startswith("sha256:"):
        raise ValueError("Version publiée inattendue.")
    return Release(data["tag_name"].removeprefix("v"), url, digest.removeprefix("sha256:"))


def install(release: Release, folder: Path = FOLDER):
    """Replace the application files, or put every one of them back on failure.

    Only the files in the archive are touched: settings, exports and .venv stay.
    """
    data = download(release.url)
    if hashlib.sha256(data).hexdigest() != release.sha256:
        raise ValueError("Le téléchargement est incomplet ou modifié.")
    # Work next to the application: a move on the same disk cannot stop halfway through a file.
    with tempfile.TemporaryDirectory(prefix=".maj-", dir=folder, ignore_cleanup_errors=True) as work:
        new, old = Path(work, "new"), Path(work, "old")
        old.mkdir()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if any(re.search(r'[\\/:]', name) or name.startswith(".") for name in names) or not {
                    "app.py", "updater.py", "requirements.txt", "Lancer.bat"} <= set(names):
                raise ValueError("Le contenu de la mise à jour est inattendu.")
            archive.extractall(new)
        requirements = folder / "requirements.txt"
        if not requirements.is_file() or requirements.read_bytes() != (new / "requirements.txt").read_bytes():
            # Lancer.bat installs the dependencies again when this marker is missing.
            (folder / ".venv" / "ready").unlink(missing_ok=True)
        done = []
        try:
            for name in names:
                if (folder / name).exists():
                    shutil.copy2(folder / name, old / name)
                os.replace(new / name, folder / name)
                done.append(name)
        except OSError:
            for name in done:
                if (old / name).exists():
                    os.replace(old / name, folder / name)
                else:
                    (folder / name).unlink()
            raise
