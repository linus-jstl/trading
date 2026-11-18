# Projektbeschreibung: TradingServer (`trading`)

Diese Spezifikation beschreibt den Aufbau, den aktuellen Ausbaustand (**Version 0.6.0**) sowie die verbindliche Planung für die nächsten Ausbaustufen des `trading`-Dienstes auf einem Debian-Server.

## 1. Zweck & Leitprinzipien

`trading` ist ein asynchroner Python-Dienst, der dauerhaft (24/7) als `systemd`-Service auf einem Debian-Server läuft. Er empfängt Echtzeit-Marktdaten über Alpaca, führt mehrere isolierte Handelsstrategien mit eigenen virtuellen Budgets parallel aus und stellt eine token-gesicherte REST-API für Monitoring und App-Steuerung bereit. Echtes Kapital ist im Paper-Trading-Betrieb nicht beteiligt.

**Leitprinzipien für die Umsetzung:**

- **Ein-Prozess-Architektur:** Marktdaten-Stream, `trade_updates`-Stream und eingebetteter FastAPI-Server laufen gemeinsam in einer `asyncio`-Ereignisschleife unter einem einzigen `systemd`-Dienst (`trading.service`).
- **Isolierte Strategie-Wallets:** Jede Strategie-Instanz besitzt ein eigenes virtuelles Budget, eigene Positionsbestände und eigene Performance-Kennzahlen in SQLite, unabhängig vom Gesamtdepot.
- **Strikte Schichtentrennung:** `TradingController` kapselt die gesamte Geschäftslogik; CLI (`typer`) und REST-API (`FastAPI`) greifen ausschließlich auf dieselbe Service-Schicht zu.
- **Fokus auf reale Daten & Live-Auswertung:** Statt lokaler Broker-Simulationen arbeitet der Dienst direkt gegen Alpaca Paper Trading und wertet jede Strategie anhand echter Live-Trades statistisch aus („Live-Backtest“).
- **Saubere Versionierung & Sicherheit:** Das gesamte Projekt wird in Git verwaltet, über Tags (`v0.1.0`, `v0.2.0`, …) festgehalten und schützt sensible Zugangsdaten lokal über `.env` (`chmod 600`) sowie `.gitignore`.

## 2. Geltungsbereich & Ausbaustand

### Bereits umgesetzt (v0.1.0 – v0.6.0)

- **Broker & Marktdaten:** Alpaca Paper Trading (REST & WebSockets), Live-Minutenkerzen über IEX (`bars`) sowie Echtzeit-Order-Updates (`trade_updates`) statt REST-Polling.
- **Multi-Strategie-Engine:** Strategie-Registry (`@register_strategy`), beliebig viele Strategie-Instanzen per `config.toml` sowie Live-Aktivieren und -Deaktivieren einzelner Strategien in SQLite.
- **Virtuelle Wallets & Rebalancing:** Isolierte Kaufkraft, Cash-Reservierung, Positionslisten und optionales automatisches Prozent-Rebalancing (`BudgetController`) pro Strategie.
- **Eingebettete REST-API:** Token-geschützte FastAPI-Schnittstelle (`API_TOKEN` als Bearer-Token) auf `127.0.0.1:8000` inkl. OpenAPI-Dokumentation (`/docs`) für die spätere Flutter-App.
- **Dauerbetrieb & Administration:** SQLite im WAL-Modus, Soft-Halt (Not-Aus), rotierende Logdateien, CLI (`typer`) und `systemd`-Unit (`trading.service`).

### Geplante nächste Ausbaustufen

