"""Kinetiq (KNTQ, kHYPE) data from public sources. No keys needed.

- kinetiq.xyz/api/...: the same endpoints the kinetiq.xyz/kntq and
  /stake-hype pages load (price, supply, burns, ecosystem buybacks, sKNTQ and
  kHYPE stats).
- rpc.km.xyz/kinetiq/...: Kinetiq's protocol buyback fills on HyperCore and
  the Elysium sequencer buyback ledger (also used by the KNTQ page).
- kinetiq.xyz/blog: official blog posts (title and publish date from each
  post's meta tags).
- t.me/s/kinetiq_announcements: the public preview of the official
  announcements channel.
- api.llama.fi: fees and revenue tracked by DefiLlama.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import html
import logging
import re
from typing import Any

import httpx

log = logging.getLogger(__name__)

SITE = "https://kinetiq.xyz"
KM = "https://rpc.km.xyz/kinetiq"
KNTQ = "0x000000000000780555bD0BCA3791f89f9542c2d6"
SKNTQ = "0x696238e0Ca31c94e24ca4CBe7921754E172E4d0F"
TELEGRAM_CHANNEL = "kinetiq_announcements"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; kntq-digest-bot/1.0)"}

JSON_SOURCES = {
    "price": f"{SITE}/api/prices/{KNTQ}?chainId=999",
    "price_history": f"{SITE}/api/prices/{KNTQ}/history?chainId=999&durationInDays=30",
    "supply": f"{SITE}/api/kntq-data/supply-breakdown?chainId=999",
    "volume": f"{SITE}/api/kntq-data/volume",
    "burn_sources": f"{SITE}/api/kntq-data/burn-sources",
    "ecosystem": f"{SITE}/api/kntq-data/ecosystem-buybacks",
    "buyback_fills": f"{KM}/buyback-fills?interval=D",
    "elysium": f"{KM}/elysium/buybacks?days=30",
    "skntq_locked": f"{SITE}/api/skntq/total-locked?chainId=999",
    "skntq_locked_history": f"{SITE}/api/skntq/total-locked-history",
    "skntq_share_price_history": f"{SITE}/api/skntq/share-price-history",
    "khype": f"{SITE}/api/khype",
    "khype_locked_history": f"{SITE}/api/khype/total-locked-history",
    "khype_apy_history": f"{SITE}/api/khype/apy-history",
    "fees": "https://api.llama.fi/summary/fees/kinetiq?dataType=dailyFees",
    "revenue": "https://api.llama.fi/summary/fees/kinetiq?dataType=dailyRevenue",
}


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    r = await client.get(url, headers=HEADERS, follow_redirects=True)
    r.raise_for_status()
    return r


async def _json(client: httpx.AsyncClient, url: str) -> Any:
    return (await _get(client, url)).json()


# ---------- blog ----------

def parse_blog_index(page: str) -> list[str]:
    """Post slugs on kinetiq.xyz/blog, newest first, without duplicates."""
    seen: list[str] = []
    for slug in re.findall(r'href="/blog/([a-z0-9][a-z0-9-]*)"', page):
        if slug not in seen:
            seen.append(slug)
    return seen


def _meta(page: str, key: str) -> str | None:
    m = re.search(rf'<meta[^>]+(?:property|name)="{re.escape(key)}"[^>]+content="([^"]*)"', page)
    return html.unescape(m.group(1)) if m else None


def parse_blog_post(slug: str, page: str) -> dict:
    title = _meta(page, "og:title") or slug.replace("-", " ").capitalize()
    title = re.sub(r"\s*\|\s*Blog$", "", title)
    published = _meta(page, "article:published_time")
    if not published:
        m = re.search(r'<time[^>]+dateTime="([^"]+)"', page)
        published = m.group(1) if m else None
    return {
        "title": title,
        "summary": _meta(page, "og:description") or _meta(page, "description") or "",
        "published": _parse_time(published),
        "url": f"{SITE}/blog/{slug}",
    }


async def blog_posts(client: httpx.AsyncClient, limit: int = 6) -> list[dict]:
    slugs = parse_blog_index((await _get(client, f"{SITE}/blog")).text)[:limit]
    pages = await asyncio.gather(*(_get(client, f"{SITE}/blog/{s}") for s in slugs),
                                 return_exceptions=True)
    posts = []
    for slug, page in zip(slugs, pages):
        if isinstance(page, Exception):
            log.warning("Kinetiq blog post %s failed: %s", slug, page)
            continue
        posts.append(parse_blog_post(slug, page.text))
    return posts


# ---------- announcements channel ----------

def _html_to_text(fragment: str) -> str:
    fragment = re.sub(r"<br\s*/?>", "\n", fragment)
    fragment = re.sub(r"<[^>]+>", "", fragment)
    return html.unescape(fragment).strip()


def parse_telegram_channel(page: str) -> list[dict]:
    """Posts from a t.me/s/<channel> preview page, newest first."""
    posts = []
    for block in page.split('data-post="')[1:]:
        post_id = block.split('"', 1)[0]
        text_m = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        time_m = re.search(r'<time[^>]+datetime="([^"]+)"', block)
        if not time_m:
            continue
        text = _html_to_text(text_m.group(1)) if text_m else ""
        posts.append({
            "text": text,
            "published": _parse_time(time_m.group(1)),
            "url": f"https://t.me/{post_id}",
        })
    posts.sort(key=lambda p: p["published"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
               reverse=True)
    return posts


async def announcements(client: httpx.AsyncClient) -> list[dict]:
    return parse_telegram_channel((await _get(client, f"https://t.me/s/{TELEGRAM_CHANNEL}")).text)


# ---------- everything ----------

def _parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


async def snapshot() -> dict[str, Any]:
    """Fetch every source at once. A failed source is stored as the exception."""
    async with httpx.AsyncClient(timeout=20) as client:
        names = list(JSON_SOURCES)
        tasks = [_json(client, JSON_SOURCES[n]) for n in names]
        tasks += [blog_posts(client), announcements(client)]
        names += ["blog", "announcements"]
        results = await asyncio.gather(*tasks, return_exceptions=True)
    data = dict(zip(names, results))
    for name, value in data.items():
        if isinstance(value, Exception):
            log.warning("Kinetiq source %s failed: %s", name, value)
    return data
