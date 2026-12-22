"""Mises à jour des trois formats via le même exécutable signé."""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "2.5.0"
REPO = "janjawish/releve"
INSTALLED = getattr(sys, "frozen", False)
ASSET = "Releve-Portable.exe"
FOLDER = Path(sys.executable if INSTALLED else __file__).resolve().parent
DOWNLOADS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Releve" / "maj"
PIN = Path(getattr(sys, "_MEIPASS", FOLDER)) / "publisher.sha256"
MAX_BYTES = 200_000_000
DOWNLOAD_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                  "objects.githubusercontent.com"}


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str


def numbers(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
        raise ValueError(f"Version illisible : {version}")
    return tuple(map(int, version.removeprefix("v").split(".")))


def publisher() -> str:
    try:
        value = PIN.read_text(encoding="ascii").strip().lower()
    except OSError:
        return ""
    return value if re.fullmatch(r"[a-f0-9]{64}", value) else ""


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if dest.scheme != "https" or dest.netloc not in DOWNLOAD_HOSTS:
            raise ValueError("Redirection de mise à jour inattendue.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def require_idle(is_idle):
    if not is_idle():
        raise InterruptedError("Réunion en cours.")


def read(url: str, target, limit: int, is_idle):
    import certifi

    dest = urlsplit(url)
    if dest.scheme != "https" or dest.netloc not in DOWNLOAD_HOSTS:
        raise ValueError("Hôte de mise à jour inattendu.")
    request = urllib.request.Request(url, headers={"User-Agent": "Releve"})
    require_idle(is_idle)
    tls = ssl.create_default_context(cafile=certifi.where())
    opener = urllib.request.build_opener(GitHubRedirect, urllib.request.HTTPSHandler(context=tls))
    with opener.open(request, timeout=20) as response:
        while block := response.read(1 << 18):
            require_idle(is_idle)
            limit -= len(block)
            if limit < 0:
                raise ValueError("La mise à jour dépasse la taille permise.")
            target.write(block)


def check(is_idle=lambda: True) -> Release | None:
    if not INSTALLED or not publisher():
        return None
    answer = io.BytesIO()
    read(f"https://api.github.com/repos/{REPO}/releases/latest", answer, 5_000_000, is_idle)
    data = json.loads(answer.getvalue())
    tag = data["tag_name"]
    if data.get("draft") or data.get("prerelease") or numbers(tag) <= numbers(VERSION):
        return None
    asset = next((item for item in data["assets"] if item["name"] == ASSET), None)
    if not asset:
        return None
    url, digest = asset["browser_download_url"], asset.get("digest")
    expected = f"https://github.com/{REPO}/releases/download/{tag}/{ASSET}"
    if url != expected or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Version publiée inattendue.")
    return Release(tag.removeprefix("v"), url, digest.removeprefix("sha256:"))


def windows_system_directory() -> Path:
    system = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        raise OSError("Répertoire système Windows introuvable.")
    return Path(system.value)


def signed_version(path: Path) -> str:
    pin = publisher()
    if not pin or sys.platform != "win32":
        raise ValueError("Éditeur Authenticode non configuré.")
    command = r"""
$ErrorActionPreference = 'Stop'
$s = Get-AuthenticodeSignature -LiteralPath $env:RELEVE_VERIFY_FILE
if ($s.Status -ne 'Valid' -or -not $s.SignerCertificate) { exit 1 }
$sha = [Security.Cryptography.SHA256]::Create()
$fingerprint = [BitConverter]::ToString($sha.ComputeHash($s.SignerCertificate.RawData)).Replace('-','').ToLowerInvariant()
if ($fingerprint -ne $env:RELEVE_VERIFY_PUBLISHER) { exit 2 }
(Get-Item -LiteralPath $env:RELEVE_VERIFY_FILE).VersionInfo.FileVersion
"""
    powershell = windows_system_directory() / "WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", command],
                            env={**os.environ, "PSModulePath": str(powershell.parent / "Modules"),
                                 "RELEVE_VERIFY_FILE": str(path.resolve()),
                                 "RELEVE_VERIFY_PUBLISHER": pin},
                            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    raw = result.stdout.decode("ascii", "replace").strip()
    if result.returncode or not re.fullmatch(r"\d+\.\d+\.\d+\.0", raw):
        raise ValueError("Signature Authenticode ou version de fichier invalide.")
    return raw.removesuffix(".0")


def verify(path: Path, release: Release):
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != release.sha256 or signed_version(path) != release.version:
        raise ValueError("La mise à jour ne correspond pas à la version publiée.")


def downloaded(release: Release) -> Path:
    return DOWNLOADS / f"{release.version}-{release.sha256}" / ASSET


def fetch(release: Release, is_idle=lambda: True):
    require_idle(is_idle)
    path = downloaded(release)
    if path.with_suffix(".rollback").exists():
        raise ValueError("Cette version a déjà échoué au démarrage.")
    try:
        verify(path, release)
        return
    except (OSError, ValueError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="releve-", dir=path.parent) as work:
        draft = Path(work) / ASSET
        with draft.open("wb") as target:
            read(release.url, target, MAX_BYTES, is_idle)
        require_idle(is_idle)
        verify(draft, release)
        os.replace(draft, path)


def install(release: Release, restart=False):
    if not INSTALLED:
        raise ValueError("Mises à jour désactivées dans la copie source.")
    path = downloaded(release)
    verify(path, release)
    target = Path(sys.executable).resolve()
    if numbers(release.version) <= numbers(signed_version(target)):
        raise ValueError("La mise à jour n’est pas plus récente.")
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    # The one-file PyInstaller bootloader is the parent and can hold the running image.
    subprocess.Popen([path, "--releve-update", str(os.getppid()), str(target),
                      release.version, release.sha256, str(int(restart))],
                     env=env, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)


def apply_update(pid: str, filename: str, version: str, digest: str, restart: str):
    """Run from the downloaded exe after the parent shuts down. Restore on failed startup."""
    target = Path(filename).resolve()
    if (not INSTALLED or target.name.lower() not in ("releve.exe", "releve-portable.exe")
            or not pid.isdecimal() or int(pid) <= 0 or restart not in ("0", "1")
            or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ValueError("Demande de mise à jour invalide.")
    release = Release(version, "", digest)
    source = Path(sys.executable)
    verify(source, release)
    if numbers(version) <= numbers(signed_version(target)):
        raise ValueError("La mise à jour n’est pas plus récente.")
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, int(pid))
    if handle:
        try:
            if kernel.WaitForSingleObject(handle, 30_000):
                raise OSError("Relevé est resté ouvert.")
        finally:
            kernel.CloseHandle(handle)

    with tempfile.TemporaryDirectory(prefix=".releve-maj-", dir=target.parent) as work:
        draft, previous, ready = (Path(work) / name for name in (ASSET, "precedent.exe", "pret"))
        backup = target.with_name(f"{target.stem}.precedent.exe")
        shutil.copyfile(source, draft)
        verify(draft, release)
        shutil.copy2(target, previous)
        os.replace(previous, backup)
        try:
            os.replace(draft, target)
        except OSError:
            backup.unlink(missing_ok=True)
            raise
        process = None
        try:
            env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            process = subprocess.Popen([target, "--releve-health", str(ready), restart], env=env)
            deadline = time.monotonic() + 60
            while not ready.is_file() and time.monotonic() < deadline and process.poll() is None:
                time.sleep(.2)
            if not ready.is_file():
                raise OSError("La nouvelle version n’a pas démarré.")
        except (OSError, subprocess.SubprocessError):
            if process and process.poll() is None:
                # The bootloader and its child can both hold the image. Only the OS-assigned child PID is passed.
                subprocess.run([windows_system_directory() / "taskkill.exe", "/T", "/F",  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-tainted-env-args.dangerous-subprocess-use-tainted-env-args
                                "/PID", str(process.pid)], capture_output=True,
                               timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
                process.wait(timeout=10)
            os.replace(backup, target)
            source.with_suffix(".rollback").touch()
            if restart == "1":
                subprocess.Popen([target], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
            raise
        backup.unlink(missing_ok=True)