- **Historische Kerzen & Warm-up (v0.7.0):** Speicherung historischer und live empfangener Minutenkerzen in SQLite sowie automatisches Befüllen der Strategie-Historie beim Start.
- **Live-Testing & Strategie-Performance (v0.8.0):** Erfassung abgeschlossener Trades und periodischer Equity-Snapshots pro Strategie zur Berechnung von Live-Backtest-Kennzahlen.
- **Weitere Asset-Klassen (v0.9.0):** Erweiterung auf 24/7-handelbare Assets wie Krypto (inkl. Bruchteilsstückzahlen und flexibler Marktzeiten-Steuerung).
- **Flutter-App (v1.0.0):** Mobile/Desktop-Oberfläche zur Live-Überwachung und Steuerung über die bestehende REST-API.

### Bewusst ausgeklammerte oder zurückgestellte Punkte

- **Optionale Risikoregeln (Vormerkung):** Tagesverlustgrenzen (`max_daily_loss`) werden nicht verpflichtend global eingebaut, sondern bei Bedarf später als optionale Einstellung für einzelne Strategien ergänzt.
- **Eigener `PaperBroker` (verworfen):** Entfällt, da Alpaca Paper Trading bereits realistische Orderausführungen und `trade_updates` liefert und die Strategie-Auswertung über v0.8.0 direkt darauf aufbaut.
- **Weitere Broker (zurückgestellt):** Anbindungen an weitere Broker wie Trading 212 sind vorerst nicht vorgesehen.

## 3. Technische Festlegungen

| Thema | Festlegung |
| :--- | :--- |
| **Projektpfad & Paket** | `~/trading/`, Paketname `trading`, CLI-Befehl `trading` |
| **Sprache & Laufzeit** | Python 3.13, virtuelle Umgebung (`.venv`), Debian `systemd`-Dienst |
| **Versionsverwaltung** | Git mit sauberen Commits, `CHANGELOG.md` und Versions-Tags (`v0.1.0` – `v0.6.0`) |
| **Broker** | Alpaca Paper Trading (`https://paper-api.alpaca.markets`) |
| **Marktdaten** | Alpaca Data REST (`https://data.alpaca.markets`) & IEX-WebSocket (`wss://stream.data.alpaca.markets/v2/iex`) |
| **Order-Updates** | Alpaca Trading-WebSocket (`wss://paper-api.alpaca.markets/stream`) |
| **Datenbank** | SQLite (`data/trading.db`) im WAL-Modus (`PRAGMA journal_mode=WAL;`, `busy_timeout = 5000`) |
| **Konfiguration** | `pydantic-settings` (`.env`) und `tomllib` (`config.toml`) |
| **CLI & API** | `typer` (CLI) sowie eingebettetes `FastAPI` + `uvicorn` auf `127.0.0.1:8000` |
| **Zugangsdaten** | `.env` mit Dateiberechtigung `600` (`ALPACA_API_KEY`, `ALPACA_API_SECRET`, `API_TOKEN`), ausgeschlossen in `.gitignore` |
| **Authentifizierung API** | HTTP-Bearer-Token (`hmac.compare_digest`), öffentlich ist nur `GET /health` |
| **Zeitrahmen** | Minutenkerzen (`bars`), zeitstempelbasiert (berücksichtigt IEX-Datenlücken) |
| **Logging** | Rotierende Logdateien unter `logs/` (in `.gitignore`) + `journald` über `systemd` |

## 4. Architektur & Projektstruktur

Der Dienst läuft als einzelner Python-Prozess mit einer `asyncio`-Ereignisschleife. Alle Steuerungsbefehle laufen gebündelt über `TradingController`, sodass CLI und REST-API identische Geschäftslogik verwenden.

### Komponenten

