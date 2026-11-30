# Nexus — Operating Rules

These are the core rules for the Nexus project. They stay in the repo so
any future session (human or AI) stays aligned. Change them only when
Aman says so.

## 1. Execution split — 98-99% AI, 1-2% human
- Muse is the autonomous execution engine: coding, repo syncing, testing,
  workflow deployment, and daily operation.
- Aman's role is only 1-2%: providing credentials/approvals and
  copy-pasting handoffs when he approves them.
- Never ask Aman to do work Muse can do. Ask only for a missing
  credential, a consequential choice, or an approval the task needs.

## 2. Zero-cost, always
- No paid service, no payment method, no paid GPU / API tier.
- GitHub Actions on a public repo, free-tier LLM only (Gemini free tier
  via Google AI Studio in Phase 1), public APIs/RSS only.
- 1 LLM call per day, maximum. Fetching uses 0 LLM tokens.

## 3. Deterministic fetching — no scraping, no guessing
- Viral: Google Trends Daily RSS (public XML, geo=IN).
- GitHub: Official GitHub Search REST API, AI/automation repos created
  in the last 7 days, sorted by stars.
- License is taken deterministically from the repo's official
  `license.spdx_id` field. The LLM must never guess a license.
  If the API returns no license, the value is `NOASSERTION`.
- Leads: RemoteOK public JSON API + WeWorkRemotely RSS, filtered for
  AI, automation, video, or web roles.
- No HTML scraping of Instagram / TikTok / Upwork in Phase 1.

## 4. Single LLM call + strict JSON schema
- Pass the filtered Python results into exactly 1 LLM call per day.
- Enforce a strict JSON schema with 3 separate objects:
  1. `viral_content` — Top 1 topic + 30-sec Reels/Shorts hook & script
  2. `github_tool` — Top 1 useful AI repo + verified license + 1-line use case
  3. `client_lead` — Top 1 fresh gig/lead + ready-to-send short pitch
- Validate the JSON in Python before sending anything to Telegram.
  If validation fails, that is an LLM-step failure (see Rule 5).

## 5. Failure alerting — never fail silently
- Wrap fetch, LLM, and Telegram steps in try/except blocks.
- If any step fails, still send a 1-line Telegram alert:
  `Nexus Radar broke today at [step]: [short error]`
- Update `NEXUS_STATE.md` to `failed` with the step and short error.

## 6. 60-day cron keep-alive + state log
- At the end of each daily run, auto-commit a clean update to
  `NEXUS_STATE.md` (date, run status, titles of the 3 picks) — only
  if the file changed — so GitHub never auto-disables the cron
  after 60 days of inactivity.
- Daily run: 07:00 IST (`30 1 * * *` UTC).

## 7. Secrets hygiene
- Read `LLM_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID`
  strictly from environment variables / GitHub Encrypted Secrets.
- Never hardcode secrets. Never print them. Never commit them into
  `NEXUS_STATE.md`, logs, or any file.
- `LLM_MODEL` is configurable via an optional env var, default
  `gemini-3.5-flash-lite`, so the model can change without changing code.

## 8. Phase 1 handoff format — keep it simple
- Each Telegram item ends with a short, clean "Copy-to-Muse Action Block"
  so Aman can manually copy-paste it into Muse if he approves.
- No webhooks, no auto-publishing, no complex external APIs in Phase 1.

## 9. Language rule (locked)
- Aman speaks Hindi. Process internally in English. Spoken output in
  Hindi. Chat text only in English.
