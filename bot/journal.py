"""Zustand (state.json) und Journal (Markdown + CSV) – beides wird ins Repo committet."""
import csv
import json
import os

from . import config as C

DEFAULT_STATE = {
    "start_date": None, "start_equity": None, "spy_start": None,
    "watchlist_extra": [], "stops": {}, "take_profits": {}, "entry_times": {},
    "notes": "", "recent": [],
    "day": None, "day_start_equity": None, "claude_calls_today": 0, "trades_today": 0,
    "close_review_done": False,
    "last_decision_ts": None, "last_decision_prices": {}, "last_news_check_ts": None,
    "seen_news_ids": [], "halted": False, "halt_reason": "",
}


def load_state():
    state = json.loads(json.dumps(DEFAULT_STATE))
    if os.path.exists(C.STATE_FILE):
        with open(C.STATE_FILE, encoding="utf-8") as f:
            state.update(json.load(f))
    return state


def save_state(state):
    os.makedirs(os.path.dirname(C.STATE_FILE), exist_ok=True)
    with open(C.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")


def append_markdown(day, text):
    os.makedirs(C.JOURNAL_DIR, exist_ok=True)
    path = os.path.join(C.JOURNAL_DIR, f"{day}.md")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(f"# Journal {day}\n\n")
        f.write(text.rstrip() + "\n\n")
    return path


EQUITY_FIELDS = ["date", "equity", "cash", "positions", "spy", "bot_return_pct", "spy_return_pct"]


def append_equity(row):
    os.makedirs(C.JOURNAL_DIR, exist_ok=True)
    path = os.path.join(C.JOURNAL_DIR, "equity.csv")
    rows = []
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r["date"] != row["date"]]
    rows.append({k: row.get(k, "") for k in EQUITY_FIELDS})
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=EQUITY_FIELDS)
        w.writeheader()
        w.writerows(rows)


TRADE_FIELDS = ["date", "time", "symbol", "side", "usd", "qty", "fill_price", "status", "source", "reason"]


def append_trades(trades):
    if not trades:
        return
    os.makedirs(C.JOURNAL_DIR, exist_ok=True)
    path = os.path.join(C.JOURNAL_DIR, "trades.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if new:
            w.writeheader()
        for t in trades:
            w.writerow({k: t.get(k, "") for k in TRADE_FIELDS})
