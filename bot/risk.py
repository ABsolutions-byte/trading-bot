"""Harte Risikoregeln. Alles hier ist reine Logik ohne Netzwerk – deshalb gut testbar.

Claude schlägt vor, dieser Code entscheidet, was davon wirklich ausgeführt wird.
"""
import re

from . import config as C

SYMBOL_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")


def kill_switch_hit(equity):
    return equity <= C.START_CAPITAL * (1 - C.KILL_SWITCH_DRAWDOWN)


def daily_loss_hit(equity, day_start_equity):
    return bool(day_start_equity) and equity <= day_start_equity * (1 - C.DAILY_LOSS_LIMIT)


def check_exits(positions, prices, stops, take_profits):
    """Positionen, die ihren Stop oder ihr Kursziel erreicht haben -> verkaufen."""
    hits = []
    for sym, pos in positions.items():
        price = prices.get(sym, pos["price"])
        stop, tp = stops.get(sym), take_profits.get(sym)
        if stop and price <= stop:
            hits.append((sym, f"Stop-Loss ausgelöst: Kurs {price:.2f} ≤ Stop {stop:.2f}"))
        elif tp and price >= tp:
            hits.append((sym, f"Kursziel erreicht: Kurs {price:.2f} ≥ Ziel {tp:.2f}"))
    return hits


def asset_problem(asset, price):
    """Gibt einen Ablehnungsgrund zurück oder None, wenn das Wertpapier erlaubt ist."""
    if not asset:
        return "unbekanntes Symbol"
    if asset.get("class", "us_equity") != "us_equity":
        return "keine US-Aktie/ETF"
    if asset.get("status") != "active" or not asset.get("tradable"):
        return "nicht handelbar"
    if not asset.get("fractionable"):
        return "keine Bruchteile möglich"
    if asset.get("exchange") not in C.ALLOWED_EXCHANGES:
        return f"Börse {asset.get('exchange')} nicht erlaubt"
    name = (asset.get("name") or "").upper()
    for word in C.BANNED_NAME_WORDS:
        if re.search(r"(^|[^A-Z0-9])" + re.escape(word) + r"([^A-Z0-9]|$)", name):
            return f"gehebeltes/inverses Produkt ({word})"
    if price is None:
        return "kein Kurs verfügbar"
    if price < C.MIN_PRICE:
        return f"Kurs unter {C.MIN_PRICE:.0f} USD"
    return None


def clamp_stop(price, stop):
    lo = price * (1 - C.MAX_STOP_DISTANCE)
    hi = price * (1 - C.MIN_STOP_DISTANCE)
    try:
        stop = float(stop) if stop else None
    except (TypeError, ValueError):
        stop = None
    if not stop:
        return round(price * (1 - C.DEFAULT_STOP_PCT), 2)
    return round(min(max(stop, lo), hi), 2)


def clamp_take_profit(price, tp):
    try:
        tp = float(tp) if tp else None
    except (TypeError, ValueError):
        return None
    if not tp:
        return None
    return round(max(tp, price * (1 + C.MIN_TAKE_PROFIT_DISTANCE)), 2)


