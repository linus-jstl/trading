# Projektbeschreibung: TradingServer (Aktualisierte Fassung)

Diese Spezifikation beschreibt den Aufbau des `TradingServer`-Dienstes auf einem Debian-Server. Sie enthält alle verbindlichen Festlegungen für die ersten Ausbaustufen sowie technische Vormerkungen für spätere Phasen.

## 1. Zweck & Leitprinzipien

`TradingServer` ist ein Python-Dienst, der dauerhaft (24/7) auf einem Debian-Server läuft. Er empfängt Echtzeit-Marktdaten, wertet Handelsstrategien aus und platziert Orders über ein Alpaca Paper-Trading-Konto. Echtes Geld ist in Phase 1 nicht beteiligt.

**Leitprinzipien für die Umsetzung:**

* **Fokus auf den Server:** Anbindungen an Trading 212 oder die spätere Flutter-App sind bewusst ausgeklammert, bis der Server stabil läuft.
* **Minimaler Start (Iterative Entwicklung):** Die ersten Versionen werden so schlank wie möglich gehalten, damit schnell ein lauffähiges Grundgerüst auf dem Server steht. Komplexität (eigene Strategien, Budgets, interne API) folgt schrittweise.
* **Direkte Ausführung:** Handelsentscheidungen und Orders werden direkt im Python-Prozess ohne Umweg über interne Netzwerk-APIs ausgeführt.
* **Saubere Versionierung & Dokumentation:** Das gesamte Projekt wird von Beginn an in Git verwaltet. Jede Ausbaustufe wird sauber dokumentiert, nachvollziehbar committet und über Git-Tags (`v0.1`, `v0.2`, …) festgehalten. Sensible Daten verlassen niemals den Server.

## 2. Geltungsbereich

### Phase 1 umfasst (Versionen 0.1 – 0.4)

* Alpaca Paper Trading als Broker (Account, Positionen, Orders, Marktzeiten)
* Alpaca-Datenstream über IEX (kostenloser Tarif) und Trading-Stream (`trade_updates`)
* US-Aktien und ETFs
* Eine minimale Beispielstrategie (SMA-Crossover) als Platzhalter zum Testen der Pipeline
* Kommandozeile (CLI) auf dem Server zum Testen und Steuern
* Dauerbetrieb als `systemd`-Dienst mit Soft-Halt (Not-Aus) und Logging
* Durchgängige Git-Verwaltung mit strikter `.gitignore` und begleitender Dokumentation (`README.md`, `CHANGELOG.md`, Docstrings)

### Phase 1 umfasst nicht

* Eigene Ausführungssimulation (`PaperBroker` – folgt in v0.7)
* Virtuelle Budgets und Positionslisten pro Strategie (folgt in v0.6)
* Konfiguration über TOML mit mehreren Strategieinstanzen (folgt in v0.5)
* Anbindung an Trading 212 oder weitere Broker (folgt in v1.x)
* Interne API / Fernsteuerung für die Flutter-App (folgt in v1.0)
* Indizes als Handelsobjekt, Optionen, Krypto, Futures

## 3. Technische Festlegungen

| Thema | Festlegung |
| :--- | :--- |
| **Sprache** | Python 3.11 oder neuer |
| **Laufzeitumgebung** | Debian-Server, virtuelle Umgebung (`venv`), `systemd`-Dienst |
| **Versionsverwaltung** | Git (lokales Repository / privates Remote), Tags pro Version |
| **Dokumentation** | `README.md`, `CHANGELOG.md`, Docstrings & Architektur-Hinweise im Code |
| **Broker** | Alpaca Paper Trading (Basis-URL fest im Code verdrahtet) |
| **Marktdaten** | Alpaca-WebSocket über IEX (kostenloser Tarif) |
| **Order-Updates** | Alpaca-Trading-WebSocket (`trade_updates`) statt REST-Polling |
| **Wertpapiere** | US-Aktien und ETFs (Indizes nur über ETFs wie SPY, QQQ) |
| **Datenbank** | SQLite (ab v0.4) im WAL-Modus (ausgeschlossen in `.gitignore`) |
| **Konfiguration** | `pydantic-settings` (`.env`) und `tomllib` (`config.toml`) |
| **CLI** | `typer` |
| **HTTP / WebSocket** | `httpx` (async) und `websockets` |
| **Zugangsdaten** | Datei `.env` mit Berechtigung `600`, strikt über `.gitignore` ausgeschlossen; `.env.example` als Vorlage im Repository |
| **Zeitrahmen** | Minutenkerzen (Alpaca-Kanal `bars`) |
| **Ordertyp & Größe** | Market-Order, feste Stückzahl aus Konfiguration |
| **Marktzeiten** | Orders nur während regulärer Handelszeiten (Alpaca Clock-Endpunkt) |
| **Logging** | Rotierende Logdateien (in `.gitignore`) + `journald` über `systemd` |

