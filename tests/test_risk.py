from bot import config as C
from bot import risk

ASSET_OK = {"class": "us_equity", "status": "active", "tradable": True, "fractionable": True,
            "exchange": "NASDAQ", "name": "Apple Inc."}


def get_asset(sym):
    if sym == "TQQQ":
        return {**ASSET_OK, "name": "ProShares UltraPro QQQ"}
    if sym == "SQQQ":
        return {**ASSET_OK, "name": "ProShares UltraPro Short QQQ"}
    if sym == "NOFR":
        return {**ASSET_OK, "fractionable": False}
    if sym == "UNKN":
        return None
    return ASSET_OK


def pos(value, price=100.0, avg=100.0):
    return {"qty": value / price, "price": price, "value": value, "avg_entry": avg}


def test_position_cap_and_cash_reserve():
    d = {"orders": [{"symbol": "AAPL", "action": "buy", "amount_usd": 2000, "reason": "x"}]}
    p = risk.plan(d, 2500, 2500, {}, {"AAPL": 100}, get_asset, {})
    assert p["buys"][0]["usd"] == round(C.MAX_POSITION_PCT * 2500, 2)
    d = {"orders": [{"symbol": s, "action": "buy", "amount_usd": 800, "reason": "x"} for s in ("A", "B", "C", "D")]}
    p = risk.plan(d, 2500, 2500, {}, {s: 50 for s in "ABCD"}, get_asset, {})
    assert sum(b["usd"] for b in p["buys"]) <= 2500 * (1 - C.MIN_CASH_PCT) + 0.01


def test_banned_products_rejected():
    d = {"orders": [{"symbol": s, "action": "buy", "amount_usd": 200, "reason": "x"}
                    for s in ("TQQQ", "SQQQ", "NOFR", "UNKN", "PENY", "bad sym")]}
    prices = {"TQQQ": 60, "SQQQ": 20, "NOFR": 30, "UNKN": 30, "PENY": 2}
    p = risk.plan(d, 2500, 2500, {}, prices, get_asset, {})
    assert p["buys"] == []
    assert len(p["rejected"]) == 6


def test_sell_requires_position_and_frees_cash():
    positions = {"MSFT": pos(600)}
    d = {"orders": [{"symbol": "NVDA", "action": "sell", "reason": "x"},
                    {"symbol": "MSFT", "action": "sell", "sell_fraction": 1, "reason": "x"},
                    {"symbol": "AAPL", "action": "buy", "amount_usd": 500, "reason": "x"}]}
    p = risk.plan(d, 2500, 100, positions, {"AAPL": 100, "MSFT": 100}, get_asset, {})
    assert [s["symbol"] for s in p["sells"]] == ["MSFT"]
    assert p["buys"] and p["buys"][0]["usd"] > 400          # Verkaufserlös wird eingerechnet
    assert any(o.get("symbol") == "NVDA" for o, _ in p["rejected"])


def test_stops_clamped_and_never_lowered():
    assert risk.clamp_stop(100, None) == round(100 * (1 - C.DEFAULT_STOP_PCT), 2)
    assert risk.clamp_stop(100, 50) == 100 * (1 - C.MAX_STOP_DISTANCE)
    assert risk.clamp_stop(100, 99.9) == 100 * (1 - C.MIN_STOP_DISTANCE)
    positions = {"AAPL": pos(500)}
    d = {"orders": [], "exit_updates": [{"symbol": "AAPL", "stop_price": 90}, ]}
    p = risk.plan(d, 2500, 2000, positions, {"AAPL": 100}, get_asset, {"AAPL": 95})
    assert "AAPL" not in p["stop_updates"]
    d = {"orders": [], "exit_updates": [{"symbol": "AAPL", "stop_price": 98, "take_profit": None}]}
    p = risk.plan(d, 2500, 2000, positions, {"AAPL": 100}, get_asset, {"AAPL": 95})
    assert p["stop_updates"]["AAPL"] == 98 and p["tp_updates"]["AAPL"] is None


def test_exits_and_limits():
    positions = {"A": pos(300, price=94), "B": pos(300, price=111), "C": pos(300, price=100)}
    hits = risk.check_exits(positions, {}, {"A": 95, "B": 90, "C": 90}, {"B": 110})
    assert sorted(s for s, _ in hits) == ["A", "B"]
    assert risk.kill_switch_hit(C.START_CAPITAL * (1 - C.KILL_SWITCH_DRAWDOWN))
    assert not risk.kill_switch_hit(C.START_CAPITAL * 0.99)
    assert risk.daily_loss_hit(2000, 2500) and not risk.daily_loss_hit(2490, 2500)
    d = {"orders": [{"symbol": "AAPL", "action": "buy", "amount_usd": 300, "reason": "x"}]}
    p = risk.plan(d, 2500, 2500, {}, {"AAPL": 100}, get_asset, {}, allow_buys=False)
    assert p["buys"] == [] and p["rejected"]


def test_order_and_position_count_limits():
    d = {"orders": [{"symbol": s, "action": "buy", "amount_usd": 30, "reason": "x"}
                    for s in ("AA", "BB", "CC", "DD", "EE", "FF", "GG", "HH")]}
    prices = {s: 50 for s in ("AA", "BB", "CC", "DD", "EE", "FF", "GG", "HH")}
    p = risk.plan(d, 2500, 2500, {}, prices, get_asset, {})
    assert len(p["buys"]) <= min(C.MAX_ORDERS_PER_DECISION, C.MAX_POSITIONS)
    p = risk.plan(d, 2500, 2500, {}, prices, get_asset, {}, trades_left=1)
    assert len(p["buys"]) == 1
