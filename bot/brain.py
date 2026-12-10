"""Claude trifft die Entscheidungen über die Anthropic-API."""
import time

from . import config as C

DECISION_TOOL = {
    "name": "submit_decisions",
    "description": "Die aktuellen Handelsentscheidungen einreichen.",
    "input_schema": {
        "type": "object",
        "properties": {
            "analysis": {"type": "string",
                         "description": "Deine Überlegungen zu Markt, Depot und Setups (zuerst ausfüllen)."},
            "market_view": {"type": "string", "description": "Marktlage in 1–2 Sätzen."},
            "orders": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string"},
                        "action": {"type": "string", "enum": ["buy", "sell"]},
                        "amount_usd": {"type": "number", "description": "Nur bei buy: Betrag in USD."},
                        "sell_fraction": {"type": "number",
                                          "description": "Nur bei sell: Anteil der Position, 0–1 (1 = alles)."},
                        "stop_price": {"type": "number", "description": "Nur bei buy: Stop-Loss-Kurs."},
                        "take_profit": {"type": "number", "description": "Nur bei buy: optionales Kursziel."},
                        "reason": {"type": "string"},
                    },
                    "required": ["symbol", "action", "reason"],
                },
            },
            "exit_updates": {
                "type": "array",
                "description": "Stops nachziehen und/oder Kursziele ändern für bestehende Positionen.",
                "items": {"type": "object",
                          "properties": {"symbol": {"type": "string"},
                                         "stop_price": {"type": "number"},
                                         "take_profit": {"type": ["number", "null"]}},
                          "required": ["symbol"]},
            },
            "watchlist_add": {"type": "array", "items": {"type": "string"}},
            "watchlist_remove": {"type": "array", "items": {"type": "string"}},
            "notes": {"type": "string",
                      "description": "Was du dir für den nächsten Aufruf merken willst (Pläne, Beobachtungen)."},
        },
        "required": ["analysis", "market_view", "orders", "notes"],
    },
}


class ClaudeBrain:
    name = "Claude"

    def __init__(self, model=None):
        import anthropic  # erst hier, damit Offline-Tests ohne API-Schlüssel laufen
        self.client = anthropic.Anthropic()
        self.model = model or C.CLAUDE_MODEL

    def decide(self, system_prompt, context, data=None):
        last_err = None
        for attempt in range(3):
            try:
                msg = self.client.messages.create(
                    model=self.model,
                    max_tokens=C.CLAUDE_MAX_TOKENS,
                    system=system_prompt,
                    tools=[DECISION_TOOL],
                    tool_choice={"type": "tool", "name": "submit_decisions"},
                    messages=[{"role": "user", "content": context}],
                )
                for block in msg.content:
                    if block.type == "tool_use" and block.name == "submit_decisions":
                        decision = dict(block.input)
                        decision["_usage"] = {"input_tokens": msg.usage.input_tokens,
                                              "output_tokens": msg.usage.output_tokens,
                                              "model": self.model}
                        return decision
                last_err = RuntimeError("Antwort ohne Entscheidung")
            except Exception as e:  # noqa: BLE001 – Netzwerk/API-Fehler -> erneut versuchen
                last_err = e
            time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"Claude nicht erreichbar: {last_err}")
