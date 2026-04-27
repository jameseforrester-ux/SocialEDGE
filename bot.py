#!/usr/bin/env python3
"""
Social Media & Polymarket Monitor Bot
Monitors: Elon Musk X, White House X, MrBeast YouTube + correlates Polymarket markets.
"""

import os
import json
import logging
import asyncio
import math
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Tuple, Any

import numpy as np
import tweepy
import requests
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.constants import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv

load_dotenv()

# ──────────────────────────────────────────────────────────────
# LOGGING
# ──────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# CONFIGURATION  ← Fill API keys here or in .env
# ──────────────────────────────────────────────────────────────
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8598130653:AAGiup-jVp4F8GHFieDJDuh5cd9ucadz5V8")

# Twitter/X  ─ get a Bearer Token at developer.twitter.com
TWITTER_BEARER_TOKEN = os.getenv("TWITTER_BEARER_TOKEN", "YOUR_TWITTER_BEARER_TOKEN")

# YouTube Data API v3  ─ get a key at console.cloud.google.com
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "YOUR_YOUTUBE_API_KEY")

# Twitter account IDs (numeric)
ELON_TWITTER_ID     = "44196397"             # @elonmusk
WHITEHOUSE_TWITTER_ID = "1323730225067339784" # @WhiteHouse (current)

# MrBeast main channel
MRBEAST_CHANNEL_ID = "UCX6OQ3DkcsbYNE6H8uQQuVA"

# Polling cadence (seconds)
TWITTER_POLL_INTERVAL    = 900   # 15 min  – respects free-tier rate limits
YOUTUBE_POLL_INTERVAL    = 600   # 10 min
POLYMARKET_POLL_INTERVAL = 900   # 15 min

# Analytics
MA_WINDOW = 10          # Moving-average window (# of recent videos)

# MrBeast video milestones to notify (views)
VIDEO_MILESTONES = [
    1_000_000, 2_000_000, 3_000_000, 4_000_000, 5_000_000,
    10_000_000, 20_000_000, 30_000_000, 40_000_000, 50_000_000,
    100_000_000, 200_000_000,
]
# Channel cumulative-view milestone step
CHANNEL_VIEW_STEP = 500_000_000   # every 500 M

# Polymarket public API endpoints (no auth required)
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API  = "https://clob.polymarket.com"

STATE_FILE = "monitor_state.json"

# ──────────────────────────────────────────────────────────────
# STATE  (persisted to JSON)
# ──────────────────────────────────────────────────────────────

def _default_state() -> Dict:
    return {
        "chat_ids": [],
        "elon": {
            "tweet_log": [],        # [{id, text, created_at, date_str}]
            "last_tweet_id": None,
            "daily_counts": {},     # {"YYYY-MM-DD": int}
        },
        "whitehouse": {
            "tweet_log": [],
            "last_tweet_id": None,
            "daily_counts": {},
        },
        "mrbeast": {
            "videos": {},           # {video_id: {...}}
            "video_order": [],      # video_ids newest-first
            "channel_total_views": 0,
            "channel_subscribers": 0,
            "last_milestone_step": 0,   # units of CHANNEL_VIEW_STEP
            "last_video_id": None,
        },
        "polymarket": {
            "elon_markets": [],
            "whitehouse_markets": [],
            "mrbeast_markets": [],
        },
    }


state: Dict = _default_state()


def load_state():
    global state
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                loaded = json.load(f)
            for k in state:
                if k in loaded:
                    state[k] = loaded[k]
            logger.info("State loaded.")
        except Exception as exc:
            logger.error(f"State load failed: {exc}")


def save_state():
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2, default=str)
    except Exception as exc:
        logger.error(f"State save failed: {exc}")


# ──────────────────────────────────────────────────────────────
# ANALYTICS
# ──────────────────────────────────────────────────────────────

def linear_regression(x: List[float], y: List[float]) -> Tuple[float, float]:
    """Returns (slope, intercept) for y = slope·x + intercept."""
    if len(x) < 2:
        return 0.0, float(y[0]) if y else 0.0
    m, b = np.polyfit(np.array(x, float), np.array(y, float), 1)
    return float(m), float(b)


