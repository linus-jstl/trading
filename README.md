# trading – Automatisierter Paper-Trading-Server

Ein asynchroner Python-Dienst für den 24/7-Betrieb auf einem Debian-Server, der Echtzeit-Marktdaten über Alpaca empfängt, mehrere Handelsstrategien mit isolierten virtuellen Budgets parallel ausführt und eine token-gesicherte REST-API zur Steuerung und Überwachung bereitstellt.

> **Hinweis zur Nutzung:** Dieses Repository ist ein **rein privates Projekt**, das ich ausschließlich für den eigenen Einsatz auf meinem persönlichen Server entwickle und betreibe. Es stellt keine Anlageberatung dar und ist produktiv auf **Alpaca Paper Trading** beschränkt.

---

## Funktionen

- **Echtzeit-Marktdaten & Order-Updates:**
  - Empfang von Minutenkerzen (`bars`) über den kostenlosen Alpaca-IEX-WebSocket-Stream inklusive automatischem Reconnect mit exponentiellem Backoff.
  - Separater `trade_updates`-WebSocket für Echtzeit-Meldungen zu Order-Ausführungen (Fills), Teilausführungen und Stornierungen ohne REST-Polling.
- **Multi-Strategie-Engine & Registry:**
  - Paralleler Betrieb beliebig vieler Strategie-Instanzen in einem einzigen Prozess.
  - Neue Strategien werden über den Decorator `@register_strategy("<typ>")` registriert und über `config.toml` mit eigenen Symbolen, Ordergrößen und Parametern konfiguriert.
- **Isolierte virtuelle Strategie-Wallets & Rebalancing:**
  - Jede Strategie-Instanz verwaltet in SQLite ihr eigenes virtuelles Kapital (`allocated_budget`, `available_cash`, `reserved_cash`, `realized_pl`) sowie eigene virtuelle Positionsbestände – selbst wenn mehrere Strategien gleichzeitig dasselbe Symbol handeln.
  - Optionaler `BudgetController` für automatisches oder manuelles prozentuales Rebalancing (`target_pct`) nach geschlossenen Positionen.
- **Risikomanagement & Soft-Halt (Not-Aus):**
  - Orderausführung nur während regulärer US-Handelszeiten (Prüfung über den Alpaca-Clock-Endpunkt).
  - Schutz vor doppelten offenen Orders, Überschreitung von Positionslimits (`max_position_qty`) und unbeabsichtigten Leerverkäufen.
  - **Soft-Halt:** Storniert alle offenen Orders beim Broker und pausiert neue Trades in SQLite, während Datenstreams und Indikatoren im Hintergrund weiterlaufen.
- **Eingebettete FastAPI-REST-Schnittstelle:**
  - Läuft ohne separaten Webserver-Dienst direkt im selben `asyncio`-Prozess (standardmäßig gebunden an `127.0.0.1:8000`).
  - Absicherung aller geschützten Endpunkte per HTTP-Bearer-Token (`API_TOKEN`), inklusive interaktiver OpenAPI-Dokumentation unter `/docs`.
- **SQLite-Persistenz im WAL-Modus:**
  - Parallele Lese- und Schreibzugriffe durch Hintergrunddienst, CLI und REST-API ohne Datenbank-Sperren (`journal_mode=WAL`, `busy_timeout=5000`).

---

## Projektstruktur

```text
trading/
├── .env.example              # Vorlage für API-Keys & API_TOKEN (ohne echte Secrets)
├── config.toml               # Strategien, Budgets, Risiko- und API-Einstellungen
├── pyproject.toml            # Paket-Metadaten, Abhängigkeiten & CLI-Einstiegspunkt
├── CHANGELOG.md              # Versionshistorie
├── deploy/
│   └── trading.service       # systemd-Unit für den 24/7-Hintergrundbetrieb
├── tests/                    # Automatisierte Pytest-Suite
└── src/trading/
    ├── __init__.py
    ├── config.py             # Validierung von .env und config.toml (Pydantic)
    ├── models.py             # Datenmodelle (Bar, Quote, Signal, Order, Position)
    ├── alpaca_rest.py        # Asynchroner REST-Client (Account, Orders, Clock, Quotes)
    ├── alpaca_stream.py      # WebSocket-Client für IEX-Minutenkerzen
    ├── trade_stream.py       # WebSocket-Client für Order-Updates (trade_updates)
    ├── strategy.py           # Abstrakte Strategie-Basisklasse
    ├── strategies/
    │   ├── registry.py       # Strategie-Registry (@register_strategy)
    │   └── sma_cross.py      # Referenzstrategie (SMA-Crossover)
    ├── runner.py             # Kern-Engine für Signalauswertung & Risikoprüfung
    ├── budget_controller.py  # Prozentuales Kapital-Rebalancing zwischen Strategien
    ├── store.py              # SQLite-Persistenzschicht (WAL-Modus)
    ├── controller.py         # Zentrale Service-Schicht für CLI & REST-API
    ├── api.py                # Eingebettete FastAPI-REST-Schnittstelle
    └── cli.py                # Kommandozeilen-Interface (Typer)
```