## 4. Architektur

Der Dienst läuft als einzelner Python-Prozess mit einer `asyncio`-Ereignisschleife. Um den späteren Übergang zur Flutter-App (v1.0) ohne Umbau der Geschäftslogik zu ermöglichen, wird die Bedienung strikt von der Logik getrennt.

### Komponenten

1. **`AlpacaRest`:** Kapselt alle REST-Aufrufe (Account, Positionen, Orders, Clock). Behandelt Authentifizierung, Timeouts, HTTP-Fehler und Rate Limits (`HTTP 429`).
2. **`AlpacaStream`:** Verwaltet die WebSocket-Verbindung für Marktdaten (`bars`) inkl. automatischem Reconnect mit exponentiellem Backoff.
3. **`TradingStream`:** Verwaltet den zweiten WebSocket (`trade_updates`) für Echtzeit-Meldungen zu Order-Ausführungen (Fills) und Ablehnungen.
4. **`Strategy`:** Zustandslose Basisklasse. Erhält eine abgeschlossene Kerze sowie die aktuelle Position und gibt ein Signal (`BUY`, `SELL`, `HOLD`) zurück.
5. **`Runner`:** Kern-Engine. Verknüpft Datenstream, Strategie, Risikoprüfung und Orderausführung.
6. **`TradingController` (Service-Schicht):** Bündelt Steuerungsfunktionen (`get_account`, `halt`, `resume`, `place_order`). Wird in Phase 1 von der CLI aufgerufen und in v1.0 zusätzlich von der internen API genutzt.
7. **`Store`:** SQLite-Zugriff für Orders, Events und den Systemstatus (`halt`-Marker).
8. **`CLI`:** Kommandozeilen-Interface (`typer`) für lokale Tests und Administration.

### Projektstruktur

```text
tradingserver/
  .gitignore            Schließt .env, .venv/, *.db*, Logs und Cache-Dateien aus
  .env.example          Vorlage für Umgebungsvariablen (ohne echte Keys, im Git)
  pyproject.toml        Projektmetadaten und Abhängigkeiten
  config.toml           Standard-Betriebsparameter (ohne Secrets, im Git)
  README.md             Setup-, Betriebs- und Bedienungsanleitung
  CHANGELOG.md          Dokumentation aller Änderungen pro Version
  docs/
    architecture.md     Ergänzende Architektur- und Betriebsdokumentation
  src/tradingserver/
    __init__.py
    config.py           Laden und Validieren von .env und config.toml
    alpaca_rest.py      Asynchroner REST-Client
    alpaca_stream.py    WebSocket-Client für Marktdaten
    trading_stream.py   WebSocket-Client für Order-Updates
    models.py           Datenklassen (Bar, Quote, Signal, Order, Position)
    controller.py       Service-Schicht für CLI und spätere API
    strategy.py         Basisklasse Strategy
    strategies/
      sma_cross.py      Platzhalter-Strategie zum Testen
    runner.py           Hauptschleife und Risikoprüfungen
    store.py            SQLite-Schema und Zugriff (WAL-Modus)
    logging_setup.py    Logging-Konfiguration
    cli.py              typer-Befehle
  tests/
    test_sma_cross.py
    test_store.py
    test_runner.py
  deploy/
    tradingserver.service
```

## 5. Datenmodell & Datenbank

Alle internen Datenmodelle sind Python-`dataclass`-Objekte mit Zeitstempeln in UTC.

* **`Bar`:** `symbol`, `timestamp`, `open`, `high`, `low`, `close`, `volume`
* **`Quote`:** `symbol`, `timestamp`, `bid_price`, `bid_size`, `ask_price`, `ask_size`
* **`Signal`:** `symbol`, `side` (`BUY`, `SELL`, `HOLD`), `reason`, `timestamp`
* **`Order`:** `id` (Alpaca), `client_order_id`, `symbol`, `side`, `qty`, `type`, `status`, `submitted_at`, `filled_at`, `filled_avg_price`
* **`Position`:** `symbol`, `qty`, `avg_entry_price`, `market_value`, `unrealized_pl`