def project(slope: float, intercept: float, x: float) -> float:
    return slope * x + intercept


def simple_moving_average(values: List[float], window: int) -> List[float]:
    sma = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1): i + 1]
        sma.append(float(np.mean(chunk)))
    return sma


# ── Tweet analytics ──────────────────────────────────────────

def get_tweet_analytics(acct: str) -> Dict:
    """
    Returns daily-count trend + linear projections for 'elon' or 'whitehouse'.
    """
    daily = state[acct]["daily_counts"]
    if len(daily) < 2:
        return {"error": "Not enough data yet (need ≥ 2 days)"}

    days_sorted = sorted(daily.keys())
    base = datetime.strptime(days_sorted[0], "%Y-%m-%d")
    x = [(datetime.strptime(d, "%Y-%m-%d") - base).days for d in days_sorted]
    y = [daily[d] for d in days_sorted]

    slope, intercept = linear_regression(x, y)
    avg_all  = float(np.mean(y))
    avg_7d   = float(np.mean(y[-7:] if len(y) >= 7 else y))
    last_x   = x[-1]

    return {
        "days_tracked":  len(days_sorted),
        "total_tweets":  sum(y),
        "avg_per_day":   avg_all,
        "avg_7day":      avg_7d,
        "slope":         slope,          # daily rate-of-change
        "intercept":     intercept,
        "proj_7d":       max(0.0, project(slope, intercept, last_x + 7)),
        "proj_30d":      max(0.0, project(slope, intercept, last_x + 30)),
        "daily":         dict(zip(days_sorted, y)),
        "last_x":        last_x,
    }


# ── MrBeast analytics ────────────────────────────────────────

def get_mrbeast_analytics() -> Dict:
    mb     = state["mrbeast"]
    order  = mb["video_order"]
    vids   = mb["videos"]

    counts = [vids[vid]["views"] for vid in order if vid in vids and vids[vid]["views"] > 0]
    if len(counts) < 2:
        return {"error": "Not enough video data yet (need ≥ 2 videos)"}

    x = list(range(len(counts)))
    slope, intercept = linear_regression(x, counts)
    avg_all  = float(np.mean(counts))
    sma_list = simple_moving_average(counts, MA_WINDOW)
    cur_sma  = sma_list[-1]

    next_x   = len(counts)
    proj_lin = max(0.0, project(slope, intercept, next_x))

    return {
        "video_count":          len(counts),
        "avg_views":            avg_all,
        "current_sma":          cur_sma,
        "slope":                slope,
        "proj_next_linear":     proj_lin,
        "proj_next_sma":        cur_sma,
        "recent_5":             counts[-5:],
        "channel_total_views":  mb["channel_total_views"],
        "subscribers":          mb["channel_subscribers"],
    }


# ── Polymarket position evaluator ────────────────────────────

def _parse_list(raw) -> List:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return []
    return []


def get_on_track_positions(markets: List[Dict], top_n: int = 3) -> List[Dict]:
    """
    Returns up to top_n markets ranked by their leading outcome probability.
    """
    results = []
    for m in markets[:8]:
        outcomes = _parse_list(m.get("outcomes", []))
        prices   = _parse_list(m.get("outcomePrices", []))
        if not outcomes:
            continue

        outcome_list = []
        for i, label in enumerate(outcomes):
            prob = float(prices[i]) if i < len(prices) else 0.0
            outcome_list.append({"label": label, "prob": prob})

        best = max(outcome_list, key=lambda o: o["prob"])
        slug = m.get("slug", "")

        results.append({
            "question":    m.get("question", "N/A"),
            "slug":        slug,
            "url":         f"https://polymarket.com/event/{slug}" if slug else "N/A",
            "outcomes":    outcome_list,
            "top_outcome": best,
            "end_date":    m.get("endDateIso", ""),
        })

    results.sort(key=lambda r: r["top_outcome"]["prob"], reverse=True)
    return results[:top_n]


# ──────────────────────────────────────────────────────────────
# POLYMARKET  (public REST, no auth)
# ──────────────────────────────────────────────────────────────

