# bistpanel

> **⚠️ `0.4.0` ya da `0.3.0` mı kullanıyorsunuz? `0.5.0`'a geçin.** Eski sürümler 2016 sonrası standart iç içe KAP toplu HTML bildirimlerini okuyamaz, birim olarak bin TL yerine "TL" beyan edilmiş bazı dosyalarda ~1.000 kat küçük rakam verebilir, ana ortaklık kârını dönem kârı dağılımı yerine diğer kapsamlı gelirden (OCI) alabilir, `quarterly_panel`'de farklı bildirimlerin hücrelerini veya karşılaştırma kanıtı olmayan Q/TTM hesaplarını karıştırabilir ve Aralık 2015 öncesi Excel bültenlerinde yalnız 2. seans değerlerini gün değeri olarak verebilir. Geçtikten sonra özgün dosyaları yeniden ayrıştırın; eski Parquet çıktılarını açmak kaybolan kanıtı geri getirmez. **`0.3.0` güvenli bir geri dönüş değildir.** Neyin değiştiği ve ne yapmanız gerektiği [geçiş notlarında](https://github.com/onuryuksel17/bistpanel/blob/main/docs/upgrade-0.5.md). PyPI'da yalnız sürüm adayı varken kurulum: `pip install -U "bistpanel[parquet]>=0.5.0rc1"`.

🤝 **Yeni katkıcılara açık:** [başlangıç görevleri (good first issue)](https://github.com/onuryuksel17/bistpanel/labels/good%20first%20issue)

**Kamuya açık kaynaklardan tarihsel Borsa İstanbul pay paneli oluşturmaya yarayan araçlar.**

Yalnızca bugün işlem gören payları kullanmak, geçmiş getirileri yanlı gösterebilir. `bistpanel` tarihsel kayıtları okur; panelinize kodu değişen veya kottan çıkan payları da ekleyebilirsiniz. Kapsam, sağladığınız veya indirdiğiniz dosyalarla sınırlıdır:

| Kaynak | `bistpanel` size ne sağlar? |
|---|---|
| **Borsa İstanbul günlük bültenleri** (2008 →) | Kullanılan bültenlerdeki pay kayıtları için ham günlük OHLC (açılış, en yüksek, en düşük, kapanış), ağırlıklı ortalama fiyat (VWAP), işlem hacmi (TL) ve işlem miktarı |
| **KAP finansal tabloları** (2009 →) | Bilanço, gelir tablosu ve nakit akış tablosunun desteklenen kalemleri: eski `.xls`, güncel HTML ve PDF/taranmış bildirimler |

Ayrıştırılan (parse edilen) verilerin üzerine şunları inşa eder:

- **Çeyreklik panel:** Son 12 aylık akışları ve gerçek veya tahmini yayın tarihlerini içerir. Geçmiş tarihli sorgularda paneli oluşturmadan önce doğrulanmış yayın saatleriyle `filings_as_of` kullanın.
- **Tahmini toplam getiri serileri:** Gerekli girdiler varsa kottan çıkan paylar için de hesaplanabilir. Mümkünse sermaye olaylarının bağımsız biçimde doğrulanmış koşullarını kullanın.

> English: For the English documentation, see [README.md](README.md).

Kodlar, Borsa İstanbul üzerine yayımlanan *Quality Minus Junk* (Asness, Frazzini & Pedersen, 2019) makalesinin replikasyon çalışmasından gelmektedir. İlgili çalışma için [qmj-bist](https://github.com/onuryuksel17/qmj-bist) deposuna bakabilirsiniz.

## Kurulum

```bash
pip install "bistpanel[parquet]"
```

PDF/OCR modülü için ayrıca `poppler` (`pdftotext`, `pdftoppm`) ve Türkçe dil paketine sahip `tesseract` kurulu olmalıdır.

## Hızlı Başlangıç

```python
import pandas as pd
from bistpanel import bulletin, panel, actions
from bistpanel.kap import archive, items

# 1) Günlük bültenler. İndirici sunucuları yormayacak şekilde tasarlanmıştır ve kaldığı yerden devam edebilir; lütfen bekleme sürelerini koruyun.
bulletin.download("2012-01-01", "2012-12-31", "data/thb")
prices, errors = bulletin.parse_dir("data/thb", equities_only=True)

# 2) KAP bildirimleri: kap.org.tr adresinden toplu indirdiğiniz zip dosyalarını tek bir klasöre koyun
legacy_lines, _ = archive.parse_folder("data/kap", kind="legacy")   # MT_<CODE>.xls, ~2009-2016Q1
html_lines, _ = archive.parse_folder("data/kap", kind="html")       # <CODES>_<id>_<YYYY>_<Q>.xls, 2016Q2+
fin = pd.concat([items.from_legacy(legacy_lines), items.from_html(html_lines)])

# 3) TTM rakamları ve yayınlanma tarihlerini içeren çeyreklik panel
q = panel.quarterly_panel(fin)

# 4) Toplam getiri serisi. Pozitif temettü nakdi varsa doğrulanmış hak kullanım tarihleri gerekir, yoksa hata verir.
#    Bir çeyrekte ödenmiş sermayesi farklı birden çok bildirim varsa o dönemin getirisi boş kalır: yalnız birini verin.
p = prices[prices.code == "TRKCM.E"][["date", "close"]]
divs = [actions.DividendEvent("2012-05-30", 0.25, "KAP bildirim no")]  # doğruladığınız takvim (örnek değerler)
daily, events = actions.adjust_firm(p, fin[fin.code == "TRKCM"], "TRKCM", dividends=divs)
# ya da eski tahmin için unverified_dividends="infer" (uyarı verir; doğrulama değildir)
monthly = actions.monthly(daily)
```

Aynı adımlar komut satırından (CLI) da çalıştırılabilir:

```bash
# 2 Mart 2012 her zaman başarısız sayılır (çıkış kodu 1); diğer günler kaydedilir. Bkz. Bilinen sınırlamalar.
bistpanel bulletin-download --start 2012-01-01 --end 2012-12-31 --dest data/thb
bistpanel bulletin-parse data/thb -o prices.parquet --equities-only
bistpanel kap-parse data/kap --kind legacy -o legacy_lines.parquet --workers 4
bistpanel kap-items legacy_lines.parquet --kind legacy -o legacy_items.parquet
bistpanel panel legacy_items.parquet html_items.parquet -o panel.parquet
```

## ASELSAN ikinci çeyrekte ne kadar hasılat açıkladı?

2025 ilk yarı hasılatından ilk çeyreği doğrudan çıkarmak, iki farklı tarihin satın alma gücünü karıştırıyor.
Sonuç, şirketin [açıkladığı 29,55 milyar TL’yi](https://cdn.aselsan.com/aselsanweb-prod/documents/investor-relations/reports/tr/report-06-2025-2025-tr.pdf#page=7)
%4,63 aşıyor. [Veri indirmeden örneği deneyin](README.md#what-did-aselsan-report-for-q2-2025).

0.2.0 ve sonraki sürümlerde, ayrıştırılmış KAP HTML satırlarını `items.reported_revenue(html_lines)` çağrısına verin.
Her bildirim ayrı kalır. `reported_3m` doğrudan açıklanan tutarı, `q1_ytd` ilk çeyrekte kullanılan birikimli değeri,
`missing` ise eksik veriyi gösterir. Mevcut panel ve son 12 ay hesapları değişmez.

## O gün hangi rapor yayımlanmıştı?

MTRKS’nin 9 Aralık 2026 tarihli [düzeltme açıklaması](https://www.kap.org.tr/tr/Bildirim/1709480)
saat 17:56:20’de, [yeni finansal tablo](https://www.kap.org.tr/tr/Bildirim/1709534) ise 18:42:36’da geldi.
Saat 18:00’de açıklama biliniyordu, erişilebilen son tablo hâlâ ilk sürümdü.

0.3.0 sürümünden itibaren [çalışan örneği](README.md#which-filing-was-public-at-a-given-time) deneyin.
`panel.filings_as_of` için her bildirim numarasına ait gerçek yayın saatini ve tüm sürümleri sağlayın.
Saat dilimi belirtilmezse İstanbul saati kullanılır. Sorgu anı dahildir. Eksik saat veya çakışma hata verir.
Fonksiyon ayrı özel durum açıklamalarını indirmez. Her araştırma tarihi için sorguyu yeniden çalıştırın.
Yayımlandığı anda bilinen tabloları, doğrulanmış birimlerle ve geçmişin tamamından ölçek tahmin etmeden işlemek için [`quarterly_panel_as_of`](docs/AS_OF_UNITS.md) kullanın.

## Hisse kodu değiştiğinde aynı payı nasıl izlerim?

**0.4.0 sürümünden itibaren** kullanılabilir.
[Çalışan sentetik örnekte](README.md#follow-a-share-across-symbol-changes) eski ve yeni kod aynı paya bağlanırken
hedef kodun önceki sahibi ayrı kalıyor. `bulletin.apply_code_changes` için
`code, valid_from, valid_to, security_id` sütunlu doğrulanmış bir dönem tablosu verin.
Başlangıç dahil, bitiş hariçtir; boş bitiş açık dönemi gösterir. Kimliği ihraççıya değil, işlem gören pay sınıfına verin.

Yalnızca `.E` fiyatları ve saat dilimi içermeyen işlem günleri kabul edilir. Özgün `code` ve fiyatlar değişmez;
`original_code`, `security_id` ve `match_valid_from` eklenir. Getiri için koda değil `security_id` alanına göre gruplayın.
Çakışan dönem, eşleşmeyen fiyat veya aynı gün tekrarlı fiyat hata verir; eski üç sütunlu kod değişimi listesi yeterli değildir.

`as_of` günü dahildir. Tarih verilmezse, ilerideki kod değişimleri dahil **verilen tüm dönemler** kullanılabilir.
Bu kesit hangi eşleştirmenin ne zaman öğrenildiğini doğrulamaz; geçmiş simülasyon için o tarihte bilinen dönem tablosunu kullanın.
Birleşme, devir, fiyat düzeltmesi, kottan çıkış getirisi ve otomatik ISIN eşlemesi kapsam dışıdır.

## Standart Kalemler

`bistpanel.kap.items.ITEMS` modülü her bir finansal kalemi Türkçe kaynak etiketiyle birlikte listeler.

- **Bilanço** (dönem sonu, TL): `total_assets` (toplam varlıklar), `current_assets` (dönen varlıklar), `current_liabilities` (kısa vadeli yükümlülükler), `cash` (nakit ve nakit benzerleri), `st_debt` (kısa vadeli borçlar), `lt_debt` (uzun vadeli borçlar), `tax_payable` (ödenecek vergi), `parent_equity` (ana ortaklığa ait özkaynaklar), `total_equity` (toplam özkaynaklar), `minority_interest` (kontrol gücü olmayan paylar), `retained_earnings` (geçmiş yıllar karları), `net_income_bs` (net dönem karı - bilanço), `paid_in_capital` (ödenmiş sermaye), `ppe` (maddi duran varlıklar), `intangibles` (maddi olmayan duran varlıklar).
- **Akışlar** (yıl başından itibaren kümülatif - YTD, raporlandığı şekliyle, TL): `ytd_revenue` (hasılat), `ytd_operating_profit` (esas faaliyet karı/zararı), `ytd_cfo` (işletme faaliyetlerinden nakit akışları), `ytd_gross_profit` (brüt kar), `ytd_pretax_income` (vergi öncesi kar), `ytd_net_income_parent` (ana ortaklık payları net dönem karı), `ytd_net_income` (net dönem karı), `ytd_fin_income` (finansman gelirleri), `ytd_fin_expense` (finansman giderleri), `ytd_depreciation` (amortisman ve itfa giderleri), `ytd_wc_change` (işletme sermayesi değişimi), `ytd_capex` (yatırım harcamaları), `ytd_dividends_paid` (ödenen temettüler).

## Ne Kadar Güvenilir?

0.3.0 sürümünden itibaren `items.check_balance(html_lines)` her bildirimin varlıklarından
yükümlülüklerini ve toplam özkaynaklarını çıkarır. Varsayılan eşik, toplam varlıkların
mutlak değerinin %1’idir. Eksik veri (`missing`), çelişkili toplamlar (`conflict`) ve
eşik aşımı (`mismatch`) ayrı gösterilir. Tüm sonuçlar için `include_ok=True` kullanın.
Eski ve yeni şablonları ayrı çalıştırın. Eşitlik kontrolü tek başına birim hatalarını saptayamaz.

Ayrıştırıcılar (parser), daha önce çalışmada denetlenmiş olan orijinal araştırma kodlarıyla gerçek dosyalar üzerinde karşılaştırılmıştır:

| Bileşen | Kontrol Kapsamı | Sonuç |
|---|---|---|
| Eski KAP ayrıştırıcısı | 297 rastgele bildirim, 50.821 satır | birebir aynı |
| Güncel (HTML) KAP ayrıştırıcısı | 187 bildirim, etiketler dahil 26.473 satır | birebir aynı |
| Standart kalemler | 292 bildirim | birebir aynı |
| Çeyreklik / TTM paneli | 60 rastgele şirket, 1.006 şirket-çeyrek verisi | birebir aynı |
| Kurumsal aksiyon düzeltmesi | 15 şirket, 52.922 işlem günü, 154 olay | birebir aynı |
| Bülten ayrıştırıcısı | 2012 (Excel) ve 2020 (CSV) bültenleri, 777 hisse senedi | birebir aynı |

Orijinal çalışma ayrıca hayatta kalan şirketlerin yeniden oluşturulan getiri serilerini veri sağlayıcıların düzelttiği fiyatlarla doğrulamıştır: aylık ortanca (medyan) fark 0 olarak bulunmuştur.

## Bilinen sınırlamalar

- **Birimler ve tanınmayan girdiler.** `0.5.0`'dan itibaren birim bilinmiyorsa veya TL değilse ilgili TL tutarı boş kalır; çelişkili kapsam, çift çelişkili tablo seti, açıklanamayan sıfır toplamlar, komşu bildirimler arasında ~1.000 kat ölçek sıçraması (`unit_suspect_1000`, `capital_suspect_1000`) veya belirsiz sütun rolleri değerleri `NA` bırakır ya da bildirimi reddeder. CLI bir dosyayı ayrıştıramazsa kısmi tablo yayımlamaz. Eksik tutarı sıfırla doldurmayın. Bu korumalar `0.4.0` ve önceki sürümlerde **yoktur**.
- **Etiketi farklı HTML bildirimlerinde `ytd_cfo`.** 2016+ HTML bildirimlerinde değer standart başlıktan (`İşletme Faaliyetlerinden Nakit Akışları` ya da `… Kaynaklanan/Sağlanan Net Nakit`) okunur. Toplamı başka adla yazan bildirimlerde `NA` kalır, çünkü okunan HTML nakit akış tablosu işletme ve yatırım toplamlarını ayırmaya yarayan bölüm başlıklarını tutmaz. Daha geniş etiketler yalnız eski `.xls` dosyalarında okunur. Başlıkların korunması `0.6.0`'a ertelendi.
- **Çok pay kodlu eski bildirimler ve kurumsal işlemler (0.6.0'a ertelendi).** Başlığında birden çok pay kodu bulunan eski çalışma kitapları `0.5.0`'da açıkça reddedilir (`multiple_codes`) ve `0.6.0`'a bırakılır. Otomatik KAP kurumsal işlem bildirimi ayrıştırması (`#53`) da `0.6.0`'dadır; doğrulanmış takvimleri doğrudan `bistpanel.actions`'a verin.
- **Enflasyon muhasebesi (TMS 29).** 2023 ve sonrasındaki bildirimlerde iki TL tutarı farklı tarihlerdeki satın alma gücüyle ifade edilmiş olabilir. Çeyrek veya son on iki ay (TTM) hesabından önce her bildirimin muhasebe politikasını, kapsamını ve karşılaştırma bazını kontrol edin. Tarih ya da para birimi tek başına karşılaştırılabilirlik kanıtı değildir. [0.4 → 0.5 geçiş notları](docs/upgrade-0.5.md).
- **Tahmini yayın tarihi ileri bilgi içerebilir.** `allow_estimated_publication=True` yasal süreyi kullanır; gerçek ilan zamanı bilinen 3.416 bildirimin 176'sı tahminden sonra yayımlanmıştır. Özel hesap dönemleri ve alışılmadık dönem yazımları `NA` kalır; bütün bilinen boşluklar [geçiş notlarında](docs/upgrade-0.5.md#known-limitations-in-050).
- **Tarihsel kapsam, bankalar, sigorta ve borsadan çıkan şirketler.** Geçmişte gözlenen payları korumak hayatta kalma yanlılığını azaltabilir; ancak eksik dosyalar, fiyatlar, bildirimler, kod geçmişleri ve kottan çıkış ödemeleri sonuçları yanlı kılabilir. Bankalar ve sigorta şirketleri farklı finansal tablo şablonları kullanır (çoğu standart kalem boş kalır) ve bankalar ile borsadan çıkan şirketlerin çoğu bağımsız dış kaynaklarla doğrulanmamıştır. Araştırma örnekleminizin pay evrenini ve son elde tutma dönemi getirilerini ayrıca denetleyin. Örnek dosyaların kontrolü bütün arşivi doğrulamaz.
- **Excel dönemi günlük bültenleri (30 Kasım 2015 öncesi).** `0.5.0`'dan itibaren iki seans birlikte indirilip hisse bazında birleştirilir (okunabilir 2. seans dosyası olmayan gün — 2008–2015'te 19 gün, 2 Mart 2012 dahil — `NA` + `session_issue` olur; 1. seansı eksik ya da seansları birbirini tutmayan payda yalnız kapanış ve basılı günlük ortalama kalır), işlem görmeyen paylarda sıfır `open`/`low`/`high`/`vwap`/`close` değerleri `NA` (`zero_close=True`) yapılır ve günlük VWAP resmî günlük AOF sütunundan alınır (30 Nisan 2010 öncesinde bu sütun yoktur; her seans kendi ortalamasını doğruluyorsa `value / volume` kullanılır ve `vwap_source="computed"` yazılır). Borsa 2 Mart 2012 için ikinci seans yerine bir duyuru dosyası veriyor: bu günü içeren her aralıkta `bulletin-download` her çalıştırmada 1 çıkış koduyla biter, diğer bütün günler yine kaydedilir. Yalnız 2. seans önbelleği olan `0.4.0` kullanıcıları `bulletin.download` komutunu yeniden çalıştırmalıdır.
- **Nakit olayları ve eksik getiriler.** Sermaye ve nakit olayları için doğrulanmış tarih ve pay başı koşulları kullanın. Teyitsiz saptanan sermaye değişiklikleri getiriyi eksik bırakabilir; eski fiyat tahmini doğrulama değildir. Çeyrek tablolarında temettü ödemesine işaret eden pozitif tutar varsa varsayılan olarak doğrulanmış hak kullanım takvimi gerekir. `unverified_dividends="infer"` eski tahmini açıkça seçer; son nakit ödeme de girilmişse takvimin yerini tutmaz. [Nakit olayları](docs/verified-cash-actions.md) ve [teyitsiz sermaye değişiklikleri](docs/UNVERIFIED_INCREASES.md).
- **Aylık kapsam.** İlk ay, arada işlem kaydı olmayan aydan sonraki ilk ay ve getiri zinciri kopan ay için tam aylık getiri bildirilmez. [Aylık kapsam ve tarih sınırı](docs/monthly-return-coverage.md).
- **PDF ayrıştırma** sezgisel (heuristic) yöntemlerle çalışır; varlıkların her zaman yükümlülükler ile özkaynakların toplamına eşit olup olmadığını mutlaka kontrol edin. Rakamdan ayrı duran tire eksi işareti değil, boş sütun sayılır.
- **Güncel bülten örneklemi.** 2023–2026 arasındaki sekiz işlem gününde 4.576 `.E` satırı incelendi.
  Açılış, en yüksek, en düşük, kapanış, ağırlıklı ortalama fiyat, işlem hacmi ve adedi kaynak CSV ile eşleşti.
  [Kontrol tarihleri ve yöntem](docs/bulletin-check.md) yalnızca bu örneklemi kapsıyor.

## Veri ve Kullanım Koşulları

`bistpanel` **hiçbir veri barındırmaz**; kamuya açık dosyaları kendi bilgisayarınıza indirir ve ayrıştırır. Bültenler ve bildirimler Borsa İstanbul ve KAP'ın kullanım koşullarına tabidir. Lütfen sunucularına aşırı yük bindirmeyin: indirici kasıtlı olarak yavaş çalışacak şekilde ayarlanmıştır.

## Katkıda Bulunma

Birçok küçük ve bağımsız görev bulunmaktadır: yeni kalem etiketi kuralları, sektör şablonları, testler ve dokümantasyon. Başlamak için [`good first issue`](https://github.com/onuryuksel17/bistpanel/labels/good%20first%20issue) etiketli görevlere göz atabilir ve [CONTRIBUTING.md](https://github.com/onuryuksel17/bistpanel/blob/main/CONTRIBUTING.md) dosyasını okuyabilirsiniz. Türkçe veya İngilizce soru ve Pull Request'ler (PR) memnuniyetle karşılanır. İki kişi aynı işi yapmasın diye başlamadan önce issue'ya yorum yazın; iki gün içinde yanıt vermeye çalışıyoruz.

### Katkıda bulunanlar

bistpanel'i geliştiren herkese teşekkürler:

- [@beyzabulkur](https://github.com/beyzabulkur): Türkçe README ([#16](https://github.com/onuryuksel17/bistpanel/pull/16))

## Atıf (Citation)

Araştırmalarınızda `bistpanel` kullanırsanız, lütfen bu depoya (bkz. `CITATION.cff`) ve ilgiliyse orijinal QMJ makalesine atıfta bulunun.

## Lisans

MIT
