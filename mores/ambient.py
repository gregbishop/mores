"""a procedural ambient bed: no model, no samples, just slow mathematics.

deliberately modest — a low drone of breathing detuned partials under a
faint noise wash, meant to sit far beneath narration. a real score can
replace it someday; the pipeline only needs a bed that never phones home
and always renders. deterministic per seed.
"""

from __future__ import annotations

import numpy as np

SAMPLE_RATE = 24000  # matches the narration wavs


def drone(
    seconds: float, *, seed: int = 7, sample_rate: int = SAMPLE_RATE,
    root_hz: float = 55.0,
) -> np.ndarray:
    """float32 mono ambient bed of the requested length, peaks below ±0.85."""
    rng = np.random.default_rng(seed)
    n = max(1, int(seconds * sample_rate))
    t = np.arange(n, dtype=np.float64) / sample_rate
    out = np.zeros(n)
    # detuned partials of a low root, each breathing on its own slow cycle
    for ratio, level in ((1.0, 1.0), (1.5, 0.4), (2.0, 0.3), (2.997, 0.15)):
        for detune in (-1.0, 1.0):
            hz = root_hz * ratio + detune * rng.uniform(0.05, 0.25)
            breath = 0.6 + 0.4 * np.sin(
                2 * np.pi * rng.uniform(0.01, 0.04) * t + rng.uniform(0, 6.28)
            )
            out += level * breath * np.sin(2 * np.pi * hz * t + rng.uniform(0, 6.28))
    # a faint wash: slow noise interpolated up to rate (a cheap low-pass)
    slow = rng.standard_normal(max(2, int(seconds * 8)))
    out += 0.8 * np.interp(
        np.linspace(0, len(slow) - 1, n), np.arange(len(slow)), slow
    )
    out /= max(1e-9, float(np.max(np.abs(out))))
    fade = min(n // 2, int(3.0 * sample_rate))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        out[:fade] *= ramp
        out[-fade:] *= ramp[::-1]
    return (0.85 * out).astype(np.float32)


def war_drums(
    seconds: float, *, seed: int = 7, sample_rate: int = SAMPLE_RATE,
    bpm: float = 56.0,
) -> np.ndarray:
    """the saga bed (plan 025): the drone underneath, a slow deep war-drum
    pulse over it — tension, not melody. deterministic per seed, still
    meant to sit under narration."""
    rng = np.random.default_rng(seed ^ 0x5741)
    base = drone(seconds, seed=seed, sample_rate=sample_rate,
                 root_hz=41.2).astype(np.float64)
    n = base.size
    beat = int(sample_rate * 60.0 / bpm)
    hit_len = int(0.35 * sample_rate)
    t_hit = np.arange(hit_len) / sample_rate
    # a deep skin hit: pitch-dropping sine thump with a noise crack
    for start in range(0, n - hit_len, beat):
        accent = 1.0 if (start // beat) % 4 == 0 else rng.uniform(0.35, 0.55)
        hz = 60.0 * np.exp(-t_hit * 6.0) + 38.0
        thump = np.sin(2 * np.pi * np.cumsum(hz) / sample_rate)
        crack = rng.standard_normal(hit_len) * np.exp(-t_hit * 40.0) * 0.25
        env = np.exp(-t_hit * 7.0)
        base[start:start + hit_len] += accent * 0.9 * env * (thump + crack)
    base /= max(1e-9, float(np.max(np.abs(base))))
    fade = min(n // 2, int(3.0 * sample_rate))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        base[:fade] *= ramp
        base[-fade:] *= ramp[::-1]
    return (0.85 * base).astype(np.float32)