1. **`AlpacaRest` (`alpaca_rest.py`):** Asynchroner `httpx`-Client für Account, Clock, Positionen, Orders, Quotes, Order-Platzierung/-Stornierung sowie historische Minutenkerzen. Behandelt Timeouts, HTTP-Fehler und Rate Limits (`HTTP 429`).
2. **`AlpacaStream` (`alpaca_stream.py`):** WebSocket-Client für Live-Minutenkerzen (`bars`) mit automatischem Reconnect und exponentiellem Backoff.
3. **`AlpacaTradeStream` (`trade_stream.py`):** Zweiter WebSocket für `trade_updates` (Echtzeit-Fills, Teilausführungen, Stornos) inkl. Verbuchung auf die virtuellen Strategie-Wallets.
4. **`Strategy` & Registry (`strategy.py`, `strategies/registry.py`):** Zustandslose Basisklasse (`on_bar`) mit Decorator-Registrierung (`@register_strategy`), sodass beliebig viele Strategie-Instanzen per `config.toml` konfiguriert werden können.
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
```

## 5. Datenmodell & Datenbank (SQLite im WAL-Modus)

Alle internen Datenmodelle sind Python-`dataclass`-Objekte mit Zeitstempeln in UTC (`Bar`, `Quote`, `Signal`, `Order`, `Position`).

### Bestehende Tabellen (`v0.6.0`)

- **`bot_state`:** Globaler Steuerungszustand (`halted`, `halt_reason`).
- **`strategy_wallets`:** Virtuelles Konto je Strategie (`strategy_id`, `strategy_type`, `enabled`, `allocated_budget`, `available_cash`, `reserved_cash`, `realized_pl`, `target_pct`).
- **`strategy_positions`:** Isolierter Positionsbestand je Strategie und Symbol (`strategy_id`, `symbol`, `qty`, `avg_entry_price`).
- **`orders`:** Alle Orders inkl. `strategy_id`, `client_order_id`, Status, Menge, Fill-Preis und Cash-Reservierung.
- **`signals`:** Protokoll aller erzeugten Handelssignale (`BUY`, `SELL`, `HOLD`) inklusive Begründung.
- **`events`:** Chronologisches System- und Audit-Protokoll (Start, Stop, Soft-Halt, Rebalancing, Fehler).

### Geplante Erweiterungen

- **`bars_history` (ab v0.7.0):** Speichert historische und live empfangene Minutenkerzen (`symbol`, `timestamp`, `open`, `high`, `low`, `close`, `volume`, `source`) eindeutig indiziert nach `(symbol, timestamp)`. Ermöglicht sofortiges Indikator-Warm-up beim Serverstart und lokale Auswertungen.
- **`strategy_trades` & `strategy_snapshots` (ab v0.8.0):** Speichert abgeschlossene Roundtrip-Trades (Entry/Exit-Preis, Haltedauer, Nettogewinn/-verlust) sowie regelmäßige Equity-Snapshots pro Strategie für Live-Performance-Analysen.

## 6. Ablauf & Betriebsverhalten

### Startsequenz

1. `.env` und `config.toml` laden und über `pydantic` validieren. Bei Fehlern sofortiger Abbruch mit Exit-Code $\neq 0$.
2. Rotierendes Logging initialisieren.
3. SQLite-Datenbank im WAL-Modus öffnen, Schema anlegen/migrieren und `strategy_wallets` mit `config.toml` synchronisieren.
4. Verbindungstest per REST (`GET /v2/account`) und Initialisierung des `BudgetController` (falls aktiviert).
5. *(Ab v0.7.0)* Historische Minutenkerzen aus `bars_history` und Alpaca Data REST laden und aktive Strategien im Warm-up-Modus befüllen.
6. WebSockets (`bars` und `trade_updates`) verbinden, authentifizieren und abonnieren.
7. `Runner`-Schleife sowie eingebetteten FastAPI-Server (`uvicorn`) parallel starten.

### Verarbeitung einer Minutenkerze

1. Der Datenstream liefert eine abgeschlossene `Bar` (ab v0.7.0 wird sie zusätzlich in `bars_history` gespeichert).
2. Prüfung auf **Soft-Halt** und **Marktzeiten**: Ist der Halt-Marker gesetzt oder der Markt geschlossen, aktualisieren die Strategien ihre internen Indikatoren, lösen aber keine Orders aus.
3. Jede in SQLite aktivierte Strategie (`enabled = true`) bewertet die Kerze anhand ihres eigenen Positionsbestands und gibt ein `Signal` (`BUY`, `SELL`, `HOLD`) zurück.
4. Bei `BUY` oder `SELL` prüft der `Runner` offene Orders (`pending`), Positionslimits sowie die verfügbare virtuelle Kaufkraft (`available_cash`) der jeweiligen Strategie.
5. Bei Freigabe reserviert der `Store` die Kaufkraft und sendet über `AlpacaRest` eine Market-Order mit eindeutiger `client_order_id`.
6. Der `AlpacaTradeStream` empfängt die Ausführungsbestätigung (`fill`) asynchron, aktualisiert Wallet, Positionen sowie (ab v0.8.0) `strategy_trades` und stößt bei aktivem `BudgetController` nach geschlossenen Trades das Rebalancing an.

> **Hinweis zur IEX-Datenqualität:** Im kostenlosen Alpaca-Tarif stammen sowohl Live-Daten als auch historische Abfragen jüngerer Kerzen von der Börse IEX (ca. 2–3 % des US-Gesamtvolumens). Bei weniger liquiden Aktien entstehen Minuten ohne Trades und damit ohne Kerzen. Strategien arbeiten deshalb zeitstempelbasiert und setzen keine lückenlose 60-Sekunden-Taktung voraus.

## 7. Risiko, Sicherheit & Fehlerbehandlung

- **Secrets-Hygiene:** API-Keys und `API_TOKEN` liegen ausschließlich in `.env` (`chmod 600`) und werden niemals in Logs oder im Git-Repository gespeichert.
- **Paper-Pflicht:** Die REST-Basis-URL (`https://paper-api.alpaca.markets`) ist fest verdrahtet.
- **Isolierte Strategie-Budgets:** Keine Strategie kann mehr Kapital einsetzen, als ihrem virtuellen Wallet zugewiesen ist (`available_cash`), noch mehr Stücke verkaufen, als ihre eigene `strategy_positions`-Tabelle hält.
- **Soft-Halt (Not-Aus):** Über CLI (`trading halt`) oder REST-API (`POST /api/v1/bot/halt`) werden alle offenen Orders bei Alpaca storniert und `halted = true` in SQLite gespeichert. Der Prozess läuft weiter, hält Indikatoren aktuell und nimmt erst nach `resume` wieder Orders auf.
- **REST- & Stream-Resilienz:** `HTTP 5xx` und Timeouts werden bis zu 3-mal mit exponentiellem Backoff wiederholt; `HTTP 429` wertet den `Retry-After`-Header aus; WebSockets verbinden sich bei Abbrüchen automatisch neu.
- **Systemd-Neustartverhalten:** `Restart=on-failure` startet den Dienst bei unerwarteten Abstürzen (Exit-Code $\neq 0$) automatisch neu.

