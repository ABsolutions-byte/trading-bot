"""Schlanker Client für die Alpaca-REST-API. Nur Paper Trading – eine Live-URL gibt es hier nicht."""
import time
from datetime import datetime, timedelta, timezone

import requests

PAPER_TRADING_URL = "https://paper-api.alpaca.markets/v2"
DATA_URL = "https://data.alpaca.markets"


class BrokerError(RuntimeError):
    pass


class Alpaca:
    def __init__(self, key: str, secret: str):
        if not key or not secret:
            raise BrokerError("ALPACA_API_KEY / ALPACA_SECRET_KEY fehlen.")
        self.s = requests.Session()
        self.s.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    # --- intern ------------------------------------------------------------------
    def _req(self, method, url, retries=3, **kw):
        for attempt in range(retries):
            try:
                r = self.s.request(method, url, timeout=30, **kw)
            except requests.RequestException as e:
                if attempt == retries - 1:
                    raise BrokerError(f"{method} {url}: {e}") from e
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < retries - 1:
                    time.sleep(2 * (attempt + 1))
                    continue
            if r.status_code >= 400:
                raise BrokerError(f"{method} {url} -> {r.status_code}: {r.text[:300]}")
            return r.json() if r.content else None

    # --- Konto -------------------------------------------------------------------
    def clock(self):
        return self._req("GET", f"{PAPER_TRADING_URL}/clock")

    def account(self):
        return self._req("GET", f"{PAPER_TRADING_URL}/account")

    def positions(self):
        return self._req("GET", f"{PAPER_TRADING_URL}/positions")

    def asset(self, symbol):
        try:
            return self._req("GET", f"{PAPER_TRADING_URL}/assets/{symbol}", retries=1)
        except BrokerError:
            return None

    # --- Marktdaten --------------------------------------------------------------
    def daily_bars(self, symbols, days=400):
        """Tageskerzen der letzten `days` Kalendertage -> {symbol: [bar, ...]}"""
        start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
        out = {s: [] for s in symbols}
        for i in range(0, len(symbols), 50):
            chunk = symbols[i:i + 50]
            token = None
            while True:
                params = {"symbols": ",".join(chunk), "timeframe": "1Day", "start": start,
                          "limit": 10000, "adjustment": "all", "feed": "iex"}
                if token:
                    params["page_token"] = token
                data = self._req("GET", f"{DATA_URL}/v2/stocks/bars", params=params)
                for sym, bars in (data.get("bars") or {}).items():
                    out.setdefault(sym, []).extend(bars)
                token = data.get("next_page_token")
                if not token:
                    break
        return out

    def intraday_bars(self, symbols, start_iso, timeframe="5Min"):
        """Intraday-Kerzen seit `start_iso` (UTC) -> {symbol: [bar, ...]}"""
        out = {s: [] for s in symbols}
        for i in range(0, len(symbols), 50):
            chunk = symbols[i:i + 50]
            token = None
            while True:
                params = {"symbols": ",".join(chunk), "timeframe": timeframe, "start": start_iso,
                          "limit": 10000, "adjustment": "raw", "feed": "iex"}
                if token:
                    params["page_token"] = token
                data = self._req("GET", f"{DATA_URL}/v2/stocks/bars", params=params)
                for sym, bars in (data.get("bars") or {}).items():
                    out.setdefault(sym, []).extend(bars)
                token = data.get("next_page_token")
                if not token:
                    break
        return out

    def latest_prices(self, symbols):
        out = {}
        for i in range(0, len(symbols), 50):
            chunk = symbols[i:i + 50]
            data = self._req("GET", f"{DATA_URL}/v2/stocks/snapshots",
                             params={"symbols": ",".join(chunk), "feed": "iex"})
            if isinstance(data, dict) and "snapshots" in data:
                data = data["snapshots"]
            for sym, snap in (data or {}).items():
                if not snap:
                    continue
                trade = snap.get("latestTrade") or {}
                bar = snap.get("dailyBar") or snap.get("prevDailyBar") or {}
                price = trade.get("p") or bar.get("c")
                if price:
                    out[sym] = float(price)
        return out

    def news(self, symbols=None, hours=48, limit=50, since_iso=None):
        start = since_iso or (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {"start": start, "limit": limit, "sort": "desc"}
        if symbols:
            params["symbols"] = ",".join(symbols)
        data = self._req("GET", f"{DATA_URL}/v1beta1/news", params=params)
        return data.get("news", []) if data else []

    # --- Orders ------------------------------------------------------------------
    def buy_notional(self, symbol, usd):
        return self._req("POST", f"{PAPER_TRADING_URL}/orders", json={
            "symbol": symbol, "notional": f"{usd:.2f}", "side": "buy",
            "type": "market", "time_in_force": "day"})

    def sell_qty(self, symbol, qty):
        return self._req("POST", f"{PAPER_TRADING_URL}/orders", json={
            "symbol": symbol, "qty": f"{qty:.9f}".rstrip("0").rstrip("."), "side": "sell",
            "type": "market", "time_in_force": "day"})

    def close_position(self, symbol):
        return self._req("DELETE", f"{PAPER_TRADING_URL}/positions/{symbol}")

    def close_all(self):
        return self._req("DELETE", f"{PAPER_TRADING_URL}/positions", params={"cancel_orders": "true"})

    def order(self, order_id):
        return self._req("GET", f"{PAPER_TRADING_URL}/orders/{order_id}")