---

## Installation & Einrichtung

### Voraussetzungen
- Debian/Linux-Server mit **Python 3.11+** (getestet unter Python 3.13)
- Ein kostenloses **Alpaca Paper-Trading-Konto** (API-Key & Secret)

### 1. Repository klonen & virtuelle Umgebung einrichten

```bash
git clone <DEINE_REPO_URL> ~/trading
cd ~/trading

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
```

### 2. Zugangsdaten & API-Token konfigurieren (`.env`)

Kopiere die Vorlage und schütze die Datei vor fremdem Lesezugriff:

```bash
cp .env.example .env
chmod 600 .env
```

Generiere einen zufälligen Bearer-Token für die lokale REST-API und trage deine Alpaca-Keys in `.env` ein:

```bash
python3 -c 'import secrets; print("API_TOKEN=" + secrets.token_urlsafe(32))' >> .env
```

Inhalt der `.env`:

```env
ALPACA_API_KEY=dein_paper_api_key
ALPACA_API_SECRET=dein_paper_api_secret
API_TOKEN=dein_generierter_token_mindestens_16_zeichen
```

### 3. Strategien & Serverparameter anpassen (`config.toml`)

```toml
symbols = ["SPY"]
order_qty = 1
max_position_qty = 10
log_level = "INFO"
log_file = "logs/trading.log"
db_path = "data/trading.db"

[budget_controller]
enabled = false

[api]
enabled = true
host = "127.0.0.1"
port = 8000
cors_origins = ["*"]

[[strategies]]
id = "sma_spy_fast"
type = "sma_cross"
enabled = true
budget = 2500.0
target_pct = 50.0
symbols = ["SPY"]
order_qty = 1
max_position_qty = 5
params = { fast = 10, slow = 30 }

[[strategies]]
id = "sma_qqq_slow"
type = "sma_cross"
enabled = true
budget = 2500.0
target_pct = 50.0
symbols = ["QQQ"]
order_qty = 1
max_position_qty = 5
params = { fast = 20, slow = 60 }
```

---

## Verwendung

### 1. Kommandozeile (CLI)

Alle Befehle stehen nach Aktivieren der virtuellen Umgebung über `trading` zur Verfügung (optional mit `--config /pfad/zur/config.toml`):

#### Betrieb & Not-Aus
```bash
trading run                          # Startet Bot, Streams & REST-API im Vordergrund
trading halt --reason "Wartung"      # Not-Aus: storniert offene Orders & pausiert Trading
trading resume                       # Hebt den Soft-Halt wieder auf
trading events --limit 30            # Zeigt die letzten System- und Audit-Events
```

#### Strategien & Budgets
```bash
trading strategies                   # Zeigt alle Strategie-Wallets, freien Cash, P/L & Positionen
trading budget sma_spy_fast 3000     # Passt das Budget einer Strategie live in SQLite an
trading rebalance                    # Verteilt Gesamtkapital nach target_pct neu
```

#### Broker & Marktdaten
```bash
trading account                      # Zeigt Kontostand, Equity und Buying Power
trading clock                        # Zeigt aktuellen US-Börsenstatus (offen/geschlossen)
trading positions                    # Listet offene Positionen im Alpaca-Depot
trading orders --status open         # Zeigt offene (oder 'closed' / 'all') Orders
trading quote SPY                    # Ruft aktuellen Bid/Ask-Quote per REST ab
trading order SPY buy 1              # Platziert eine manuelle Test-Market-Order
trading stream                       # Testet den Live-IEX-Kerzenstream im Vordergrund
```

---

### 2. Dauerbetrieb als `systemd`-Dienst

Für den 24/7-Betrieb liegt unter `deploy/trading.service` eine vorbereitete Unit-Datei bereit:

```bash
# Benutzername in der Service-Datei eintragen und installieren
sed -i "s/<DEIN_USER>/$(whoami)/g" ~/trading/deploy/trading.service
sudo cp ~/trading/deploy/trading.service /etc/systemd/system/trading.service

sudo systemctl daemon-reload
sudo systemctl enable --now trading.service
```

Dienst überwachen und Logs einsehen:

```bash
sudo systemctl status trading.service
sudo journalctl -u trading.service -f
```

---

### 3. REST-API-Schnittstelle

