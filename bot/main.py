"""Wächter-Schleife: prüft jede Minute Depot, Stops und Ereignisse und ruft bei Bedarf das "Gehirn" auf.

Aufruf:
  python -m bot.main --loop-minutes 55      # wie in GitHub Actions
  python -m bot.main --once                 # ein einzelner Durchlauf
  python -m bot.main --offline --once       # Test ohne Netzwerk (Fake-Broker)

Gehirn: Regel-Strategie (gratis). Ist ANTHROPIC_API_KEY gesetzt und BRAIN=claude, entscheidet Claude.
"""
import argparse
import math
import os
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config as C
from . import journal, market, risk
from .broker import BrokerError

NY = ZoneInfo("America/New_York")
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def parse_ts(s):
    """Alpaca liefert teils Nanosekunden – auf Mikrosekunden kürzen."""
    if isinstance(s, datetime):
        return s
    s = s.replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    return datetime.fromisoformat(s)


def fmt_usd(x):
    return f"{x:,.2f} USD".replace(",", "'")


class Bot:
    def __init__(self, broker, brain, dry_run=False, commit=False, log=print):
        self.b, self.brain, self.dry_run, self.commit_enabled, self.log = broker, brain, dry_run, commit, log
        self.state = journal.load_state()
        self.system_prompt = open(C.PROMPT_FILE, encoding="utf-8").read().format(
            MAX_POSITION_PCT=f"{C.MAX_POSITION_PCT:.0%}".replace("%", " %"), MAX_POSITIONS=C.MAX_POSITIONS,
            DAILY_LOSS_LIMIT=f"{C.DAILY_LOSS_LIMIT:.0%}".replace("%", " %"),
            KILL_SWITCH_DRAWDOWN=f"{C.KILL_SWITCH_DRAWDOWN:.0%}".replace("%", " %"), RISK_PROFILE=C.RISK_PROFILE)
        self.assets = {}
        self.daily_cache = {"day": None, "data": {}}
        self.trades = []
        self.dirty = False
        self.cap_logged = False
        is_claude = getattr(brain, "name", "") == "Claude"
        self.interval = C.DECISION_INTERVAL_MIN if is_claude else C.DECISION_INTERVAL_MIN_RULES
        self.max_calls = C.MAX_CLAUDE_CALLS_PER_DAY if is_claude else 10_000  # Regeln kosten nichts

    # ---------------------------------------------------------------- Hilfen
    def asset(self, sym):
        if sym not in self.assets:
            self.assets[sym] = self.b.asset(sym)
        return self.assets[sym]

    def positions(self):
        out = {}
        for p in self.b.positions() or []:
            out[p["symbol"]] = {"qty": float(p["qty"]), "price": float(p["current_price"]),
                                "value": float(p["market_value"]), "avg_entry": float(p["avg_entry_price"]),
                                "pl_pct": float(p.get("unrealized_plpc") or 0)}
        return out

    def watchlist(self):
        return list(dict.fromkeys(C.CORE_WATCHLIST + self.state["watchlist_extra"]))

    def reconcile(self, positions, prices):
        st = self.state
        for d in ("stops", "take_profits", "entry_times"):
            for sym in list(st[d]):
                if sym not in positions:
                    del st[d][sym]
        for sym, pos in positions.items():
            if sym not in st["stops"]:   # z. B. manuell gekauft -> Standard-Stop setzen
                st["stops"][sym] = round(prices.get(sym, pos["price"]) * (1 - C.DEFAULT_STOP_PCT), 2)
                self.dirty = True

    def note(self, day, text):
        journal.append_markdown(day, text)
        self.dirty = True

    # ---------------------------------------------------------------- Orders
    def record(self, now, sym, side, order, reason, source, usd="", qty=""):
        self.trades.append({
            "date": now.astimezone(NY).date().isoformat(), "time": now.astimezone(NY).strftime("%H:%M"),
            "symbol": sym, "side": side, "usd": usd, "qty": qty, "fill_price": "",
            "status": "dry-run" if self.dry_run else (order or {}).get("status", "?"),
            "source": source, "reason": reason, "_id": (order or {}).get("id")})
        self.state["trades_today"] += 1

    def sell(self, now, sym, pos, frac, reason, source):
        st = self.state
        order = None
        qty = pos["qty"] if frac >= 1.0 else math.floor(pos["qty"] * frac * 1e6) / 1e6
        if not self.dry_run:
            order = self.b.close_position(sym) if frac >= 1.0 else self.b.sell_qty(sym, qty)
        if frac >= 1.0:
            for d in ("stops", "take_profits", "entry_times"):
                st[d].pop(sym, None)
        self.record(now, sym, "sell", order, reason, source, usd=round(pos["price"] * qty, 2), qty=qty)
        self.log(f"VERKAUF {sym} {frac:.0%} – {reason}")
        return f"Verkauf {sym} ({frac:.0%}, ca. {fmt_usd(pos['price'] * qty)}) – {reason}"

    def buy(self, now, b, equity):
        st = self.state
        usd = b["usd"]
        if not self.dry_run:
            cash = float(self.b.account()["cash"])
            usd = round(min(usd, cash - C.MIN_CASH_PCT * equity), 2)
            if usd < C.MIN_ORDER_USD:
                return None, f"{b['symbol']}: zu wenig Cash"
        order = None if self.dry_run else self.b.buy_notional(b["symbol"], usd)
        sym = b["symbol"]
        st["stops"][sym] = max(b["stop"], st["stops"].get(sym, 0))
        if b.get("take_profit"):
            st["take_profits"][sym] = b["take_profit"]
        st["entry_times"].setdefault(sym, now.isoformat())
        self.record(now, sym, "buy", order, b["reason"], self.brain.name, usd=usd)
        self.log(f"KAUF {sym} {usd:.2f} USD – {b['reason']}")
        tp = f", Ziel {b['take_profit']:.2f}" if b.get("take_profit") else ""
        return (f"Kauf {sym} für {fmt_usd(usd)} (Stop {st['stops'][sym]:.2f}{tp}) – {b['reason']}", None)

    def finalize_trades(self):
        if not self.trades:
            return
        if not self.dry_run:
            time.sleep(2)
            for t in self.trades:
                if t.get("_id"):
                    try:
                        o = self.b.order(t["_id"])
                        t["status"] = o.get("status", t["status"])
                        t["fill_price"] = o.get("filled_avg_price") or ""
                        t["qty"] = o.get("filled_qty") or t["qty"]
                    except BrokerError:
                        pass
        journal.append_trades(self.trades)
        self.trades = []
        self.dirty = True

    # ---------------------------------------------------------------- Auslöser
    def trigger(self, now, to_close, positions, prices, events):
        st = self.state
        last = parse_ts(st["last_decision_ts"]) if st["last_decision_ts"] else None
        if last is None:
            return "Erster Aufruf heute (Börseneröffnung)"
        if to_close <= C.CLOSE_REVIEW_MIN and not st["close_review_done"]:
            st["close_review_done"] = True
            return f"Schluss-Aufruf: Börse schliesst in {to_close:.0f} Min. – Nacht-Positionen entscheiden"
        if events:
            return "Wächter hat ausgelöst: " + "; ".join(events)
        mins = (now - last).total_seconds() / 60
        if mins >= self.interval:
            return f"Routine ({self.interval}-Minuten-Takt)"
        if mins < C.EVENT_COOLDOWN_MIN:
            return None
        lp = st["last_decision_prices"]
        moves = []

        def mv(sym):
            if sym in lp and sym in prices and lp[sym]:
                return prices[sym] / lp[sym] - 1
            return None

        m = mv(C.BENCHMARK)
        if m is not None and abs(m) >= C.TRIGGER_INDEX_MOVE:
            moves.append(f"SPY {m * 100:+.2f} %")
        for sym in positions:
            m = mv(sym)
            if m is not None and abs(m) >= C.TRIGGER_POSITION_MOVE:
                moves.append(f"Position {sym} {m * 100:+.2f} %")
        for sym in self.watchlist():
            m = mv(sym)
            if sym not in positions and m is not None and abs(m) >= C.TRIGGER_WATCH_MOVE:
                moves.append(f"{sym} {m * 100:+.2f} %")
        if moves:
            return "Starke Bewegung seit letzter Entscheidung: " + ", ".join(moves[:6])

        # Neue News zu gehaltenen Titeln
        lnc = parse_ts(st["last_news_check_ts"]) if st["last_news_check_ts"] else None
        if positions and (lnc is None or (now - lnc).total_seconds() / 60 >= C.NEWS_CHECK_MIN):
            since = (lnc or last).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            st["last_news_check_ts"] = now.isoformat()
            try:
                fresh = [n for n in self.b.news(list(positions), since_iso=since, limit=20)
                         if n.get("id") not in st["seen_news_ids"]]
            except BrokerError:
                fresh = []
            if fresh:
                st["seen_news_ids"] = (st["seen_news_ids"] + [n.get("id") for n in fresh])[-300:]
                heads = "; ".join(f"{','.join(n.get('symbols', [])[:3])}: {n.get('headline', '')[:90]}"
                                  for n in fresh[:3])
                return "Neue News zu Positionen: " + heads
        return None

    # ---------------------------------------------------------------- Kontext
    def build_context(self, reason, now, to_close, since_open, equity, cash, positions, prices,
                      daily, intra, news_pos, news_mkt):
        st = self.state
        spy_ret = (prices.get(C.BENCHMARK, 0) / st["spy_start"] - 1) if st.get("spy_start") else None
        day_ret = equity / st["day_start_equity"] - 1 if st.get("day_start_equity") else None
        lines = [
            f"# Aufruf: {reason}",
            f"Zeit: {WEEKDAYS[now.astimezone(NY).weekday()]}, {now.astimezone(NY):%d.%m.%Y %H:%M} (New York). Seit Eröffnung {since_open:.0f} Min., "
            f"bis Börsenschluss {to_close:.0f} Min.",
            "",
            "## Konto",
            f"- Wert: {fmt_usd(equity)} (Start {fmt_usd(st['start_equity'])}, "
            f"{market.pct(equity / st['start_equity'] - 1, 2)} seit {st['start_date']})",
            f"- SPY seit Start: {market.pct(spy_ret, 2)} | heute Konto: {market.pct(day_ret, 2)}",
            f"- Cash: {fmt_usd(cash)} | Trades heute: {st['trades_today']} | "
            f"Entscheidungen heute: {st['claude_calls_today']}/{self.max_calls}",
        ]
        if risk.daily_loss_hit(equity, st.get("day_start_equity")):
            lines.append("- ⚠️ Tagesverlust-Limit erreicht: heute keine Käufe mehr möglich.")
        lines += ["", "## Depot"]
        if positions:
            lines.append("| Symbol | Wert | Gewicht | Einstand | Kurs | G/V | Stop | Ziel | seit |")
            lines.append("|---|---|---|---|---|---|---|---|---|")
            for sym, p in sorted(positions.items()):
                price = prices.get(sym, p["price"])
                stop, tp = st["stops"].get(sym), st["take_profits"].get(sym)
                since = st["entry_times"].get(sym)
                since = parse_ts(since).astimezone(NY).strftime("%d.%m. %H:%M") if since else "?"
                lines.append(f"| {sym} | {p['value']:.0f} | {p['value'] / equity:.0%} | {p['avg_entry']:.2f} | "
                             f"{price:.2f} | {market.pct(price / p['avg_entry'] - 1, 2)} | "
                             f"{stop or '–'} | {tp or '–'} | {since} |")
        else:
            lines.append("Keine Positionen (100 % Cash).")
        lines += ["", "## Deine Notizen vom letzten Aufruf", st["notes"] or "–", "", "## Letzte Entscheidungen"]
        for r in st["recent"][-6:]:
            lines.append(f"- {r['ts']} | {r['reason']} | {r['view']} | {r['actions']}")
        if not st["recent"]:
            lines.append("–")
        lines += ["", "## Intraday heute (5-Min-Kerzen, IEX)", market.intraday_table(intra, prices),
                  "", "## Tageskennzahlen", market.table(daily), "", "## News zu deinen Positionen (24 h)"]
        for n in news_pos[:15]:
            lines.append(f"- {n.get('created_at', '')[:16]} ({','.join(n.get('symbols', [])[:4])}) "
                         f"{n.get('headline', '')} – {(n.get('summary') or '')[:200]}")
        if not news_pos:
            lines.append("–")
        lines += ["", "## Markt-News (12 h)"]
        for n in news_mkt[:20]:
            lines.append(f"- {n.get('created_at', '')[:16]} ({','.join(n.get('symbols', [])[:4])}) "
                         f"{n.get('headline', '')}")
        return "\n".join(lines)

    # ---------------------------------------------------------------- Entscheidung
    def decide(self, reason, now, clock, equity, cash, positions, prices):
        st = self.state
        day = now.astimezone(NY).date().isoformat()
        to_close = (parse_ts(clock["next_close"]) - now).total_seconds() / 60
        open_dt = now.astimezone(NY).replace(hour=9, minute=30, second=0, microsecond=0)
        since_open = max((now - open_dt).total_seconds() / 60, 0)
        syms = sorted(set(self.watchlist()) | set(positions) | {C.BENCHMARK})

        if self.daily_cache["day"] != day or not set(syms) <= set(self.daily_cache["data"]):
            self.daily_cache = {"day": day, "data": self.b.daily_bars(syms)}
        bars = self.daily_cache["data"]
        daily = {s: market.indicators(bars.get(s, []), prices.get(s), day) for s in syms}
        ibars = self.b.intraday_bars(syms, open_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        intra = {s: market.intraday(ibars.get(s, []), prices.get(s)) for s in syms}
        news_pos = self.b.news(list(positions), hours=24, limit=30) if positions else []
        news_mkt = self.b.news(None, hours=12, limit=30) if self.brain.name == "Claude" else []

        context = self.build_context(reason, now, to_close, since_open, equity, cash, positions, prices,
                                     daily, intra, news_pos, news_mkt)
        data = {"intra": intra, "daily": daily, "prices": prices, "positions": positions, "equity": equity,
                "cash": cash, "stops": st["stops"], "minutes_to_close": to_close,
                "minutes_since_open": since_open, "reason": reason}
        st["claude_calls_today"] += 1
        st["last_decision_ts"] = now.isoformat()
        st["last_decision_prices"] = {s: prices[s] for s in syms if s in prices}
        try:
            decision = self.brain.decide(self.system_prompt, context, data)
        except Exception as e:  # noqa: BLE001
            self.note(day, f"## {now.astimezone(NY):%H:%M} – {reason}\n\n❌ Entscheidung fehlgeschlagen: {e}")
            return

        # Watchlist pflegen
        for s in decision.get("watchlist_add") or []:
            s = str(s).upper().strip()
            if risk.SYMBOL_RE.match(s) and s not in self.watchlist() and \
                    len(st["watchlist_extra"]) < C.MAX_WATCHLIST_EXTRA:
                st["watchlist_extra"].append(s)
        for s in decision.get("watchlist_remove") or []:
            s = str(s).upper().strip()
            if s in st["watchlist_extra"]:
                st["watchlist_extra"].remove(s)

        missing = sorted({str(o.get("symbol", "")).upper() for o in decision.get("orders") or []
                          if o.get("action") == "buy"} - set(prices))
        missing = [s for s in missing if risk.SYMBOL_RE.match(s)]
        if missing:
            prices.update(self.b.latest_prices(missing))

        p = risk.plan(decision, equity, cash, positions, prices, self.asset, st["stops"],
                      allow_buys=not risk.daily_loss_hit(equity, st["day_start_equity"]),
                      trades_left=C.MAX_TRADES_PER_DAY - st["trades_today"])
        done, failed = [], []
        for s in p["sells"]:
            try:
                done.append(self.sell(now, s["symbol"], positions[s["symbol"]], s["fraction"], s["reason"],
                                      self.brain.name))
            except BrokerError as e:
                failed.append(f"Verkauf {s['symbol']}: {e}")
        if p["sells"] and not self.dry_run:
            time.sleep(2)
        for b in p["buys"]:
            try:
                ok, err = self.buy(now, b, equity)
                (done if ok else failed).append(ok or err)
            except BrokerError as e:
                failed.append(f"Kauf {b['symbol']}: {e}")
        for sym, v in p["stop_updates"].items():
            st["stops"][sym] = v
            done.append(f"Stop {sym} → {v:.2f}")
        for sym, v in p["tp_updates"].items():
            if v is None:
                st["take_profits"].pop(sym, None)
                done.append(f"Kursziel {sym} entfernt")
            else:
                st["take_profits"][sym] = v
                done.append(f"Kursziel {sym} → {v:.2f}")
        self.finalize_trades()

        st["notes"] = decision.get("notes") or st["notes"]
        st["recent"] = (st["recent"] + [{
            "ts": now.astimezone(NY).strftime("%d.%m. %H:%M"), "reason": reason[:80],
            "view": (decision.get("market_view") or "")[:160],
            "actions": "; ".join(x.split(" – ")[0] for x in done) or "keine Aktion"}])[-12:]

        # Regel-Strategie: ruhige Durchläufe nur einmal pro Stunde ins Journal schreiben
        quiet = not done and not p["rejected"] and not failed and self.brain.name != "Claude"
        hour = now.astimezone(NY).strftime("%Y-%m-%d %H")
        if quiet and st.get("last_logged_hour") == hour:
            return
        st["last_logged_hour"] = hour

        u = decision.get("_usage", {})
        md = [f"## {now.astimezone(NY):%H:%M} – {reason}", "",
              f"**Markt:** {decision.get('market_view', '')}", "",
              f"**Analyse:** {decision.get('analysis', '')}", "",
              "**Ausgeführt:**" + ("".join(f"\n- {x}" for x in done) if done else " nichts")]
        if p["rejected"] or failed:
            md.append("\n**Abgelehnt / Fehler:**" + "".join(
                f"\n- {o.get('action', '?')} {o.get('symbol', '?')}: {why}" for o, why in p["rejected"])
                + "".join(f"\n- {f}" for f in failed))
        if p["notes"]:
            md.append("\n**Regel-Hinweise:**" + "".join(f"\n- {n}" for n in p["notes"]))
        if decision.get("notes"):
            md.append(f"\n**Notiz für später:** {decision['notes']}")
        md.append(f"\n_Konto {fmt_usd(equity)}, Cash {fmt_usd(cash)} · {self.brain.name}"
                  + (f" · {u.get('model')}, {u.get('input_tokens', '?')}/{u.get('output_tokens', '?')} Tokens"
                     if u.get("input_tokens") else "") + ("· TROCKENLAUF" if self.dry_run else "") + "_")
        self.note(day, "\n".join(md))
        self.log(f"Entscheidung ({reason}): {len(done)} ausgeführt, {len(p['rejected']) + len(failed)} abgelehnt")

    # ---------------------------------------------------------------- Ein Durchlauf
    def tick(self):
        st = self.state
        if st["halted"]:
            self.log(f"Bot gestoppt: {st['halt_reason']} (zum Fortsetzen 'halted' in state/state.json auf false)")
            return False
        clock = self.b.clock()
        if not clock["is_open"]:
            self.log("Börse geschlossen.")
            return False
        now = parse_ts(clock["timestamp"])
        day = now.astimezone(NY).date().isoformat()
        acct = self.b.account()
        equity, cash = float(acct["equity"]), float(acct["cash"])

        if st["start_equity"] is None:
            if not (C.START_CAPITAL * 0.9 <= equity <= C.START_CAPITAL * 1.1):
                self.log(f"Paper-Konto hat {fmt_usd(equity)}. Bitte im Alpaca-Dashboard auf "
                         f"{fmt_usd(C.START_CAPITAL)} zurücksetzen.")
                return False
            st.update(start_equity=equity, start_date=day)
            self.dirty = True

        if st["day"] != day:
            st.update(day=day, day_start_equity=equity, claude_calls_today=0, trades_today=0,
                      close_review_done=False, last_decision_ts=None, last_news_check_ts=None)
            self.dirty = True
            self.cap_logged = False

        if risk.kill_switch_hit(equity):
            if not self.dry_run:
                self.b.close_all()
            st.update(halted=True, halt_reason=f"Notstopp: Konto {fmt_usd(equity)} ist mehr als "
                                               f"{C.KILL_SWITCH_DRAWDOWN:.0%} unter dem Start.")
            self.note(day, f"## {now.astimezone(NY):%H:%M} – 🛑 NOTSTOPP\n\n{st['halt_reason']} Alles verkauft.")
            self.flush(day, now, equity, cash, {}, {})
            return False

        positions = self.positions()
        syms = sorted(set(self.watchlist()) | set(positions) | {C.BENCHMARK})
        prices = self.b.latest_prices(syms)
        if st["spy_start"] is None and prices.get(C.BENCHMARK):
            st["spy_start"] = prices[C.BENCHMARK]
        self.reconcile(positions, prices)

        # Wächter: Stops und Kursziele
        events = []
        for sym, why in risk.check_exits(positions, prices, st["stops"], st["take_profits"]):
            try:
                self.sell(now, sym, positions[sym], 1.0, why, "Wächter")
                events.append(f"{sym} {why}")
            except BrokerError as e:
                self.log(f"Verkauf {sym} fehlgeschlagen: {e}")
        if events:
            self.finalize_trades()
            self.note(day, f"## {now.astimezone(NY):%H:%M} – Wächter\n\n" + "\n".join(f"- {e}" for e in events))
            if not self.dry_run:
                time.sleep(2)
            positions = self.positions()
            acct = self.b.account()
            equity, cash = float(acct["equity"]), float(acct["cash"])

        to_close = (parse_ts(clock["next_close"]) - now).total_seconds() / 60
        reason = self.trigger(now, to_close, positions, prices, events)
        if reason:
            if st["claude_calls_today"] >= self.max_calls:
                if not self.cap_logged:
                    self.note(day, f"## {now.astimezone(NY):%H:%M} – Tageslimit von "
                                   f"{C.MAX_CLAUDE_CALLS_PER_DAY} Entscheidungen erreicht ({reason}). "
                                   "Der Wächter schützt weiter mit Stops.")
                    self.cap_logged = True
            else:
                self.decide(reason, now, clock, equity, cash, positions, prices)
                acct = self.b.account()
                equity, cash = float(acct["equity"]), float(acct["cash"])
                positions = self.positions()

        self.flush(day, now, equity, cash, positions, prices)
        return True

    def flush(self, day, now, equity, cash, positions, prices):
        st = self.state
        spy = prices.get(C.BENCHMARK)
        journal.append_equity({
            "date": day, "equity": round(equity, 2), "cash": round(cash, 2), "positions": len(positions),
            "spy": spy or "",
            "bot_return_pct": round((equity / st["start_equity"] - 1) * 100, 3) if st["start_equity"] else "",
            "spy_return_pct": round((spy / st["spy_start"] - 1) * 100, 3) if spy and st["spy_start"] else ""})
        journal.save_state(st)
        if self.dirty:
            self.git_commit(f"Bot {now.astimezone(NY):%Y-%m-%d %H:%M}")
            self.dirty = False

    def git_commit(self, msg):
        if not self.commit_enabled:
            return
        try:
            subprocess.run(["git", "add", "state", "journal"], cwd=C.ROOT, check=True)
            if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=C.ROOT).returncode == 0:
                return
            subprocess.run(["git", "commit", "-q", "-m", msg], cwd=C.ROOT, check=True)
            subprocess.run(["git", "pull", "-q", "--rebase", "-X", "theirs"], cwd=C.ROOT, check=False)
            subprocess.run(["git", "push", "-q"], cwd=C.ROOT, check=True)
        except subprocess.CalledProcessError as e:
            self.log(f"Git-Commit fehlgeschlagen: {e}")


