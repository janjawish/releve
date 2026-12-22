"""Historique chiffré, lecture des PDF et reconnaissance des voix, sur de vrais fichiers temporaires."""
import sys
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import history
import asr
from documents import Document, read_pdf, relevant
from engine import Line
from voices import MODEL, Voices, phrases


def pdf(*pages):
    """A real, minimal PDF with one line of text per page."""
    count = len(pages)
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {count} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(count))}] >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET"
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {5 + 2 * i} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>", f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"]
    data, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n"
    table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    return (f"{data}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{len(data)}\n%%EOF").encode("latin-1")


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_model_cache_only_commits_verified_bytes(self):
        source = self.folder / "sample"
        source.write_bytes(b"model")
        with patch.object(asr, "DATA", self.folder / "profile"), patch.object(asr, "MODEL_SIZE", 5), \
                patch.object(asr, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest()):
            model = asr.prepare_model(source=source)
            self.assertEqual(asr.prepare_model(source=self.folder / "missing"), model)
            model.write_bytes(b"alter")
            source.write_bytes(b"wrong")
            with self.assertRaises(OSError):
                asr.prepare_model(source=source)
            self.assertEqual(model.read_bytes(), b"alter")

    @unittest.skipUnless(sys.platform == "win32", "Chiffrement Windows")
    def test_history_is_encrypted_and_survives_bad_files(self):
        meeting = history.Meeting("2026-12-21 14:00:00", 90, [Line("Claire", 1.5, 8, "Prénom : Zoé, prix 15 €", 4.0)],
                                  {"Voix 1": "Claire"}, "Bilan", "Contexte confidentiel",
                                  [Document("Projet.pdf", 1, ((1, "Note confidentielle"),))])
        with patch.object(history, "FOLDER", self.folder / "reunions"):
            self.assertEqual(history.everything(), [])
            path = history.FOLDER / "a.releve"
            history.save(path, meeting)
            data = path.read_bytes()
            self.assertNotIn(b"Claire", data)
            self.assertNotIn(b"confidentiel", data)
            for name, content in (("b", data[:-9]), ("c", b""), ("d", history.protect(b"{}")), ("e", history.protect(b"[1]"))):
                (history.FOLDER / f"{name}.releve").write_bytes(content)
            self.assertEqual(history.everything(), [(path, meeting)])
            with patch.object(history.os, "replace", side_effect=OSError), self.assertRaises(OSError):
                history.save(path, history.Meeting("2027"))
            self.assertEqual(history.load(path), meeting)
            path.write_bytes(history.protect(b'{"debut":"2026","duree":0,"noms":{},"lignes":[],"bilan":""}'))
            self.assertEqual(history.load(path), history.Meeting("2026"))

    def test_pdf_passages(self):
        path = self.folder / "contrat.pdf"
        path.write_bytes(pdf("Les livraisons ont lieu le mardi.", "Le montant total est de 8000 euros. " * 40))
        document = read_pdf(path)
        self.assertEqual((document.name, document.pages), ("contrat.pdf", 2))
        self.assertTrue(all(len(text) <= 700 for _, text in document.passages))
        self.assertEqual("".join(text for page, text in document.passages if page == 2).count("8000"), 40)
        self.assertEqual(relevant([document], "Quand est la livraison ?", 500), "[contrat.pdf, p. 1] Les livraisons ont lieu le mardi.")
        self.assertEqual(relevant([document], "Bonjour à tous", 500), "")
        self.assertLessEqual(len(relevant([document], "montant livraison", 800)), 900)

    def test_unusable_pdf_is_explained(self):
        for content, message in ((b"not a pdf", "illisible"), (b"", "illisible"), (pdf(""), "scanné")):
            path = self.folder / "x.pdf"
            path.write_bytes(content)
            with self.assertRaisesRegex(ValueError, message):
                read_pdf(path)
        self.assertEqual(relevant([Document("a", 1, ())], "budget", 500), "")


class VoiceTests(unittest.TestCase):
    def test_phrases_and_neighbours(self):
        sound = lambda seconds, level: np.tile([level, -level], int(seconds * 8000)).astype(np.float32)
        samples = np.concatenate([sound(1, 5), sound(2, 1000), sound(.5, 5), sound(.4, 900), sound(.5, 5), sound(2, 3000), sound(1, 5)])
        self.assertEqual([(round(a, 1), round(b, 1)) for a, b in phrases(samples)], [(1, 3), (3.5, 3.9), (4.4, 6.4)])
        self.assertEqual(phrases(np.zeros(0, np.float32)), [])
        voices = Voices.__new__(Voices)  # Voice prints are simulated: loud and soft stand for two people.
        voices.known = []
        voices.print = lambda part: np.array([1, 0] if np.abs(part).max() > 2000 else [0, 1], np.float32)
        turns = voices.turns(samples)
        self.assertEqual([(turn.voice, round(turn.speech, 1)) for turn in turns], [(0, 2.4), (1, 2)])
        self.assertEqual([turn.voice for turn in voices.turns(samples)], [0, 1])  # The same people later.

    @unittest.skipUnless(MODEL.is_file(), "Modèle voix.onnx absent : lance build.py")
    def test_real_model_loads(self):
        vector = Voices().print(np.random.default_rng(1).normal(0, 1000, 32000).astype(np.float32))
        self.assertAlmostEqual(float(np.linalg.norm(vector)), 1, places=3)


if __name__ == "__main__":
    unittest.main()
