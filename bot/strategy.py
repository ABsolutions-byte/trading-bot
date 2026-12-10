"""Regelbasierte Daytrading-Strategie – kostenlos, ohne API-Schlüssel.

Idee (Intraday-Momentum mit Marktfilter):
  * Gekauft wird nur, wenn der Gesamtmarkt (SPY) heute stabil ist: über VWAP, seit Eröffnung nicht schwach.
  * Kandidaten: Titel im Aufwärtstrend (über SMA50), heute stärker als SPY, über VWAP aber nicht
    überdehnt, und die letzten 30 Min. positiv.
  * Jeder Kauf: Stop 1.5 % unter Einstieg, Kursziel 3 % darüber (Chance/Risiko 2:1).
  * Gewinner: ab +1.5 % Stop auf Einstand +0.3 %, danach nachziehen.
  * Ausstieg, wenn ein Titel deutlich unter VWAP fällt oder der Markt dreht.
  * Keine neuen Käufe in den ersten 15 und den letzten 45 Minuten; vor Schluss wird alles glattgestellt.

Gibt dasselbe Format zurück wie Claude, damit beide austauschbar sind.
"""
from . import config as C

# Parameter der Strategie
MAX_NEW_ENTRIES = 2              # pro Entscheidung
STOP_PCT = 0.015
TARGET_PCT = 0.03
BREAKEVEN_AT = 0.015
TRAIL_PCT = 0.012
NO_ENTRY_FIRST_MIN = 15
NO_ENTRY_LAST_MIN = 45
EXIT_BELOW_VWAP = -0.004
MIN_REL_STRENGTH = 0.004         # mind. 0.4 % besser als SPY seit Eröffnung
MAX_VWAP_EXTENSION = 0.02        # nicht mehr als 2 % über VWAP (überdehnt)
MAX_VOL20 = 0.80                 # extrem volatile Titel meiden (annualisiert)


def _g(d, k):
    return (d or {}).get(k)


class RuleBrain:
    name = "Regeln"

    def decide(self, system_prompt, context, data):
        intra, daily, prices = data["intra"], data["daily"], data["prices"]
        positions, equity = data["positions"], data["equity"]
        stops = data["stops"]
        since_open, to_close = data["minutes_since_open"], data["minutes_to_close"]
        orders, exits, reasons = [], [], []

        spy = intra.get(C.BENCHMARK) or {}
        spy_chg = _g(spy, "chg_open") or 0.0
        market_ok = (_g(spy, "vs_vwap") or 0) > -0.001 and spy_chg > -0.004
        market_bad = (_g(spy, "vs_vwap") or 0) < -0.004 and spy_chg < -0.006
        view = (f"SPY seit Eröffnung {spy_chg * 100:+.2f} %, "
                f"{'über' if (_g(spy, 'vs_vwap') or 0) >= 0 else 'unter'} VWAP – "
                + ("Markt freundlich, Käufe erlaubt." if market_ok else "Markt schwach, keine neuen Käufe."))

        # ---- Ausstiege ---------------------------------------------------------------
        closing = to_close <= C.CLOSE_REVIEW_MIN
        for sym, pos in positions.items():
            price = prices.get(sym, pos["price"])
            gain = price / pos["avg_entry"] - 1 if pos["avg_entry"] else 0
            vs_vwap = _g(intra.get(sym), "vs_vwap")
            if closing:
                orders.append({"symbol": sym, "action": "sell", "sell_fraction": 1,
                               "reason": "Börsenschluss naht – Daytrading-Positionen glattstellen"})
            elif vs_vwap is not None and vs_vwap < EXIT_BELOW_VWAP:
                orders.append({"symbol": sym, "action": "sell", "sell_fraction": 1,
                               "reason": f"Kurs {vs_vwap * 100:.2f} % unter VWAP – Momentum weg"})
            elif market_bad and gain < 0.005:
                orders.append({"symbol": sym, "action": "sell", "sell_fraction": 1,
                               "reason": "Gesamtmarkt dreht ins Minus – Risiko reduzieren"})
            elif gain >= BREAKEVEN_AT:
                new_stop = max(pos["avg_entry"] * 1.003, price * (1 - TRAIL_PCT))
                if new_stop > stops.get(sym, 0) + 0.01:
                    exits.append({"symbol": sym, "stop_price": round(new_stop, 2)})
                    reasons.append(f"{sym}: Stop nachgezogen auf {new_stop:.2f} (Gewinn {gain * 100:.1f} %)")

        # ---- Einstiege ---------------------------------------------------------------
        if market_ok and since_open >= NO_ENTRY_FIRST_MIN and to_close > NO_ENTRY_LAST_MIN:
            cands = []
            for sym, d in intra.items():
                if sym in positions or sym == C.BENCHMARK or sym not in prices:
                    continue
                dd = daily.get(sym) or {}
                chg, vw, r30 = _g(d, "chg_open"), _g(d, "vs_vwap"), _g(d, "r30m")
                if None in (chg, vw, r30):
                    continue
                if (dd.get("vs_sma50") or -1) <= 0 or (dd.get("vol20") or 9) > MAX_VOL20:
                    continue
                rel = chg - spy_chg
                if rel >= MIN_REL_STRENGTH and 0.001 < vw < MAX_VWAP_EXTENSION and r30 > 0:
                    score = rel + 0.5 * r30 - 0.5 * max(vw - 0.01, 0)
                    cands.append((score, sym, rel, vw, r30))
            cands.sort(reverse=True)
            room = C.MAX_POSITIONS - len(positions)
            for score, sym, rel, vw, r30 in cands[:max(min(MAX_NEW_ENTRIES, room), 0)]:
                price = prices[sym]
                orders.append({
                    "symbol": sym, "action": "buy", "amount_usd": round(equity * C.ENTRY_PCT, 2),
                    "stop_price": round(price * (1 - STOP_PCT), 2),
                    "take_profit": round(price * (1 + TARGET_PCT), 2),
                    "reason": (f"Relative Stärke {rel * 100:+.2f} % vs SPY, {vw * 100:.2f} % über VWAP, "
                               f"30 Min. {r30 * 100:+.2f} %, über SMA50"),
                })
            if not cands:
                reasons.append("Kein Titel erfüllt alle Einstiegskriterien.")
        elif not market_ok:
            pass
        else:
            reasons.append("Zeitfenster für neue Käufe geschlossen (Eröffnung/Schluss).")

        return {
            "analysis": " ".join(reasons) or "Regeln geprüft.",
            "market_view": view,
            "orders": orders,
            "exit_updates": exits,
            "notes": "",
            "_usage": {"model": "Regeln (ohne KI)"},
        }
