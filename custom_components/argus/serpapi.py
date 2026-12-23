"""Google Shopping through SerpApi, with your own (free) key.

Google only answers browsers since 2025, so a search from Home Assistant itself is mostly refused. SerpApi is a service
that does that search for you; without a key ARGUS simply asks the other sources. It is only used for a search you do
yourself on the search page: one search per country for the results, one for the shops of the item you pick.

What comes back is a suggestion like any other: the shop's own page is checked before you see it as found. The answer is
read with care (every field may be missing), and the key never ends up in a message, the log or an export."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

import aiohttp

from .currency import to_eur
from .finders import CSS_SERVICES, NOT_SHOPS, _urls_in, css_of, public_host
from .i18n import LocalizedError
from .models import parse_price
from .parsers import normalize_url
from .shops import ready

API_URL = "https://serpapi.com/search.json"
CONF_SERPAPI_KEY = "serpapi_key"
TIMEOUT = 45
SYMBOLS = {"€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP"}


async def _call(hass: Any, key: str, params: dict[str, str]) -> dict[str, Any]:
    if not ready():                     # the same gate as for every other website
        raise LocalizedError("First import the shop settings and accept their terms (More → Shops).")
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    try:
        async with async_get_clientsession(hass).get(API_URL, params={**params, "api_key": key},
                                                     timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            status = resp.status
            try:
                data = await resp.json(content_type=None)
            except ValueError:
                data = {}
    except (aiohttp.ClientError, TimeoutError) as err:         # never the error's own text: it can hold the address with the key
        raise LocalizedError("Google Shopping (SerpApi) can't be reached.") from err
    data = data if isinstance(data, dict) else {}
    if status in (401, 403):
        raise LocalizedError("SerpApi doesn't accept your key: check it under Settings.")
    if status == 429:
        raise LocalizedError("Your SerpApi searches are used up for now.")
    if status >= 400:
        raise LocalizedError("Google Shopping (SerpApi) gives an error (HTTP {status}).", status=status)
    return data


def _price(raw: dict[str, Any]) -> float | None:
    """The price in euros: only when its text says which currency it is."""
    text = raw.get("price") if isinstance(raw.get("price"), str) else ""
    cur = next((c for s, c in SYMBOLS.items() if s in text.upper()), None)
    if not cur:
        return None
    val = raw.get("extracted_price")
    val = float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0 else parse_price(text)
    return to_eur(val, cur)


def _str(value: Any, limit: int = 300) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def shop_link(raw: Any) -> str | None:
    """The shop's own address in a link (Google often wraps it in one of its own)."""
    if not isinstance(raw, str) or not raw.startswith("http"):
        return None
    for url in _urls_in(raw):
        host = (urlparse(url).hostname or "").lower()
        if public_host(host) and not NOT_SHOPS.search(host):
            try:
                return normalize_url(url.replace("http://", "https://", 1))
            except ValueError:
                continue
    return None


def _service(raw: dict[str, Any]) -> str:
    """The comparison service named with the offer (Shoparize, Channable…), else Google itself."""
    css = css_of(json.dumps(raw, ensure_ascii=False).replace("google", " ").replace("_", " "))
    return css if css in CSS_SERVICES else "google"


async def shopping(hass: Any, key: str, query: str, country: str) -> list[dict[str, Any]]:
    """Items for a search: [{"title", "image", "price", "shop", "link", "token", "via"}]."""
    data = await _call(hass, key, {"engine": "google_shopping", "q": query, "gl": country, "hl": "nl"})
    out = []
    rows = data.get("shopping_results")
    for raw in rows if isinstance(rows, list) else []:
        if not isinstance(raw, dict) or not (title := _str(raw.get("title"), 200)):
            continue
        img = raw.get("thumbnail")
        token = raw.get("immersive_product_page_token")
        out.append({"title": title, "image": img if isinstance(img, str) and img.startswith("https://") else None, "price": _price(raw),
                    "shop": _str(raw.get("source"), 60), "link": shop_link(raw.get("link")) or shop_link(raw.get("product_link")),
                    "token": token if isinstance(token, str) else None, "via": _service(raw)})
    return out[:40]


async def stores(hass: Any, key: str, token: str) -> list[dict[str, Any]]:
    """The shops that sell one item: [{"shop", "link", "price", "title", "via"}]."""
    data = await _call(hass, key, {"engine": "google_immersive_product", "page_token": token, "more_stores": "true"})
    product = data.get("product_results")
    rows = product.get("stores") if isinstance(product, dict) else None
    out = []
    for raw in rows if isinstance(rows, list) else []:
        if isinstance(raw, dict) and (_str(raw.get("name")) or raw.get("link")):
            out.append({"shop": _str(raw.get("name"), 60), "link": shop_link(raw.get("link")), "price": _price(raw),
                        "title": _str(raw.get("title"), 200), "via": _service(raw)})
    return out[:30]
