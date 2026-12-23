"""The search page: search, pick an item, tick the shops, follow (against a pretend web)."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.argus import currency, serpapi, shops
from custom_components.argus.client import Fetcher
from custom_components.argus.const import DOMAIN
from custom_components.argus.finders import result_items
from custom_components.argus.parsers import parse_page
from custom_components.argus.search import group, match_name, same_item
from tests.test_integration import (EAN, HEADPHONES, entry, fast_fetcher, no_first_check, no_manual_gap, no_refresh_gap, page,  # noqa: F401
                                    search, setup, world)

REAL_GET = Fetcher._get                    # the other tests replace it by a pretend web
BOL_RESULTS = ('<html><body><ul>'
               '<li><a href="/be/nl/p/sony-wh-1000xm5/9300001/"><img src="https://media.s-bol.example/xm5.jpg" alt=""></a>'
               '<a href="/be/nl/p/sony-wh-1000xm5/9300001/">Sony WH-1000XM5 draadloze koptelefoon</a><span>€ 329,00</span></li>'
               '<li><a href="/be/nl/p/hoes-sony/9300002/">Hoesje voor Sony WH-1000XM5</a><span>€ 12,95</span></li>'
               '<li><a href="/be/nl/p/sony-wh-1000xm4/9300003/">Sony WH-1000XM4 draadloze koptelefoon</a><span>€ 249,00</span></li>'
               '</ul></body></html>')
TWEAKERS = ('<html><body><a href="/pricewatch/1858494/sony-wh-1000xm5-zwart.html">Sony WH-1000XM5 Zwart</a><span>vanaf € 284,00</span></body></html>')
TWEAKERS_ITEM = ('<html><body><h1>Sony WH-1000XM5 Zwart</h1><table><tr><td><a href="https://www.megekko.nl/product/sony-wh-1000xm5-zwart">'
                 'Sony WH-1000XM5 Zwart</a></td><td>€ 279,00</td></tr></table></body></html>')


def amazon(title, price, sym="€"):
    return (f'<html><span id="productTitle">{title}</span><div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">{sym}{price}</span><span>x</span></span></div><input id="add-to-cart-button"></html>')


async def done(s):
    for _ in range(400):
        await asyncio.sleep(0.01)
        if not s.busy:
            return s.view()
    raise AssertionError(s.view())


@pytest.fixture
def web(world):  # noqa: F811
    world.pages = {
        "bol.com/be/nl/s/?searchtext=" + EAN: (200, BOL_RESULTS),
        "bol.com/be/nl/s/": (200, BOL_RESULTS),
        "tweakers.net/pricewatch/zoeken/": (200, TWEAKERS),
        "tweakers.net/pricewatch/1858494/": (200, TWEAKERS_ITEM),
        "megekko.nl/product/sony-wh-1000xm5-zwart": (200, page("Sony WH-1000XM5 Zwart", 279.0, EAN)),
        "amazon.nl/s?k=": (200, '<div data-asin="B09XS7JWHH"><h2><span>Sony WH-1000XM5 Draadloze Koptelefoon</span></h2><img src="https://m.media.example/a.jpg">'
                                '<span class="a-offscreen">€ 319,00</span></div>'),
        "amazon.nl/dp/B09XS7JWHH": (200, amazon("Sony WH-1000XM5 Draadloze Koptelefoon", "319,00")),
        "amazon.co.uk/dp/B09XS7JWHH": (200, amazon("Sony WH-1000XM5 Noise Cancelling Headphones", "250.00", "£")),
        **world.pages,
    }
    return world


@pytest.fixture
def rate():
    old = dict(currency.RATES)
    currency.RATES["GBP"] = 0.8
    yield
    currency.RATES.clear()
    currency.RATES.update(old)


def by_id(view):
    return {r["id"]: r for r in view["shops"]}


def test_results_become_items_with_picture_and_price():
    items = result_items(BOL_RESULTS, "bol.com", "sony wh-1000xm5")
    assert [i["title"] for i in items] == ["Sony WH-1000XM5 draadloze koptelefoon"]      # no case, no other model
    assert items[0]["price"] == 329.0 and items[0]["image"] == "https://media.s-bol.example/xm5.jpg"
    assert items[0]["url"] == "https://www.bol.com/be/nl/p/sony-wh-1000xm5/9300001/"


def test_grouping_keeps_colours_and_sizes_apart():
    assert same_item("Sony WH-1000XM5 Zwart", "Sony WH-1000XM5 draadloze koptelefoon black")
    assert not same_item("Sony WH-1000XM5 Zwart", "Sony WH-1000XM5 Zilver")
    assert not same_item("Apple iPhone 15 128GB", "Apple iPhone 15 256GB")
    assert not same_item("Sony WH-1000XM5", "Sony WH-1000XM4")
    items = group([{"title": "Sony WH-1000XM5 draadloze koptelefoon", "source": "bol", "price": 329.0, "score": 1},
                   {"title": "Sony WH-1000XM5 Zwart", "source": "Tweakers", "price": 284.0, "score": 1}])
    assert len(items) == 1 and items[0]["price"] == 284.0 and items[0]["sources"] == ["bol", "Tweakers"]
    assert match_name(["Sony WH-1000XM5 draadloze koptelefoon met noise cancelling zwart", "Sony WH-1000XM5 Zwart"]) == "Sony WH-1000XM5 Zwart"


async def test_search_pick_tick_and_follow(hass, entry, web, rate):  # noqa: F811
    hass.config_entries.async_update_entry(entry, options={**entry.options, "retailers": [
        "bol", "krefel", "vandenborre", "fnac_be", "amazon_nl", "amazon_uk", "amazon_de"]})
    coord = await setup(hass, entry)
    s = coord.search.start("sony wh-1000xm5")
    view = await done(s)
    assert view["stage"] == "items" and len(view["items"]) == 1, view
    item = view["items"][0]
    assert item["price"] == 284.0 and item["image"] and {"bol", "Tweakers Pricewatch", "Amazon.nl"} == set(item["sources"])

    coord.search.pick(s.id, item["id"])
    view = await done(s)
    rows = by_id(view)
    assert view["product"]["ean"] == EAN                                    # learnt from the first shop page
    assert rows["bol"]["state"] == "found" and rows["bol"]["price"] == 329.0
    assert rows["krefel"]["price"] == 299.0 and rows["vandenborre"]["price"] == 315.0
    assert rows["fnac_be"]["state"] in ("none", "failed") and rows["fnac_be"]["url"] is None
    assert rows["amazon_nl"]["price"] == 319.0
    assert rows["amazon_uk"]["price"] == 312.5 and rows["amazon_uk"]["foreign"] == [250.0, "GBP"]      # same product code, in pounds
    assert rows["a_megekko_nl"]["new"] and rows["a_megekko_nl"]["price"] == 279.0 and rows["a_megekko_nl"]["region"] == "nl"
    order = [r["region"] for r in view["shops"]]
    assert order == sorted(order, key=["be", "nl", "amazon", "other"].index)
    assert not coord.store["products"]                                        # nothing is followed before you say so

    with pytest.raises(ValueError, match="at least one"):
        await coord.search.follow(s.id, ["nonsense"])
    with patch.object(coord, "queue_first_check") as more:
        res = await coord.search.follow(s.id, ["bol", "amazon_uk", "a_megekko_nl", "fnac_be"], target_price=250, alert_pct=20)
        more.assert_called_once()                                            # fnac: ticked without a page, searched further
    await hass.async_block_till_done()
    p, offers = coord.store["products"][res["id"]], coord.store["offers"][res["id"]]
    assert res["followed"] == 4 and res["searching"] == 1
    assert set(offers) == {"bol", "amazon_uk", "a_megekko_nl"} and p["target_price"] == 250 and p["alert_pct"] == 20
    assert offers["bol"]["last_price"] == 329.0 and all(o["link_status"] == "confirmed" for o in offers.values())
    assert set(p["shops"]) == {"bol", "amazon_uk", "a_megekko_nl", "fnac_be"} and "krefel" in p["declined"]
    assert not coord._add_candidate(res["id"], "krefel", {"url": "https://www.krefel.be/nl/p/x/1/", "sure": True})     # left unticked: not asked again
    assert coord._add_candidate(res["id"], "fnac_be", {"url": "https://www.fnac.be/p/x/1/", "sure": True})
    with pytest.raises(ValueError, match="search again"):
        coord.search.get(s.id)


async def test_search_by_link_and_by_barcode(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start("https://www.bol.com/be/nl/p/sony-wh-1000xm5/9300001/?utm_source=x")
    view = await done(s)
    assert view["stage"] == "shops" and view["product"]["name"] == HEADPHONES and view["shops"][0]["id"] == "bol"
    assert by_id(view)["krefel"]["price"] == 299.0
    # a shop ARGUS doesn't know: its link works just the same
    s = coord.search.start("www.megekko.nl/product/sony-wh-1000xm5-zwart")
    view = await done(s)
    assert by_id(view)["a_megekko_nl"]["price"] == 279.0 and by_id(view)["a_megekko_nl"]["new"]
    res = await coord.search.follow(s.id, ["a_megekko_nl"])
    assert coord.store["products"][res["id"]]["source_shop"] == "a_megekko_nl" and "a_megekko_nl" in coord.retailers
    # a barcode is one item: straight to the shops
    s = coord.search.start(EAN)
    view = await done(s)
    assert view["stage"] == "shops" and view["product"]["ean"] == EAN and by_id(view)["krefel"]["state"] == "found"
    # a page that can't be read asks what it is
    s = coord.search.start("https://www.bol.com/be/nl/p/onbekend-ding/1234/")
    view = await done(s)
    assert view["needs_details"] and view["error"]
    s = coord.search.start("https://www.bol.com/be/nl/p/onbekend-ding/1234/", details={"name": HEADPHONES, "ean": EAN})
    view = await done(s)
    assert not view["needs_details"] and by_id(view)["krefel"]["state"] == "found"
    for bad in ("https://www.bol.com/be/nl/s/?searchtext=x", "https://192.168.1.4/p/1", "https://www.google.com/x/y", "https://www.bol.com/", "x"):
        with pytest.raises(ValueError):
            coord.search.start(bad)


async def test_google_shopping_through_your_own_key(hass, entry, web, hass_ws_client):  # noqa: F811
    hass.config_entries.async_update_entry(entry, options={**entry.options, "serpapi_key": "k" * 32})
    coord = await setup(hass, entry)
    asked = []

    async def call(_hass, key, params):
        asked.append(params["engine"])
        if params["engine"] == "google_shopping":
            return {"shopping_results": [
                {"title": "Sony WH-1000XM5 Zwart", "source": "Onbekend", "price": "€ 270,00", "extracted_price": 270.0, "thumbnail": "https://t.example/1.jpg",
                 "immersive_product_page_token": "tok"}, {"title": 5}, None, {"title": "Hoesje Sony WH-1000XM5", "price": "€ 9"}]}
        return {"product_results": {"stores": [
            {"name": "Megekko", "link": "https://www.google.com/url?url=https%3A%2F%2Fwww.megekko.nl%2Fproduct%2Fsony-wh-1000xm5-zwart&x=1", "price": "€ 279,00",
             "extracted_price": 279.0, "tag": "Door Shoparize"},
            {"name": "Fnac", "price": "€ 305,00", "extracted_price": 305}, {"name": "US Shop", "link": "https://us.example.com/p/12", "price": "$200"}]}}
    with patch.object(serpapi, "_call", call):
        s = coord.search.start("sony wh-1000xm5")
        view = await done(s)
        assert any(x.startswith("Google Shopping") for x in view["items"][0]["sources"]) and view["items"][0]["price"] == 270.0
        coord.search.pick(s.id, view["items"][0]["id"])
        rows = by_id(await done(s))
    assert asked == ["google_shopping", "google_immersive_product"]
    assert rows["a_megekko_nl"]["state"] == "found" and rows["a_megekko_nl"]["sure"]
    assert rows["fnac_be"]["price"] == 305 and rows["fnac_be"]["state"] == "maybe" and rows["fnac_be"]["via"] == "google"     # a price, no page
    # the key stays here
    assert coord.settings_get()["serpapi_set"] is True and "k" * 32 not in str(coord.settings_get()) + str(coord.export_backup())
    from custom_components.argus import devtools, diagnostics
    assert "k" * 32 not in str(devtools.dump(coord)) and "k" * 32 not in str(await diagnostics.async_get_config_entry_diagnostics(hass, entry))
    # ticking the price without a page follows that price
    res = await coord.search.follow(s.id, ["fnac_be"])
    assert coord.store["offers"][res["id"]]["fnac_be"]["last_price"] == 305


async def test_serpapi_errors_never_show_the_key(hass, entry, aioclient_mock):  # noqa: F811
    await setup(hass, entry)
    aioclient_mock.get(serpapi.API_URL, status=401, json={"error": "Invalid API key"})
    with pytest.raises(ValueError, match="doesn't accept your key") as err:
        await serpapi.shopping(hass, "secretsecretsecret", "x", "be")
    assert "secretsecret" not in str(err.value)
    aioclient_mock.clear_requests()
    aioclient_mock.get(serpapi.API_URL, text="<html>", status=200)
    assert await serpapi.shopping(hass, "secretsecretsecret", "x", "be") == []


async def test_search_websocket_and_standard_shops(hass, entry, web, hass_ws_client):  # noqa: F811
    coord = await setup(hass, entry)
    ws = await hass_ws_client(hass)

    async def ask(**msg):
        await ws.send_json_auto_id(msg)
        return await ws.receive_json()
    r = await ask(type="argus/search", action="start", query="sony wh-1000xm5")
    assert r["success"] and r["result"]["busy"]
    sid = r["result"]["id"]
    await done(coord.search.get(sid))
    r = await ask(type="argus/search", action="state", session=sid)
    assert r["result"]["items"]
    assert (await ask(type="argus/search", action="pick", session=sid, item="nope"))["success"] is False
    assert (await ask(type="argus/search", action="cancel", session=sid))["success"]
    assert (await ask(type="argus/search", action="state", session=sid))["success"] is False
    assert (await ask(type="argus/shop_settings/standard", accept=False))["success"] is False
    r = await ask(type="argus/shop_settings/standard", accept=True)
    assert r["success"] and r["result"]["shops"] > 20
    await hass.async_block_till_done()
    opts = entry.options
    assert opts["country"] == "benl" and {"amazon_uk", "amazon_it"} <= {s["id"] for s in opts["shop_profile"]["shops"]}


def test_standard_shops_keep_what_you_have():
    starter = shops.load_starter()
    mine = {**starter, "shops": [{**starter["shops"][0], "name": "Mijn Amazon"}], "finders": []}
    merged, added = shops.merge_starter(mine, starter)
    assert merged["shops"][0]["name"] == "Mijn Amazon" and len(merged["shops"]) == len(starter["shops"]) and "Tweakers Pricewatch" in added
    assert shops.merge_starter(merged, starter)[1] == []


def test_belgium_and_the_netherlands_together():
    both = shops.validate_settings(shops.load_starter(), "benl")
    by = {s["id"]: s for s in both["shops"]}
    assert by["coolblue_be"]["domain"] == "coolblue.be" and by["coolblue_nl"]["domain"] == "coolblue.nl" and by["coolblue_nl"]["name"].endswith("(NL)")
    assert "krefel" in by and sum(s["domain"] == "bol.com" for s in both["shops"]) == 1
    finders = {f["id"] for f in both["finders"]}
    assert {"tweakers", "kieskeurig", "kieskeurig_nl"} <= finders and "tweakers_nl" not in finders
    amazons = {s["domain"] for s in both["shops"] if s["reader"] == "marketplace"}
    assert amazons == {"amazon.com.be", "amazon.nl", "amazon.fr", "amazon.de", "amazon.it", "amazon.es", "amazon.co.uk"}


def test_pounds_become_euros(rate):
    p = parse_page("amazon_uk", amazon("Sony WH-1000XM5", "200.00", "£"))
    assert p.price == 250.0 and p.foreign == (200.0, "GBP")
    assert parse_page("amazon_uk", amazon("Sony WH-1000XM5", "240.00", "€")).price == 240.0        # Amazon already shows euros
    del currency.RATES["GBP"]
    assert parse_page("amazon_uk", amazon("Sony WH-1000XM5", "200.00", "£")).price is None      # never a guess
    assert currency.parse_rates("<Cube currency='USD' rate='1.1'/><Cube currency='GBP' rate='0.8612'/>") == {"GBP": 0.8612}
    currency.set_rates({"GBP": 0.86})
    currency.set_rates({"GBP": 0.861})
    assert currency.RATES["GBP"] == 0.86                                      # a small move isn't a price drop


def test_the_currency_is_that_of_the_chosen_price(rate):
    recommended = '<script>{"priceCurrency":"EUR","price":"9.99"}</script>'
    page_ = amazon("Sony WH-1000XM5", "200.00", "£").replace("<html>", "<html>" + recommended)
    assert parse_page("amazon_uk", page_).price == 250.0                       # another offer on the page is in euros
    hidden = '<html><input name="items[0.base][customerVisiblePrice][amount]" value="240.00"><input name="items[0.base][customerVisiblePrice][currencyCode]" value="%s">'
    assert parse_page("amazon_uk", hidden % "EUR").price == 240.0 and parse_page("amazon_uk", hidden % "GBP").price == 300.0
    ld = '<script type="application/ld+json">{"@type":"Product","name":"X","offers":[{"price":"80","priceCurrency":"GBP"},{"price":"120","priceCurrency":"EUR"}]}</script>'
    assert parse_page("bol", ld).price == 100.0


def test_one_sided_variants_are_other_items():
    assert not same_item("Sony PS5", "Sony PS5 Slim 1TB")
    assert not same_item("Sony PS5 Slim", "Sony PS5 Pro")
    assert not same_item("Apple iPhone 15", "Apple iPhone 15 128 GB")
    assert same_item("Apple iPhone 15 128GB zwart", "Apple iPhone 15 128 GB black")
    assert same_item("Sony WH-1000XM5", "Sony WH-1000XM5 (WH1000XM5B.CE7) 30h")


def test_products_with_the_same_path_stay_apart():
    html = '<a href="/item?id=1&utm_source=x">Sony WH-1000XM5 zwart</a> <a href="/item?id=2">Sony WH-1000XM5 zilver</a> <a href="/item?id=1">Sony WH-1000XM5 zwart</a>'
    assert len(result_items(html, "shop.example", "sony wh-1000xm5")) == 2
    html = '<a href="/item?id=ABC">Sony WH-1000XM5 zwart</a> <a href="/Item/?id=abc">Sony WH-1000XM5 zilver</a> <a href="/item/?id=abc">Sony WH-1000XM5 zilver</a>'
    assert len(result_items(html, "shop.example", "sony wh-1000xm5")) == 2


@pytest.mark.parametrize("html", ['"priceCurrency":"GBP"', '"priceCurrency":"gbp"', "<b>&pound;20</b>", "<b>&#163;20</b>"])
async def test_rates_are_fetched_when_a_page_turns_out_to_be_in_pounds(hass, entry, web, html):  # noqa: F811
    coord = await setup(hass, entry)
    f = coord.fetcher
    with patch.object(f, "ensure_rates", AsyncMock()) as rates, patch.object(f, "_request", AsyncMock(return_value=(200, html))), \
            patch.object(f, "_wait_turn", AsyncMock()), patch("custom_components.argus.client.asyncio.sleep", AsyncMock()):
        await REAL_GET(f, "bol", "https://www.bol.com/be/nl/p/x/1/")
        rates.assert_awaited_once()


async def test_reported_prices_keep_their_currency(hass, entry, web, rate):  # noqa: F811
    hass.config_entries.async_update_entry(entry, options={**entry.options, "retailers": ["amazon_uk"]})
    coord = await setup(hass, entry)
    url = "https://www.amazon.co.uk/dp/B09XS7JWHH"
    pid = (await coord.add_product(None, name="Sony WH-1000XM5", discover=False))["id"]
    offer = coord.store["offers"].setdefault(pid, {}).setdefault("amazon_uk", {"url": url, "history": []})
    await hass.services.async_call(DOMAIN, "report_price", {"price": 240, "url": url}, blocking=True)      # an automation: euros
    assert offer["last_price"] == 240
    coord.relay_result({"url": url, "price": 240, "currency": "EUR", "retailer": "amazon_uk", "product": pid})
    assert offer["last_price"] == 240
    coord.relay_result({"url": url, "price": 200, "currency": "GBP", "retailer": "amazon_uk", "product": pid})
    assert offer["last_price"] == 250
    with pytest.raises(ValueError, match="which currency"):
        coord.report_price(200, url=url, via="userscript")                     # an older userscript doesn't say


async def test_follow_confirms_only_what_was_on_screen(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start(EAN)
    rows = by_id(await done(s))
    seen = {r: rows[r]["url"] or (f"#{rows[r]['via']}" if rows[r]["via"] else "") for r in ("krefel", "vandenborre")}
    s.rows["krefel"]["url"] = "https://www.krefel.be/nl/p/something-else/99/"      # replaced after the panel drew it
    res = await coord.search.follow(s.id, ["krefel", "vandenborre"], pages=seen)
    assert set(coord.store["offers"][res["id"]]) == {"vandenborre"} and "krefel" in coord.store["candidates"][res["id"]]
    assert res["followed"] == 2 and res["searching"] == 1


@pytest.mark.parametrize("title", ["Sony WH-1000XM5 Zwart", ""])
async def test_a_page_of_another_product_is_not_offered(hass, entry, web, title):  # noqa: F811
    web.pages["megekko.nl/product/sony-wh-1000xm5-zwart"] = (200, page(title, 279.0, "4006381333931"))
    coord = await setup(hass, entry)
    s = coord.search.start("sony wh-1000xm5")
    view = await done(s)
    coord.search.pick(s.id, view["items"][0]["id"])
    assert by_id(await done(s))["a_megekko_nl"]["state"] not in ("found", "maybe")


async def test_no_more_found_shops_than_can_be_watched(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start("sony wh-1000xm5")
    view = await done(s)
    coord.search.pick(s.id, view["items"][0]["id"])
    await done(s)
    coord.store["auto_shops"] = {f"a_{n}": {"id": f"a_{n}", "name": "x", "domain": f"x{n}.be"} for n in range(shops.MAX_AUTO_SHOPS)}
    with pytest.raises(ValueError, match="at most 100"):
        await coord.search.follow(s.id, ["a_megekko_nl"])
    assert not coord.store["products"]


async def test_standard_shops_enable_the_new_finders_and_respect_other_changes(hass, entry, web, hass_ws_client):  # noqa: F811
    starter = shops.load_starter()
    mine = {**starter, "finders": [f for f in starter["finders"] if f["id"] in ("tweakers", "kieskeurig")]}
    legal = {"accepted": 1, "version": shops.LEGAL_VERSION}
    hass.config_entries.async_update_entry(entry, options={**entry.options, "legal": legal, "shop_profile": mine, "country": "be", "finders": ["tweakers"]})
    await setup(hass, entry)
    ws = await hass_ws_client(hass)

    async def standard():
        await ws.send_json_auto_id({"type": "argus/shop_settings/standard", "accept": True, "country": "benl"})
        return await ws.receive_json()
    real = shops.load_starter

    def withdraw():
        hass.loop.call_soon_threadsafe(lambda: hass.config_entries.async_update_entry(entry, options={**entry.options, "legal": None}))
        return real()
    with patch("custom_components.argus.shops.load_starter", withdraw):
        assert (await standard())["success"] is False                          # the terms were withdrawn meanwhile
    await hass.async_block_till_done()
    assert entry.options["legal"] is None
    hass.config_entries.async_update_entry(entry, options={**entry.options, "legal": legal})
    await hass.async_block_till_done()

    def other_country():
        hass.loop.call_soon_threadsafe(lambda: hass.config_entries.async_update_entry(entry, options={**entry.options, "country": "nl"}))
        return real()
    with patch("custom_components.argus.shops.load_starter", other_country):
        assert (await standard())["success"] is False                          # another administrator chose a country
    await hass.async_block_till_done()
    assert entry.options["country"] == "nl"
    hass.config_entries.async_update_entry(entry, options={**entry.options, "country": "be"})
    await hass.async_block_till_done()
    assert (await standard())["success"]
    await hass.async_block_till_done()
    on = entry.options["finders"]
    assert "kieskeurig_nl" in on and "kieskeurig" not in on and len(on) == len(set(on))


async def test_the_browser_gets_no_local_addresses(hass, entry, web):  # noqa: F811
    from custom_components.argus.websocket_api import RelayView

    coord = await setup(hass, entry)
    work = {"total": 3, "items": [{"retailer": "a_x", "url": "https://x.example/p"}, {"retailer": "a_y", "url": "https://y.example/p"},
                                  {"retailer": "bol", "url": "https://www.bol.com/p"}]}

    async def check(url):
        if "x.example" in url:
            raise ValueError("not a public address")
    with patch.object(coord.fetcher, "_check_public", check):
        assert [i["retailer"] for i in (await RelayView._public(coord, work, 40))["items"]] == ["a_y", "bol"]
        assert [i["retailer"] for i in (await RelayView._public(coord, work, 1))["items"]] == ["a_y"]     # refused ones take no place


async def test_confirming_later_respects_the_limit_of_found_shops(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    pid = (await coord.add_product(None, name="Sony WH-1000XM5", discover=False))["id"]
    new = {"id": "a_new_be", "name": "New", "domain": "new.be", "found_by": None, "country": "be"}
    assert coord._add_candidate(pid, "a_new_be", {"url": "https://www.new.be/p/x", "sure": True, "price": 200.0, "new_shop": new})
    coord.store["auto_shops"] = {f"a_{n}": {"id": f"a_{n}", "name": "x", "domain": f"x{n}.be"} for n in range(shops.MAX_AUTO_SHOPS)}
    with pytest.raises(ValueError, match="at most 100"):
        coord.answer_candidate(pid, "a_new_be", True)
    token = coord.candidate_token(pid, [coord.store["candidates"][pid]["a_new_be"]])
    assert coord.answer_token(f"ARGUS_YES_{token}") == 0
    assert "a_new_be" in coord.store["candidates"][pid] and "a_new_be" not in coord.store["auto_shops"]      # still waiting
    coord.store["auto_shops"].popitem()
    assert coord.answer_candidate(pid, "a_new_be", True) == 1


def ld(*offers):
    import json
    return f'<script type="application/ld+json">{json.dumps({"@type": "Product", "name": "Sony WH-1000XM5", "url": "/p/sony-xm5/1/", "offers": list(offers)})}</script>'


GBP80, EUR90 = {"price": "80", "priceCurrency": "GBP"}, {"price": "90", "priceCurrency": "EUR"}


def test_offers_in_two_currencies_are_compared_in_euros(rate):
    assert parse_page("bol", ld(GBP80, EUR90)).price == 90.0
    assert parse_page("bol", ld(GBP80)).price == 100.0
    was = {"priceSpecification": {"priceType": "https://schema.org/ListPrice", "price": "120", "priceCurrency": "EUR"}}
    p = parse_page("bol", ld({**GBP80, **was}))
    assert (p.price, p.list_price) == (100.0, 120.0)
    was["priceSpecification"]["price"] = "95"
    assert parse_page("bol", ld({**GBP80, **was})).list_price is None              # lower than what you pay now
    del currency.RATES["GBP"]
    assert parse_page("bol", ld(GBP80, EUR90)).price == 90.0 and parse_page("bol", ld(GBP80)).price is None


def test_result_prices_are_in_euros(rate):
    assert result_items(ld(GBP80), "shop.example", "sony wh-1000xm5")[0]["price"] == 100.0
    assert result_items(ld({"price": "80"}), "amazon.co.uk", "sony wh-1000xm5")[0]["price"] == 100.0
    del currency.RATES["GBP"]
    assert result_items(ld(GBP80), "shop.example", "sony wh-1000xm5")[0]["price"] is None


def test_the_parser_lab_shows_the_currency(rate):
    from custom_components.argus import lab
    assert "£80.00, €90.00" in str(lab.analyze("bol", ld(GBP80, EUR90), parse_page("bol", ld(GBP80, EUR90)), None))


def test_a_bad_link_does_not_drop_the_results():
    html = ('<a href="ftp://shop.example/p/sony-wh-1000xm5">Sony WH-1000XM5 ftp</a><a href="https://[bad/p/x">Sony WH-1000XM5 broken</a>'
            '<a href="/p/sony-wh-1000xm5/1">Sony WH-1000XM5 zwart</a>')
    assert [i["url"] for i in result_items(html, "shop.example", "sony wh-1000xm5")] == ["https://www.shop.example/p/sony-wh-1000xm5/1"]


class Rates:
    """The European Central Bank, answering slowly."""

    def __init__(self, text):
        self.text_, self.calls, self.status = text, 0, 200

    def get(self, *_a, **_k):
        self.calls += 1
        return self

    async def __aenter__(self):
        await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *_a):
        return False

    async def text(self):
        return self.text_


@pytest.fixture
def no_rate():
    rates, state = dict(currency.RATES), dict(currency.STATE)
    currency.RATES.pop("GBP", None)
    currency.STATE.update(ts=0.0, tried=0.0)
    yield
    currency.RATES.clear()
    currency.RATES.update(rates)
    currency.STATE.update(state)


async def test_a_running_rate_lookup_is_waited_for(hass, entry, web, no_rate):  # noqa: F811
    coord = await setup(hass, entry)
    ecb = Rates("<Cube currency='GBP' rate='0.8'/>")
    with patch("homeassistant.helpers.aiohttp_client.async_get_clientsession", return_value=ecb):
        async def late():
            await coord.fetcher.ensure_rates()
            return currency.RATES.get("GBP")
        assert await asyncio.gather(late(), late()) == [0.8, 0.8] and ecb.calls == 1


async def test_a_reported_price_in_pounds_fetches_the_rate(hass, entry, web, no_rate):  # noqa: F811
    coord = await setup(hass, entry)
    url = "https://www.krefel.be/nl/p/x/1/"
    pid = (await coord.add_product(None, name="Sony WH-1000XM5", discover=False))["id"]
    offer = coord.store["offers"].setdefault(pid, {}).setdefault("krefel", {"url": url, "history": []})
    ecb = Rates("")
    waiting = lambda: [i for i in coord.continuous_items(None)["items"] if i["url"] == url]  # noqa: E731
    with patch("homeassistant.helpers.aiohttp_client.async_get_clientsession", return_value=ecb):
        assert waiting()
        await coord.rates_for("GBP")
        with pytest.raises(ValueError, match="no exchange rate"):
            coord.relay_result({"url": url, "price": 200, "currency": "GBP", "retailer": "krefel", "product": pid})
        assert not waiting() and "relay_ts" not in offer            # not over and over, but again when there can be a rate
        offer["relay_wait"] = currency.STATE["tried"] = 0
        assert waiting()
        ecb.text_ = "<Cube currency='GBP' rate='0.8'/>"
        await hass.services.async_call(DOMAIN, "report_price", {"price": 200, "url": url, "currency": "GBP"}, blocking=True)
    assert offer["last_price"] == 250


async def test_another_item_does_not_reuse_the_offers_of_the_first(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start("sony wh-1000xm5")
    await done(s)
    item = s.items[0]["id"]
    first = coord.search.pick(s.id, item).product["id"]
    coord.search.back(s.id)
    assert coord.search.pick(s.id, item).product["id"] != first
    coord.search.cancel(s.id)


async def test_only_a_new_shop_does_not_open_every_shop(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start(EAN)
    await done(s)
    s.new_shops["a_new_be"] = {"id": "a_new_be", "name": "New", "domain": "new.be", "found_by": None, "country": "be"}
    coord.search._found(s, "a_new_be", "https://www.new.be/p/x", "Sony WH-1000XM5", 200.0, [], sure=True, how="agg")
    pid = (await coord.search.follow(s.id, ["a_new_be"], pages={}))["id"]          # nothing seen: asked
    assert "a_new_be" in coord.store["candidates"][pid]
    assert coord.store["products"][pid]["shops"] == ["a_new_be"] and coord.shops_for(pid) == []
    coord.answer_candidate(pid, "a_new_be", False)
    assert coord.shops_for(pid) == []


async def test_a_replaced_comparison_price_is_asked(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start(EAN)
    await done(s)
    s.rows["krefel"].update(state="maybe", url=None, via="kelkoo", price=200.0)
    pid = (await coord.search.follow(s.id, ["krefel"], pages={"krefel": "#shoparize"}))["id"]
    assert "krefel" in coord.store["candidates"][pid]


def settings(shops_):
    return {"format": shops.SETTINGS_FORMAT, "version": shops.SETTINGS_VERSION, "shops": shops_}


def test_both_countries_may_hold_twice_as_many_shops():
    many = [{"id": f"s{n}", "name": f"S{n}", "domain": {"be": f"s{n}.be", "nl": f"s{n}.nl"}} for n in range(31)]
    data = shops.validate_settings(settings(many))
    assert len(shops.validate_settings(data, "benl")["shops"]) == 62
    with pytest.raises(ValueError):
        shops.validate_settings(settings([{"id": f"s{n}", "name": "S", "domain": f"s{n}.be"} for n in range(61)]))


def test_dutch_versions_get_an_id_of_their_own():
    long = "x" * 40
    out = shops.validate_settings(settings([
        {"id": "shop_be", "name": "A", "domain": {"be": "a.be", "nl": "a.nl"}}, {"id": "shop_nl", "name": "B", "domain": "b.nl"},
        {"id": long, "name": "C", "domain": {"be": "c.be", "nl": "c.nl"}}]), "benl")["shops"]
    ids = {s["domain"]: s["id"] for s in out}
    assert len(ids) == 5 and len(set(ids.values())) == 5 and ids["b.nl"] == "shop_nl" and all(len(i) <= 40 for i in ids.values())


def test_the_currency_belongs_to_the_price_itself(rate):
    other = '{"recommendation":{"currency":"GBP"},'
    assert parse_page("bol", other + '"product":{"price":{"value":100,"currency":"EUR"}}}').price == 100
    assert parse_page("bol", other + '"product":{"price":{"value":100}}}').price == 100
    assert parse_page("bol", '{"product":{"price":{"value":80},"currency":"GBP"}}').price == 100
    assert parse_page("bol", '<i itemprop="priceCurrency" content="GBP"></i><i itemprop="price" content="80"></i>').price == 100
    meta = '<meta property="product:price:amount" content="100"><script>{"priceCurrency":"GBP"}</script>'
    assert parse_page("krefel", meta).price == 100 and parse_page("a_shop_uk", meta).price == 125
    for euro in ("<b>€ 100</b>", "<b>&euro; 100</b>", '{"currency":"EUR"}', '"\\u20ac 100"'):     # it sells in euros; the pounds are of something else
        assert parse_page("a_shop_uk", meta + euro).price == 100
    box = 'name="items[0.base][customerVisiblePrice][%s]" value="%s"'
    assert parse_page("amazon_uk", f'<input {box % ("currencyCode", "EUR")}><input {box % ("amount", "240.00")}>').price == 240
    assert parse_page("amazon_uk", f'<input {box % ("amount", "240.00")}><input {box % ("currencyCode", "GBP")}>').price == 300


async def test_no_rates_before_the_terms_are_accepted(hass, entry, web, no_rate):  # noqa: F811
    coord = await setup(hass, entry)
    ecb = Rates("<Cube currency='GBP' rate='0.8'/>")
    with patch("homeassistant.helpers.aiohttp_client.async_get_clientsession", return_value=ecb), patch("custom_components.argus.client.ready", return_value=False):
        await coord.rates_for("GBP")
    assert ecb.calls == 0


async def test_a_report_waits_but_not_for_another_link_or_a_reload(hass, entry, web, rate):  # noqa: F811
    coord = await setup(hass, entry)
    pid = (await coord.add_product(None, name="Sony WH-1000XM5", discover=False))["id"]
    old = "https://www.krefel.be/nl/p/x/1/"
    offer = coord.store["offers"].setdefault(pid, {}).setdefault("krefel", {"url": old, "history": []})

    async def relink():
        offer["url"] = "https://www.krefel.be/nl/p/y/2/"
    with patch.object(coord.fetcher, "ensure_rates", relink), pytest.raises(ValueError, match="changed meanwhile"):
        await coord.rates_for("GBP", pid, "krefel", old)

    async def reload():
        await coord.async_shutdown()
    with patch.object(coord.fetcher, "ensure_rates", reload), pytest.raises(ValueError, match="restarting"):
        await coord.rates_for("GBP", pid, "krefel", old)
    with pytest.raises(ValueError, match="restarting"):
        coord.relay_result({"url": old, "price": 200, "retailer": "krefel", "product": pid})
    with patch.object(coord._store, "async_delay_save") as save:
        coord._save()
        save.assert_not_called()


async def test_a_wrong_barcode_keeps_the_details_open(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    v = await done(coord.search.start("https://www.krefel.be/nl/p/sony/1/", details={"ean": "12345678"}))
    assert v["needs_details"] and "barcode" in v["error"] and not v["shops"]


async def test_a_barcode_search_tells_what_went_wrong(hass, entry, web):  # noqa: F811
    from custom_components.argus.i18n import LocalizedError
    coord = await setup(hass, entry)
    hass.config_entries.async_update_entry(entry, options={**entry.options, serpapi.CONF_SERPAPI_KEY: "k" * 64})
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    with patch.object(coord.fetcher, "identify", AsyncMock(return_value={})), \
            patch.object(serpapi, "shopping", AsyncMock(side_effect=LocalizedError("quota used up"))):
        assert "quota" in (await done(coord.search.start("4006381333931")))["error"]


async def test_a_redirect_to_an_accessory_is_no_result(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    f, final = coord.fetcher, "https://www.krefel.be/nl/p/x/1/"
    for title, n in (("Hoesje voor Sony WH-1000XM5", 0), ("Sony WH-1000XM5 koptelefoon", 1)):
        with patch.object(f, "get_page", AsyncMock(return_value=(200, page(title, 20.0, ""), None))), patch.dict(f.final_url, {"krefel": final}):
            assert len((await coord.search._shop("krefel", "sony wh-1000xm5"))[0]) == n


async def test_a_switched_off_shop_is_not_asked(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start("sony wh-1000xm5")
    await done(s)
    it = {**s.items[0], "links": [{"retailer": "krefel", "url": "https://www.krefel.be/nl/p/x/1/"}]}
    off = [r for r in coord.retailers if r != "krefel"]
    s.product, s.rows = {"category": "other", "name": "x", "ean": None}, {}
    with patch.object(type(coord), "retailers", off), patch.object(coord.search, "_check", AsyncMock()) as check, \
            patch.object(coord.search, "_find_shops", AsyncMock()) as find:
        await coord.search._from_item(s, it)
    check.assert_not_called()
    assert find.await_args.args[3] == {}


async def test_follow_edge_cases(hass, entry, web):  # noqa: F811
    from custom_components.argus.i18n import LocalizedError
    coord = await setup(hass, entry)
    first = coord.search.start(EAN)
    await done(first)
    with pytest.raises(ValueError, match="Another item"):
        await coord.search.follow(first.id, ["krefel"], pages={}, item="other")
    first.task = task = hass.loop.create_task(asyncio.sleep(30))
    with patch.object(coord, "add_product", AsyncMock(side_effect=LocalizedError("full"))), pytest.raises(ValueError):
        await coord.search.follow(first.id, ["krefel"], pages={})
    assert not task.cancelled() and not task.cancelling()                        # the search goes on

    # a price without a page is confirmed, and its page is looked for right away; a new shop that can't be used stays in the list
    first.rows["krefel"].update(state="maybe", url=None, via="shoparize", price=200.0)
    with patch.object(coord, "queue_first_check") as queue:
        res = await coord.search.follow(first.id, ["krefel"], pages={"krefel": "#shoparize"}, item=first.product["id"])
        queue.assert_called_once()
    assert res["followed"] == 1 and res["searching"] == 1

    # followed again under another name; the page changed into one you turned down: searched further
    again = coord.search.start(EAN)
    await done(again)
    url = "https://www.vandenborre.be/p/sony"
    from custom_components.argus.parsers import url_key
    coord.store.setdefault("rejected", {})[res["id"]] = [url_key("vandenborre", url)]
    again.rows["vandenborre"].update(state="found", url=url, via=None, price=250.0)
    with patch.object(coord, "queue_first_check") as queue:
        await coord.search.follow(again.id, ["vandenborre"], pages={"vandenborre": "x"}, name="  My  headphones ")
        queue.assert_called_once()
    assert coord.store["products"][res["id"]]["name"] == "My headphones"


async def test_a_new_shop_that_overlaps_another_does_not_open_every_shop(hass, entry, web):  # noqa: F811
    coord = await setup(hass, entry)
    s = coord.search.start(EAN)
    await done(s)
    s.new_shops["a_sub"] = {"id": "a_sub", "name": "Sub", "domain": "sub.krefel.be", "found_by": None, "country": "be"}
    url = "https://sub.krefel.be/p/x"
    coord.search._found(s, "a_sub", url, "Sony WH-1000XM5", 200.0, [], sure=True, how="agg")
    pid = (await coord.search.follow(s.id, ["a_sub"], pages={"a_sub": url}))["id"]
    assert coord.store["products"][pid]["shops"] == ["a_sub"] and coord.shops_for(pid) == []


def test_ids_with_a_space_still_get_a_dutch_version():
    out = shops.validate_settings(settings([{"id": "shop_be ", "name": "A", "domain": {"be": "a.be", "nl": "a.nl"}}]), "benl")["shops"]
    assert [x["id"] for x in out] == ["shop_be", "shop_nl"]


def test_labels_behind_a_condition_with_brackets_are_translated():
    from scripts.i18n_extract import extract
    assert {"Tick all", "None", "Still looking at:", "Not found here. Tick a shop to let ARGUS keep looking there:"} <= set(extract())
