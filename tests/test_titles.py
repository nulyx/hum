import pytest

from hum.titles import clean_channel, clean_text, split_title


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Kuzu Kuzu (Official Video)", "Kuzu Kuzu"),
        ("Kuzu Kuzu [Official Music Video] [4K]", "Kuzu Kuzu"),
        ("Hello | Official Music Video", "Hello"),
        ("Hello // HQ", "Hello"),
        ("Without Me (Official Music Video) [HD] 1080p 60fps", "Without Me"),
        ("Senden Daha Güzel (Lyrics)", "Senden Daha Güzel"),
        ("Senden Daha Güzel Şarkı Sözleri", "Senden Daha Güzel"),
        ("Öyle Kolaysa (Resmi Video)", "Öyle Kolaysa"),
        ("Title (Lyric Video) ft. Other", "Title ft. Other"),
        ("Thunderstruck (Official 4K Video)", "Thunderstruck"),
        # only the noise is removed from a bracket that is partly noise
        ("Yellow (Official Live Video)", "Yellow (Live)"),
        ("Take On Me [Remastered in 4K]", "Take On Me [Remastered]"),
    ],
)
def test_noise_is_removed(raw, expected):
    assert clean_text(raw) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Yellow (Live in Buenos Aires)",
        "Get Lucky (feat. Pharrell Williams)",
        "Video Killed The Radio Star",
        "Dönence (1981)",
        "1999",
        "99 Problems",
        "Blue (Da Ba Dee)",
        "One More Time (Remix)",
        "Music",
        "Official Video",  # kept as is when nothing else would be left
        "(I Can't Get No) Satisfaction",
    ],
)
def test_real_titles_are_untouched(title):
    assert clean_text(title) == title


@pytest.mark.parametrize(
    ("channel", "expected"),
    [
        ("Daft Punk - Topic", "Daft Punk"),
        ("TaylorSwiftVEVO", "Taylor Swift"),
        ("ABBAVEVO", "ABBA"),
        ("Queen Official", "Queen"),
        ("Netd Müzik", "Netd Müzik"),
        ("", ""),
    ],
)
def test_channel_names(channel, expected):
    assert clean_channel(channel) == expected


@pytest.mark.parametrize(
    ("raw", "channel", "expected"),
    [
        ("Tarkan - Kuzu Kuzu (Official Video)", "netd müzik", ("Tarkan", "Kuzu Kuzu")),
        (
            "Queen – Bohemian Rhapsody (Official Video Remastered)",
            "Queen Official",
            ("Queen", "Bohemian Rhapsody (Remastered)"),
        ),
        ("a-ha - Take On Me", "a-ha", ("a-ha", "Take On Me")),
        ("Blank Space", "TaylorSwiftVEVO", ("Taylor Swift", "Blank Space")),
        ("Never Gonna Give You Up - Rick Astley", "Rick Astley", ("Rick Astley", "Never Gonna Give You Up")),
        ("BELLAKEO (Video Oficial) - Peso Pluma, Anitta", "Peso Pluma", ("Peso Pluma, Anitta", "BELLAKEO")),
        ("Kevin MacLeod: Monkeys Spinning Monkeys", "Kevin MacLeod", ("Kevin MacLeod", "Monkeys Spinning Monkeys")),
        ("Kevin MacLeod: Sneaky", "Kevin MacLeod Archive", ("Kevin MacLeod", "Sneaky")),
        ("M83 'Midnight City' Official video", "M83", ("M83", "Midnight City")),
        ("Harder - Better", "Daft Punk - Topic", ("Daft Punk", "Harder - Better")),
        ("Part 2: The Return", "Some Channel", ("Some Channel", "Part 2: The Return")),
        ("Title", "", ("", "Title")),
    ],
)
def test_split(raw, channel, expected):
    assert split_title(raw, channel) == expected