### SQLite-Tabellen (ab v0.4)

* **`orders`:** Eine Zeile pro Order mit Alpaca-ID, Strategiename, Symbol, Seite, Menge, Status und Zeitstempeln.
* **`events`:** Unveränderliches Protokoll für Signale, Risikoentscheidungen, Verbindungsabbrüche und Fehler (Zeitstempel, Typ, JSON-Payload).
* **`state`:** Schlüssel-Wert-Tabelle für persistente Zustände (insbesondere `halt = true/false`).

> **Vormerkung (SQLite Concurrency):** Da der `systemd`-Dienst dauerhaft in SQLite schreibt, während gleichzeitig CLI-Befehle lesend oder schreibend zugreifen, muss beim Öffnen der Datenbank zwingend `PRAGMA journal_mode=WAL;` sowie ein `busy_timeout` (z. B. `5000` ms) gesetzt werden. Andernfalls treten `database is locked`-Fehler auf.

## 6. Ablauf & Betriebsverhalten

### Startsequenz

1. `.env` und `config.toml` laden und über `pydantic` validieren. Bei Fehlern sofortiger Abbruch mit klarer Fehlermeldung.
2. Logging initialisieren.
3. SQLite-Datenbank öffnen und Schema anlegen (ab v0.4).
4. Verbindungstest per REST (`GET /v2/account`). Bei Fehlschlag Beendigung mit Exit-Code $\neq 0$.
5. WebSockets verbinden (`bars` und `trade_updates`), authentifizieren und Symbole abonnieren.
6. `Runner`-Schleife starten.

> **Vormerkung (Warm-up):** Da der Dienst dauerhaft auf dem Server läuft, ist ein sofortiges Nachladen historischer Kerzen beim Start in Phase 1 nicht kritisch. Für spätere Versionen ist vorzumerken, beim Start die letzten $N$ historischen Minutenkerzen per REST nachzuladen, damit gleitende Durchschnitte nach einem Neustart ohne Wartezeit einsatzbereit sind.

### Verarbeitung einer Minutenkerze

1. Der Datenstream liefert eine abgeschlossene `Bar`.
2. Prüfung auf **Soft-Halt** und **Marktzeiten**: Ist der Halt-Marker gesetzt oder der Markt geschlossen, wird die Kerze nur für die Indikatorberechnung/Protokollierung verarbeitet, es werden aber keine Orders ausgelöst.
3. Die Strategie berechnet auf Basis der Kerze und der aktuellen Position ein `Signal`.
4. Bei `BUY` oder `SELL` prüft der `Runner` die Risikoregeln und den aktuellen Order-/Positionsstatus.
5. Bei Freigabe sendet `AlpacaRest` eine Market-Order mit eindeutiger `client_order_id`.
6. Der `TradingStream` empfängt die Ausführungsbestätigung (`fill`) asynchron und aktualisiert SQLite sowie den internen Positionsstand.

> **Vormerkung (IEX-Datenqualität):** Im kostenlosen Alpaca-Tarif stammen sowohl Live-Daten als auch historische Abfragen jüngerer Kerzen ausschließlich von der Börse IEX (ca. 2–3 % des US-Gesamtvolumens). Bei weniger liquiden Aktien entstehen Minuten ohne Trades und damit ohne Kerzen. Strategien müssen deshalb immer mit den echten Zeitstempeln der Kerzen arbeiten und dürfen nicht blind voraussetzen, dass zwischen zwei Kerzen exakt 60 Sekunden liegen.

## 7. Risiko, Sicherheit & Not-Aus

