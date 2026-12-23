"""The search page: type what you want, pick the item, tick the shops, follow.

One search is a session that runs in the background while the panel asks for its state every second:

  1. items   the query goes to Google Shopping (through your SerpApi key), the comparison sites (Tweakers, Kieskeurig,
             Beslist…, with their Shoparize / Channable offers) and the search of a few general shops, all at once.
             Their results are grouped into items: a title, a picture, the lowest price seen and where it was seen.
             A link, or a barcode, skips this step: then the item is known.
  2. shops   for the item you pick every shop is asked for its page, all at once: Belgian and Dutch shops, the Amazons,
             and shops ARGUS didn't know yet but that show up in Google Shopping or at a comparison site. Every page is
             checked (barcode, model number, title) before it is shown as found.
  3. follow  what you tick is watched. Your tick is your confirmation of the page shown; a ticked shop without a page is
             searched further in the background, and what turns up there is asked first, as always.

A search you wait for uses shorter pauses between two requests to one site than the background rounds do (client.QUICK).
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import urlparse

from . import serpapi
from .client import QUICK
from .const import CATEGORIES, DEFAULT_CATEGORY, RETAILERS
from .finders import _named, public_host, result_items
from .i18n import LocalizedError, T
from .models import gtin_key, normalize_gtin, product_id
from .parsers import (COLORS, TITLE_DOUBT, TITLE_OK, _fold, _has_digit, accessory_word, clean_title, guess_category,
                      is_marketplace, is_search_url, normalize_url, product_code_url, product_identity, retailer_from_url,
                      slug_title, title_score, tokens, url_key)
from .shops import (CATEGORY_OF, MAX_AUTO_SHOPS, STATE, active_finders, auto_shop_id, domain_of, main_country, reader_of, ready,
                    region_of, search_address, shop_names, shops_for_category)

_LOGGER = logging.getLogger(__name__)

MAX_SESSIONS = 4
SESSION_TTL = 3600
SOURCE_TIMEOUT = 60           # seconds one source may take
SHOP_TIMEOUT = 240            # seconds one shop may take (it may have to wait for the comparison sites)
SHOPS_AT_ONCE = 10
DIRECT_SHOPS = 7              # shops whose own search is asked in step 1
MAX_ITEMS = 24
MAX_NEW_SHOPS = 30
REGIONS = ("be", "nl", "amazon", "other")
AMAZONS = ("amazon.com.be", "amazon.nl", "amazon.de", "amazon.fr", "amazon.it", "amazon.es", "amazon.co.uk")


# ------------------------------------------------------------------ grouping
# "PS5" is not "PS5 Slim", and without "1TB" in both titles nobody knows it is the 1 TB one. Other numbers only one title
# has (an article code, 30 h of battery) say nothing.
SIZE_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s?(tb|gb|ml|cl|kg)\b", re.I)
VARIANTS = {"slim", "pro", "max", "mini", "ultra", "lite", "plus"}


def _marks(title: str) -> tuple[set[str], set[str], set[str]]:
    """(words, words with a digit, colours) of a title."""
    title = SIZE_RE.sub(r"\1\2", title)            # 128 GB = 128GB
    words = set(tokens(title))
    return words, {w for w in words if _has_digit(w)}, {w for w in re.findall(r"[a-z]+", _fold(title)) if w in COLORS}


COLOR_GROUPS = [{"zwart", "black", "schwarz", "noir", "negro", "midnight"}, {"wit", "white", "weiss", "blanc", "blanco", "starlight"},
                {"rood", "red", "rot", "rouge", "rojo"}, {"blauw", "blue", "blau", "bleu", "azul"},
                {"groen", "green", "grun", "gruen", "vert", "verde"}, {"grijs", "grey", "gray", "grau", "gris", "graphite", "space"},
                {"zilver", "silver", "silber", "argent", "plata"}, {"roze", "pink", "rosa", "rose"},
                {"goud", "gold", "or"}, {"geel", "yellow", "gelb", "jaune", "amarillo"}, {"paars", "purple", "lila", "violet"}]


def _color_ids(colors: set[str]) -> set[int | str]:
    return {next((n for n, g in enumerate(COLOR_GROUPS) if c in g), c) for c in colors}


def _variant(title: str) -> set[str]:
    return {f"{n.replace(',', '.')}{unit}".lower() for n, unit in SIZE_RE.findall(title)} | VARIANTS & set(tokens(title))


def same_item(a: str, b: str) -> bool:
    """Two result titles for one and the same product? Another colour, size or model number is another item."""
    wa, da, ca = _marks(a)
    wb, db, cb = _marks(b)
    if not wa or not wb:
        return False
    if ca and cb and not _color_ids(ca) & _color_ids(cb):
        return False
    if da - db and db - da or _variant(a) != _variant(b):
        return False
    small, big = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    cover = len(small & big) / len(small)
    if any(len(w) >= 3 for w in da & db):
        return cover >= 0.5
    if da != db:                                  # "PS5" next to "PS5 Slim 1TB": not surely the same
        return cover >= 0.8 and len(small) >= 3
    return cover >= 0.8 and len(small) >= 2


def group(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Results of every source grouped into items, the best and most often seen first."""
    items: list[dict[str, Any]] = []
    for r in results:
        it = next((i for i in items if same_item(i["title"], r["title"])), None)
        if it is None:
            it = {"title": r["title"], "titles": [], "image": None, "price": None, "sources": [], "links": [], "token": None,
                  "tokens": [], "offers": [], "score": 0.0}
            items.append(it)
        it["titles"].append(r["title"])
        it["image"] = it["image"] or r.get("image")
        it["score"] = max(it["score"], r.get("score", 0))
        if r.get("price") and (not it["price"] or r["price"] < it["price"]):
            it["price"] = r["price"]
        if r["source"] not in it["sources"]:
            it["sources"].append(r["source"])
        if r.get("retailer") and r.get("url") and r["retailer"] not in {x["retailer"] for x in it["links"]}:
            it["links"].append({"retailer": r["retailer"], "url": r["url"]})
        if r.get("token"):
            it["tokens"].append(r["token"])
        if r.get("shop"):
            it["offers"].append({"shop": r["shop"], "link": r.get("link"), "price": r.get("price"), "title": r["title"], "via": r.get("via")})
    items.sort(key=lambda i: (-round(i["score"], 1), -len(i["sources"]), i["image"] is None))
    return items[:MAX_ITEMS]


