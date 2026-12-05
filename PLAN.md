# Reels → Sahibinden: "Bu arabayı nerede bulurum?" DM botu

> Bu dosya Türkçe bir geliştirme günlüğüdür: her kararın, ölçümün ve denemenin kaydı. Projenin derli toplu anlatımı için [README.md](README.md)'yi okuyun.

## Context
İnsanlar arabaları çoğu zaman ilan sitesinde değil Instagram'da görüyor. Hedef: kullanıcı bir araba reels'ini DM'den atar → bot arabayı tanır (marka/model/kasa/yıl aralığı) → sahibinden.com'daki ilgili ilanlara yönlendirir, Instagram'dan çıkmadan. Amaç: çalışan bir demo ve portföy projesi.

## Gerçekçi kısıtlar (fikrin tutup tutmayacağını belirleyen şeyler)
1. **Sahibinden'in hesabını kullanamayız.** Demo kendi Instagram Business/Creator hesabımız üzerinden çalışır. Bir ilan sitesinin kendi hesabına bağlamak ayar işidir.
2. **Instagram DM API'si var; paylaşılan reelin açıklaması geliyor, videosu gelmedi.** 2a'da üç reel denendi: webhook'a `ig_reel` olarak açıklama metni ve `instagram.com/reel/…` bağlantısı geldi, video dosyası gelmedi. DM'ye yüklenen fotoğraf ve video dosyaları ise iniyor. Uygulama geliştirme modundayken gerçek DM'ler App Review olmadan ulaştı. Ayrıntı: "2a sonucu".
3. **Sahibinden'in herkese açık API'si yok; scraping ToS ihlali ve bot korumalı.** Bu yüzden ilan verisi kazımayacağız. Bunun yerine **filtreli sahibinden arama linki** üretiriz (marka/model/seri/yıl aralığı kategori yolu + query param). Yasal ve sağlam; ilan sitesinin kendi API'siyle gerçek fiyat istatistiği eklenebilir.
4. **Araba tanıma ürün tanımadan zor:** marka/model genelde net, ama yıl/donanım/motor tahmini. Bot güven skoru verir, emin değilse "Şunu mu demek istedin? 1) … 2) …" diye sorar. Reel açıklaması/hashtag'ler/yazılar (ör. "2021 BMW 320i M Sport") çoğu zaman en güçlü sinyaldir.

## Alınan kararlar
- Bot cevabı: tanıma özeti + **filtreli sahibinden arama linki** (scraping yok, fiyat tahmini yok).
- Sıra: **önce çekirdek (CLI) → sonra Instagram DM**.
- Stack: **Python + FastAPI**.
- **Platformdan bağımsız:** sahibinden ilk hedef; başka bir ilan sitesi tek bir adapter dosyası + katalog eklenerek desteklenir. Hangi platformun kullanılacağı config'ten seçilir.
- **Modelden bağımsız:** varsayılan OpenRouter üzerinden Claude Haiku 5.5 (1d ölçümüyle seçildi); tek anahtarla Sonnet 5.5, Gemini, GLM gibi modellere `.env`'den geçilir. Kod değişmez. Kareler OpenRouter'dan da geçtiği için doğrudan Anthropic bağlantısı seçenek olarak düşünüldü (gizlilik), yazılmadı.

## Platform ve model soyutlaması
```python
# app/marketplaces/base.py
class Marketplace(Protocol):
    name: str
    def normalize(self, car: CarGuess) -> CarGuess: ...  # katalog eşleme
    def links_model(self, car: CarGuess) -> bool: ...    # model sayfasına mı gidiyor
    def search_url(self, car: CarGuess) -> str: ...      # filtreli arama linki

# app/marketplaces/sahibinden.py  (+ data/catalog_sahibinden.yaml)

# app/llm/base.py
class VisionLLM(Protocol):
    def identify_car(self, frames: list[bytes], caption: str) -> CarGuess: ...

# app/llm/openai_compat.py   → OpenRouter ve diğer OpenAI uyumlu uç noktalar (önce bu)
# app/llm/anthropic_llm.py   → (sonra) Anthropic SDK, structured output (JSON şema)
```
- Seçim `.env`: `LLM_PROVIDER=openai_compat`, `LLM_MODEL=anthropic/claude-haiku-5.5`, `OPENAI_COMPAT_BASE_URL=https://openrouter.ai/api/v1`, `MARKETPLACE=sahibinden`.
- `CarGuess` ortak Pydantic şeması (marka, model, seri, varyant, yıl_min/max, kasa, renk, güven, alternatifler) — her iki taraf da yalnızca bunu konuşur.
  - `series` = kasa/nesil (G20, B8, IV). `variant` = motor/donanım (320i, 45 TFSI, Eco-G); yalnızca açıklamada veya araç üstünde yazıyorsa dolar.
- Düşünme miktarı `LLM_REASONING_EFFORT` ile seçilir (varsayılan `low`). Bazı modellerin kendi varsayılanı yüksek ve pahalıdır.
- Token ve maliyet, sağlayıcı nesnesine verilen `on_usage` geri çağrısıyla gelir (ayrıştırılamayan cevaplar dahil).
- Değerlendirme scripti (`scripts/eval_models.py`): aynı test setini farklı modellerle çalıştırıp doğruluk + istek başı maliyet tablosu çıkarır → model değişikliği veriyle karar verilir.

## Maliyet tahmini (Anthropic liste fiyatları)
| Model | Girdi / Çıktı ($/1M token) | Reel başı (~6 kare ≈ 5–6K girdi, ~0.5K çıktı) | 1.000 reel |
|---|---|---|---|
| Claude Sonnet 5.5 | $2 / $10 | ≈ $0.015–0.02 | ≈ $15–20 |
| Claude Haiku 5.5 | $0.10 / $0.50 | ≈ $0.001 | ≈ $1 |

Kare sayısı/çözünürlük ve `effort: low` ile maliyet ayrıca düşürülebilir. Model 1d'deki kıyaslamayla seçildi; yukarıdakiler liste fiyatı tahmini, ölçülenler "1d sonucu" tablosunda.

### Kıyaslanacak modeller (1d)
OpenRouter fiyatları, 2026-11-23 (kredi komisyonu hariç). Hepsi görsel alıyor ve JSON çıktısı destekliyor. Liste doğruluğa göre değil, farklı şirket ve fiyat olsun diye seçildi; hangisinin iyi olduğunu test söyler.

| Model | Girdi / çıktı ($/1M token) |
|---|---|
| `anthropic/claude-sonnet-5.5` | 2,00 / 10,00 |
| `google/gemini-4-hydrogen` | 1,50 / 7,50 |
| `qwen/qwen3.8-flash` | 0,15 / 0,47 |
| `anthropic/claude-haiku-5.5` | 0,10 / 0,50 |
| `openai/gpt-6-luna` | 0,10 / 0,50 |
| `z-ai/glm-5.3-flash` | 0,04 / 0,08 |

