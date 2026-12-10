"""Kennzahlen aus Tageskerzen berechnen (ohne pandas, bewusst simpel)."""
import math


def _ret(closes, n):
    if len(closes) <= n or closes[-1 - n] == 0:
        return None
    return closes[-1] / closes[-1 - n] - 1


def _sma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _vol(closes, n=20):
    if len(closes) <= n:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - n, len(closes))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252)


def indicators(bars, live_price=None, today=None):
    closes = [float(b["c"]) for b in bars]
    if live_price:
        # Heutige (unfertige) Kerze durch den Live-Kurs ersetzen, sonst anhängen
        if bars and today and str(bars[-1].get("t", ""))[:10] == today:
            closes[-1] = live_price
        else:
            closes.append(live_price)
    if len(closes) < 2:
        return None
    price = closes[-1]
    sma50, sma200 = _sma(closes, 50), _sma(closes, 200)
    hi = max(closes[-252:])
    return {
        "price": price,
        "r1d": _ret(closes, 1), "r5d": _ret(closes, 5), "r20d": _ret(closes, 20),
        "r60d": _ret(closes, 60), "r250d": _ret(closes, 250),
        "vs_sma50": price / sma50 - 1 if sma50 else None,
        "vs_sma200": price / sma200 - 1 if sma200 else None,
        "vol20": _vol(closes, 20),
        "from_52w_high": price / hi - 1 if hi else None,
    }


def intraday(bars, live_price=None):
    """Kennzahlen für den laufenden Handelstag aus 5-Minuten-Kerzen."""
    if not bars:
        return None
    closes = [float(b["c"]) for b in bars]
    price = live_price or closes[-1]
    o = float(bars[0]["o"])
    vol = sum(float(b.get("v", 0)) for b in bars)
    vwap = (sum(float(b.get("vw", b["c"])) * float(b.get("v", 0)) for b in bars) / vol) if vol else None
    return {
        "chg_open": price / o - 1 if o else None,
        "r30m": price / closes[-7] - 1 if len(closes) >= 7 else None,
        "r60m": price / closes[-13] - 1 if len(closes) >= 13 else None,
        "high": max(max(float(b["h"]) for b in bars), price),
        "low": min(min(float(b["l"]) for b in bars), price),
        "vs_vwap": price / vwap - 1 if vwap else None,
    }


def intraday_table(intra_by_symbol, prices):
    head = "| Symbol | Kurs | seit Eröffnung | 30 Min | 60 Min | Tageshoch | Tagestief | vs VWAP |\n"
    head += "|---|---|---|---|---|---|---|---|\n"
    rows = []
    for sym, d in sorted(intra_by_symbol.items()):
        if not d or sym not in prices:
            continue
        rows.append(f"| {sym} | {prices[sym]:.2f} | {pct(d['chg_open'], 2)} | {pct(d['r30m'], 2)} | "
                    f"{pct(d['r60m'], 2)} | {d['high']:.2f} | {d['low']:.2f} | {pct(d['vs_vwap'], 2)} |")
    return head + "\n".join(rows)


def pct(x, digits=1):
    return "–" if x is None else f"{x * 100:+.{digits}f}%"


def table(ind_by_symbol):
    head = "| Symbol | Kurs | 1T | 5T | 20T | 60T | 1J | vs SMA50 | vs SMA200 | Vola 20T | vom 52W-Hoch |\n"
    head += "|---|---|---|---|---|---|---|---|---|---|---|\n"
    rows = []
    for sym, d in sorted(ind_by_symbol.items()):
        if not d:
            continue
        vol = "–" if d["vol20"] is None else "%.0f%%" % (d["vol20"] * 100)
        rows.append(f"| {sym} | {d['price']:.2f} | {pct(d['r1d'])} | {pct(d['r5d'])} | {pct(d['r20d'])} | "
                    f"{pct(d['r60d'])} | {pct(d['r250d'])} | {pct(d['vs_sma50'])} | {pct(d['vs_sma200'])} | "
                    f"{vol} | {pct(d['from_52w_high'])} |")
    return head + "\n".join(rows)
