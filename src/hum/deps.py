"""Açılış denetimi: mpv ve ffmpeg yoksa işletim sistemine göre kurulum talimatı."""

from __future__ import annotations

import platform
import shutil

from .paths import DATA_DIR
from .player import load_mpv

# dağıtım ailesi -> (kurulum komutu, mpv kitaplığının paketi, ffmpeg paketi)
_LINUX = {
    "arch": ("sudo pacman -S", "mpv", "ffmpeg"),
    "debian": ("sudo apt install", "libmpv2", "ffmpeg"),
    "fedora": ("sudo dnf install", "mpv-libs", "ffmpeg-free"),
    "suse": ("sudo zypper install", "libmpv2", "ffmpeg"),
    "alpine": ("sudo apk add", "mpv-libs", "ffmpeg"),
}


def missing() -> list[str]:
    """Eksik olanlar: "mpv" ve/veya "ffmpeg"."""
    result = []
    try:
        load_mpv()
    except (OSError, AttributeError):  # AttributeError: libmpv çok eski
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
    """Eksikler için kurulum metni. system, platform.system() değeridir."""
    lines = [f"hum'un çalışması için şunlar eksik: {', '.join(names)}", ""]
    if system == "Darwin":
        lines += ["Homebrew ile kur (https://brew.sh):", "", f"    brew install {' '.join(names)}"]
    elif system == "Windows":
        if "ffmpeg" in names:
            lines += ["ffmpeg için PowerShell'de:", "", "    winget install Gyan.FFmpeg", ""]
        if "mpv" in names:
            lines += [
                "mpv kitaplığı (libmpv-2.dll) için:",
                "",
                "    1. https://github.com/shinchiro/mpv-winbuild-cmake/releases adresinden",
                "       mpv-dev-x86_64-... .7z dosyasını indir (ARM işlemcide mpv-dev-aarch64-...).",
                "    2. İçindeki libmpv-2.dll dosyasını şu klasöre koy:",
                f"       {DATA_DIR}",
                "",
            ]
        lines.append("Sonra yeni bir terminal açıp yeniden dene.")
        return "\n".join(lines)
    elif family in _LINUX:
        command, mpv_package, ffmpeg_package = _LINUX[family]
        packages = {"mpv": mpv_package, "ffmpeg": ffmpeg_package}
        lines += ["Şu komutla kur:", "", f"    {command} {' '.join(packages[name] for name in names)}"]
        if family == "debian" and "mpv" in names:
            lines += ["", "libmpv2 bulunamazsa (Ubuntu 22.04 ve öncesi) yerine libmpv1 kur."]
    else:
        lines.append("Dağıtımının paket yöneticisiyle mpv (libmpv) ve ffmpeg paketlerini kur.")
    lines += ["", "Sonra yeniden hum yaz."]
    return "\n".join(lines)


def check() -> str | None:
    """Her şey kuruluysa None, değilse ekrana yazılacak talimat."""
    names = missing()
    if not names:
        return None
    system = platform.system()
    if system == "Windows" and "mpv" in names:
        DATA_DIR.mkdir(parents=True, exist_ok=True)  # kullanıcı dosyayı koyabilsin
    return instructions(names, system, linux_family() if system == "Linux" else None)
