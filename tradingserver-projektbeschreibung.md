# Projektbeschreibung: Trading (Aktualisierte Spezifikation – Stand v0.6.0)

Diese Spezifikation beschreibt die Architektur und den aktuellen Ausbaustand des `trading`-Dienstes auf dem Debian-Server sowie die verbindliche Planung für die nächsten Ausbaustufen.

## 1. Zweck & Leitprinzipien

`trading` ist ein asynchroner Python-Dienst, der dauerhaft (24/7) als `systemd`-Service auf einem Debian-Server läuft. Er empfängt Echtzeit-Marktdaten, führt mehrere isolierte Handelsstrategien mit eigenen virtuellen Budgets parallel aus und stellt eine token-gesicherte REST-API für Monitoring und App-Steuerung bereit.

**Leitprinzipien:**
- **Ein-Prozess-Architektur:** Marktdaten-Stream, `trade_updates`-Stream und eingebetteter FastAPI-Server laufen gemeinsam in einer `asyncio`-Ereignisschleife unter einem einzigen `systemd`-Dienst (`trading.service`).
- **Isolierte Strategie-Wallets:** Jede Strategie-Instanz besitzt ein eigenes virtuelles Budget, eigene Positionsbestände und eigene Performance-Kennzahlen in SQLite, unabhängig vom Gesamtdepot.
- **Strikte Schichtentrennung:** `TradingController` kapselt die gesamte Geschäftslogik; CLI (`typer`) und REST-API (`FastAPI`) greifen ausschließlich auf dieselbe Service-Schicht zu.
- **Fokus auf reale Daten & Live-Auswertung:** Statt lokaler Broker-Simulationen arbeitet der Dienst direkt gegen Alpaca Paper Trading und wertet jede Strategie anhand echter Live-Trades statistisch aus („Live-Backtest“).
- **Saubere Versionierung & Sicherheit:** Git-Verwaltung mit Tags (`v0.1.0` bis `v0.6.0`), strikte `.gitignore` und lokale `.env` (`chmod 600`) für Alpaca-Keys und `API_TOKEN`.

## 2. Technische Festlegungen

| Thema | Festlegung |
| :--- | :--- |
| **Projektpfad & Paket** | `~/trading/`, Paketname `trading`, CLI-Befehl `trading` |
| **Sprache & Laufzeit** | Python 3.13, virtuelle Umgebung (`.venv`), Debian `systemd`-Dienst |
| **Broker** | Alpaca Paper Trading (`https://paper-api.alpaca.markets`) |
| **Marktdaten** | Alpaca Data REST (`https://data.alpaca.markets`) & IEX-WebSocket (`wss://stream.data.alpaca.markets/v2/iex`) |
| **Order-Updates** | Alpaca Trading-WebSocket (`wss://paper-api.alpaca.markets/stream`) statt REST-Polling |
| **Datenbank** | SQLite (`data/trading.db`) im WAL-Modus (`PRAGMA journal_mode=WAL;`, `busy_timeout = 5000`) |
| **Konfiguration** | `pydantic-settings` (`.env`) und `tomllib` (`config.toml`) |
| **CLI & API** | `typer` (CLI) sowie eingebettetes `FastAPI` + `uvicorn` auf `127.0.0.1:8000` |
| **Authentifizierung** | `API_TOKEN` in `.env` als HTTP-Bearer-Token (`hmac.compare_digest`) |
| **Zeitrahmen** | Minutenkerzen (`bars`), zeitstempelbasiert (berücksichtigt IEX-Datenlücken) |

## 3. Architektur & Projektstruktur

### Komponenten
1. **`AlpacaRest` (`alpaca_rest.py`):** Asynchroner `httpx`-Client für Account, Clock, Positionen, Orders, Quotes, Order-Platzierung/-Stornierung sowie historische Minutenkerzen.
2. **`AlpacaStream` (`alpaca_stream.py`):** WebSocket-Client für Live-Minutenkerzen (`bars`) mit automatischem Reconnect und exponentiellem Backoff.
3. **`AlpacaTradeStream` (`trade_stream.py`):** Zweiter WebSocket für `trade_updates` (Echtzeit-Fills, Teilausführungen, Stornos) inkl. Verbuchung auf die virtuellen Strategie-Wallets.
4. **`Strategy` & Registry (`strategy.py`, `strategies/registry.py`):** Basisklasse (`on_bar`) mit Decorator-Registrierung (`@register_strategy`), sodass beliebig viele Strategie-Instanzen per `config.toml` konfiguriert werden können.
5. **`Runner` (`runner.py`):** Bewertet eingehende Kerzen für alle in SQLite aktivierten Strategien, prüft Marktzeiten, Soft-Halt, offene Orders, Positionslimits sowie das jeweilige Strategie-Budget und sendet Orders mit eindeutiger `client_order_id` (`<strategy_id>__<symbol>__<ts>__<rand>`).
6. **`BudgetController` (`budget_controller.py`):** Optionales Rebalancing (`[budget_controller] enabled = true`), das nach geschlossenen Trades das Gesamtkapital proportional nach `target_pct` auf alle aktiven Strategien umverteilt.
7. **`TradingController` (`controller.py`):** Zentrale Service-Schicht für CLI und REST-API.
8. **`TradingStore` (`store.py`):** SQLite-Persistenzschicht im WAL-Modus.
9. **`API` (`api.py`):** Eingebettete FastAPI-Anwendung mit OpenAPI-Dokumentation (`/docs`) und Bearer-Auth für die spätere Flutter-App.

### Aktuelle Projektstruktur (`v0.6.0`)

```text
~/trading/
├── .env                  # Lokale Secrets (ALPACA_API_KEY, ALPACA_API_SECRET, API_TOKEN), chmod 600
├── .env.example          # Vorlage ohne echte Keys (im Git)
├── .gitignore            # Schließt .env, .venv/, data/, logs/, *.db* aus
├── pyproject.toml        # Paket-Metadaten & Abhängigkeiten (v0.6.0)
├── config.toml           # Strategien, Budgets, API-Einstellungen (im Git)
├── README.md             # Setup- und Betriebsanleitung
├── CHANGELOG.md          # Änderungshistorie pro Version
├── deploy/
│   └── trading.service   # systemd-Unit (Restart=on-failure)
├── data/                 # SQLite-Datenbank (data/trading.db)
├── logs/                 # Rotierende Logdateien
├── tests/                # Automatisierte Pytest-Suite (16 Tests)
└── src/trading/
    ├── __init__.py
    ├── config.py
    ├── models.py
    ├── logging_setup.py
    ├── alpaca_rest.py
    ├── alpaca_stream.py
    ├── trade_stream.py
    ├── strategy.py
    ├── strategies/
    │   ├── __init__.py
    │   ├── registry.py
    │   └── sma_cross.py
    ├── runner.py
    ├── budget_controller.py
    ├── store.py
    ├── controller.py
    ├── api.py
    └── cli.py