## 8. Schnittstellen (CLI & REST-API)

### CLI-Befehle (`trading <befehl>`)

| Befehl | Funktion |
| :--- | :--- |
| `account` | Zeigt Kontostand, Buying Power und Status des Paper-Accounts |
| `clock` | Zeigt Marktstatus (offen/geschlossen) und nächste Öffnungszeit |
| `positions` | Listet aktuelle offene Positionen bei Alpaca |
| `orders [--open]` | Zeigt Orders an |
| `quote SYMBOL` | Ruft den aktuellen Quote per REST ab |
| `order SYMBOL SIDE QTY` | Sendet eine manuelle Test-Market-Order (`buy` / `sell`) |
| `strategies` | Listet alle konfigurierten Strategien inkl. Status, Wallet und Positionen |
| `budget STRATEGY_ID AMOUNT` | Passt das virtuelle Budget einer Strategie manuell an |
| `rebalance` | Führt das proportionale Budget-Rebalancing manuell aus |
| `stream` | Testet den Live-Marktdatenstream im Vordergrund |
| `run` | Startet `Runner` + eingebettete REST-API (Standard für `systemd`) |
| `halt` | Not-Aus: Storniert offene Orders und pausiert das Trading |
| `resume` | Hebt den Halt-Zustand wieder auf |
| `events [--limit N]` | Zeigt die letzten Einträge aus der `events`-Tabelle |

