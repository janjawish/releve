import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import updater


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.use(updater, "DOWNLOADS", self.directory)
        self.use(updater, "INSTALLED", True)
        self.use(updater, "VERSION", "2.4.0")
        self.use(updater, "publisher", lambda: "a" * 64)
        self.content = b"fichier de test"
        self.release = updater.Release("2.5.0", f"https://github.com/{updater.REPO}/releases/download/v2.5.0/{updater.ASSET}",
                                       hashlib.sha256(self.content).hexdigest())

    def use(self, obj, name, value):
        patcher = patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def metadata(self, tag="v2.5.0", **asset):
        release = self.release
        data = {"tag_name": tag, "assets": [{
            "name": updater.ASSET, "digest": "sha256:" + release.sha256,
            "browser_download_url": release.url, **asset}]}
        with patch.object(updater, "read", lambda _, stream, limit, idle: stream.write(json.dumps(data).encode())):
            return updater.check()

    def test_only_newer_github_release_with_digest(self):
        self.assertIsNone(self.metadata("v2.4.0"))
        self.assertEqual(self.metadata(), self.release)
        with self.assertRaises(ValueError):
            self.metadata(browser_download_url="https://example.org/Releve-Portable.exe")
        with self.assertRaises(ValueError):
            self.metadata(digest=None)

    def test_no_publisher_or_source_never_contacts_github(self):
        with patch.object(updater, "publisher", return_value=""), patch.object(updater, "read") as request:
            self.assertIsNone(updater.check())
            request.assert_not_called()
        with patch.object(updater, "INSTALLED", False), patch.object(updater, "read") as request:
            self.assertIsNone(updater.check())
            request.assert_not_called()

    def test_download_is_not_committed_without_authenticity(self):
        with patch.object(updater, "read", lambda _, target, limit, idle: target.write(self.content)), \
                patch.object(updater, "signed_version", side_effect=ValueError("Signature invalide")):
            with self.assertRaises(ValueError):
                updater.fetch(self.release)
            self.assertFalse(updater.downloaded(self.release).exists())

    def test_cached_download_is_used_and_tampering_refused(self):
        with patch.object(updater, "read", side_effect=lambda _, target, limit, idle: target.write(self.content)) as read, \
                patch.object(updater, "signed_version", return_value="2.5.0"):
            updater.fetch(self.release)
            updater.fetch(self.release)
            read.assert_called_once()
            path = updater.downloaded(self.release)
            path.write_bytes(b"modified")
            with patch.object(updater.subprocess, "Popen") as process, self.assertRaises(ValueError):
                updater.install(self.release)
            process.assert_not_called()

    def test_waits_until_meeting_ends_before_downloading(self):
        with patch.object(updater, "read") as read, self.assertRaises(InterruptedError):
            updater.fetch(self.release, is_idle=lambda: False)
        read.assert_not_called()

    def test_failed_start_restores_previous_binary(self):
        target = (self.directory / "Releve.exe").resolve()
        target.write_bytes(b"previous")
        source = self.directory / "download.exe"
        source.write_bytes(self.content)
        kernel = Mock()
        kernel.OpenProcess.return_value = None
        failed = Mock()
        failed.poll.return_value = 1
        with patch.object(updater.sys, "executable", str(source)), \
                patch.object(updater, "signed_version", side_effect=lambda path: "2.4.0" if path == target else "2.5.0"), \
                patch.object(updater.ctypes.windll, "kernel32", kernel), \
                patch.object(updater.subprocess, "Popen", return_value=failed), self.assertRaises(OSError):
            updater.apply_update("12345", str(target), "2.5.0", self.release.sha256, "0")
        self.assertEqual(target.read_bytes(), b"previous")
