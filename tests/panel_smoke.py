"""Smoke test of the panel in a real (headless) Chromium with a mocked Home Assistant.

Every section and sub-tab is drawn once; any exception or console error fails the test.
Skipped when playwright or Chromium is not available.
"""
from __future__ import annotations

import json
import pathlib
import time

from playwright import sync_api as playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
PANEL = ROOT / "custom_components" / "argus" / "panel" / "argus-panel.js"
NOW = time.time()


def offer(label, price, low=None, **kw):
    return {"label": label, "url": f"https://{label.lower()}.example/p", "price": price, "auto_price": None, "manual_price": None,
            "manual_url": False, "available": True, "error": None, "checked": NOW - 600, "unavailable": None, "low": low or price,
            "title": "Sony WH-1000XM5", "gtins": ["4548736132580"], "link_status": "ok", "link_reason": "", "found_via": "barcode",
            "via": None, "suspect": None, "approved": None, "price_choice": None, "ignored": False, **kw}


PRODUCT = {
    "id": "pabc123", "name": "Sony WH-1000XM5", "ean": "4548736132580", "brand": "Sony", "category": "electronics", "priority": 2,
    "target_price": 280.0, "ref_price": 399.0, "image": None, "price": 289.0, "lowest_price": 289.0, "all_time_low": 275.0,
    "highest_price": 399.0, "median_90": 320.0, "shops": 2, "shop_spread": 12.0, "cheapest_shop": "bol", "deal_score": 72,
    "deal": True, "spark": [330, 320, 310, 299, 289], "shops_for": ["amazon_be", "bol", "krefel"], "status": "ok",
    "offers": {"bol": offer("bol", 289.0), "amazon_be": offer("Amazon", 301.5, error=None, via="css:shoparize")}, "alert_pct": 20,
    "candidates": [{"retailer": "krefel", "shop": "Krëfel", "url": "https://www.krefel.be/nl/p/sony/55/", "title": "Sony WH-1000XM5 zwart",
                    "price": 299.0, "how": "ean", "sure": True, "found": NOW - 300},
                   {"retailer": "a_exellent_be", "shop": "Exellent", "url": "https://www.exellent.be/p/1", "title": "Sony WH-1000XM5",
                    "price": 269.95, "how": "agg", "via": "shoparize", "sure": False, "found": NOW - 200,
                    "new_shop": {"domain": "exellent.be", "name": "Exellent"}}],
    "history": {"bol": [[NOW - 86400 * 20, 330.0], [NOW - 86400 * 5, 299.0], [NOW - 3600, 289.0]]},
    "combined": [[NOW - 86400 * 20, 330.0], [NOW - 86400 * 5, 299.0], [NOW - 3600, 289.0]],
}

OVERVIEW = {
    "version": "0.1.0", "api": 2, "transport": "aiohttp", "language": "en", "languages": {"nl": "Nederlands", "en": "English"},
    "shop_settings": {"imported": True, "ready": True, "accepted": NOW, "shops": 2, "legal_version": 1},
    "threshold": 60, "categories": {"electronics": "Electronics", "books": "Books", "toys_games": "Toys & games",
                                    "home_garden_diy": "Home, garden & DIY", "other": "Other"},
    "retailers": {"bol": "bol", "amazon_be": "Amazon"}, "shop_categories": {"bol": [], "amazon_be": ["electronics"]},
    "products": [PRODUCT], "summary": {"products": 1, "deals": 1}, "events": [],
    "retailer_stats": {"bol": {"label": "bol", "enabled": True, "paused_hours": 0, "offers": 1, "ok": 1, "errors": 0, "cheapest": 1,
                               "last_ok": NOW - 600, "failing": []}},
    "job": None, "last": None, "first_checks": [], "paused": {}, "schedule": {"rates": {"products": 1, "priority": 0}},
    "userscript_last": None, "relay_last": None, "relay": {"enabled": False, "pending": 0, "continuous": {}, "heartbeat": None},
    "deal_rules": {}, "alert_steps": [10, 20, 30, 40, 50], "marks": {"shoparize": {"letter": "s", "name": "Shoparize"}}, "product_limit": 200, "full_refresh": False, "manual": {}, "health": {"errors": 0, "paused_hours": {}},
}