* **Git-Sicherheit & Secrets-Hygiene:** API-Keys stehen ausschließlich in der lokalen `.env` (Dateiberechtigung `chmod 600 .env`). Die `.gitignore` wird **vor dem ersten Commit** angelegt und schließt `.env`, `.venv/`, lokale Datenbankdateien (`*.db*`) sowie Logdateien aus. Im Git-Repository liegt lediglich die Vorlage `.env.example` mit leeren Platzhaltern. API-Keys werden zudem niemals in Logs oder Fehlermeldungen ausgegeben.
* **Paper-Pflicht:** Die REST-Basis-URL (`https://paper-api.alpaca.markets`) ist fest im Code verankert. Ein Wechsel auf Live-Trading ist in Phase 1 technisch ausgeschlossen.
* **Positions- und Order-Synchronisation:** Vor dem Absetzen einer neuen Order prüft der `Runner`, ob bereits eine offene (`pending`) Order für dasselbe Symbol existiert und gleicht den Positionsbestand ab. Das verhindert doppelte Käufe sowie unbeabsichtigte Short-Positionen bei `SELL`-Signalen.
* **Order- und Positionslimits:** Feste Ordergröße (`order_qty`) und maximale Positionsgröße pro Symbol (`max_position_qty`) aus der Konfiguration werden vor jeder Order erzwungen.
* **Soft-Halt (Not-Aus):** Der Befehl `tradingserver halt` storniert alle offenen Orders bei Alpaca und setzt `halt = true` in SQLite. Der `systemd`-Prozess läuft dabei **weiter** im Leerlauf (WebSockets bleiben verbunden, Indikatoren bleiben aktuell). Erst `tradingserver resume` hebt die Sperre auf.
* **Systemd-Neustartverhalten:** Die Unit-Datei nutzt `Restart=on-failure`. Ein reguläres `systemctl stop` (Exit-Code `0`) beendet den Dienst sauber; nur unerwartete Abstürze (Exit-Code $\neq 0$) lösen einen automatischen Neustart aus.
* **Kein offener Port in Phase 1:** Der Dienst baut ausschließlich ausgehende Verbindungen zu Alpaca auf.

> **Vormerkung (Dateirechte unter systemd):** Damit der Dienst aus Sicherheitsgründen unter einem eigenen Systembenutzer (ohne `root`-Rechte) laufen kann, werden in `tradingserver.service` die Direktiven `LogsDirectory=tradingserver` und `StateDirectory=tradingserver` verwendet. `systemd` legt `/var/log/tradingserver` und `/var/lib/tradingserver` dann automatisch mit den passenden Eigentümerrechten an.

## 8. Fehlerbehandlung

* **REST `HTTP 5xx` oder Timeout:** Bis zu 3 Wiederholungen mit exponentiellem Backoff, danach Protokollierung und Verwerfen der Aktion.
* **REST `HTTP 4xx`:** Keine Wiederholung, sofortige Protokollierung.
* **Rate Limit (`HTTP 429`):** Wartezeit aus Response-Header auslesen und Aktion danach erneut versuchen.
* **Order-Ablehnung (z. B. fehlende Buying Power):** Protokollierung in `events`, der Dienst läuft normal weiter.
* **Unbehandelte Ausnahme im `Runner`:** Protokollierung, Setzen des Halt-Markers und Beenden des Prozesses mit Exit-Code `1` (löst `Restart=on-failure` aus, der Dienst startet aber im gesicherten Halt-Zustand neu).

## 9. Kommandozeile (CLI)

Aufruf über `tradingserver <befehl>`:

| Befehl | Funktion |
| :--- | :--- |
| `account` | Zeigt Kontostand, Buying Power und Status des Paper-Accounts |
| `clock` | Zeigt Marktstatus (offen/geschlossen) und nächste Öffnungszeit |
| `positions` | Listet aktuelle offene Positionen |
| `orders [--open]` | Zeigt Orders an |
| `quote SYMBOL` | Ruft den aktuellen Quote per REST ab |
| `order SYMBOL SIDE QTY` | Sendet eine manuelle Test-Market-Order (`buy` / `sell`) |
| `run` | Startet den `Runner` im Vordergrund (für Tests vor `systemd`) |
| `halt` | Not-Aus: Storniert offene Orders und pausiert das Trading |
| `resume` | Hebt den Halt-Zustand wieder auf |
| `events [--limit N]` | Zeigt die letzten Einträge aus der `events`-Tabelle |

## 10. Konfiguration & Git-Dateien

**`.gitignore` (zwingend im Repository):**

```gitignore
# Secrets & lokale Umgebung
.env
.env.*
!.env.example

# Python & virtuelle Umgebung
.venv/
venv/
__pycache__/
*.py[cod]
*.egg-info/
.pytest_cache/

# Laufzeitdaten (Datenbank & Logs)
*.db
*.db-wal
*.db-shm
*.log
logs/
data/
```

**`.env.example` (im Repository als Vorlage):**

```env
ALPACA_API_KEY=your_paper_api_key_here
ALPACA_API_SECRET=your_paper_api_secret_here
```

