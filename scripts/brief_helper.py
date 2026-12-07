#!/usr/bin/env python3
"""Lightweight helper for Private Newspaper (Unified Template + Dynamic sources.json):
1) `base`: reads git history of `editions.enc.json` to fix the capture window to
   [last published timestamp, trigger timestamp], fetches SGT time, NEA weather,
   Frankfurter FX, and concurrent RSS/Atom/RDF/JSON hints across enabled sources,
   plus outputs enabled non-RSS (web/X/IG/FB) sources.
2) `publish`: renders unified edition-template.html, updates local index.html &
   memory-log.md, bundles into encrypted editions.enc.json with generated=<UTC>,
   git-pushes to main, and optionally sends a completion email via SMTP.
3) `test-email`: verifies local SMTP notification config (.notify.json or env).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import math
import os
import platform
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SGT = ZoneInfo("Asia/Singapore")
REPO_ROOT = Path(__file__).resolve().parent.parent
WEEKDAYS_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
USER_AGENT = os.environ.get(
    "NEWSPAPER_USER_AGENT",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)

WEATHER_ZH_MAP = {
    "thundery showers": "雷阵雨",
    "afternoon thundery showers": "午后雷阵雨",
    "late morning and early afternoon thundery showers": "上午晚些至午后雷阵雨",
    "morning thundery showers": "早间雷阵雨",
    "passing showers": "阵雨",
    "showers": "阵雨",
    "light rain": "小雨",
    "moderate rain": "中雨",
    "heavy rain": "大雨",
    "partly cloudy": "多云",
    "partly cloudy (day)": "多云",
    "partly cloudy (night)": "夜间多云",
    "cloudy": "阴天",
    "overcast": "阴天",
    "fair": "晴朗",
    "fair (day)": "晴朗",
    "fair (night)": "晴朗",
    "fair and warm": "晴热",
    "windy": "有风",
    "hazy": "有霾",
    "slightly hazy": "轻度烟霾",
}

SECTION_LIST_KEYS = [
    "LOCAL_NEWS_ITEMS",
    "WORLD_NEWS_ITEMS",
    "TECH_NEWS_ITEMS",
    "MILITARY_NEWS_ITEMS",
    "GLOBAL_SPACE_ITEMS",
    "PUNGGOL_ITEMS",
    "SPECIAL_TOPICS_ITEMS",
    "SAF_ITEMS",
    "SPACEX_ITEMS",
    "GSW_ITEMS",
    "HLT_ITEMS",
]

XML_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rss1": "http://purl.org/rss/1.0/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "media": "http://search.yahoo.com/mrss/",
}

TAG_RE = re.compile(r"<[^>]+>")


def load_sources_registry(sources_path: Path | None = None) -> dict:
    path = sources_path or (REPO_ROOT / "sources.json")
    if not path.exists():
        return {"version": 1, "sections": [], "sources": []}
    return json.loads(path.read_text(encoding="utf-8"))


def http_get_text(url: str, timeout: int = 15) -> str:
    """Fetch URL text with urllib, falling back to curl on TLS/403 edge cases."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as urllib_exc:
        curl = shutil.which("curl")
        if not curl:
            raise urllib_exc
        proc = subprocess.run(
            [curl, "-fsSL", "--max-time", str(timeout), "-A", USER_AGENT, url],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        raise urllib_exc


def http_get_json(url: str, timeout: int = 12) -> dict:
    return json.loads(http_get_text(url, timeout=timeout))


def translate_weather(forecast: str) -> str:
    key = forecast.strip().lower()
    if key in WEATHER_ZH_MAP:
        return WEATHER_ZH_MAP[key]
    for k, v in WEATHER_ZH_MAP.items():
        if k in key:
            return v
    return forecast.strip() or "多云"


def fetch_weather() -> dict[str, str]:
    result = {
        "WEATHER_CONDITION": "多云",
        "TEMP_RANGE": "24–32°C",
        "PSI_RANGE": "40–55",
        "PM25_RANGE": "5–15 µg/m³",
    }
    try:
        w = http_get_json("https://api.data.gov.sg/v1/environment/24-hour-weather-forecast")
        gen = w["items"][0]["general"]
        result["WEATHER_CONDITION"] = translate_weather(gen.get("forecast", ""))
        temp = gen.get("temperature", {})
        if "low" in temp and "high" in temp:
            result["TEMP_RANGE"] = f"{temp['low']}–{temp['high']}°C"
    except Exception as exc:
        print(f"[warn] weather fetch failed: {exc}", file=sys.stderr)

    try:
        psi = http_get_json("https://api.data.gov.sg/v1/environment/psi")
        vals = [int(v) for v in psi["items"][0]["readings"]["psi_twenty_four_hourly"].values()]
        result["PSI_RANGE"] = f"{min(vals)}–{max(vals)}" if min(vals) != max(vals) else str(min(vals))
    except Exception as exc:
        print(f"[warn] PSI fetch failed: {exc}", file=sys.stderr)

    try:
        pm25 = http_get_json("https://api.data.gov.sg/v1/environment/pm25")
        vals = [int(v) for v in pm25["items"][0]["readings"]["pm25_one_hourly"].values()]
        result["PM25_RANGE"] = f"{min(vals)}–{max(vals)} µg/m³" if min(vals) != max(vals) else f"{min(vals)} µg/m³"
    except Exception as exc:
        print(f"[warn] PM2.5 fetch failed: {exc}", file=sys.stderr)

    return result


def format_fx_delta(cur: float, prev: float) -> tuple[str, str]:
    pct = ((cur - prev) / prev) * 100.0 if prev else 0.0
    if pct > 0.005:
        return "up", f"▲ +{pct:.2f}%"
    if pct < -0.005:
        return "down", f"▼ {pct:.2f}%"
    return "flat", "— 0.00%"


def fetch_fx() -> dict[str, str]:
    start = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%d")
    url = f"https://api.frankfurter.app/{start}..?from=SGD&to=CNY,USD"
    try:
        data = http_get_json(url)
        dates = sorted(data.get("rates", {}).keys())
        if len(dates) >= 2:
            latest = data["rates"][dates[-1]]
            prev = data["rates"][dates[-2]]
            cny_cur, cny_prev = float(latest["CNY"]), float(prev["CNY"])
            usd_cur, usd_prev = float(latest["USD"]), float(prev["USD"])
            cny_dir, cny_chg = format_fx_delta(cny_cur, cny_prev)
            usd_dir, usd_chg = format_fx_delta(usd_cur, usd_prev)
            return {
                "FX_SOURCE_NOTE": f'<a href="https://www.frankfurter.app/" target="_blank" rel="noopener noreferrer">Frankfurter (ECB)</a> · {dates[-1]}',
                "FX_SGD_CNY": f"{cny_cur:.4f}",
                "FX_SGD_CNY_DIR": cny_dir,
                "FX_SGD_CNY_CHANGE": cny_chg,
                "FX_SGD_USD": f"{usd_cur:.4f}",
                "FX_SGD_USD_DIR": usd_dir,
                "FX_SGD_USD_CHANGE": usd_chg,
            }
    except Exception as exc:
        print(f"[warn] FX fetch failed: {exc}", file=sys.stderr)

    return {
        "FX_SOURCE_NOTE": "数据暂不可用",
        "FX_SGD_CNY": "—",
        "FX_SGD_CNY_DIR": "flat",
        "FX_SGD_CNY_CHANGE": "—",
        "FX_SGD_USD": "—",
        "FX_SGD_USD_DIR": "flat",
        "FX_SGD_USD_CHANGE": "—",
    }


def clean_summary_text(raw: str, max_len: int = 200) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = TAG_RE.sub(" ", text)
    text = " ".join(text.split())
    if len(text) > max_len:
        cut = text[:max_len]
        if " " in cut and cut.rfind(" ") > max_len // 2:
            cut = cut[: cut.rfind(" ")].strip()
        text = cut.strip() + "…"
    return text


def parse_entry_datetime(pub: str) -> datetime | None:
    cand = (pub or "").strip()
    if not cand:
        return None
    try:
        dt = parsedate_to_datetime(cand)
        if dt is not None:
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    iso = cand[:-1] + "+00:00" if cand.endswith("Z") else cand
    try:
        dt = datetime.fromisoformat(iso)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _is_redundant_summary(title: str, summary: str) -> bool:
    if not summary:
        return True
    t_norm = " ".join(title.split()).lower()
    s_norm = " ".join(summary.split()).lower()
    if s_norm == t_norm:
        return True
    t_base = re.sub(r"\s+[-|]\s+[^-|]+$", "", t_norm).strip()
    if len(t_norm) >= 25 and s_norm.startswith(t_norm[:25]) and len(s_norm) <= len(t_norm) + 50:
        return True
    if len(t_base) >= 25 and s_norm.startswith(t_base[:25]) and len(s_norm) <= len(t_base) + 50:
        return True
    if t_base and t_base != t_norm and s_norm.startswith(t_base) and len(s_norm) <= len(t_base) + 45:
        return True
    return False


def format_feed_line(title: str, pub: str, summary: str, link: str, source_name: str = "") -> str:
    display_title = title
    if source_name:
        src_clean = " ".join(source_name.split())
        if src_clean and not display_title.lower().endswith(src_clean.lower()):
            display_title = f"{display_title} [{src_clean}]"
    line = f"{display_title} ({pub})" if pub else display_title
    if not _is_redundant_summary(title, summary):
        line = f"{line} — {summary}"
    return f"{line} | {link}"


def _parse_feed_with_stats(
    xml_text: str,
    limit: int = 5,
    max_age_hours: int | None = None,
    filter_keywords: list[str] | None = None,
    exclude_keywords: list[str] | None = None,
    now_utc: datetime | None = None,
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> tuple[list[str], int]:
    """Parse RSS 2.0, Atom 1.0, or RSS 1.0 (RDF) with optional window and keyword filtering."""
    root = ET.fromstring(xml_text)
    root_tag = root.tag.rsplit("}", 1)[-1].lower()
    if root_tag not in ("rss", "feed", "rdf"):
        raise ValueError(f"unsupported XML root <{root_tag}>")
    ref_until = (until_utc or now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    eff_since = (
        since_utc.astimezone(timezone.utc)
        if since_utc is not None
        else (ref_until - timedelta(hours=max_age_hours) if max_age_hours is not None and max_age_hours > 0 else None)
    )
    max_future = ref_until + timedelta(minutes=10)
    kw_lower = [k.strip().lower() for k in (filter_keywords or []) if k and k.strip()]
    ex_lower = [k.strip().lower() for k in (exclude_keywords or []) if k and k.strip()]

    candidates: list[tuple[str, str, str, str, str]] = []
    rss2 = root.findall(".//item")
    if rss2:
        for it in rss2:
            title = " ".join((it.findtext("title") or "").split())
            link = (it.findtext("link") or "").strip()
            pub = (it.findtext("pubDate") or it.findtext("dc:date", namespaces=XML_NS) or "").strip()
            raw_desc = (
                it.findtext("description")
                or it.findtext("content:encoded", namespaces=XML_NS)
                or ""
            )
            source_name = (it.findtext("source") or "").strip()
            candidates.append((title, pub, raw_desc, link, source_name))
    else:
        entries = root.findall(".//atom:entry", XML_NS)
        if entries:
            for ent in entries:
                title = " ".join((ent.findtext("atom:title", namespaces=XML_NS) or "").split())
                link = ""
                for lk in ent.findall("atom:link", XML_NS):
                    href = (lk.attrib.get("href") or "").strip()
                    if not href:
                        continue
                    if lk.attrib.get("rel", "alternate") == "alternate":
                        link = href
                        break
                    if not link:
                        link = href
                pub = (
                    ent.findtext("atom:published", namespaces=XML_NS)
                    or ent.findtext("atom:updated", namespaces=XML_NS)
                    or ""
                ).strip()
                raw_desc = (
                    ent.findtext("atom:summary", namespaces=XML_NS)
                    or ent.findtext("atom:content", namespaces=XML_NS)
                    or ent.findtext("media:group/media:description", namespaces=XML_NS)
                    or ""
                )
                candidates.append((title, pub, raw_desc, link, ""))
        else:
            rdf_items = root.findall(".//rss1:item", XML_NS)
            for it in rdf_items:
                title = " ".join((it.findtext("rss1:title", namespaces=XML_NS) or "").split())
                link = (it.findtext("rss1:link", namespaces=XML_NS) or "").strip()
                pub = (it.findtext("dc:date", namespaces=XML_NS) or "").strip()
                raw_desc = (
                    it.findtext("rss1:description", namespaces=XML_NS)
                    or it.findtext("dc:description", namespaces=XML_NS)
                    or ""
                )
                candidates.append((title, pub, raw_desc, link, ""))

    items: list[str] = []
    raw_count = 0
    for title, pub, raw_desc, link, source_name in candidates:
        if not (title and link):
            continue
        raw_count += 1
        if eff_since is not None:
            dt = parse_entry_datetime(pub)
            if dt is not None and (dt < eff_since or dt > max_future):
                continue
        summary = clean_summary_text(raw_desc)
        if ex_lower or kw_lower:
            hay = f"{title} {summary} {source_name} {link}".lower()
            if ex_lower and any(ex in hay for ex in ex_lower):
                continue
            if kw_lower and not any(kw in hay for kw in kw_lower):
                continue
        items.append(format_feed_line(title, pub, summary, link, source_name=source_name))
        if len(items) >= limit:
            break
    return items, raw_count


def parse_feed_entries(
    xml_text: str,
    limit: int = 5,
    max_age_hours: int | None = None,
    filter_keywords: list[str] | None = None,
    exclude_keywords: list[str] | None = None,
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> list[str]:
    """Parse RSS 2.0, Atom 1.0, or RSS 1.0 (RDF) into 'title (date) — summary | link' lines."""
    items, _ = _parse_feed_with_stats(
        xml_text,
        limit=limit,
        max_age_hours=max_age_hours,
        filter_keywords=filter_keywords,
        exclude_keywords=exclude_keywords,
        since_utc=since_utc,
        until_utc=until_utc,
    )
    return items


def adjust_gnews_when_url(url: str, since_utc: datetime | None, until_utc: datetime | None) -> str:
    if (
        since_utc is not None
        and until_utc is not None
        and "news.google.com/rss/search" in url
        and re.search(r"when:\d+[hd]", url)
    ):
        span_hours = max(1.0, (until_utc - since_utc).total_seconds() / 3600.0)
        req_hours = max(2, math.ceil(span_hours) + 1)
        token = f"when:{req_hours}h" if req_hours <= 48 else f"when:{math.ceil(req_hours / 24)}d"
        return re.sub(r"when:\d+[hd]", token, url)
    return url


def fetch_single_xml_feed(
    spec: (
        tuple[str, str, int, str | None]
        | tuple[str, str, int, str | None, int | None, list[str] | None]
        | tuple[str, str, int, str | None, int | None, list[str] | None, list[str] | None]
    ),
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> tuple[str, list[str], str | None]:
    if len(spec) == 4:
        key, url, limit, fallback = spec
        max_age_hours, filter_keywords, exclude_keywords = None, None, None
    elif len(spec) == 6:
        key, url, limit, fallback, max_age_hours, filter_keywords = spec
        exclude_keywords = None
    else:
        key, url, limit, fallback, max_age_hours, filter_keywords, exclude_keywords = spec
    url = adjust_gnews_when_url(url, since_utc, until_utc)
    fallback = adjust_gnews_when_url(fallback, since_utc, until_utc) if fallback else None
    try:
        entries, _ = _parse_feed_with_stats(
            http_get_text(url, timeout=15),
            limit=limit,
            max_age_hours=max_age_hours,
            filter_keywords=filter_keywords,
            exclude_keywords=exclude_keywords,
            since_utc=since_utc,
            until_utc=until_utc,
        )
        return key, entries, None
    except Exception as exc:
        if fallback:
            try:
                entries, _ = _parse_feed_with_stats(
                    http_get_text(fallback, timeout=15),
                    limit=limit,
                    max_age_hours=max_age_hours,
                    filter_keywords=filter_keywords,
                    exclude_keywords=exclude_keywords,
                    since_utc=since_utc,
                    until_utc=until_utc,
                )
                return key, entries, f"used fallback ({fallback}) after primary error: {exc}"
            except Exception as fb_exc:
                return key, [], f"primary failed ({exc}); fallback failed ({fb_exc})"
        return key, [], str(exc)


def fetch_launch_library(
    url: str,
    key: str,
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> tuple[str, list[str], str | None]:
    try:
        ll = http_get_json(url, timeout=12)
        out: list[str] = []
        eff_since = since_utc.astimezone(timezone.utc) if since_utc is not None else None
        max_future = (until_utc.astimezone(timezone.utc) + timedelta(minutes=10)) if until_utc is not None else None
        for r in ll.get("results", []):
            name = r.get("name", "")
            net = r.get("net", "")
            if key == "spacex_previous_launches" and eff_since is not None:
                net_dt = parse_entry_datetime(net)
                if net_dt is not None and (net_dt < eff_since or (max_future is not None and net_dt > max_future)):
                    continue
            status = (r.get("status") or {}).get("abbrev", "")
            lsp = ((r.get("launch_service_provider") or {}).get("name") or "").strip()
            rocket_cfg = (r.get("rocket") or {}).get("configuration") or {}
            rocket = (rocket_cfg.get("full_name") or rocket_cfg.get("name") or "").strip()
            pad = r.get("pad") or {}
            pad_name = (pad.get("name") or "").strip()
            loc_name = ((pad.get("location") or {}).get("name") or "").strip()
            pad_str = ", ".join(p for p in (pad_name, loc_name) if p)
            mission = r.get("mission") or {}
            orbit = ((mission.get("orbit") or {}).get("abbrev") or (mission.get("orbit") or {}).get("name") or "").strip()
            desc = clean_summary_text(mission.get("description") or "", 260)

            slug = str(r.get("slug") or "").strip()
            detail_url = f"https://spacelaunchnow.me/launch/{slug}" if slug else ""
            if not detail_url:
                for field_name in ("infoURLs", "vidURLs"):
                    for item in r.get(field_name) or []:
                        cand = item.get("url", "") if isinstance(item, dict) else (item if isinstance(item, str) else "")
                        if cand.startswith("https://"):
                            detail_url = cand
                            break
                    if detail_url:
                        break

            parts = [f"{name} | NET: {net} | {status}"]
            if lsp or rocket:
                parts.append(f"Provider/Rocket: {' / '.join(p for p in (lsp, rocket) if p)}")
            if pad_str:
                parts.append(f"Pad: {pad_str}")
            if orbit:
                parts.append(f"Orbit: {orbit}")
            if desc:
                parts.append(f"Mission: {desc}")
            if detail_url:
                parts.append(detail_url)
            out.append(" | ".join(parts))
        return key, out, None
    except Exception as exc:
        return key, [], str(exc)


def _append_gsw_injuries(out: list[str], summary_data: dict) -> None:
    for inj_team in summary_data.get("injuries") or []:
        t_abbr = ((inj_team.get("team") or {}).get("abbreviation") or "").upper()
        if t_abbr not in ("GS", "GSW"):
            continue
        inj_list = []
        for item in (inj_team.get("injuries") or [])[:8]:
            p_name = (item.get("athlete") or {}).get("displayName") or ""
            st = item.get("status") or ""
            detail = clean_summary_text(item.get("shortComment") or (item.get("details") or {}).get("type") or "", 100)
            if p_name:
                inj_list.append(f"{p_name}: {st}" + (f" ({detail})" if detail else ""))
        if inj_list:
            out.append("Injuries GSW: " + "; ".join(inj_list))


def fetch_espn_warriors(
    team_url: str,
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> tuple[str, list[str], str | None]:
    """Fetch Warriors record, window-scoped completed game (+ box score/injuries), and next scheduled game."""
    out: list[str] = []
    eff_since = since_utc.astimezone(timezone.utc) if since_utc is not None else None
    max_future = (until_utc.astimezone(timezone.utc) + timedelta(minutes=10)) if until_utc is not None else None
    try:
        team_data = http_get_json(team_url, timeout=12)
        team = team_data.get("team", {})
        rec_items = (team.get("record") or {}).get("items") or []
        summary = rec_items[0].get("summary", "") if rec_items else ""
        standing = team.get("standingSummary", "")
        if summary or standing:
            out.append(f"Record: {summary} ({standing})" if standing else f"Record: {summary}")

        sched_url = team_url.rstrip("/") + "/schedule"
        sched = http_get_json(sched_url, timeout=12)
        completed: list[tuple[str, str, str]] = []
        upcoming: list[tuple[str, str]] = []
        for ev in sched.get("events", []):
            comps = ev.get("competitions") or []
            if not comps:
                continue
            comp = comps[0]
            status_type = (comp.get("status") or {}).get("type") or {}
            date_str = ev.get("date", "")
            short_name = ev.get("shortName") or ev.get("name") or ""
            ev_id = str(ev.get("id") or "").strip()
            if status_type.get("completed"):
                scores = []
                for c in comp.get("competitors", []):
                    abbr = (c.get("team") or {}).get("abbreviation", "")
                    sc = (c.get("score") or {}).get("displayValue", "")
                    wl = "W" if c.get("winner") else "L"
                    scores.append(f"{abbr} {sc}({wl})")
                completed.append((ev_id, f"Last: {short_name} ({date_str}) | {' vs '.join(scores)}", date_str))
            else:
                upcoming.append((ev_id, f"Next: {short_name} ({date_str})"))

        got_injuries = False
        if completed:
            last_event_id, last_line, last_date_str = completed[-1]
            game_dt = parse_entry_datetime(last_date_str)
            in_window = True if (eff_since is None or game_dt is None) else game_dt >= (eff_since - timedelta(hours=4))
            if in_window:
                out.append(last_line)
                if last_event_id:
                    try:
                        box_url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={last_event_id}"
                        summary_data = http_get_json(box_url, timeout=12)
                        out.append(f"BoxScore URL: https://www.espn.com/nba/boxscore/_/gameId/{last_event_id}")

                        hdr_comps = (summary_data.get("header") or {}).get("competitions") or []
                        if hdr_comps:
                            q_parts = []
                            for c in hdr_comps[0].get("competitors", []):
                                abbr = (c.get("team") or {}).get("abbreviation", "")
                                total_sc = c.get("score", "")
                                ls = "-".join(str(x.get("displayValue", "")) for x in c.get("linescores") or [])
                                if ls:
                                    q_parts.append(f"{abbr} {ls} ({total_sc})")
                            if q_parts:
                                out.append(f"Linescore: {' | '.join(q_parts)}")

                        for team_block in (summary_data.get("boxscore") or {}).get("players", []):
                            t_info = team_block.get("team") or {}
                            abbr = (t_info.get("abbreviation") or "").upper()
                            if abbr not in ("GS", "GSW") and "warriors" not in (t_info.get("displayName") or "").lower():
                                continue
                            stat_groups = team_block.get("statistics") or []
                            if not stat_groups:
                                continue
                            sg = stat_groups[0]
                            labels = [str(x).upper() for x in (sg.get("labels") or sg.get("names") or [])]
                            idx_map = {lbl: idx for idx, lbl in enumerate(labels)}
                            want_cols = ("MIN", "PTS", "REB", "AST", "FG", "3PT", "+/-")
                            for ath in sg.get("athletes") or []:
                                name = (ath.get("athlete") or {}).get("displayName") or ""
                                stats = ath.get("stats") or []
                                if not name:
                                    continue
                                if not stats:
                                    reason = (ath.get("reason") or "DNP").strip()
                                    out.append(f"BoxScore GSW: {name} ({reason})")
                                    continue
                                role = "Starter" if ath.get("starter") else "Bench"
                                vals = []
                                for col in want_cols:
                                    ci = idx_map.get(col)
                                    if ci is not None and ci < len(stats):
                                        vals.append(f"{col}={stats[ci]}")
                                out.append(f"BoxScore GSW: {name} ({role}) {' '.join(vals)}")
                            totals = sg.get("totals") or []
                            if totals:
                                t_vals = [f"{col}={totals[idx_map[col]]}" for col in want_cols if col in idx_map and idx_map[col] < len(totals)]
                                if t_vals:
                                    out.append(f"BoxScore GSW Totals: {' '.join(t_vals)}")

                        article = summary_data.get("article") or {}
                        headline = clean_summary_text(article.get("headline") or "", 140)
                        story = clean_summary_text(article.get("story") or article.get("description") or "", 260)
                        if headline or story:
                            out.append(f"Recap: {headline} — {story}".strip(" —"))

                        _append_gsw_injuries(out, summary_data)
                        got_injuries = True
                    except Exception as exc:
                        print(f"[warn] gsw_espn_summary boxscore: {exc}", file=sys.stderr)
            else:
                out.append(f"No completed Warriors game in this window (latest prior: {last_line})")

        if not got_injuries and upcoming and upcoming[0][0]:
            try:
                next_url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={upcoming[0][0]}"
                _append_gsw_injuries(out, http_get_json(next_url, timeout=12))
            except Exception:
                pass

        try:
            news_data: dict = {}
            for news_url in (
                "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news?team=9&limit=5",
                "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/news?team=9&limit=5",
            ):
                try:
                    cand = http_get_json(news_url, timeout=12)
                    if isinstance(cand, dict) and cand.get("articles") is not None:
                        news_data = cand
                        break
                except Exception:
                    continue
            for art in (news_data.get("articles") or [])[:5]:
                hl = clean_summary_text(art.get("headline") or "", 140)
                pub = str(art.get("published") or "").strip()
                if eff_since is not None:
                    pub_dt = parse_entry_datetime(pub)
                    if pub_dt is not None and (pub_dt < eff_since or (max_future is not None and pub_dt > max_future)):
                        continue
                desc = clean_summary_text(art.get("description") or "", 180)
                web_href = (((art.get("links") or {}).get("web") or {}).get("href") or "").strip()
                if hl:
                    line = f"News GSW: {hl}" + (f" ({pub})" if pub else "")
                    if desc and desc.lower() != hl.lower():
                        line += f" — {desc}"
                    if web_href:
                        line += f" | {web_href}"
                    out.append(line)
        except Exception as exc:
            print(f"[warn] gsw_espn_summary news: {exc}", file=sys.stderr)
        if upcoming:
            out.append(upcoming[0][1])
        return "gsw_espn_summary", out, None
    except Exception as exc:
        return "gsw_espn_summary", out, str(exc)


def fetch_sources_from_registry(
    sources_path: Path | None = None,
    since_utc: datetime | None = None,
    until_utc: datetime | None = None,
) -> tuple[dict[str, list[str]], dict[str, str], dict[str, list[dict]]]:
    """Fetch all enabled RSS/API entries from sources.json and collect enabled manual sources."""
    reg = load_sources_registry(sources_path)
    section_excludes: dict[str, list[str]] = {}
    for sec_cfg in reg.get("sections", []):
        sec_id = str(sec_cfg.get("id") or "").strip()
        ex_list = [str(k).strip() for k in (sec_cfg.get("exclude_keywords") or []) if str(k).strip()]
        if sec_id and ex_list:
            section_excludes[sec_id] = ex_list
    sources = reg.get("sources", [])

    xml_specs: list[tuple[str, str, int, str | None, int | None, list[str] | None, list[str] | None]] = []
    api_entries: list[dict] = []
    manual_by_section: dict[str, list[dict]] = {}

    for src in sources:
        if not src.get("enabled", True):
            continue
        kind = str(src.get("kind") or "").lower()
        sid = str(src.get("id") or "").strip()
        url = str(src.get("url") or "").strip()
        if not sid or not url:
            continue
        sec = str(src.get("section") or "other")
        if kind == "rss":
            limit = min(30, max(1, int(src.get("limit") or 5)))
            fb = str(src.get("fallback_url") or "").strip() or None
            if since_utc is not None:
                max_age_hours = None
            else:
                raw_age = src.get("max_age_hours")
                max_age_hours = int(raw_age) if raw_age is not None else 24
            filter_keywords = [
                str(k).strip() for k in (src.get("filter_keywords") or []) if str(k).strip()
            ] or None
            merged_ex = list(dict.fromkeys(
                section_excludes.get(sec, [])
                + [str(k).strip() for k in (src.get("exclude_keywords") or []) if str(k).strip()]
            )) or None
            xml_specs.append((sid, url, limit, fb, max_age_hours, filter_keywords, merged_ex))
        elif kind == "api":
            api_entries.append(src)
        else:
            manual_by_section.setdefault(sec, []).append(
                {
                    "name": src.get("name", sid),
                    "kind": kind,
                    "url": url,
                    "note": src.get("note", ""),
                    "fallback_url": src.get("fallback_url", ""),
                }
            )

    hints: dict[str, list[str]] = {}
    errors: dict[str, str] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        futures: list[concurrent.futures.Future] = [
            pool.submit(fetch_single_xml_feed, spec, since_utc, until_utc) for spec in xml_specs
        ]
        for api in api_entries:
            sid = str(api["id"])
            url = str(api["url"])
            if "ll.thespacedevs.com" in url:
                out_key = "upcoming_launches" if sid == "ll2_upcoming" else (
                    "spacex_previous_launches" if sid == "ll2_spacex_prev" else sid
                )
                futures.append(pool.submit(fetch_launch_library, url, out_key, since_utc, until_utc))
            elif "site.api.espn.com" in url:
                futures.append(pool.submit(fetch_espn_warriors, url, since_utc, until_utc))

        for fut in futures:
            key, items, err = fut.result()
            hints[key] = items
            if err:
                errors[key] = err
                print(f"[warn] {key}: {err}", file=sys.stderr)

    return hints, errors, manual_by_section


def get_last_generated_utc(repo_root: Path | None = None) -> datetime | None:
    """Return UTC timestamp of the last published Private Newspaper from git history."""
    root = repo_root or REPO_ROOT
    try:
        proc = subprocess.run(
            ["git", "log", "-1", "--format=%s%n%cI", "--", "editions.enc.json"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    lines = proc.stdout.splitlines()
    if lines:
        m = re.search(
            r"\bgenerated=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2}))",
            lines[0],
        )
        if m:
            dt = parse_entry_datetime(m.group(1))
            if dt is not None:
                return dt
    if len(lines) >= 2 and lines[1].strip():
        return parse_entry_datetime(lines[1].strip())
    return None


def build_edition_meta(since_utc: datetime | None = None, now_utc: datetime | None = None) -> dict:
    until_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    if since_utc is None:
        since_utc = get_last_generated_utc() or (until_utc - timedelta(hours=24))
    since_utc = since_utc.astimezone(timezone.utc).replace(microsecond=0)
    if since_utc >= until_utc:
        since_utc = until_utc - timedelta(minutes=1)

    since_sgt = since_utc.astimezone(SGT)
    now_sgt = until_utc.astimezone(SGT)
    weekday = WEEKDAYS_ZH[now_sgt.weekday()]
    run_date = f"{now_sgt.year}年{now_sgt.month}月{now_sgt.day}日（{weekday}）"
    fmt = "%Y-%m-%d %H:%M" if since_sgt.year != now_sgt.year else "%m-%d %H:%M"
    run_time = f"{since_sgt.strftime(fmt)} – {now_sgt.strftime(fmt)} SGT"
    generated_time = now_sgt.strftime("%Y-%m-%d %H:%M SGT")

    return {
        "now_sgt": now_sgt,
        "since_utc": since_utc,
        "until_utc": until_utc,
        "WINDOW_START_UTC": since_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "WINDOW_END_UTC": until_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "RUN_DATE": run_date,
        "RUN_TIME": run_time,
        "GENERATED_TIME": generated_time,
        "EDITION_KICKER": "DIGITAL EDITION · SGT",
        "EDITION_TITLE": "Private Newspaper",
    }


def build_base(since_utc: datetime | None = None, now_utc: datetime | None = None) -> dict:
    return {
        **build_edition_meta(since_utc=since_utc, now_utc=now_utc),
        **fetch_weather(),
        **fetch_fx(),
    }


def build_optional_blocks(payload: dict) -> dict[str, str]:
    """Build conditional HTML blocks so empty tables or optional notes are omitted cleanly."""
    weather_note = str(payload.get("WEATHER_NOTE") or "").strip()
    weather_note_block = f'<div class="weather-note">{weather_note}</div>' if weather_note else ""

    gsw_rows = str(payload.get("GSW_BOXSCORE_ROWS") or "").strip()
    if gsw_rows:
        gsw_title = str(payload.get("GSW_BOXSCORE_TITLE") or "最近一场").strip()
        gsw_caption = str(payload.get("GSW_BOXSCORE_CAPTION") or "").strip()
        cap_html = f'\n      <div class="table-caption">{gsw_caption}</div>' if gsw_caption else ""
        gsw_block = (
            f'<div class="table-wrap">\n'
            f'        <table>\n'
            f'          <thead>\n'
            f'            <tr>\n'
            f'              <th>球员（{gsw_title}）</th>\n'
            f'              <th class="num">MIN</th>\n'
            f'              <th class="num">PTS</th>\n'
            f'              <th class="num">REB</th>\n'
            f'              <th class="num">AST</th>\n'
            f'              <th class="num">FG</th>\n'
            f'              <th class="num">3PT</th>\n'
            f'              <th class="num">+/-</th>\n'
            f'              <th>场上表现与状态备注</th>\n'
            f'            </tr>\n'
            f'          </thead>\n'
            f'          <tbody>\n'
            f'            {gsw_rows}\n'
            f'          </tbody>\n'
            f'        </table>\n'
            f'      </div>{cap_html}'
        )
    else:
        gsw_block = ""

    hlt_rows = str(payload.get("HLT_TABLE_ROWS") or "").strip()
    if hlt_rows:
        hlt_caption = str(payload.get("HLT_TABLE_CAPTION") or "").strip()
        cap_html = f'\n      <div class="table-caption">{hlt_caption}</div>' if hlt_caption else ""
        hlt_block = (
            f'<div class="table-wrap">\n'
            f'        <table>\n'
            f'          <thead>\n'
            f'            <tr>\n'
            f'              <th>渠道 / 单品维度</th>\n'
            f'              <th class="num">关键数据 / 评价数</th>\n'
            f'              <th>近期动态与消费者真实风评摘要</th>\n'
            f'            </tr>\n'
            f'          </thead>\n'
            f'          <tbody>\n'
            f'            {hlt_rows}\n'
            f'          </tbody>\n'
            f'        </table>\n'
            f'      </div>{cap_html}'
        )
    else:
        hlt_block = ""

    return {
        "WEATHER_NOTE_BLOCK": weather_note_block,
        "GSW_BOXSCORE_BLOCK": gsw_block,
        "HLT_TABLE_BLOCK": hlt_block,
    }


def load_notify_config() -> dict[str, str]:
    """Load SMTP notification settings from local .notify.json (gitignored) or env vars."""
    cfg: dict[str, str] = {}
    cfg_path = REPO_ROOT / ".notify.json"
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update({str(k): str(v) for k, v in raw.items() if v is not None})
        except Exception as exc:
            print(f"[warn] failed to parse .notify.json: {exc}", file=sys.stderr)

    env_map = {
        "smtp_host": "NEWSPAPER_SMTP_HOST",
        "smtp_port": "NEWSPAPER_SMTP_PORT",
        "smtp_user": "NEWSPAPER_SMTP_USER",
        "smtp_pass": "NEWSPAPER_SMTP_PASS",
        "notify_to": "NEWSPAPER_NOTIFY_TO",
        "site_url": "NEWSPAPER_SITE_URL",
    }
    for k, env_k in env_map.items():
        if os.environ.get(env_k):
            cfg[k] = os.environ[env_k]
    return cfg


def send_email_notification(
    run_date: str,
    run_time: str,
    generated_time: str,
    summary_bullets: list[str] | None = None,
    strict: bool = False,
) -> bool:
    """Send a completion email via SMTP (Gmail App Password or any SMTP server)."""
    cfg = load_notify_config()
    smtp_user = cfg.get("smtp_user", "").strip()
    smtp_pass = cfg.get("smtp_pass", "").strip()
    if not smtp_user or not smtp_pass:
        if strict:
            raise RuntimeError("Missing smtp_user / smtp_pass in .notify.json or environment variables.")
        return False

    smtp_host = cfg.get("smtp_host", "smtp.gmail.com").strip()
    smtp_port = cfg.get("smtp_port", "465")
    notify_to = cfg.get("notify_to", smtp_user).strip()
    site_url = cfg.get("site_url", "https://jonathanzhuxh.github.io/app_newspaper/").strip()

    msg = EmailMessage()
    msg["Subject"] = f"[Private Newspaper] {run_date} 已生成"
    msg["From"] = smtp_user
    msg["To"] = notify_to

    lines = [
        f"{run_date} Private Newspaper 已生成并推送至 GitHub Pages。",
        "",
        f"覆盖窗口：{run_time}",
        f"生成时间：{generated_time}",
        f"阅读地址：{site_url}",
    ]
    if summary_bullets:
        lines.append("")
        lines.append("本期摘要：")
        for b in summary_bullets[:10]:
            lines.append(f"- {b}")
    msg.set_content("\n".join(lines))

    try:
        smtp_port = int(smtp_port)
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15, context=ssl.create_default_context()) as server:
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                server.starttls(context=ssl.create_default_context())
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        print(f"Notification email sent to {notify_to}")
        return True
    except Exception as exc:
        if strict:
            raise
        print(f"[warn] email notification failed: {exc}", file=sys.stderr)
        return False


def update_memory_log(memory_path: Path, header: str, summary_bullets: list[str], now_str: str) -> None:
    text = memory_path.read_text(encoding="utf-8") if memory_path.exists() else "# **Daily Brief Memory Log**\n\n## **二、近期已播报新闻记录**\n"
    text = re.sub(r"最后更新：.*", f"最后更新：{now_str}", text, count=1)

    new_block = f"### **{header}**\n\n" + "\n".join(f"* {b}" for b in summary_bullets) + "\n"
    marker = "## **二、近期已播报新闻记录"
    idx = text.find(marker)
    if idx == -1:
        text = text.rstrip() + "\n\n" + marker + "**\n\n" + new_block
    else:
        line_end = text.find("\n", idx)
        prefix = text[: line_end + 1]
        rest = text[line_end + 1 :].lstrip("\n")
        sections = re.split(r"(?=^### \*\*)", rest, flags=re.M)
        kept = [s.strip() for s in sections if s.strip()][:1]
        text = prefix + "\n" + new_block + ("\n" + "\n\n".join(kept) + "\n" if kept else "")

    memory_path.parent.mkdir(parents=True, exist_ok=True)
    memory_path.write_text(text, encoding="utf-8")


def encrypt_editions() -> None:
    """Bundle the local plaintext Private Newspaper and publish ONLY ciphertext."""
    key_file = REPO_ROOT / "newspaper-key.json"
    if not key_file.exists():
        raise RuntimeError(
            "newspaper-key.json is missing. Generate it in the private portal (Profile → 应用加密密钥) "
            "and put it in the repo root; refusing to publish plaintext."
        )
    bundle: dict = {}
    for name in ("index",):
        path = REPO_ROOT / f"{name}.html"
        if path.exists():
            bundle[name] = path.read_text(encoding="utf-8")
    node = shutil.which("node") or next(
        (c for c in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if Path(c).exists()), None)
    if not node:
        raise RuntimeError("node not found. Install it (brew install node); refusing to publish plaintext.")
    tmp = REPO_ROOT / ".editions.plain.json"
    try:
        tmp.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        subprocess.run(
            [node, str(REPO_ROOT / "scripts/encrypt-envelope.mjs"), "newspaper",
             str(key_file), str(tmp), str(REPO_ROOT / "editions.enc.json")],
            cwd=REPO_ROOT, check=True,
        )
    finally:
        tmp.unlink(missing_ok=True)


def run_git(args: list[str], use_caffeinate: bool = False) -> None:
    cmd = (["caffeinate", "-i"] if use_caffeinate and platform.system() == "Darwin" else []) + ["git", *args]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)


def render_edition_html(base: dict, payload: dict, template_dir: Path) -> str:
    replacements = {k: v for k, v in base.items() if isinstance(v, str)}
    for k in SECTION_LIST_KEYS:
        replacements[k] = "<li>本期窗口内无重大新增动态。</li>"
    replacements["SOURCES_ITEMS"] = "<li>本期无额外外部链接。</li>"

    for k, v in payload.items():
        if k != "MEMORY_SUMMARY" and isinstance(v, str) and v.strip():
            replacements[k] = v.strip()

    replacements.update(build_optional_blocks(payload))

    tpl_path = template_dir / "edition-template.html"
    tpl_html = tpl_path.read_text(encoding="utf-8")
    css_marker = "<!-- SHARED_EDITION_CSS -->"
    if tpl_html.count(css_marker) != 1:
        raise RuntimeError(f"Expected one shared CSS marker in {tpl_path.name}")
    css = (template_dir / "edition.css").read_text(encoding="utf-8")
    tpl_html = tpl_html.replace(css_marker, css, 1)
    for k, v in replacements.items():
        tpl_html = tpl_html.replace("{{" + k + "}}", v)

    leftover = re.findall(r"\{\{.*?\}\}", tpl_html)
    if leftover:
        raise RuntimeError(f"Unreplaced template placeholders: {leftover}")
    return tpl_html


def main() -> int:
    parser = argparse.ArgumentParser(description="Private Newspaper local helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_base = sub.add_parser("base", help="Fetch weather, FX, timestamps, and RSS/API hints from sources.json")
    p_base.add_argument("--since", default="", help="Optional ISO-8601 UTC/offset override for window start")
    p_base.add_argument("--sources-file", default="", help="Optional custom path to sources.json")

    p_pub = sub.add_parser("publish", help="Render template from JSON, update memory, commit, push and notify")
    p_pub.add_argument("--since", default="", help="Optional ISO-8601 UTC/offset override for window start")
    p_pub.add_argument("--json-file", required=True, help="Path to JSON file with news sections")
    p_pub.add_argument("--no-push", action="store_true", help="Render and commit locally without pushing")
    notify = p_pub.add_mutually_exclusive_group()
    notify.add_argument("--notify", action="store_true", help="Opt in to a link-only email after a successful push")
    notify.add_argument("--no-notify", action="store_true", help="Skip email notification (default)")

    sub.add_parser("test-email", help="Send a test completion email using .notify.json or env vars")

    args = parser.parse_args()

    since_override: datetime | None = None
    if getattr(args, "since", "").strip():
        since_override = parse_entry_datetime(args.since.strip())
        if since_override is None:
            raise ValueError(f"Invalid --since ISO-8601 timestamp: {args.since}")

    if args.cmd == "test-email":
        base = build_edition_meta()
        send_email_notification(
            base["RUN_DATE"],
            base["RUN_TIME"],
            base["GENERATED_TIME"],
            summary_bullets=["这是一封来自 brief_helper.py 的测试通知邮件。"],
            strict=True,
        )
        return 0

    if args.cmd == "base":
        base = build_base(since_utc=since_override)
        since_utc = base.pop("since_utc")
        until_utc = base.pop("until_utc")
        base.pop("now_sgt", None)
        src_path = Path(args.sources_file) if args.sources_file else None
        hints, errors, manual_sources = fetch_sources_from_registry(
            src_path, since_utc=since_utc, until_utc=until_utc
        )
        base["rss_hints"] = hints
        base["manual_sources"] = manual_sources
        if errors:
            base["rss_errors"] = errors
        print(json.dumps(base, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "publish":
        base = build_base(since_utc=since_override)
        now_sgt = base.pop("now_sgt")
        base.pop("since_utc", None)
        base.pop("until_utc", None)

        payload = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
        html = render_edition_html(base, payload, REPO_ROOT / "template")

        (REPO_ROOT / "index.html").write_text(html, encoding="utf-8")

        mem_bullets = payload.get("MEMORY_SUMMARY") or []
        if isinstance(mem_bullets, list) and mem_bullets:
            mem_header = f"{now_sgt.strftime('%Y-%m-%d')} Private Newspaper（{base['RUN_TIME']}）"
            update_memory_log(
                REPO_ROOT / "memory/memory-log.md",
                mem_header,
                [str(x) for x in mem_bullets],
                base["GENERATED_TIME"],
            )

        encrypt_editions()
        run_git(["add", "editions.enc.json"])
        status = subprocess.run(["git", "diff", "--cached", "--quiet", "--", "editions.enc.json"], cwd=REPO_ROOT)
        if status.returncode not in (0, 1):
            status.check_returncode()
        pushed = False
        if status.returncode == 1:
            run_git(
                [
                    "commit", "--only", "-m",
                    f"chore(brief): publish Private Newspaper (generated={base['WINDOW_END_UTC']})",
                    "--", "editions.enc.json",
                ]
            )
            if not args.no_push:
                run_git(["push", "origin", "main"], use_caffeinate=True)
                pushed = True
        else:
            print("No changes to commit.")

        if args.notify and pushed:
            send_email_notification(
                base["RUN_DATE"],
                base["RUN_TIME"],
                base["GENERATED_TIME"],
            )

        print(f"Published encrypted editions.enc.json ({base['GENERATED_TIME']})")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
