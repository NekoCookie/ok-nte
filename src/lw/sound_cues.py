"""[lw] Game sounds that tell a combat event, matched on the audio the dodge listener reads.

User 2026-12-26: the break, the parry and others have a clear sound of their own. A sound is
heard through cutscenes and effects that cover the screen. Checked by replaying 15 minutes of
recorded fights through the listener's own windows against the battle report's hits.
"""

import os
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from ok import Logger
from scipy.fft import irfft, next_fast_len, rfft
from scipy.signal import butter, sosfiltfilt

from src.utils import clock

logger = Logger.get_logger(__name__)

MIN_LOUDNESS = 0.02  # quieter pieces fit anything
CUES_FRESH = 120.0  # none heard for so long: the sound is off
SAME_SOUND = 0.6  # one sound stays in the 0.2s windows of several checks

BOSS_BREAK = "boss_break"
BLACKBIRD_HEAVY = "blackbird_heavy"
BLACKBIRD_A3 = "blackbird_a3"
BLACKBIRD_A4 = "blackbird_a4"
PARRY = "parry"
NITSA_A3 = "nitsa_a3"


@dataclass(frozen=True, slots=True)
class CueClip:
    file: str
    threshold: float
    above: int = 0  # Hz; only this band is compared


@dataclass(frozen=True, slots=True)
class SoundCue:
    clips: tuple[CueClip, ...]  # any of them tells it


CUES = {
    # 10 of 10 breaks at 0.41 or more, anything else 0.12 at most; heard 0.41s after the break.
    BOSS_BREAK: SoundCue((CueClip("boss_break.wav", 0.25),)),
    # The Witch form's heavy: 28 of 29, 2 false in 15 minutes; heard 0.30s after its first hit.
    BLACKBIRD_HEAVY: SoundCue((CueClip("blackbird_heavy.wav", 0.45),)),
    # The rustle under A3's six hits (user 2026-12-26: very clear, nothing else like it). The
    # game plays the same sound every time; the clip is its first 0.1s from the owner's recording
    # of A3 on its own. 62 of 63 strings at 0.20 or more, heard 0.15s after the hit, 0.14 at most
    # before A3; pieces cut from fights carried hits along and mistook others for it at 0.59.
    BLACKBIRD_A3: SoundCue((CueClip("blackbird_a3.wav", 0.17, 1500),)),
    # A4 slams the ground; its first 0.1s, also from the owner's recording. 136 of 140 in fights
    # at 0.19 or more, heard 0.15s after the hit, anything else 0.13 at most.
    BLACKBIRD_A4: SoundCue((CueClip("blackbird_a4.wav", 0.17, 4000),)),
    # Also tells when an enhanced E may have been lost to the counter.
    # 21 of 21 at 0.35 or more, anything else 0.14 at most.
    PARRY: SoundCue((CueClip("parry.wav", 0.25),)),
    # The swing of Nitsa's third normal, three sounds in turn, averaged over a 95s recording of
    # her normals alone: 23 of 23 at 0.50 or more, anything else 0.18 at most. It starts 0.27s
    # before the hit, so a normal that misses is heard too.
    NITSA_A3: SoundCue(
        (
            CueClip("nitsa_a3_1.wav", 0.35, 4000),
            CueClip("nitsa_a3_2.wav", 0.35, 1500),
            CueClip("nitsa_a3_3.wav", 0.35, 4000),
        )
    ),
}


class _Clip:
    """A cue's piece of sound, ready to be compared."""

    def __init__(self, sample: np.ndarray, threshold: float = 0.0):
        cue = np.asarray(sample, dtype=np.float32)
        cue = cue - np.mean(cue)
        norm = np.linalg.norm(cue)
        self.size = len(cue)
        self.threshold = threshold
        self.cue = cue[::-1] / norm if norm > 0 else None
        self._spectra = {}

    def spectrum(self, length: int) -> np.ndarray:
        if length not in self._spectra:
            self._spectra[length] = rfft(self.cue, length)
        return self._spectra[length]


