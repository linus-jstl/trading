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