### REST-API-Endpunkte (`http://127.0.0.1:8000`)

- **System & Steuerung:** `GET /health` (ohne Auth), `GET /api/v1/status`, `POST /api/v1/bot/halt`, `POST /api/v1/bot/resume`
- **Broker & Orders:** `GET /api/v1/account`, `GET /api/v1/clock`, `GET /api/v1/positions`, `GET /api/v1/orders`, `POST /api/v1/orders`
- **Strategien & Budgets:** `GET /api/v1/strategies`, `PATCH /api/v1/strategies/{id}/budget`, `PATCH /api/v1/strategies/{id}/enabled`, `POST /api/v1/strategies/rebalance`
- **Protokolle:** `GET /api/v1/events`, `GET /api/v1/signals`

## 9. Entwicklungs-Roadmap

### Abgeschlossene Versionen

- **v0.1.0 – v0.4.0:** Projektbasis, Git- & Secrets-Hygiene, Alpaca REST & IEX-Stream, `AlpacaTradeStream`, SQLite WAL-Store, Soft-Halt, `systemd`-Dauerbetrieb.
- **v0.5.0:** Multi-Strategie-Registry (`@register_strategy`), isolierte Strategie-Wallets & -Positionen, proportionales Budget-Rebalancing (`BudgetController`).
- **v0.6.0:** Eingebetteter FastAPI-Server mit Bearer-Token-Auth, Live-Strategy-Toggle in SQLite, vollständige REST-Endpunkte & OpenAPI-Docs (`/docs`).

### Geplante nächste Versionen

- **v0.7.0 – Historische Kerzen & Warm-up:**
  - Abruf historischer Minutenkerzen über Alpaca Data REST (`/v2/stocks/bars`, `feed=iex`).
  - Persistierung historischer sowie eingehender Live-Kerzen in `bars_history` (SQLite).
  - Automatisches Warm-up aller aktiven Strategien beim Serverstart (ohne Orderauslösung während der Initialisierung), damit Indikatoren wie gleitende Durchschnitte sofort einsatzbereit sind.
  - CLI-Befehl `trading backfill` zum manuellen Nachladen historischer Zeiträume.
- **v0.8.0 – Live-Testing & Strategie-Performance-Statistiken:**
  - Aufzeichnung abgeschlossener Roundtrip-Trades (`strategy_trades`) sowie periodischer Equity-Snapshots (`strategy_snapshots`) pro Strategie-Wallet.
  - Berechnung zentraler Kennzahlen pro Strategie: Gesamtrendite (`%` & `$`), Win-Rate, Anzahl Trades, durchschnittlicher Gewinn/Verlust, Profit-Factor und Maximaler Drawdown (MDD).
  - Bereitstellung über CLI (`trading performance`) und REST-API (`GET /api/v1/strategies/{id}/performance` inkl. Equity-Kurve für Charts).
- **v0.9.0 – Weitere Asset-Klassen (Krypto 24/7):**
  - Unterstützung von Krypto-Paaren (z. B. `BTC/USD`, `ETH/USD`) über den Alpaca-Krypto-Stream.
  - Umstellung der Order- und Positionsmengen auf `float` (Fractional Quantities) sowie strategiebezogene Steuerung der Handelszeiten (`market_hours_only = false` für 24/7-Assets).
- **v1.0.0 – Flutter-App:**
  - Anbindung der mobilen/Desktop-Flutter-App an die bestehende FastAPI-Schnittstelle (Live-Übersicht der Wallets, Performance-Kurven, Strategie-Schalter, Budget-Anpassung und Soft-Halt).