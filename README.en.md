# Word Notebook 单词记录本


Current version: **v1.5.3** (2026-12-16)
[中文说明](README.md) | English

A self-hosted English vocabulary notebook for your NAS or home server:
save words, auto-fill Chinese meanings (grouped by part of speech) and example
sentences, review with spaced repetition, and keep it fun with mini-games
and AI-generated short stories built from your own word list.

Zero-dependency backend (Python standard library + SQLite), one Docker
container, all data stays on your own machine.

**Live demo**: https://whitey901010.github.io/word-notebook/
The demo runs in single-user mode in your browser (data stays in
localStorage) — try the dictionary lookup, review and games there.
Multi-user accounts, cross-device sync and AI stories need the server
deployment below.

> Note: the UI is currently in Chinese and the notebook is designed for
> Chinese speakers learning English. An international version (learning
> Chinese, German, French, …) is planned for v2.0 — see the roadmap.

## Features

- **Multi-user**: the first registered account becomes the admin (or preset
  one via environment variables); everyone else registers their own account.
  Words, review progress and AI settings are isolated per user. The admin
  can open/close registration from the page.
- **Built-in offline dictionary**: 41k entries (trimmed ECDICT) for instant
  lookup — Chinese meanings grouped by part of speech, phonetics, exam tags
  (CET-4/CET-6/TOEFL/IELTS/GRE…) and an A1–C2 difficulty estimate.
  Example sentences are fetched online; words with none in the dictionary
  source (e.g. *coward*) get one with Chinese translation from Tatoeba.
- **📖 Reading capture**: paste an English passage, tap any word to see its
  meaning and save it with the original sentence as the example. Words
  already in your notebook are highlighted green. On the server version you
  can also paste an article URL and have the main text fetched automatically.
- **🧩 Browser extension**: in `extension/` (Firefox/Chrome). Select a word
  on any web page, right-click to save it (token generated in Settings).
  See extension/README.md.
- **Spaced repetition**: simplified SM-2; grade yourself
  "forgot / fuzzy / know it" and the next review is scheduled for you.
- **Fun review games**: multiple choice (EN→ZH and ZH→EN), fill-in-the-blank
  from example sentences, word matching, and "word stories" (your example
  sentences strung into a passage, tap highlighted words for meanings).
  Answers for due words feed back into the review schedule.
- **🤖 AI short stories**: each user configures their own AI endpoint
  (OpenAI-compatible). One tap generates an A2-level story woven from your
  own vocabulary, with a Chinese summary and comprehension questions.
- **Duplicate protection**: adding a word you already have is blocked with a
  clear message (case-insensitive); Settings has a one-tap cleanup that merges
  existing duplicates, keeping the copy with the most review progress.
- **Backup & migration**: Markdown export/import (human-readable, one heading
  per word), full JSON export/import (keeps review progress), Anki export.
  Imports skip words you already have. Existing words can be enriched in bulk
  ("补例句" backfill examples, "丰富释义" expand meanings).
- **Pronunciation**: your device's built-in TTS.

## Quick start (Docker Compose)

```bash
git clone https://github.com/whitey901010/word-notebook.git
cd word-notebook
docker compose up -d --build
```

Open `http://your-server-ip:8765` in a browser:

1. On first visit you will be asked to **create the admin account** (that's
   you). Alternatively preset it with `ADMIN_USERNAME` / `ADMIN_PASSWORD`
   in `docker-compose.yml`.
2. Family and friends open the same address and register their own accounts.
3. On a phone, open the same address and add it to the home screen to use
   it like an app.

fnOS (飞牛) NAS: upload the project folder to the NAS, open the Docker app →
Compose → new project, pick the project folder / `docker-compose.yml`,
build and start, then open `http://your-nas-ip:8765`.

## Configuring AI stories

After logging in, fill in the "🤖 智能短文设置" (AI story settings) card.
Any OpenAI-compatible endpoint works; one-tap presets are included:

| Provider | API base URL | Example model |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| OpenRouter | `https://openrouter.ai/api/v1` | `openai/gpt-4o-mini` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` |
| Ollama (local) | `http://host.docker.internal:11434/v1` | `llama3.1` |
| Cloudflare Workers AI (free) | `https://api.cloudflare.com/client/v4/accounts/{Account ID}/ai/v1` | `@cf/zai-org/glm-4.7-flash` |

**Cloudflare free preset**: tap "Cloudflare 免费" in settings, enter your
Account ID and API token, pick a model, and the base URL / model / key are
filled in for you. Workers AI includes 10,000 Neurons/day free (resets
00:00 UTC); overage requests simply error — no auto-charge, no card needed.
GLM-4.7-Flash covers roughly 310 stories/day on the free quota,
Llama-3.3-70B about 56/day. Get the Account ID and token in the Cloudflare
dashboard under AI → Workers AI → Use REST API (Create a Workers AI API
Token; shown once; the same page shows your Account ID).

After filling in, tap "测试连接" (Test connection): the server sends a
minimal request directly to the endpoint and tells you clearly whether it
succeeded, failed authentication (network fine, key wrong or expired), or
could not reach the network at all. Unsaved form values can be tested too;
nothing takes effect until you save, so your existing config is never
overwritten by accident.

Each preset stores its own endpoint, model and key independently, so
switching presets never overwrites another preset's key; once a preset has
been saved, tapping it switches to it immediately, and stories use the
preset marked as in use. Your API key is stored only in
the server database and is never sent back to the page. Stories prefer your due / in-progress words. Generation costs
are billed to your own API account (free within the Cloudflare quota).

## Data & backup

Everything (accounts, words, review progress, AI settings) lives in one
file: `data/words.db`. To back up, stop the container and copy the whole
`data` folder; to restore, put it back and start again. You can also export
a full JSON backup from the page regularly.

> ⚠️ `data/words.db` contains password hashes and AI API keys. Protect it
> like a password file — never commit it to Git or share it
> (`.gitignore` excludes it by default).

## Security notes

- Designed for LAN / self-hosting. **Do not expose port 8765 directly to
  the internet.** For remote access use a mesh VPN such as Tailscale, or
  put an HTTPS reverse proxy in front and set `COOKIE_SECURE=1`.
- Passwords are hashed with PBKDF2-HMAC-SHA256 and a random salt; the
  session cookie is HttpOnly; 10 failed logins lock the account for
  5 minutes.
- Lookup auto-fill needs internet access to free dictionary / translation /
  example-sentence APIs. Offline you can still add words manually and
  review as usual.

## Local development

Runs without Docker too (Python 3.10+, zero dependencies):

```bash
DATA_DIR=./data PORT=8765 python3 app/server.py
# open http://127.0.0.1:8765
```

Project layout:

```
app/server.py          backend: multi-user auth, words API, AI story API (stdlib + SQLite)
app/public/index.html  frontend: single-file page (lookup, review, games, settings)
index.html             GitHub Pages live demo (same file as the frontend, single-user mode)
docker-compose.yml     one-command deployment
Dockerfile             python:3.12-alpine image
```

## Roadmap

- [ ] AI story difficulty/length options, generation history
- [ ] Pronunciation audio, example-sentence reading
- [ ] Review statistics and streak calendar
- [ ] Admin user management (reset password, delete user)
- [ ] PWA offline support
- [ ] v2.0 international version: learn Chinese / German / French / …,
      UI language switch

Issues and PRs are welcome.

## License

[MIT](LICENSE)

Dictionary data from [ECDICT](https://github.com/skywind3000/ECDICT) (MIT), trimmed by `tools/build_dict.py`.
