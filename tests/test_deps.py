import pytest

from hum import deps


@pytest.mark.parametrize(
    ("system", "family", "command"),
    [
        ("Linux", "arch", "sudo pacman -S mpv ffmpeg"),
        ("Linux", "debian", "sudo apt install libmpv2 ffmpeg"),
        ("Linux", "fedora", "sudo dnf install mpv-libs ffmpeg-free"),
        ("Linux", None, "paket yöneticisiyle"),
        ("Darwin", None, "brew install mpv ffmpeg"),
        ("Windows", None, "winget install Gyan.FFmpeg"),
        ("Windows", None, "libmpv-2.dll"),
    ],
)
def test_instructions(system, family, command):
    assert command in deps.instructions(["mpv", "ffmpeg"], system, family)


def test_only_missing_parts_are_listed():
    assert "sudo pacman -S ffmpeg" in deps.instructions(["ffmpeg"], "Linux", "arch")
    assert "libmpv" not in deps.instructions(["ffmpeg"], "Windows")


def test_missing_tools_are_detected(monkeypatch):
    def no_mpv():
        raise OSError

    monkeypatch.setattr(deps, "load_mpv", no_mpv)
    monkeypatch.setattr(deps.shutil, "which", lambda name: None)
    assert deps.missing() == ["mpv", "ffmpeg"]
    assert "mpv, ffmpeg" in deps.check()
