# Trading

Automatisierter Python-Dienst für Paper-Trading über Alpaca auf einem Debian-Server.

## Setup
1. Virtuelles Environment aktivieren
2. `pip install -e ".[dev]"`
3. `cp .env.example .env && chmod 600 .env` (API-Keys eintragen)

## Befehle (v0.1)
- `trading account` – Kontostand & Buying Power prüfen
- `trading clock` – US-Marktstatus abfragen
