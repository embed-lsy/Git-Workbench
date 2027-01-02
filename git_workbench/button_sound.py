import struct
import wave
from functools import lru_cache
from io import BytesIO
from math import exp, sin, tau

from .i18n import tr
try:
    import winsound
except ImportError:
    winsound = None


_NOTES = {
    "commit": ((0.000, 0.105, 490),),
    "push": ((0.000, 0.075, 620), (0.060, 0.090, 930)),
    "pull": ((0.000, 0.075, 820), (0.060, 0.100, 460)),
}


@lru_cache(maxsize=24)
def _click_wave(action: str, volume: int) -> bytes:
    rate = 22050
    notes = _NOTES[action]
    level = 14000 * volume / 100
    samples = [0] * round(rate * max(start + length for start, length, _ in notes))
    for offset, length, pitch in notes:
        start, stop = round(rate * offset), round(rate * (offset + length))
        for frame in range(start, stop):
            t = (frame - start) / rate
            envelope = min(1, t / 0.006, (stop - frame) / (rate * 0.018)) * exp(-t / 0.029)
            phase = tau * (pitch * t - 330 * t * t)
            tone = 0.78 * sin(phase) + 0.22 * sin(1.95 * phase)
            samples[frame] += round(level * envelope * tone)

    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buffer.getvalue()


def play_action_sound(action: str, volume: int) -> None:
    if winsound is None:
        raise RuntimeError(tr("操作音效需要 Windows 音频输出。"))
    # In-memory playback is synchronous. The workbench calls this on its sound worker.
    winsound.PlaySound(_click_wave(action, volume), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
