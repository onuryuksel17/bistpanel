# KAP olay tablosu (taslak, v1)

`data/events.csv` yalnız şablondur; sıfır doğrulanmış gerçek olay içerir.
Dosya kullanıcı adına herhangi bir veri indirmez. KAP'ta görülebilirlik,
yeniden kullanım ya da dağıtım izni anlamına gelmez.
[KAP/MKK kullanım koşullarını](https://www.kap.org.tr/tr/icerik/Diger/telif-hakki-ve-cekince-ihbari)
ve geçerli izinleri doğrulamadan gerçek olay satırı eklemeyin.

| Alan | Sözleşme |
| --- | --- |
| `code` | Olay gününde işlem gören, doğrulanmış pay sınıfının BIST kodu |
| `security_id` | Varsa ayrı doğrulanmış değişmez kıymet kimliği; koddan türetilmez |
| `kind` | `dividend`, `rights` veya `bonus` |
| `ex_date` | Kesinleşen hak kullanım tarihi; YYYY-MM-DD, ödeme veya tescil tarihi değil |
| `cash_per_prior_share` | Yalnız `dividend`: önceki bir işlem payına düşen pozitif brüt nakit (TL) |
| `ratio` | Yalnız sermaye olayları: bir önceki paya düşen yeni pay; %50 için 0.5 |
| `subscription_price` | `rights` için pozitif TL/yeni pay, `bonus` için `0`, temettüde boş |
| `kap_id`, `source_url` | Pozitif bildirim numarası ve tam karşılığı: `https://www.kap.org.tr/tr/Bildirim/{kap_id}` |
| `status` | Yalnız elle ve bağımsız doğrulanmış `ok`; belirsiz/revize satır dışarıda kalır |

Yerel ayrıştırıcıda `is_correction_flag` ve `correction_reason` dahil beş inceleme alanı
ayrıca saklanır; **bu on sütunlu CSV'ye girmez**. Yapısal denetim ek sütunu ve
`ok` dışındaki her durumu reddeder. Düzeltilmiş satırdan alanları silmek veya
durumu elle `ok` yazmak bağımsız doğrulama değildir.

UTF-8 CSV. Ondalık ayıracı noktadır; uygulanmayan alan boş bırakılır.
Aynı kod veya kıymet, gün ve tür için birden fazla satır çakışmadır.
Aynı gün ayrı türler kabul edilir, ancak aynı kod için iki farklı dolu kıymet
kimliği çakışmadır. Sayı veya kaynak doğrulaması yapılmış sayılmaz.
Düzeltme ve tekrar bildirimlerinde geçerli tek kayıt belirlenmelidir; CI eski kaydın
hangisi olduğunu tespit etmez. Sermaye olayında motorun tescil dönemi ve doğrulanmış
önceki/sonraki hisse adedi bu CSV'den çıkarılamaz; ayrı kanıt zorunludur.

```sh
python scripts/validate_kap_events.py data/events.csv
```

CI yalnız biçim, değer şekli, tekrar ve bağlantı yapısını kontrol eder.
Kaynağı ağdan açmaz. İşlem gören pay grubu, hak tarihi, TL/nominal birimi ve
sayılar bağımsız insan kontrolünden geçmeden hiçbir getiri hesabına alınmamalıdır.
