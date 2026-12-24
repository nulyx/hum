# Devlog

Eklenen özellikler, en yenisi üstte.

## 2026-12-25

- README: kurulum, şarkı ekleme, kısayollar, sorun giderme.
- Ayarlar (`,`): indirme biçimi (özgün ya da MP3) ve indirme klasörü.
- Şarkı ekleme (`/`): tek kutuya YouTube linki, oynatma listesi, arama sözü ya da dosya/klasör yolu. Arama 10 sonuç gösterir, birden çok seçilebilir. Hedef liste ve klasör değiştirilebilir.
- İndirme: arka planda en fazla 3 eşzamanlı, yüzdesi tabloda. Aynı video iki kez inmez, yarım kalan indirme sonraki açılışta sürer, hatalar açıklanır ve tekrar denenebilir.
- Arayüz: solda listeler, sağda şarkılar, altta çalan şarkı ve kısayollar.
- Listeler: oluşturma, yeniden adlandırma, silme, sıralama, elle taşıma. Şarkıyı listeden çıkarmak dosyaya dokunmaz; silme ayrı ve onaylı.
- Ses düzeyi ve son açık liste hatırlanır.

## 2026-12-24

- Veritabanı: şarkılar, listeler ve ayarlar SQLite'ta. Bir şarkı birden çok listede olabilir, tek kaydı durur.
- Yerel dosyalar: ses dosyalarını bulma, etiket okuma ve yazma.
- Oynatıcı: mpv ile çalma, sarma, ses; karıştırma ve tekrar için çalma sırası.
- Başlık temizleme: "Official Video", "4K" gibi ekleri atar, sanatçı ve şarkıyı ayırır.
- mpv veya ffmpeg yoksa işletim sistemine göre kurulum talimatı.
