"""Ingest crested gecko markets outside MorphMarket into cross_platform_listings.

Korea: Feedle (the main Korean reptile marketplace) and Korean breeder
shops on Cafe24 and imweb. Japan: Repsuki, a search site listing stock
from Japanese reptile shops. Europe: terraristik.com classifieds. US: TikisGeckos and
Altitude Exotics. Each run also stores exchange rates (fx_rates) and one
price snapshot per listing per day (cross_platform_observations) so the
Markets page can show trends.

Writes ONLY public.cross_platform_listings (and optional first-image rows
in cross_platform_listing_images). Never touches market_listings, listings,
price_history, combo_index_daily, or MorphMarket median views. Never calls
mark_unseen.

Sources (public storefront HTML/JSON only):
  feedle_air  https://air.feedle.me/  via the homepage's public getPetList
              server action (same catalog the infinite-scroll grid uses).
              Native list price is KRW; Air displays USD with Feedle's
              published formula and SSR rate. We store that USD ask.
  feedle_kr   Same catalog, stored as KRW. www.feedle.me currently 307s to
              air.feedle.me, so there is no separate domestic HTML feed.
              KRW is never written into a USD column.
  tikis       https://tikisgeckos.com/products.json (Shopify, paginated)
  altitude    https://www.altitudeexotics.com/geckos (Next.js HTML;
              /shop redirects here). Squarespace product-list markup is
              still accepted if a saved page has it.

Usage:
  python scrape_cross_platform.py --source=all --dry-run
  python scrape_cross_platform.py --source=feedle_air
  python scrape_cross_platform.py --source=tikis --dry-run --max-pages=2
  python scrape_cross_platform.py --source=kr_shops --dry-run --max-pages=1
  python scrape_cross_platform.py --source=terraristik --dry-run --max-pages=1

Env:
  SUPABASE_URL / SUPABASE_SERVICE_KEY   required unless --dry-run
  TRIGGERED_BY                          scrape_runs.triggered_by
  MAX_PAGES                             list-page cap (default 250)
  PAGE_SLEEP_S                          pause between pages (default 0.35)
  USER_AGENT                            override the polite UA
  DECODO_API_KEY                        Web Data API key (Feedle is skipped, FEEDLE_SKIPPED)
  DECODO_AUTH                           legacy Basic token, used if no API key
  FEEDLE_FETCH                          auto (default), decodo or direct
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import traceback
from typing import Any, Optional

import requests

from lib.intl_markets import (
    JP_CRESTED_RE,
    cursor_param_names,
    jp_listing_flags,
    parse_imweb_list,
    parse_repsuki_list,
    find_server_action_id,
    kr_listing_flags,
    parse_cafe24_list,
    parse_frankfurter,
    parse_terraristik_ad,
    parse_terraristik_search,
    script_srcs,
)
from lib.cross_platform import (
    CRESTED_SPECIES,
    FEEDLE_CRESTED_CODE,
    OTHER_SPECIES_RE,
    altitude_catalog_item_is_crested,
    altitude_catalog_items,
    altitude_listing_from_item,
    exclude_from_combo_arb,
    feedle_air_usd,
    is_crested_text,
    is_feedle_group_lot,
    is_group_lot_text,
    is_merch_text,
    krw_to_usd,
    shopify_available,
    shopify_price_usd,
    traits_csv,
)

USER_AGENT = os.environ.get(
    "USER_AGENT",
    "GeckDataBot/1.0 (crested gecko market tracker)",
)
REQUEST_TIMEOUT_S = 45
UPSERT_BATCH = 50
IMAGE_BATCH = 50
FEEDLE_ORIGIN = "https://air.feedle.me"
FEEDLE_ACTION_FALLBACK = "4040e5c610e74ef64f03558baad393e91853278b2c"
TIKIS_PRODUCTS = "https://tikisgeckos.com/products.json"
ALTITUDE_SHOP = "https://www.altitudeexotics.com/geckos"
FRANKFURTER = "https://api.frankfurter.app/latest"

GETPETLIST_HASH_RE = re.compile(
    r'createServerReference\)\("([0-9a-f]{40,64})",[^"]*"getPetList"',
)
EXCHANGE_RATE_RE = re.compile(r'\["\$","\$L[0-9a-z]+",null,\{"value":(\d{3,5})\}')
CRESTED_CODE_RE = re.compile(
    r'\{"id":"[0-9a-f-]+","name":"[^"]*","code":"(\d+)","name_en":"crested gecko"',
)
SESSION = requests.Session()
SESSION.headers.update(
    {
        "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        "User-Agent": USER_AGENT,
    }
)


def log(message: str) -> None:
    ts = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(f"[{ts}] {message}", flush=True)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def page_sleep() -> float:
    raw = os.environ.get("PAGE_SLEEP_S", "0.35")
    return max(0.0, float(raw))


def max_pages() -> int:
    raw = os.environ.get("MAX_PAGES", "250")
    return max(1, int(raw))


def start_scrape_run(supabase, scrape_type: str) -> int:
    triggered_by = os.environ.get("TRIGGERED_BY", "manual")
    row = (
        supabase.table("scrape_runs")
        .insert(
            {
                "scrape_type": scrape_type,
                "status": "running",
                "triggered_by": triggered_by,
            }
        )
        .execute()
    )
    run_id = int(row.data[0]["id"])
    log(f"scrape_runs row created id={run_id} type={scrape_type}")
    return run_id


def finalise_scrape_run(
    supabase,
    run_id: int,
    *,
    status: str,
    attempted: int,
    succeeded: int,
    failed: int,
    error_message: Optional[str] = None,
) -> None:
    supabase.table("scrape_runs").update(
        {
            "finished_at": now_iso(),
            "status": status,
            "records_attempted": attempted,
            "records_succeeded": succeeded,
            "records_failed": failed,
            "error_message": error_message,
        }
    ).eq("id", run_id).execute()
    log(
        f"scrape_runs id={run_id} closed: status={status} "
        f"attempted={attempted} succeeded={succeeded} failed={failed}"
    )


def polite_get(url: str, **kwargs: Any) -> requests.Response:
    resp = SESSION.get(url, timeout=REQUEST_TIMEOUT_S, **kwargs)
    resp.raise_for_status()
    return resp


# ---------------------------------------------------------------------------
# Feedle transport
# ---------------------------------------------------------------------------
#
# From 15 Dec 2026 air.feedle.me answered the GitHub runner's first request
# with 429, so every run stored nothing. Feedle's page, its JS chunks and the
# getPetList server action now go through the Decodo Web Scraping API (a
# residential IP per request) whenever DECODO_AUTH is set. Plain requests
# without JS rendering, so each one is a cheap Decodo request; every one is
# counted by the monthly budget guard (lib/budget.py) on real runs.
#
# FEEDLE_FETCH=direct forces the old direct path, =decodo requires Decodo.

FEEDLE_DECODO_TRIES = 3
_FEEDLE_DECODO: dict[str, Any] = {}


def _decodo_configured() -> bool:
    return bool(os.environ.get("DECODO_API_KEY") or os.environ.get("DECODO_AUTH"))


def feedle_fetch_mode() -> str:
    mode = os.environ.get("FEEDLE_FETCH", "auto").strip().lower() or "auto"
    if mode not in ("auto", "decodo", "direct"):
        raise ValueError(f"FEEDLE_FETCH must be auto, decodo or direct, not {mode!r}")
    if mode == "auto":
        return "decodo" if _decodo_configured() else "direct"
    if mode == "decodo" and not _decodo_configured():
        raise RuntimeError("FEEDLE_FETCH=decodo but neither DECODO_API_KEY nor DECODO_AUTH is set")
    return mode


def feedle_decodo():
    """One DecodoClient per run, with the budget guard when Supabase is set."""
    if "client" not in _FEEDLE_DECODO:
        from lib.decodo_client import DecodoClient

        budget = None
        if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"):
            try:
                from lib.budget import DecodoBudget
                from lib.supabase_client import get_supabase

                budget = DecodoBudget(get_supabase())
            except Exception as exc:  # noqa: BLE001
                log(f"WARN feedle: no Decodo budget guard this run: {exc}")
        _FEEDLE_DECODO["budget"] = budget
        _FEEDLE_DECODO["client"] = DecodoClient(budget=budget)
        _FEEDLE_DECODO["requests"] = 0
    return _FEEDLE_DECODO["client"]


def feedle_decodo_done() -> None:
    """Log the run's Decodo use and save the budget tally."""
    if "client" not in _FEEDLE_DECODO:
        return
    log(f"feedle: {_FEEDLE_DECODO.get('requests', 0)} Decodo requests this run")
    budget = _FEEDLE_DECODO.get("budget")
    if budget is not None:
        budget.flush()
    _FEEDLE_DECODO.clear()