def make_brain():
    choice = os.environ.get("BRAIN", "auto").lower()
    if choice == "claude" or (choice == "auto" and os.environ.get("ANTHROPIC_API_KEY")):
        from .brain import ClaudeBrain
        return ClaudeBrain()
    from .strategy import RuleBrain
    return RuleBrain()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="nur ein Durchlauf")
    ap.add_argument("--loop-minutes", type=float, default=55)
    ap.add_argument("--dry-run", action="store_true", help="keine echten Orders senden")
    ap.add_argument("--offline", action="store_true", help="Fake-Broker statt Alpaca (Test)")
    ap.add_argument("--commit", action="store_true", help="state/journal nach Änderungen committen")
    args = ap.parse_args(argv)

    if args.offline:
        from .fakes import FakeBroker
        broker = FakeBroker()
    else:
        from .broker import Alpaca
        broker = Alpaca(os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY"))
    bot = Bot(broker, make_brain(), dry_run=args.dry_run, commit=args.commit)
    bot.log(f"Start – Gehirn: {bot.brain.name}, Takt {bot.interval} Min., "
            f"{'Trockenlauf' if args.dry_run else 'Paper Trading'}")

    deadline = time.time() + args.loop_minutes * 60
    # Startet der Lauf kurz vor Börseneröffnung, auf die Eröffnung warten
    if not args.offline and not args.once:
        try:
            clock = broker.clock()
            if not clock["is_open"]:
                wait = (parse_ts(clock["next_open"]) - parse_ts(clock["timestamp"])).total_seconds()
                if 0 < wait <= 15 * 60:
                    bot.log(f"Warte {wait / 60:.1f} Min. auf die Börseneröffnung …")
                    time.sleep(wait + 5)
        except BrokerError as e:
            bot.log(f"Uhr nicht abrufbar: {e}")
    errors = 0
    while True:
        t0 = time.time()
        try:
            keep = bot.tick()
            errors = 0
        except Exception:  # noqa: BLE001 – Schleife darf nicht sterben
            errors += 1
            bot.log(traceback.format_exc())
            keep = errors < 5
        if args.offline and hasattr(broker, "advance"):
            broker.advance(minutes=1)
        if not keep or args.once or time.time() >= deadline:
            break
        if not args.offline:
            time.sleep(max(0, C.LOOP_SECONDS - (time.time() - t0)))
    journal.save_state(bot.state)
    bot.git_commit("Bot: Ende des Laufs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
