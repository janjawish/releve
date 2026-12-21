"""Distinguer les voix distantes sur ce PC : une empreinte par phrase, comparée aux voix déjà entendues.

Les empreintes restent en mémoire le temps de la réunion. Aucune n'est écrite sur le disque.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from engine import BLOCK, RATE, voice_threshold

MODEL = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "voix.onnx"
PAUSE = .25  # A change of speaker is looked for at every pause this long.
MIN_PRINT = .8  # Shorter than that, a voice print is mostly noise.
MIN_NEW = 1.5
SAME = .4  # Tuned on real four-person meetings of the AMI corpus: see LISEZ-MOI.md.
DIFFERENT = .35
MAX_VOICES = 12


@dataclass(frozen=True)
class Turn:
    voice: int | None
    start: float
    end: float
    speech: float


def phrases(samples: np.ndarray) -> list[tuple[float, float]]:
    size = int(BLOCK * RATE)
    blocks = samples[:len(samples) // size * size].reshape(-1, size)
    levels = np.sqrt(np.mean(blocks * blocks, axis=1))
    voiced = np.flatnonzero(levels >= voice_threshold(np.percentile(levels, 10))) if len(levels) else []
    found: list[tuple[float, float]] = []
    for block in voiced:
        start, end = block * BLOCK, (block + 1) * BLOCK
        if found and start - found[-1][1] < PAUSE:
            found[-1] = found[-1][0], end
        else:
            found.append((start, end))
    return found


class Voices:
    def __init__(self, model: Path = MODEL):
        import sherpa_onnx  # Loaded only for a meeting that needs it.
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=1))
        self.known: list[np.ndarray] = []  # One running sum of voice prints per person.

    def print(self, samples: np.ndarray) -> np.ndarray:
        stream = self.extractor.create_stream()
        stream.accept_waveform(RATE, samples[:8 * RATE] / 32768)
        stream.input_finished()
        vector = np.array(self.extractor.compute(stream), np.float32)
        return vector / (np.linalg.norm(vector) or 1)

    def identify(self, samples: np.ndarray) -> int | None:
        seconds = len(samples) / RATE
        if seconds < MIN_PRINT:
            return None
        vector = self.print(samples)
        scores = [float(total @ vector / np.linalg.norm(total)) for total in self.known]
        best = int(np.argmax(scores)) if scores else None
        if best is not None and scores[best] >= SAME:
            self.known[best] += vector * min(seconds, 8)
            return best
        if seconds >= MIN_NEW and len(self.known) < MAX_VOICES and (best is None or scores[best] < DIFFERENT):
            self.known.append(vector * min(seconds, 8))
            return len(self.known) - 1
        return None

    def turns(self, samples: np.ndarray) -> list[Turn]:
        """Who speaks when, in one extract. A phrase too short to tell follows its neighbour."""
        found = [Turn(self.identify(samples[int(start * RATE):int(end * RATE)]), start, end, end - start)
                 for start, end in phrases(samples)]
        voice = next((turn.voice for turn in found if turn.voice is not None), None)
        turns: list[Turn] = []
        for turn in found:
            voice = voice if turn.voice is None else turn.voice
            if turns and turns[-1].voice == voice:
                turns[-1] = replace(turns[-1], end=turn.end, speech=turns[-1].speech + turn.speech)
            else:
                turns.append(replace(turn, voice=voice))
        return turns