def _feedle_via_decodo(url: str, **kwargs: Any) -> str:
    """Fetch through Decodo; retry when Feedle itself says 429 or 5xx."""
    client = feedle_decodo()
    status = None
    snippet = ""
    for attempt in range(1, FEEDLE_DECODO_TRIES + 1):
        resp = client.fetch(url, headless=None, **kwargs)
        snippet = (resp.html or "").strip().replace("\n", " ")[:120]
        _FEEDLE_DECODO["requests"] = _FEEDLE_DECODO.get("requests", 0) + resp.attempts
        status = resp.status_code
        if status == 200:
            return resp.html
        if status != 429 and status < 500:
            break
        log(f"WARN feedle {status} via Decodo for {url} (try {attempt}/{FEEDLE_DECODO_TRIES})")
        time.sleep(2 * attempt)
    raise RuntimeError(f"Feedle returned HTTP {status} via Decodo for {url}: {snippet}")


def feedle_get(url: str, *, prefer_direct: bool = False) -> str:
    """GET a Feedle URL as text.

    prefer_direct tries the runner first and falls back to Decodo, for the
    static JS chunks, which are often served even when the page is not.
    """
    if feedle_fetch_mode() == "direct":
        return polite_get(url).text
    if prefer_direct:
        try:
            return polite_get(url).text
        except Exception as exc:  # noqa: BLE001
            log(f"feedle direct GET failed ({exc}); trying Decodo")
    return _feedle_via_decodo(url)


def feedle_post(url: str, body: str, headers: dict[str, str]) -> str:
    """POST to Feedle and return the response text."""
    if feedle_fetch_mode() == "direct":
        resp = SESSION.post(url, data=body, timeout=REQUEST_TIMEOUT_S, headers=headers)
        resp.raise_for_status()
        return resp.text
    return _feedle_via_decodo(url, http_method="POST", body=body, headers=headers)


# ---------------------------------------------------------------------------
# Feedle
# ---------------------------------------------------------------------------


def _decode_next_f(html: str) -> str:
    blob_parts: list[str] = []
    for raw in re.findall(
        r'self\.__next_f\.push\(\[(\d+),("(?:\\.|[^"\\])*")\]\)', html
    ):
        try:
            blob_parts.append(json.loads(raw[1]))
        except json.JSONDecodeError:
            continue
    return "".join(blob_parts)


def discover_feedle_action_id(html: str, max_chunks: int = 40) -> str:
    """Find getPetList's server-action id.

    Next.js assigns a new id on every Feedle deploy. It is declared in the
    page's client JS chunks, not the HTML, so read those. On 2026-09-08 a
    deploy retired the hard-coded fallback and every run after that got a
    404 while reporting nothing.
    """
    match = GETPETLIST_HASH_RE.search(html)
    found: Optional[str] = match.group(1) if match else None
    # Read every chunk: the action is declared in one, but the request's
    # field names (the paging cursor among them) are set in another.
    for url in script_srcs(html, FEEDLE_ORIGIN)[:max_chunks]:
        try:
            js = feedle_get(url, prefer_direct=True)
        except Exception as exc:  # noqa: BLE001
            log(f"WARN feedle chunk {url}: {exc}")
            continue
        for name in cursor_param_names(js):
            if name not in FEEDLE_CURSOR_PARAMS:
                FEEDLE_CURSOR_PARAMS.append(name)
        if not found:
            found = find_server_action_id(js, "getPetList")
            if found:
                log(f"feedle getPetList action found in {url.rsplit('/', 1)[-1]}")
    log(f"feedle cursor names in JS: {FEEDLE_CURSOR_PARAMS or 'none'}")
    if found:
        return found
    log("WARN feedle getPetList action not found in JS; using the stored fallback")
    return FEEDLE_ACTION_FALLBACK


def discover_feedle_rate(html: str) -> Optional[float]:
    blob = _decode_next_f(html)
    match = EXCHANGE_RATE_RE.search(blob) or EXCHANGE_RATE_RE.search(html)
    if match:
        return float(match.group(1))
    # Last resort: the SSR payload on 2026-08-30 was {"value":1340}.
    loose = re.search(r'\{"value":(1[0-9]{3,4})\}', blob)
    if loose:
        return float(loose.group(1))
    return None


def discover_feedle_crested_code(html: str) -> str:
    blob = _decode_next_f(html)
    match = CRESTED_CODE_RE.search(blob) or CRESTED_CODE_RE.search(html)
    return match.group(1) if match else FEEDLE_CRESTED_CODE


def parse_flight_result(text: str) -> dict[str, Any]:
    for line in text.splitlines():
        if not line.startswith("1:"):
            continue
        payload = json.loads(line[2:])
        if isinstance(payload, dict):
            return payload
    for line in text.splitlines():
        if '"data"' in line and line[:2] in ("0:", "1:"):
            payload = json.loads(line[2:])
            if isinstance(payload, dict) and "data" in payload:
                return payload
    raise ValueError("Feedle getPetList flight response had no data object")


