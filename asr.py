"""Moteur local utilisé par Handy, avec un modèle vérifié et conservé pendant la capture."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import ssl
import sys
import tempfile
import urllib.request
from urllib.parse import urlsplit
import wave

import certifi

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
LIBRARY = BUNDLE / "asr" / "transcribe.dll"
DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Releve"
MODEL_NAME = "cohere-transcribe-2.0-nano-Q4_K_M.gguf"
MODEL_SIZE = 334728224
MODEL_SHA256 = "96685bb54510d43e6cd7c729d02931a232466721cc4de3cec5d5d4f3438bcf81"
MODEL_URL = ("https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf/"
             "resolve/e964315c3683c5c767418452ccce0819f455ac11/" + MODEL_NAME)
MODEL_INFO = {"id": MODEL_NAME, "name": "Cohere Transcribe 2 Nano", "supported_languages": ["fr"]}


class ModelRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        host = dest.netloc
        if dest.scheme != "https" or not (host == "huggingface.co" or host.endswith(
                (".hf.co", ".huggingface.co", ".xethub.hf.co"))):
            raise OSError("Redirection inattendue du téléchargement du modèle.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def valid_model(path: Path) -> bool:
    try:
        if path.stat().st_size != MODEL_SIZE:
            return False
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest() == MODEL_SHA256
    except OSError:
        return False


def prepare_model(progress=lambda _: None, source=None) -> Path:
    store = DATA / "modeles"
    path = store / MODEL_SHA256 / MODEL_NAME
    if valid_model(path):
        return path
    legacy = store / MODEL_NAME
    if source is None and valid_model(legacy):
        source = legacy
    path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(path.parent).free < MODEL_SIZE + (32 << 20):
        raise OSError("Libère au moins 370 Mo pour préparer le modèle.")
    with tempfile.TemporaryDirectory(prefix="modele-", dir=path.parent) as temp:
        draft = Path(temp) / MODEL_NAME
        if source is not None:
            shutil.copyfile(source, draft)
            if not valid_model(draft):
                raise OSError("Le modèle fourni est incomplet ou modifié.")
        else:
            tls = ssl.create_default_context(cafile=certifi.where())
            opener = urllib.request.build_opener(ModelRedirect, urllib.request.HTTPSHandler(context=tls))
            total, last, digest = 0, -1, hashlib.sha256()
            with opener.open(MODEL_URL, timeout=30) as reply, draft.open("wb") as file:
                while block := reply.read(1 << 20):
                    total += len(block)
                    if total > MODEL_SIZE:
                        raise OSError("Taille inattendue du modèle.")
                    digest.update(block)
                    file.write(block)
                    percent = total * 100 // MODEL_SIZE
                    if percent != last:
                        progress(percent)
                        last = percent
            if total != MODEL_SIZE or digest.hexdigest() != MODEL_SHA256:
                raise OSError("Le modèle téléchargé est incomplet ou modifié.")
        os.replace(draft, path)
    return path


def runtime(library=LIBRARY):
    # Pin the official bindings to the packaged DLL, before its first import.
    os.environ["TRANSCRIBE_LIBRARY"] = str(library)
    os.environ.pop("TRANSCRIBE_BACKEND", None)
    import transcribe_cpp
    return transcribe_cpp


class BundledEngine:
    def __init__(self, path: Path, library=LIBRARY):
        self.path = path
        self.library = library
        self.model = self.session = None

    def warm_up(self):
        # CPU memory-maps the weights and avoids per-shape Vulkan shader compilation.
        self.model = runtime(self.library).Model(self.path, backend="cpu")
        self.session = self.model.session(n_threads=max(1, min(4, (os.cpu_count() or 2) // 2)))

    def transcribe(self, audio: Path) -> str:
        import numpy as np
        with wave.open(str(audio), "rb") as source:
            pcm = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float32)
        pcm *= 1 / 32768
        return self.session.run(pcm, timestamps="none").text.strip()

    def close(self):
        if self.session is not None:
            self.session.close()
            self.session = None
        if self.model is not None:
            self.model.close()
            self.model = None
