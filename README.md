# reels2sahibinden

**DM a car reel on Instagram, get back the listings for that car.**

An Instagram DM bot: send it a reel, a post, a photo or a video of a car. It identifies the car (make, model, generation, year range) with a vision LLM and replies with a [sahibinden.com](https://www.sahibinden.com) search filtered to that model, without the user leaving Instagram.

> **TR:** Instagram'da gördüğün bir araba reel'ini bota DM'le; bot arabayı tanır (marka, model, kasa, yıl aralığı) ve sahibinden.com'da o modele filtrelenmiş arama linkini geri yollar. İlan verisi kazınmaz, yalnızca link üretilir.

<p align="center"><img src="docs/demo.gif" width="420" alt="A car reel is shared to the bot, which replies with the car's name, year range and a filtered sahibinden.com link"></p>

<sub>Animated illustration of the flow. The reply is the recognizer's real output for this photo (<a href="https://commons.wikimedia.org/wiki/File:20_BMW_330i_Base.jpg">BMW 330i by HJUdall</a>, CC0); the account names are made up.</sub>

## What the user sees

```text
Audi RS 7 (C8) · 2020–2024
Güven: %85
https://www.sahibinden.com/audi-rs-rs-7?a5_min=2020&a5_max=2024

Otomatik tahmindir, yanlış olabilir.
```

If the bot is not sure, it says so and offers numbered choices with quick-reply buttons. Tapping `1` returns that car's link:

```text
Emin değilim, galiba: BMW 3 Serisi (G20)
Güven: %55
https://www.sahibinden.com/bmw-3-serisi

Bu değilse numarasını yaz:
1) BMW 5 Serisi (G30)
2) Audi A4 (B9)

Otomatik tahmindir, yanlış olabilir.
```

It runs on Azure and answers real DMs to a demo account: under 10 s for a photo or post, up to 20 s when a reel's video has to be watched. Each answer costs about $0.001 in model calls.

## How it works

```text
Instagram DM ──webhook──► FastAPI ──► queue
                                        │ 1. read the caption: often "2021 BMW 320i" is enough
                                        │ 2. not sure? look at the media:
                                        │      reel → 6 frames from the video   post/photo → the image
                                        │ 3. vision LLM → CarGuess (strict JSON schema)
                                        │ 4. catalog → verified category path (+ year filter)
                                        │ 5. reply through the Send API
```

## Engineering choices

- **Links, not scraping.** The listing site has no public API and protects itself against bots. The bot only builds a search URL from a hand-verified catalog (45 makes, 453 models). With the site's own API the same reply could show live prices and listing counts.
- **Never the wrong page.** Paths can't be derived from names (SUVs live under `arazi-suv-pickup-…`, the M3 under "M Serisi"), so the catalog stores full paths. A car is never mapped to a *different* model (a Corolla Cross is not a Corolla). If the model has no page, the link goes to the make and the reply says so. A wrong year filter would hide listings, so years are only added when the model is confident.
- **Model choice by measurement.** Six vision models from five providers were run on the same test set: 108 photos, the same photos degraded to look like reel frames, and real reels. The answer key comes from human-written sources (captions, Wikimedia Commons categories), never from another model. The default, Claude Haiku 5.5, stayed within 3 points of the best overall model (Claude Sonnet 5.5) on every test set, at 1/18 of its cost.
- **Swappable model and site.** LLM calls go through one `VisionLLM` protocol, so switching models is a line in `.env`. Each listing site is one adapter plus one catalog file; the core never knows which site it talks to.
- **Working around the platform.** Meta's API delivers only the caption and the link of a shared reel, not the video. So the bot reads the caption first, and only when that isn't enough looks at the media. Shared posts and uploaded files come with their image or video. In demo mode, when the caption isn't enough, the bot fetches the reel's public video from its link with yt-dlp. This may go against Instagram's terms and can be blocked at any time; if it is, the bot falls back to the caption. It is off by default, can be limited to listed senders or opened to everyone (`REEL_DOWNLOAD_SENDERS=*`) for a short demo, and a real product would not use it: video access would have to come through an official route.
- **Built for a real inbox.** The webhook returns 200 immediately and work goes to a queue. The bot also has:
  - duplicate-message and per-sender rate limits,
  - time limits on every step, each with its own reply,
  - choices remembered for 24 h in SQLite.

  Logs contain no sender ids, captions, message texts or car names.

## Run it

You need Python 3.12, [uv](https://docs.astral.sh/uv/), ffmpeg and an [OpenRouter](https://openrouter.ai) key. Windows commands below; on macOS/Linux activate with `source .venv/bin/activate`, install ffmpeg with `brew`/`apt`, and use `cp .env.example .env`.

```powershell
uv venv --python 3.12
uv pip install -e ".[dev,demo]"
.venv\Scripts\activate
winget install --id Gyan.FFmpeg.Essentials -e   # reopen the terminal afterwards
copy .env.example .env                          # add OPENAI_COMPAT_API_KEY
```

Try the recognizer on any video, no Instagram needed:

```powershell
python -m app.cli video.mp4 --caption "2021 BMW 320i M Sport"
```

Run the bot: this needs a Meta app with the Instagram API (`IG_VERIFY_TOKEN`, `IG_ACCESS_TOKEN`, `META_APP_SECRET` in `.env`).

```powershell
python scripts/check_instagram.py --subscribe
python -m app.main
cloudflared tunnel --url http://127.0.0.1:8000   # register <tunnel>/webhook in the Meta app
```

A push to `main` runs the tests and publishes a Docker image (`.github/workflows/image.yml`). The image runs as a single replica on Azure Container Apps.

## Tests

```powershell
pytest           # ~870 tests; Instagram, the LLM and HTTP are mocked
pytest -m live   # a few real LLM calls (small cost)
```

## Layout

```text
app/main.py, bot.py, inbox.py    webhook server, DM flow, queue and limits
app/state.py, throttle.py        24 h SQLite choices/dedup state and rate limiter
app/pipeline.py, reply.py        frames + caption → car + link → reply text
app/media.py, reel_download.py   magic-byte check, ffmpeg frames, isolated demo reel fetch
app/llm/                         VisionLLM protocol, OpenAI-compatible client, prompt
app/marketplaces/                listing-site adapter and catalog lookup
app/instagram/                   Graph API, webhook signature, parsing and attachment fetch
data/catalog_sahibinden.yaml     make/model → verified site path
scripts/                         model evaluation, test-set download, deploy helpers
Dockerfile, .github/workflows/   container build and CI test/publish pipeline
```

The full development log, with every decision and measurement, is in [PLAN.md](PLAN.md) (Turkish).

Developed with [Claude Code](https://claude.com/claude-code); the orchestration notes (main session, sub-agents, rules) are in [CLAUDE.md](CLAUDE.md) (Turkish) and [.claude/agents/](.claude/agents/).

## Author

Janberk Çetgin, third-year Software Engineering student at Yaşar University. I built this to explore how a listing site could turn Instagram conversations into search traffic.

- GitHub: [@janberkcetgin](https://github.com/janberkcetgin)
- LinkedIn: [Janberk Çetgin](https://www.linkedin.com/in/janberk-%C3%A7etgin-b48494207/)

## License

[MIT](LICENSE). Independent project, not affiliated with sahibinden.com, Instagram or Meta.
