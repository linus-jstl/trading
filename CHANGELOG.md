# Changelog

## [0.1.0] - Grundgerüst
- Projektstruktur, Git-Setup und `.env`-Absicherung
- Konfigurations-Validierung (`pydantic-settings` + `config.toml`)
- Asynchroner `AlpacaRest`-Client mit Retry-Logik
- CLI-Befehle `account` und `clock` über `TradingController`

## [0.2.0] - Echtzeit-Marktdaten (IEX-Stream)
- Datenmodelle (`Bar`, `Quote`) mit UTC-Zeitstempel-Normalisierung (`models.py`)
- Asynchroner `AlpacaStream`-Client mit Authentifizierung, Abo und exponentiellem Reconnect (`alpaca_stream.py`)
- CLI-Befehl `trading stream` zur Live-Anzeige eingehender Minutenkerzen
- Automatisierte Unit-Tests für Bar-Parsing und Reconnect-Logik (`tests/test_stream.py`)

## [0.3.0] - Strategie-Schnittstelle, Runner & Orderausführung
- Datenmodelle (`Signal`, `Position`, `Order`) ergänzt (`models.py`)
- `AlpacaRest` um Positions-, Order-, Quote-Abfragen und Market-Orders erweitert (`alpaca_rest.py`)
- Abstrakte Basisklasse `Strategy` sowie Referenzstrategie `SmaCrossStrategy` (`strategy.py`, `strategies/sma_cross.py`)
- `Runner` mit Marktzeitprüfung, Positions-/Order-Sync, Short-Schutz und Risikolimits (`runner.py`)
- CLI-Befehle `positions`, `orders`, `quote`, `order` und `run` ergänzt (`cli.py`)
- Automatisierte Unit-Tests für Runner-Risikoregeln und SMA-Crossover (`tests/test_runner.py`)

## [0.4.0] - SQLite-Persistenz (WAL), Soft-Halt, Trade-Updates & systemd
- SQLite-Store im WAL-Modus mit `busy_timeout` für Signale, Orders, Events und Bot-Zustand (`store.py`)
- Echtzeit-WebSocket `AlpacaTradeStream` für `trade_updates` (`trade_stream.py`)
- Soft-Halt-Unterstützung (`halt` storniert offene Orders, Stream läuft warm weiter; `resume` gibt Trading frei)
- CLI-Befehle `status`, `halt`, `resume` und `events` ergänzt (`cli.py`)
- `systemd`-Unit-Datei (`deploy/trading.service`) mit `Restart=on-failure` für den 24/7-Betrieb
