# reels2sahibinden

Instagram'da görülen bir araba reel'i botun hesabına DM'den atılır. Bot arabayı tanır (marka, model, seri, yıl aralığı) ve ilan sitesinde filtreli bir arama linki döner. Ayrıntılı plan ve aşamalar: [PLAN.md](PLAN.md).

## Değişmez kararlar
- **Scraping yok.** sahibinden.com veya başka bir siteden ilan verisi kazınmaz. Bot sadece filtreli arama **linki** üretir.
- **Platformdan bağımsız:** her ilan sitesi `app/marketplaces/` altında bir adapter ve `data/catalog_<site>.yaml` katalogdur. Çekirdek kod belirli bir siteyi bilmez. İlan sitesi `app/marketplaces/factory.py` (`create_marketplace()`) ile kurulur. Katalogda yalnızca `verified: true` yollara link verilir; yeni yol eklerken site otomatik açılmaz (PLAN.md "1c: sahibinden linkleri").
- **Modelden bağımsız:** LLM çağrıları sadece `app/llm/` içindeki `VisionLLM` arayüzünden geçer. Sağlayıcı ve model `.env`'den seçilir (`LLM_PROVIDER`, `LLM_MODEL`); ayarlar yalnızca `app/config.py` (`load_settings()`) üzerinden okunur, LLM `app/llm/factory.py` (`create_llm()`) ile kurulur. Varsayılan: OpenRouter (`openai_compat`) üzerinden `anthropic/claude-haiku-5.5` (1d ölçümüyle seçildi). Doğrudan Anthropic bağlantısı (`LLM_PROVIDER=anthropic`) seçenek olarak düşünüldü, henüz yazılmadı.
- **Ortak veri tipi:** katmanlar arasında yalnızca `app/schemas.py` içindeki `CarGuess` (Pydantic) konuşulur. `series` = kasa/nesil, `variant` = motor/donanım.
- **Instagram ve medya güvenliği:** Unified login, `graph.facebook.com`, webhook imzası `META_APP_SECRET`. Paylaşılan reelde yalnızca açıklama ve bağlantı geliyor, video gelmiyor (PLAN.md "2a sonucu"). Bot akışı (`app/bot.py`): reelde önce açıklamadan tanır (`CAPTION_MIN_CONFIDENCE`, ölçümle seçildi), yetmezse yalnızca `app/reel_download.py` üzerinden ve `REEL_DOWNLOAD_SENDERS` izinli gönderenler için videoyu girişsiz çeker (varsayılanı boş/kapalı, yalnızca demo); gönderide (`ig_post`) Meta'nın verdiği resmi görsel + açıklama tek LLM çağrısında gider (herkes için, görsel yoksa açıklamaya düşer). İndirilen dosya ffmpeg'den önce `sniff_kind` ile denetlenir.
- **Seçim akışı ve süre sınırları:** güven < 0,70 ise numaralı seçenekler (`CHOICES_BELOW`, `app/reply.py`); son seçenekler ve görülen mesaj kimlikleri `app/state.py`'de (SQLite, 24 saat). Yeni reel/fotoğraf/video eski seçenekleri siler. Süre sınırları `app/bot.py`'de; LLM'in toplam sınırını yalnızca bot verir.
- **Gizlilik ve sırlar:** günlüğe gönderen kimliği, açıklama, mesaj metni, araba adı veya adres yazılmaz. Sırlar (API anahtarları, Meta token'ları) sadece `.env` içinde (sunucuda Container App sırlarında) durur; asla commit'lenmez, loglanmaz, koda gömülmez.

## Yayın ve demo durumu
- **Barındırma:** Azure Container Apps, tek kopya (`min = max = 1`, kuyruk bellekte). İmajı GitHub Actions derleyip GitHub Container Registry'ye iter (`.github/workflows/image.yml`); Azure'a deploy elle `az` ile yapılır.
- **Durum ve ayarlar:** disk geçicidir (`STATE_FILE=/tmp/state.sqlite`, yeniden başlatmada sıfırlanır; PLAN.md "3 sonucu"). Sunucuda ayarlar `.env`'den değil Container App ortam değişkenleri ve sırlarından gelir.
- **Demo reel indirme:** `REEL_DOWNLOAD_SENDERS=*` tek başına herkes demek; yalnızca kısa demo dönemi için açılır, demo bitince tekrar kısıtlanır.

## Stack
Python 3.12, FastAPI, httpx, Pydantic, ffmpeg (sistemde kurulu olmalı), OpenRouter (OpenAI uyumlu API), pytest.

## Komutlar
- Kurulum: `uv venv --python 3.12` → `uv pip install -e ".[dev,samples,demo]"` → `.venv\Scripts\activate`
- ffmpeg: `winget install --id Gyan.FFmpeg.Essentials -e` (sonra terminali yeniden aç; PATH'te değilse `FFMPEG_BIN_DIR`)
- Test: `pytest` (ffmpeg bulunamazsa gerçek video testleri atlanır)
- Lint: `ruff check .` (CI'da testlerden önce çalışır)
- Örnek indirme: `python scripts/fetch_samples.py` (tekrar çalıştırmak güvenli, var olan etiketleri değiştirmez)
- Fotoğraf test seti: `python scripts/fetch_commons.py` (Wikimedia Commons, ~10 dk; liste `data/eval_cars.yaml`)
- Gerçek LLM testi (küçük ücretli): `pytest -m live`
- CLI: `python -m app.cli <video.mp4> [--caption METIN] [--model AD] [--json]` (küçük ücretli)
- Instagram token/webhook kontrolü: `python scripts/check_instagram.py` (salt okunur; `--subscribe` hesabı DM webhook'una abone eder)
- Bot: `python -m app.main` + `cloudflared tunnel --url http://127.0.0.1:8000` (adres her açılışta değişir, panelde `<adres>/webhook` güncellenir)
- Docker (yerel deneme): `docker build -t reels2sahibinden:local .` → `docker run --rm -v "${PWD}/.env:/app/.env:ro" -p 8000:8000 reels2sahibinden:local` (`--env-file` kullanma: satır sonu yorumlarını değere katar)
- Yayın: commit + push → Actions test edip imajı iter → `az containerapp update -n <app> -g <grup> --image ghcr.io/janberkcetgin/reels2sahibinden:<sha>` · log: `az containerapp logs show -n <app> -g <grup> --follow` · ayarlar: `python scripts/azure_config.py --app <app> --resource-group <grup> [--dry-run]` (.env'den kopyalar, değer yazdırmaz). Webhook adresi `https://<app adresi>/webhook`.
- Açıklamadan tanıma ölçümü: `python scripts/measure_caption.py [--report-only]` (küçük ücretli; istem veya model değişince `samples/eval/caption_only.jsonl` silinir)
- Model kıyaslaması: `python scripts/eval_models.py --stage prelim|final [--models a,b] [--max-cost 1] [--dry-run|--report-only]` (ücretli; aynı anda tek süreç; kayıtlı cevaba tekrar ödenmez)

## Test seti kuralları
- Test cevabını model tahmini belirlemez (Claude, Gemini vb.); cevap insan yazımı kaynaktan gelir (açıklama, Commons kategorisi + dosya adı). Ayrıntı: PLAN.md "Test seti".
- `null` alan puanlanmaz. Emin olunmayan alan tahminle doldurulmaz.
- Fotoğraflar yalnızca sınavdır, model eğitilmez. Hedef gerçek reellerdir.

## Kod kuralları
- Küçük ve tek sorumluluklu modüller yazılır, tip ipuçları kullanılır.
- Dış servisler (LLM, Instagram Graph API, HTTP) testlerde mock'lanır. Gerçek API'ye giden testler `@pytest.mark.live` ile işaretlenir ve varsayılan olarak çalışmaz.
- Yeni bir dış bağımlılık eklemeden önce gerekçesi kısaca belirtilir.
- Kodda Türkçe karakterli kullanıcı mesajları olabilir. Tanımlayıcılar (değişken, fonksiyon adları) İngilizce yazılır.

## Çalışma şekli (orkestrasyon)
- Ana oturum (Opus) planlar, mimari kararları verir, parçaları birleştirir ve sonucu doğrular.
- **Bağımsız ve net tanımlı** işler `.claude/agents/` altındaki Sonnet ajanlarına verilir:
  - `implementer`: tanımı net verilmiş tek modül + testleri
  - `catalog-builder`: `data/catalog_<site>.yaml` hazırlama/genişletme
  - `test-writer`: var olan modül için test yazma
  - `reviewer`: değişiklikleri hata açısından okuma (salt okunur)
- Birbirine sıkı bağlı küçük işler ajana verilmez, ana oturum kendisi yapar.
- Ajana görev verirken şunlar belirtilir: hangi dosyalar, hangi arayüz, "bitti" kriteri (hangi test geçmeli).
- İki ajan aynı dosyaya aynı anda yazmaz.

## Oturum düzeni
- Her oturum bir iş parçasına odaklanır (PLAN.md'deki aşamalar).
- Önemsiz olmayan her iş plan moduyla başlar.
- "Bitti" demeden önce `ruff check .` ve `pytest` çalıştırılır, mümkünse CLI gerçek bir örnekle denenir.
- Oturum sonunda PLAN.md'deki durum güncellenir. Gerekirse bu dosya da güncellenir.
