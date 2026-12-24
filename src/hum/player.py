"""mpv üzerinden ses çalma. Arayüzü ve veritabanını bilmez."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path

from .paths import DATA_DIR

_AO_INIT_FAILED = -14  # MPV_ERROR_AO_INIT_FAILED
AUDIO_DEVICE_ERROR = "Ses aygıtı açılamadı."


def load_mpv():
    """python-mpv'yi yükler; libmpv bulunamazsa OSError fırlatır."""
    if sys.platform == "darwin":
        # Homebrew klasörleri, Homebrew dışı Python'ların arama yolunda değil
        known = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "/usr/local/lib:/usr/lib")
        if "/opt/homebrew/lib" not in known:
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = f"/opt/homebrew/lib:{known}"
    elif os.name == "nt" and str(DATA_DIR) not in os.environ["PATH"]:
        # kullanıcı libmpv-2.dll dosyasını buraya koyabilir
        os.environ["PATH"] = f"{DATA_DIR}{os.pathsep}{os.environ['PATH']}"
    import mpv

    return mpv


class Player:
    """on_end(entry, error), şarkı kendiliğinden bitince mpv'nin iş parçacığında çağrılır.

    entry, play()'in döndürdüğü numaradır; geç gelen eski bir "bitti" haberini
    ayırt etmeye yarar. error, sorunsuz bitişte None'dır.
    """

    def __init__(self, on_end: Callable[[int, str | None], None], volume: int = 80, **options) -> None:
        mpv = load_mpv()
        self._on_end = on_end
        self.position = 0.0
        self.duration: float | None = None
        self.paused = False
        self.entry: int | None = None  # yüklü dosya, yoksa None
        self._volume = volume
        self._mpv = mpv.MPV(
            vid="no", ytdl=False, volume=volume, volume_max=100, audio_client_name="hum", **options
        )
        self._mpv.observe_property("time-pos", self._position_changed)
        self._mpv.observe_property("duration", self._duration_changed)
        end_file = mpv.MpvEventEndFile

        @self._mpv.event_callback("end-file")
        def ended(event) -> None:
            data = event.data
            if data.reason == end_file.EOF:
                self._on_end(data.playlist_entry_id, None)
            elif data.reason == end_file.ERROR:
                if data.error == _AO_INIT_FAILED:
                    message = AUDIO_DEVICE_ERROR
                else:
                    message = "Dosya çalınamadı (bozuk ya da desteklenmeyen biçim)."
                self._on_end(data.playlist_entry_id, message)

    def _position_changed(self, _name: str, value: float | None) -> None:
        self.position = value or 0.0

    def _duration_changed(self, _name: str, value: float | None) -> None:
        self.duration = value

    def play(self, path: Path | str) -> int:
        self.position = 0.0
        self.duration = None
        self.resume()
        result = self._mpv.command("loadfile", str(path) if os.name == "nt" else os.fsencode(path), "replace")
        self.entry = result["playlist_entry_id"]
        return self.entry

    def stop(self) -> None:
        self.entry = None
        self._mpv.command("stop")
        self.position = 0.0
        self.duration = None

    def resume(self) -> None:
        self.paused = False
        self._mpv.pause = False

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self._mpv.pause = self.paused

    def seek(self, seconds: float) -> None:
        if self.entry is None:
            return
        try:
            self._mpv.command("seek", seconds, "relative")
        except SystemError:
            pass  # dosya henüz açılıyor

    @property
    def volume(self) -> int:
        return self._volume

    @volume.setter
    def volume(self, value: int) -> None:
        self._volume = max(0, min(100, value))
        self._mpv.volume = self._volume

    def close(self) -> None:
        self._mpv.terminate()
