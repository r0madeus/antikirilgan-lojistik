# Antikırılgan Lojistik Ağı: Gölge İkiz Simülasyonu

## 1. Özet

Bu çalışmada Güney ve Güneydoğu Anadolu'daki yedi şehirlik bir yük ağı 20 yıl (7.300 gün) boyunca simüle edildi: Mersin, İskenderun, Adana, Kahramanmaraş, Gaziantep, Kayseri ve Konya. Ağın aynı şoklara (kar, sel, yangın, deprem) ve aynı talebe maruz kalan kopyaları karşılaştırıldı.

Projenin ilk sürümü, "antikırılgan" ağın geleneksel ağa göre yaklaşık %20 daha az yük birikimi ürettiğini gösteriyordu. Ancak bu sürüm dört özelliği (akıllı yönlendirme, risk öğrenmesi, kapasite büyümesi, seferberlik) aynı anda değiştirdiği için kazancın hangi özellikten geldiğini söyleyemiyordu.

Deney bu çalışmada yeniden kuruldu. Her özellik ayrı ayrı açılıp kapatılabiliyor, rastgelelik tohumlarla sabitlendi ve her versiyon 50 farklı tohumla (aynı şok ve talep dizileriyle) karşılaştırıldı. Son modelde:

- **Esnek kapasite** (kalıcı büyüme ve geçici seferberlik) birikmeyi **%21,1** azaltıyor. Güven aralığı %20,4–21,8; 50 tohumun 50'sinde daha iyi.
- **Akıllı yönlendirme** tek başına etkisiz (%0,0). Kapasiteyle birlikte **%2,3** ek iyileşme sağlıyor, ama bunu yaparken %31 daha fazla ek kapasite inşa ediyor.
- **Risk öğrenmesi** katkı sağlamıyor, hatta hafif zararlı (kapasiteyle −%0,2, kapasitesiz −%1,1). Nedeni 7. bölümde açıklanıyor: modeldeki şoklar geçmişten öğrenilebilecek bir örüntü taşımıyor.
- Taleplerin sırayla değil dönüşümlü dağıtılması, hiçbir antikırılgan özellik olmadan tek başına birikmeyi **%13,6** azaltıyor.

Bu nedenle projenin tezi şöyle güncellendi: **Bu ağda dayanıklılığın ana kaynağı esnek kapasitedir. Akıllı yönlendirme ancak kapasiteyle birlikte sınırlı bir katkı sağlar. Risk öğrenmesi ise yalnızca öngörülebilir risk örüntüleri varsa değer üretebilir.**

## 2. Projenin ilk hâli

- `engine.py`, networkx ile 13 hatlı (karayolu, demiryolu, denizyolu) bir ağ kuruyordu. Hatların toplam taban kapasitesi günlük 101.000 tondu.
- Şoklar şehir ve mevsime göre olasılıklarla üretiliyordu. Kahramanmaraş'ta her 730 günde bir büyük deprem vardı.
- İki ağ 20 yıl boyunca yan yana çalıştırılıyordu:
  - **Geleneksel ağ:** yükü süre ve maliyete göre yönlendiriyordu.
  - **Antikırılgan ağ:** dört farklı mekanizma kullanıyordu:
    1. Strese, riske ve trafiğe duyarlı yönlendirme ağırlıkları.
    2. Haftalık risk öğrenmesi ("krizi hızlı öğren, yavaş unut").
    3. Yoğun hatlarda tabanın 3 katına kadar kalıcı kapasite büyümesi.
    4. Sistem stresi 0,7'yi aşınca 1,5 kat seferberlik kapasitesi.
- `dashboard.py` sonuçları bir jüri panelinde gösteriyordu.

Veritabanındaki ilk sonuç: antikırılgan ağ %21,9 daha az birikim üretiyordu. Paneldeki "öğrenme skoru" ise −%27,9'du, yani son 10 yıl ilk 10 yıldan daha kötüydü.

## 3. Tespit edilen sorunlar