def search_poly_markets(query: str, limit: int = 8) -> List[Dict]:
    try:
        r = requests.get(
            f"{GAMMA_API}/markets",
            params={"search": query, "active": "true", "closed": "false", "limit": limit},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        logger.error(f"Polymarket search '{query}': {exc}")
        return []


def refresh_polymarket():
    searches = {
        "elon_markets":      ["elon musk tweets", "elon tweet count", "elon posts"],
        "whitehouse_markets":["white house tweets", "@whitehouse posts"],
        "mrbeast_markets":   ["mrbeast views", "mrbeast youtube", "mrbeast video"],
    }
    for key, queries in searches.items():
        seen: Dict = {}
        for q in queries:
            for m in search_poly_markets(q):
                mid = m.get("id") or m.get("conditionId", "")
                if mid and mid not in seen:
                    seen[mid] = m
        state["polymarket"][key] = list(seen.values())[:10]
        logger.info(f"Polymarket {key}: {len(seen)} markets found")


# ──────────────────────────────────────────────────────────────
# TWITTER / X
# ──────────────────────────────────────────────────────────────

twitter_client: Optional[tweepy.Client] = None


def init_twitter():
    global twitter_client
    if TWITTER_BEARER_TOKEN == "YOUR_TWITTER_BEARER_TOKEN":
        logger.warning("Twitter Bearer Token not set  – tweet monitoring disabled.")
        return
    try:
        twitter_client = tweepy.Client(bearer_token=TWITTER_BEARER_TOKEN, wait_on_rate_limit=True)
        logger.info("Twitter client ready.")
    except Exception as exc:
        logger.error(f"Twitter init: {exc}")


async def fetch_new_tweets(user_id: str, acct: str) -> List[Dict]:
    if not twitter_client:
        return []
    try:
        last_id = state[acct].get("last_tweet_id")
        kwargs: Dict[str, Any] = {
            "id":           user_id,
            "max_results":  100,
            "tweet_fields": ["created_at", "text", "id"],
            "exclude":      ["retweets", "replies"],
        }
        if last_id:
            kwargs["since_id"] = last_id

        resp = twitter_client.get_users_tweets(**kwargs)
        new_tweets: List[Dict] = []

        if resp.data:
            for t in resp.data:
                ts = t.created_at or datetime.now(timezone.utc)
                new_tweets.append({
                    "id":         str(t.id),
                    "text":       t.text,
                    "created_at": ts.isoformat(),
                    "date_str":   ts.strftime("%Y-%m-%d"),
                })
            state[acct]["last_tweet_id"] = str(resp.data[0].id)
            for tw in new_tweets:
                d = tw["date_str"]
                state[acct]["daily_counts"][d] = state[acct]["daily_counts"].get(d, 0) + 1
            # Keep log trimmed
            state[acct]["tweet_log"] = (new_tweets + state[acct]["tweet_log"])[:500]
            save_state()

        return new_tweets

    except tweepy.TooManyRequests:
        logger.warning(f"Twitter rate-limit hit for {acct}")
        return []
    except Exception as exc:
        logger.error(f"Tweet fetch {acct}: {exc}")
        return []


# ──────────────────────────────────────────────────────────────
# YOUTUBE
# ──────────────────────────────────────────────────────────────

youtube_client = None


def init_youtube():
    global youtube_client
    if YOUTUBE_API_KEY == "YOUR_YOUTUBE_API_KEY":
        logger.warning("YouTube API key not set  – YouTube monitoring disabled.")
        return
    try:
        youtube_client = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
        logger.info("YouTube client ready.")
    except Exception as exc:
        logger.error(f"YouTube init: {exc}")


def yt_channel_stats() -> Optional[Dict]:
    if not youtube_client:
        return None
    try:
        resp = youtube_client.channels().list(
            part="statistics", id=MRBEAST_CHANNEL_ID
        ).execute()
        if resp.get("items"):
            s = resp["items"][0]["statistics"]
            return {
                "total_views": int(s.get("viewCount", 0)),
                "subscribers": int(s.get("subscriberCount", 0)),
            }
    except Exception as exc:
        logger.error(f"YT channel stats: {exc}")
    return None


def yt_recent_videos(n: int = 20) -> List[Dict]:
    if not youtube_client:
        return []
    try:
        ch = youtube_client.channels().list(
            part="contentDetails", id=MRBEAST_CHANNEL_ID
        ).execute()
        if not ch.get("items"):
            return []

        playlist_id = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl = youtube_client.playlistItems().list(
            part="contentDetails,snippet", playlistId=playlist_id, maxResults=n
        ).execute()

        vid_ids, meta = [], {}
        for item in pl.get("items", []):
            vid_id = item["contentDetails"]["videoId"]
            vid_ids.append(vid_id)
            meta[vid_id] = {
                "title":        item["snippet"]["title"],
                "published_at": item["snippet"]["publishedAt"],
            }

        if not vid_ids:
            return []

        stats_resp = youtube_client.videos().list(
            part="statistics", id=",".join(vid_ids)
        ).execute()

        videos = []
        for item in stats_resp.get("items", []):
            vid_id = item["id"]
            views  = int(item["statistics"].get("viewCount", 0))
            info   = meta.get(vid_id, {})
            videos.append({
                "id":           vid_id,
                "title":        info.get("title", "Unknown"),
                "views":        views,
                "published_at": info.get("published_at", ""),
                "url":          f"https://youtu.be/{vid_id}",
            })
        return videos

    except HttpError as exc:
        logger.error(f"YouTube HttpError: {exc}")
        return []
    except Exception as exc:
        logger.error(f"YT recent videos: {exc}")
        return []


async def update_mrbeast() -> Dict:
    events: Dict = {"new_video": None, "milestones": [], "channel_milestone": None}

    # Channel stats
    ch = yt_channel_stats()
    if ch:
        mb = state["mrbeast"]
        mb["channel_total_views"] = ch["total_views"]
        mb["channel_subscribers"] = ch["subscribers"]
        new_step = ch["total_views"] // CHANNEL_VIEW_STEP
        if new_step > mb["last_milestone_step"]:
            mb["last_milestone_step"] = new_step
            events["channel_milestone"] = {
                "milestone":    new_step * CHANNEL_VIEW_STEP,
                "total_views":  ch["total_views"],
                "subscribers":  ch["subscribers"],
            }

    # Recent videos
    videos = yt_recent_videos(20)
    mb = state["mrbeast"]

    for v in videos:
        vid_id = v["id"]

        if vid_id not in mb["videos"]:
            if mb["last_video_id"] is not None:       # not first-run
                events["new_video"] = v
            mb["videos"][vid_id] = {
                "title":        v["title"],
                "views":        v["views"],
                "published_at": v["published_at"],
                "url":          v["url"],
                "milestones_hit": [],
            }
            if vid_id not in mb["video_order"]:
                mb["video_order"].insert(0, vid_id)
        else:
            mb["videos"][vid_id]["views"] = v["views"]

        # Milestone check
        vdata  = mb["videos"][vid_id]
        cur_v  = vdata["views"]
        for ms in VIDEO_MILESTONES:
            if cur_v >= ms and ms not in vdata["milestones_hit"]:
                vdata["milestones_hit"].append(ms)
                events["milestones"].append({
                    "title":        vdata["title"],
                    "views":        cur_v,
                    "milestone":    ms,
                    "published_at": vdata["published_at"],
                    "url":          vdata["url"],
                })

    if videos:
        mb["last_video_id"] = videos[0]["id"]

    # Trim old entries (keep 50 newest)
    if len(mb["video_order"]) > 50:
        for old_id in mb["video_order"][50:]:
            mb["videos"].pop(old_id, None)
        mb["video_order"] = mb["video_order"][:50]

    save_state()
    return events


# ──────────────────────────────────────────────────────────────
# FORMATTERS
# ──────────────────────────────────────────────────────────────

def fmt_n(n: float) -> str:
    if n >= 1e9:  return f"{n/1e9:.2f}B"
    if n >= 1e6:  return f"{n/1e6:.2f}M"
    if n >= 1e3:  return f"{n/1e3:.1f}K"
    return str(int(n))


def fmt_tweet_alert(label: str, tweet: Dict) -> str:
    text = tweet["text"]
    if len(text) > 280:
        text = text[:277] + "…"
    return (
        f"🔔 *New {label} Post*\n\n"
        f"{text}\n\n"
        f"📅 {tweet['created_at'][:10]}"
    )


def fmt_new_video(v: Dict) -> str:
    pub = v["published_at"][:10] if v.get("published_at") else "N/A"
    return (
        f"🎬 *New MrBeast Video!*\n\n"
        f"📺 *{v['title']}*\n"
        f"👁 Views: {fmt_n(v['views'])}\n"
        f"📅 Uploaded: {pub}\n"
        f"🔗 {v['url']}"
    )


def fmt_milestone(ev: Dict) -> str:
    pub = ev["published_at"][:10] if ev.get("published_at") else "N/A"
    return (
        f"🏆 *MrBeast Milestone!*\n\n"
        f"📺 _{ev['title']}_\n"
        f"🎯 Hit *{fmt_n(ev['milestone'])} views!*\n"
        f"👁 Current: {fmt_n(ev['views'])}\n"
        f"📅 Uploaded: {pub}\n"
        f"🔗 {ev['url']}"
    )


def fmt_channel_milestone(ev: Dict) -> str:
    return (
        f"🌟 *MrBeast Channel Milestone!*\n\n"
        f"📊 Channel crossed *{fmt_n(ev['milestone'])} total views!*\n"
        f"👥 Subs: {fmt_n(ev['subscribers'])}\n"
        f"📈 Total views: {fmt_n(ev['total_views'])}"
    )


def fmt_tweet_analytics(name: str, icon: str, a: Dict, positions: List[Dict]) -> str:
    if "error" in a:
        return f"{icon} *{name} Analytics*\n\n_{a['error']}_"

    lines = [
        f"{icon} *{name} Tweet Analytics*\n",
        f"📅 Days tracked: *{a['days_tracked']}*",
        f"📝 Total tracked: *{a['total_tweets']}*",
        f"📊 Avg / day (all): *{a['avg_per_day']:.1f}*",
        f"📊 Avg / day (7 d): *{a['avg_7day']:.1f}*",
        f"📈 Daily trend:  *{'+' if a['slope']>=0 else ''}{a['slope']:.2f}* tweets/day",
        "",
        "🔮 *Linear Projections:*",
        f"  +7 days  → *~{a['proj_7d']:.0f}* tweets",
        f"  +30 days → *~{a['proj_30d']:.0f}* tweets",
    ]

    if positions:
        lines += ["", "🎯 *Polymarket – On-Track Positions:*"]
        for i, pos in enumerate(positions, 1):
            top  = pos["top_outcome"]
            end  = pos["end_date"][:10] if pos.get("end_date") else "N/A"
            q60  = pos["question"][:65] + ("…" if len(pos["question"]) > 65 else "")
            lines.append(
                f"  {i}. _{q60}_\n"
                f"     ✅ {top['label']}  –  *{top['prob']*100:.1f}%*\n"
                f"     📅 Closes: {end}  |  🔗 {pos['url']}"
            )

    return "\n".join(lines)


def fmt_mrbeast_analytics(a: Dict, positions: List[Dict]) -> str:
    if "error" in a:
        return f"🎬 *MrBeast Analytics*\n\n_{a['error']}_"

    recent_str = " → ".join(fmt_n(v) for v in a["recent_5"])

    lines = [
        "🎬 *MrBeast YouTube Analytics*\n",
        f"📹 Videos tracked: *{a['video_count']}*",
        f"👁 Avg views / video: *{fmt_n(a['avg_views'])}*",
        f"📈 Moving avg (last {MA_WINDOW}): *{fmt_n(a['current_sma'])}*",
        f"📉 View trend: *{'+' if a['slope']>=0 else ''}{fmt_n(a['slope'])}* / video",
        f"🕐 Last 5 videos: {recent_str}",
        "",
        "🔮 *Next Video Projections:*",
        f"  📐 Linear model:  *{fmt_n(a['proj_next_linear'])}*",
        f"  〰 Steady SMA:    *{fmt_n(a['proj_next_sma'])}*",
        "",
        "📊 *Channel:*",
        f"  👁 Total views: *{fmt_n(a['channel_total_views'])}*",
        f"  👥 Subscribers: *{fmt_n(a['subscribers'])}*",
        f"  🏁 Next 500 M milestone: *{fmt_n(math.ceil(a['channel_total_views']/CHANNEL_VIEW_STEP)*CHANNEL_VIEW_STEP)}*",
    ]

    if positions:
        lines += ["", "🎯 *Polymarket – On-Track Positions:*"]
        for i, pos in enumerate(positions, 1):
            top = pos["top_outcome"]
            end = pos["end_date"][:10] if pos.get("end_date") else "N/A"
            q60 = pos["question"][:65] + ("…" if len(pos["question"]) > 65 else "")
            # Determine if the steady-SMA or linear projection is the better match
            lines.append(
                f"  {i}. _{q60}_\n"
                f"     ✅ {top['label']}  –  *{top['prob']*100:.1f}%*  (market implied)\n"
                f"     📐 Linear proj: {fmt_n(a['proj_next_linear'])}  "
                f"〰 SMA proj: {fmt_n(a['proj_next_sma'])}\n"
                f"     📅 Closes: {end}  |  🔗 {pos['url']}"
            )

    return "\n".join(lines)


def fmt_all_markets() -> str:
    sections = [
        ("⚡ Elon Musk",    "elon_markets"),
        ("🏛 White House",  "whitehouse_markets"),
        ("🎬 MrBeast",      "mrbeast_markets"),
    ]
    lines = ["🎯 *Active Polymarket Markets*\n"]
    for label, key in sections:
        markets = state["polymarket"].get(key, [])
        lines.append(f"\n{label}  ({len(markets)} found)")
        if not markets:
            lines.append("  _No markets found_")
        for m in markets[:4]:
            q    = (m.get("question") or "N/A")[:70]
            slug = m.get("slug", "")
            url  = f"polymarket.com/event/{slug}" if slug else "N/A"
            end  = (m.get("endDateIso") or "")[:10]
            lines.append(f"  • _{q}_\n    📅 {end}  🔗 {url}")
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────
# BOT COMMANDS
# ──────────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cid = update.effective_chat.id
    if cid not in state["chat_ids"]:
        state["chat_ids"].append(cid)
        save_state()
    await update.message.reply_text(
        "👋 *Social Media & Polymarket Monitor – Active!*\n\n"
        "📡 Watching:\n"
        "  ⚡ @elonmusk tweets\n"
        "  🏛 @WhiteHouse tweets\n"
        "  🎬 MrBeast YouTube\n"
        "  🎯 Polymarket markets\n\n"
        "Commands:\n"
        "  /elon – Elon analytics + Polymarket\n"
        "  /whitehouse – White House analytics + Polymarket\n"
        "  /mrbeast – MrBeast analytics + Polymarket\n"
        "  /markets – Browse all markets\n"
        "  /status – Bot status\n"
        "  /help – Help",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_elon(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    a   = get_tweet_analytics("elon")
    pos = get_on_track_positions(state["polymarket"].get("elon_markets", []))
    await update.message.reply_text(
        fmt_tweet_analytics("Elon Musk", "⚡", a, pos),
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


async def cmd_whitehouse(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    a   = get_tweet_analytics("whitehouse")
    pos = get_on_track_positions(state["polymarket"].get("whitehouse_markets", []))
    await update.message.reply_text(
        fmt_tweet_analytics("White House", "🏛", a, pos),
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


async def cmd_mrbeast(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    a   = get_mrbeast_analytics()
    pos = get_on_track_positions(state["polymarket"].get("mrbeast_markets", []))
    await update.message.reply_text(
        fmt_mrbeast_analytics(a, pos),
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


async def cmd_markets(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        fmt_all_markets(),
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    mb = state["mrbeast"]
    el = state["elon"]
    wh = state["whitehouse"]
    await update.message.reply_text(
        f"✅ *Bot Status*\n\n"
        f"👥 Subscribers: {len(state['chat_ids'])}\n\n"
        f"⚡ Elon: {sum(el['daily_counts'].values())} tweets / {len(el['daily_counts'])} days\n"
        f"🏛 WH:   {sum(wh['daily_counts'].values())} tweets / {len(wh['daily_counts'])} days\n"
        f"🎬 MrBeast: {len(mb['videos'])} videos tracked\n"
        f"   📊 Channel views: {fmt_n(mb['channel_total_views'])}\n"
        f"   👥 Subs: {fmt_n(mb['channel_subscribers'])}\n\n"
        f"🐦 Twitter API: {'✅ Connected' if twitter_client else '❌ Not configured'}\n"
        f"📺 YouTube API: {'✅ Connected' if youtube_client else '❌ Not configured'}\n"
        f"🎯 Polymarket: "
        f"{sum(len(v) for v in state['polymarket'].values())} markets loaded",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *Commands*\n\n"
        "/start – Subscribe to live notifications\n"
        "/elon – Elon Musk tweet analytics + Polymarket positions\n"
        "/whitehouse – White House tweet analytics + Polymarket positions\n"
        "/mrbeast – MrBeast YouTube analytics + moving avg + Polymarket\n"
        "/markets – Browse all tracked Polymarket markets\n"
        "/status – API health & data coverage\n"
        "/help – Show this message\n\n"
        "You will receive *automatic alerts* when:\n"
        "• New tweets are posted\n"
        "• New MrBeast videos go live\n"
        "• Videos cross 1M, 2M, 3M, 4M, 5M, 10M… view milestones\n"
        "• Channel crosses each 500M total view milestone",
        parse_mode=ParseMode.MARKDOWN,
    )


# ──────────────────────────────────────────────────────────────
# SCHEDULED JOBS
# ──────────────────────────────────────────────────────────────

async def broadcast(app: Application, msg: str):
    for cid in state["chat_ids"]:
        try:
            await app.bot.send_message(
                chat_id=cid,
                text=msg,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logger.error(f"Broadcast to {cid}: {exc}")


async def job_tweets(app: Application):
    logger.info("Polling tweets…")
    for uid, acct, label in [
        (ELON_TWITTER_ID,     "elon",       "Elon Musk ⚡"),
        (WHITEHOUSE_TWITTER_ID, "whitehouse", "White House 🏛"),
    ]:
        new = await fetch_new_tweets(uid, acct)
        for tw in new[:3]:   # cap to 3 alerts per poll
            await broadcast(app, fmt_tweet_alert(label, tw))


async def job_youtube(app: Application):
    logger.info("Polling YouTube…")
    events = await update_mrbeast()
    if events["new_video"]:
        await broadcast(app, fmt_new_video(events["new_video"]))
    for ms_ev in events["milestones"]:
        await broadcast(app, fmt_milestone(ms_ev))
    if events["channel_milestone"]:
        await broadcast(app, fmt_channel_milestone(events["channel_milestone"]))


async def job_polymarket(app: Application):
    logger.info("Refreshing Polymarket…")
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, refresh_polymarket)
    save_state()


# ──────────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────────

def main():
    load_state()
    init_twitter()
    init_youtube()

    logger.info("Fetching initial Polymarket data…")
    try:
        refresh_polymarket()
        save_state()
    except Exception as exc:
        logger.error(f"Initial Polymarket fetch: {exc}")

    app = Application.builder().token(BOT_TOKEN).build()

    # Register commands
    for cmd, fn in [
        ("start",      cmd_start),
        ("elon",       cmd_elon),
        ("whitehouse", cmd_whitehouse),
        ("mrbeast",    cmd_mrbeast),
        ("markets",    cmd_markets),
        ("status",     cmd_status),
        ("help",       cmd_help),
    ]:
        app.add_handler(CommandHandler(cmd, fn))

    # Scheduler
    sched = AsyncIOScheduler(timezone="UTC")
    now   = datetime.now(timezone.utc)

    sched.add_job(job_tweets,      "interval", seconds=TWITTER_POLL_INTERVAL,
                  args=[app], next_run_time=now + timedelta(seconds=30))
    sched.add_job(job_youtube,     "interval", seconds=YOUTUBE_POLL_INTERVAL,
                  args=[app], next_run_time=now + timedelta(seconds=60))
    sched.add_job(job_polymarket,  "interval", seconds=POLYMARKET_POLL_INTERVAL,
                  args=[app], next_run_time=now + timedelta(seconds=90))

    sched.start()
    logger.info("✅ Bot started – polling active.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
