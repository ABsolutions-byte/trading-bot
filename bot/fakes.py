"""Simulierter Broker für Tests ohne Netzwerk. Zeit läuft pro Durchlauf eine Minute weiter."""
import hashlib
import random
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config as C

NY = ZoneInfo("America/New_York")


class FakeBroker:
    def __init__(self, start=None, cash=C.START_CAPITAL, seed=7):
        self.now = start or datetime(2026, 12, 10, 9, 30, tzinfo=NY)
        self.cash = cash
        self.pos = {}          # sym -> [qty, avg]
        self.orders = {}
        self.rng = random.Random(seed)
        self.price = {}
        self.path = {}         # sym -> [(ts, price)] heute
        self.drift = {}

    # ---- Simulation ------------------------------------------------------------
    def _init(self, sym):
        if sym in self.price:
            return
        h = int(hashlib.md5(sym.encode()).hexdigest(), 16)
        self.price[sym] = 20 + h % 400
        self.drift[sym] = ((h >> 8) % 7 - 3) * 0.00003   # manche steigen, manche fallen
        self.path[sym] = [(self.now, self.price[sym])]

    def advance(self, minutes=1):
        for _ in range(minutes):
            self.now += timedelta(minutes=1)
            for sym in list(self.price):
                p = self.price[sym] * (1 + self.drift[sym] + self.rng.gauss(0, 0.0012))
                self.price[sym] = p
                self.path[sym].append((self.now, p))

    # ---- API wie Alpaca ----------------------------------------------------------
    def clock(self):
        o = self.now.replace(hour=9, minute=30, second=0, microsecond=0)
        c = self.now.replace(hour=16, minute=0, second=0, microsecond=0)
        return {"timestamp": self.now.isoformat(), "is_open": o <= self.now < c,
                "next_close": c.isoformat(), "next_open": (o + timedelta(days=1)).isoformat()}

    def account(self):
        eq = self.cash + sum(q * self.price[s] for s, (q, _) in self.pos.items())
        return {"equity": f"{eq:.2f}", "cash": f"{self.cash:.2f}", "status": "ACTIVE"}

    def positions(self):
        out = []
        for s, (q, avg) in self.pos.items():
            p = self.price[s]
            out.append({"symbol": s, "qty": str(q), "current_price": str(p), "market_value": str(q * p),
                        "avg_entry_price": str(avg), "unrealized_plpc": str(p / avg - 1)})
        return out

    def asset(self, sym):
        names = {"TQQQ": "ProShares UltraPro QQQ", "SQQQ": "ProShares UltraPro Short QQQ"}
        if sym == "XXXX":
            return None
        return {"symbol": sym, "class": "us_equity", "status": "active", "tradable": True,
                "fractionable": True, "exchange": "NASDAQ", "name": names.get(sym, f"{sym} Inc.")}

    def latest_prices(self, symbols):
        for s in symbols:
            self._init(s)
        return {s: self.price[s] for s in symbols}

    def daily_bars(self, symbols, days=400):
        out = {}
        for s in symbols:
            self._init(s)
            r = random.Random(s)
            p = self.price[s] / (1.0004 ** 260)
            bars = []
            for i in range(260, 0, -1):
                p *= 1 + 0.0004 + r.gauss(0, 0.012)
                d = (self.now - timedelta(days=i)).date().isoformat()
                bars.append({"t": f"{d}T05:00:00Z", "o": p, "h": p * 1.01, "l": p * 0.99, "c": p, "v": 1e6})
            out[s] = bars
        return out

    def intraday_bars(self, symbols, start_iso, timeframe="5Min"):
        out = {}
        for s in symbols:
            self._init(s)
            bars, cur = [], []
            for ts, p in self.path[s]:
                cur.append(p)
                if len(cur) == 5:
                    bars.append({"t": ts.isoformat(), "o": cur[0], "h": max(cur), "l": min(cur), "c": cur[-1],
                                 "v": 1000, "vw": sum(cur) / len(cur)})
                    cur = []
            if cur:
                bars.append({"t": self.now.isoformat(), "o": cur[0], "h": max(cur), "l": min(cur),
                             "c": cur[-1], "v": 1000, "vw": sum(cur) / len(cur)})
            out[s] = bars
        return out

    def news(self, symbols=None, hours=48, limit=50, since_iso=None):
        if symbols and self.now.minute == 7:
            return [{"id": f"n{self.now:%H%M}", "headline": f"{symbols[0]} meldet etwas Wichtiges",
                     "summary": "Testmeldung", "symbols": symbols[:1], "created_at": self.now.isoformat()}]
        return []

    def _order(self, sym, side, qty, price):
        oid = str(uuid.uuid4())
        self.orders[oid] = {"id": oid, "symbol": sym, "side": side, "status": "filled",
                            "filled_avg_price": f"{price:.4f}", "filled_qty": f"{qty:.6f}"}
        return self.orders[oid]

    def buy_notional(self, sym, usd):
        self._init(sym)
        if usd > self.cash + 1e-6:
            from .broker import BrokerError
            raise BrokerError("insufficient buying power")
        p = self.price[sym]
        q = usd / p
        oq, oavg = self.pos.get(sym, [0.0, 0.0])
        self.pos[sym] = [oq + q, (oq * oavg + usd) / (oq + q)]
        self.cash -= usd
        return self._order(sym, "buy", q, p)

    def sell_qty(self, sym, qty):
        q, avg = self.pos[sym]
        qty = min(qty, q)
        p = self.price[sym]
        self.cash += qty * p
        if q - qty < 1e-9:
            del self.pos[sym]
        else:
            self.pos[sym] = [q - qty, avg]
        return self._order(sym, "sell", qty, p)

    def close_position(self, sym):
        return self.sell_qty(sym, self.pos[sym][0])

    def close_all(self):
        return [self.close_position(s) for s in list(self.pos)]

    def order(self, oid):
        return self.orders[oid]
