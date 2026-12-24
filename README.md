# hum

Terminalde çalışan müzik çalar. YouTube'dan arayıp indirir, bilgisayarındaki dosyaları çalar, listeler tutar.

Kullanmak için terminale yalnızca `hum` yaz. Arama, indirme, liste yönetimi ve ayarlar dahil her şey uygulamanın içinde.

## Kurulum

Python 3.11 veya üstü, mpv ve ffmpeg gerekir.

**1. mpv ve ffmpeg**

| Sistem | Komut |
| --- | --- |
| Arch | `sudo pacman -S mpv ffmpeg` |
| Debian, Ubuntu | `sudo apt install libmpv2 ffmpeg` |
| Fedora | `sudo dnf install mpv-libs ffmpeg-free` |
| macOS | `brew install mpv ffmpeg` |
| Windows | `winget install Gyan.FFmpeg`, mpv için aşağıya bak |

Windows'ta mpv kitaplığı elle eklenir: [mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake/releases) sayfasından `mpv-dev-x86_64-….7z` dosyasını indir, içindeki `libmpv-2.dll` dosyasını `%LOCALAPPDATA%\hum` klasörüne koy.

Eksik bir şey varsa `hum` açılırken ne kurman gerektiğini söyler.

**2. hum**

```sh
pipx install git+https://github.com/nulyx/hum.git
```

Depoyu indirdiysen klasörün içinde `pipx install .` da olur.

## Şarkı ekleme

`/` tuşu tek bir kutu açar. Ne yazdığına göre davranır:

| Yazdığın | Olan |
| --- | --- |
| YouTube video linki | İndirme hemen başlar |
| YouTube oynatma listesi linki | Kaç şarkı ineceğini gösterir, onay ister |
| Düz yazı | YouTube'da arar, ilk 10 sonucu gösterir. Boşluk ile seç, Enter ile indir |
| Dosya veya klasör yolu | Bilgisayarındaki ses dosyalarını ekler. Dosyayı terminale sürükleyebilirsin |

Şarkılar açık olan listeye eklenir. Başka bir liste veya klasör için pencere açıkken `Ctrl+T` tuşuna bas.

Bir oynatma listesinin içinden kopyalanan video linki (`watch?v=…&list=…`) tek şarkı sayılır. Listenin tamamı için `playlist?list=…` linkini kullan.

## Kısayollar

| Tuş | İş |
| --- | --- |
| `/` | şarkı ekle |
| `Enter` | çal |
| `Boşluk` | duraklat, devam et |
| `n` `p` | sonraki, önceki |
| `←` `→` | 5 saniye sar |
| `+` `-` | ses |
| `s` | karıştır |
| `r` | tekrar: kapalı, tümü, tek şarkı |
| `a` | listeye ekle |
| `e` | başlığı ve sanatçıyı düzenle |
| `d` | listeden çıkar, dosya kalır |
| `D` | kütüphaneden veya diskten sil, onay ister |
| `t` | başarısız indirmeyi tekrar dene |
| `o` | sırala |
| `Shift+↑` `Shift+↓` | listede taşı |
| `Tab` | listeler ve şarkılar arasında geç |
| `,` | ayarlar: indirme biçimi (özgün veya MP3) ve klasörü |
| `?` | yardım |
| `q` | çıkış |

Soldaki listelerdeyken `e` listeyi yeniden adlandırır, `d` listeyi siler (şarkılar kalır), `Shift+↑` `Shift+↓` listenin yerini değiştirir.

## Bilmekte fayda var

- Bir şarkı birden çok listede olabilir, diskte tek kopyası durur.
- İndirilenler müzik klasöründeki `hum` klasörüne gider. Bilgisayarından eklediğin dosyalar kopyalanmaz, bulundukları yerden çalınır.
- `e` ile yaptığın düzenleme dosyanın etiketlerine de yazılır.
- İndirme sürerken çıkarsan bir sonraki açılışta kaldığı yerden devam eder.

## Sorun giderme

**İndirmeler birden hata vermeye başladı.** YouTube sık değişir, çoğu zaman yt-dlp'yi güncellemek yeter:

```sh
pipx runpip hum install -U "yt-dlp[default,deno]"
```

**hum'u güncellemek:** `pipx upgrade hum`

## Geliştirme

```sh
python -m venv .venv
.venv/bin/pip install -e . --group dev
.venv/bin/pytest
```

| Modül | Görev |
| --- | --- |
| `db.py` | SQLite: şarkılar, listeler, ayarlar |
| `player.py`, `playqueue.py` | mpv ile çalma, çalma sırası |
| `downloader.py`, `youtube.py` | indirme kuyruğu, yt-dlp |
| `links.py`, `titles.py` | girişi tanıma, başlık temizleme |
| `library.py` | yerel dosyalar ve etiketler |
| `ui/` | Textual arayüzü |

Linux'ta Python 3.11 ve 3.14 ile denendi. macOS ve Windows desteği yazıldı ama bu sistemlerde henüz denenmedi.