1. **Etkiler ayrışmıyordu.** Dört mekanizma tek bir bayrağa bağlıydı. Ayrıca geleneksel ağda hiçbir ek kapasite yoktu. Kazancın öğrenmeden mi yoksa yalnızca daha fazla kapasiteden mi geldiği bilinemiyordu.
2. **Sonuçlar tekrarlanamıyordu.** Rastgele sayı üretecine tohum verilmemişti; her çalıştırma farklı sonuç veriyordu. Tek bir 20 yıllık koşu üzerinden genelleme yapılıyordu.
3. **"Öğrenme skoru" öğrenmeyi ölçmüyordu.** İlk ve son 10 yıla farklı şoklar denk geldiği için bu fark öğrenmeden bağımsızdır. Hiç öğrenmeyen temel ağda da bu skor negatif çıkıyor (−%17,2; 50 tohum).
4. **Aktarma cezası yanlış modellenmişti.** Rota içindeki mod değişimi yerine bir önceki gönderinin ilk hattına bakıyordu. Bu ceza kaldırıldı.
5. **Birim ve maliyet sorunları.** Birikim her gün yeniden sayıldığı için birimi "ton" değil "ton×gün" olmalıydı. ROI hesabı seferberlik kapasitesine hiçbir maliyet yazmıyordu.
6. **Küçük hatalar:**
   - Her hatayı sessizce yutan `except:` blokları vardı.
   - Panelde aktif şok kontrolünde bir günlük kayma vardı.
   - Aynı grafik iki kez çiziliyordu.

## 4. Yöntem

- **Özellik bayrakları.** Her mekanizma ayrı bir bayrakla açılıp kapatılabiliyor. Karşılaştırılan altı versiyon:

| Versiyon | Yönlendirme | Öğrenme | Kapasite büyümesi + seferberlik |
|---|---|---|---|
| Temel ağ (BASELINE) | – | – | – |
| Akıllı yönlendirme (ROUTING) | ✓ | – | – |
| Yönlendirme + öğrenme (ROUTING_LEARNING) | ✓ | ✓ | – |
| Esnek kapasite (CAPACITY_ONLY) | – | – | ✓ |
| Yönlendirme + kapasite (ROUTING_CAPACITY) | ✓ | – | ✓ |
| Tam antikırılgan (FULL) | ✓ | ✓ | ✓ |

- **Tohumlu ve ortak girdiler.** Şoklar ve talepler her tohum için bir kez, ağdan bağımsız olarak üretilir. Aynı tohumdaki bütün versiyonlar birebir aynı şok ve talep dizisini görür.
- **Eşleştirilmiş karşılaştırma.** Her tohumda iki versiyonun 20 yıllık toplam birikimi karşılaştırılır. Göreli farkların ortalaması ve %95 güven aralığı (ortalama ± 1,96 × standart sapma / √n) raporlanır. Ayrıca kaç tohumda daha iyi olduğu sayılır. Bir farkın güvenilir sayılması için güven aralığının tamamen sıfırın aynı tarafında kalması gerekir.
- **Ölçüt.** 20 yıl boyunca her günün sonunda bekleyen yük toplanır (ton×gün). Daha düşük değer daha iyidir.
- **Kayıt.** Bütün sonuçlar `results*/` klasörlerinde CSV olarak tutulur ve README'deki komutlarla yeniden üretilebilir.

## 5. Modelde yapılan düzeltmeler

### 5.1 Dönüşümlü tahsis

İlk modelde her günün talepleri dosyadaki sırayla işleniyordu: önce Mersin'in bütün talepleri, sonra İskenderun'unkiler. Her talep tamamen yönlendirilmeden sıradakine geçilmiyordu.

Akıllı yönlendirme yükü dengelemek için Mersin'in yükünü alternatif hatlara yayıyordu. O hatlar İskenderun'un tek alternatifiydi; sıra İskenderun'a geldiğinde kapasite kalmıyordu. Bu yüzden akıllı yönlendirme ilk modelde birikmeyi **6 kat** artırıyordu. Bu, fikrin değil, sıralı işlemenin bir yan etkisiydi.

Yeni "dönüşümlü" tahsiste günün bütün talepleri kapasite için 250 tonluk parçalar hâlinde sırayla yarışır; kritik yükler önce gider. Eski yöntem bir seçenek olarak duruyor ve birebir aynı sonucu veriyor.

### 5.2 Yoldaki şoklar

İlk modelde bir günün şokları, o günün yükü yönlendirilmeden önce biliniyordu ve etkilenen hatların kapasitesini zaten sıfırlıyordu. Bu durumda riski önceden tahmin etmenin hiçbir değeri olamaz.

Yeni "yoldaki şok" modunda o gün başlayan şoklar yönlendirmeden sonra ortaya çıkar. Etkilenen hatlarda yoldaki yük geri döner ve birikmeye eklenir: hat kapanmışsa yükün tamamı, kapasite yarıya inmişse yarısı. Böylece riskli hatlardan önceden kaçınmanın gerçek bir değeri olur. **Son model**, dönüşümlü tahsis ile yoldaki şok modunun birlikte kullanıldığı modeldir.