def match_name(titles: list[str]) -> str:
    """The name to recognise the item by at other shops: the shortest title that says as much as the first one."""
    first = clean_title(titles[0])
    _w, digits, colors = _marks(first)
    good = [first]
    for raw in titles[1:]:
        t = clean_title(raw)
        words, d, c = _marks(t)
        if len(words) >= 3 and digits <= d and _color_ids(colors) <= _color_ids(c):
            good.append(t)
    return min(good, key=len)


class Session:
    """One search and everything that came out of it so far."""

    def __init__(self, query: str) -> None:
        self.id = "s" + secrets.token_hex(6)
        self.query = query
        self.ts = time.time()
        self.stage = "items"                      # items -> shops
        self.kind = "name"
        self.busy = True
        self.error: str | None = None
        self.needs_details = False
        self.sources: dict[str, dict[str, Any]] = {}
        self.results: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.product: dict[str, Any] | None = None
        self.rows: dict[str, dict[str, Any]] = {}
        self.new_shops: dict[str, dict[str, Any]] = {}
        self.wrong: set[str] = set()              # pages that turned out to be another product
        self.source_url: str | None = None
        self.source_shop: str | None = None
        self.task: asyncio.Task | None = None
        self.step = 0

    def view(self) -> dict[str, Any]:
        """What the panel shows."""
        order = {r: n for n, r in enumerate(REGIONS)}
        rows = sorted(self.rows.values(), key=lambda r: (order[r["region"]], r["pos"]))
        return {"id": self.id, "query": self.query, "kind": self.kind, "stage": self.stage, "busy": self.busy, "error": self.error,
                "needs_details": self.needs_details, "sources": list(self.sources.values()),
                "items": [{k: i[k] for k in ("id", "title", "image", "price", "sources")} for i in self.items],
                "product": self.product, "source_url": self.source_url,
                "shops": [{k: v for k, v in r.items() if k not in ("gtins", "pos", "how")} for r in rows]}


