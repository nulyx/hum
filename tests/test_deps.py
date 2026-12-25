import pytest

from hum import deps


@pytest.mark.parametrize(
    ("family", "command"),
    [
        ("arch", "sudo pacman -S mpv ffmpeg"),
        ("debian", "sudo apt install libmpv2 ffmpeg"),
        ("fedora", "sudo dnf install mpv-libs ffmpeg-free"),
        (None, "package manager"),
        ("suse", "sudo zypper install libmpv2 ffmpeg"),
        ("alpine", "sudo apk add mpv-libs ffmpeg"),
    ],
)
def test_instructions(family, command):
    assert command in deps.instructions(["mpv", "ffmpeg"], family)


def test_only_missing_parts_are_listed():
    assert "sudo pacman -S ffmpeg" in deps.instructions(["ffmpeg"], "arch")
    assert "libmpv" not in deps.instructions(["ffmpeg"], "debian")


def test_missing_tools_are_detected(monkeypatch):
    def no_mpv():
        raise OSError

    monkeypatch.setattr(deps, "load_mpv", no_mpv)
    monkeypatch.setattr(deps.shutil, "which", lambda name: None)
    assert deps.missing() == ["mpv", "ffmpeg"]
    assert "mpv, ffmpeg" in deps.check()