## 6. Bulgular

### 6.1 Son model (dönüşümlü tahsis + yoldaki şoklar, 50 tohum × 20 yıl)

| Karşılaştırma | Birikmede azalma | %95 GA | Daha iyi olduğu tohum |
|---|---|---|---|
| Esnek kapasite / Temel ağ | **%21,10** | 20,42 – 21,78 | 50/50 |
| Tam antikırılgan / Temel ağ | **%22,80** | 22,08 – 23,52 | 50/50 |
| Akıllı yönlendirme / Temel ağ | %0,00 | −0,01 – 0,01 | 22/50 |
| Yönlendirme + öğrenme / Akıllı yönlendirme | −%1,11 | −1,34 – −0,87 | 0/50 |
| Yönlendirme + kapasite / Esnek kapasite | %2,34 | 2,09 – 2,59 | 50/50 |
| Tam antikırılgan / Yönlendirme + kapasite (öğrenmenin katkısı) | −%0,18 | −0,30 – −0,07 | 16/50 |

| Versiyon | Ortalama birikim (milyon ton×gün) | Ortalama ek kalıcı kapasite (milyon ton×gün) |
|---|---|---|
| Temel ağ | 46,64 | 0 |
| Akıllı yönlendirme | 46,64 | 0 |
| Yönlendirme + öğrenme | 47,16 | 0 |
| Esnek kapasite | 36,70 | 10,34 |
| Yönlendirme + kapasite | 35,86 | 13,54 |
| Tam antikırılgan | 35,92 | 13,53 |

### 6.2 Modellerin karşılaştırması

| Karşılaştırma | Sıralı tahsis (ilk model) | Dönüşümlü tahsis | Dönüşümlü + yoldaki şok |
|---|---|---|---|
| Esnek kapasite / Temel ağ | %26,4 | %21,5 | %21,1 |
| Tam antikırılgan / Temel ağ | %20,7 | %23,1 | %22,8 |
| Akıllı yönlendirme / Temel ağ | **−%536** | %0,0 | %0,0 |
| Yönlendirme + kapasite / Esnek kapasite | – | %2,1 | %2,3 |
| Öğrenmenin katkısı (Tam / Yönlendirme + kapasite) | – | −%0,1 (anlamsız) | −%0,2 |

Ek olarak: temel ağın ortalama birikimi sıralı tahsiste 52,85, dönüşümlü tahsiste 45,67 milyon ton×gün. Tahsis yönteminin tek başına etkisi yani %13,6.

### 6.3 Yorum

- **Esnek kapasite, kazancın neredeyse tamamını açıklıyor.** Üç modelde de ve 50 tohumun hepsinde birikmeyi %21–26 azaltıyor. Bunun için gereken ek kapasite küçük: taban kapasitenin 20 yıllık toplamı yaklaşık 737 milyon ton×gün, kalıcı ek kapasite ise bunun yaklaşık %1,4'ü. Seferberlik dahil edildiğinde bile ek kapasite birkaç yüzde düzeyinde kalıyor. Dayanıklılığı, kapasitenin tam da sıkışma anlarında ve sıkışan hatlarda artması sağlıyor.
- **Akıllı yönlendirmenin katkısı sınırlı ve kısmen dolaylı.** Kapasiteyle birlikte %2,3 iyileşme sağlıyor, ancak %31 daha fazla kalıcı kapasite inşa ederek. Yükü daha fazla hatta yaydığı için daha çok hattın büyümesini tetikliyor olabilir. Bu yüzden bu katkının ne kadarının yönlendirmenin kendisinden, ne kadarının ek yatırımdan geldiği ayrıştırılmadı.
- **İlk projedeki %20'lik iddia doğruydu, ama yanlış nedene bağlanmıştı.** Kazanç gerçek ve tekrarlanabilir; kaynağı öğrenme ya da akıllı yönlendirme değil, esnek kapasite.

## 7. Risk öğrenmesi neden katkı sağlamıyor?

Yoldaki şok modeli, risk tahminine bir değer kazandırmak için eklendi. Buna rağmen öğrenme katkı sağlamadı. Nedeni şok üretecinin yapısı:

- Her şehir için her gün, o mevsimin sabit olasılığıyla bağımsız bir zar atılıyor. Bir şehirde yakın zamanda şok yaşanmış olması, yeni bir şokun olasılığını değiştirmiyor.
- Öğrenme mekanizması yalnızca son birkaç haftada aktif olan şokları hatırlıyor; haftalık unutma oranı 0,2. Aktif bir şok zaten kapasiteyi sıfırladığı için bu bilgi yönlendirmeye yeni bir şey katmıyor.
- Öğrenilen yüksek risk, şok bittikten sonra da bir süre devam ediyor. Bu süre boyunca yeniden açılmış ve aslında güvenli olan hatlardan kaçınılıyor. Hafif negatif etkinin muhtemel nedeni bu.

Dolayısıyla bu sonuç "öğrenme işe yaramaz" anlamına gelmez. Öğrenme, ancak geçmişten tahmin edilebilen bir risk örüntüsü olduğunda değer üretebilir. Örnek olarak yıllık mevsimsel tekrar ya da bir depremin ardından artçı riskin artması verilebilir. Bu modelde böyle bir örüntü yok. Öğrenmenin değer üretmesi için hem şok üretecine böyle bir yapı eklenmeli, hem de öğrenme mekanizmasının belleği o örüntüyü yakalayacak kadar uzun olmalı.

## 8. Duyarlılık analizi

Şok olasılıkları, süreler, talep ve kapasite parametreleri elle seçildiği için bulguların bu seçimlere ne kadar bağlı olduğu test edildi. Her senaryoda tek bir parametre değiştirildi ve altı versiyon 20 tohumla yeniden karşılaştırıldı (son model).

Her hücre: tohum bazında ortalama birikim azalması, köşeli parantez içinde %95 güven aralığı. Pozitif değer, ikinci versiyonun daha iyi olduğunu gösterir.

| Senaryo | Esnek kapasite etkisi (Kapasite / Temel) | Yönlendirme katkısı (Yönl.+kap. / Kapasite) | Öğrenme katkısı (Tam / Yönl.+kap.) | Öğrenme, kapasitesiz (Yönl.+öğr. / Yönl.) |
|---|---|---|---|---|
| Temel senaryo | +20,5 [19,3; 21,7] | +2,1 [1,7; 2,4] | −0,1 [−0,3; 0,1] | −1,2 [−1,5; −0,9] |
| Şok sıklığı ×0,5 | +17,8 [16,7; 18,9] | +2,1 [1,7; 2,5] | 0,0 [−0,1; 0,1] | −0,6 [−0,8; −0,3] |
| Şok sıklığı ×1,5 | +24,9 [23,9; 25,8] | +3,0 [2,6; 3,3] | −0,3 [−0,5; −0,1] | −1,9 [−2,4; −1,4] |
| Şok sıklığı ×2 | +27,2 [25,7; 28,8] | +3,9 [3,5; 4,2] | −0,2 [−0,3; 0,0] | −2,3 [−2,8; −1,7] |
| Şok süresi ×0,5 | +9,6 [8,7; 10,5] | +3,0 [2,6; 3,4] | 0,0 [−0,1; 0,0] | −0,3 [−0,4; −0,2] |
| Şok süresi ×1,5 | +27,4 [25,9; 28,8] | +1,9 [1,6; 2,2] | −0,6 [−0,9; −0,3] | −3,3 [−4,1; −2,4] |
| Talep ×0,8 | +11,1 [10,4; 11,9] | +0,5 [0,4; 0,6] | −0,1 [−0,2; 0,0] | −0,3 [−0,4; −0,2] |
| Talep ×1,2 | +36,7 [35,2; 38,1] | +5,3 [4,6; 6,0] | +0,3 [0,0; 0,5] | −5,9 [−7,2; −4,5] |
| Seferberlik ×1,25 (1,5 yerine) | +15,5 [14,5; 16,5] | +2,2 [1,9; 2,5] | −0,1 [−0,4; 0,1] | −1,2 [−1,5; −0,9] |
| Büyüme günlük %1 (%2 yerine) | +19,5 [18,4; 20,7] | +1,1 [0,9; 1,2] | −0,1 [−0,2; 0,0] | −1,2 [−1,5; −0,9] |

Yorum:

