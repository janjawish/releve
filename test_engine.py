"""Portable integration tests, with synthetic PCM and a fake Handy CLI.
These tests do NOT validate Windows hardware or ASR quality.
"""
import json
import queue
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np

from engine import (
    Clip, Device, HandyEngine, Line, MeetingSession, Segmenter, export_text, fold, parse_json, speaking_time, write_wav,
)

FAKE_CLI = """
import json, sys, wave
sys.stdout.reconfigure(encoding='utf-8')
args = sys.argv[1:]
if args == ['--list-models', '--json']:
    print('[native] initialization')
    print(json.dumps([
        {'id':'whisper-small', 'name':'Small', 'is_downloaded':True},
        {'id':'not-downloaded', 'name':'Large', 'is_downloaded':False}]))
elif args[0] == '--transcribe-file':
    assert args[2:] == ['--json', '--model', 'whisper-small']
    with wave.open(args[1], 'rb') as wav:
        assert wav.getframerate() == 16000
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getnframes() > 0
    print(json.dumps({'text': 'Bonjour, test de réunion.'}, ensure_ascii=False))
else:
    sys.exit(2)
"""


def signal(rate, seconds, channels):
    return np.repeat(
        (2000 * np.sin(2 * np.pi * 440 * np.arange(int(rate * seconds)) / rate)).astype("<i2"),
        channels,
    ).tobytes()


class Tests(unittest.TestCase):
    def test_wave_conversion(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clip.wav"
            clip = Clip("Moi", 0, 1, 48000, 2, signal(48000, 1, 2))
            self.assertTrue(write_wav(clip, p))
            with wave.open(str(p), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth(), wav.getnframes()), (1, 16000, 2, 16000))

    def test_silence(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "silent.wav"
            self.assertFalse(write_wav(Clip("Moi", 0, 1, 16000, 1, b'\x00' * 32000), p))
            self.assertFalse(p.exists())

    def test_segmenter_flush_pause_and_gap(self):
        s = Segmenter(Device(1, "mic", 16000, 1, "Moi"))
        clips = []
        for i in range(8):
            clips += s.push(signal(16000, 1, 1), i + 1)
        self.assertEqual(clips, [])
        self.assertGreater(s.rms, 1000)
        clips += s.push(b'\x00' * 32000, 9)
        self.assertEqual(s.rms, 0)
        self.assertEqual(len(clips), 1)
        self.assertEqual((clips[0].start, clips[0].end), (0, 9))
        self.assertEqual(clips[0].speech, 8)  # The silent second does not count.
        s.push(signal(16000, 1, 1), 10)
        old = s.push(signal(16000, 1, 1), 15)
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0].end, 10)
        self.assertEqual(s.flush().start, 14)

    def test_timeline(self):
        text = export_text([Line("Participants", 20, 25, "Suite"), Line("Moi", 2, 7, "Début")])
        self.assertTrue(text.startswith("[00:00:02] Moi\nDébut"))
        self.assertIn("[00:00:20] Participants\nSuite", text)

    def test_fold_keeps_positions(self):
        text = "Été à Nîmes, İstanbul, cœur, ß"
        self.assertEqual(len(fold(text)), len(text))
        self.assertEqual(fold("ÉTÉ"), "ete")

    def test_speaking_time_needs_both_sources(self):
        mine = [Line("Moi", 0, 8, "a", 3.0), Line("Moi", 9, 16, "b", 1.0)]
        self.assertEqual(speaking_time(mine), {})
        self.assertEqual(speaking_time([*mine, Line("Participants", 5, 12, "c", 4.0)]), {"Moi": 4.0, "Participants": 4.0})

    def test_handy_subprocess_contract(self):
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d) / "stub.py"
            stub.write_text(FAKE_CLI, encoding="utf-8")
            engine = HandyEngine("", "whisper-small", command=[sys.executable, str(stub)])
            self.assertEqual([m["id"] for m in engine.downloaded_models()], ["whisper-small"])
            p = Path(d) / "clip.wav"
            write_wav(Clip("Moi", 0, 1, 16000, 1, signal(16000, 1, 1)), p)
            self.assertEqual(engine.transcribe(p), "Bonjour, test de réunion.")

    def test_bad_json_rejected(self):
        with self.assertRaises(RuntimeError):
            parse_json("nothing", list)

    def test_full_capture_lifecycle(self):
        class FakeStream:
            def __init__(self, callback, rate, channels):
                self.callback = callback
                self.rate = rate
                self.channels = channels
                self.active = False
            def start_stream(self):
                self.active = True
                self.callback(signal(self.rate, .5, self.channels), self.rate // 2, {}, 0)
            def is_active(self):
                return self.active
            def stop_stream(self):
                self.active = False
            def close(self):
                pass
        class FakeAudio:
            def open(self, **kw):
                return FakeStream(kw["stream_callback"], kw["rate"], kw["channels"])
            def terminate(self):
                pass
        audio = SimpleNamespace(PyAudio=FakeAudio, paInt16=8, paContinue=0)
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d) / "stub.py"
            stub.write_text(FAKE_CLI, encoding="utf-8")
            engine = HandyEngine("", "whisper-small", command=[sys.executable, str(stub)])
            events = queue.Queue()
            devices = [Device(1, "mic", 48000, 1, "Moi"), Device(2, "loopback", 44100, 2, "Participants")]
            with patch.dict(sys.modules, {"pyaudiowpatch": audio}):
                session = MeetingSession(engine, devices, events)
                session.start()
                self.assertEqual(events.get(timeout=3)[0], "recording")
                session.stop()
                session._thread.join(timeout=10)
                self.assertFalse(session._thread.is_alive())
                results = []
                while not events.empty():
                    results.append(events.get())
                self.assertEqual(sum(kind == "queued" for kind, _ in results), 2)
                self.assertEqual(sum(kind == "processed" for kind, _ in results), 2)
                self.assertEqual({line.source for kind, line in results if kind == "line"}, {"Moi", "Participants"})
                self.assertEqual(results[-1], ("done", None))
                self.assertFalse(session.directory.exists())

    def test_transcription_failure_preserves_audio(self):
        class Fail:
            def transcribe(self, path):
                raise RuntimeError("fail")
        events = queue.Queue()
        session = MeetingSession(Fail(), [], events)
        try:
            session._enqueue(Clip("Moi", 0, 1, 16000, 1, signal(16000, 1, 1)))
            session.jobs.put(None)
            session._transcriber()
            self.assertEqual(session.failed_dir, session.directory)
            self.assertEqual(len(list(session.directory.glob("*.wav"))), 1)
            kinds = [events.get_nowait()[0] for _ in range(3)]
            self.assertEqual(kinds, ["queued", "clip_error", "processed"])
        finally:
            for path in session.directory.iterdir():
                path.unlink()
            session.directory.rmdir()


if __name__ == "__main__":
    unittest.main()