class _Window:
    """One listener window; its transform is shared by every clip compared with it."""

    def __init__(self, stream: np.ndarray):
        self.size = len(stream)
        # As long as the window: only the wrapped start is wrong, and it is cut off below.
        self.length = next_fast_len(self.size, real=True)
        self.spectrum = rfft(np.asarray(stream, dtype=np.float32), self.length)
        stream = np.asarray(stream, dtype=np.float64)
        self.total = np.concatenate(([0.0], np.cumsum(stream)))
        self.power = np.concatenate(([0.0], np.cumsum(np.square(stream))))
        self._loudness = {}

    def loudness(self, size: int) -> np.ndarray:
        if size not in self._loudness:
            mean_part = np.square(self.total[size:] - self.total[:-size]) / size
            power = self.power[size:] - self.power[:-size]
            self._loudness[size] = np.sqrt(np.maximum(power - mean_part, 0.0))
        return self._loudness[size]

    def fit(self, clip: _Clip) -> float:
        """How well the clip fits its best piece of the window, 0-1.

        Only divides by the loudness of the piece it is compared with, so other sounds in the
        window (switches, skills) do not hide it."""

        if clip.cue is None or not 0 < clip.size <= self.size:
            return 0.0
        fit = irfft(self.spectrum * clip.spectrum(self.length), self.length)
        fit = fit[clip.size - 1 : self.size]
        loudness = self.loudness(clip.size)
        audible = loudness > loudness.max() * MIN_LOUDNESS
        if not audible.any():
            return 0.0
        return float(np.max(fit[audible] / loudness[audible]))


def cue_fit(stream: np.ndarray | None, sample: np.ndarray | None) -> float:
    if stream is None or sample is None or not 0 < len(sample) <= len(stream):
        return 0.0
    return _Window(stream).fit(_Clip(sample))


@lru_cache(maxsize=4)
def _band_filter(above: int, rate: int) -> np.ndarray:
    return butter(4, above, "highpass", fs=rate, output="sos")


def _band(stream: np.ndarray, above: int, rate: int) -> np.ndarray:
    return sosfiltfilt(_band_filter(above, rate), stream) if above else stream


class SoundCueMixin:
    """For the listener: remembers when each cue was last heard (``clock`` time)."""

    _lw_cue_samples: dict | None = None
    lw_cues_wanted = None  # callable: a fight goes on

    def lw_match_cues_while_idle(self, audio_window: np.ndarray) -> None:
        """Dodges are not matched during ultimate cutscenes, the cues still are: live
        2026-12-26 12:51:26 a break under Zankou's ultimate went unheard (it fits 0.73)."""

        if callable(self.lw_cues_wanted) and self.lw_cues_wanted():
            self.lw_match_cues(self._prepare_stream_waveform(audio_window))

    def _lw_load_cue_samples(self) -> dict:
        samples = {}
        folder = os.path.dirname(getattr(self, "sample_path", None) or "")
        for name, cue in CUES.items():
            try:
                clips = []
                for clip in cue.clips:
                    sample = self._load_and_cache(os.path.join(folder, clip.file))
                    sample = _band(sample, clip.above, self.used_sr)
                    clips.append((clip.above, _Clip(sample, clip.threshold)))
                samples[name] = clips
            except Exception as error:  # the dodge listener goes on without it
                logger.warning(f"sound cue {name} not loaded: {error}")
        return samples

    def lw_match_cues(self, stream: np.ndarray | None) -> None:
        if stream is None:
            return
        if self._lw_cue_samples is None:
            self._lw_cue_heard_at = {}
            self._lw_cue_samples = self._lw_load_cue_samples()
        windows = {}
        for name, clips in self._lw_cue_samples.items():
            for above, clip in clips:
                if above not in windows:
                    windows[above] = _Window(_band(stream, above, self.used_sr))
                score = windows[above].fit(clip)
                if score >= clip.threshold:
                    break
            else:
                continue
            now = clock.now()
            if now - self._lw_cue_heard_at.get(name, -SAME_SOUND) >= SAME_SOUND:
                self._lw_cue_heard_at[name] = now
                logger.info(f"sound cue heard: {name} ({score:.2f})")

    def lw_cue_heard_at(self, name: str) -> float:
        """0 when it was not heard yet."""

        return getattr(self, "_lw_cue_heard_at", {}).get(name, 0.0)


def cues_work(task, now: float) -> bool:
    """Any cue was heard lately, so one that is missing was not played yet."""

    heard_at = max(cue_heard_at(task, name) for name in CUES)
    return heard_at > 0 and now - heard_at <= CUES_FRESH


def cue_heard_at(task, name: str) -> float:
    """When the cue was last heard, 0 without one or without the listener."""

    read = getattr(task, "lw_sound_cue_heard_at", None)
    value = read(name) if callable(read) else 0.0
    return value if isinstance(value, float) else 0.0
