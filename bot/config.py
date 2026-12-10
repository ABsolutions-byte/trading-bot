"""Alle festen Regeln an einem Ort. Claude kann diese Werte nicht ändern."""
import os

# --- Kapital -----------------------------------------------------------------
START_CAPITAL = 2500.0          # USD, Startwert des Paper-Kontos

# --- Risikoregeln (hart, im Code erzwungen) ------------------------------------
# RISK_PROFILE: "aggressiv" (Standard) oder "normal" – als GitHub-Variable änderbar
RISK_PROFILE = os.environ.get("RISK_PROFILE", "aggressiv").lower()
_P = {
    #                       aggressiv  normal
    "MAX_POSITION_PCT":     (0.35,     0.25),   # max. Anteil des Kontos in einer Position
    "ENTRY_PCT":            (0.30,     0.20),   # Grösse eines neuen Einstiegs (Regel-Strategie)
    "MAX_POSITIONS":        (6,        8),      # max. gleichzeitige Positionen
    "DAILY_LOSS_LIMIT":     (0.08,     0.05),   # Tagesverlust -> keine neuen Käufe bis morgen
    "KILL_SWITCH_DRAWDOWN": (0.25,     0.15),   # Verlust vom Start -> alles verkaufen, Bot stoppt
}
_i = 1 if RISK_PROFILE == "normal" else 0
MAX_POSITION_PCT = _P["MAX_POSITION_PCT"][_i]
ENTRY_PCT = _P["ENTRY_PCT"][_i]
MAX_POSITIONS = _P["MAX_POSITIONS"][_i]
DAILY_LOSS_LIMIT = _P["DAILY_LOSS_LIMIT"][_i]
KILL_SWITCH_DRAWDOWN = _P["KILL_SWITCH_DRAWDOWN"][_i]

MIN_CASH_PCT = 0.05             # immer mind. 5 % Cash halten (kein Hebel)
MAX_ORDERS_PER_DECISION = 6     # max. 6 Orders pro Entscheidung
MAX_TRADES_PER_DAY = 40         # Notbremse gegen Endlosschleifen
MIN_ORDER_USD = 25.0            # kleinere Orders lohnen sich nicht
MIN_PRICE = 5.0                 # keine Penny Stocks
DEFAULT_STOP_PCT = 0.03         # Stop-Loss 3 % unter Kurs, falls keiner gesetzt wird
MIN_STOP_DISTANCE = 0.005       # Stop mind. 0.5 % unter aktuellem Kurs
MAX_STOP_DISTANCE = 0.10        # Stop max. 10 % unter aktuellem Kurs
MIN_TAKE_PROFIT_DISTANCE = 0.005

ALLOWED_EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS"}
# Gehebelte / inverse Produkte sind verboten (Erkennung über den Namen)
BANNED_NAME_WORDS = ("2X", "3X", "-1X", "ULTRA", "ULTRAPRO", "LEVERAGED", "INVERSE", "BEAR", "BULL",
                     "DAILY", "VOLATILITY", "VIX")

# --- Wann Claude entscheidet --------------------------------------------------------
LOOP_SECONDS = 60               # Wächter prüft jede Minute
DECISION_INTERVAL_MIN = 60      # Claude: mindestens stündlich eine Entscheidung
DECISION_INTERVAL_MIN_RULES = 5 # Regel-Strategie (gratis): alle 5 Minuten
EVENT_COOLDOWN_MIN = 10         # nach einer Entscheidung mind. 10 Min. Pause für Ereignis-Auslöser
TRIGGER_POSITION_MOVE = 0.02    # Position bewegt sich ±2 % seit letzter Entscheidung
TRIGGER_INDEX_MOVE = 0.0075     # SPY bewegt sich ±0.75 % seit letzter Entscheidung
TRIGGER_WATCH_MOVE = 0.035      # Watchlist-Titel bewegt sich ±3.5 % seit letzter Entscheidung
NEWS_CHECK_MIN = 5              # News zu gehaltenen Titeln alle 5 Min. prüfen
CLOSE_REVIEW_MIN = 20           # 20 Min. vor Börsenschluss: Entscheidung über Nacht-Positionen
MAX_CLAUDE_CALLS_PER_DAY = 20   # Kostenbremse

# Grund-Watchlist; Claude kann eigene Titel ergänzen
CORE_WATCHLIST = [
    # Breite ETFs & Sektoren
    "SPY", "QQQ", "IWM", "DIA", "TLT", "GLD", "SLV", "USO",
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "SMH", "XBI", "ARKK",
    # Liquide Einzeltitel
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX", "CRM",
    "JPM", "BAC", "V", "LLY", "UNH", "XOM", "COST", "WMT", "PLTR", "COIN", "MU", "INTC",
    "UBER", "SHOP", "BA", "DIS", "NKE",
]
MAX_WATCHLIST_EXTRA = 25
BENCHMARK = "SPY"

# --- Claude ----------------------------------------------------------------------
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
CLAUDE_MAX_TOKENS = 8000

# --- Pfade -----------------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("BOT_DATA_DIR", ROOT)   # für Tests umlenkbar
STATE_FILE = os.path.join(DATA_DIR, "state", "state.json")
JOURNAL_DIR = os.path.join(DATA_DIR, "journal")
PROMPT_FILE = os.path.join(ROOT, "prompts", "system.md")