class SearchDesk:
    """The searches in progress."""

    def __init__(self, coord: Any) -> None:
        self.coord = coord
        self.sessions: dict[str, Session] = {}

    # ---------------------------------------------------------------- sessions
    def get(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if not s:
            raise LocalizedError("This search is over: search again.")
        s.ts = time.time()
        return s

    def cancel(self, sid: str) -> None:
        s = self.sessions.pop(sid, None)
        if s and s.task and not s.task.done():
            s.task.cancel()

    def close(self) -> None:
        for sid in list(self.sessions):
            self.cancel(sid)

    def _run(self, s: Session, work: Any) -> None:
        """Run one step in the background; whatever happens, the panel sees that it ended."""
        if s.task and not s.task.done():
            s.task.cancel()
        s.busy, s.error = True, None
        s.step += 1
        step = s.step

        async def go() -> None:
            QUICK.set(True)
            try:
                await work
            except LocalizedError as err:
                s.error = str(err)
            except Exception:  # noqa: BLE001 - shown as a message; the details are in the Home Assistant log
                _LOGGER.exception("search failed")
                s.error = T("Something went wrong while searching: try again.")
            finally:
                if s.step == step:                # a newer step may have taken over
                    s.busy = False
        s.task = self.coord.entry.async_create_background_task(self.coord.hass, go(), f"argus_search_{s.id}")

    @property
    def key(self) -> str:
        return str(self.coord.entry.options.get(serpapi.CONF_SERPAPI_KEY) or "")

    def start(self, query: str, html: str | None = None, details: dict[str, Any] | None = None) -> Session:
        """A new search: a name, a barcode or the address of a product page."""
        query = " ".join((query or "").split())
        if not ready():
            raise LocalizedError("First import the shop settings and accept their terms (More → Shops).")
        if len(query) < 2:
            raise LocalizedError("Type what you are looking for.")
        now = time.time()
        for old in sorted(self.sessions.values(), key=lambda x: x.ts):
            if now - old.ts > SESSION_TTL or len(self.sessions) >= MAX_SESSIONS:
                self.cancel(old.id)
        s = Session(query)
        if re.match(r"https?://|www\.", query, re.I) and " " not in query:
            s.kind = "url"
            url = query if query.lower().startswith("http") else "https://" + query
            rid = self._shop_of(s, url)           # refused right away when it can't be a product page
            work = self._from_url(s, rid, normalize_url(url), html, details or {})
        elif re.fullmatch(r"[\d -]{8,20}", query) and normalize_gtin(query):
            s.kind = "ean"
            work = self._from_ean(s, normalize_gtin(query))
        else:
            work = self._find_items(s)
        self.sessions[s.id] = s
        self._run(s, work)
        return s

    def pick(self, sid: str, item: str) -> Session:
        """You picked an item: look for the shops that have it."""
        s = self.get(sid)
        it = next((i for i in s.items if i["id"] == item), None)
        if not it:
            raise LocalizedError("This search is over: search again.")
        s.stage, s.rows, s.new_shops, s.wrong = "shops", {}, {}, set()
        for src in s.sources.values():            # you have what you were looking for: the rest is stopped
            if src["state"] == "busy":
                src["state"] = "none"
        # an id of its own: what comparison sites said about the item you picked before is not about this one
        s.product = {"id": f"{s.id}-{secrets.token_hex(3)}", "name": match_name(it["titles"]), "title": it["title"], "brand": None, "ean": None, "mpn": None,
                     "image": it["image"], "category": guess_category(it["title"]) or DEFAULT_CATEGORY, "price": it["price"]}
        self._run(s, self._from_item(s, it))
        return s

    def back(self, sid: str) -> Session:
        """Back to the items (you picked the wrong one)."""
        s = self.get(sid)
        if s.task and not s.task.done():
            s.task.cancel()
        s.step += 1
        s.stage, s.rows, s.product, s.busy, s.error = "items", {}, None, False, None
        return s

    # ---------------------------------------------------------------- step 1: items
    async def _source(self, s: Session, sid: str, name: str, work: Any) -> None:
        """One source: what it found joins the items as soon as it answers."""
        state = s.sources[sid] = {"id": sid, "name": name, "state": "busy", "n": 0, "error": None}
        try:
            found, error = await asyncio.wait_for(work, SOURCE_TIMEOUT)
        except LocalizedError as err:
            found, error = [], str(err)
        except TimeoutError:
            found, error = [], T("no answer in time")
        for r in found:
            s.results.append({**r, "source": name})
        state.update(state="ok" if found else "failed" if error else "none", n=len(found), error=error if not found else None)
        ids = {tuple(i["titles"][:1]): i["id"] for i in s.items}
        s.items = group(s.results)
        for i in s.items:                          # an item keeps its id while more results come in
            i["id"] = ids.get(tuple(i["titles"][:1])) or "i" + secrets.token_hex(4)

    async def _google(self, query: str, country: str) -> tuple[list[dict[str, Any]], str | None]:
        out = []
        for r in await serpapi.shopping(self.coord.hass, self.key, query, country):
            score, missing = title_score(query, None, r["title"])
            ean = gtin_key(normalize_gtin(query)) if normalize_gtin(query) else None
            if not ean and (score < TITLE_DOUBT or missing or accessory_word(r["title"], query)):
                continue
            rid = retailer_from_url(r["link"]) if r["link"] else None
            out.append({**r, "score": 1.0 if ean else score, "retailer": rid, "url": r["link"] if rid else None})
        return out, None

    async def _finder(self, finder: dict[str, Any], query: str) -> tuple[list[dict[str, Any]], str | None]:
        from .shops import finder_address, finder_key

        key = finder_key(finder["id"])
        status, page, err = await self.coord.fetcher.get_page(key, finder_address(finder, query))
        if err or status >= 400 or not page:
            return [], err or T("HTTP error {status}", status=status)
        items = await self.coord.hass.async_add_executor_job(result_items, page, finder["domain"], query)
        return [{**i, "retailer": None} for i in items], None

    async def _shop(self, rid: str, query: str) -> tuple[list[dict[str, Any]], str | None]:
        url = search_address(rid, query)
        if not url:
            return [], None
        status, page, err = await self.coord.fetcher.get_page(rid, url)
        if err or status >= 400 or not page:
            return [], err or T("HTTP error {status}", status=status)
        final = (self.coord.fetcher.final_url.get(rid) or "").split("#")[0]
        items = await self.coord.hass.async_add_executor_job(result_items, page, domain_of(rid) or "", query, is_marketplace(rid))
        if not items and final and not is_search_url(final) and final.split("?")[0] != url.split("?")[0]:
            from .parsers import parse_page

            parsed = parse_page(rid, page)            # the search jumped straight to the only result
            score, missing = title_score(query, None, parsed.title) if parsed.title else (0, True)
            if score >= TITLE_DOUBT and not missing and not accessory_word(parsed.title, query):
                items = [{"title": clean_title(parsed.title), "url": final, "image": parsed.image, "price": parsed.price, "score": 1.0}]
        return [{**i, "retailer": rid} for i in items], None

    def _direct_shops(self, query: str) -> list[str]:
        """Shops whose own search is asked for items: the ones that sell everything first, two Amazons."""
        cat = guess_category(query)
        live = [r for r in shops_for_category(cat, self.coord.retailers) if search_address(r, query)]
        home = "amazon.nl" if main_country() == "nl" else "amazon.com.be"
        amazon = sorted((r for r in live if is_marketplace(r) and domain_of(r) in AMAZONS[:2]), key=lambda r: domain_of(r) != home)
        rest = [r for r in live if not is_marketplace(r)]
        rest.sort(key=lambda r: bool(CATEGORY_OF.get(r)))
        return rest[: DIRECT_SHOPS - len(amazon)] + amazon

    async def _find_items(self, s: Session) -> None:
        jobs = []
        if self.key:
            for c in ("be", "nl") if STATE.get("country") == "benl" else (main_country(),):
                jobs.append(self._source(s, f"google_{c}", f"Google Shopping {c.upper()}", self._google(s.query, c)))
        for f in active_finders("aggregator"):
            if f["domain"] == "google.com" and self.key:
                continue                          # asked through the key
            jobs.append(self._source(s, f["id"], f["name"], self._finder(f, s.query)))
        for rid in self._direct_shops(s.query):
            jobs.append(self._source(s, rid, RETAILERS[rid][0], self._shop(rid, s.query)))
        await asyncio.gather(*jobs)

    # ---------------------------------------------------------------- a link or a barcode: the item is known
    def _shop_of(self, s: Session, url: str) -> str:
        """The shop of an address; one ARGUS doesn't know yet simply becomes a new shop of this search."""
        try:
            url = normalize_url(url)
        except ValueError as err:
            raise LocalizedError("Provide a full product URL.") from err
        if is_search_url(url):
            raise LocalizedError("This is a search page, not a product page. Paste the page of the product itself.")
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        if not public_host(host) or any(host == f["domain"] or host.endswith("." + f["domain"]) for f in active_finders()):
            raise LocalizedError("This is not the address of a shop. Paste the page of the product at a shop, or type its name.")
        if len(urlparse(url).path.strip("/")) < 2 and not urlparse(url).query:
            raise LocalizedError("This is the home page of a shop. Paste the page of the product itself, or type its name.")
        if (rid := retailer_from_url(url)):
            return rid
        return self._new_shop(s, host, None, None) or auto_shop_id(host)

    async def _from_url(self, s: Session, rid: str, url: str, html: str | None, details: dict[str, Any]) -> None:
        s.stage, s.source_url, s.source_shop = "shops", url, rid
        parsed, error = await self.coord._read_page(rid, url, html)
        ident = product_identity(parsed, url) if parsed else {"name": clean_title(slug_title(url).title())}
        typed = str(details.get("ean") or "").strip()
        wrong = bool(typed) and not normalize_gtin(typed)
        for key in ("name", "brand", "mpn", "sku", "ean"):       # what you filled in wins over what the page says
            if (val := str(details.get(key) or "").strip()[:160]):
                ident[key] = normalize_gtin(val) if key == "ean" else val
        s.product = {"id": s.id, "title": ident.get("name"), **{k: ident.get(k) for k in ("name", "brand", "ean", "mpn", "sku", "image", "price")},
                     "category": ident.get("category") or self._shop_category(rid) or guess_category(ident.get("name")) or DEFAULT_CATEGORY}
        if wrong:
            s.needs_details, s.error = True, T("The barcode (EAN/ISBN) is not valid.")
            return
        if error and not (details.get("name") or details.get("ean")):
            s.needs_details = True                # the shop doesn't let us read the page: you know what it is
            s.error = error
            return
        s.needs_details = False
        self._rows(s)
        self._add_row(s, rid, first=True)
        self._found(s, rid, url, parsed.title if parsed else None, parsed.price if parsed else None, list(parsed.gtins) if parsed else [],
                    sure=True, how="source", error=error, foreign=parsed.foreign if parsed else None)
        await self._find_shops(s, {rid})

    async def _from_ean(self, s: Session, ean: str) -> None:
        """A barcode is one item: who is it? Google Shopping, the comparison sites and the shops' own search tell."""
        s.sources["ean"] = {"id": "ean", "name": T("Barcode {ean}", ean=ean), "state": "busy", "n": 0, "error": None}
        jobs = [self.coord.fetcher.identify(None, ean)]
        if self.key:
            jobs.append(self._google(ean, main_country()))
        res = await asyncio.gather(*jobs, return_exceptions=True)
        ident = res[0] if isinstance(res[0], dict) else {}
        google = res[1][0] if len(res) > 1 and isinstance(res[1], tuple) else []
        name = ident.get("name") or (google[0]["title"] if google else None)
        s.sources["ean"].update(state="ok" if name else "none", n=1 if name else 0)
        if not name:
            for x in res:
                if isinstance(x, Exception) and not isinstance(x, LocalizedError):
                    _LOGGER.warning("barcode search failed", exc_info=x)
            s.error = next((str(x) for x in res if isinstance(x, LocalizedError)), None) or T("No shop or comparison site knows this barcode. Search by name instead.")
            return
        s.stage = "shops"
        s.product = {"id": s.id, "title": name, "name": clean_title(name), "brand": ident.get("brand"), "ean": ean, "mpn": ident.get("mpn"),
                     "image": ident.get("image") or next((g["image"] for g in google if g["image"]), None), "price": ident.get("price"),
                     "category": ident.get("category") or guess_category(name, ean=ean) or DEFAULT_CATEGORY}
        self._rows(s)
        done = set()
        for p in ident.get("pages") or []:
            self._found(s, p["retailer"], p["url"], p.get("title"), p.get("price"), p.get("gtins") or [], sure=True, how="ident")
            done.add(p["retailer"])
        item = {"tokens": [g["token"] for g in google if g.get("token")], "offers": [
            {"shop": g["shop"], "link": g["link"], "price": g["price"], "title": g["title"], "via": g["via"]} for g in google if g["shop"]]}
        await self._find_shops(s, done, item)

    # ---------------------------------------------------------------- step 2: shops
    async def _from_item(self, s: Session, it: dict[str, Any]) -> None:
        """Get to know the picked item (barcode, brand, model number) from a page or two, then ask every shop."""
        self._rows(s)
        done: set[str] = set()
        links = [x for x in it["links"] if x["retailer"] in self.coord.retailers]       # not a shop you switched off
        for link in links[:3]:
            if await self._check(s, link["retailer"], link["url"], "name") in ("ok", "maybe"):
                done.add(link["retailer"])
            if s.product["ean"]:
                break
        await self._find_shops(s, done, it, {x["retailer"]: x["url"] for x in links})

    @staticmethod
    def _shop_category(rid: str) -> str | None:
        cats = CATEGORY_OF.get(rid, ())
        return cats[0] if len(cats) == 1 else None

    def _rows(self, s: Session) -> None:
        """A row for every shop that sells this kind of product."""
        for rid in shops_for_category(s.product["category"], self.coord.retailers):
            if rid.startswith("a_"):
                continue                          # a shop found earlier: listed when it has this item too
            self._add_row(s, rid)

    def _add_row(self, s: Session, rid: str, first: bool = False) -> dict[str, Any]:
        if rid in s.rows:
            if first:
                s.rows[rid]["pos"] = -1
            return s.rows[rid]
        new = s.new_shops.get(rid)
        dom = new["domain"] if new else domain_of(rid) or ""
        pos = AMAZONS.index(dom) if dom in AMAZONS else len(s.rows)
        if dom == "amazon.nl" and main_country() == "nl":
            pos = -0.5
        s.rows[rid] = {"id": rid, "name": new["name"] if new else RETAILERS[rid][0], "domain": dom, "new": bool(new),
                       "region": region_of(dom, "generic" if new else reader_of(rid)), "state": "busy", "sure": False, "price": None,
                       "title": None, "url": None, "via": None, "error": None, "gtins": [], "pos": -1 if first else pos, "how": None,
                       "foreign": None}
        return s.rows[rid]

    def _new_shop(self, s: Session, domain: str, name: str | None, via: str | None) -> str | None:
        """A shop ARGUS doesn't know yet, met in this search. It joins your list only when you tick it."""
        if len(s.new_shops) >= MAX_NEW_SHOPS or not public_host(domain):
            return None
        rid = auto_shop_id(domain)
        s.new_shops[rid] = {"id": rid, "name": (name or domain.split(".")[0].replace("-", " ").title())[:40], "domain": domain,
                            "found_by": via, "country": STATE.get("country", "be")}
        return rid

    def _found(self, s: Session, rid: str, url: str | None, title: str | None, price: float | None, gtins: list[str], *, sure: bool,
               how: str, via: str | None = None, error: str | None = None, foreign: Any = None) -> None:
        row = self._add_row(s, rid)
        if row["state"] in ("found", "maybe") and row["url"] and not (sure and not row["sure"]):
            return
        row.update(state="found" if sure else "maybe", sure=sure, url=url, title=(title or "")[:200] or None, price=price, gtins=gtins,
                   how=how, via=via, error=error, foreign=list(foreign) if foreign else None)

    async def _check(self, s: Session, rid: str, url: str, how: str) -> str:
        """Look at a shop's page: 'ok' (surely the item), 'maybe', 'no' or 'blocked'. What it says about the item is learnt."""
        f = self.coord.fetcher
        verdict = await f._verify(rid, url, s.product)
        info = f.page_info.get(url) or {}
        if verdict in ("ok", "maybe"):
            self._found(s, rid, url, info.get("title"), info.get("price"), info.get("gtins") or [], sure=verdict == "ok", how=how,
                        foreign=info.get("foreign"))
        elif verdict == "no" and self._other(s.product, info):
            s.wrong.add(url)
        if verdict == "ok":
            p = s.product
            if not p["ean"]:
                p["ean"] = next((g for x in info.get("gtins") or [] if (g := normalize_gtin(x))), None)
            for k in ("mpn", "image", "brand"):
                p[k] = p.get(k) or info.get(k)
        return verdict

    async def _find_shops(self, s: Session, done: set[str], it: dict[str, Any] | None = None, hints: dict[str, str] | None = None) -> None:
        """Every shop at the same time; comparison sites and Google Shopping bring in shops ARGUS didn't know."""
        it, hints = it or {}, dict(hints or {})
        offers = list(it.get("offers") or [])
        gate = asyncio.Semaphore(SHOPS_AT_ONCE)
        if self.key and it.get("tokens"):
            try:
                offers = await serpapi.stores(self.coord.hass, self.key, it["tokens"][0]) + offers
            except LocalizedError as err:
                _LOGGER.debug("shops of an item: %s", err)
        by_name = self._google_offers(s, offers, hints)
        amazons = [r for r in s.rows if is_marketplace(r)]
        first = asyncio.Event()                   # the Amazons share their product codes: one that knows it helps the others
        todo = [r for r in s.rows if r not in done]
        lead = next((r for r in amazons if r in done), None) or next(iter(sorted(amazons, key=lambda r: s.rows[r]["pos"])), None)
        if lead is None or lead in done:
            first.set()

        async def one(rid: str) -> None:
            row = s.rows[rid]
            try:
                if rid in amazons and rid != lead:
                    await first.wait()
                async with gate:
                    await asyncio.wait_for(self._ask(s, rid, hints.get(rid), amazons), SHOP_TIMEOUT)
            except TimeoutError:
                row["error"] = T("no answer in time")
            finally:
                if rid == lead:
                    first.set()
                if row["state"] == "busy":
                    row["state"] = "failed" if row["error"] else "none"

        async def comparison() -> None:
            by_shop, others = await self.coord.fetcher.harvest(s.product)
            good = lambda i: i.get("price") and (i.get("by_ean") or i.get("score", 0) >= TITLE_OK or i.get("url") is None)  # noqa: E731
            fresh = []
            for o in others:
                if good(o) and (rid := self._new_shop(s, o["domain"], o.get("seller"), o.get("css") or o.get("finder"))) and rid not in s.rows:
                    self._add_row(s, rid)
                    hints[rid] = o["url"]
                    by_name.setdefault(rid, {"price": o["price"], "via": o.get("css") or o.get("finder"), "title": o.get("title"), "url": o["url"]})
                    fresh.append(rid)
            for rid, items in by_shop.items():
                if (o := next((i for i in items if good(i)), None)):
                    by_name.setdefault(rid, {"price": o["price"], "via": o.get("css") or o.get("finder"), "title": o.get("title"), "url": o.get("url")})
            await asyncio.gather(*(one(r) for r in fresh))

        await asyncio.gather(comparison(), *(one(r) for r in todo))
        for rid, o in by_name.items():            # the shop's page can't be read, but a comparison site knows its price
            row = s.rows.get(rid)
            url = hints.get(rid) if row and row["new"] else None
            if s.wrong & {url, o["url"]}:
                continue                          # its page could be read, and it is another product
            if row and row["state"] not in ("found", "maybe") and o["price"]:
                self._found(s, rid, url, o.get("title"), o["price"], [], sure=False, how="agg", via=o["via"])

    def _google_offers(self, s: Session, offers: list[dict[str, Any]], hints: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Shops in Google Shopping: a page to check where there is an address, else a price by the shop's name."""
        names, out = shop_names(), {}
        for o in offers:
            dom = (urlparse(o["link"]).hostname or "").lower().removeprefix("www.") if o["link"] else ""
            rid = (retailer_from_url(o["link"]) if o["link"] else None) or (_named(o["shop"], names) if o["shop"] else None)
            if not rid and dom and not any(d["domain"] == dom for d in s.new_shops.values()):
                rid = self._new_shop(s, dom, o["shop"] or None, o["via"])
            if not rid or rid not in RETAILERS and rid not in s.new_shops:
                continue
            if rid not in s.rows and rid in RETAILERS and rid not in self.coord.retailers:
                continue                          # a shop you switched off
            self._add_row(s, rid)
            if o["link"] and not (rid in RETAILERS and retailer_from_url(o["link"]) != rid):
                hints.setdefault(rid, o["link"])
            if o["price"] and (rid not in out or o["price"] < out[rid]["price"]):
                out[rid] = {"price": o["price"], "via": o["via"], "title": o["title"], "url": o["link"]}
        return out

    async def _ask(self, s: Session, rid: str, hint: str | None, amazons: list[str]) -> None:
        """One shop: the address we were pointed to, the product code another Amazon uses, else the shop's own search."""
        f, row = self.coord.fetcher, s.rows[rid]
        if f.cooldown_left(rid) > 0:
            row["error"] = T("paused after being blocked")
            return
        if hint and await self._check(s, rid, hint, "agg") == "ok":
            return
        if rid in amazons:
            code = next((c for r in amazons if r != rid and s.rows[r]["url"] and s.rows[r]["sure"]
                         and re.fullmatch(r"[A-Z0-9]{10}", c := url_key(r, s.rows[r]["url"]))), None)
            if code:
                url = product_code_url(rid, code)
                verdict = await self._check(s, rid, url, "name")
                info = f.page_info.get(url) or {}
                if verdict == "no" and info.get("title") and not self._other(s.product, info):   # its title is in another language
                    self._found(s, rid, url, info["title"], info.get("price"), info.get("gtins") or [], sure=False, how="name",
                                foreign=info.get("foreign"))
                if verdict == "blocked" or row["state"] in ("found", "maybe"):
                    return
        if rid in s.new_shops and rid not in RETAILERS:
            return                                # a new shop has no search address: only the page we were pointed to
        url, how = await f.discover(rid, s.product)
        if not url:
            row["error"] = f.discover_error.get(rid) if f.discover_error.get(rid) != T("no matching product found") else None
            return
        info = f.page_info.get(url) or {}
        sure = f.discover_quality.pop((rid, s.product["id"]), None) == "ok"
        self._found(s, rid, url, info.get("title"), info.get("price"), info.get("gtins") or [], sure=sure, how=how or "search",
                    foreign=info.get("foreign"))

    @staticmethod
    def _other(product: dict[str, Any], info: dict[str, Any]) -> bool:
        """Clearly another product: another barcode, an accessory, or without any of the item's model numbers."""
        own, keys = gtin_key(product.get("ean")), {gtin_key(g) for g in info.get("gtins") or []} - {None}
        if own and keys and own not in keys:
            return True
        if not info.get("title"):
            return False
        if accessory_word(info["title"], product["name"]):
            return True
        want = {w for w in tokens(product["name"]) if _has_digit(w)}
        return bool(want) and not want & set(tokens(info["title"]))

    # ---------------------------------------------------------------- step 3: follow
    async def follow(self, sid: str, ticked: list[str], *, target_price: float | None = None, alert_pct: int | None = None,
                     name: str | None = None, pages: dict[str, str] | None = None, item: str | None = None) -> dict[str, Any]:
        """Watch the item at the shops you ticked. item: the id of the item on your screen. pages: what you ticked at each shop (its address, or #service
        for a price of a comparison service); what changed since is not confirmed by your tick, but asked."""
        s, coord = self.get(sid), self.coord
        if not s.product:
            raise LocalizedError("First pick an item.")
        if item and item != s.product["id"]:      # another item was picked meanwhile: your ticks were not for this one
            raise LocalizedError("Another item was picked meanwhile: check the shops again.")
        ticked = [r for r in dict.fromkeys(ticked) if r in s.rows]
        if not ticked:
            raise LocalizedError("Tick at least one shop.")
        p, rows = s.product, s.rows
        auto = coord.store.get("auto_shops") or {}
        if len(auto) + len([r for r in ticked if r not in RETAILERS and r not in auto and rows[r]["state"] in ("found", "maybe")]) > MAX_AUTO_SHOPS:
            raise LocalizedError("ARGUS can watch at most {n} shops it found itself. No new ones can be added.", n=MAX_AUTO_SHOPS)
        first = next((rows[r]["url"] for r in ticked if rows[r]["url"]), None)
        pid = product_id(p.get("ean"), s.source_url or first or p["name"])
        had = {**coord.store["products"][pid]} if pid in coord.store["products"] else None
        old_shops = set((had or {}).get("shops") or []) | ({r for r, o in coord.store["offers"].get(pid, {}).items() if o.get("url")} if had else set())
        res = await coord.add_product(None, name=(name or p["name"] or p.get("title") or "")[:160], ean=p.get("ean"), brand=p.get("brand"),
                                      mpn=p.get("mpn"), sku=p.get("sku"), category=p["category"] if p["category"] in CATEGORIES else None,
                                      image=p.get("image"), target_price=target_price, alert_pct=alert_pct, discover=False, pid=pid)
        if s.task and not s.task.done():
            s.task.cancel()                       # you have seen enough
            s.busy = False
        prod = coord.store["products"][pid]
        if had:                                   # followed again: what you fill in now counts
            if target_price:
                prod["target_price"] = target_price
            if name and name.strip():
                prod["name"] = " ".join(name.split())[:160]
        if s.source_url and not prod.get("source_url"):
            prod["source_url"], prod["source_shop"] = s.source_url, s.source_shop
        prod["declined"] = sorted((set(prod.get("declined") or []) | set(rows)) - set(ticked) - old_shops)
        finds, asked, refused = [], [], set()
        for rid in ticked:
            row = rows[rid]
            if row["state"] not in ("found", "maybe") or (coord.store["offers"].get(pid, {}).get(rid) or {}).get("url"):
                continue
            changed = pages is not None and pages.get(rid, "") != (row["url"] or (f"#{row['via']}" if row["via"] else ""))
            key = url_key(rid, row["url"]) if row["url"] else f"#{rid}|{row['via']}"
            rejected = coord.store.setdefault("rejected", {}).get(pid) or []
            if key in rejected and not changed:
                rejected.remove(key)              # you tick it now: an earlier no is taken back
            coord.store.setdefault("candidates", {}).setdefault(pid, {}).pop(rid, None)
            added = coord._add_candidate(pid, rid, {"url": row["url"], "how": row["how"], "via": row["via"], "sure": row["sure"], "title": row["title"],
                                                    "price": row["price"], "gtins": row["gtins"], "new_shop": s.new_shops.get(rid) if rid not in RETAILERS else None})
            if not added:                         # it changed into a page you turned down before: the shop is searched further
                refused.add(rid)
            (asked if changed else finds).append(rid)
            if rid in (coord.store.get("auto_off") or []):
                coord.store["auto_off"].remove(rid)
        if finds:
            coord.answer_candidate(pid, finds, True, source="add", refresh=[r for r in finds if not rows[r]["price"]])
        known = [r for r in ticked if r in RETAILERS]
        # with the new shops that aren't registered (they wait for your answer, or have no page): without them the list
        # could be empty, and that means every shop
        prod["shops"] = [r for r in RETAILERS if r in set(known) | old_shops] + sorted((set(ticked) | old_shops) - set(RETAILERS))
        prod["identified"] = prod["discovered"] = time.time()
        missing = [r for r in known if not (coord.store["offers"].get(pid, {}).get(r) or {}).get("url")]
        if set(missing) - (set(asked) - refused):
            coord.queue_first_check(pid)          # ticked, but no page yet: searched further, more thoroughly
        coord.push_update()
        self.cancel(sid)
        return {"id": pid, "name": prod["name"], "existing": bool(had), "followed": len(finds) + len({*known, *asked} - set(finds)), "searching": len({*missing, *asked} - {r for r in refused if r not in RETAILERS}), "price": res.get("price")}
