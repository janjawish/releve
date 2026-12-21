"""Backend: two independent Windows WASAPI captures + real Handy CLI."""
from __future__ import annotations

import json
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from asr import BundledEngine

RATE = 16000  # What Handy and the voice prints expect.
BLOCK = .02
MIN_SECONDS = 3
BUSY_SECONDS = 8  # Handy reloads its model for every extract: send longer ones while it is behind.
MAX_SECONDS = 16
PAUSE_SECONDS = .55
LONG_PAUSE = 1.2
LEAD_SECONDS = .4  # Kept before the first word, so that its attack is not cut.
MIN_SPEECH = .12
AUDIO_PREFIX = "Releve-audio-"
AUDIO_DAYS = 7


@dataclass(frozen=True)
class Device:
    index: int
    name: str
    rate: int
    channels: int
    source: str


@dataclass(frozen=True)
class Clip:
    source: str
    start: float
    end: float
    rate: int
    channels: int
    data: bytes
    speech: float = 0.0


def voice_threshold(floor: float) -> float:
    """Level above which a sound counts as speech, given the background noise."""
    return min(400, max(30, 3 * floor))


@dataclass(frozen=True)
class Job:
    source: str
    start: float
    end: float
    path: Path
    speech: float = 0.0


@dataclass(frozen=True)
class Line:
    source: str
    start: float
    end: float
    text: str
    speech: float = 0.0  # Seconds actually voiced, pauses excluded.


