"""YouTube başlığından "Official Video", "4K" gibi ekleri atar, sanatçı ve şarkıyı ayırır."""

from __future__ import annotations

import re

# Tek başına ek sayılan sözler. Uzun olanlar önce denenir.
_PHRASES = [
    r"(?:the\s+)?official\s+(?:music\s+|lyrics?\s+|audio\s+|hd\s+|4k\s+)*(?:video(?:\s*clip)?|audio|clip|visuali[sz]er|lyrics?|mv|m/v)",
    r"(?:resmi|orijinal|original)\s+(?:müzik\s+|music\s+)?(?:video(?:su)?|klip|klibi|video\s*klip|ses|audio)",
    r"(?:video(?:clip)?|audio)\s+oficial",
    r"(?:music|lyrics?)\s+video(?:\s*clip)?",
    r"video\s*(?:clip|klip|klibi)",
    r"(?:with\s+|on[\s-]screen\s+)?lyrics?",
    r"(?:şarkı\s+)?sözleri(?:yle)?",
    r"visuali[sz]er",
    r"(?:full\s+|ultra\s+)?(?:u?hd|hq|[48]k)(?:\s+(?:quality|video|audio))?",
    r"(?:2160|1440|1080|720|480)p(?:\d{2})?",
    r"(?:50|60)\s*fps",
    r"high\s+quality",
    r"m/v",
    r"official",
]
# Yalnızca parantez içinde ya da "|" ile ayrılmışken ek sayılan sözler
_WEAK = [
    r"music",
    r"video",
    r"audio",
    r"clip",
    r"klip",
    r"mv",
    r"version",
    r"versiyon",
    r"upgrade",
    r"and",
    r"in",
    r"ve",
    r"\d{4}",
]

_PHRASE = re.compile(rf"(?<![\w'])(?:{'|'.join(_PHRASES)})(?![\w'])", re.IGNORECASE)
_WEAK_WORD = re.compile(rf"(?<!\w)(?:{'|'.join(_WEAK)})(?!\w)", re.IGNORECASE)
_TRAILING = re.compile(rf"[\s,/·•-]+(?:{'|'.join(_PHRASES)})[\s!.]*$", re.IGNORECASE)
_BRACKETS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|【([^【】]*)】|「([^「」]*)」")
_DASH = re.compile(r"\s+[-–—―]\s+|\s*[–—―]\s+")
_BRACKET_REST = re.compile(r"\s+(?:video|audio|clip|klip|in|with|and)$", re.IGNORECASE)
_QUOTED = re.compile(r"""^(.+?)\s+(?:"([^"]+)"|“([^”]+)”|'(.+)'|‘(.+)’)$""")
_EMPTY = re.compile(r"[\W_]*")

_TOPIC = re.compile(r"\s+-\s+topic$", re.IGNORECASE)
_VEVO = re.compile(r"\s*vevo$", re.IGNORECASE)
_CHANNEL_SUFFIX = re.compile(r"\s+(?:official(?:\s+channel)?|resmi(?:\s+kanal[ıi])?|music\s+channel)$", re.IGNORECASE)


def _only_noise(text: str) -> bool:
    """Metin yalnızca eklerden mi oluşuyor? Boş metin ek sayılmaz."""
    if not text.strip():
        return False
    rest = _PHRASE.sub(" ", text)
    if rest == text and not _WEAK_WORD.search(re.sub(r"\d{4}|\b(?:and|in|ve)\b", " ", text)):
        return False  # "(1999)" ya da "(in)" tek başına ek değildir
    return _EMPTY.fullmatch(_WEAK_WORD.sub(" ", rest)) is not None


def _clean_bracket(match: re.Match) -> str:
    inner = next(group for group in match.groups() if group is not None)
    if _only_noise(inner) or not inner.strip():
        return " "
    kept = _PHRASE.sub(" ", inner)
    if kept == inner:
        return match[0]
    # "(Official Live Video)" -> "(Live)", "[Remastered in 4K]" -> "[Remastered]"
    kept = _BRACKET_REST.sub("", " ".join(kept.split()).strip(" -,/|"))
    return f"{match[0][0]}{kept}{match[0][-1]}" if kept else " "


def _tidy(text: str) -> str:
    text = " ".join(text.split()).strip(" -–—|,/·•")
    for left, right in ('""', "“”", "''", "‘’"):
        if len(text) > 2 and text[0] == left and text[-1] == right and left not in text[1:-1]:
            text = text[1:-1].strip()
    return text


def clean_text(text: str) -> str:
    """Başlıktaki ekleri atar. Geriye bir şey kalmıyorsa özgün metni döndürür."""
    result = _BRACKETS.sub(_clean_bracket, text)
    parts = [part for part in re.split(r"\s*[|｜]\s*|\s+//\s+", result) if part.strip()]
    kept = [part for part in parts if not _only_noise(part)]
    result = " | ".join(kept)
    while True:
        shorter = _TRAILING.sub("", result)
        if shorter == result or not _tidy(shorter):
            break
        result = shorter
    return _tidy(result) or _tidy(text) or text.strip()


def clean_channel(channel: str) -> str:
    """ "Tarkan - Topic" -> "Tarkan", "TaylorSwiftVEVO" -> "Taylor Swift"."""
    name = _TOPIC.sub("", channel.strip())
    without_vevo = _VEVO.sub("", name)
    if without_vevo and without_vevo != name:
        name = re.sub(r"(?<=[a-zçğıöşü])(?=[A-ZÇĞİÖŞÜ])", " ", without_vevo)
    return _CHANNEL_SUFFIX.sub("", name).strip() or channel.strip()


def _simple(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _same(a: str, b: str) -> bool:
    return bool(_simple(a)) and _simple(a) == _simple(b)


def split_title(raw: str, channel: str = "") -> tuple[str, str]:
    """(sanatçı, şarkı) döndürür. Başlıkta sanatçı yoksa kanal adı kullanılır."""
    text = clean_text(raw)
    artist = clean_channel(channel)
    if _TOPIC.search(channel):
        return artist, text  # YouTube'un sanatçı kanallarında başlık yalnızca şarkıdır
    parts = _DASH.split(text, maxsplit=1)
    if len(parts) == 2:
        left, right = _tidy(parts[0]), _tidy(parts[1])
        if left and right:
            # "Şarkı - Sanatçı, Konuk" biçimi: kanal adı sağdakiyle aynıysa yer değiştir
            first = re.split(r"\s*[,&]\s*", right)[0]
            swapped = _same(right, artist) or _same(first, artist)
            return (right, left) if swapped else (left, right)
    left, colon, right = text.partition(": ")
    # "Kevin MacLeod: Sneaky" ve kanal "Kevin MacLeod Archive"
    if colon and right.strip() and len(_simple(left)) > 2 and _simple(artist).startswith(_simple(left)):
        return left.strip(), _tidy(right)
    quoted = _QUOTED.match(text)  # M83 'Midnight City'
    if quoted and _same(quoted[1], artist):
        return quoted[1], next(group for group in quoted.groups()[1:] if group)
    return artist, text
