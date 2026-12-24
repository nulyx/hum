"""Açılır pencereler. Hepsi Esc ile vazgeçilince None döndürür."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, Static
from textual.widgets.option_list import Option


class Dialog(ModalScreen):
    BINDINGS = [("escape", "cancel", "Vazgeç")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceDialog(Dialog):
    """Seçeneklerden birini seçtirir; onay soruları da bunu kullanır."""

    def __init__(self, title: str, choices: Sequence[tuple[str, Any]], message: str = "") -> None:
        super().__init__()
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
        self.query_one(OptionList).highlighted = 0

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
