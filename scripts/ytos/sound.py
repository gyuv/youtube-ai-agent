"""Sound effects and music, made from scratch: nothing to license, nothing to claim."""
from __future__ import annotations

import random

import numpy as np

RATE = 48000


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * RATE)) / RATE


def effect(name: str) -> np.ndarray:
    """-1..1 mono."""
    if name == "pop":
        t = _t(0.16)
        return np.sin(2 * np.pi * np.cumsum(420 + 900 * np.exp(-t * 28)) / RATE) * np.exp(-t * 26) * 0.8
    if name == "boing":
        t = _t(0.45)
        return np.sin(2 * np.pi * np.cumsum(210 + 150 * np.sin(t * 34) * np.exp(-t * 5) + 240 * t) / RATE) * np.exp(-t * 7) * 0.6
    if name == "sparkle":
        t, out = _t(0.7), np.zeros(int(0.7 * RATE))
        for i, f in enumerate((1568, 1976, 2349, 3136)):
            d = t - i * 0.06
            out += np.where(d > 0, np.sin(2 * np.pi * f * d) * np.exp(-np.maximum(d, 0) * 11), 0) * 0.28
        return out
    if name == "whoosh":
        t = _t(0.42)
        noise = np.random.default_rng(1).normal(size=len(t))
        smooth = np.convolve(noise, np.ones(24) / 24, "same")
        return smooth * np.sin(np.pi * t / t[-1]) ** 2 * 1.3
    raise KeyError(name)


def mix(voice: bytes, hits: list[tuple[float, str]], level: float = 0.30) -> bytes:
    """Lay effects under 16-bit mono speech."""
    track = np.frombuffer(voice, dtype="<i2").astype(np.float64) / 32768
    for at, name in hits:
        sound, i = effect(name) * level, int(max(at, 0) * RATE)
        n = min(len(sound), len(track) - i)
        if n > 0:
            track[i:i + n] += sound[:n]
    return (np.clip(track, -0.98, 0.98) * 32767).astype("<i2").tobytes()


def mouth(voice: bytes, fps: int) -> list[float]:
    """How open the mouth is on each frame, from the loudness of the actual voice."""
    track = np.frombuffer(voice, dtype="<i2").astype(np.float64)
    step = RATE // fps
    n = len(track) // step
    if not n:
        return []
    level = np.sqrt((track[:n * step].reshape(n, step) ** 2).mean(axis=1))
    level = np.clip(level / max(np.percentile(level, 92), 200), 0, 1) ** 0.8
    level[level < 0.14] = 0
    held = np.convolve(np.pad(level, 1, "edge"), [0.2, 0.6, 0.2], "valid")
    return [round(float(v), 2) for v in held]


def music(seconds: float, seed: str, mood: str = "playful") -> bytes:
    """A gentle loop: plucked chords, bass, a wandering tune and a shaker. 16-bit mono."""
    rng = random.Random(seed)
    bpm, chords, tune, bright = {
        "playful": (112, [(60, 64, 67), (57, 60, 64), (65, 69, 72), (67, 71, 74)], (72, 74, 76, 79, 81, 84), 0.5),
        "cosy": (84, [(57, 60, 64, 67), (62, 65, 69, 72), (55, 59, 62, 65), (60, 64, 67, 71)], (69, 72, 74, 76, 79), 0.2),
    }[mood]
    beat = 60 / bpm
    bars = 8
    out = np.zeros(int(bars * 4 * beat * RATE) + RATE)

    def note(midi: float, at: float, length: float, volume: float, shine: float) -> None:
        t = _t(length)
        f = 440 * 2 ** ((midi - 69) / 12)
        wave = (np.sin(2 * np.pi * f * t) + shine * np.sin(4 * np.pi * f * t) * np.exp(-t * 6) + 0.25 * np.sin(6 * np.pi * f * t) * np.exp(-t * 12)) * np.exp(-t * 3.6) * np.minimum(t * 300, 1)
        i = int(at * RATE)
        n = min(len(wave), len(out) - i)
        out[i:i + n] += wave[:n] * volume

    hiss = np.random.default_rng(3).normal(size=int(0.05 * RATE)) * np.exp(-_t(0.05) * 70)
    for bar in range(bars):
        chord, start = chords[bar % 4], bar * 4 * beat
        note(chord[0] - 24, start, 1.2, 0.42, 0.1)
        note(chord[0] - 24 + (7 if bar % 2 else 0), start + 2 * beat, 1.0, 0.34, 0.1)
        for i in range(8):
            if i % 2 or mood == "cosy":
                note(chord[(i * 2 + bar) % len(chord)], start + i * beat / 2, 0.7, 0.16, bright)
            j = int((start + i * beat / 2) * RATE)
            out[j:j + len(hiss)] += hiss * (0.05 if i % 2 else 0.025)
        at = 0.0
        while at < 4:
            size = rng.choice([0.5, 0.5, 1, 1.5])
            if rng.random() < 0.72:
                note(rng.choice([n for n in tune if min(abs(n - c) % 12 for c in chord) in (0, 2)] or tune), start + at * beat, 0.9, 0.20, bright)
            at += size
    loop = out[:int(bars * 4 * beat * RATE)]
    loop[:RATE] += out[len(loop):len(loop) + RATE]  # the tail rings into the next round
    full = np.tile(loop / max(np.abs(loop).max(), 1e-6) * 0.7, int(seconds * RATE / len(loop)) + 1)[:int(seconds * RATE)]
    return (full * 32767).astype("<i2").tobytes()
