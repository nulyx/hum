"""Startup check: install instructions for this system if mpv or ffmpeg is missing."""

from __future__ import annotations

import platform
import shutil

from .paths import DATA_DIR
from .player import load_mpv

# distribution family -> (install command, mpv library package, ffmpeg package)
_LINUX = {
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


def linux_family() -> str | None:
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return None
    names = f"{release.get('ID', '')} {release.get('ID_LIKE', '')}".lower()
    if "ubuntu" in names:
        return "debian"
    return next((family for family in _LINUX if family in names), None)


def instructions(names: list[str], system: str, family: str | None = None) -> str:
    """Install text for the missing parts. system is the value of platform.system()."""
    lines = [f"hum needs the following, which could not be found: {', '.join(names)}", ""]
    if system == "Darwin":
        lines += ["Install with Homebrew (https://brew.sh):", "", f"    brew install {' '.join(names)}"]
    elif system == "Windows":
        if "ffmpeg" in names:
            lines += ["For ffmpeg, in PowerShell:", "", "    winget install Gyan.FFmpeg", ""]
        if "mpv" in names:
            lines += [
                "For the mpv library (libmpv-2.dll):",
                "",
                "    1. From https://github.com/shinchiro/mpv-winbuild-cmake/releases download",
                "       mpv-dev-x86_64-... .7z (mpv-dev-aarch64-... on ARM).",
                "    2. Put the libmpv-2.dll file inside it into this folder:",
                f"       {DATA_DIR}",
                "",
            ]
        lines.append("Then open a new terminal and try again.")
        return "\n".join(lines)
    elif family in _LINUX:
        command, mpv_package, ffmpeg_package = _LINUX[family]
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
    if not names:
        return None
    system = platform.system()
    if system == "Windows" and "mpv" in names:
        DATA_DIR.mkdir(parents=True, exist_ok=True)  # so the user can put the file there
    return instructions(names, system, linux_family() if system == "Linux" else None)