SETTINGS = {
    "language": "en", "languages": {"nl": "Nederlands", "en": "English"}, "notify_service": "", "digest_time": "08:00",
    "refresh_mode": "spread", "spread_hours": 24, "cycle_choices": [2, 3, 4, 6, 12, 24], "watch_cycle_min": 0, "watch_cycle_choices": [0, 60],
    "refresh_times": "", "use_impersonation": True, "transport": "aiohttp", "browser_relay": False, "relay_hours": 6,
    "ticker": {"deals": True, "max_deals": 3, "drops": True, "max_drops": 3, "news": True, "max_news": 3, "shuffle": True},
    "block_words": [], "allow_words": [], "builtin_words": ["hoes", "case"], "product_limit": 200, "dev": {}, "categories": OVERVIEW["categories"],
    "shops": [{"id": "bol", "label": "bol", "builtin": True, "domain": "bol.com", "search": "https://www.bol.com/be/nl/s/?searchtext={query}",
               "default_search": "https://www.bol.com/be/nl/s/?searchtext={query}", "categories": [], "enabled": True, "autopause": True,
               "paused_hours": 0, "blocks": 0}],
}


NOTIFY = {"rules": [{"id": "r1", "name": "All deals", "enabled": True, "scope": {"type": "all", "categories": [], "products": []},
                     "triggers": ["target_hit", "all_time_low"], "params": {}, "shops": [], "targets": [{"type": "persistent"}],
                     "cooldown_hours": 24, "quiet": None, "image": True, "link": True}],
          "options": {"notify": [], "notify_entities": [], "tts": [], "media_players": [], "persons": [],
                      "categories": OVERVIEW["categories"],
                      "triggers": {"target_hit": {"label": "Target price reached", "per_product": True, "param": ""},
                                   "all_time_low": {"label": "Lowest price so far", "per_product": True, "param": ""}},
                      "retailers": OVERVIEW["retailers"], "products": {"pabc123": "Sony WH-1000XM5"}},
          "log": [], "queued": {}}
LOG = {"entries": [{"ts": NOW - 60, "level": "ok", "kind": "check", "message": "Checked", "product": "pabc123", "retailer": "bol",
                    "source": "auto", "results": {"bol": {"ok": True, "price": 289.0}}, "url": "https://bol.example/p"}],
       "total": 1, "more": False, "facets": {"kind": {"check": 1}, "retailer": {"bol": 1}, "source": {"auto": 1}, "level": {"ok": 1}},
       "kinds": {"check": "Shop check", "price": "Price"}}


def item(n, title, price, *sources):
    return {"id": f"i{n}", "title": title, "image": None, "price": price, "sources": list(sources)}


def shop(rid, name, region, state="none", price=None, sure=True, **kw):
    return {"id": rid, "name": name, "domain": f"{rid}.example", "new": False, "region": region, "state": state, "sure": sure, "price": price,
            "title": "Sony WH-1000XM5 wireless headphones" if price else None, "url": f"https://{rid}.example/p" if price else None,
            "via": None, "error": None, "foreign": None, **kw}


SRC = [{"id": "google_shopping", "name": "Google Shopping", "state": "failed", "n": 0, "error": "blocked"},
       {"id": "tweakers", "name": "Tweakers", "state": "ok", "n": 3, "error": None},
       {"id": "kieskeurig", "name": "Kieskeurig", "state": "none", "n": 0, "error": None}]
FIND = {"id": "s1", "query": "Sony WH-1000XM5", "kind": "name", "stage": "items", "busy": False, "error": None, "needs_details": False,
        "sources": SRC, "items": [item(1, "Sony WH-1000XM5 wireless noise cancelling headphones black", 289.0, "Tweakers", "bol"),
                                  item(2, "Sony WH-1000XM5 silver", 299.0, "bol"), item(3, "Sony WH-1000XM4", 199.0, "Tweakers")],
        "product": None, "source_url": None, "shops": []}
PICKED = {**FIND, "stage": "shops", "product": {"id": None, "name": "Sony WH-1000XM5", "brand": "Sony", "ean": "4548736132580", "image": None},
          "shops": [shop("krefel", "Krëfel", "be", "found", 299.0), shop("exellent", "Exellent", "be", "found", 269.95, new=True, via="shoparize"),
                    shop("fnac", "Fnac", "be", "maybe", 310.0, sure=False), shop("vandenborre", "Vanden Borre", "be"),
                    shop("bol", "bol", "nl", "found", 289.0), shop("coolblue", "Coolblue", "nl", "failed", error="blocked (HTTP 403)"),
                    shop("amazon_be", "Amazon.com.be", "amazon", "found", 301.5), shop("amazon_uk", "Amazon.co.uk", "amazon", "found", 281.2, foreign=[239.0, "GBP"]),
                    shop("amazon_de", "Amazon.de", "amazon"), shop("amazon_fr", "Amazon.fr", "amazon", "busy")]}