1. **Ön eleme:** altı model, 30 fotoğraf + puanlanan 8 reel (A ve B).
2. **Final:** plan en iyi 2 modeldi; ön elemede farklar 1 puan çıkınca (rastlantı düzeyi) proje sahibinin kararıyla Qwen dışındaki beş model girdi.
3. **Seçim:** her sette en iyiye 3 puandan yakın olanların en ucuzu. Gerçek maliyet API'nin döndürdüğü kullanımdan ölçülür; aynı istek için iki kez ödememek üzere sonuçlar kaydedilir.

**1b ölçümü (2026-11-23, 6 kare, `low`; doğruluk kıyası değil, açıklaması verilen A4 reelinde birer istek):** altısı da strict JSON şemayı kabul etti ve A4 dedi (açıklamada yazıyordu).

| Model | Süre | İstek başı maliyet |
|---|---|---|
| Sonnet 5.5 | 2,8–5,9 sn (5 istek) | ≈ $0,0145 |
| Gemini 4 Hydrogen | 4,9 sn | $0,0157 |
| Qwen 3.8 Flash | 23,8 sn (DM hedefi 10–20 sn) | $0,0012 |
| Haiku 5.5 | 3,2 sn | $0,0008 |
| GPT-6 Luna | 3,0 sn | $0,0007 |
| GLM 5.3 Flash | 2,6 sn | $0,0006 (liste fiyatının ≈ 3 katı; muhtemelen daha pahalı bir alt sağlayıcıya yönlendi, 1d'de bakılacak) |

### 1d sonucu (2026-11-23): varsayılan `anthropic/claude-haiku-5.5`
Ana ölçüt: bot doğru ilan sayfasına gidiyor mu (tahminin linki = etiketin linki). `low`, reelde 6 kare. Harcama ≈ $4,1; cevaplar `samples/eval/results.jsonl`'de (gitignore), yeniden puanlama ücretsiz.

| Model | Puan | Fotoğraf (108) | Zor fotoğraf (108) | Reel A (8) | Reel B (8) | Reel p90 | Reel başı |
|---|---|---|---|---|---|---|---|
| Sonnet 5.5 | 228/232 | 107 | 106 | 7 | 8 | 2,8 sn | $0,0145 |
| Gemini 4 Hydrogen | 226/232 | 105 | 105 | 8 | 8 | 5,3 sn | $0,0159 |
| **Haiku 5.5** | 222/232 | 104 | 103 | 7 | 8 | 5,8 sn | $0,0008 |
| GLM 5.3 Flash | 222/232 | 106 | 102 | 7 | 7 | 3,7 sn | $0,0006 |
| GPT-6 Luna | 198/232 | 104 | 79 | 7 | 8 | 4,4 sn | $0,0007 |
| Qwen 3.8 Flash | elendi | – | – | – | – | – | – |

- Haiku her sette toplamda birinci olan Sonnet'e 3 puandan yakın (en çok 2,8) ve 18 kat ucuz. Sınır az farkla geçildi: Sonnet'in bilip Haiku'nun bilemediği 7, tersi 1 örnek (p ≈ 0,07). Doğruluk maliyetten önemliyse `LLM_MODEL=anthropic/claude-sonnet-5.5`.
- Haiku'nun zayıf yeri: Egea Cross'a Egea diyor (3 fotoğrafın üçü), Togg ve Şahin'de ara sıra yanılıyor; nesil 69/75 (Sonnet 73/75).
- GLM: zor fotoğrafta ve Reel B'de 3 puandan geride. İstekleri 17 alt sağlayıcıya dağılıyor; 1b'de görülen fiyat farkı muhtemelen buradan.
- Qwen: `low`a rağmen cevap başına 8.000 token'a kadar yazıyor; 12 fotoğrafta 8,6–125 sn sürdü, 2 cevap token sınırında kesildi. 12 fotoğraftan sonra durduruldu (reellerde ölçülmedi).
- **Yıl filtresi:** Haiku'da güven ≥ 0,8 iken 94/94 doğru (Sonnet 120/123). Eşik 0,8 kaldı. Yalnızca fotoğraflarda ölçüldü.
- **Bulunan hata:** "Egea / seri: Cross" ve "Egea / varyant: Cross Hybrid" Egea sayfasına gidiyordu; eşleyici düzeltildi. Etkisi: Sonnet +2, GLM +1, diğerleri 0; seçim iki hâlde de aynı.
- Gemini Reel A'da herkesten 1 reel önde; 8 reelde bu fark yorumlanamaz.
- Reel A'da yedi araba reelinin üçünde model adı görüntüde okunuyor (M3, RS 7, G63; `text_in_video`). Kalan 4 araba + 1 arabasız reelde Gemini 5/5, diğerleri 4/5. Az video: kesin yüzde değil.
- Hashtag reelleri (sıralamaya girmez, 6+6): Sonnet, Gemini, Haiku, GLM 12/12; Luna 9/12.
- `commons_122872245` (dosya adı "Tofaş 131 Şahin") için beş modelin dördü 131, biri 132 dedi. Etiket kural gereği değişmedi.
- Bu oturumda istem değiştirilmedi. İleride değiştirilirse aynı set artık tarafsız sınav sayılmaz; yeni reel eklenmeli.

Puanlamada `series` ikincil ölçüttür ("Mk7" = "VII", "B9 facelift" ⊇ "B9"; kodlar `data/eval_cars.yaml` `series_aliases`, kaynak Wikipedia).

## Mimari
```
Instagram DM ──webhook──► FastAPI servis
                              │ 1. ig_reel: açıklama + link (video gelmiyor); image/video: dosya
                              │ 2. açıklama yetmezse video linkten çekilir (demo), 4–6 kare
                              │ 3. Vision LLM → JSON: marka, model, seri/kasa,
                              │    yıl aralığı, kasa tipi, renk, güven, alternatifler
                              │ 4. sahibinden kategori eşlemesi → arama linki
                              │ 5. Send API ile DM cevabı (metin + buton/link)
```
- Dil/stack: Python 3.12, FastAPI, httpx, ffmpeg, OpenRouter (vision için `anthropic/claude-haiku-5.5`; daha isabetlisi `anthropic/claude-sonnet-5.5`).
- Marka/model → sahibinden yolu: `data/catalog_sahibinden.yaml` (45 marka, 453 model, hepsi doğrulanmış; 2026-11-29). LLM serbest metin üretir, kod katalog girdisine eşler. Ayrıntı: "1c: sahibinden linkleri".
- Durum: SQLite (kullanıcı başına son tahmin, "1/2/3" seçimi için).
- Yerel geliştirme: ngrok/cloudflared tüneli ile webhook.

## Klasör yapısı
```
reels2sahibinden/
  app/main.py, config.py               # FastAPI webhook sunucusu; .env ve ortam ayarları
  app/bot.py, inbox.py                 # DM akışı; kuyruk, tekrar ve hız sınırları
  app/state.py, throttle.py            # seçenekler ve görülen mesajlar (SQLite); hız sınırı
  app/cli.py, pipeline.py, reply.py    # CLI; kare+açıklama → araba+link; cevap metni
  app/instagram/                       # api.py (Graph), webhook.py (imza, ayrıştırma), attachments.py
  app/reel_download.py                 # reel videosunu linkten çekme (yalnızca demo)
  app/media.py                         # dosya türü denetimi, ffmpeg kare çıkarma
  app/schemas.py                       # CarGuess, CarCandidate
  app/llm/                             # base.py, factory.py, openai_compat.py, parsing.py, prompt.py
  app/marketplaces/                    # base.py, factory.py, catalog.py, sahibinden.py
  data/catalog_sahibinden.yaml         # doğrulanmış marka/model → site yolu kataloğu
  data/eval_cars.yaml                  # fotoğraf değerlendirme seti listesi ve takma adlar
  scripts/                             # eval_models.py, evals/, measure_caption.py, fetch_*, check_instagram.py, azure_config.py
  tests/                               # birim testleri ve anonim webhook örnekleri (fixtures/)
  Dockerfile, .github/workflows/       # konteyner imajı ve CI test/yayın akışı
  README.md, PLAN.md, CLAUDE.md        # proje anlatımı, geliştirme günlüğü, çalışma kuralları
```

## Aşamalar (her satır = ayrı bir oturum, plan moduyla başlanır)
| # | Oturum | Bitti kriteri |
|---|---|---|
| 0 | Örnek reel toplama (manuel) | `samples/urls.txt` içinde 15–20 reel linki |
| 1a | İskelet + `CarGuess` + arayüzler + `media.py` (kare çıkarma) + `scripts/fetch_samples.py` | `pyproject.toml`, `pytest` yeşil, bir videodan kareler çıkıyor, örnekler indirilmiş |
| 1b | LLM katmanı: `openai_compat.py` (OpenRouter); `anthropic_llm.py` gerekirse sonra | Kareler + caption → `CarGuess` |
| 1c | sahibinden adapter + `catalog_sahibinden.yaml` | `CarGuess` → çalışan filtreli arama linki |
| 1d | CLI + `scripts/eval_models.py` | `python -m app.cli video.mp4` uçtan uca; ön eleme + final doğruluk/maliyet tablosu |
| 2a | Meta kurulumu (çoğu manuel) | Business hesap, Meta app, token'lar `.env`'de |
| 2b | Webhook + DM cevabı (akış: "2a sonucu") | Telefondan reel atınca cevap geliyor (yerel + tünel) |
| 2c | Seçim akışı ("1/2/3") + hata durumları | Kötü video, desteklenmeyen mesaj, zaman aşımında düzgün cevap |
| 3 | Yayına alma (Azure Container Apps) | Bot bilgisayar kapalıyken de çalışıyor |
| 4 | README, demo videosu | Portföy için hazır |

### Test seti
Hedef **gerçek reellerde** doğru araba. Cevapları model tahmini belirlemez (yapay zekâyı yapay zekâyla ölçmüş oluruz) ve proje sahibinin araba uzmanı olması gerekmez. Fotoğraflarla model eğitilmez, yalnızca sınav yapılır.

| Set | Yer | İçerik | Ne ölçer |
|---|---|---|---|
| Fotoğraf | `samples/commons/` | 108 fotoğraf, 30 model; `scripts/fetch_commons.py` + `data/eval_cars.yaml` | Model/istem kıyaslaması (marka, model, kasa) |
| Fotoğraf, zorlaştırılmış | `samples/commons_hard/` | Aynı fotoğrafların 4:5 dikey kırpılmış, küçültülmüş, karartılmış, hafif bulanık halleri | Reel koşullarına dayanıklılık |
| Reel | `samples/` | 20 reel (8'i puanlanır); `scripts/fetch_samples.py` | Gerçek kullanım (az video: kesin yüzde değil, fikir verir) |

- **Reelde iki ölçüm:** A) açıklama gizli, yalnızca kareler; B) kareler + açıklama. Videoda model adı yazıyla geçiyorsa işaretlenir (A'yı kopyalı yapar).
- **`label_source` (reel):** `caption` = açıklamada model yazıyor, puanlanır; `non_car` = araba yok, puanlanır; `hashtag` = yalnızca etiket, ayrı raporlanır; `null` = cevap yok, puanlanmaz. `verified: true` yalnızca ilk ikisinde.
- **Fotoğrafta** kategori ve dosya adı aynı arabayı söylemiyorsa fotoğraf alınmaz. Yıl yalnızca dosya adı yılla başlıyorsa yazılır.
- `null` alan puanlanmaz. Model eşleşmesinde `aliases` kabul edilir (ör. Egea = Tipo).
- **Yıldan emin değilse linke yıl filtresi konmaz** (1c): yanlış filtre ilanları gizler.
- Commons fotoğrafları reellerden nettir ve modeller eğitimde görmüş olabilir; ana puan iyimser çıkar. Bazı fotoğraflarda model adı araç üstünde yazılı olabilir.
- `samples/` gitignore'da. Yazar ve lisans bilgisi `samples/commons/labels.yaml`'da.
- Yeni reel eklenecekse: açıklamasında marka, model ve tercihen yıl yazanlar (gece/modifiyeli/detay çekimi de olsun).

Her oturumun sonunda: `reviewer` ajanıyla kontrol → Durum bölümünü güncelle → commit + push.

### 1c: sahibinden linkleri
- Yol marka + modelden türetilemez: SUV `arazi-suv-pickup-`, van `minivan-panelvan-` önekli; M3 "M Serisi" altında. Bu yüzden katalog tam yolu tutar.
- `verified: true` = yol (veya alt sayfası) arama motorunda Türkçe sahibinden adresi olarak görüldü veya tarayıcıda elle açıldı. `/en/` adresleri kanıt değildir. Doğrulanmamış veya katalogda olmayan model → marka sayfası; marka da yoksa `MarketplaceError`.
- Bir araba asla **başka** modele eşlenmez (Corolla Cross ≠ Corolla, Passat CC ≠ Passat); emin olunmazsa marka sayfası. Kendi sayfası olan model başka modele takma ad yapılmaz.
- Kasa, seri ve donanım linke girmez. Yıl filtresi: model sayfası + güven ≥ 0,8 + `year_min` + (`series` dolu veya tek yıl). Eşik 1d verisiyle doğrulandı. Parametre `a5_min`/`a5_max` (tarayıcıda denendi; `a5=2019-2022` biçimi de çalışıyor).
- sahibinden bot kontrolü gösteriyor; site otomatik açılmaz. Yeni yollar WebSearch ile ya da proje sahibinin tarayıcısında doğrulanır.

### 2a sonucu (2026-11-23): Meta kurulumu ve canlı deneme
Bot: profesyonel, herkese açık bir demo hesabı. Kurulum: kullanım senaryosu "Manage messaging & content on Instagram" → **API setup with Unified login** (yeni panelde Instagram login seçeneği çıkmadı). İşletme portföyü zorunlu, Facebook sayfası ve işletme doğrulaması istenmedi. API `graph.facebook.com/v27.0`; hesap `me/assigned_instagram_accounts` ile bulunur; izinler `instagram_basic`, `instagram_manage_messages`.

- **Webhook:** uygulama geliştirme modunda ve yayına alınmamışken gerçek DM'ler 1,6–2,4 sn'de geldi. İmza (`X-Hub-Signature-256`) `META_APP_SECRET` ile. Panelde webhook kaydına ek olarak hesap aboneliği yapıldı (`check_instagram.py --subscribe`).
- **Gelen içerik** (anonim örnekler `tests/fixtures/instagram/`; gerçek kayıtlar `samples/webhooks/`, gitignore'da):

| DM | Ek türü | Gelen | Video/görsel |
|---|---|---|---|
| Reel paylaşımı (3 deneme) | `ig_reel` | `title` = açıklama (ilkinde 1.679 karakter), `url` = `instagram.com/reel/…`, `reel_video_id` | Yok |
| Ekran görüntüsü (2 deneme) | `image` | `url` = `lookaside.fbsbx.com` | İndi (JPEG 1080×2340) |
| Ekran kaydı | `video` | `url` = `lookaside.fbsbx.com` | İndi (MP4 9 sn, 292×632) |

- **Reel videosuna resmî yoldan ulaşılamadı:** konuşma listesi mesajı veriyor ama eki vermiyor, mesaj kimliğiyle okuma 500 döndü, `reel_video_id` ile okuma reddedildi (kod 100). İndirmesi **açık** bir reel bulunamadığı için denenmedi; onda video gelip gelmediği bilinmiyor. Meta'nın 30 Temmuz 2026 tarihli `media_url` kısıtı (indirmesi kapalı veya lisanslı sesli içerik) olası neden, kanıtlanmadı.
- **Denenmemiş resmî ihtimaller:** indirmesi açık, lisanslı müziksiz bir reel (proje sahibinin kendi reeliyle denenebilir); `ig_post` (gönderi) paylaşımı, forumda CDN adresi verdiği yazıyor (doğrulanmadı). Business Discovery kullanıcı adı ve ek izin istiyor, webhook kullanıcı adı vermiyor. oEmbed kapak resmi vermiyor ve içeriği işlemeyi yasaklıyor.
- **Reel sayfasından araçla (yt-dlp) indirme** teknik olarak mümkün (`fetch_samples.py` 21 linkten 20'sini indirdi) ama resmî yol değil; riskleriyle birlikte yalnızca demo için seçildi (aşağıda).
- **Mevcut hatla deneme** (Haiku, dört istek ≈ $0,002): ekran görüntüsü (E63) ve ekran kaydı (Superb) doğru bilindi, ama ikisinde de model adı görüntüdeki açıklamada okunuyordu; görselden tanıma kanıtı sayılmaz. Yalnız açıklama da cevap üretti. Kısa açıklamada ("A4 Locked-In", #audi #a4) güven 0,45.
- **Başka bir servisle karşılaştırma:** aynı reeli videoya erişerek tanıyan bir servis görüldü; nasıl eriştiği bilinmiyor. Erişim seviyesinin (Advanced Access) payload'ı değiştirip değiştirmediği denenmedi.
- **2b akışı (proje sahibinin kararı, 2026-11-23):** kullanıcıdan ekran görüntüsü istenmez.
  1. Önce açıklamadan tanı; yeterliyse video hiç çekilmez. "Yeterli" eşiği 2b'de ölçümle seçilir (kısa açıklamada güven 0,45 çıktı).
  2. Yetmezse video bağlantıdan **girişsiz, çerezsiz** çekilir; kareler çıkınca silinir. Tek modül, `.env` ile açılır, varsayılanı kapalı, yalnızca demo ve test hesapları için. Yalnızca `https://www.instagram.com/reel/…` adresleri; boyut ve süre sınırı. Engellenirse düzgün mesaj.
  3. DM'ye doğrudan yüklenen fotoğraf ve videolar Meta'nın verdiği adresten alınır.
  - Riskler: Instagram kurallarına aykırı olabilir, engellenebilir, uygulama kısıtlanabilir, sunucuda (aşama 3) çalışmayabilir. Gerçek bir üründe video erişimi resmî yoldan, Meta ile iş birliğiyle gelmeli. Resmî video gelirse yalnızca bu modül değişir.
- **Uygulanabilirlik denemesi:** webhook'tan gelen üç reel linki ev bağlantısından girişsiz indi (3,3–6,9 sn, 2,7–4,9 MB); kare + Haiku 4,3–5,5 sn, toplam 7,6–11,9 sn (hedef 10–20 sn), üç istek ≈ $0,002. Açıklama gizliyken Mercedes-AMG GT (C192), Audi A4 (B9) ve arabasız UFC reeli doğru ayrıldı (marka ve model açıklamalarla uyumlu; nesil kontrol edilmedi, görüntüde yazı olup olmadığına bakılmadı).
- **Token:** 60 günlük erişim token'ı üretildi. Süresi dolmadan panelden yenisi üretilip `.env`'ye yazılır; süresiz/otomatik yenileme seçeneği 3. aşamada değerlendirildi.

### 2b sonucu (2026-11-23)
- **Gönderme çalışıyor:** `POST graph.facebook.com/v27.0/{ig-id}/messages`, "yazıyor" göstergesi (`typing_on`) aynı adreste. `{ig-id}` = webhook'taki `entry.id`. Uygulamada rolü görünmeyen kişisel hesaba test DM'i kabul edildi; belgede Standard Access'in yalnızca rolü olanlara gönderebildiği yazıyor, ikinci bir deneme hesabına da gitti (aşağıda).
- **Açıklama eşiği 0,70** (`CAPTION_MIN_CONFIDENCE`, `app/bot.py`). Haiku, kare yok, 23 açıklama × 3 istek, $0,018. Kural önceden sabitti: adaylar 0,60 / 0,70 / 0,80 / 0,85 / 0,90 / 0,95; yanlış model ya da etiketsiz reel kabul etmeyen en düşük adayın bir üstü.

| Eşik | Kabul (69 cevap) | Yanlış | Etiketsiz reel | Geçen etiketli reel (14) |
|---|---|---|---|---|
| 0,60 | 20 | 0 | 0 | 6 |
| **0,70** | 8 | 0 | 0 | 3 (her denemede değil) |
| 0,80 | 7 | 0 | 0 | 2 |
| 0,90 | 1 | 0 | 0 | 0 |

  - Haiku açıklamaya kareler olmadan temkinli güven veriyor; çoğu reelde video yolu çalışır. Az veri, kesin yüzde değil. Kapsam istenirse istem değişmeden 0,60 ölçülebilir (bu veride yanlışı yok, ama aynı veriden seçilmiş olur).
- **Webhook:** hemen 200 dönülür, iş kuyrukta (2 işçi, 20 bekleyen); aynı `mid` bir kez; gönderen başına 10 dk'da 10 mesaj. Bellekte tutulur, yeniden başlatınca sıfırlanır (2c'de değişti).
- **Video çekme** yalnızca `REEL_DOWNLOAD_SENDERS` (`.env`, virgüllü Instagram kimlikleri) için; boşsa kapalı. Kimlik webhook kaydındaki `sender.id`.
- **Mesaj göndermeden deneme** (2a kayıtları, gerçek LLM ve gerçek indirme): açıklama yolu 2,6 sn, açıklama + video 8,2–13,2 sn, yüklenen fotoğraf/video 3,4–7,9 sn. Üç reel, bir ekran kaydı, iki ekran görüntüsü; arabasız iki örnekte "bulamadım".
- **Telefonla deneme** (yerel + tünel, doğruluğu proje sahibi söyledi): hepsi 5–14 sn (yuvarlanmış), hedef 10–20 sn.

| DM | Video çekme | Cevap | Süre |
|---|---|---|---|
| Açıklamasında RS7 yazan reel | kapalı | Doğru (güven %75, video gerekmedi), linkler açıldı | 10,2 sn |
| Model adı yazmayan araba reeli | kapalı | "videoya da ulaşamadım" | 6,7 sn |
| Aynı reel | açık | Doğru | 14,3 sn |
| Arabasız reel | kapalı / açık | "videoya da ulaşamadım" / "araba bulamadım" | 6,4 / 11,8 sn |
| Yüklenen video (Superb) | kapalı (gerekmiyor) | Doğru, link açıldı | 13,0 sn |
| Arabasız fotoğraf | açık (gerekmiyor) | "araba bulamadım" | 5,1 sn |
| İkinci hesap: açıklamasında RS7 yazan reel | o hesap listede değil | Doğru (güven %60) | 4,6 sn |

  - "Yazıyor" göstergesi cevabı bekletiyordu, ayrı iş parçasına alındı (tablodaki açık satırlar ve fotoğraf sonrası). Mesajı Meta'nın kabulü 1,6–3,5 sn.
  - İkinci hesap yeni açılmış bir deneme hesabı; uygulamada rol verilmedi (proje sahibi söyledi); cevap gitti. Yabancı birinin hesabı denenmedi.
  - **Açıklamada model yazarken düşük güven:** RS7 yazan açıklamalarda kare olmadan (telefondakilerle aynı reel olup olmadığı bilinmiyor) ölçümde 0,70 / 0,60 / 0,60, telefonda 0,60 ve 0,75 geldi. Güven modelin kendi tahmini ve istekten isteğe oynuyor; istem, açıklamanın şaka veya etiket listesi olabileceğini söylüyor. Yüzde kullanıcıyı yanıltıyor: 2c'de açıklamadan gelen cevapta yüzde yerine kaynak yazmak ("Açıklamaya göre") düşünülecek.
  - Telefonda denenmeyen: arabalı fotoğraf (2a kaydıyla mesajsız denendi).
- **Eksik görülen:** AMG GT katalogda yok, marka sayfasına gidiyor; alternatifler aynı linki tekrarlıyor (ikisi de 2c'de düzeltildi).
- Cevap düz metin, en çok 1000 bayt, sonunda "Otomatik tahmindir, yanlış olabilir." (Meta otomatik hizmet olduğunun belirtilmesini öneriyor). Meta 5 sn içinde 200 bekliyor; bir saat başarısız kalırsa abonelik kapanıyor (`check_instagram.py --subscribe` ile açılır).

### 2c sonucu (2026-11-24)
- **Seçim akışı (proje sahibinin kararı):** ilk tahmin ve link hemen gider. Güven < 0,70 ise (`CHOICES_BELOW`, `app/reply.py`) altına numaralı seçenekler ve 1/2/3 düğmeleri (hızlı yanıt) eklenir. Numara yazılınca ya da düğmeye basılınca o aracın linki gelir. Diğer metinlere ve açılamayan eklere kısa yardım cevabı gider (kişi ve tür başına 10 dk'da bir); metin için LLM çağrısı yok.
- **Dayanak** (kayıtlı 1d Haiku cevapları, 242 arabalı cevap, çoğu fotoğraf; eşik aynı veriden görüldü, kesin değil):

| Güven | Cevap | İlk tahmin doğru | Yanlışken doğru araba seçeneklerde |
|---|---|---|---|
| < 0,70 | 17 | 13 | 2 / 4 |
| ≥ 0,70 | 225 | 219 | 0 / 6 |

  - Seçenekler yanlışların çoğunu düzeltmiyor (10'da 2). Asıl çare kullanıcının araba adını yazabilmesi olur; yeni özellik, yapılmadı.
- Açıklamadan gelen cevapta yüzde yerine "Açıklamaya göre: …". Aynı sayfaya giden ve linksiz seçenekler gösterilmez; seçilen araca yıl filtresi konmaz.
- **Durum** (`app/state.py`, SQLite, `STATE_FILE`, varsayılan `state.sqlite`): kişi başına son seçenekler ve görülen mesaj kimlikleri, 24 saat sonra silinir. Her yeni reel/fotoğraf/video eski seçenekleri siler; işlenemese bile (numara eski arabaya gitmesin). Kuyruk ve hız sınırı bellekte: kapanırken bekleyen mesaj cevapsız kalır.
- **Sınırlar:** reel/fotoğraf/video kişi başına 10 dk'da 10, diğerleri 20. Sınırı aşana ya da kuyruk doluyken bir kez haber verilir (toplam 10 dk'da 20 uyarı).
- **Süreler:** LLM isteği tekrarlar dahil 30 sn (yalnızca botta; CLI ve ölçüm betiklerinde toplam sınır yok), kareler 20 sn, reel indirme 20 sn; 30 sn geçtiyse video denenmez; 20 sn'de "hâlâ bakıyorum". yt-dlp'nin sayfa okuma kısmı yalnızca soket sınırına (10 sn) tabi.
- **Ayrı mesajlar:** okunamayan dosya, çok büyük/uzun dosya, çok büyük/uzun reel, zaman aşımı, genel hata. `max_filesize` kaldırıldı: yt-dlp dosyayı hata vermeden atlıyordu; 50 MB sınırı indirme sırasında denetleniyor.
- Gönderme yalnızca bağlantı hiç kurulamadıysa bir kez tekrarlanır.
- **Katalog:** Mercedes AMG GT eklendi (arama sonucunda `sahibinden.com/mercedes-benz-amg-gt/hybrid`, Türkçe sayfa; tarayıcıda açılmadı). Renault Taliant için adres bulunamadı, marka sayfasında kalıyor.
- **LLM süresi oynak:** iki istek 15–16 sn, bir CLI denemesi toplam 27,6 sn sürdü; hemen sonraki sekiz istek 1,2–4,0 sn (eski ve yeni kod aynı). Neden bulunamadı.
- **Mesaj göndermeden deneme:** gerçek sunucu ve imzalı webhook'larla seçim, tekrar, yardım, sel, yeniden başlatma; boşluk damlatan sahte LLM sunucusu sınırda kesildi. Webhook cevabı 55–94 ms (ilk istek 265 ms).
- **Telefonla deneme** (doğruluğu proje sahibi söyledi, süreler logdan):

| DM | Cevap | Süre |
|---|---|---|
| Açıklamasında model yazan reel (logda iki reel) | Doğru dendi (biri için); açıklama yetmedi, videodan geldi | 19,7 ve 15,8 sn |
| Belirsiz fotoğraf (iki kez) | 2 ve 3 seçenek; ilkine "doğru" dendi, ikincisinin tahmini ayrıca sorulmadı | 8,6 ve 10,8 sn |
| `1`, `2` | Doğru linkler | 2,8–3,9 sn |
| Sunucu yeniden başlatıldıktan sonra `1`, `2` | Seçenekler hatırlandı | 2,8 ve 3,2 sn |
| İki kez "merhaba" | Bir yardım cevabı | 3,0 sn |
| Sesli mesaj, gönderi | "Bunu açamıyorum" (ek türleri `audio`, `ig_post`) | 2,9 ve 1,8 sn |
| 50 MB'ı aşan reel (araba yok) | Önce "ulaşamadım"; düzeltmeden sonra "çok uzun ya da büyük" | 6,8 ve 7,3 sn |

  - Telefonda görülmeyen: "Açıklamaya göre" metni, 3 dakikadan uzun **yüklenen** video, yavaşlık ve sınır uyarıları (testlerde var). Düğmeye dokunma ayrıca doğrulanmadı (proje sahibi numarayı yazdığını söyledi); düğmeli mesajı API kabul etti.
  - Bu hesap video listesinde olduğu için reeller videoya kadar gidiyor; süreler hedefin (10–20 sn) üst yarısında.
  - `ig_post` artık logda görünüyor ama içinde ne geldiği incelenmedi.

### 3 sonucu (2026-11-26)
- **Platform: Azure Container Apps**, Azure for Students kredisiyle ($100, 26.11.2027'ye kadar; kart yok, kredi bitince hizmet durur, fatura gelmez).
  - İlk seçim Heroku'ydu (öğrenci paketinde ayda $13 kredi). Kart doğrulaması geçmedi. Fly.io kart istiyor, Render'ın ücretsiz katmanı uyuyor (Meta 5 sn bekliyor).
  - Öğrenci teklifinde B1s sanal makine ayda 750 saat ücretsiz; bakım (güncelleme, SSH, HTTPS) ve 1 GB bellek yüzünden Container Apps seçildi (proje sahibinin kararı).
- **Ayar:** Consumption, tek kopya (min = max = 1), 0,25 vCPU / 0,5 GiB. Tahmini ≈ $4–5/ay (boşta ücreti, aylık ücretsiz kota düşülünce; fiyat hesaplayıcısıyla doğrulanacak). Cost Management'ta aylık $10 bütçe uyarısı.
- **İmaj:** `Dockerfile` (python:3.12-slim + ffmpeg + yt-dlp, root olmayan kullanıcı, editable kurulum: katalog kaynak ağacına göre bulunuyor; `STATE_FILE=/tmp/state.sqlite`), `.dockerignore` (`.env` imaja girmez). GitHub Actions (`.github/workflows/image.yml`) `main`'e push'ta test edip `ghcr.io/janberkcetgin/reels2sahibinden:<sha>` iter; Azure Container Registry ≈ $5/ay olduğu için kullanılmadı. Azure çekmek için `read:packages` PAT kullanıyor.
- **Deploy elle** (`az containerapp update --image ...`): Actions'a Azure kimliği verilmedi (öğrenci hesabının kısıtları; denenmedi).
- **Ayarlar:** `HOST`/`PORT` artık ayar (`app/config.py`). `.env`'den kopyalama `scripts/azure_config.py`: dört sır Container App sırrı olur (`AD=secretref:ad`), gerisi düz değişken; değer yazdırmaz, özel karakterli değeri reddeder.
- **Durum kalıcı değil (kabul edildi):** disk geçici; yeniden başlatma ve her deploy'da seçenekler ve görülen mesaj kimlikleri sıfırlanır. Kapanışta 30 sn tanınıyor; LLM sınırı da 30 sn, kenardaki bir cevap kesilebilir.
- **Token yenileme:** Meta belgelerine göre işletme portföyündeki **System User** token'ı süresiz olabilir ve `instagram_manage_messages` destekleniyor; bu kurulumda (Unified login, `me/assigned_instagram_accounts`) denenmedi. Denenmesi mantıklı; çalışırsa yalnızca `IG_ACCESS_TOKEN` sırrı değişir. Denenmezse süre bitmeden panelden yeni token üretilip `azure_config.py` ile yazılır.
- **Kurulum:** tek kaynak grubu, bir Container Apps ortamı ve bir uygulama (`germanywestcentral`); imaj `ghcr.io/janberkcetgin/reels2sahibinden`. cmd'de `;` ile birleştirilen komutlar çalışmadı, `Microsoft.OperationalInsights` sağlayıcısı ayrıca kaydedildi. Meta panelinde webhook doğrulaması ilk denemede adres yanlış yazıldığı için (`https://https://…//webhook`) reddedildi, düzeltince geçti; `check_instagram.py` üçü de OK.
- **Bilgisayar kapalıyken telefonla deneme** (proje sahibi "çalışıyor" dedi; tek tek doğruluk sorulmadı, süreler ve maliyet Azure logundan):

| DM | Yol | Süre | LLM maliyeti |
|---|---|---|---|
| Reel | açıklama yetmedi → video **Azure'dan indi** | 19,5 sn | $0,0003 + $0,0007 |
| Fotoğraf | yüklenen dosya | 7,8 sn | $0,0006 |
| Reel | açıklama yetmedi → video indi | 18,1 sn | $0,0002 + $0,0008 |

  - Reel indirme veri merkezi IP'sinden de çalıştı (iki reel); Instagram ileride engelleyebilir, o zaman "videoya ulaşamadım" gider.
  - Reel süreleri hedefin (10–20 sn) üst sınırında; evdeki 2c ölçümüyle (15,8–19,7 sn) aynı aralıkta.
- **Maliyet:** Cost Management'ta bir günlük harcama $0,19 (proje sahibi baktı, 2026-11-28) → ayda ≈ $5,7, $100 kredi ≈ 17 ay; 12 aylık kredi süresine yetiyor. Tek günlük ölçüm, birkaç gün sonra tekrar bakılabilir.
- Denenmemiş: yeniden başlatma sonrası davranış, numara seçimi (`1`) sunucuda, bellek metriği (0,5 GiB), bütçe uyarısının kurulup kurulmadığı.

### Katalog genişletme (2026-11-27)
- **Neden:** açıklamasında "Audi R8" yazan reel Audi'nin genel sayfasına gitti; R8 katalogda yoktu. Katalog 1c'de çok ilanı olan modellerle ve test setiyle sınırlıydı (41 marka, 214 model, 36'sı doğrulanmamış); reellerde sık görülen spor/lüks modeller eksik kalmıştı.
- **Marka sayfası uyarısı:** link modelin değil markanın sayfasına gidiyorsa cevapta "<model> için ayrı sayfa bulamadım, tüm <marka> ilanları:" yazıyor (`Marketplace.links_model`, `ReelResult.model_page`, `app/reply.py`). Numaralı seçenekten gelen cevapta yok (seçenekler SQLite'ta ad + link olarak duruyor).
- **Aşama 1 (spor/lüks):** `catalog-builder` ajanı WebSearch'le (yalnızca sahibinden.com sonuçları, `/en/` kanıt değil) 61 model ve Rolls-Royce'u ekledi, 26'sını doğruladı; R8 ayrıca ana oturumda arandı. Ajanın doğrulayamadıkları: Audi ve BMW'deki 15 sayfa proje sahibinin ekran görüntüleriyle (adres çubuğu + sayfa yolu), kalan 51 giriş ve yeni markalar (Bentley, Aston Martin, McLaren) proje sahibinin tarayıcıda tek tek açmasıyla ("hepsi açılıyor"). Bir model sayfası açıldıysa üstündeki marka sayfası da (ör. `arazi-suv-pickup-mazda`) var sayıldı.
- **Doğrulama yöntemi:** sahibinden bot koruması kullandığı için siteye otomatik erişim yapılmaz ("site otomatik açılmaz" kuralı geçerli); tüm yollar yalnızca arama sonuçları ve proje sahibinin kendi tarayıcısında elle açmasıyla doğrulandı.
- 812 GTS'ten 812 Superfast/Competizione, 458 Spider'dan 458 Italia takma adları çıkarıldı (kendi sayfaları olabilir, doğrulanmadı).
- **Sonuç:** 45 marka, 278 model, doğrulanmamış giriş yok. McLaren'ın yalnızca marka sayfası var. `eval_models.py --report-only` puanları değişmedi.
- **Aşama 2 (çok satılan markalar):** ajan 20 markaya 84 model ekledi, 26'sını aramayla doğruladı; kalan 58'i proje sahibi tarayıcıda açtı (sayfa yolunda modelin adı görünmeli). Düzeltmeler proje sahibinin ekran görüntülerinden: Fiat 500'ün kendi sayfası yok, grup sayfası `fiat-500-ailesi` (500C ve 500L de altında); Peugeot 408 `arazi-suv-pickup-peugeot-408` (eski sedan 408'in ayrı sayfası açılmadı); Dacia Spring `arazi-suv-pickup-dacia-spring`. Chery Tiggo 4 Pro sahibinden'de yok, çıkarıldı. Açılan model sayfalarının üstündeki Opel/Toyota van ve Togg binek sayfaları eklendi.
- **Sonuç (iki aşama):** 45 marka, 361 model, doğrulanmamış giriş yok; `eval_models.py --report-only` puanları değişmedi.
- **Telefonla deneme** (Azure): R8 reeli ve bir Bentley reeli; proje sahibi ikisinin de doğru linke gittiğini söyledi.
- **Aşama 3 (2026-11-29, eşleşme + genel kontrol):** proje sahibinin attığı AMG GT reeli model sayfasına gitmedi. AMG GT katalogda doğrulanmış duruyordu; sorun eşleşmedeydi: Haiku açıklamadan bazen `make: Mercedes-AMG, model: GT` veriyor, "AMG" marka alanında kaldığı için model bulunmuyordu (açıklamayla canlı denendi, 6 açıklamadan 1'i). Düzeltme `Make.find_model`'de: marka alanındaki alt marka (markanın asıl adında olmayan kelimeler: Mercedes-**AMG**, **Range** Rover) önce model adının önüne, sonra tam marka adıyla denenir. `AMG` ve `Maybach` marka takma adı oldu.
  - Genel kontrol: `samples/eval/` altındaki tüm kayıtlı LLM tahminleri (ana + alternatifler) katalogdan geçirildi, model sayfasına gitmeyenler çıkarıldı. Doğrulanmış sayfalara takma ad eklendi: Mercedes `C`/`E`/`S`/`A`/`G`, `G Serisi AMG` vb., AMG GT `4-Door`/`Black Series`/`63 S E Performance`, Qashqai `Rogue Sport`, Chery marka takma adı `Omoda`.
  - Eksik modeller: 92 model sahibinden'in yol düzenine göre tahminle eklendi; proje sahibi hepsini tarayıcıda açtı. Açılmayan 10'u çıkarıldı (BMW Z3, Kia Soul, Mercedes V Serisi ve Sprinter van yolları, Nissan 370Z ve Leaf, Renault 5 E-Tech, Megane E-Tech SUV yolu, `volkswagen-cc`, `volkswagen-up`); kalan 82'si doğrulandı (ör. Supra, GT-R, Beetle, Kadett, Renault 12/9/19, Jimny, Mercedes B/CLK/SLK/CLE/EQ, BMW 6 Serisi/i3/i7). Belirsizlerden i20 N, e-208 ve Tiggo 8 Pro Max'in kendi sayfası açıldı, ayrı model oldu; `dacia-logan-mcv` açılmadı, Logan MCV Logan'ın takma adı. Purosangue açıldığı için Ferrari'ye `arazi-suv-pickup-ferrari` sayfası eklendi.
  - Açılmayan 10'un 8'inin doğru adresini proje sahibi sitede tıklayarak buldu: `bmw-z-serisi-z3`, `arazi-suv-pickup-kia-soul` (verilen `...-soul-1.6-crdi` motor sayfası, üstü alındı), `minivan-panelvan-mercedes-benz-v-class`, `ticari-araclar-minibus-midibus-mercedes-benz-sprinter` (yeni bölüm türü `bus`, Mercedes'e `ticari-araclar-minibus-midibus-mercedes-benz` sayfası), `nissan-370-z`, `renault-megane-e-tech`, `volkswagen-vw-cc`, `volkswagen-up-club` (verilen `...-up-club-e-up`, üstü alındı). Nissan Leaf ve Renault 5 E-Tech sahibinden'de yok.
- **Cadillac (2026-12-05):** proje sahibi bir Cadillac reelinde linkin gelmediğini fark etti; marka katalogda yoktu. 19 tahmini adresi tarayıcıda açtı. Eklenenler: `cadillac` ve `arazi-suv-pickup-cadillac` sayfaları, CTS, CT5, CT6, STS, BLS, Seville, DeVille, Eldorado, Fleetwood, Escalade, SRX, XT5. Açılmayanlar (ATS, CT4, XT4, XT6, Lyriq) sahibinden'de yok. Sonuç: 46 marka, 465 model.
  - Katalogda olmayan markalar (Alpine, Lexus, Lada, Geely, Haval vb.) eklenmedi: açılmayanlar az bilinen markalardı, proje sahibi gerek görmedi.
  - Yapılmadı: Fiat 131/Şahin gibi başka markadaki (Tofaş) sayfaya gitmesi gereken adlar; testler model yolunun kendi markasının altında olmasını istiyor. Renault Duster (Türkiye'de Dacia) aynı nedenle eklenmedi.

### Gönderi (`ig_post`) sonucu (2026-11-27)
- **Gelen içerik** (Azure'da yalnızca yapı logu, değer yazılmadan; proje sahibinin kararı): `ig_post` payload'u `ig_post_media_id`, `title` = açıklama, `url` = `lookaside.fbsbx.com` (Meta CDN). Çok görselli (carousel) gönderi de tek ek ve tek adres veriyor. Video gönderisi `ig_reel` olarak geliyor.
  - Yapı logu kaldı: desteklenmeyen eklerde log satırına alan adları, türler, uzunluklar ve yalnızca Meta sunucu adları yazılır (`attachment_shape`, `app/instagram/webhook.py`).
- **Akış** (`MessageKind.POST`, `app/bot.py` `_answer_post`): Meta görseli zaten resmî ve hızlı verdiği (ve Haiku'nun açıklamadan tek başına neredeyse hiç 0,70'i geçemediği) için önce görsel `download_attachment` ile indirilir, `sniff_kind` ile denetlenir ve görsel + açıklama tek LLM çağrısında gider (herkese açık, `REEL_DOWNLOAD_SENDERS` kısıtı yok). Görsel gelmezse açıklamaya düşülür; yine sonuç yoksa "görsele de ulaşamadım". Linkten çekme yok (proje sahibinin kararı).
- **Telefonla deneme** (Azure; doğruluğu proje sahibi söyledi, süreler logdan):

| DM | Yol | Cevap | Süre | LLM maliyeti |
|---|---|---|---|---|
| Tek fotoğraflı gönderi | açıklama yetmedi → görsel | Doğru | 5,4 sn | $0,0002 + $0,0004 |
| Üç fotoğraflı gönderi | açıklama yetmedi → görsel | Doğru | 7,8 sn | $0,0002 + $0,0006 |
| Açıklamasında model yazan gönderi | açıklama yine yetmedi (güven < 0,70) → görsel | Doğru | 5,2 sn | $0,0003 + $0,0004 |
| Arabasız gönderi | açıklama yetmedi → görsel | "araba bulamadım" (doğru) | 4,8 sn | $0,0002 + $0,0004 |

  - Carousel'de adresin hangi görsele gittiği (ilk mi, kapak mı) bakılmadı; bu denemede doğru cevaba yetti.
  - Telefonda açıklama yoluyla (görsel indirilmeden) biten gönderi görülmedi: Haiku açıklamaya kareler olmadan temkinli güven veriyor (2b'deki gibi); testlerde var.

### 4 sonucu (2026-11-28 – 2026-11-29)
- **README** (İngilizce, üstte Türkçe özet): okuyucunun gözünden yazıldı; ne yaptığı, cevap örneği (`app/reply.py`'den, LLM'siz), akış, mühendislik kararları, kurulum. Ölçüm ayrıntısı burada kalıyor, README tek cümleyle anıyor. `LICENSE` MIT.
- **Demo:** proje sahibinin hazırladığı 20 sn'lik canlandırma (ekran kaydı değil; cevap gerçek tanıyıcının bu fotoğraftaki çıktısı, fotoğraf Commons CC0) kırpılıp `docs/demo.gif` oldu (420 px, 12 fps, 4,3 MB); kaynaklar `brag-output/` (gitignore).
- **Güvenlik kontrolü:** repodaki dosyalarda token kalıbı, `.env`, `samples/`, `state.sqlite` yok; fixture'lardaki kimlikler sahte; public repo temiz geçmişle yayınlandı.
- **`REEL_DOWNLOAD_SENDERS=*` (proje sahibinin kararı, 2026-11-29):** tek başına `*` reel videosunu her gönderen için çeker (`Settings.reel_download_everyone`; `*` sayılarla karışırsa `ConfigError`; açılışta "open to every sender (demo)" uyarısı; `azure_config.py` `*`'ı yalnızca bu ayarda kabul ediyor). Neden: gönderen kimlikleri bota yazılmadan bilinemiyor ve loglanmıyor, demoyu deneyecek kişiler tek tek listeye eklenemez. Riskler: girişsiz indirme Instagram kurallarına aykırı olabilir, uygulama ya da hesap kapatılabilir; Instagram veri merkezi IP'lerini engelleyebilir (o zaman bot açıklamaya döner). README bunu açıkça yazıyor. **Demo dönemi bitince değer tekrar kendi kimliğine indirilecek.**
- **Bağlantısız hesapla canlı deneme (2026-11-29):** Azure'da demo açıkken, botu takip etmeyen ve geliştirici hesabıyla bağı olmayan bir kullanıcının hesabından gerçek araba reelleri gönderildi; bot doğru marka/model ve ilan linkleriyle yanıt verdi.

## İleride dikkat edilecekler
- **Meta App Review:** geliştirme modunda geliştirici hesabıyla bağı olmayan kullanıcıların da DM gönderip yanıt alabildiği canlı denemede doğrulandı; ancak herkese açık üretim yayını için Meta belgelerine göre yayına alma, `instagram_manage_messages` için Advanced Access (App Review + işletme doğrulaması) ve gizlilik politikası gerekir.
- **Barındırma maliyeti:** yayına almada aylık birkaç $ + LLM kullanımı.

## Doğrulama
- Birim: örnek webhook JSON'larıyla parse testleri; katalog eşleme testleri (ör. "bmw 3 series g20 320i" → doğru slug).
- Uçtan uca: test hesabından demo hesabına gerçek bir araba reel'i DM'le → 10–20 sn içinde doğru marka/model ve çalışan sahibinden linki gelmeli.
- Doğruluk: puanlanan reellerde (A ve B) ve fotoğraf setinde marka/model doğru oranı ≥ %80 hedef; setler ayrı raporlanır.

## Durum
- [x] Planlama ve kararlar
- [x] Proje kurulumu: git, .gitignore, CLAUDE.md, .env.example, Sonnet ajanları (.claude/agents/)
- [x] GitHub reposu (public): janberkcetgin/reels2sahibinden
- [x] 0 Örnek reel linkleri toplama (proje sahibi)
- [x] 1a İskelet + arayüzler + kare çıkarma + örnek indirme scripti (21 linkten 20'si indi; etiketler kaynağa bağlandı, elle onay gerekmiyor)
- [x] 1a+ Wikimedia Commons fotoğraf test seti (108 fotoğraf)
- [x] 1b LLM katmanı: `openai_compat.py`, `factory.py`, `config.py` (OpenRouter'da altı model denendi; `anthropic_llm.py` yazılmadı)
- [x] 1c sahibinden adapter + katalog (45 marka, 453 doğrulanmış model; ilk sürüm 41 marka / 212 modeldi, 2026-11-27–29 arasında genişletildi)
- [x] 1d CLI (`app/cli.py`, `pipeline.py`, `reply.py`) + model kıyaslaması; varsayılan Haiku 5.5
- [x] 2a Meta kurulumu (token'lar `.env`'de, gerçek DM webhook'a ulaştı; reel videosu gelmiyor, 2b akışı "2a sonucu"nda)
- [x] 2b Webhook + DM cevabı (`app/main.py`, `bot.py`, `inbox.py`, `instagram/`, `reel_download.py`; telefondan iki hesapla denendi)
- [x] 2c Seçim akışı + hata durumları (`state.py`, `throttle.py`; telefonda denendi, görülmeyenler "2c sonucu"nda)
- [x] 3 Yayına alma (Azure Container Apps; bilgisayar kapalıyken reel ve fotoğrafa cevap verdi, reel indirme sunucudan da çalıştı; günlük maliyet ≈ $0,19 ölçüldü, bellek metriği henüz ölçülmedi)
- [x] Gönderi (`ig_post`) desteği: resmi CDN görseli + açıklama tek LLM çağrısında, görsel yoksa açıklamaya düşüş (telefonda tek ve çok görselli gönderiyle denendi)
- [x] 4 README, demo GIF, LICENSE ve bağlantısız hesapla canlı demo doğrulaması
