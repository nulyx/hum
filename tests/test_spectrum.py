import cmath
import math
import subprocess
import time

import pytest

from hum import spectrum
from hum.spectrum import RATE, SIZE, Samples, bars, fft


def tone(frequency, amplitude=20000):
    return [int(amplitude * math.sin(2 * math.pi * frequency * n / RATE)) for n in range(SIZE)]


def test_fft():
    values = [complex(n % 5, n % 3) for n in range(32)]
    slow = [sum(v * cmath.exp(-2j * math.pi * k * n / 32) for n, v in enumerate(values)) for k in range(32)]
    assert fft(values) == pytest.approx(slow)


def test_strength_of_a_tone():
    strengths = spectrum._strengths(tone(1000))
    loudest = max(range(len(strengths)), key=strengths.__getitem__)
    assert loudest * RATE / SIZE == pytest.approx(1000, abs=RATE / SIZE)
    assert strengths[loudest] == pytest.approx(20000 / 32768, rel=0.15)


@pytest.mark.parametrize("number", [1, 7, 33, 120])
def test_bars(number):
    assert bars([0] * SIZE, number) == [0.0] * number
    heights = bars(tone(440), number)
    assert len(heights) == number and all(0 <= height <= 1 for height in heights)
    at = math.log(440 / spectrum.LOWEST) / math.log(spectrum.HIGHEST / spectrum.LOWEST) * number
    assert abs(heights.index(max(heights)) - at) <= 2
    assert bars(tone(440), 0) == []


def test_low_and_high_tones_are_apart():
    low, high = bars(tone(60), 30), bars(tone(8000), 30)
    assert max(low[:5]) > 0.5 > max(low[15:]) and max(high[-5:]) > 0.5 > max(high[:15])


def wait_for(samples, position):
    for _ in range(300):
        if found := samples.at(position):
            return found
        time.sleep(0.01)
    raise AssertionError("nothing was decoded")


def frequency(samples):
    strengths = spectrum._strengths(samples)
    return max(range(len(strengths)), key=strengths.__getitem__) * RATE / SIZE


def test_samples_follow_the_position(tmp_path):
    path = tmp_path / "a.wav"
    # 500 Hz in the first 20 seconds, 2000 Hz afterwards
    source = "sine=500:duration=20[a];sine=2000:duration=20[b];[a][b]concat=v=0:a=1"
    subprocess.run(["ffmpeg", "-v", "error", "-filter_complex", source, str(path)], check=True)
    samples = Samples(path)
    try:
        assert frequency(wait_for(samples, 1)) == pytest.approx(500, abs=15)
        assert len(samples._data) <= (spectrum.AHEAD + 2) * RATE * 2  # not the whole file
        assert frequency(wait_for(samples, 30)) == pytest.approx(2000, abs=15)
        assert frequency(wait_for(samples, 5)) == pytest.approx(500, abs=15)
        wait_for(samples, 39.5)
        assert samples.at(39.99) is None
        assert samples.at(60) is None
    finally:
        samples.close()
    samples._process.wait(5)


def test_missing_file(tmp_path):
    samples = Samples(tmp_path / "gone.mp3")
    for _ in range(20):
        assert samples.at(0) is None
        time.sleep(0.005)
    samples.close()
