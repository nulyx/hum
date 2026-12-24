"""Uygulama ve ana ekran: tuşları veritabanına ve oynatıcıya bağlar."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.theme import Theme
from textual.widgets import OptionList, Static

from ..db import READY, Database, Track
from ..library import write_tags
from ..paths import display_path
from ..player import AUDIO_DEVICE_ERROR, Player
from ..playqueue import PlayQueue
from .dialogs import ChoiceDialog, FormDialog, HelpDialog
from .widgets import NowPlaying, Shortcuts, Sidebar, SongTable, format_time

THEME = Theme(
    name="hum",
    primary="#e8b26a",
    secondary="#8fb573",
    warning="#e5c07b",
    error="#e06c75",
    success="#8fb573",
    accent="#e8b26a",
    foreground="#d8d4cc",
    background="#16161a",
    surface="#1e1e24",
    panel="#34343d",
    dark=True,
)

SORTS = [("Başlık", "title"), ("Sanatçı", "artist"), ("Süre", "duration"), ("Eklenme zamanı", "added")]
MAX_FAILURES = 3  # art arda bu kadar dosya çalınamazsa dur


class MainScreen(Screen):
    BINDINGS = [
        Binding("slash", "add"),
        Binding("space", "toggle_pause"),
        Binding("n", "next"),
        Binding("p", "previous"),
        # tablo ve listeler bu tuşları kendileri kullanmasın diye öncelikli
        Binding("left", "seek(-5)", priority=True),
        Binding("right", "seek(5)", priority=True),
        Binding("shift+up", "move(-1)", priority=True),
        Binding("shift+down", "move(1)", priority=True),
        Binding("plus,equals_sign", "volume(5)"),
        Binding("minus", "volume(-5)"),
        Binding("s", "shuffle"),
        Binding("r", "repeat"),
        Binding("a", "add_to_playlist"),
        Binding("e", "edit"),
        Binding("d", "remove"),
        Binding("D", "delete"),
        Binding("o", "sort"),
        Binding("question_mark", "help"),
        Binding("q", "app.quit"),
    ]

    app: HumApp

    def __init__(self) -> None:
        super().__init__()
        self.playlist_id: int | None = None  # açık liste; None: Tüm şarkılar

    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            yield Sidebar(id="sidebar")
            with Vertical(id="main"):
                yield SongTable(id="songs")
                yield Static(id="empty")
        yield NowPlaying()
        yield Shortcuts()

    def on_mount(self) -> None:
        self.sidebar = self.query_one(Sidebar)
        self.songs = self.query_one(SongTable)
        self.sidebar.border_title = "Listeler"
        last = self.app.db.get("last_playlist")
        if last is not None and self.app.db.playlist(last):
            self.playlist_id = last
        self.songs.focus()
        self.call_after_refresh(self.reload)
        self.set_interval(0.25, self.tick)

    # --- görünüm ---

    def reload(self) -> None:
        """Listeleri ve şarkıları veritabanından yeniden çizer."""
        db = self.app.db
        playlist = None if self.playlist_id is None else db.playlist(self.playlist_id)
        if playlist is None:
            self.playlist_id = None
        tracks = db.tracks(self.playlist_id)
        total = len(tracks) if playlist is None else len(db.tracks())
        self.sidebar.show(total, db.playlists(), self.playlist_id)
        self.songs.show(tracks, self.app.playing_id, self.app.progress())

        main = self.query_one("#main")
        main.border_title = (playlist.name if playlist else "Tüm şarkılar").replace("[", r"\[")
        length = sum(track.duration or 0 for track in tracks)
        main.border_subtitle = f"{len(tracks)} şarkı · {format_time(length)}" if tracks else ""
        main.set_class(not tracks, "-empty")
        self.query_one("#empty", Static).update(
            "Bu liste boş.\n\nŞarkı eklemek için / tuşuna bas\nya da başka bir listedeki şarkıda a tuşunu kullan."
            if playlist
            else "Henüz şarkı yok.\n\nEklemek için / tuşuna bas."
        )

    def tick(self) -> None:
        app, player = self.app, self.app.player
        track = app.playing
        if track and track.duration is None and player.duration:
            app.db.set_duration(track.id, player.duration)
            app.library_changed()
            track = app.playing
        self.query_one(NowPlaying).show(
            track,
            player.paused,
            int(player.position),
            player.duration or (track.duration if track else None),
            player.volume,
            app.queue.shuffle,
            app.queue.repeat,
        )
        self.songs.update_progress(app.progress())

    # --- seçim ---

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_id in (None, Sidebar.NEW):
            return
        playlist_id = None if event.option_id == Sidebar.ALL else int(event.option_id)
        if playlist_id != self.playlist_id:
            self.open_playlist(playlist_id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_id == Sidebar.NEW:
            self.new_playlist(self.open_playlist)
        else:
            self.songs.focus()

    def open_playlist(self, playlist_id: int | None) -> None:
        self.playlist_id = playlist_id
        self.app.db.set("last_playlist", playlist_id)
        self.reload()

    def new_playlist(self, then) -> None:
        def created(playlist_id: int | None) -> None:
            if playlist_id is not None:
                then(playlist_id)

        self.app.push_screen(
            FormDialog("Yeni liste", [("Ad", "")], lambda values: self.app.db.create_playlist(values[0])), created
        )

    def current_track(self) -> Track | None:
        track_id = self.songs.track_id
        return None if track_id is None else self.app.db.track(track_id)

    def on_data_table_row_selected(self) -> None:
        track = self.current_track()
        if track is None:
            return
        if track.status == READY:
            self.app.start(track.id, self.playlist_id)

    # --- çalma ---

    def action_toggle_pause(self) -> None:
        if self.app.playing_id is None:
            self.on_data_table_row_selected()
        else:
            self.app.player.toggle_pause()

    def action_next(self) -> None:
        self.app.play_next()

    def action_previous(self) -> None:
        self.app.play_previous()

    def action_seek(self, seconds: int) -> None:
        self.app.player.seek(seconds)

    def action_volume(self, delta: int) -> None:
        self.app.player.volume += delta
        self.app.db.set("volume", self.app.player.volume)

    def action_shuffle(self) -> None:
        self.app.queue.toggle_shuffle()

    def action_repeat(self) -> None:
        self.app.queue.cycle_repeat()

    # --- şarkı ve liste işlemleri ---

    def on_sidebar(self) -> bool:
        return self.focused is self.sidebar

    def action_add_to_playlist(self) -> None:
        track = self.current_track()
        if track is None:
            return
        db = self.app.db
        inside = db.playlists_with(track.id)

        def add(playlist_id: int) -> None:
            name = db.playlist(playlist_id).name
            if db.add_to_playlist(playlist_id, track.id):
                self.app.say(f"“{track.title}” {name} listesine eklendi.")
            else:
                self.app.say(f"“{track.title}” zaten {name} listesinde.")
            self.app.library_changed()

        def chosen(choice: int | str | None) -> None:
            if choice == Sidebar.NEW:
                self.new_playlist(add)
            elif choice is not None:
                add(choice)

        choices = [(f"{p.name}  ✓" if p.id in inside else p.name, p.id) for p in db.playlists()]
        self.app.push_screen(
            ChoiceDialog("Hangi listeye eklensin?", [*choices, ("+ yeni liste", Sidebar.NEW)], track.label), chosen
        )

    def action_edit(self) -> None:
        if self.on_sidebar():
            self.rename_playlist()
            return
        track = self.current_track()
        if track is None:
            return

        def save(values: list[str]) -> bool:
            title, artist = values
            if not title:
                raise ValueError("Başlık boş olamaz.")
            self.app.db.edit_track(track.id, title, artist)
            return True

        def saved(result: bool | None) -> None:
            if not result:
                return
            self.app.library_changed()
            # pencere açıkken indirme bitmiş olabilir, güncel kaydı oku
            current = self.app.db.track(track.id)
            if current and current.path and not write_tags(Path(current.path), current.title, current.artist):
                self.app.say("Kaydedildi, ama dosyanın etiketi yazılamadı.", "warning")

        self.app.push_screen(
            FormDialog("Şarkıyı düzenle", [("Başlık", track.title), ("Sanatçı", track.artist)], save), saved
        )

    def rename_playlist(self) -> None:
        if self.playlist_id is None:
            return
        playlist = self.app.db.playlist(self.playlist_id)

        def save(values: list[str]) -> bool:
            self.app.db.rename_playlist(playlist.id, values[0])
            return True

        self.app.push_screen(FormDialog("Listeyi yeniden adlandır", [("Ad", playlist.name)], save), self._changed)

    def _changed(self, result: object) -> None:
        if result:
            self.app.library_changed()

    def action_remove(self) -> None:
        if self.on_sidebar():
            self.delete_playlist()
            return
        track = self.current_track()
        if track is None:
            return
        if self.playlist_id is None:
            self.app.say("Burası bütün kütüphane. Şarkıyı silmek için D (Shift+d) tuşunu kullan.")
            return
        self.app.db.remove_from_playlist(self.playlist_id, track.id)
        self.app.library_changed()

    def delete_playlist(self) -> None:
        if self.playlist_id is None:
            return
        playlist = self.app.db.playlist(self.playlist_id)

        def chosen(confirmed: bool | None) -> None:
            if confirmed:
                self.app.db.delete_playlist(playlist.id)
                self.open_playlist(None)

        self.app.push_screen(
            ChoiceDialog(
                f"“{playlist.name}” listesi silinsin mi?",
                [("Vazgeç", False), ("Listeyi sil", True)],
                "Şarkılar silinmez, “Tüm şarkılar” altında kalır.",
            ),
            chosen,
        )

    def action_delete(self) -> None:
        track = self.current_track()
        if track is None or self.on_sidebar():
            return
        choices = [("Vazgeç", None), ("Yalnızca kütüphaneden kaldır, dosya kalsın", "library")]
        if track.path and Path(track.path).exists():
            choices.append(("Dosyayı diskten kalıcı olarak sil", "file"))
            message = f"{track.label}\n{display_path(track.path)}"
        else:
            choices[1] = ("Kütüphaneden kaldır", "library")
            message = track.label

        def chosen(choice: str | None) -> None:
            if choice:
                self.app.delete(track.id, with_file=choice == "file")

        self.app.push_screen(ChoiceDialog("Şarkı silinsin mi?", choices, message), chosen)

    def action_sort(self) -> None:
        db = self.app.db
        choices = [(label, (key, False)) for label, key in SORTS]
        choices += [(f"{label} (tersten)", (key, True)) for label, key in SORTS]

        def chosen(choice: tuple[str, bool] | None) -> None:
            if choice is None:
                return
            if self.playlist_id is None:
                db.library_sort = choice
            else:
                db.sort_playlist(self.playlist_id, *choice)
            self.app.library_changed()

        self.app.push_screen(ChoiceDialog("Neye göre sıralansın?", choices), chosen)

    def action_move(self, delta: int) -> None:
        db = self.app.db
        if self.playlist_id is None:
            if not self.on_sidebar():
                self.app.say("Elle sıralama listelerde yapılır. Burada o ile sıralama seçebilirsin.")
            return
        if self.on_sidebar():
            moved = db.move_playlist(self.playlist_id, delta)
        else:
            moved = self.songs.track_id is not None and db.move_track(self.playlist_id, self.songs.track_id, delta)
        if moved:
            self.app.library_changed()

    def action_help(self) -> None:
        self.app.push_screen(HelpDialog())


class HumApp(App):
    TITLE = "hum"
    CSS_PATH = "hum.tcss"
    ENABLE_COMMAND_PALETTE = False

    class TrackEnded(Message):
        def __init__(self, entry: int, error: str | None) -> None:
            super().__init__()
            self.entry = entry
            self.error = error

    def __init__(self, db: Database, player_factory: Callable[..., Player] = Player) -> None:
        super().__init__()
        self.db = db
        self.queue = PlayQueue()
        self.queue_source: int | None = None  # çalınan liste; None: Tüm şarkılar
        self.playing: Track | None = None
        self._failures = 0
        self.player = player_factory(
            lambda entry, error: self.post_message(self.TrackEnded(entry, error)), volume=db.get("volume", 80)
        )
        self.register_theme(THEME)
        self.theme = "hum"
        self.main = MainScreen()

    def on_mount(self) -> None:
        self.push_screen(self.main)

    def close(self) -> None:
        """Arayüz kapandıktan sonra çağrılır."""
        self.player.close()
        self.db.close()

    def say(self, message: str, severity: str = "information") -> None:
        self.notify(message, severity=severity, markup=False)

    def action_help_quit(self) -> None:  # Ctrl+C
        self.say("Çıkmak için q tuşuna bas.")

    # --- çalma ---

    @property
    def playing_id(self) -> int | None:
        return self.playing.id if self.playing else None

    def progress(self) -> dict[int, str]:
        return {}

    def _playable(self, playlist_id: int | None) -> list[int]:
        return [track.id for track in self.db.tracks(playlist_id) if track.status == READY]

    def start(self, track_id: int, playlist_id: int | None) -> None:
        """Kullanıcı bir şarkı seçti: listesini sıraya alıp çalmaya başlar."""
        self._failures = 0
        if self._play(track_id):
            self.queue_source = playlist_id
            self.queue.start(self._playable(playlist_id), track_id)

    def _play(self, track_id: int) -> bool:
        track = self.db.track(track_id)
        if track is None or not track.path:
            return False
        if not Path(track.path).exists():
            self.say(f"“{track.title}” diskte bulunamadı: {display_path(track.path)}", "error")
            if track.youtube_id:
                self.db.set_error(track.id, "Dosya diskte bulunamadı.")
            self.library_changed()
            return False
        self.playing = track
        self.player.play(track.path)
        self.main.reload()
        return True

    def play_next(self, finished: bool = False) -> None:
        for _ in range(len(self.queue) + 1):
            track_id = self.queue.next(finished)
            if track_id is None:
                break
            if self._play(track_id):
                return
        if finished:
            self.stop()

    def play_previous(self) -> None:
        for _ in range(len(self.queue) + 1):
            track_id = self.queue.previous()
            if track_id is None or self._play(track_id):
                return

    def stop(self) -> None:
        self.playing = None
        self.player.stop()
        self.main.reload()

    def on_hum_app_track_ended(self, event: TrackEnded) -> None:
        if event.entry != self.player.entry:
            return  # bu arada başka şarkıya geçildi
        if event.error is None:
            self._failures = 0
            self.play_next(finished=True)
            return
        self._failures += 1
        self.say(f"{self.playing.label}: {event.error}", "error")
        if event.error == AUDIO_DEVICE_ERROR or self._failures >= MAX_FAILURES:
            self.stop()
        else:
            self.play_next(finished=self.queue.repeat != "one")

    # --- kütüphane ---

    def library_changed(self) -> None:
        """Şarkılar ya da listeler değişti: çalma sırasını ve ekranı günceller."""
        if self.playing:
            self.playing = self.db.track(self.playing.id) or self.playing
            if self.queue_source is None or self.db.playlist(self.queue_source):
                self.queue.sync(self._playable(self.queue_source))
        self.main.reload()

    def delete(self, track_id: int, with_file: bool) -> None:
        track = self.db.track(track_id)
        if track is None:
            return
        if track_id == self.playing_id:
            self.stop()  # Windows açık dosyayı sildirmez
        if with_file and track.path:
            try:
                Path(track.path).unlink(missing_ok=True)
            except OSError as error:
                self.say(f"Dosya silinemedi: {error.strerror}", "error")
                return
        self.db.delete_track(track_id)
        self.library_changed()
