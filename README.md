# Nexus Radar v1

Zero-cost, automated daily scanner. Runs once daily on GitHub Actions
and sends a crisp **3-in-1 Morning Brief** to Telegram.

## What it does

1. **Viral Content Proxy** — Google Trends Daily RSS (public XML, IN)
2. **GitHub AI Tool** — GitHub Search API, AI/automation repos created in
   the last 7 days, sorted by stars. License from `license.spdx_id` only.
3. **Client/Lead Feed** — RemoteOK public JSON API + WeWorkRemotely RSS,
   filtered for AI, automation, video, or web roles.

Then **1 single Gemini call per day** (free tier, strict JSON schema)
picks the Top 1 in each category, and the brief is sent to Telegram
with a Copy-to-Muse Action Block under each item.

## Files

- `nexus_radar.py` — the whole scanner (fetch → 1 LLM call → Telegram → state)
- `requirements.txt` — `requests` only
- `.github/workflows/nexus_radar.yml` — daily 07:00 IST + manual trigger
- `NEXUS_RULES.md` — core operating rules
- `NEXUS_STATE.md` — auto-updated each run (date, status, 3 picks)

## Setup (Aman: 2 minutes)

1. Create a Telegram bot with [@BotFather](https://t.me/BotFather) and
   message it once (`/start`).
2. Get your chat ID: open
   `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates` and copy
   the `chat.id` from your message.
3. Get a free Gemini API key from
   [Google AI Studio](https://aistudio.google.com/apikey).
4. In this repo: **Settings → Secrets and variables → Actions → New
   repository secret**, add these 3 secrets:
   - `LLM_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
5. Trigger the first live test: **Actions → Nexus Radar Daily →
   Run workflow**.

## Local test (no secrets needed)

```bash
pip install -r requirements.txt
python nexus_radar.py --dry-run
```

This fetches the 3 live feeds, builds a mock brief from the fetched
data, validates the strict JSON schema, and prints the Telegram
message without sending anything.

## Failure alerting

If fetch, LLM, or Telegram fails, the run still sends a 1-line
Telegram alert — `Nexus Radar broke today at [step]: [short error]` —
and marks `NEXUS_STATE.md` as `failed`.
