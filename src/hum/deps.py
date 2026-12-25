"""Startup check: install instructions for this distribution if mpv or ffmpeg is missing."""

from __future__ import annotations

import platform
import shutil

from .player import load_mpv

# distribution family -> (install command, mpv library package, ffmpeg package)
_FAMILIES = {
    "arch": ("sudo pacman -S", "mpv", "ffmpeg"),
    "debian": ("sudo apt install", "libmpv2", "ffmpeg"),
    "fedora": ("sudo dnf install", "mpv-libs", "ffmpeg-free"),
    "suse": ("sudo zypper install", "libmpv2", "ffmpeg"),
    "alpine": ("sudo apk add", "mpv-libs", "ffmpeg"),
}


def missing() -> list[str]:
    """What is missing: "mpv" and/or "ffmpeg"."""
    result = []
    try:
        load_mpv()
    except (OSError, AttributeError):  # AttributeError: libmpv is too old
        result.append("mpv")
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        result.append("ffmpeg")
    return result


def distribution_family() -> str | None:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    names = f"{release.get('ID', '')} {release.get('ID_LIKE', '')}".lower()
    if "ubuntu" in names:
        return "debian"
    return next((family for family in _FAMILIES if family in names), None)


def instructions(names: list[str], family: str | None = None) -> str:
    """Install text for the missing parts."""
    lines = [f"hum needs the following, which could not be found: {', '.join(names)}", ""]
    if family in _FAMILIES:
        command, mpv_package, ffmpeg_package = _FAMILIES[family]
        packages = {"mpv": mpv_package, "ffmpeg": ffmpeg_package}
        lines += ["Install with:", "", f"    {command} {' '.join(packages[name] for name in names)}"]
        if family == "debian" and "mpv" in names:
            lines += ["", "If libmpv2 is not found (Ubuntu 22.04 and older), install libmpv1 instead."]
    else:
        lines.append("Install mpv (libmpv) and ffmpeg with your distribution's package manager.")
    lines += ["", "Then run hum again."]
    return "\n".join(lines)


def check() -> str | None:
    """None if everything is installed, otherwise the instructions to print."""
    names = missing()
    return instructions(names, distribution_family()) if names else None