def stamp(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def fold(text: str) -> str:
    """Lower case without accents, one character for one character so positions still match."""
    return "".join((unicodedata.normalize("NFD", char)[0].lower() or char)[0] for char in text)


def speaking_time(lines: list[Line]) -> dict[str, float]:
    """Voiced seconds per person. Empty unless several spoke: one voice alone has no share."""
    totals: dict[str, float] = {}
    for line in lines:
        totals[line.source] = totals.get(line.source, 0) + line.speech
    return totals if len(totals) > 1 and all(totals.values()) else {}


def export_text(lines: list[Line]) -> str:
    return "\n\n".join(
        f"[{stamp(line.start)}] {line.source}\n{line.text}"
        for line in sorted(lines, key=lambda x: (x.start, x.source))
    ) + ("\n" if lines else "")


def find_handy() -> str:
    roots = [
        (os.environ.get("LOCALAPPDATA"), "Programs/Handy/Handy.exe"),
        (os.environ.get("LOCALAPPDATA"), "Handy/Handy.exe"),
        (os.environ.get("ProgramFiles"), "Handy/Handy.exe"),
        (os.environ.get("ProgramFiles(x86)"), "Handy/Handy.exe"),
    ]
    for root, relative in roots:
        if root and (candidate := Path(root) / relative).is_file():
            return str(candidate)
    return ""


def parse_json(stdout: str, expected: type):
    """Handy's stdout is JSON; tolerate leading/trailing native backend messages."""
    decoder = json.JSONDecoder()
    for i, char in enumerate(stdout):
        if char != ("[" if expected is list else "{"):
            continue
        try:
            value, _ = decoder.raw_decode(stdout[i:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, expected):
            if expected is list and all(isinstance(m, dict) and "id" in m for m in value):
                return value
            if expected is dict and isinstance(value.get("text"), str):
                return value
    raise RuntimeError("Handy n’a pas retourné de JSON valide. Vérifie que tu utilises la version 0.10.3 ou ultérieure.")


class HandyEngine:
    def __init__(self, path: str, model: str = "", *, command: list[str] | None = None):
        self.command = command or [str(Path(path).resolve())]
        self.model = model

    def _invoke(self, args: list[str], timeout: int) -> str:
        # Never use a shell, nor send audio or text through an external service.
        try:
            result = subprocess.run(
                [*self.command, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout, check=False, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**os.environ, "RUST_LOG": "error", "HANDY_DISABLE_UPDATER": "1"},
            )
        except FileNotFoundError as e:
            raise RuntimeError("Handy.exe est introuvable.") from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError("Handy prend trop de temps pour répondre.") from e
        if result.returncode:
            detail = (result.stderr.strip() or result.stdout.strip())[-500:]
            raise RuntimeError(f"Handy a échoué ({result.returncode}). {detail}")
        return result.stdout

    def downloaded_models(self) -> list[dict]:
        models = parse_json(self._invoke(["--list-models", "--json"], 90), list)
        return [model for model in models if model.get("is_downloaded")]

    def transcribe(self, audio: Path) -> str:
        args = ["--transcribe-file", str(audio), "--json"]
        if self.model:
            args += ["--model", self.model]
        return parse_json(self._invoke(args, 180), dict)["text"].strip()


def enumerate_devices() -> tuple[list[Device], list[Device], int | None, int | None]:
    import pyaudiowpatch as p
    api = p.PyAudio()
    try:
        wasapi = api.get_host_api_info_by_type(p.paWASAPI)
        host_index = wasapi["index"]
        microphones, speakers = [], []
        for i in range(api.get_device_count()):
            d = api.get_device_info_by_index(i)
            if d["hostApi"] != host_index or d["maxInputChannels"] < 1:
                continue
            loopback = bool(d.get("isLoopbackDevice"))
            device = Device(
                i, d["name"], int(d["defaultSampleRate"]), int(d["maxInputChannels"]),
                "Participants" if loopback else "Moi"
            )
            (speakers if loopback else microphones).append(device)
        default_mic = wasapi.get("defaultInputDevice")
        default_speaker = None
        try:
            default_speaker = api.get_default_wasapi_loopback()["index"]
        except (OSError, ValueError, LookupError, AttributeError):
            try:
                raw_name = api.get_device_info_by_index(wasapi["defaultOutputDevice"])["name"]
                default_speaker = next((d.index for d in speakers if raw_name in d.name), None)
            except (OSError, ValueError, LookupError):
                pass
        return microphones, speakers, default_mic, default_speaker
    finally:
        api.terminate()


class Segmenter:
    """Cut one source into extracts: start just before a voice, end on a pause or the hard limit."""
    def __init__(self, device: Device):
        self.device = device
        self.parts: list[tuple[bytes, float, float, float]] = []  # PCM, seconds, level, voiced seconds.
        self.start = 0.0
        self.end = 0.0
        self.rms = 0.0
        self.floor: float | None = None
        self.quiet = 0.0
        self.speech = 0.0

    def push(self, data: bytes, end: float, busy=False) -> list[Clip]:
        d = self.device
        frames = len(data) // (2 * d.channels)
        if not frames:
            return []
        duration = frames / d.rate
        start = max(0.0, end - duration)
        clips = []
        # WASAPI loopback can stop supplying samples when playback is silent.
        if self.parts and start - self.end > .8:
            clips += self.flush()
        if not self.parts:
            self.start = start
        self.end = end
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
        self.rms = float(np.sqrt(np.mean(samples * samples)))
        # The noise floor follows the quietest sound and slowly rises, so a new fan is learnt within seconds.
        self.floor = self.rms if self.floor is None else min(self.rms, max(self.floor, 1) * 1.1 ** duration)
        voiced = duration if self.rms >= voice_threshold(self.floor) else 0.0
        self.quiet = 0.0 if voiced else self.quiet + duration
        self.speech += voiced
        self.parts.append((data, duration, self.rms, voiced))
        if not self.speech:
            while self.end - self.start - self.parts[0][1] >= LEAD_SECONDS:
                self.start += self.parts.pop(0)[1]
            return clips
        seconds = self.end - self.start
        if seconds >= MAX_SECONDS:
            clips += self.flush(self.quietest())
        elif (self.quiet >= PAUSE_SECONDS and seconds >= (BUSY_SECONDS if busy else MIN_SECONDS)
              or self.quiet >= LONG_PAUSE and not busy):
            clips += self.flush()
        return clips

    def expire(self, now: float) -> list[Clip]:
        """Send the last words when the source stops supplying samples."""
        return self.flush() if self.speech and now - self.end >= LONG_PAUSE else []

    def quietest(self) -> int:
        """Where to cut a voice that never pauses: between two words of the last seconds, not inside one."""
        first = len(self.parts) - 1
        seconds = self.parts[first][1]
        while first and seconds + self.parts[first - 1][1] <= 3:
            first -= 1
            seconds += self.parts[first][1]
        return min(range(first, len(self.parts)), key=lambda i: self.parts[i][2]) + 1

    def flush(self, count: int | None = None) -> list[Clip]:
        parts, self.parts = self.parts[:count], self.parts[count:] if count else []
        speech = sum(part[3] for part in parts)
        end = self.start + sum(part[1] for part in parts) if self.parts else self.end
        clip = Clip(self.device.source, self.start, end, self.device.rate, self.device.channels,
                    b"".join(part[0] for part in parts), speech)
        self.start = end
        self.speech = sum(part[3] for part in self.parts)
        self.quiet = 0.0
        # A click or a key press is not a word, and Handy would invent one.
        return [clip] if speech >= MIN_SPEECH else []


def resample(samples: np.ndarray, rate: int) -> np.ndarray:
    """To 16 kHz with a windowed-sinc low-pass filter, one weighted sum per output sample."""
    if rate == RATE:
        return samples
    common = math.gcd(rate, RATE)
    up, down = RATE // common, rate // common
    slowest = min(rate, RATE)
    half = math.ceil(24 * rate / slowest)
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(samples, half), 2 * half + 1)
    result = np.zeros(math.ceil(len(samples) * up / down), np.float32)
    for phase in range(min(up, len(result))):
        offset = np.arange(-half, half + 1) - phase * down % up / up
        kernel = np.sinc(offset * .92 * slowest / rate) * (1 + np.cos(np.pi * offset / (half + 1)))
        part = windows[phase * down // up::down] @ (kernel / kernel.sum()).astype(np.float32)
        result[phase::up] = part[:len(result[phase::up])]
    return result


def write_wav(samples: np.ndarray, path: Path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(np.round(samples), -32768, 32767).astype("<i2").tobytes())


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)


def remove_old_audio(folder: Path | None = None):
    """Extracts kept after a failure must not stay on the disk for ever."""
    for path in (folder or Path(tempfile.gettempdir())).glob(AUDIO_PREFIX + "*"):
        try:
            if time.time() - path.stat().st_mtime > AUDIO_DAYS * 86400:
                shutil.rmtree(path)
        except OSError:
            pass


class MeetingSession:
    """All hardware and transcription work happens off the Tk main thread."""
    def __init__(self, engine: HandyEngine, devices: list[Device], events: queue.Queue):
        self.engine = engine
        self.devices = devices
        self.events = events
        self.stop_requested = threading.Event()
        self.audio: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.levels: dict[str, float] = {}
        # Successful clips are immediately removed. Failed clips stay in this
        # directory so a transient backend failure cannot silently erase speech.
        self.directory = Path(tempfile.mkdtemp(prefix=AUDIO_PREFIX))
        self.failed_dir: Path | None = None
        self._counter = 0
        self._thread = threading.Thread(target=self._run, name="meeting", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self.stop_requested.set()

    def emit(self, kind, value=None):
        self.events.put((kind, value))

    def _enqueue(self, clip: Clip):
        self._counter += 1
        path = self.directory / f"{self._counter:05d}-{clip.source}-{int(clip.start)}s.wav"
        samples = np.frombuffer(clip.data, dtype="<i2").astype(np.float32).reshape(-1, clip.channels).mean(axis=1)
        write_wav(resample(samples, clip.rate), path)
        self.emit("queued")
        self.jobs.put(Job(clip.source, clip.start, clip.end, path, clip.speech))

    def _transcriber(self):
        voices = None
        if any(device.source != "Moi" for device in self.devices):
            try:
                from voices import Voices
                voices = Voices()
            except Exception:
                self.emit("warning", "Les voix ne peuvent pas être distinguées : elles resteront sous « Participants ».")
        bundled = isinstance(self.engine, BundledEngine)
        failure = None
        try:
            if bundled:
                try:
                    self.engine.warm_up()
                except Exception as exc:
                    failure = str(exc)
                    self.emit("error", failure)
                    self.stop_requested.set()
            while (job := self.jobs.get()) is not None:
                if failure is not None:
                    self.failed_dir = self.directory
                else:
                    for part in self._split(job, voices) if voices and job.source != "Moi" else [job]:
                        self._transcribe(part)
                self.jobs.task_done()
                self.emit("processed")
        finally:
            if bundled:
                self.engine.close()

    def _split(self, job: Job, voices) -> list[Job]:
        """One extract per person. The original is only removed once its parts are written."""
        try:
            samples = read_wav(job.path)
            turns = voices.turns(samples)
            sources = ["Participants" if turn.voice is None else f"Voix {turn.voice + 1}" for turn in turns]
            if len(turns) < 2:
                return [replace(job, source=sources[0])] if turns else [job]
            # Cut in the middle of the silence between two people.
            cuts = [0.0, *((a.end + b.start) / 2 for a, b in zip(turns, turns[1:])), len(samples) / RATE]
            parts = []
            for i, (turn, source) in enumerate(zip(turns, sources)):
                path = job.path.with_name(f"{job.path.stem}-{i + 1}.wav")
                write_wav(samples[int(cuts[i] * RATE):int(cuts[i + 1] * RATE)], path)
                parts.append(Job(source, job.start + turn.start, job.start + turn.end, path, turn.speech))
            job.path.unlink()
            return parts
        except Exception:
            return [job]  # The words matter more than who said them.

    def _transcribe(self, job: Job):
        try:
            try:
                text = self.engine.transcribe(job.path)
            except RuntimeError:
                if isinstance(self.engine, BundledEngine):
                    raise
                text = self.engine.transcribe(job.path)  # One bad start of Handy must not cost a passage.
        except Exception as exc:
            self.failed_dir = self.directory
            self.emit("clip_error", f"{stamp(job.start)} · {job.source} · {exc}")
        else:
            if text:
                self.emit("line", Line(job.source, job.start, job.end, text, job.speech))
            try:
                job.path.unlink()
            except OSError:
                self.failed_dir = self.directory

    def _run(self):
        api = None
        streams = {}
        worker = None
        started = None
        segmenters = {device.source: Segmenter(device) for device in self.devices}
        try:
            import pyaudiowpatch as p
            api = p.PyAudio()
            worker = threading.Thread(target=self._transcriber, name="handy", daemon=True)
            worker.start()

            def callback(device):
                def on_samples(data, frame_count, time_info, status):
                    if started is not None and data:
                        self.audio.put((device.source, data, time.monotonic() - started, status))
                    return (None, p.paContinue)
                return on_samples

            for device in self.devices:
                s = api.open(
                    format=p.paInt16, channels=device.channels, rate=device.rate,
                    input=True, input_device_index=device.index,
                    frames_per_buffer=1024, stream_callback=callback(device), start=False
                )
                streams[device.source] = s
            if self.stop_requested.is_set():
                return
            started = time.monotonic()
            for s in streams.values():
                s.start_stream()
            self.emit("recording")
            last_warning = 0.0

            def consume(packet):
                nonlocal last_warning
                source, data, elapsed, status = packet
                if status and elapsed - last_warning > 10:
                    self.emit("warning", "Un périphérique audio a signalé un retard. Vérifie la charge du PC.")
                    last_warning = elapsed
                for clip in segmenters[source].push(data, elapsed, self.jobs.unfinished_tasks > 1):
                    self._enqueue(clip)
                self.levels[source] = segmenters[source].rms

            last_check = started
            while not self.stop_requested.is_set():
                try:
                    consume(self.audio.get(timeout=.25))
                except queue.Empty:
                    pass
                if time.monotonic() - last_check > .3:
                    last_check = time.monotonic()
                    for segmenter in segmenters.values() if self.audio.empty() else ():
                        for clip in segmenter.expire(last_check - started):
                            self._enqueue(clip)
                    # Losing the headset must not lose the rest of the meeting.
                    for source in [source for source, s in streams.items() if not s.is_active()]:
                        streams.pop(source).close()
                        if not streams:
                            raise RuntimeError("Le périphérique audio s’est arrêté. Vérifie tes périphériques, puis relance la réunion.")
                        self.emit("warning", f"La source « {source} » s’est arrêtée. L’autre continue : relance la réunion pour la retrouver.")
        except Exception as exc:
            self.emit("error", str(exc))
        finally:
            # Close capture first, then drain the last callbacks before flushing.
            for s in streams.values():
                try:
                    if s.is_active():
                        s.stop_stream()
                except Exception:
                    pass
                try:
                    s.close()
                except Exception:
                    pass
            if api is not None:
                try:
                    api.terminate()
                except Exception:
                    pass
            self.emit("finishing")
            if started is not None:
                try:
                    while True:
                        source, data, elapsed, _ = self.audio.get_nowait()
                        for clip in segmenters[source].push(data, elapsed):
                            self._enqueue(clip)
                except queue.Empty:
                    pass
                except Exception as exc:
                    self.emit("error", str(exc))
                for segmenter in segmenters.values():
                    try:
                        for clip in segmenter.flush():
                            self._enqueue(clip)
                    except Exception as exc:
                        self.emit("error", str(exc))
            if worker is not None:
                self.jobs.put(None)
                worker.join()
            try:
                self.directory.rmdir()
            except OSError:
                self.failed_dir = self.directory
            self.emit("done", str(self.failed_dir) if self.failed_dir else None)
