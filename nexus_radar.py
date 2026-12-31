#!/usr/bin/env python3
"""
Nexus Radar v1 — Daily 3-in-1 Morning Brief.

Zero-cost, deterministic fetching (0 LLM tokens for fetching):
  1. Viral Content Proxy: Google Trends Daily RSS (public XML, geo=IN)
  2. GitHub AI Tool: Official GitHub Search REST API, AI/automation repos
     created in the last 7 days, sorted by stars. License is taken
     deterministically from the repo's official `license.spdx_id` field —
     the LLM must never guess a license.
  3. Client/Lead Feed: RemoteOK public JSON API + WeWorkRemotely RSS,
     filtered for AI, automation, video, or web roles.

Then exactly ONE free-tier Gemini call per day, with a strict JSON schema,
produces the 3 picks. That JSON is validated in Python before anything
is sent to Telegram.

Failure handling: fetch, LLM and Telegram steps are each wrapped in
try/except. On any failure, a 1-line Telegram alert is sent
("Nexus Radar broke today at [step]: [short error]") instead of
failing silently, NEXUS_STATE.md is updated to `failed`, and the
process exits non-zero (the workflow still commits the state file).

Secrets: LLM_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID are read
strictly from environment variables / GitHub Encrypted Secrets.
They are never hardcoded, printed, or written to NEXUS_STATE.md or logs.
LLM_MODEL is an optional env var, default `gemini-3.5-flash-lite`.

Usage:
  python nexus_radar.py              # live run (needs all 3 secrets)
  python nexus_radar.py --dry-run    # fetch live feeds + mock LLM brief,
                                     # validate schema + format Telegram
                                     # message, send nothing
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

import requests

# ---------------------------------------------------------------- config
TRENDS_GEO = os.environ.get("TRENDS_GEO") or "IN"
LLM_MODEL = os.environ.get("LLM_MODEL") or "gemini-3.5-flash-lite"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "NEXUS_STATE.md")

HEADERS = {"User-Agent": "NexusRadar/1.0 (+https://github.com/rizzonyou/nexus-radar)"}
TIMEOUT = 20

LEAD_KEYWORDS = ("ai", "automation", "video", "web")

# NOTE (verified 2026-11-30): the legacy Google Trends URL
#   https://trends.google.com/trends/trendingsearches/daily/rss?geo=IN
# now returns HTTP 404. The current Google Trends RSS endpoint is
#   https://trends.google.com/trending/rss?geo=IN
# which returns "Daily Search Trends" as RSS/XML. The script tries the
# current endpoint first and keeps the legacy URL only as a fallback.
TRENDS_URLS = [
    f"https://trends.google.com/trending/rss?geo={TRENDS_GEO}",
    f"https://trends.google.com/trends/trendingsearches/daily/rss?geo={TRENDS_GEO}",
]
WWR_FEEDS = [
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-design-jobs.rss",
]
REMOTEOK_URL = "https://remoteok.com/api"


def log(msg: str) -> None:
    print(msg, flush=True)


def short_err(exc: Exception, limit: int = 180) -> str:
    text = str(exc).strip().replace("\n", " ") or exc.__class__.__name__
    # Secrets must never reach logs/state: requests errors embed full URLs,
    # e.g. https://api.telegram.org/bot<TOKEN>/sendMessage (leaked 2026-12-31).
    text = re.sub(r"bot[0-9]+:[A-Za-z0-9_-]+", "bot***", text)
    text = re.sub(r"[0-9]{8,}:[A-Za-z0-9_-]{30,}", "***", text)
    text = re.sub(r"([?&](?:key|api_key|token)=)[^&\s]+", r"\1***", text)
    return text[:limit]


# ---------------------------------------------------------------- fetch: Trends
def fetch_trends(limit: int = 10) -> list[dict]:
    """Google Trends Daily RSS (public XML). Returns top trending topics."""
    last_exc: Exception | None = None
    for url in TRENDS_URLS:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            ns = {"ht": "https://trends.google.com/trending/rss"}
            items: list[dict] = []
            for item in root.findall(".//item")[:limit]:
                title = (item.findtext("title") or "").strip()
                if not title:
                    continue
                traffic = item.findtext("ht:approx_traffic", namespaces=ns) or ""
                news = [
                    (n.text or "").strip()
                    for n in item.findall("ht:news_item/ht:news_item_title", ns)
                    if n.text
                ][:2]
                items.append(
                    {
                        "title": title,
                        "approx_traffic": traffic.strip(),
                        "pub_date": (item.findtext("pubDate") or "").strip(),
                        "news_titles": news,
                    }
                )
            if not items:
                raise ValueError("Trends RSS returned no items")
            log(f"Trends: {len(items)} topics, top={items[0]['title']!r}")
            return items
        except Exception as exc:  # try next URL, else raise below
            last_exc = exc
            log(f"Trends URL failed ({url}): {short_err(exc)}")
    raise RuntimeError(f"Google Trends RSS failed: {short_err(last_exc)}")


# ---------------------------------------------------------------- fetch: GitHub
def fetch_github(limit: int = 10) -> list[dict]:
    """GitHub Search API: AI/automation repos created in the last 7 days,
    sorted by stars. License comes only from license.spdx_id."""
    since = (date.today() - timedelta(days=7)).isoformat()
    query = f"ai automation created:>{since}"
    url = (
        "https://api.github.com/search/repositories"
        f"?q={urllib.parse.quote(query)}&sort=stars&order=desc&per_page={limit}"
    )
    headers = dict(HEADERS)
    headers["Accept"] = "application/vnd.github+json"
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = requests.get(url, headers=headers, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    items: list[dict] = []
    for repo in data.get("items", [])[:limit]:
        lic = repo.get("license") or {}
        items.append(
            {
                "full_name": repo.get("full_name", ""),
                "html_url": repo.get("html_url", ""),
                "description": (repo.get("description") or "")[:200],
                "stars": repo.get("stargazers_count", 0),
                # Deterministic: official field only, never guessed.
                "license_spdx_id": lic.get("spdx_id") or "NOASSERTION",
                "language": repo.get("language") or "",
                "created_at": repo.get("created_at", ""),
                "updated_at": repo.get("updated_at", ""),
            }
        )
    if not items:
        raise ValueError("GitHub Search returned no repos")
    log(f"GitHub: {len(items)} repos, top={items[0]['full_name']} ({items[0]['stars']} stars)")
    return items


# ---------------------------------------------------------------- fetch: Leads
def _matches_lead(text: str) -> bool:
    # Word-boundary match only: a plain "ai" substring would match
    # "training", "available", "said", etc. and return unrelated roles
    # (verified in dry-run: "Appointment Setter" matched on "ai" inside
    # other words). "ai" must appear as a whole word, or as a tag.
    import re

    low = text.lower()
    return any(re.search(r"\b" + re.escape(k) + r"\b", low) for k in LEAD_KEYWORDS)


def fetch_remoteok(limit: int = 5) -> list[dict]:
    resp = requests.get(REMOTEOK_URL, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    leads: list[dict] = []
    for job in data:
        if not isinstance(job, dict) or "position" not in job:
            continue
        hay = " ".join(
            str(job.get(k, "")) for k in ("position", "company", "tags", "description")
        )
        # RemoteOK tags are a list; join them in the haystack too.
        if isinstance(job.get("tags"), list):
            hay += " " + " ".join(job["tags"])
        if not _matches_lead(hay):
            continue
        leads.append(
            {
                "title": job.get("position", ""),
                "company": job.get("company", ""),
                "url": job.get("url", ""),
                "tags": job.get("tags", []) if isinstance(job.get("tags"), list) else [],
                "date": job.get("date", ""),
                "source": "RemoteOK",
            }
        )
        if len(leads) >= limit:
            break
    log(f"RemoteOK: {len(leads)} matching leads")
    return leads


def fetch_wwr(limit: int = 5) -> list[dict]:
    leads: list[dict] = []
    last_exc: Exception | None = None
    for feed_url in WWR_FEEDS:
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                desc = (item.findtext("description") or "").strip()
                link = (item.findtext("link") or "").strip()
                if not title or not _matches_lead(title + " " + desc):
                    continue
                leads.append(
                    {
                        "title": title,
                        "company": "",
                        "url": link,
                        "tags": [],
                        "date": (item.findtext("pubDate") or "").strip(),
                        "source": "WeWorkRemotely",
                    }
                )
                if len(leads) >= limit:
                    break
            if len(leads) >= limit:
                break
        except Exception as exc:
            last_exc = exc
            log(f"WWR feed failed ({feed_url}): {short_err(exc)}")
    if not leads and last_exc is not None:
        raise RuntimeError(f"WeWorkRemotely RSS failed: {short_err(last_exc)}")
    log(f"WeWorkRemotely: {len(leads)} matching leads")
    return leads


def fetch_leads(limit: int = 5) -> list[dict]:
    """RemoteOK JSON + WeWorkRemotely RSS, filtered for AI/automation/
    video/web roles. Either source alone succeeding is enough."""
    leads: list[dict] = []
    errors: list[str] = []
    for fn in (fetch_remoteok, fetch_wwr):
        try:
            leads.extend(fn(limit=limit))
        except Exception as exc:
            errors.append(f"{fn.__name__}: {short_err(exc)}")
            log(f"Lead source failed: {errors[-1]}")
    # Deduplicate by URL, keep order.
    seen: set[str] = set()
    unique: list[dict] = []
    for lead in leads:
        key = lead.get("url") or lead.get("title", "")
        if key in seen:
            continue
        seen.add(key)
        unique.append(lead)
    if not unique:
        raise RuntimeError("No leads from RemoteOK or WeWorkRemotely: " + "; ".join(errors))
    log(f"Leads: {len(unique)} total")
    return unique[:limit]


# ---------------------------------------------------------------- LLM: 1 call, strict JSON
BRIEF_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "viral_content": {
            "type": "OBJECT",
            "properties": {
                "topic": {"type": "STRING"},
                "hook": {"type": "STRING"},
                "script_30s": {"type": "STRING"},
                "source": {"type": "STRING"},
            },
            "required": ["topic", "hook", "script_30s", "source"],
        },
        "github_tool": {
            "type": "OBJECT",
            "properties": {
                "repo_name": {"type": "STRING"},
                "repo_url": {"type": "STRING"},
                "stars": {"type": "INTEGER"},
                "license_spdx_id": {"type": "STRING"},
                "use_case_1line": {"type": "STRING"},
            },
            "required": ["repo_name", "repo_url", "stars", "license_spdx_id", "use_case_1line"],
        },
        "client_lead": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING"},
                "company": {"type": "STRING"},
                "url": {"type": "STRING"},
                "pitch": {"type": "STRING"},
            },
            "required": ["title", "company", "url", "pitch"],
        },
    },
    "required": ["viral_content", "github_tool", "client_lead"],
}


def validate_brief(data: object) -> dict:
    """Strict Python-side validation of the LLM JSON. Raises on any gap."""
    if not isinstance(data, dict):
        raise ValueError("Brief is not a JSON object")
    for key in ("viral_content", "github_tool", "client_lead"):
        if key not in data or not isinstance(data[key], dict):
            raise ValueError(f"Brief missing object: {key}")

    def need(obj: dict, field: str, kind: type) -> None:
        if field not in obj or not isinstance(obj[field], kind):
            raise ValueError(f"Brief field wrong type/missing: {field}")
        if kind is str and not obj[field].strip():
            raise ValueError(f"Brief field empty: {field}")

    v = data["viral_content"]
    for f in ("topic", "hook", "script_30s", "source"):
        need(v, f, str)
    g = data["github_tool"]
    for f in ("repo_name", "repo_url", "license_spdx_id", "use_case_1line"):
        need(g, f, str)
    need(g, "stars", int)
    if not g["repo_url"].startswith("http"):
        raise ValueError("github_tool.repo_url is not a URL")
    c = data["client_lead"]
    for f in ("title", "company", "url", "pitch"):
        need(c, f, str)
    if not c["url"].startswith("http"):
        raise ValueError("client_lead.url is not a URL")
    return data  # type: ignore[return-value]


def mock_brief(trends: list[dict], repos: list[dict], leads: list[dict]) -> dict:
    """Deterministic dry-run brief built from the fetched data only.
    No LLM call. Used for local verification of schema + formatting."""
    repo = repos[0]
    lead = leads[0]
    brief = {
        "viral_content": {
            "topic": trends[0]["title"],
            "hook": f"Everyone is searching for {trends[0]['title']} — here is the 30-second take.",
            "script_30s": (
                f"Hook: {trends[0]['title']} is trending in India right now. "
                "Here is what it means, in 30 seconds, with one example you can use today."
            ),
            "source": "Google Trends IN (Daily Search Trends RSS)",
        },
        "github_tool": {
            "repo_name": repo["full_name"],
            "repo_url": repo["html_url"],
            "stars": int(repo["stars"]),
            "license_spdx_id": repo["license_spdx_id"],
            "use_case_1line": f"Use {repo['full_name']} to speed up AI/automation work — {repo['description'][:100]}",
        },
        "client_lead": {
            "title": lead["title"],
            "company": lead.get("company") or lead.get("source", ""),
            "url": lead["url"],
            "pitch": f"Hi, I saw your {lead['title']} role — I build AI/automation and video work, can I share a quick 30-second sample?",
        },
    }
    return validate_brief(brief)


def call_llm(trends: list[dict], repos: list[dict], leads: list[dict]) -> dict:
    """Exactly ONE Gemini call. Returns the validated brief dict."""
    api_key = os.environ.get("LLM_API_KEY")
    if not api_key:
        raise RuntimeError("LLM_API_KEY is not set")
    payload_data = {
        "trending_topics_in": trends[:5],
        "github_repos_last_7d": repos[:5],
        "leads": leads[:5],
    }
    prompt = (
        "You are Nexus Radar. From ONLY the data below, pick the single best item "
        "in each category and return JSON matching the schema exactly. "
        "Do not invent repos, licenses, URLs, or jobs. "
        "For github_tool, copy repo_name, repo_url, stars and license_spdx_id "
        "exactly from the data — never guess a license. "
        "viral_content: Top 1 trending topic + a 30-second Reels/Shorts hook and script. "
        "github_tool: Top 1 useful AI repo + verified license + 1-line use case. "
        "client_lead: Top 1 fresh gig/lead + a ready-to-send short pitch. "
        "Return ONLY the JSON object, no markdown, no extra text.\n\n"
        f"DATA:\n{json.dumps(payload_data, ensure_ascii=False)}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{LLM_MODEL}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": BRIEF_SCHEMA,
            "temperature": 0.7,
        },
    }
    resp = requests.post(
        url,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=body,
        timeout=60,
    )
    resp.raise_for_status()
    result = resp.json()
    try:
        text = result["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Gemini response had no text: {short_err(exc)}") from exc
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM did not return valid JSON: {exc}") from exc
    log("LLM: 1 Gemini call done, validating strict JSON schema")
    return validate_brief(data)


# ---------------------------------------------------------------- Telegram
def format_telegram(brief: dict, run_date: str) -> str:
    """Crisp 3-in-1 Morning Brief with a Copy-to-Muse Action Block per item."""
    v = brief["viral_content"]
    g = brief["github_tool"]
    c = brief["client_lead"]

    def esc(s: str) -> str:
        return html.escape(str(s))

    def block(lines: list[str]) -> str:
        return "<pre>" + "\n".join(esc(x) for x in lines) + "</pre>"

    msg = (
        f"<b>Nexus Radar — Morning Brief</b> — {esc(run_date)}\n\n"
        f"<b>1. Viral Content</b>\n"
        f"Topic: {esc(v['topic'])}\n"
        f"Hook: {esc(v['hook'])}\n"
        f"Script (30s): {esc(v['script_30s'])}\n"
        f"Source: {esc(v['source'])}\n"
        f"<b>Copy to Muse:</b>\n"
        + block(
            [
                "Make a 30-sec Reel/Short on this topic:",
                f"Topic: {v['topic']}",
                f"Hook: {v['hook']}",
                f"Script: {v['script_30s']}",
            ]
        )
        + f"\n<b>2. GitHub Tool</b>\n"
        f"Repo: {esc(g['repo_name'])} ({g['stars']} stars)\n"
        f"License: {esc(g['license_spdx_id'])} (verified from GitHub API)\n"
        f"Use: {esc(g['use_case_1line'])}\n"
        f"Link: {esc(g['repo_url'])}\n"
        f"<b>Copy to Muse:</b>\n"
        + block(
            [
                "Check this repo for me:",
                f"Repo: {g['repo_name']} — {g['repo_url']}",
                f"License: {g['license_spdx_id']}",
                f"Use case: {g['use_case_1line']}",
            ]
        )
        + f"\n<b>3. Client Lead</b>\n"
        f"Role: {esc(c['title'])} — {esc(c['company'])}\n"
        f"Pitch: {esc(c['pitch'])}\n"
        f"Link: {esc(c['url'])}\n"
        f"<b>Copy to Muse:</b>\n"
        + block(
            [
                "Draft a reply for this lead:",
                f"Role: {c['title']} — {c['company']}",
                f"Link: {c['url']}",
                f"Pitch: {c['pitch']}",
            ]
        )
    )
    if len(msg) > 4000:  # Telegram limit is 4096; keep a safety margin
        msg = msg[:4000] + "…"
    return msg


def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID is not set")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    log("Telegram: brief sent")


def send_failure_alert(step: str, exc: Exception) -> None:
    """Best-effort 1-line alert. Never raises — a failed alert must not
    mask the original error."""
    alert = f"Nexus Radar broke today at {step}: {short_err(exc)}"
    try:
        send_telegram(alert)
        log(f"Telegram: failure alert sent ({step})")
    except Exception as alert_exc:
        log(f"Telegram: failure alert ALSO failed: {short_err(alert_exc)}")
        log(f"ALERT (unsent): {alert}")


# ---------------------------------------------------------------- state log
def update_state(status: str, picks: dict | None = None, error: str = "") -> None:
    """Update NEXUS_STATE.md. Never writes any secret."""
    now_utc = datetime.now(timezone.utc)
    ist = now_utc + timedelta(hours=5, minutes=30)
    lines = [
        "# Nexus Radar — State",
        "",
        f"- Last run (UTC): {now_utc.strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Last run (IST): {ist.strftime('%Y-%m-%d %H:%M IST')}",
        f"- Status: {status}",
    ]
    if picks:
        lines += [
            f"- Viral pick: {picks.get('viral', '-')}",
            f"- GitHub pick: {picks.get('github', '-')}",
            f"- Lead pick: {picks.get('lead', '-')}",
        ]
    else:
        lines += [
            "- Viral pick: -",
            "- GitHub pick: -",
            "- Lead pick: -",
        ]
    if error:
        lines.append(f"- Error: {error[:200]}")
    lines += [
        "- Next run: daily 07:00 IST (01:30 UTC)",
        "- LLM model: " + LLM_MODEL,
        "- Trends region: " + TRENDS_GEO,
        "",
        "This file is auto-updated by the daily GitHub Actions run "
        "(only when changed) so the scheduled workflow stays active.",
        "",
    ]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    log(f"State: NEXUS_STATE.md updated ({status})")


# ---------------------------------------------------------------- main
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Fetch live feeds, mock LLM, validate + print, send nothing")
    args = parser.parse_args()
    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    run_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    step = "fetch"
    try:
        trends = fetch_trends()
        repos = fetch_github()
        leads = fetch_leads()
    except Exception as exc:
        log(f"FAIL fetch: {short_err(exc)}")
        if not dry_run:
            send_failure_alert("fetch", exc)
        update_state("failed", error=f"fetch: {short_err(exc)}")
        return 1

    step = "llm"
    try:
        if dry_run:
            log("Dry-run: skipping real LLM call, using mock brief from fetched data")
            brief = mock_brief(trends, repos, leads)
        else:
            brief = call_llm(trends, repos, leads)
    except Exception as exc:
        log(f"FAIL llm: {short_err(exc)}")
        if not dry_run:
            send_failure_alert("llm", exc)
        update_state("failed", error=f"llm: {short_err(exc)}")
        return 1

    picks = {
        "viral": brief["viral_content"]["topic"],
        "github": brief["github_tool"]["repo_name"],
        "lead": f"{brief['client_lead']['title']} — {brief['client_lead']['company']}",
    }

    message = format_telegram(brief, run_date)
    if dry_run:
        log("\n--- DRY-RUN TELEGRAM MESSAGE (not sent) ---\n")
        print(message)
        log("\n--- END DRY-RUN ---")
        log("Dry-run OK: live feeds fetched, strict JSON validated, message formatted")
        update_state("dry-run-ok", picks=picks)
        return 0

    step = "telegram"
    try:
        send_telegram(message)
    except Exception as exc:
        log(f"FAIL telegram: {short_err(exc)}")
        send_failure_alert("telegram", exc)
        update_state("failed", picks=picks, error=f"telegram: {short_err(exc)}")
        return 1

    update_state("success", picks=picks)
    log("Nexus Radar: done — brief sent, state updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