**`.env` (nur lokal auf dem Server, Berechtigung `600`, ignoriert von Git):**

```env
ALPACA_API_KEY=...
ALPACA_API_SECRET=...
```

**`config.toml` (im Repository, enthält keine Secrets):**

```toml
symbols = ["SPY"]
order_qty = 1
max_position_qty = 10
log_level = "INFO"

[strategy]
name = "sma_cross"
fast = 10
slow = 30
```

## 11. Entwicklungsphasen & Dokumentations-Workflow

Jede Entwicklungsphase wird mit aktualisierter Dokumentation (`README.md`, `CHANGELOG.md`, Docstrings im Code) sowie einem sauberen Git-Commit und Versions-Tag (`git tag v0.x`) abgeschlossen.

* **Version 0.1 (Grundgerüst & Git-Basis):** `git init`, `.gitignore`, `.env.example`, `README.md`, `CHANGELOG.md`, Projekt-Setup, `pydantic`-Config, Logging, `AlpacaRest`, CLI mit `account` und `clock`.
* **Version 0.2 (Marktdaten):** `AlpacaStream` für IEX-`bars`, Reconnect mit Backoff, Protokollierung empfangener Kerzen, Doku-Update.
* **Version 0.3 (Trading-Pipeline):** `TradingStream` (`trade_updates`), `Strategy`-Basisklasse mit Platzhalter-SMA, `Runner` mit Risikoprüfung, Orderausführung, restliche CLI-Befehle, Doku-Update.
* **Version 0.4 (Dauerbetrieb):** SQLite-`Store` (WAL-Modus), Soft-Halt (`halt`/`resume`), `systemd`-Unit mit `Restart=on-failure`, `LogsDirectory` und `StateDirectory`, vollständige Betriebs-Doku.
* **Version 0.5 (Mehrere Strategien):** Strategie-Registry, Konfiguration mehrerer Strategieinstanzen über TOML.
* **Version 0.6 (Budgets):** Virtuelle Kaufkraft und Positionszuordnung pro Strategie in SQLite.
* **Version 0.7 (Eigener PaperBroker):** Lokale Ausführungssimulation mit Bid/Ask-Fills und Slippage zum Vergleich mit Alpaca.
* **Version 0.8 (Erweiterte Risikoregeln):** Tagesverlustgrenzen pro Strategie und gesamt.
* **Version 0.9 (Weitere Asset-Klassen):** Erweiterung des Symbolmodells (ETFs, Krypto mit 24/7-Marktlogik).
* **Version 1.0 (Interne API für Flutter):** Lokale FastAPI-Schnittstelle auf `127.0.0.1` (angebunden an den `TradingController`) zum Steuern von Strategien, Budgets und Parametern über die Flutter-App.
* **Version 1.x (Weitere Broker):** Abstraktion des Broker-Interfaces für die Anbindung von Trading 212 oder weiteren Brokern.

## 12. Übersicht der technischen Vormerkungen

| Thema | Betrifft Version | Maßnahme |
| :--- | :--- | :--- |
| **Git & Secrets-Hygiene** | ab v0.1 | `.gitignore` vor dem ersten Commit anlegen (`.env`, `.venv/`, `*.db*`, `*.log`); jede Version in `CHANGELOG.md` dokumentieren und per Git-Tag festhalten. |
| **API-Trennung** | ab v0.1 $\rightarrow$ v1.0 | `TradingController` als Zwischenschicht nutzen, damit CLI und spätere FastAPI dieselbe Logik aufrufen. |
| **IEX-Datenlücken** | ab v0.2 / v0.3 | Strategien zeitstempelbasiert bauen, nicht auf lückenlose 1-Minuten-Taktung verlassen. |
| **Order-Updates** | ab v0.3 | Second WebSocket (`trade_updates`) statt REST-Polling verwenden. |
| **Positions-Sync** | ab v0.3 | Vor jeder Order offene Orders (`pending`) und reale Positionen prüfen (verhindert Versehens-Shorts). |
| **SQLite Locking** | ab v0.4 | `PRAGMA journal_mode=WAL;` und `busy_timeout` aktivieren. |
| **Systemd-Rechte** | ab v0.4 | `LogsDirectory=tradingserver` und `StateDirectory=tradingserver` nutzen. |
| **Warm-up** | später | Historische Kerzen beim Start per REST nachladen, um Indikatoren sofort zu füllen. |