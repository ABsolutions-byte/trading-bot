# Trading-Bot (Paper Trading)

Ein Daytrading-Bot für ein **Alpaca-Testkonto mit 2'500 USD Spielgeld**. Er läuft vollständig auf GitHub Actions – dein Computer muss nicht eingeschaltet sein.

## So funktioniert er

- **Wächter:** Während der US-Börsenzeit (15:30–22:00 Uhr Schweizer Zeit) prüft er jede Minute Kurse, Stop-Loss, Kursziele und News.
- **Gehirn:** entscheidet über Käufe und Verkäufe
  - **Regel-Strategie** (Standard, gratis): Intraday-Momentum mit Marktfilter, alle 5 Minuten. Stop 1.5 %, Ziel 3 %, abends wird glattgestellt.
  - **Claude** (optional, mit `ANTHROPIC_API_KEY`): mindestens stündlich und sofort bei Ereignissen (starke Kursbewegung, News, ausgelöster Stop, kurz vor Börsenschluss). Höchstens 20 Entscheidungen pro Tag.
- **Harte Regeln im Code** – egal, was das Gehirn will (Profil «aggressiv», Standard):
  - max. 35 % des Kontos pro Position, max. 6 Positionen, mind. 5 % Cash, **kein Hebel**
  - keine gehebelten/inversen ETFs, keine Penny Stocks, keine Leerverkäufe
  - jede Position hat einen Stop-Loss, Stops werden nur nach oben verschoben
  - Tagesverlust −8 % → keine neuen Käufe bis morgen
  - Konto −25 % vom Start → alles verkaufen, Bot stoppt
  - Profil «normal» (25 % / 8 Positionen / −5 % / −15 %) über die GitHub-Variable `RISK_PROFILE=normal`
- **Journal:** Jede Entscheidung mit Begründung landet in `journal/JJJJ-MM-TT.md`, alle Trades in `journal/trades.csv`, der Kontoverlauf gegenüber SPY in `journal/equity.csv`.

## Einrichtung (einmalig, ca. 15 Minuten)

1. **Alpaca-Testkonto:** Auf [alpaca.markets](https://alpaca.markets) mit E-Mail registrieren, oben links auf **Paper** wechseln.
2. **Kontostand setzen:** Im Paper-Dashboard das Konto zurücksetzen (*Reset Account*) und **2500** USD eintragen. Der Bot startet nur, wenn das Konto zwischen 2'250 und 2'750 USD liegt.
3. **API-Schlüssel erstellen:** Im Paper-Dashboard unter *API Keys* → *Generate New Keys*. Schlüssel-ID und Secret kopieren (das Secret wird nur einmal angezeigt).
4. **In GitHub hinterlegen:** im Repo unter *Settings → Secrets and variables → Actions → New repository secret*:
   - `ALPACA_API_KEY` = Schlüssel-ID
   - `ALPACA_SECRET_KEY` = Secret
   - optional später `ANTHROPIC_API_KEY`, damit Claude entscheidet
5. **Testen:** *Actions → Trading-Bot → Run workflow*, «Trockenlauf» ankreuzen, Laufzeit `3`. Während der Börsenzeit sollte im Log «Start – Gehirn: Regeln …» erscheinen.
6. **Fertig.** Ab dann startet der Bot an jedem Handelstag automatisch.

## Bedienung

| Was | Wie |
|---|---|
| Bot pausieren | *Actions → Trading-Bot → ⋯ → Disable workflow* |
| Risiko auf «normal» | *Settings → Secrets and variables → Actions → Variables*: `RISK_PROFILE` = `normal` |
| Claude statt Regeln | Secret `ANTHROPIC_API_KEY` anlegen (oder Variable `BRAIN` = `claude`) |
| Günstigeres Modell | Variable `CLAUDE_MODEL`, z. B. `claude-haiku-5-5` oder `claude-sonnet-5-5` |
| Nach Notstopp weitermachen | In `state/state.json` `"halted": false` setzen |
| Neu anfangen | Alpaca-Konto zurücksetzen und `state/state.json` löschen |

## Lokal testen (ohne Konto)

```bash
pip install -r requirements.txt
python -m pytest -q                                          # Tests
BOT_DATA_DIR=/tmp/sim python -m bot.main --offline --loop-minutes 1   # simulierter Handelstag
```

## Grenzen

- GitHub startet geplante Läufe manchmal einige Minuten verspätet. Pro Stunde kann es daher eine kurze Lücke geben, in der niemand überwacht.
- Kurse kommen vom kostenlosen IEX-Feed und können leicht vom Gesamtmarkt abweichen.
- Bei Paper Trading gibt es keine echten Gebühren, keinen Slippage-Effekt und keine Steuern. Im echten Handel wären die Ergebnisse schlechter.
- Vergangene oder simulierte Gewinne sind kein Versprechen für die Zukunft. Das hier ist ein Experiment und keine Anlageberatung.