def feedle_get_pet_list(
    action_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    tree = [
        "",
        {
            "children": [
                "(main)",
                {"children": ["__PAGE__", {}, None, None]},
                None,
                None,
            ]
        },
        None,
        None,
    ]
    text = feedle_post(
        FEEDLE_ORIGIN + "/",
        json.dumps([payload]),
        {
            "Accept": "text/x-component",
            "Content-Type": "text/plain;charset=UTF-8",
            "Next-Action": action_id,
            "Next-Router-State-Tree": json.dumps(tree),
            "User-Agent": USER_AGENT,
        },
    )
    return parse_flight_result(text)


def frankfurter_usd_krw() -> Optional[float]:
    """USD per 1 KRW inverted: returns KRW per 1 USD from a public FX table."""
    try:
        resp = polite_get(
            FRANKFURTER,
            params={"from": "USD", "to": "KRW"},
        )
        data = resp.json()
        rate = float((data.get("rates") or {}).get("KRW"))
        return rate if rate > 0 else None
    except Exception as exc:  # noqa: BLE001
        log(f"WARN frankfurter FX: {exc}")
        return None


def feedle_seller_name(pet: dict[str, Any]) -> str:
    for key in ("kr_seller_name", "seller_name", "nickname", "kr_seller"):
        val = pet.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            for nested in ("name", "name_en", "nickname", "display_name"):
                n = val.get(nested)
                if isinstance(n, str) and n.strip():
                    return n.strip()
    return "Feedle"


def feedle_image_url(pet: dict[str, Any]) -> Optional[str]:
    thumb = pet.get("thumbnailUrl") or pet.get("failUrl")
    if isinstance(thumb, str) and thumb.startswith("http"):
        return thumb
    return None


def build_feedle_rows(
    pet: dict[str, Any],
    *,
    air_rate: Optional[float],
    kr_rate: Optional[float],
    kr_rate_source: str,
) -> list[tuple[dict[str, Any], Optional[str]]]:
    species_name = str(pet.get("species_name_en") or "")
    traits = pet.get("trait_names_en") if isinstance(pet.get("trait_names_en"), list) else []
    # getPetList is already called with species=0001 (crested). Skip only
    # if the English species label is clearly another animal.
    if OTHER_SPECIES_RE.search(species_name) and not is_crested_text(species_name):
        return []
    external_id = str(pet.get("id") or "")
    if not external_id:
        return []
    krw_raw = pet.get("price")
    try:
        krw = float(krw_raw) if krw_raw is not None else None
    except (TypeError, ValueError):
        krw = None
    if krw is not None and krw <= 0:
        krw = None
    version = pet.get("global_price_version")
    sale_status = str(pet.get("sale_status") or "")
    title_bits = [t for t in traits if t] or [species_name or "Crested Gecko"]
    title = " ".join(str(t) for t in title_bits)
    sex = pet.get("sex")
    size = pet.get("size")
    # Title is joined trait_names_en. Quad / Pair / Trio are morphs there,
    # so do not run the MorphMarket group-lot regex against that string.
    listing_name = pet.get("name") or pet.get("name_en") or pet.get("title")
    if isinstance(listing_name, str) and listing_name.strip() == title.strip():
        listing_name = None
    group_lot = is_feedle_group_lot(
        title=listing_name,
        size=size,
        sale=sale_status,
        traits=traits,
    )
    seller = feedle_seller_name(pet)
    url = f"{FEEDLE_ORIGIN}/pet/{external_id}"
    image = feedle_image_url(pet)
    traits_raw = traits_csv(list(traits))
    observed = now_iso()
    rows: list[tuple[dict[str, Any], Optional[str]]] = []

    air_usd = feedle_air_usd(krw, air_rate, version)
    air_payload = {
        "sex": sex,
        "size": size,
        "lineage": {
            "father_pet_id": pet.get("father_pet_id"),
            "mother_pet_id": pet.get("mother_pet_id"),
        },
        "sold": sale_status != "FOR_SALE",
        "sale_status": sale_status,
        "qty": 1 if sale_status == "FOR_SALE" else 0,
        "images": [image] if image else [],
        "source_url": url,
        "shop": "feedle_air",
        "is_group_lot": group_lot,
        "exclude_from_combo_arb": group_lot,
        "krw_price": krw,
        "usd_rate_used": air_rate,
        "usd_rate_source": "feedle_ssr",
        "global_price_version": version,
        "kr_seller_id": pet.get("kr_seller_id"),
        "kr_seller_is_guaranteed": pet.get("kr_seller_is_guaranteed"),
        "species_name_en": species_name,
        "fetch_method": "getPetList_server_action",
        # Posting and sale dates, when Feedle sends them, give Korea a
        # history the way first_listed does for MorphMarket.
        "created_at": pet.get("created_at") or pet.get("createdAt") or pet.get("created_at_cursor"),
        "updated_at": pet.get("updated_at") or pet.get("updatedAt"),
        "sold_at": pet.get("sold_at") or pet.get("soldAt"),
    }
    rows.append(
        (
            {
                "platform": "feedle_air",
                "external_id": external_id,
                "title": title,
                "description": None,
                "price": air_usd,
                "price_usd_equivalent": air_usd,
                "currency": "USD",
                "seller_name": seller,
                "seller_location": "Korea",
                "url": url,
                "traits_raw": traits_raw,
                "species": CRESTED_SPECIES,
                "last_seen_at": observed,
                "payload": air_payload,
            },
            image,
        )
    )

    kr_usd = krw_to_usd(krw, kr_rate)
    kr_payload = {
        **air_payload,
        "shop": "feedle_kr",
        "usd_rate_used": kr_rate,
        "usd_rate_source": kr_rate_source,
        "note": (
            "www.feedle.me currently redirects to air.feedle.me. "
            "This row is the native KRW ask from the same public catalog."
        ),
    }
    rows.append(
        (
            {
                "platform": "feedle_kr",
                "external_id": external_id,
                "title": title,
                "description": None,
                "price": krw,
                "price_usd_equivalent": kr_usd,
                "currency": "KRW",
                "seller_name": seller,
                "seller_location": "Korea",
                "url": url,
                "traits_raw": traits_raw,
                "species": CRESTED_SPECIES,
                "last_seen_at": observed,
                "payload": kr_payload,
            },
            image,
        )
    )
    return rows


def scrape_feedle(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    try:
        return _scrape_feedle(limit_pages)
    finally:
        feedle_decodo_done()


def _scrape_feedle(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    mode = feedle_fetch_mode()
    log(f"GET https://air.feedle.me/ (SSR bootstrap, via {mode})")
    html = feedle_get(FEEDLE_ORIGIN + "/")
    action_id = discover_feedle_action_id(html)
    air_rate = discover_feedle_rate(html)
    crested_code = discover_feedle_crested_code(html)
    market_rate = frankfurter_usd_krw()
    kr_rate = market_rate or air_rate
    kr_rate_source = "frankfurter" if market_rate else "feedle_ssr"
    log(
        f"feedle action={action_id[:12]}... air_rate={air_rate} "
        f"kr_rate={kr_rate} ({kr_rate_source}) crested_code={crested_code}"
    )
    if air_rate is None:
        log(
            "WARN no Feedle SSR FX rate; feedle_air USD asks will be null "
            "rather than treating KRW as USD"
        )

    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    seen_ids: set[str] = set()
    for sold_flag in (None, True):
        # First pass is the default catalog (for sale). The second asks for
        # sold listings, which gives Korea real sale prices; if Feedle
        # ignores the flag, already-seen ids stop it after one page.
        got = _feedle_pages(
            action_id,
            crested_code,
            sold_flag,
            limit_pages,
            seen_ids,
            collected,
            air_rate=air_rate,
            kr_rate=kr_rate,
            kr_rate_source=kr_rate_source,
        )
        log(f"feedle pass sold={sold_flag}: {got} new pets")
    log(
        f"feedle done: unique pets={len(seen_ids)} "
        f"rows={len(collected)} (air+kr)"
    )
    return collected


# Feedle renamed fields on its Sep 2026 redeploy. Try every name seen so
# far for the paging cursor, newest first.
FEEDLE_CURSOR_KEYS = (
    "listed_at_on_home_page_cursor",  # since the Sep 2026 redeploy
    "listedAtOnHomePageCursor",
    "created_at_cursor",
    "createdAtCursor",
    "cursor",
)
# Request field names ending in "Cursor" found in Feedle's JS, filled in by
# discover_feedle_action_id. The cursor is sent under each of them.
FEEDLE_CURSOR_PARAMS: list[str] = []

# Set when a Feedle walk ends well short of the catalog count, so the run
# is recorded as partial instead of success.
FEEDLE_SHORTFALL: list[str] = []

# One broken catalog must not discard the other sources. collect() records
# the failures here and keeps going. main() still upserts whatever arrived.
SOURCE_ERRORS: list[str] = []
SOURCE_GROUP = {
    "feedle": "cross_platform_feedle",
    "tikis": "cross_platform_shops",
    "altitude": "cross_platform_shops",
    "kr_shops": "cross_platform_kr_shops",
    "terraristik": "cross_platform_terraristik",
    "repsuki": "cross_platform_repsuki",
}


def _cursor_text(value: Any) -> Optional[str]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (str, int, float)):
        return str(value)
    # Composite cursors (a timestamp plus an id) come back as objects.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def feedle_next_cursor(last: dict[str, Any], result: dict[str, Any]) -> Optional[str]:
    for key in ("nextCursor", "next_cursor", "cursor"):
        text = _cursor_text(result.get(key))
        if text:
            return text
    for key in FEEDLE_CURSOR_KEYS:
        text = _cursor_text(last.get(key))
        if text:
            return text
    return None


def _feedle_pages(
    action_id: str,
    crested_code: str,
    sold_flag: Optional[bool],
    limit_pages: int,
    seen_ids: set[str],
    collected: list[tuple[dict[str, Any], Optional[str]]],
    *,
    air_rate: Optional[float],
    kr_rate: Optional[float],
    kr_rate_source: str,
) -> int:
    added = 0
    cursor: Optional[str] = None
    use_pages = False
    for page in range(1, limit_pages + 1):
        payload: dict[str, Any] = {
            "sort": None,
            "sold": sold_flag,
            "species": crested_code,
            "sex": None,
            "size": [],
            "minPrice": None,
            "maxPrice": None,
            "traitList": [],
            "lineage": None,
        }
        if cursor:
            # Send the cursor under the old and new names; the server reads
            # the one it knows.
            payload["createdAtCursor"] = cursor
            payload["listedAtOnHomePageCursor"] = cursor
            for name in FEEDLE_CURSOR_PARAMS:
                payload[name] = cursor
        if use_pages:
            payload["page"] = page
        log(f"POST getPetList page={page} cursor={cursor or 'start'}")
        try:
            result = feedle_get_pet_list(action_id, payload)
        except Exception as exc:  # noqa: BLE001
            log(f"ERROR getPetList page {page}: {exc}")
            # Keep it on the scrape_runs row: the job log is not always
            # reachable, and a walk that stops here stores nothing.
            FEEDLE_SHORTFALL.append(
                f"getPetList page {page} (sold={sold_flag}, action={action_id[:12]}): {str(exc)[:200]}"
            )
            break
        pets = result.get("data") or []
        count = result.get("count")
        log(f"  n={len(pets)} count={count}")
        if not pets:
            break
        new_on_page = 0
        for pet in pets:
            if not isinstance(pet, dict):
                continue
            pid = str(pet.get("id") or "")
            if not pid or pid in seen_ids:
                continue
            seen_ids.add(pid)
            new_on_page += 1
            added += 1
            collected.extend(
                build_feedle_rows(
                    pet,
                    air_rate=air_rate,
                    kr_rate=kr_rate,
                    kr_rate_source=kr_rate_source,
                )
            )
        last = pets[-1] if isinstance(pets[-1], dict) else {}
        if page == 1:
            log(f"feedle pet fields: {sorted(last.keys())}")
            log(f"feedle response fields: {sorted(result.keys())}")
            for key in FEEDLE_CURSOR_KEYS:
                if key in last:
                    log(f"feedle {key} = {str(last.get(key))[:120]!r}")
        next_cursor = feedle_next_cursor(last, result)
        if not next_cursor and new_on_page and len(seen_ids) < (count or 0):
            # No cursor at all: try numbered pages. A page that repeats the
            # last one adds nothing and ends the walk below.
            use_pages = True
            cursor = None
            time.sleep(page_sleep())
            continue
        if not next_cursor or next_cursor == cursor or new_on_page == 0:
            if sold_flag is None and len(seen_ids) < 0.5 * (count or 0):
                FEEDLE_SHORTFALL.append(f"read {len(seen_ids)} of {count} Feedle listings")
            if len(seen_ids) < (count or 0):
                log(
                    f"WARN feedle stopped at {len(seen_ids)} of {count}: no usable "
                    "cursor in the last pet or the response"
                )
            break
        cursor = str(next_cursor)
        time.sleep(page_sleep())
    return added


# ---------------------------------------------------------------------------
# Korean breeder shops (Cafe24)
# ---------------------------------------------------------------------------

# (slug, shop name, list URL with {page}). Category pages where the shop
# has a crested gecko category; otherwise the shop's product search.
KR_SHOPS: tuple[tuple[str, str, str], ...] = (
    ("geckovillage", "Gecko Village", "https://geckovillage.co.kr/product/list.html?cate_no=76&page={page}"),
    ("newrun", "New Run Reptile", "https://newrunreptile.co.kr/product/list.html?cate_no=197&page={page}"),
    ("thezoo", "The Zoo", "https://xn--9m1b023b.com/product/list.html?cate_no=90&page={page}"),
    ("jbr", "Jungbreu Insect Harmony", "https://xn--699at5i1sh8pu9yi.com/product/list.html?cate_no=162&page={page}"),
    ("crepax", "Crepax", "https://katc2022.cafe24.com/product/list.html?cate_no=42&page={page}"),
    ("themonster", "The Monster", "https://themonster.co.kr/product/list.html?cate_no=109&page={page}"),
)
KR_SHOP_MAX_PAGES = 20

# Korean shops on imweb, not Cafe24: (slug, shop name, product list URL).
KR_IMWEB_SHOPS: tuple[tuple[str, str, str], ...] = (
    ("hellogecko", "Hello Gecko", "https://hellogcekogood.com/"),
)


def scrape_kr_shops(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    observed = now_iso()
    for slug, shop, template in KR_SHOPS:
        seen: set[str] = set()
        kept = skipped = 0
        for page in range(1, min(limit_pages, KR_SHOP_MAX_PAGES) + 1):
            url = template.format(page=page)
            log(f"GET {url}")
            try:
                html = polite_get(url).text
            except Exception as exc:  # noqa: BLE001
                log(f"WARN {shop} page {page}: {exc}")
                break
            items = [i for i in parse_cafe24_list(html, url) if i["product_no"] not in seen]
            if not items:
                break
            for item in items:
                seen.add(item["product_no"])
                flags = kr_listing_flags(item["name"])
                if not flags["is_animal"] or not item["price_krw"]:
                    skipped += 1
                    continue
                kept += 1
                collected.append(
                    (
                        {
                            "platform": "kr_shops",
                            "external_id": f"{slug}:{item['product_no']}",
                            "title": item["name"],
                            "description": None,
                            "price": item["price_krw"],
                            "price_usd_equivalent": None,
                            "currency": "KRW",
                            "seller_name": shop,
                            "seller_location": "Korea",
                            "url": item["url"],
                            "traits_raw": item["name"],
                            "species": CRESTED_SPECIES,
                            "last_seen_at": observed,
                            "payload": {
                                "shop": slug,
                                "sold": item["sold_out"],
                                "sex": flags["sex"],
                                "is_group_lot": flags["is_group_lot"],
                                "exclude_from_combo_arb": flags["is_group_lot"],
                                "fetch_method": "cafe24_list",
                            },
                        },
                        None,
                    )
                )
            time.sleep(page_sleep())
        log(f"{shop}: kept {kept}, skipped {skipped} (supplies or unpriced)")
    for slug, shop, url in KR_IMWEB_SHOPS:
        log(f"GET {url}")
        try:
            items = parse_imweb_list(polite_get(url).text, url)
        except Exception as exc:  # noqa: BLE001
            log(f"WARN {shop}: {exc}")
            continue
        kept = 0
        for item in items:
            flags = kr_listing_flags(item["name"])
            if not flags["is_animal"]:
                continue
            kept += 1
            collected.append(
                (
                    {
                        "platform": "kr_shops",
                        "external_id": f"{slug}:{item['product_no']}",
                        "title": item["name"],
                        "description": None,
                        "price": item["price_krw"],
                        "price_usd_equivalent": None,
                        "currency": "KRW",
                        "seller_name": shop,
                        "seller_location": "Korea",
                        "url": item["url"],
                        "traits_raw": item["name"],
                        "species": CRESTED_SPECIES,
                        "last_seen_at": observed,
                        "payload": {
                            "shop": slug,
                            "sold": item["sold_out"],
                            "sex": flags["sex"],
                            "is_group_lot": flags["is_group_lot"],
                            "exclude_from_combo_arb": flags["is_group_lot"],
                            "fetch_method": "imweb_list",
                        },
                    },
                    None,
                )
            )
        log(f"{shop}: kept {kept}")
    return collected


# ---------------------------------------------------------------------------
# Repsuki (Japan)
# ---------------------------------------------------------------------------

REPSUKI_LIST = "https://repsuki.com/category/gecko/crested-gecko"


def scrape_repsuki(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    """Every crested gecko Repsuki lists, across its Japanese shops."""
    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    seen: set[str] = set()
    observed = now_iso()
    skipped = 0
    for page in range(1, min(limit_pages, 40) + 1):
        url = REPSUKI_LIST if page == 1 else f"{REPSUKI_LIST}?page={page}"
        log(f"GET {url}")
        try:
            items = parse_repsuki_list(polite_get(url).text)
        except Exception as exc:  # noqa: BLE001
            log(f"WARN repsuki page {page}: {exc}")
            break
        new = [i for i in items if i["id"] not in seen]
        if not new:
            break
        for item in new:
            seen.add(item["id"])
            text = f"{item['species']} {item['name']}"
            if not JP_CRESTED_RE.search(text) or not item["price_jpy"]:
                skipped += 1
                continue
            flags = jp_listing_flags(text)
            collected.append(
                (
                    {
                        "platform": "repsuki",
                        "external_id": item["id"],
                        "title": item["name"],
                        "description": None,
                        "price": item["price_jpy"],
                        "price_usd_equivalent": None,
                        "currency": "JPY",
                        "seller_name": item["shop"],
                        "seller_location": "Japan",
                        "url": item["url"],
                        "traits_raw": item["name"],
                        "species": CRESTED_SPECIES,
                        "last_seen_at": observed,
                        "payload": {
                            "shop": item["shop"],
                            "sold": item["sold"],
                            "sex": flags["sex"],
                            "is_group_lot": flags["is_group_lot"],
                            "exclude_from_combo_arb": flags["is_group_lot"],
                            "fetch_method": "repsuki_list",
                        },
                    },
                    None,
                )
            )
        time.sleep(page_sleep())
    log(f"repsuki: kept {len(collected)} of {len(seen)} listings, skipped {skipped}")
    return collected


# ---------------------------------------------------------------------------
# terraristik.com (Europe)
# ---------------------------------------------------------------------------

TERRA_SEARCH = "https://www.terraristik.com/tb/buy-and-sell/all-herp-ads/01/"
TERRA_TERMS = ("Correlophus ciliatus", "crested gecko", "Kronengecko")
TERRA_MAX_ADS = int(os.environ.get("TERRA_MAX_ADS", "300"))
TERRA_AD_SLEEP_S = max(1.0, float(os.environ.get("TERRA_AD_SLEEP_S", "1.5")))


def scrape_terraristik(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    ads: dict[str, str] = {}
    for term in TERRA_TERMS:
        for page in range(min(limit_pages, 15)):
            params = {"ftsearch": term}
            if page:
                params["split"] = str(page * 10)
            log(f"GET terraristik search '{term}' split={page * 10}")
            try:
                html = polite_get(TERRA_SEARCH, params=params).text
            except Exception as exc:  # noqa: BLE001
                log(f"WARN terraristik search: {exc}")
                break
            found = [a for a in parse_terraristik_search(html) if a[0] not in ads]
            if not found:
                break
            ads.update(found)
            time.sleep(page_sleep())
    log(f"terraristik: {len(ads)} ads found, reading up to {TERRA_MAX_ADS}")
    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    observed = now_iso()
    skipped = {"not_crested": 0, "wanted": 0, "error": 0}
    for ad_id, url in list(ads.items())[:TERRA_MAX_ADS]:
        try:
            ad = parse_terraristik_ad(polite_get(url).text)
        except Exception as exc:  # noqa: BLE001
            log(f"WARN terraristik ad {ad_id}: {exc}")
            skipped["error"] += 1
            continue
        finally:
            time.sleep(TERRA_AD_SLEEP_S)
        if not ad["is_crested"]:
            skipped["not_crested"] += 1
            continue
        if ad["wanted"]:
            skipped["wanted"] += 1
            continue
        # One clear price per ad is comparable; ads listing several animals
        # at several prices keep their prices in the payload only.
        exclude = ad["multi_price"] or ad["mixed_species"] or is_group_lot_text(ad["title"])
        collected.append(
            (
                {
                    "platform": "terraristik",
                    "external_id": ad_id,
                    "title": ad["title"],
                    "description": ad["text"][:2000],
                    "price": ad["price_eur"],
                    "price_usd_equivalent": None,
                    "currency": "EUR",
                    "seller_name": None,
                    "seller_location": ad["place"],
                    "url": url,
                    "traits_raw": ad["title"],
                    "species": CRESTED_SPECIES,
                    "last_seen_at": observed,
                    "payload": {
                        "posted": ad["posted"],
                        "prices": ad["prices"],
                        "multi_price": ad["multi_price"],
                        "mixed_species": ad["mixed_species"],
                        "is_group_lot": exclude,
                        "exclude_from_combo_arb": exclude,
                        "sold": False,
                        "fetch_method": "terraristik_ad_page",
                    },
                },
                None,
            )
        )
    log(f"terraristik: kept {len(collected)}, skipped {skipped}")
    return collected


# ---------------------------------------------------------------------------
# Exchange rates and daily price snapshots
# ---------------------------------------------------------------------------

FX_CURRENCIES = ("KRW", "EUR", "GBP", "CAD", "JPY")


def update_fx_rates(supabase) -> dict[str, float]:
    """Store units-per-USD for each tracked currency. The site converts with these."""
    try:
        resp = polite_get(
            FRANKFURTER,
            params={"from": "USD", "to": ",".join(FX_CURRENCIES)},
        )
        rates = parse_frankfurter(resp.json(), FX_CURRENCIES)
    except Exception as exc:  # noqa: BLE001
        log(f"WARN exchange rates: {exc}")
        return {}
    if rates and supabase is not None:
        rows = [
            {"currency": cur, "per_usd": rate, "as_of": now_iso(), "source": "frankfurter"}
            for cur, rate in rates.items()
        ]
        try:
            supabase.table("fx_rates").upsert(rows, on_conflict="currency").execute()
            log(f"exchange rates stored: {rates}")
        except Exception as exc:  # noqa: BLE001
            log(f"WARN exchange rate write: {exc}")
    return rates


def record_observations(supabase, pairs: list[tuple[dict[str, Any], Optional[str]]]) -> None:
    """One row per listing per day, so every market gets a price history."""
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    rows = []
    for row, _image in pairs:
        if row.get("platform") == "feedle_air":
            continue  # same animals as feedle_kr, kept once in native KRW
        payload = row.get("payload") or {}
        rows.append(
            {
                "platform": row["platform"],
                "external_id": str(row["external_id"]),
                "observed_on": today,
                "price": row.get("price"),
                "currency": row.get("currency"),
                "sold": bool(payload.get("sold")),
            }
        )
    for i in range(0, len(rows), 500):
        try:
            supabase.table("cross_platform_observations").upsert(
                rows[i : i + 500], on_conflict="platform,external_id,observed_on"
            ).execute()
        except Exception as exc:  # noqa: BLE001
            log(f"WARN observations write: {exc}")


# ---------------------------------------------------------------------------
# TikisGeckos (Shopify)
# ---------------------------------------------------------------------------


def scrape_tikis(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    for page in range(1, limit_pages + 1):
        url = TIKIS_PRODUCTS
        log(f"GET {url} page={page}")
        resp = polite_get(url, params={"limit": 250, "page": page})
        products = (resp.json() or {}).get("products") or []
        log(f"  n={len(products)}")
        if not products:
            break
        for product in products:
            if not isinstance(product, dict):
                continue
            title = str(product.get("title") or "")
            ptype = str(product.get("product_type") or "")
            tags = product.get("tags") if isinstance(product.get("tags"), list) else []
            body = str(product.get("body_html") or "")
            # Species and merch from title/type/tags only. Product body often
            # mentions shipping, diet, or the shop name and would false-flag.
            head_parts = [title, ptype, " ".join(str(t) for t in tags)]
            if OTHER_SPECIES_RE.search(f"{title} {ptype}"):
                continue
            if is_merch_text(*head_parts):
                continue
            if not is_crested_text(*head_parts):
                continue
            external_id = str(product.get("id") or "")
            if not external_id:
                continue
            handle = str(product.get("handle") or "")
            listing_url = f"https://tikisgeckos.com/products/{handle}" if handle else None
            price = shopify_price_usd(product)
            available = shopify_available(product)
            group_lot = is_group_lot_text(title, ptype, " ".join(str(t) for t in tags))
            skip_combo = exclude_from_combo_arb(title, ptype, " ".join(str(t) for t in tags))
            images = product.get("images") or []
            image = None
            if images and isinstance(images[0], dict):
                src = images[0].get("src")
                if isinstance(src, str) and src.startswith("http"):
                    image = src
            traits_raw = traits_csv([title, tags])
            payload = {
                "sex": None,
                "size": None,
                "lineage": None,
                "sold": not available,
                "qty": 1 if available else 0,
                "images": [image] if image else [],
                "source_url": listing_url,
                "shop": "tikis_geckos",
                "is_group_lot": group_lot,
                "exclude_from_combo_arb": skip_combo,
                "product_type": ptype,
                "tags": tags,
                "vendor": product.get("vendor"),
                "handle": handle,
                # Catalog browsing is documented for agents, but this is not
                # a license to reuse product photography as ML ground truth.
                "catalog_access": "agent_read_only",
                "training_rights": "permission_required",
                "training_eligible": False,
            }
            collected.append(
                (
                    {
                        "platform": "tikis_geckos",
                        "external_id": external_id,
                        "title": title,
                        "description": re.sub(r"<[^>]+>", " ", body)[:2000] or None,
                        "price": price,
                        "price_usd_equivalent": price,
                        "currency": "USD",
                        "seller_name": "TikisGeckos",
                        "seller_location": "Florida US",
                        "url": listing_url,
                        "traits_raw": traits_raw,
                        "species": CRESTED_SPECIES,
                        "last_seen_at": now_iso(),
                        "payload": payload,
                    },
                    image,
                )
            )
        if len(products) < 250:
            break
        time.sleep(page_sleep())
    log(f"tikis done: crested rows={len(collected)}")
    return collected


# ---------------------------------------------------------------------------
# Altitude Exotics
# ---------------------------------------------------------------------------


def scrape_altitude(limit_pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    del limit_pages  # The catalog is embedded in one /geckos document.
    log(f"GET {ALTITUDE_SHOP}")
    items = altitude_catalog_items(polite_get(ALTITUDE_SHOP).text)
    log(f"  n={len(items)}")
    collected: list[tuple[dict[str, Any], Optional[str]]] = []
    skipped_non_crested = 0
    seen_at = now_iso()
    for item in items:
        if not altitude_catalog_item_is_crested(item):
            skipped_non_crested += 1
            continue
        built = altitude_listing_from_item(item)
        if built is None:
            continue
        row, image = built
        row["last_seen_at"] = seen_at
        collected.append((row, image))
    log(
        f"altitude done: crested rows={len(collected)} "
        f"skipped non-crested={skipped_non_crested}"
    )
    return collected


# ---------------------------------------------------------------------------
# Upsert
# ---------------------------------------------------------------------------


def existing_first_seen(
    supabase,
    platform: str,
    external_ids: list[str],
) -> dict[str, str]:
    found: dict[str, str] = {}
    for i in range(0, len(external_ids), 200):
        chunk = external_ids[i : i + 200]
        result = (
            supabase.table("cross_platform_listings")
            .select("external_id, first_seen_at")
            .eq("platform", platform)
            .in_("external_id", chunk)
            .execute()
        )
        for row in result.data or []:
            if row.get("external_id") and row.get("first_seen_at"):
                found[str(row["external_id"])] = str(row["first_seen_at"])
    return found


def upsert_rows(
    supabase,
    pairs: list[tuple[dict[str, Any], Optional[str]]],
) -> tuple[int, int]:
    """Upsert listings then first-image URLs. Returns (succeeded, failed)."""
    succeeded = 0
    failed = 0
    by_platform: dict[str, list[tuple[dict[str, Any], Optional[str]]]] = {}
    for row, image in pairs:
        by_platform.setdefault(str(row["platform"]), []).append((row, image))

    for platform, group in by_platform.items():
        ids = [str(row["external_id"]) for row, _ in group]
        first_seen = existing_first_seen(supabase, platform, ids)
        observed = now_iso()
        for i in range(0, len(group), UPSERT_BATCH):
            batch = group[i : i + UPSERT_BATCH]
            payload_rows = []
            for row, _image in batch:
                ext = str(row["external_id"])
                payload_rows.append(
                    {
                        **row,
                        "first_seen_at": first_seen.get(ext, observed),
                    }
                )
            try:
                result = (
                    supabase.table("cross_platform_listings")
                    .upsert(payload_rows, on_conflict="platform,external_id")
                    .execute()
                )
                written = result.data or []
                succeeded += len(written) if written else len(payload_rows)
            except Exception as exc:  # noqa: BLE001
                log(f"ERROR upsert {platform} batch {i}: {exc}")
                failed += len(payload_rows)
                continue

            # Map external_id -> uuid for image rows.
            returned = {
                str(r["external_id"]): r["id"]
                for r in (result.data or [])
                if r.get("external_id") and r.get("id")
            }
            if len(returned) < len(payload_rows):
                lookup = (
                    supabase.table("cross_platform_listings")
                    .select("id, external_id")
                    .eq("platform", platform)
                    .in_("external_id", [r["external_id"] for r in payload_rows])
                    .execute()
                )
                for rec in lookup.data or []:
                    returned[str(rec["external_id"])] = rec["id"]

            images = []
            for row, image in batch:
                parent = returned.get(str(row["external_id"]))
                if not parent or not image:
                    continue
                images.append(
                    {
                        "cross_platform_listing_id": parent,
                        "image_url": image,
                        "storage_bucket": "listing-images",
                        "uploaded_at": observed,
                    }
                )
            for j in range(0, len(images), IMAGE_BATCH):
                try:
                    supabase.table("cross_platform_listing_images").upsert(
                        images[j : j + IMAGE_BATCH],
                        on_conflict="cross_platform_listing_id,image_url",
                    ).execute()
                except Exception as exc:  # noqa: BLE001
                    log(f"WARN image upsert {platform}: {exc}")
    return succeeded, failed


def print_dry_run(pairs: list[tuple[dict[str, Any], Optional[str]]]) -> None:
    by_platform: dict[str, list[dict[str, Any]]] = {}
    for row, _image in pairs:
        by_platform.setdefault(str(row["platform"]), []).append(row)
    print("\n=== dry-run counts ===")
    for platform, rows in sorted(by_platform.items()):
        priced = sum(1 for r in rows if r.get("price"))
        group = sum(
            1
            for r in rows
            if isinstance(r.get("payload"), dict) and r["payload"].get("is_group_lot")
        )
        crested = sum(1 for r in rows if r.get("species") == "crested")
        print(
            f"  {platform:20} n={len(rows):5} crested={crested:5} "
            f"priced={priced:5} group_lot={group:4}"
        )
    print("\n=== sample rows ===")
    for platform, rows in sorted(by_platform.items()):
        print(f"\n-- {platform} --")
        for row in rows[:3]:
            sample = {
                "external_id": row.get("external_id"),
                "title": row.get("title"),
                "price": row.get("price"),
                "currency": row.get("currency"),
                "price_usd_equivalent": row.get("price_usd_equivalent"),
                "url": row.get("url"),
                "traits_raw": row.get("traits_raw"),
                "species": row.get("species"),
                "is_group_lot": (row.get("payload") or {}).get("is_group_lot"),
                "usd_rate_used": (row.get("payload") or {}).get("usd_rate_used"),
            }
            print(json.dumps(sample, ensure_ascii=True, default=str))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

SOURCES = ("all", "feedle_air", "feedle_kr", "tikis", "altitude", "kr_shops", "terraristik", "repsuki")


def apply_cli_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        choices=SOURCES,
        default="all",
        help="Which public catalog to walk",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and print counts; do not write to Supabase",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Override MAX_PAGES for this run",
    )
    args = parser.parse_args(argv)
    if args.max_pages is not None:
        os.environ["MAX_PAGES"] = str(max(1, args.max_pages))
    return args


def source_shortfall(scrape_type: str) -> Optional[str]:
    """Errors and Feedle gaps that belong on this scrape_runs row."""
    parts: list[str] = []
    if scrape_type == "cross_platform_feedle" and FEEDLE_SHORTFALL:
        parts.extend(FEEDLE_SHORTFALL)
    for err in SOURCE_ERRORS:
        name = err.split(":", 1)[0]
        if SOURCE_GROUP.get(name) == scrape_type:
            parts.append(err)
    if not parts:
        return None
    return "; ".join(parts)[:500]


# Feedle is off (owner decision, 21 Dec 2026). Since 15 Dec it has refused
# automated requests from our runners, and the owner chose to skip it rather
# than fetch around that block through a scraping proxy. The scraper code stays so it can be
# switched back on if Feedle offers a sanctioned feed.
FEEDLE_SKIPPED = True


def collect(source: str, pages: int) -> list[tuple[dict[str, Any], Optional[str]]]:
    """Walk each requested catalog. A failure in one does not skip the rest."""
    SOURCE_ERRORS.clear()
    wanted = {
        "feedle": source in ("all", "feedle_air", "feedle_kr"),
        "tikis": source in ("all", "tikis"),
        "altitude": source in ("all", "altitude"),
        "kr_shops": source in ("all", "kr_shops"),
        "terraristik": source in ("all", "terraristik"),
        "repsuki": source in ("all", "repsuki"),
    }
    scrapers = {
        "feedle": scrape_feedle,
        "tikis": scrape_tikis,
        "altitude": scrape_altitude,
        "kr_shops": scrape_kr_shops,
        "terraristik": scrape_terraristik,
        "repsuki": scrape_repsuki,
    }
    pairs: list[tuple[dict[str, Any], Optional[str]]] = []
    for name in ("feedle", "tikis", "altitude", "kr_shops", "terraristik", "repsuki"):
        if not wanted[name]:
            continue
        if name == "feedle" and FEEDLE_SKIPPED:
            log("feedle: skipped (turned off 21 Dec 2026, see DECISIONS.md)")
            continue
        try:
            rows = scrapers[name](pages)
        except Exception as exc:  # noqa: BLE001
            log(f"ERROR {name}: {exc}")
            traceback.print_exc()
            SOURCE_ERRORS.append(f"{name}: {exc}")
            continue
        if name == "feedle" and source == "feedle_air":
            rows = [p for p in rows if p[0]["platform"] == "feedle_air"]
        elif name == "feedle" and source == "feedle_kr":
            rows = [p for p in rows if p[0]["platform"] == "feedle_kr"]
        pairs.extend(rows)
    return pairs


def run_group(
    supabase,
    scrape_type: str,
    pairs: list[tuple[dict[str, Any], Optional[str]]],
    dry_run: bool,
    shortfall: Optional[str] = None,
) -> tuple[int, int, int]:
    attempted = len(pairs)
    if dry_run:
        return attempted, 0, 0
    run_id = start_scrape_run(supabase, scrape_type)
    try:
        succeeded, failed = upsert_rows(supabase, pairs)
        status = "success"
        if (failed and succeeded) or shortfall:
            status = "partial"
        elif failed and not succeeded:
            status = "failed"
        finalise_scrape_run(
            supabase,
            run_id,
            status=status,
            attempted=attempted,
            succeeded=succeeded,
            failed=failed,
            error_message=shortfall,
        )
        return attempted, succeeded, failed
    except Exception as exc:
        finalise_scrape_run(
            supabase,
            run_id,
            status="failed",
            attempted=attempted,
            succeeded=0,
            failed=attempted,
            error_message=str(exc)[:500],
        )
        raise


def main() -> int:
    args = apply_cli_args()
    pages = max_pages()
    log(
        f"cross-platform ingest source={args.source} dry_run={args.dry_run} "
        f"max_pages={pages} ua={USER_AGENT}"
    )
    try:
        pairs = collect(args.source, pages)
    except Exception:
        log("ERROR while fetching public catalogs")
        traceback.print_exc()
        return 1

    print_dry_run(pairs)

    if args.dry_run:
        log("dry-run: no writes")
        if SOURCE_ERRORS:
            log("source errors: " + "; ".join(SOURCE_ERRORS))
            return 1
        return 0 if pairs else 2

    from lib.after_scrape import request_after_scrape
    from lib.supabase_client import get_supabase

    supabase = get_supabase()
    update_fx_rates(supabase)
    groups = (
        ("cross_platform_feedle", ("feedle_air", "feedle_kr"), args.source in ("all", "feedle_air", "feedle_kr")),
        ("cross_platform_shops", ("tikis_geckos", "altitude_exotics"), args.source in ("all", "tikis", "altitude")),
        ("cross_platform_kr_shops", ("kr_shops",), args.source in ("all", "kr_shops")),
        ("cross_platform_terraristik", ("terraristik",), args.source in ("all", "terraristik")),
        ("cross_platform_repsuki", ("repsuki",), args.source in ("all", "repsuki")),
    )
    exit_code = 0
    wrote = 0
    for scrape_type, platforms, wanted in groups:
        if not wanted:
            continue
        if scrape_type == "cross_platform_feedle" and FEEDLE_SKIPPED:
            # Turned off on purpose: no run row, and not a failed run.
            continue
        group = [p for p in pairs if p[0]["platform"] in platforms]
        if not group:
            # A source that returns nothing is broken, not quiet. Record it
            # so the Data status page shows it instead of going silent.
            record_empty_run(supabase, scrape_type, source_shortfall(scrape_type))
            exit_code = 1
            continue
        try:
            shortfall = source_shortfall(scrape_type)
            _attempted, succeeded, _failed = run_group(
                supabase, scrape_type, group, False, shortfall
            )
            wrote += succeeded
            record_observations(supabase, group)
        except Exception:
            traceback.print_exc()
            exit_code = 1
    if SOURCE_ERRORS:
        log("source errors: " + "; ".join(SOURCE_ERRORS))
        exit_code = 1
    if wrote:
        # Korea, Japan and Europe feed the Market page's Live tape and the
        # morning brief, so ask for the market refresh right away instead
        # of waiting for the hourly one.
        request_after_scrape(supabase, f"cross_platform:{args.source}"[:80])
    return exit_code


def record_empty_run(
    supabase,
    scrape_type: str,
    error_message: Optional[str] = None,
) -> None:
    run_id = start_scrape_run(supabase, scrape_type)
    finalise_scrape_run(
        supabase,
        run_id,
        status="failed",
        attempted=0,
        succeeded=0,
        failed=0,
        error_message=error_message or "source returned no listings; see the job log",
    )


if __name__ == "__main__":
    sys.exit(main())
