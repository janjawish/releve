"""Portable integration tests, with synthetic PCM and a fake Handy CLI.
These tests do NOT validate Windows hardware or ASR quality.
"""
import os
import queue
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np

from engine import (
    Clip, Device, HandyEngine, Job, Line, MeetingSession, Segmenter, export_text, fold, parse_json, read_wav,
    remove_old_audio, resample, speaking_time, write_wav,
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
    def test_resampling_keeps_voice_and_removes_aliases(self):
        for rate in (48000, 44100, 32000, 8000):
            tone = lambda hertz: 1000 * np.sin(2 * np.pi * hertz * np.arange(rate) / rate).astype(np.float32)
            voice = resample(tone(1000), rate)
            self.assertEqual(len(voice), 16000)
            expected = 1000 * np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
            self.assertLess(np.abs(voice - expected)[200:-200].max(), 5, rate)
            if rate > 20000:  # 10 kHz cannot exist at 16 kHz: it must vanish, not come back as 6 kHz.
                self.assertLess(np.abs(resample(tone(10000), rate))[200:-200].max(), 5, rate)

    def test_wave_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clip.wav"
            write_wav(np.array([0, 40000, -40000, 12.4], np.float32), p)
            with wave.open(str(p), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 16000, 2))
            self.assertEqual(read_wav(p).tolist(), [0, 32767, -32768, 12])

    def feed(self, segmenter, seconds, level, start, busy=False):
        clips, steps = [], round(seconds / .02)
        for i in range(steps):
            data = (np.ones(320) * level * (-1) ** np.arange(320)).astype("<i2").tobytes()
            clips += segmenter.push(data, start + (i + 1) * .02, busy)
        return clips

    def test_segmenter_ignores_silence_and_noise(self):
        s = Segmenter(Device(1, "mic", 16000, 1, "Moi"))
        self.assertEqual(self.feed(s, 60, 25, 0), [])
        self.assertLess(s.end - s.start, .5)  # A silent hour must not fill the memory.
        self.assertEqual(self.feed(s, .04, 3000, 60) + self.feed(s, 2, 25, 60.04), [])  # A click.

    def test_segmenter_cuts_on_pauses(self):
        s = Segmenter(Device(1, "mic", 16000, 1, "Moi"))
        self.feed(s, 5, 10, 0)
        clips = self.feed(s, 1, 2000, 5) + self.feed(s, 2, 10, 6)  # A short answer does not wait for more.
        self.assertEqual(len(clips), 1)
        self.assertAlmostEqual(clips[0].start, 4.6, delta=.03)
        self.assertAlmostEqual(clips[0].speech, 1, delta=.03)
        speech = [(4, 2000), (.6, 10)]
        for busy, count in ((False, 2), (True, 1)):  # Longer extracts while Handy is behind.
            s, at, clips = Segmenter(Device(1, "mic", 16000, 1, "Moi")), 0, []
            for seconds, level in speech * 2:
                clips += self.feed(s, seconds, level, at, busy)
                at += seconds
            self.assertEqual(len(clips), count, busy)

    def test_segmenter_cuts_endless_speech_between_words(self):
        s = Segmenter(Device(1, "mic", 16000, 1, "Moi"))
        clips = self.feed(s, 14, 2000, 0) + self.feed(s, .1, 700, 14) + self.feed(s, 4, 2000, 14.1)
        self.assertEqual(len(clips), 1)
        self.assertTrue(14 < clips[0].end <= 14.1)
        rest = s.flush()[0]
        self.assertAlmostEqual(rest.start, clips[0].end)
        self.assertAlmostEqual(clips[0].speech + rest.speech, 18.1, delta=.05)  # Nothing lost or counted twice.

    def test_segmenter_when_loopback_stops_supplying(self):
        s = Segmenter(Device(2, "loopback", 16000, 1, "Participants"))
        self.feed(s, 2, 2000, 0)
        self.assertEqual(s.expire(2.5), [])
        self.assertEqual(s.expire(3.5)[0].end, 2)
        self.assertEqual(s.expire(9), [])
        self.feed(s, 1, 2000, 10)
        self.assertEqual([c.end for c in self.feed(s, 1, 2000, 20)], [11])
        self.assertAlmostEqual(s.flush()[0].start, 20)

    def test_split_gives_each_person_an_extract(self):
        turns = [SimpleNamespace(voice=0, start=.1, end=1.0, speech=.9), SimpleNamespace(voice=None, start=1.4, end=2.0, speech=.6)]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.wav"
            write_wav(np.ones(32000, np.float32), path)
            session = MeetingSession(None, [], queue.Queue())
            session.directory.rmdir()
            job = Job("Participants", 100, 102, path)
            parts = session._split(job, SimpleNamespace(turns=lambda samples: turns))
            self.assertEqual([(p.source, p.start, p.end) for p in parts], [("Voix 1", 100.1, 101.0), ("Participants", 101.4, 102.0)])
            self.assertEqual(sum(len(read_wav(p.path)) for p in parts), 32000)
            self.assertFalse(path.exists())
            broken = SimpleNamespace(turns=lambda samples: 1 / 0)
            self.assertEqual(session._split(parts[0], broken), [parts[0]])
            self.assertTrue(parts[0].path.exists())

    def test_only_old_audio_is_removed(self):
        with tempfile.TemporaryDirectory() as d:
            for name, age in (("Releve-audio-old", 8), ("Releve-audio-new", 6), ("Autre", 30)):
                Path(d, name).mkdir()
                Path(d, name, "a.wav").touch()
                os.utime(Path(d, name), (time.time() - age * 86400,) * 2)
            remove_old_audio(Path(d))
            self.assertEqual(sorted(os.listdir(d)), ["Autre", "Releve-audio-new"])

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
            write_wav(np.ones(16000, np.float32), p)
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
            with patch.dict(sys.modules, {"pyaudiowpatch": audio, "voices": SimpleNamespace(Voices=lambda: None)}):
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

    def test_lost_source_does_not_stop_the_other(self):
        class FakeStream:
            def __init__(self, callback, rate):
                self.callback, self.rate, self.active = callback, rate, False
            def start_stream(self):
                self.active = True
                self.callback(signal(self.rate, .5, 1), 0, {}, 0)
            def is_active(self):
                return self.active
            def stop_stream(self):
                self.active = False
            def close(self):
                pass
        opened = []
        def open_stream(**kw):
            opened.append(FakeStream(kw["stream_callback"], kw["rate"]))
            return opened[-1]
        audio = SimpleNamespace(PyAudio=lambda: SimpleNamespace(open=open_stream, terminate=lambda: None), paInt16=8, paContinue=0)
        events = queue.Queue()
        with patch.dict(sys.modules, {"pyaudiowpatch": audio, "voices": SimpleNamespace(Voices=lambda: None)}):
            session = MeetingSession(SimpleNamespace(transcribe=lambda path: "Bonjour"),
                                     [Device(1, "mic", 16000, 1, "Moi"), Device(2, "loop", 16000, 1, "Participants")], events)
            session.start()
            self.assertEqual(events.get(timeout=3)[0], "recording")
            opened[1].active = False
            seen = []
            while not any(kind == "warning" for kind, _ in seen):
                seen.append(events.get(timeout=3))
            self.assertTrue(session._thread.is_alive())
            opened[0].active = False
            session._thread.join(5)
        while not events.empty():
            seen.append(events.get())
        self.assertIn("error", [kind for kind, _ in seen])
        self.assertEqual({line.source for kind, line in seen if kind == "line"}, {"Moi", "Participants"})
        self.assertFalse(session.directory.exists())

    def test_transcription_failure_preserves_audio(self):
        class Fail:
            def transcribe(self, path):
                raise RuntimeError("fail")
        events = queue.Queue()
        session = MeetingSession(Fail(), [Device(1, "mic", 16000, 1, "Moi")], events)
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