- **Esnek kapasitenin etkisi 10 senaryonun 10'unda olumlu ve anlamlı.** Büyüklüğü sistemin ne kadar zorlandığına bağlı. Şoklar kısa ya da talep düşükken etki %10–11'e iniyor. Şoklar uzun ya da talep yüksekken %27–37'ye çıkıyor. Seferberlik katsayısı 1,25'e indirildiğinde etki %15,5'e düşüyor, ama yön değişmiyor.
- **Yönlendirmenin katkısı da 10 senaryonun 10'unda olumlu**, ancak küçük: %0,5–5,3. Talep arttıkça büyüyor. 6.3'te belirtilen ek kapasite etkisi bu senaryolarda da geçerli olabilir.
- **Öğrenmenin katkısı hiçbir senaryoda kayda değer değil.** Kapasiteyle birlikte 10 senaryonun 9'unda sıfır ya da negatif. Tek olumlu sonuç talep ×1,2'de: +%0,27, güven aralığının alt sınırı sıfıra çok yakın. Kapasite olmadan öğrenme 10 senaryonun 10'unda zararlı. Zarar, şoklar uzadıkça ve talep arttıkça büyüyor. Bu, 7. bölümdeki açıklamayla tutarlı: öğrenilen risk şok bittikten sonra da sürüyor ve kullanılabilir hatlardan gereksiz yere kaçınılıyor.

Sonuç olarak ana bulguların yönü, denenen parametre aralığında değişmiyor: kapasite güçlü bir etki gösteriyor, yönlendirme küçük bir katkı sağlıyor, öğrenme katkı sağlamıyor. Etkilerin büyüklüğü ise parametrelere bağlı.

## 9. Maliyet ve ROI

Paneldeki ROI hesabı artık şunları içeriyor:

- Kalıcı kapasite yatırımı (taban kapasiteye göre).
- Seferberlik günlerinde açılan ek kapasitenin maliyeti. Bu bir üst sınırdır: o gün şok nedeniyle zaten kapalı olan hatlar da sayılıyor.
- Ceza, inşaat ve seferberlik birim maliyetleri. Bunlar gerçek veriye dayanmayan varsayımlardır. Bu yüzden panelde değiştirilebilir girdiler olarak sunuluyor; ROI sonucunu kesin bir değer olarak değil, bu varsayımlar altında bir senaryo olarak okumak gerekir.

## 10. Sınırlılıklar

- **Parametreler gerçek veriye dayanmıyor.** Şehir risk oranları, şok olasılıkları, hat kapasiteleri ve maliyetler temsilî değerler. Duyarlılık analizi bulguların yönünün bu değerlere bağlı olmadığını gösteriyor, ama büyüklükleri gerçek veriyle kalibre edilmedi.
- **Yönlendirme tam bir optimizasyon değil.** Talepler, o anki en kısa yollar üzerinden parça parça dağıtılıyor. Bütün talepleri birlikte en iyi şekilde dağıtan bir akış optimizasyonu (çok ürünlü akış) daha iyi sonuç verebilir.
- **Şoklar birbirinden bağımsız.** Artçı depremler, uzun süren kuraklıklar ya da zincirleme etkiler modellenmedi (bkz. 7. bölüm).
- **Haritadaki koordinatlar temsilî.** Gerçek coğrafi konumları göstermiyor.

## 11. Sonuç

Projenin ana ölçümü doğrulandı. Antikırılgan ağ, geleneksel ağdan tutarlı biçimde yaklaşık %20 daha az birikim üretiyor: 50 tohumun 50'sinde, üç farklı modelde.

Ancak bileşenlerine ayrıldığında bu kazancın kaynağı, ilk iddiadaki gibi "öğrenen ağ" değil, **esnek kapasite** çıkıyor. Akıllı yönlendirmenin katkısı sınırlı ve kısmen ek yatırıma bağlı. Risk öğrenmesi ise bu modelde katkı sağlamıyor, çünkü öğrenilecek öngörülebilir bir risk örüntüsü yok.

Bu bulgu proje için bir başarısızlık değil. Bir sistemin hangi bileşeninin gerçekten işe yaradığını ölçmek ve bir mekanizmanın hangi koşulda değer üretebileceğini açıklamak, kanıtlanmamış büyük bir iddiadan daha güçlü bir sonuçtur.

## 12. Sonuçları yeniden üretme

Kurulum ve komutlar README.md dosyasında. Kısaca:

```bash
.venv\Scripts\python experiments.py --seeds 50 --allocation interleaved --shock-timing in_transit --out results_in_transit
.venv\Scripts\python sensitivity.py --seeds 20 --out results_sensitivity
.venv\Scripts\streamlit run dashboard.py
```