UNREAD = {**FIND, "kind": "url", "needs_details": True, "error": "blocked (HTTP 403)", "items": []}
SEARCH = {"start": FIND, "state": PICKED, "pick": PICKED, "back": FIND, "cancel": {},
          "follow": {"id": "pabc123", "name": "Sony WH-1000XM5", "existing": False, "followed": 3, "searching": 1, "price": 269.95}}
ANSWERS = {"argus/overview": OVERVIEW, "argus/collection": {"products": [PRODUCT]}, "argus/settings/get": SETTINGS,
           "argus/product": PRODUCT, "argus/log": LOG, "argus/shop_settings/standard": {"added": ["Amazon.de"], "shops": 2}, "argus/ticker": {"items": []}, "argus/notify/get": NOTIFY}
SECTIONS = {"find": ["search"], "prices": ["today", "confirm", "all", "dset"], "overview": ["cost", "shops"], "log": ["all", "checks", "errors"],
            "manage": ["menu", "import", "links", "notify", "shops", "lab", "settings", "userscript", "backup", "legal", "about", "secret"]}


# buttons and links a screen reader can't name
NAMELESS = """() => [...window.__el.shadowRoot.querySelectorAll('button, a[href]')].filter((b) => !b.textContent.trim() && !b.title
  && b.getAttribute('aria-hidden') !== 'true' && !b.getAttribute('aria-label') && !b.querySelector('img[alt]:not([alt=""])')).map((b) => b.outerHTML.slice(0, 90))"""


