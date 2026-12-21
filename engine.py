"""Backend: two independent Windows WASAPI captures + real Handy CLI."""
from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

MIN_SECONDS = 8
MAX_SECONDS = 16
PAUSE_SECONDS = .55
QUIET_PEAK = 24
SPEECH_RMS = 120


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
    """Voiced seconds per source. Empty unless both sources spoke: one voice alone has no share."""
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
    """Keep contiguous PCM for each channel; cut on a pause or the hard limit."""
    def __init__(self, device: Device):
        self.device = device
        self.parts: list[bytes] = []
        self.frames = 0
        self.quiet = 0.0
        self.rms = 0.0
        self.speech = 0.0
        self.start = 0.0
        self.end = 0.0

    def push(self, data: bytes, end: float) -> list[Clip]:
        if not data:
            return []
        d = self.device
        frames = len(data) // (2 * d.channels)
        duration = frames / d.rate
        if frames == 0:
            return []
        start = max(0.0, end - duration)
        clips = []
        # WASAPI loopback can stop supplying samples when playback is silent.
        if self.parts and start - self.end > 0.8:
            if clip := self.flush():
                clips.append(clip)
        if not self.parts:
            self.start = start
        self.parts.append(data)
        self.frames += frames
        self.end = end
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
        self.rms = float(np.sqrt(np.mean(samples * samples)))
        self.quiet = self.quiet + duration if self.rms < SPEECH_RMS else 0
        if self.rms >= SPEECH_RMS:
            self.speech += duration
        seconds = self.frames / d.rate
        if seconds >= MAX_SECONDS or (seconds >= MIN_SECONDS and self.quiet >= PAUSE_SECONDS):
            if clip := self.flush():
                clips.append(clip)
        return clips

    def flush(self) -> Clip | None:
        if not self.parts:
            return None
        d = self.device
        clip = Clip(d.source, self.start, self.end, d.rate, d.channels, b"".join(self.parts), self.speech)
        self.parts.clear()
        self.frames = 0
        self.quiet = 0
        self.speech = 0.0
        return clip


def write_wav(clip: Clip, path: Path) -> bool:
    # Downmix before resampling. Use polyphase anti-aliasing (not dropping samples).
    samples = np.frombuffer(clip.data, dtype="<i2").astype(np.float32)
    if not samples.size or np.max(np.abs(samples)) < QUIET_PEAK:
        return False
    samples = samples.reshape(-1, clip.channels).mean(axis=1)
    if clip.rate != 16000:
        gcd = math.gcd(clip.rate, 16000)
        samples = resample_poly(samples, 16000 // gcd, clip.rate // gcd)
    if not samples.size:
        return False
    pcm = np.clip(np.round(samples), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm.tobytes())
    return True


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
        self.directory = Path(tempfile.mkdtemp(prefix="Releve-audio-"))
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
        if write_wav(clip, path):
            self.emit("queued")
            self.jobs.put(Job(clip.source, clip.start, clip.end, path, clip.speech))

    def _transcriber(self):
        while (job := self.jobs.get()) is not None:
            try:
                text = self.engine.transcribe(job.path)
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
            finally:
                self.emit("processed")

    def _run(self):
        api = None
        streams = []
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
                streams.append(s)
            if self.stop_requested.is_set():
                return
            started = time.monotonic()
            for s in streams:
                s.start_stream()
            self.emit("recording")
            last_warning = 0.0

            def consume(packet):
                nonlocal last_warning
                source, data, elapsed, status = packet
                if status and elapsed - last_warning > 10:
                    self.emit("warning", "Un périphérique audio a signalé un retard. Vérifie la charge du PC.")
                    last_warning = elapsed
                for clip in segmenters[source].push(data, elapsed):
                    self._enqueue(clip)
                self.levels[source] = segmenters[source].rms

            last_check = started
            while not self.stop_requested.is_set():
                try:
                    consume(self.audio.get(timeout=.25))
                except queue.Empty:
                    pass
                if time.monotonic() - last_check > 1:
                    if not all(s.is_active() for s in streams):
                        raise RuntimeError("Un périphérique audio s’est arrêté. Relance la réunion après avoir vérifié tes périphériques.")
                    last_check = time.monotonic()
        except Exception as exc:
            self.emit("error", str(exc))
        finally:
            # Close capture first, then drain the last callbacks before flushing.
            for s in streams:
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
                        if clip := segmenter.flush():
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
