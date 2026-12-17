"""Native Grok card payloads.

Shapes copied from a real persisted card in Grok Bot's client cache
(message.cards.items[].card), so the original renderer accepts them without
any local styling. The whitelist and the `content.startsWith("- ", start)`
rule come from the renderer itself.
"""
from __future__ import annotations

import datetime
import secrets
import time
from typing import Any
from zoneinfo import ZoneInfo


CARD_KINDS = frozenset({
    "shopping", "weather", "flights", "flight_detail", "dining", "x", "hotels",
    "hotel_detail", "car_rental_rates", "car_rental_rate_detail", "car_rental_locations",
    "car_rental_location", "reservation", "reservation_brief", "event_ticket",
    "event_listings", "portfolio", "finance", "finance_spending", "finance_balances",
    "finance_tabs", "places",
})


def wrap(content: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
    body = content.rstrip() + "\n- "
    start = body.rindex("- ")
    return {"content": body, "cards": {"start": start, "items": [{"card": card} for card in cards]}}


def raw(card: dict[str, Any], summary: str) -> dict[str, Any]:
    if card.get("kind") not in CARD_KINDS:
        raise ValueError(f"Unsupported card kind: {card.get('kind')}")
    return wrap(summary, [card])


def _airport(code: str, name: str, city: str, timezone: str = "Asia/Shanghai") -> dict[str, Any]:
    return {"iata": code, "kind": "airport", "name": name, "cityName": city, "timeZone": timezone}


LOGO_BASE = "/api/airline-logo"


def _logo_url(code: str) -> str:
    """本地生成的航司标识（外网 kiwi 图在我们环境里返回 303 空体）。"""
    clean = "".join(ch for ch in (code or "").upper() if ch.isalnum())[:2]
    return f"{LOGO_BASE}/{clean}.svg" if clean else ""


def _journey(leg: dict[str, Any]) -> dict[str, Any]:
    origin = _airport(leg["from_code"], leg["from_airport"], leg["from_city"])
    destination = _airport(leg["to_code"], leg["to_airport"], leg["to_city"])
    airline_code = (leg.get("airline_code") or "").strip().upper()
    logo_url = leg.get("airline_logo") or _logo_url(airline_code)
    segment = {
        "marketing": {"iata": airline_code, "name": leg["airline"],
                      **({"logoUrl": logo_url} if logo_url else {})},
        "flightNumber": leg["flight_number"],
        "origin": origin,
        "destination": destination,
        "departLocal": leg["depart"],
        "arriveLocal": leg["arrive"],
        "durationMin": leg["duration_min"],
        "aircraft": leg.get("aircraft") or "",
        "cabin": "economy",
    }
    return {
        "origin": origin,
        "destination": destination,
        "departLocal": leg["depart"],
        "arriveLocal": leg["arrive"],
        "durationMin": leg["duration_min"],
        "segments": [segment],
        "layovers": [],
        "stops": 0,
    }


def weather(*, summary: str, location: str, query: str = "", timezone: str = "Asia/Shanghai",
            date_day: str, condition: str, temperature_c: float, apparent_c: float | None = None,
            humidity: float | None = None, uv_index: int | None = None, wind_kph: float | None = None,
            days: list[dict[str, Any]], hours: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    zone = ZoneInfo(timezone)
    now_ms = int(time.time() * 1000)

    def midnight(day: str) -> int:
        d = datetime.date.fromisoformat(day)
        return int(datetime.datetime(d.year, d.month, d.day, tzinfo=zone).timestamp() * 1000)

    current = {"conditionCode": condition, "daylight": True, "temperatureC": round(temperature_c, 1)}
    if apparent_c is not None:
        current["apparentC"] = round(apparent_c, 1)
    if humidity is not None:
        current["humidity"] = humidity
    if uv_index is not None:
        current["uvIndex"] = uv_index
    if wind_kph is not None:
        current["windKph"] = wind_kph
    built_days = []
    for day in days[:7]:
        item = {
            "startMs": midnight(day["date"]),
            "conditionCode": day["condition"],
            "maxC": round(day["max_c"], 1),
            "minC": round(day["min_c"], 1),
            "precipChance": day.get("precip_chance", 0),
            "precipType": day.get("precip_type", "clear"),
            "precipMm": day.get("precip_mm", 0),
            "snowMm": day.get("snow_mm", 0),
        }
        if day.get("sunrise_ms") is not None:
            item["sunriseMs"] = day["sunrise_ms"]
        if day.get("sunset_ms") is not None:
            item["sunsetMs"] = day["sunset_ms"]
        built_days.append(item)
    payload = {
        "locationLabel": location,
        "locationQuery": query or location,
        "timeZone": timezone,
        "temperatureScale": "celsius",
        "focus": "none",
        "dateDay": date_day,
        "asOfMs": now_ms,
        "attributionUrl": "https://developer.apple.com/weatherkit/data-source-attribution/",
        "current": current,
        "days": built_days,
        "hours": [
            {
                "startMs": hour["start_ms"],
                "conditionCode": hour["condition"],
                "daylight": hour.get("daylight", True),
                "temperatureC": round(hour["temperature_c"], 1),
                "precipChance": hour.get("precip_chance", 0),
                "precipType": hour.get("precip_type", "clear"),
                "snowMm": hour.get("snow_mm", 0),
            }
            for hour in (hours or [])
        ],
    }
    return wrap(summary, [{"kind": "weather", "weather": payload}])


def flights(*, summary: str, offers: list[dict[str, Any]], passengers: int = 1,
            source: str = "google_flights",
            source_url: str = "https://www.google.com/travel/flights") -> dict[str, Any]:
    if not offers:
        raise ValueError("A flight card needs at least one offer")
    now_ms = int(time.time() * 1000)
    journeys = []
    searched_airports = []
    for leg in offers[0]["legs"]:
        journeys.append({
            "origin": leg["from_city"],
            "destination": leg["to_city"],
            "date": leg["depart"][:10],
        })
        searched_airports.append({"origin": [leg["from_code"]], "destination": [leg["to_code"]]})
    search = {
        "journeys": journeys,
        "searchedAirports": searched_airports,
        "passengers": {"adults": max(1, passengers), "children": 0, "infantsOnLap": 0},
        "cabin": "economy",
        "searchedAtMs": now_ms,
        "sources": {"bookable": "empty", "googleFlights": "none", "browser": "disabled"},
    }
    built = []
    for offer in offers:
        legs = [_journey({**leg, "airline_logo": leg.get("airline_logo") or offer.get("airline_logo", "")})
                for leg in offer["legs"]]
        offer_id = f"fo_{secrets.token_hex(8)}_1"
        built.append({
            "id": offer_id,
            "journeys": legs,
            "fare": {
                "cabin": "economy",
                "bags": [{"passengerType": "adult", "carryOn": "unknown", "checked": "unknown"}],
                "flexibility": {"change": "unknown", "refund": "unknown"},
            },
            "price": {
                "total": {"minor": int(offer["price"]) * 100, "currency": "CNY"},
                "perPassenger": [{"type": "adult", "count": max(1, passengers)}],
                "sellerMayAddFees": True,
            },
            "provenance": {
                "source": source,
                "observedAtMs": now_ms,
                "sourceUrl": source_url,
            },
            "bookability": "handoff",
            "labels": [offer["label"]] if offer.get("label") else [],
        })
    group_search = {**search, "journeys": list(search["journeys"])}
    card = {
        "kind": "flights",
        "v": 1,
        "search": search,
        "offers": built,
        "groups": [{
            "ref": "a",
            "kind": "exact",
            "changes": {},
            "search": group_search,
            "offerIds": [offer["id"] for offer in built],
        }],
        "tabs": [{"label": "推荐", "rows": [{"id": offer["id"]} for offer in built]}],
    }
    return wrap(summary, [card])


def hotels(*, summary: str, place: str, latitude: float, longitude: float,
           check_in: str, check_out: str, entries: list[dict[str, Any]],
           adults: int = 1, rooms: int = 1) -> dict[str, Any]:
    if not entries:
        raise ValueError("A hotel card needs at least one hotel")
    now_ms = int(time.time() * 1000)
    nights = max(1, (datetime.date.fromisoformat(check_out) - datetime.date.fromisoformat(check_in)).days)
    built = []
    for entry in entries:
        per_night = int(entry["price_cny"])
        total = int(entry.get("total_cny") or per_night * nights)
        photos = [url for url in entry.get("photos", []) if url][:4]
        built.append({
            "id": f"ho_{secrets.token_hex(8)}_1",
            "name": entry["name"],
            "geo": {"latitude": entry["latitude"], "longitude": entry["longitude"]},
            "address": {
                "lineOne": entry.get("address") or "",
                "city": entry.get("city") or "",
                "region": entry.get("city") or "",
                "postalCode": "",
                "countryCode": "CN",
            },
            "starRating": entry.get("stars") or 0,
            "reviewScore": entry.get("score") or 0,
            "reviewCount": entry.get("reviews") or 0,
            "chain": "",
            "brand": "",
            "photos": photos,
            "amenities": [],
            "checkInAfter": "15:00",
            "checkOutBefore": "12:00",
            "cheapest": {
                "total": {"minor": total * 100, "currency": "CNY"},
                "perNight": {"minor": per_night * 100, "currency": "CNY"},
            },
            "expiresAtMs": now_ms + 15 * 60 * 1000,
            "source": {"provider": "trip", "label": "Trip.com"},
        })
    card = {
        "kind": "hotels",
        "v": 1,
        "search": {
            "place": {"label": place, "geo": {"latitude": latitude, "longitude": longitude}},
            "radiusKm": 5,
            "stay": {
                "checkInDate": check_in,
                "checkOutDate": check_out,
                "rooms": max(1, rooms),
                "adults": max(1, adults),
                "childAges": [],
            },
            "found": len(built),
            "searchedAtMs": now_ms,
        },
        "hotels": built,
        "goodUntilMs": now_ms + 15 * 60 * 1000,
    }
    return wrap(summary, [card])


def places(*, summary: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    built = []
    for index, item in enumerate(items[:8], start=1):
        built.append({
            "id": str(item.get("id") or f"place-{index}"),
            "name": str(item.get("name") or ""),
            "address": str(item.get("address") or ""),
            "mapsUrl": str(item.get("mapsUrl") or ""),
            "primaryType": str(item.get("primaryType") or "point_of_interest"),
            "category": item.get("category") or {"kind": "place", "type": str(item.get("primaryType") or "point_of_interest")},
            "note": str(item.get("note") or ""),
            "attributions": [{"name": str(item.get("attribution") or "OpenStreetMap / 高德地图")}],
        })
    card = {
        "kind": "places",
        "source": "agent",
        "layout": "list",
        "places": built,
    }
    return wrap(summary, [card])


def _https_url(url: str, fallback: str = "https://www.google.com") -> str:
    clean = str(url or "").strip()
    if clean.startswith("https://") and "@" not in clean.split("/", 3)[2]:
        return clean
    if clean.startswith("http://"):
        return "https://" + clean[len("http://"):]
    return fallback


def shopping(*, summary: str, items: list[dict[str, Any]], follow_ups: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Native Grok shopping v2 card matching renderer validator C0/i0."""
    products = []
    for item in (items or [])[:8]:
        title = str(item.get("title") or "").strip()[:120]
        if not title:
            continue
        raw_price = item.get("price")
        try:
            amount = float(raw_price) if raw_price is not None and raw_price != "" else 0.0
        except (TypeError, ValueError):
            amount = 0.0
        currency = str(item.get("currency") or "CNY").upper()[:3]
        seller = str(item.get("merchant") or item.get("seller") or "参考报价").strip()[:60] or "参考报价"
        url = _https_url(str(item.get("url") or ""), "https://s.taobao.com")
        offer: dict[str, Any] = {
            "seller": seller,
            "url": url,
            "price": {"amount": round(amount, 2), "currency": currency},
        }
        if item.get("note"):
            offer["note"] = str(item["note"])[:120]
        product: dict[str, Any] = {
            "title": title,
            "variants": [{"options": {}, "selected": True, "offers": [offer]}],
        }
        images = [
            _https_url(img, "")
            for img in ([item["image"]] if isinstance(item.get("image"), str) and item.get("image") else (item.get("images") or []))
            if str(img or "").strip().startswith(("https://", "http://"))
        ]
        if images:
            product["images"] = [u for u in images if u][:4]
        if item.get("badge"):
            product["badge"] = str(item["badge"])[:32]
        if item.get("about"):
            product["about"] = str(item["about"])[:180]
        if isinstance(item.get("specs"), list):
            specs = [
                {"label": str(s.get("label") or "")[:32], "value": str(s.get("value") or "")[:80]}
                for s in item["specs"][:6]
                if isinstance(s, dict) and s.get("label") and s.get("value")
            ]
            if specs:
                product["specs"] = specs
        if isinstance(item.get("reasons"), list):
            reasons = [
                {
                    "tone": "caution" if s.get("tone") == "caution" else "good",
                    "title": str(s.get("title") or "")[:80],
                    **({"detail": str(s["detail"])[:120]} if s.get("detail") else {}),
                }
                for s in item["reasons"][:4]
                if isinstance(s, dict) and s.get("title")
            ]
            if reasons:
                product["reasons"] = reasons
        products.append(product)
    if not products:
        raise ValueError("shopping card requires at least one product with a title")
    card: dict[str, Any] = {
        "kind": "shopping",
        "v": 2,
        "sentAtMs": int(time.time() * 1000),
        "products": products,
    }
    if follow_ups:
        built_fu = [
            {"label": str(f.get("label") or "")[:40], "prompt": str(f.get("prompt") or "")[:160]}
            for f in follow_ups[:4]
            if isinstance(f, dict) and f.get("label") and f.get("prompt")
        ]
        if built_fu:
            card["followUps"] = built_fu
    return wrap(summary, [card])


def dining(*, summary: str, restaurants: list[dict[str, Any]]) -> dict[str, Any]:
    """Native Grok dining card matching renderer validator t1/Q$."""
    built = []
    for r in (restaurants or [])[:10]:
        name = str(r.get("name") or "").strip()[:120]
        if not name:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "url": _https_url(str(r.get("url") or ""), "https://www.dianping.com"),
            "slots": [],
        }
        if r.get("rating") is not None:
            try:
                val = float(r["rating"])
                if 0.0 <= val <= 5.0:
                    entry["rating"] = round(val, 1)
            except (TypeError, ValueError):
                pass
        if r.get("price"):
            entry["price"] = str(r["price"]).strip()[:8]
        for slot in (r.get("slots") or [])[:8]:
            if isinstance(slot, dict) and slot.get("date") and slot.get("time"):
                entry["slots"].append({"date": str(slot["date"])[:10], "time": str(slot["time"])[:5]})
        built.append(entry)
    if not built:
        raise ValueError("dining card requires at least one restaurant with a name")
    card = {
        "kind": "dining",
        "provider": "yelp",
        "restaurants": built,
    }
    return wrap(summary, [card])


def reservation_brief(*, summary: str, where: str, when: str, party_size: int | None = None, vibe: str = "") -> dict[str, Any]:
    """Native Grok reservation_brief card matching renderer HCt."""
    card: dict[str, Any] = {
        "kind": "reservation_brief",
        "where": str(where or "").strip()[:120],
        "when": str(when or "").strip()[:120],
    }
    if party_size is not None:
        card["partySize"] = max(1, min(int(party_size), 50))
    if vibe and vibe.strip():
        card["vibe"] = vibe.strip()[:120]
    return wrap(summary, [card])


def event_listings(*, summary: str, listings: list[dict[str, Any]]) -> dict[str, Any]:
    """Native Grok event_listings card for concerts, exhibitions, movies, and events."""
    built = []
    for idx, item in enumerate((listings or [])[:10], start=1):
        title = str(item.get("title") or "").strip()[:120]
        if not title:
            continue
        entry: dict[str, Any] = {
            "id": str(item.get("id") or f"evt-{idx}"),
            "title": title,
            "category": str(item.get("category") or "event")[:24],
        }
        if item.get("summary"):
            entry["summary"] = str(item["summary"]).strip()[:200]
        if item.get("seller"):
            entry["seller"] = str(item["seller"]).strip()[:60]
        if item.get("venue"):
            entry["venue"] = str(item["venue"]).strip()[:100]
        if item.get("date"):
            entry["date"] = str(item["date"]).strip()[:40]
        if item.get("price"):
            entry["price"] = str(item["price"]).strip()[:40]
        if item.get("url"):
            entry["url"] = _https_url(str(item["url"]), "https://www.damai.cn")
        built.append(entry)
    if not built:
        raise ValueError("event_listings card requires at least one listing with a title")
    card = {
        "kind": "event_listings",
        "sentAtMs": int(time.time() * 1000),
        "listings": built,
    }
    return wrap(summary, [card])


def car_rental_rates(*, summary: str, place: str, rates: list[dict[str, Any]],
                     days: int = 1) -> dict[str, Any]:
    """car_rental_rates 卡片（对齐原版 kind=car_rental_rates）。

    rates 每项：{"vendor", "model", "price", "currency"?, "transmission"?, "seats"?}
    """
    cards = [{
        "kind": "car_rental_rates",
        "carRentalRates": {
            "place": place,
            "days": max(1, int(days)),
            "rates": [
                {
                    "vendor": str(item.get("vendor") or "")[:60],
                    "model": str(item.get("model") or "")[:60],
                    "price": item.get("price"),
                    "currency": item.get("currency") or "CNY",
                    "transmission": item.get("transmission") or "",
                    "seats": item.get("seats"),
                }
                for item in (rates or [])[:10]
            ],
        },
    }]
    return wrap(summary, cards)


_FINANCE_CATEGORY_MAP = {
    "rent": "RENT_AND_UTILITIES", "housing": "RENT_AND_UTILITIES", "utilities": "RENT_AND_UTILITIES",
    "房租": "RENT_AND_UTILITIES", "住宿": "RENT_AND_UTILITIES", "水电": "RENT_AND_UTILITIES",
    "food": "FOOD_AND_DRINK", "dining": "FOOD_AND_DRINK", "restaurant": "FOOD_AND_DRINK",
    "餐饮": "FOOD_AND_DRINK", "美食": "FOOD_AND_DRINK", "吃饭": "FOOD_AND_DRINK", "咖啡": "FOOD_AND_DRINK",
    "shopping": "GENERAL_MERCHANDISE", "merchandise": "GENERAL_MERCHANDISE",
    "购物": "GENERAL_MERCHANDISE", "日用": "GENERAL_MERCHANDISE", "数码": "GENERAL_MERCHANDISE",
    "entertainment": "ENTERTAINMENT", "娱乐": "ENTERTAINMENT", "电影": "ENTERTAINMENT", "演出": "ENTERTAINMENT",
    "transport": "TRANSPORTATION", "transportation": "TRANSPORTATION", "commute": "TRANSPORTATION",
    "交通": "TRANSPORTATION", "通勤": "TRANSPORTATION", "打车": "TRANSPORTATION", "地铁": "TRANSPORTATION",
    "travel": "TRAVEL", "flight": "TRAVEL", "hotel": "TRAVEL", "旅行": "TRAVEL", "机票": "TRAVEL", "酒店": "TRAVEL",
    "personal": "PERSONAL_CARE", "个人护理": "PERSONAL_CARE",
    "medical": "MEDICAL", "health": "MEDICAL", "医疗": "MEDICAL", "健康": "MEDICAL",
    "home": "HOME_IMPROVEMENT", "家居": "HOME_IMPROVEMENT",
    "services": "GENERAL_SERVICES", "服务": "GENERAL_SERVICES", "订阅": "GENERAL_SERVICES",
}
_VALID_FINANCE_CATS = frozenset({
    "RENT_AND_UTILITIES", "FOOD_AND_DRINK", "GENERAL_MERCHANDISE", "ENTERTAINMENT",
    "TRANSPORTATION", "TRAVEL", "PERSONAL_CARE", "MEDICAL", "HOME_IMPROVEMENT",
    "GENERAL_SERVICES", "GOVERNMENT_AND_NON_PROFIT", "BANK_FEES", "LOAN_PAYMENTS",
    "INCOME", "TRANSFER_IN", "TRANSFER_OUT", "OTHER",
})


def _norm_finance_category(raw_cat: str) -> str:
    clean = str(raw_cat or "").strip()
    upper = clean.upper().replace(" ", "_").replace("-", "_")
    if upper in _VALID_FINANCE_CATS:
        return upper
    low = clean.lower()
    for key, mapped in _FINANCE_CATEGORY_MAP.items():
        if key in low:
            return mapped
    return "OTHER"


def finance_spending(
    *,
    summary: str,
    date_from: str,
    date_to: str,
    categories: list[dict[str, Any]],
    currency: str = "CNY",
    pending_amount: float = 0.0,
    partial: bool = False,
) -> dict[str, Any]:
    """Native Grok finance_spending card matching renderer Dxt/Sxt/yxt schema.

    categories item: {"category": "FOOD_AND_DRINK" | "餐饮" | ..., "amount": 650.0} (or "cents": 65000).
    """
    merged: dict[str, int] = {}
    for item in (categories or [])[:12]:
        cat = _norm_finance_category(item.get("category") or item.get("name") or "OTHER")
        if item.get("cents") is not None:
            cents = max(0, int(item["cents"]))
        else:
            cents = max(0, int(round(float(item.get("amount") or 0) * 100)))
        if cents > 0:
            merged[cat] = merged.get(cat, 0) + cents
    if not merged:
        raise ValueError("finance_spending card requires at least one category with a positive amount")
    cat_list = [{"category": k, "cents": v} for k, v in sorted(merged.items(), key=lambda kv: -kv[1])]
    total_cents = sum(v for v in merged.values())
    today = datetime.date.today()
    d_from = str(date_from or today.replace(day=1).isoformat()).strip()[:10]
    d_to = str(date_to or today.isoformat()).strip()[:10]
    card = {
        "kind": "finance_spending",
        "finance": {
            "view": "spending",
            "currency": str(currency or "CNY").strip().upper()[:6],
            "period": {
                "from": d_from,
                "to": d_to,
                "spentCents": total_cents,
                "categories": cat_list,
                "partial": bool(partial),
            },
            "pendingCents": max(0, int(round(float(pending_amount or 0) * 100))),
            "filter": {},
        },
    }
    return wrap(summary, [card])


_BALANCE_GROUPS = frozenset({"cash", "checking", "savings", "credit", "investments", "loans", "other"})


def finance_balances(
    *,
    summary: str,
    accounts: list[dict[str, Any]],
    currency: str = "CNY",
) -> dict[str, Any]:
    """Native Grok finance_balances card matching renderer nSt/tSt/KGe schema.

    accounts item: {"name", "balance" (or "balance_cents"), "group"?: "cash"|"checking"|"savings"|"credit"|"investments"|"loans", "institution"?, "mask"?, "due_date"?}
    """
    built = []
    for idx, item in enumerate((accounts or [])[:12], start=1):
        name = str(item.get("name") or "").strip()[:80]
        if not name:
            continue
        raw_group = str(item.get("group") or "cash").strip().lower()
        group = raw_group if raw_group in _BALANCE_GROUPS else "other"
        cents = int(item["balance_cents"]) if item.get("balance_cents") is not None else int(round(float(item.get("balance") or 0) * 100))
        entry: dict[str, Any] = {
            "id": str(item.get("id") or f"acct-{idx}"),
            "name": name,
            "group": group,
            "balanceCents": cents,
            "currency": str(item.get("currency") or currency or "CNY").strip().upper()[:6],
        }
        if item.get("institution"):
            entry["institution"] = str(item["institution"]).strip()[:60]
        if item.get("mask"):
            entry["mask"] = str(item["mask"]).strip()[:12]
        if item.get("due_date"):
            entry["dueDate"] = str(item["due_date"]).strip()[:20]
        built.append(entry)
    if not built:
        raise ValueError("finance_balances card requires at least one account with a name")
    card = {
        "kind": "finance_balances",
        "finance": {
            "view": "balances",
            "asOfMs": int(time.time() * 1000),
            "count": len(built),
            "currency": str(currency or "CNY").strip().upper()[:6],
            "accounts": built,
        },
    }
    return wrap(summary, [card])


def portfolio(
    *,
    summary: str,
    holdings: list[dict[str, Any]],
    currency: str = "CNY",
    notices: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Native Grok portfolio holdings card matching renderer DCt/qGe schema.

    holdings item: {"symbol", "name", "value" (or "value_cents"), "broker"?, "quantity"?, "return_amount"?, "return_pct"?}
    """
    rows = []
    total_cents = 0
    for item in (holdings or [])[:20]:
        symbol = str(item.get("symbol") or "").strip().upper()[:20]
        name = str(item.get("name") or symbol).strip()[:80]
        if not name:
            continue
        cents = int(item["value_cents"]) if item.get("value_cents") is not None else max(0, int(round(float(item.get("value") or 0) * 100)))
        total_cents += cents
        row: dict[str, Any] = {
            "symbol": symbol or name[:8],
            "name": name,
            "broker": str(item.get("broker") or "Portfolio").strip()[:40],
            "valueCents": cents,
        }
        if item.get("quantity") is not None:
            row["quantity"] = float(item["quantity"])
        if item.get("return_amount") is not None:
            row["returnCents"] = int(round(float(item["return_amount"]) * 100))
        if item.get("return_pct") is not None:
            row["returnBps"] = int(round(float(item["return_pct"]) * 100))
        rows.append(row)
    if not rows:
        raise ValueError("portfolio card requires at least one holding")
    card = {
        "kind": "portfolio",
        "portfolio": {
            "view": "holdings",
            "totalCents": total_cents,
            "count": len(rows),
            "currency": str(currency or "CNY").strip().upper()[:6],
            "rows": rows,
            "options": [],
            "notices": list(notices or [])[:4],
        },
    }
    return wrap(summary, [card])


def social_post(
    *,
    summary: str,
    author_name: str,
    username: str,
    text: str,
    url: str = "",
    post_id: str = "",
    likes: int | None = None,
    reposts: int | None = None,
    replies: int | None = None,
    verified: bool = False,
) -> dict[str, Any]:
    """Native Grok `x` social post card matching renderer JGe/Xlt schema."""
    clean_text = str(text or "").strip()[:1200]
    if not clean_text:
        raise ValueError("social_post card requires non-empty text")
    uname = str(username or author_name or "user").strip().lstrip("@")[:40]
    post: dict[str, Any] = {
        "id": str(post_id or f"post-{secrets.token_hex(4)}"),
        "text": clean_text,
        "createdAtMs": int(time.time() * 1000),
        "author": {
            "username": uname,
            "name": str(author_name or uname).strip()[:60],
            "verified": bool(verified),
        },
    }
    if url:
        post["url"] = _https_url(url, "https://x.com")
    metrics = {}
    if likes is not None:
        metrics["likes"] = max(0, int(likes))
    if reposts is not None:
        metrics["reposts"] = max(0, int(reposts))
    if replies is not None:
        metrics["replies"] = max(0, int(replies))
    if metrics:
        post["metrics"] = metrics
    card = {"kind": "x", "x": {"view": "post", "post": post}}
    return wrap(summary, [card])


def event_ticket(
    *,
    summary: str,
    title: str,
    venue: str,
    date: str,
    category: str = "event",
    seat: str = "",
    address: str = "",
    price: str = "",
    seller: str = "",
    url: str = "",
    code: str = "",
    poster_url: str = "",
) -> dict[str, Any]:
    """Native Grok event_ticket card matching renderer dwt/lwt schema."""
    clean_title = str(title or "").strip()[:120]
    if not clean_title:
        raise ValueError("event_ticket card requires a title")
    ticket: dict[str, Any] = {
        "id": f"tkt-{secrets.token_hex(4)}",
        "title": clean_title,
        "category": str(category or "event").strip()[:24],
        "venue": str(venue or "").strip()[:100],
        "date": str(date or "").strip()[:60],
    }
    if seat:
        ticket["seat"] = str(seat).strip()[:60]
    if address:
        ticket["address"] = str(address).strip()[:140]
    if price:
        ticket["price"] = str(price).strip()[:40]
    if seller:
        ticket["seller"] = str(seller).strip()[:60]
    if url:
        ticket["url"] = _https_url(url, "https://www.damai.cn")
    if code:
        ticket["code"] = str(code).strip()[:64]
    if poster_url:
        ticket["posterUrl"] = _https_url(poster_url, "")
    card = {"kind": "event_ticket", "ticket": ticket}
    return wrap(summary, [card])


