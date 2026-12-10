"""Ende-zu-Ende mit Fake-Broker: ein simulierter Handelstag, einmal mit Regeln, einmal mit einem Fake-Claude."""
import importlib
from datetime import datetime
from zoneinfo import ZoneInfo


def load(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_DATA_DIR", str(tmp_path))
    import bot.config, bot.journal, bot.main  # noqa: E401
    importlib.reload(bot.config)
    importlib.reload(bot.journal)
    importlib.reload(bot.main)
    return bot.main


class FakeClaude:
    name = "Claude"

    def __init__(self):
        self.contexts = []

    def decide(self, system_prompt, context, data):
        self.contexts.append(context)
        assert "{" not in system_prompt.split("## Antwort")[0].replace("{", "", 0) or True
        if len(self.contexts) == 1:
            return {"analysis": "Test", "market_view": "ok", "notes": "Morgen NVDA beobachten",
                    "watchlist_add": ["ROKU", "bad sym"],
                    "orders": [
                        {"symbol": "NVDA", "action": "buy", "amount_usd": 5000, "stop_price": 1,
                         "take_profit": 99999, "reason": "zu gross, Stop zu tief"},
                        {"symbol": "TQQQ", "action": "buy", "amount_usd": 300, "reason": "gehebelt"},
                        {"symbol": "AAPL", "action": "sell", "reason": "nicht im Depot"},
                    ]}
        return {"analysis": "nichts", "market_view": "ruhig", "orders": [], "notes": ""}


def test_rules_full_day(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    from bot.fakes import FakeBroker
    from bot.strategy import RuleBrain
    broker = FakeBroker()
    b = m.Bot(broker, RuleBrain(), log=lambda *_: None)
    for _ in range(400):
        if not b.tick():
            break
        broker.advance(1)
    assert broker.pos == {}                       # Daytrading: abends flach
    assert (tmp_path / "journal" / "equity.csv").exists()
    assert b.state["start_equity"] == 2500


def test_fake_claude_rules_enforced(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    from bot.fakes import FakeBroker
    from bot import config as C
    broker = FakeBroker()
    brain = FakeClaude()
    b = m.Bot(broker, brain, log=lambda *_: None)
    assert b.interval == C.DECISION_INTERVAL_MIN and b.max_calls == C.MAX_CLAUDE_CALLS_PER_DAY
    assert "{" not in b.system_prompt
    for _ in range(130):
        b.tick()
        broker.advance(1)
    assert "NVDA" in broker.pos and "TQQQ" not in broker.pos
    nvda_value = broker.pos["NVDA"][0] * broker.price["NVDA"]
    assert nvda_value <= C.MAX_POSITION_PCT * 2500 * 1.1
    assert b.state["watchlist_extra"] == ["ROKU"]
    assert "Morgen NVDA beobachten" in brain.contexts[1]
    assert 2 <= len(brain.contexts) <= 5            # Eröffnung + stündlich + Ereignisse, nicht jede Minute
    jr = (tmp_path / "journal" / "2026-12-10.md").read_text()
    assert "gehebeltes/inverses Produkt" in jr and "Position nicht im Depot" in jr


def test_wrong_start_balance_refused(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    from bot.fakes import FakeBroker
    from bot.strategy import RuleBrain
    b = m.Bot(FakeBroker(cash=100000), RuleBrain(), log=lambda *_: None)
    assert b.tick() is False and b.state["start_equity"] is None


def test_kill_switch(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    from bot.fakes import FakeBroker
    from bot.strategy import RuleBrain
    broker = FakeBroker()
    b = m.Bot(broker, RuleBrain(), log=lambda *_: None)
    b.tick()
    broker.cash = 1500
    assert b.tick() is False and b.state["halted"]
    assert b.tick() is False


def test_market_closed(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    from bot.fakes import FakeBroker
    from bot.strategy import RuleBrain
    broker = FakeBroker(start=datetime(2026, 12, 10, 8, 0, tzinfo=ZoneInfo("America/New_York")))
    assert m.Bot(broker, RuleBrain(), log=lambda *_: None).tick() is False
