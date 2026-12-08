import struct
import wave
from functools import lru_cache
from io import BytesIO
from math import exp, sin, tau

try:
    import winsound
except ImportError:
    winsound = None


@lru_cache(maxsize=8)
def _click_wave(volume: int) -> bytes:
    rate = 22050
    duration = 0.115
    level = 14000 * volume / 100
    samples = []
    for frame in range(round(rate * duration)):
        t = frame / rate
        envelope = min(1, t / 0.006, (duration - t) / 0.018) * exp(-t / 0.029)
        low = sin(tau * (560 * t - 700 * t * t))
        high = sin(tau * (880 * t - 900 * t * t))
        samples.append(round(level * envelope * (0.72 * low + 0.28 * high)))

    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buffer.getvalue()


def play_action_sound(volume: int) -> None:
    if winsound is None:
        raise RuntimeError("操作音效需要 Windows 音频输出。")
    # In-memory playback is synchronous. The workbench calls this on its sound worker.
    winsound.PlaySound(_click_wave(volume), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
