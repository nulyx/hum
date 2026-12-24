"""Açılır pencereler. Hepsi Esc ile vazgeçilince None döndürür."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from .. import library, youtube
from ..links import Kind, parse
from ..paths import display_path
from ..youtube import Video
from .widgets import Sidebar, fit, format_time

if TYPE_CHECKING:
    from .app import HumApp


class Dialog(ModalScreen):
    BINDINGS = [("escape", "cancel", "Vazgeç")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceDialog(Dialog):
    """Seçeneklerden birini seçtirir; onay soruları da bunu kullanır."""

    def __init__(self, title: str, choices: Sequence[tuple[str, Any]], message: str = "", start: int = 0) -> None:
        super().__init__()
        self._start = start
        self._title = title
        self._message = message
        self._choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="title", markup=False)
            if self._message:
                yield Static(self._message, classes="message", markup=False)
            yield OptionList(*(Option(Text(label)) for label, _ in self._choices))
            yield Label("Enter seç · Esc vazgeç", classes="hint")

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = self._start

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self._choices[event.option_index][1])


class FormDialog(Dialog):
    """Bir ya da daha çok metin kutusu; değerlerin listesini döndürür.

    save değerleri kaydeder; ValueError fırlatırsa mesajı gösterilir ve pencere açık kalır.
    """

    def __init__(self, title: str, fields: Sequence[tuple[str, str]], save: Callable[[list[str]], Any]) -> None:
        super().__init__()
        self._title = title
        self._fields = fields
        self._save = save

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="title", markup=False)
            for label, value in self._fields:
                yield Label(label, classes="field")
                yield Input(value)
            yield Label("", classes="problem", markup=False)
            hint = "Enter kaydet · Esc vazgeç"
            yield Label(f"Tab alan değiştir · {hint}" if len(self._fields) > 1 else hint, classes="hint")

    def on_input_submitted(self) -> None:
        try:
            result = self._save([field.value.strip() for field in self.query(Input)])
        except ValueError as error:
            self.query_one(".problem", Label).update(str(error))
        else:
            self.dismiss(result)


HELP = [
    ("Şarkı", [
        ("/", "şarkı ekle: link, arama, dosya ya da klasör"),
        ("Enter", "çal (hatalı indirmede: tekrar dene)"),
        ("a", "başka bir listeye ekle"),
        ("e", "başlığı ve sanatçıyı düzenle"),
        ("d", "bu listeden çıkar (dosya kalır)"),
        ("D", "kütüphaneden ya da diskten sil"),
        ("t", "başarısız indirmeyi tekrar dene"),
        ("o", "sırala"),
        ("Shift+↑ ↓", "listede yukarı/aşağı taşı"),
    ]),
    ("Çalma", [
        ("Boşluk", "duraklat / devam"),
        ("n  p", "sonraki / önceki"),
        ("← →", "5 saniye sar"),
        ("+ -", "ses"),
        ("s", "karıştır"),
        ("r", "tekrar: kapalı, tümü, tek şarkı"),
    ]),
    ("Listeler (soldaki bölüm)", [
        ("Tab", "listeler ve şarkılar arasında geç"),
        ("e", "yeniden adlandır"),
        ("d", "listeyi sil (şarkılar kalır)"),
        ("Shift+↑ ↓", "listenin yerini değiştir"),
    ]),
    ("Genel", [
        (",", "ayarlar"),
        ("?", "bu yardım"),
        ("q", "çıkış"),
    ]),
]  # fmt: skip


@dataclass(frozen=True)
class Target:
    """Eklenen şarkıların gideceği yer."""

    playlist_id: int | None  # None: yalnızca kütüphane
    folder: Path


class ResultList(SelectionList[Video]):
    BINDINGS = [Binding("enter", "submit"), Binding("slash", "new_search")]

    class Submitted(Message):
        def __init__(self, videos: list[Video]) -> None:
            super().__init__()
            self.videos = videos

    def action_submit(self) -> None:
        videos = self.selected
        if not videos and self.highlighted is not None:
            option = self.get_option_at_index(self.highlighted)
            videos = [] if option.disabled else [option.value]
        if videos:
            self.post_message(self.Submitted(videos))

    def action_new_search(self) -> None:
        self.screen.query_one(Input).focus()


class AddDialog(Dialog):
    """ "/" penceresi: link, arama sözü ya da dosya yolu alan tek kutu."""

    BINDINGS = [Binding("ctrl+t", "change_target", priority=True)]
    RESULT_HINT = "Boşluk seç · Enter indir · / yeni arama · Ctrl+T hedef · Esc kapat"
    INPUT_HINT = "Enter ara ya da ekle · Ctrl+T hedefi değiştir · Esc kapat"

    app: HumApp

    class Finished(Message):
        """Arka plandaki iş bitti."""

        def __init__(self, job: int, then: Callable[[Any], None], result: Any, error: Exception | None) -> None:
            super().__init__()
            self.job, self.then, self.result, self.error = job, then, result, error

    def __init__(self, target: Target) -> None:
        super().__init__()
        self.target = target
        self._job = 0

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label("Şarkı ekle", classes="title")
            yield Input(placeholder="YouTube linki, şarkı adı ya da dosya/klasör yolu")
            yield Label("", id="target", markup=False)
            yield Label("", id="status", markup=False)
            yield ResultList()
            yield Label(self.INPUT_HINT, id="hint", classes="hint")

    def on_mount(self) -> None:
        self.query_one(ResultList).display = False
        self._show_target()

    # --- arka plan işleri ---

    def _background(self, status: str, work: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """work'ü ayrı iş parçacığında çalıştırır; bu arada yeni bir iş başlarsa sonucu atılır.

        İş parçacığı "daemon": arama sürerken çıkılırsa uygulama onu beklemez.
        """
        self._job += 1
        job = self._job
        self._say(status)

        def run() -> None:
            result, error = None, None
            try:
                result = work()
            except Exception as caught:
                error = caught
            with contextlib.suppress(RuntimeError):  # uygulama bu arada kapandı
                self.post_message(self.Finished(job, then, result, error))

        threading.Thread(target=run, daemon=True).start()

    def on_add_dialog_finished(self, event: Finished) -> None:
        if event.job != self._job:
            return
        self._say("")
        if event.error is not None:
            self._say(youtube.explain(event.error), error=True)
        else:
            event.then(event.result)

    def _say(self, message: str, error: bool = False) -> None:
        status = self.query_one("#status", Label)
        status.update(message)
        status.set_class(error, "problem")

    # --- hedef ---

    def _show_target(self) -> None:
        playlist_id = self.target.playlist_id
        name = "Tüm şarkılar" if playlist_id is None else self.app.db.playlist(playlist_id).name
        self.query_one("#target", Label).update(f"Hedef: {name}  ·  Klasör: {display_path(self.target.folder)}")

    def action_change_target(self) -> None:
        def set_target(playlist_id: int | None, folder: Path) -> None:
            self.target = Target(playlist_id, folder)
            self._show_target()

        def chosen(choice: tuple[str, int | None] | None) -> None:
            if choice is None:
                return
            kind, playlist_id = choice
            if kind == "list":
                set_target(playlist_id, self.target.folder)
            elif kind == Sidebar.NEW:
                self.app.push_screen(
                    FormDialog("Yeni liste", [("Ad", "")], lambda values: self.app.db.create_playlist(values[0])),
                    created,
                )
            else:
                self.app.push_screen(
                    FormDialog("İndirme klasörü", [("Klasör", str(self.target.folder))], valid_folder),
                    lambda folder: folder and set_target(self.target.playlist_id, folder),
                )

        def created(playlist_id: int | None) -> None:
            if playlist_id is not None:
                self.app.library_changed()
                set_target(playlist_id, self.target.folder)

        choices: list[tuple[str, Any]] = [("Tüm şarkılar (listeye ekleme)", ("list", None))]
        choices += [(p.name, ("list", p.id)) for p in self.app.db.playlists()]
        choices += [("+ yeni liste", (Sidebar.NEW, None)), ("Klasörü değiştir…", ("folder", None))]
        self.app.push_screen(ChoiceDialog("Nereye eklensin?", choices), chosen)

    # --- giriş ---

    def on_input_submitted(self, event: Input.Submitted) -> None:
        query = parse(event.value)
        self._job += 1  # süren aramanın sonucu artık istenmiyor
        self._say("")
        self._hide_results()
        if query.kind is Kind.VIDEO:
            self._download([Video(query.value)])
        elif query.kind is Kind.PLAYLIST:
            self._background(
                "Oynatma listesi okunuyor…", lambda: youtube.fetch_playlist(query.value), self._confirm_playlist
            )
        elif query.kind is Kind.PATH:
            self._add_path(Path(query.value).expanduser())
        elif query.kind is Kind.SEARCH:
            self._background("Aranıyor…", lambda: youtube.search(query.value), self._show_results)
        elif query.kind is Kind.UNSUPPORTED:
            self._say(query.value, error=True)

    def _download(self, videos: list[Video]) -> None:
        self.app.download(videos, self.target)
        self.dismiss(None)

    def _confirm_playlist(self, result: tuple[str, list[Video]]) -> None:
        title, videos = result
        if not videos:
            self._say("Bu oynatma listesinde indirilebilir şarkı yok.", error=True)
            return
        known = len(self.app.db.known_youtube_ids(video.id for video in videos))
        new = len(videos) - known
        message = f"Listede {len(videos)} şarkı var"
        message += f", {known} tanesi zaten kütüphanende." if known else "."
        self.app.push_screen(
            ChoiceDialog(
                f"“{title}”: {new} şarkı inecek" if new else f"“{title}”: yeni şarkı yok",
                [(f"{new} şarkıyı indir" if new else "Hedef listeye ekle", True), ("Vazgeç", False)],
                message,
            ),
            lambda confirmed: confirmed and self._download(videos),
        )

    # --- arama sonuçları ---

    def _hide_results(self) -> None:
        self.query_one(ResultList).display = False
        self.query_one("#hint", Label).update(self.INPUT_HINT)

    def _show_results(self, videos: list[Video]) -> None:
        if not videos:
            self._say("Sonuç bulunamadı.")
            return
        results = self.query_one(ResultList)
        results.clear_options()
        known = self.app.db.known_youtube_ids(video.id for video in videos)
        # pencere kenarları, seçim kutusu ve sütun araları düşülür
        width = self.query_one(".dialog").content_size.width - 6 - 2 - 2 - 8 - 2
        title_width = width * 3 // 5
        for video in videos:
            length = "canlı" if video.live else format_time(video.duration)
            row = Content.assemble(
                fit(video.title, title_width),
                "  ",
                (fit(video.channel, width - title_width), "dim"),
                f"  {length:>8}",
                " ✓" if video.id in known else "  ",
            )
            results.add_option(Selection(row, video, disabled=video.live))
        results.display = True
        results.highlighted = 0
        results.focus()
        if known:
            self._say("✓ zaten kütüphanende")
        self.query_one("#hint", Label).update(self.RESULT_HINT)

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        count = len(event.selection_list.selected)
        self.query_one("#hint", Label).update(f"{count} seçili · {self.RESULT_HINT}" if count else self.RESULT_HINT)

    def on_result_list_submitted(self, event: ResultList.Submitted) -> None:
        self._download(event.videos)

    # --- yerel dosyalar ---

    def _add_path(self, path: Path) -> None:
        if not path.exists():
            self._say(f"Bulunamadı: {display_path(path)}", error=True)
            return

        def found(files: list[Path]) -> None:
            if not files:
                self._say("Burada desteklenen bir ses dosyası yok.", error=True)
            elif path.is_file():
                add(True)
            else:
                self.app.push_screen(
                    ChoiceDialog(
                        f"{len(files)} ses dosyası eklensin mi?",
                        [("Ekle", True), ("Vazgeç", False)],
                        f"{display_path(path)}\nDosyalar kopyalanmaz, bulundukları yerden çalınır.",
                    ),
                    add,
                )

        def add(confirmed: bool | None) -> None:
            if confirmed:
                self._background(
                    "Ekleniyor…",
                    lambda: library.import_files(self.app.db, library.find_audio(path), self.target.playlist_id),
                    added,
                )

        def added(counts: tuple[int, int]) -> None:
            new, existing = counts
            parts = [
                f"{new} dosya eklendi" if new else "",
                f"{existing} dosya zaten kütüphanendeydi" if existing else "",
            ]
            self.app.say(", ".join(part for part in parts if part) + ".")
            self.app.library_changed()
            self.dismiss(None)

        self._background("Dosyalar taranıyor…", lambda: library.find_audio(path), found)


def valid_folder(values: list[str]) -> Path:
    if not values[0]:
        raise ValueError("Klasör boş olamaz.")
    folder = Path(values[0]).expanduser()
    if not folder.is_absolute():
        raise ValueError("Tam yol yaz, örneğin ~/Müzik.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ValueError(f"Bu klasör kullanılamıyor: {error.strerror}") from None
    return folder


class HelpDialog(Dialog):
    BINDINGS = [("question_mark,q", "cancel", "Kapat")]

    def compose(self) -> ComposeResult:
        text = Text()
        for index, (section, keys) in enumerate(HELP):
            text.append("\n" if index else "").append(f"{section}\n", style="bold #e8b26a")
            for key, description in keys:
                text.append(f"  {key:<11}").append(f"{description}\n")
        text.rstrip()
        with VerticalScroll(classes="dialog"):
            yield Static(text)