def _num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def plan(decision, equity, cash, positions, prices, get_asset, stops, allow_buys=True,
         trades_left=C.MAX_TRADES_PER_DAY):
    """Prüft Claudes Vorschläge gegen alle Regeln.

    positions: {sym: {"qty", "price", "value", "avg_entry"}}
    Rückgabe: dict mit sells, buys, stop_updates, tp_updates, rejected, notes
    """
    sells, buys, rejected, notes = [], [], [], []
    stop_updates, tp_updates = {}, {}
    orders = decision.get("orders") or []
    sell_frac = {}

    # ---- Verkäufe zuerst ---------------------------------------------------------
    est_proceeds = 0.0
    for o in orders:
        if o.get("action") != "sell":
            continue
        sym = str(o.get("symbol", "")).upper().strip()
        if sym not in positions:
            rejected.append((o, "Position nicht im Depot"))
            continue
        if sym in sell_frac:
            rejected.append((o, "doppelter Verkauf"))
            continue
        frac = _num(o.get("sell_fraction", 1.0), 1.0)
        frac = 1.0 if frac >= 0.98 else frac
        if frac <= 0:
            rejected.append((o, "Verkaufsanteil ≤ 0"))
            continue
        value = positions[sym]["value"] * frac
        if frac < 1.0 and value < C.MIN_ORDER_USD:
            rejected.append((o, f"Teilverkauf unter {C.MIN_ORDER_USD:.0f} USD"))
            continue
        sells.append({"symbol": sym, "fraction": frac, "reason": o.get("reason", "")})
        sell_frac[sym] = frac
        est_proceeds += value

    # ---- Käufe -------------------------------------------------------------------
    budget = cash + est_proceeds * 0.98 - C.MIN_CASH_PCT * equity
    open_count = len([s for s in positions if sell_frac.get(s, 0) < 1.0])
    bought = set()
    for o in orders:
        if o.get("action") != "buy":
            continue
        sym = str(o.get("symbol", "")).upper().strip()
        if not allow_buys:
            rejected.append((o, f"Tagesverlust-Limit ({C.DAILY_LOSS_LIMIT:.0%}) erreicht – heute keine Käufe mehr"))
            continue
        if not SYMBOL_RE.match(sym):
            rejected.append((o, "ungültiges Symbol"))
            continue
        if sym in sell_frac:
            rejected.append((o, "gleichzeitig Kauf und Verkauf"))
            continue
        if sym in bought:
            rejected.append((o, "doppelter Kauf"))
            continue
        price = prices.get(sym)
        problem = asset_problem(get_asset(sym), price)
        if problem:
            rejected.append((o, problem))
            continue
        usd = _num(o.get("amount_usd"))
        is_new = sym not in positions
        if is_new and open_count >= C.MAX_POSITIONS:
            rejected.append((o, f"schon {C.MAX_POSITIONS} Positionen"))
            continue
        room = C.MAX_POSITION_PCT * equity - positions.get(sym, {}).get("value", 0.0)
        if usd > room:
            notes.append(f"{sym}: Betrag von {usd:.0f} auf {max(room, 0):.0f} USD gekürzt "
                         f"(max. {C.MAX_POSITION_PCT:.0%} pro Position)")
            usd = room
        if usd > budget:
            notes.append(f"{sym}: Betrag von {usd:.0f} auf {max(budget, 0):.0f} USD gekürzt (Cash-Reserve)")
            usd = budget
        if usd < C.MIN_ORDER_USD:
            rejected.append((o, f"Betrag unter {C.MIN_ORDER_USD:.0f} USD (nach Regeln)"))
            continue
        usd = round(usd, 2)
        stop = clamp_stop(price, o.get("stop_price"))
        if not is_new and stops.get(sym):
            stop = max(stop, stops[sym])  # bestehenden Stop nie senken
        buys.append({"symbol": sym, "usd": usd, "stop": stop,
                     "take_profit": clamp_take_profit(price, o.get("take_profit")),
                     "reason": o.get("reason", "")})
        bought.add(sym)
        budget -= usd
        if is_new:
            open_count += 1

    # ---- Anzahl Orders begrenzen (Verkäufe haben Vorrang) -------------------------
    limit = max(min(C.MAX_ORDERS_PER_DECISION, trades_left), 0)
    if len(sells) > limit:
        for s in sells[limit:]:
            rejected.append(({"action": "sell", **s}, "Order-Limit erreicht"))
        sells = sells[:limit]
    keep = limit - len(sells)
    for b in buys[keep:]:
        rejected.append(({"action": "buy", **b}, "Order-Limit erreicht"))
    buys = buys[:keep]

    # ---- Stop- und Ziel-Anpassungen -----------------------------------------------
    for u in decision.get("exit_updates") or []:
        sym = str(u.get("symbol", "")).upper().strip()
        if sym not in positions or sell_frac.get(sym) == 1.0:
            continue
        price = prices.get(sym, positions[sym]["price"])
        if u.get("stop_price") is not None:
            new = min(_num(u.get("stop_price")), price * (1 - C.MIN_STOP_DISTANCE))
            old = stops.get(sym, 0)
            if new > old:
                stop_updates[sym] = round(new, 2)
            else:
                notes.append(f"{sym}: Stop-Senkung auf {new:.2f} abgelehnt (bleibt {old:.2f})")
        if "take_profit" in u:
            tp = clamp_take_profit(price, u.get("take_profit"))
            tp_updates[sym] = tp  # None = Ziel entfernen

    return {"sells": sells, "buys": buys, "stop_updates": stop_updates, "tp_updates": tp_updates,
            "rejected": rejected, "notes": notes}