def main():
    errors = []
    cur = ["load"]
    crashed = []
    with playwright.sync_playwright() as pw:
        exe = "/opt/pw-browsers/chromium"
        browser = (pw.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if pathlib.Path(exe).exists()
                   else pw.chromium.launch(args=["--no-sandbox"]))
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(cur[0] + ": " + (e.stack or str(e))))

        def on_console(m):
            if m.type == "error" and "Failed to load resource" not in m.text:
                try:
                    errors.append(cur[0] + ": " + (m.args[0].evaluate("e => (e && e.stack) || String(e)") if m.args else m.text))
                except Exception:  # noqa: BLE001
                    errors.append(cur[0] + ": " + m.text)
        page.on("console", on_console)
        page.route("**/argus_static/**", lambda r: r.fulfill(status=404, body=""))
        page.set_content("<html><body></body></html>")
        page.add_script_tag(content=PANEL.read_text())
        page.evaluate("""([a, s]) => {
          const el = document.createElement('argus-panel'); document.body.appendChild(el); window.__el = el;
          el.hass = { user: { is_admin: true }, language: 'en', callWS: async (m) => {
            (window.__calls ??= []).push(m); return JSON.parse(JSON.stringify((m.type === "argus/search" ? s[m.action] : a[m.type]) ?? {})); } };
        }""", [ANSWERS, SEARCH])
        page.wait_for_timeout(800)
        for sec, subs in SECTIONS.items():
            for sub in subs:
                cur[0] = f"{sec}/{sub}"
                page.evaluate("([s, u]) => { const e = window.__el; e.state.section = s; e.state.sub[s] = u; e.render(true); }", [sec, sub])
                page.wait_for_timeout(200)
                if page.evaluate("() => !!window.__el.shadowRoot.getElementById('crash_reload')"):
                    crashed.append(cur[0])
                    page.evaluate("() => { window.__el._rendered = false; window.__el.shadowRoot.innerHTML = ''; }")
                elif "<svg" in page.locator(".wrap").inner_text():      # an icon that was escaped like ordinary text
                    crashed.append(f"{cur[0]}: icon shown as text")
                nameless = page.evaluate(NAMELESS)
                if nameless:
                    crashed.append(f"{cur[0]}: no name for {nameless}")
        import os
        shots = os.environ.get("SHOT_DIR")
        def shot(name, width=1280, height=900):
            if shots:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(500)
                page.screenshot(path=f"{shots}/{name}.png", full_page=True)

        def expect(cond, what):
            if not page.evaluate("() => { const r = window.__el.shadowRoot, f = window.__el.state.find; return !!(" + cond + "); }"):
                crashed.append(what)

        # search -> pick the item -> tick the shops -> follow
        cur[0] = "search"
        page.evaluate("() => { const e = window.__el; e.state.section = 'find'; e.render(true); }")
        shot("find")
        page.locator("#f_q").fill("Sony WH-1000XM5")
        page.locator("#f_q").press("Enter")
        page.locator("[data-pick]").first.wait_for()
        expect("r.querySelectorAll('[data-pick]').length === 3", "items")
        shot("items")
        page.locator("[data-pick]").first.click()
        page.locator("[data-tick]").first.wait_for()
        expect("f.ticked.size === 0 && r.getElementById('f_follow').disabled", "nothing is ticked for you")
        page.locator("[data-tick=krefel]").check()
        page.locator("[data-tick=vandenborre]").check()
        page.locator("[data-tickall=amazon]").click()
        expect("f.ticked.size === 4", "tick all")
        expect("r.activeElement && r.activeElement.dataset.tickall === 'amazon'", "tick all keeps the keyboard focus")
        page.locator("[data-tick=krefel]").focus()
        page.evaluate("() => window.__el.showFind()")
        expect("r.activeElement && r.activeElement.dataset.tick === 'krefel'", "a redraw keeps the keyboard focus")
        page.evaluate("() => { const x = window.__el.state.find.view.shops.find((y) => y.id === 'krefel'); window.__url = x.url; x.url = 'https://krefel.example/other'; window.__el.showFind(); }")   # replaced after the tick
        page.locator("[data-falert='20']").click()
        expect("r.querySelector('[data-falert=\"20\"]').getAttribute('aria-pressed') === 'true' && r.querySelector('[data-falert=\"10\"]').getAttribute('aria-pressed') === 'false'", "alert state")
        page.locator("#f_target").fill("250")
        shot("shops")
        shot("shops_phone", 390, 800)
        page.locator("#f_follow").click()
        page.locator(".fdone").wait_for()
        call = page.evaluate("() => window.__calls.filter((m) => m.action === 'follow')")[0]
        if sorted(call["shops"]) != ["amazon_be", "amazon_uk", "krefel", "vandenborre"] or call["target_price"] != 250 \
                or call["pages"].get("krefel") != "https://krefel.example/p" or call["pages"].get("vandenborre") != "":
            crashed.append(f"follow: {call}")
        shot("done")
        cur[0] = "unreadable page"
        page.evaluate("(v) => { const e = window.__el; e.state.find.done = null; e.state.find.view = v; e.render(true); }", UNREAD)
        expect("r.getElementById('d_go')", "details form")
        cur[0] = "first start"
        page.evaluate("() => { const e = window.__el; e.state.find.view = null; e.state.data.shop_settings = { imported: false, ready: false, legal_version: 1 }; e.render(true); r = e.shadowRoot; r.getElementById('f_start').click(); }")
        expect("r.getElementById('ss_country')", "standard shops")
        shot("start")
        page.evaluate("(o) => { const e = window.__el; e.closeDialog(true); e.state.data.shop_settings = o; }", OVERVIEW["shop_settings"])
        for name, (sec, sub) in {"list": ("prices", "all"), "confirm": ("prices", "confirm"), "more": ("manage", "menu"), "settings": ("manage", "settings")}.items():
            cur[0] = name
            page.evaluate("([s, u]) => { const e = window.__el; e.state.section = s; e.state.sub[s] = u; e.render(true); }", [sec, sub])
            shot(name)
        cur[0] = "rule editor"
        page.evaluate("""() => { const e = window.__el; e.state.section = 'manage'; e.state.sub.manage = 'notify'; const N = e.state.notif;
          N.edit = JSON.parse(JSON.stringify(N.data.rules[0])); N.idx = 0; N.edit.scope.type = 'categories'; e.render(true); }""")
        expect("r.getElementById('n_theme_add') && !r.getElementById('n_theme_add').textContent.includes('<svg')", "category names are plain text")
        expect("[...r.querySelectorAll('[data-rmt]')].every((b) => b.getAttribute('aria-label'))", "remove a recipient has a name")
        cur[0] = "adding the standard shops"
        page.evaluate("() => { const e = window.__el; e.state.draft = {}; e.state.settings = {}; e.state.section = 'find'; e.render(true); e.openShopSettings('standard'); const r = e.shadowRoot; r.getElementById('ss_ok').click(); r.getElementById('ss_go').click(); }")
        page.wait_for_timeout(2200)
        expect("window.__el.state.settings === null && window.__el.state.draft === null", "Settings are read again")
        cur[0] = "dialog"
        page.evaluate("() => window.__el.openSet('pabc123')")
        page.wait_for_timeout(300)
        if page.evaluate("() => !!window.__el.shadowRoot.getElementById('crash_reload')"):
            crashed.append("product dialog")
        browser.close()
    print(json.dumps({"crashed": crashed, "errors": errors}))


if __name__ == "__main__":
    main()