Sobald `trading run` (bzw. `trading.service`) läuft, ist die REST-API unter `http://127.0.0.1:8000` erreichbar. Alle `/api/v1/*`-Endpunkte erwarten den `API_TOKEN` aus der `.env` im `Authorization`-Header.

#### Beispiel-Aufrufe mit `curl`

```bash
TOKEN=$(grep '^API_TOKEN=' .env | cut -d '=' -f2-)

# Systemstatus & Soft-Halt-Zustand abfragen
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/status

# Alle Strategie-Wallets und virtuellen Positionen abrufen
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/strategies

# Strategie im laufenden Betrieb pausieren oder aktivieren
curl -s -X PATCH \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"enabled": false}' \
  http://127.0.0.1:8000/api/v1/strategies/sma_spy_fast/enabled

# Soft-Halt über die API auslösen
curl -s -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"reason": "Manueller Stopp via API"}' \
  http://127.0.0.1:8000/api/v1/bot/halt
```

#### Übersicht der Endpunkte

| Methode | Pfad | Auth | Beschreibung |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | Nein | Health-Check & laufende Server-Version |
| `GET` | `/docs` | Nein | Interaktive Swagger-/OpenAPI-Dokumentation |
| `GET` | `/api/v1/status` | Ja | Gesamtstatus (Halt, Marktstatus, Equity, offene Positionen) |
| `GET` | `/api/v1/account` | Ja | Alpaca Paper-Account-Details |
| `GET` | `/api/v1/clock` | Ja | US-Marktzeiten & aktueller Börsenstatus |
| `GET` | `/api/v1/positions` | Ja | Offene Broker-Positionen |
| `GET` | `/api/v1/orders` | Ja | Orders filtern (`?status=open\|closed\|all`) |
| `POST` | `/api/v1/orders` | Ja | Manuelle Market-Order absenden (`symbol`, `side`, `qty`) |
| `GET` | `/api/v1/strategies` | Ja | Alle Strategie-Wallets inkl. Budget, P/L und Positionen |
| `PATCH` | `/api/v1/strategies/{id}/budget` | Ja | Dollar-Budget einer Strategie live anpassen |
| `PATCH` | `/api/v1/strategies/{id}/enabled` | Ja | Strategie live aktivieren oder deaktivieren |
| `POST` | `/api/v1/strategies/rebalance` | Ja | Kapital-Rebalancing sofort ausführen |
| `POST` | `/api/v1/bot/halt` | Ja | Soft-Halt aktivieren und offene Orders stornieren |
| `POST` | `/api/v1/bot/resume` | Ja | Soft-Halt aufheben |
| `GET` | `/api/v1/events` | Ja | Letzte System- und Audit-Events (`?limit=30`) |
| `GET` | `/api/v1/signals` | Ja | Letzte erzeugte Handelssignale (`?limit=30`) |

*(Für den Zugriff auf `/docs` von einem anderen Rechner im lokalen Netz bietet sich ein SSH-Tunnel an: `ssh -L 8000:127.0.0.1:8000 <user>@<server>`.)*

---

## Eigene Strategien hinzufügen

1. Neue Klasse in `src/trading/strategies/` anlegen, von `Strategy` erben und mit `@register_strategy("<typ>")` registrieren:

```python
from trading.models import Bar, Signal
from trading.strategies.registry import register_strategy
from trading.strategy import Strategy


@register_strategy("my_strategy")
class MyStrategy(Strategy):
    def __init__(self, threshold: float = 0.01, name: str = "my_strategy") -> None:
        self.name = name
        self.threshold = threshold

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        # Eigene Logik auf Basis von bar (UTC-Zeitstempel) und current_qty
        return Signal(
            symbol=bar.symbol,
            side="HOLD",
            reason="Keine Bedingung erfüllt",
            timestamp=bar.timestamp,
        )
```

2. Modul in `src/trading/strategies/__init__.py` importieren, damit der Decorator beim Start ausgeführt wird.
3. Strategie-Instanz in `config.toml` unter `[[strategies]]` mit eigenem Budget eintragen.

---

## Tests & Ausblick

Automatisierte Unit- und Integrationstests ausführen:

```bash
pytest -v
```

**Geplante nächste Ausbaustufen:**
- **v0.7.0:** Abruf und lokale Speicherung historischer Minutenkerzen (`bars_history`) für sofortiges Indikator-Warm-up beim Serverstart.
- **v0.8.0:** Live-Testing & Performance-Statistiken pro Strategie (Win-Rate, Profit-Factor, Maximaler Drawdown und Equity-Kurve über CLI und API).
- **v0.9.0:** Erweiterung auf weitere Asset-Klassen (z. B. 24/7-Krypto-Paare).