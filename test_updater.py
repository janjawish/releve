"""Mise à jour : détection, installation, refus et retour en arrière, sans réseau."""
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import updater

NEW = {"app.py": "new", "updater.py": "new", "requirements.txt": "same", "Lancer.bat": "new", "extra.py": "new"}


def package(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


class Check(unittest.TestCase):
    def check(self, tag, **asset):
        asset = {"name": "Releve.zip", "digest": "sha256:abc",
                 "browser_download_url": f"https://github.com/{updater.REPO}/releases/download/{tag}/Releve.zip", **asset}
        answer = json.dumps({"tag_name": tag, "assets": [asset]}).encode()
        with patch.object(updater, "download", return_value=answer), patch.object(updater, "VERSION", "2.9.0"), \
                tempfile.TemporaryDirectory() as folder, patch.object(updater, "FOLDER", Path(folder)):
            return updater.check()

    def test_only_newer_versions(self):
        self.assertIsNone(self.check("v2.9.0"))
        self.assertIsNone(self.check("v2.8.9"))
        self.assertEqual(self.check("v2.10.0").version, "2.10.0")

    def test_foreign_download_refused(self):
        with self.assertRaises(ValueError):
            self.check("v3.0.0", browser_download_url="https://example.com/Releve.zip")

    def test_development_copy_never_updates(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(updater, "FOLDER", Path(folder)), \
                patch.object(updater, "download", side_effect=AssertionError):
            Path(folder, ".git").mkdir()
            self.assertIsNone(updater.check())


class Install(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / ".venv").mkdir()
        for name, text in {"app.py": "old", "updater.py": "old", "requirements.txt": "same", "Lancer.bat": "old",
                           "Reunion.txt": "notes", ".venv/ready": "ready"}.items():
            (self.folder / name).write_text(text)
        self.before = self.state()

    def state(self):
        return {str(p.relative_to(self.folder)): p.read_text() for p in self.folder.rglob("*") if p.is_file()}

    def install(self, files, digest=None):
        data = package(files)
        release = updater.Release("3.0.0", "", digest or hashlib.sha256(data).hexdigest())
        with patch.object(updater, "download", return_value=data):
            updater.install(release, self.folder)

    def test_replaces_application_and_keeps_the_rest(self):
        self.install(NEW)
        self.assertEqual(self.state(), {**self.before, **NEW})

    def test_new_requirements_trigger_dependency_install(self):
        self.install({**NEW, "requirements.txt": "changed"})
        self.assertFalse((self.folder / ".venv" / "ready").exists())
        self.assertTrue((self.folder / "Reunion.txt").exists())

    def test_bad_archives_change_nothing(self):
        for files, digest in ((NEW, "0" * 64), ({"app.py": "new"}, None), ({**NEW, "../evil.py": "x"}, None),
                              ({**NEW, "C:evil.py": "x"}, None)):
            with self.subTest(files=files), self.assertRaises(ValueError):
                self.install(files, digest)
            self.assertEqual(self.state(), self.before)

    def test_failure_halfway_restores_every_file(self):
        real, calls = os.replace, []

        def replace(source, target):
            calls.append(target)
            if len(calls) == 5:
                raise PermissionError("locked")
            real(source, target)

        with patch.object(updater.os, "replace", replace), self.assertRaises(PermissionError):
            self.install(NEW)
        self.assertEqual(self.state(), self.before)


if __name__ == "__main__":
    unittest.main()
