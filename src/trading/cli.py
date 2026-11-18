import asyncio
from pathlib import Path
from typing import Literal

from pydantic import ValidationError
import typer

from trading.alpaca_rest import AlpacaApiError
from trading.alpaca_stream import AlpacaStreamAuthError
from trading.config import load_config
from trading.controller import TradingController
from trading.logging_setup import setup_logging
from trading.models import Bar

app = typer.Typer(
    name="trading",
    help="Automatisierter Paper-Trading-Dienst für Alpaca.",
    no_args_is_help=True,
)


def _init_controller(config_file: Path) -> TradingController:
    try:
        config = load_config(config_file)
        setup_logging(config.log_level, config.log_file)
        return TradingController(config)
    except (FileNotFoundError, ValidationError) as exc:
        typer.secho(f"Konfigurationsfehler:\n{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def account(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt Kontostand, Buying Power und Status des Paper-Accounts an."""
    controller = _init_controller(config_file)
    try:
        data = asyncio.run(controller.fetch_account())
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo("=== Alpaca Paper Account ===")
    typer.echo(f"Account-Nr. : {data.get('account_number')}")
    typer.echo(f"Status      : {data.get('status')}")
    typer.echo(f"Währung     : {data.get('currency')}")
    typer.echo(f"Equity      : {data.get('equity')} $")
    typer.echo(f"Cash        : {data.get('cash')} $")
    typer.echo(f"Buying Power: {data.get('buying_power')} $")


@app.command()
def clock(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt den aktuellen US-Marktstatus und die nächste Öffnungs-/Schließzeit an."""
    controller = _init_controller(config_file)
    try:
        data = asyncio.run(controller.fetch_clock())
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    status = "GEÖFFNET" if data.get("is_open") else "GESCHLOSSEN"
    typer.echo("=== US-Marktzeiten (Alpaca Clock) ===")
    typer.echo(f"Marktstatus : {status}")
    typer.echo(f"Serverzeit  : {data.get('timestamp')}")
    typer.echo(f"Nächste Öff.: {data.get('next_open')}")
    typer.echo(f"Nächste Schl: {data.get('next_close')}")


@app.command()
def status(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt den Gesamtstatus (Soft-Halt, Markt, Konto & letzte DB-Orders)."""
    controller = _init_controller(config_file)
    try:
        info = asyncio.run(controller.get_status())
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    bot_state = "PAUSIERT (SOFT-HALT)" if info["halted"] else "AKTIV"
    market_state = "GEÖFFNET" if info["market_open"] else "GESCHLOSSEN"
    typer.echo("=== Trading-Server Status ===")
    typer.echo(f"Bot-Modus   : {bot_state}")
    if info["halt_reason"]:
        typer.echo(f"Halt-Grund  : {info['halt_reason']}")
    typer.echo(f"US-Markt    : {market_state}")
    typer.echo(f"Equity      : {info['equity']} $ (Buying Power: {info['buying_power']} $)")
    typer.echo(f"Positionen  : {info['open_positions']}")
    typer.echo(f"SQLite-DB   : {info['db_path']}")


@app.command()
def halt(
    reason: str = typer.Option("Manueller Soft-Halt via CLI", "--reason", "-r", help="Grund für den Halt"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Aktiviert den Soft-Halt und storniert alle offenen Orders."""
    controller = _init_controller(config_file)
    try:
        canceled_count = asyncio.run(controller.halt(reason=reason))
    except AlpacaApiError as exc:
        typer.secho(f"Fehler beim Stornieren offener Orders: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho(
        f"Soft-Halt aktiviert ({reason}). {canceled_count} offene Order(s) storniert.",
        fg=typer.colors.YELLOW,
    )


@app.command()
def resume(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Hebt den Soft-Halt auf und gibt das Trading wieder frei."""
    controller = _init_controller(config_file)
    controller.resume()
    typer.secho("Soft-Halt aufgehoben. Trading ist wieder aktiv.", fg=typer.colors.GREEN)


@app.command()
def events(
    limit: int = typer.Option(20, "--limit", "-n", min=1, max=200, help="Anzahl der letzten Events"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt die letzten Ereignisse aus der SQLite-Datenbank an."""
    controller = _init_controller(config_file)
    rows = controller.fetch_events(limit=limit)
    if not rows:
        typer.echo("Keine Events in der Datenbank vorhanden.")
        return

    typer.echo(f"=== Letzte {len(rows)} Events ===")
    for r in rows:
        typer.echo(f"[{r['timestamp']}] {r['level']:<7} | {r['event_type']:<15} | {r['message']}")


@app.command()
def positions(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt alle offenen Positionen im Paper-Account an."""
    controller = _init_controller(config_file)
    try:
        items = asyncio.run(controller.fetch_positions())
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not items:
        typer.echo("Keine offenen Positionen vorhanden.")
        return

    typer.echo("=== Offene Positionen ===")
    for pos in items:
        typer.echo(
            f"{pos.symbol:<6} | Qty: {pos.qty:>6.2f} | Einstieg: {pos.avg_entry_price:>8.2f} $ | "
            f"Wert: {pos.market_value:>9.2f} $ | P/L: {pos.unrealized_pl:>+8.2f} $"
        )


@app.command()
def orders(
    open_only: bool = typer.Option(False, "--open", help="Nur offene Orders anzeigen"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt Orders an (Standard: alle letzten, mit --open nur offene)."""
    controller = _init_controller(config_file)
    status_filter = "open" if open_only else "all"
    try:
        items = asyncio.run(controller.fetch_orders(status=status_filter))
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not items:
        typer.echo("Keine Orders gefunden.")
        return

    typer.echo(f"=== Orders ({status_filter}) ===")
    for o in items:
        fill_info = f"@ {o.filled_avg_price:.2f} $" if o.filled_avg_price is not None else ""
        typer.echo(
            f"[{o.submitted_at.strftime('%Y-%m-%d %H:%M:%S UTC')}] "
            f"{o.symbol:<6} | {o.side.upper():<4} {o.qty:>5.1f} | {o.status:<12} {fill_info}"
        )


@app.command()
def quote(
    symbol: str = typer.Argument(..., help="Tickersymbol (z. B. SPY)"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Ruft den letzten Quote (Bid/Ask) per REST-API ab."""
    controller = _init_controller(config_file)
    try:
        q = asyncio.run(controller.fetch_quote(symbol))
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"=== Quote: {q.symbol} ({q.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}) ===")
    typer.echo(f"Bid : {q.bid_price:>8.2f} $ (Größe: {q.bid_size})")
    typer.echo(f"Ask : {q.ask_price:>8.2f} $ (Größe: {q.ask_size})")


@app.command()
def order(
    symbol: str = typer.Argument(..., help="Tickersymbol (z. B. SPY)"),
    side: str = typer.Argument(..., help="buy oder sell"),
    qty: int = typer.Argument(..., min=1, help="Stückzahl"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Platziert eine manuelle Market-Order im Paper-Account."""
    normalized_side = side.lower()
    if normalized_side not in ("buy", "sell"):
        typer.secho("Fehler: SIDE muss 'buy' oder 'sell' sein.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typed_side: Literal["buy", "sell"] = "buy" if normalized_side == "buy" else "sell"
    controller = _init_controller(config_file)
    try:
        created = asyncio.run(controller.place_manual_order(symbol=symbol, side=typed_side, qty=qty))
    except AlpacaApiError as exc:
        typer.secho(f"Order abgelehnt: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Order gesendet: {created.side.upper()} {int(created.qty)} {created.symbol} "
        f"(ID: {created.id}, Status: {created.status})"
    )


@app.command()
def stream(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Empfängt Live-Minutenkerzen über den Alpaca IEX-Stream (Beenden mit Strg+C)."""
    controller = _init_controller(config_file)

    def print_bar(bar: Bar) -> None:
        typer.echo(
            f"[{bar.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}] "
            f"{bar.symbol:<6} | O: {bar.open:>8.2f} | H: {bar.high:>8.2f} | "
            f"L: {bar.low:>8.2f} | C: {bar.close:>8.2f} | Vol: {bar.volume}"
        )

    typer.echo(f"Starte IEX-Stream für Symbole: {', '.join(controller.config.all_symbols)} (Strg+C zum Beenden)...")
    try:
        asyncio.run(controller.stream_bars(on_bar=print_bar))
    except AlpacaStreamAuthError as exc:
        typer.secho(f"Authentifizierungsfehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt:
        typer.echo("\nStream durch Benutzer beendet.")


@app.command()
def run(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Startet den automatischen Trading-Runner im Vordergrund (Beenden mit Strg+C)."""
    controller = _init_controller(config_file)
    active_ids = [s.id for s in controller.config.strategies if s.enabled]
    typer.echo(
        f"Starte Trading-Runner (Strategien: {', '.join(active_ids) or 'keine'}, "
        f"Symbole: {', '.join(controller.config.all_symbols)})..."
    )
    try:
        asyncio.run(controller.run_bot())
    except AlpacaStreamAuthError as exc:
        typer.secho(f"Authentifizierungsfehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt:
        typer.echo("\nRunner durch Benutzer beendet.")

@app.command()
def strategies(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt alle Strategien samt eigenem Budget, Kasse, P/L und virtuellen Positionen."""
    controller = _init_controller(config_file)
    wallets = controller.fetch_strategy_wallets()
    if not wallets:
        typer.echo("Keine Strategien konfiguriert.")
        return

    typer.echo("=== Strategie-Budgets & Wallets ===")
    for w in wallets:
        state = "AKTIV" if w["enabled"] else "DEAKTIVIERT"
        typer.echo(
            f"{w['strategy_id']:<16} [{w['strategy_type']}] ({state}) | "
            f"Budget: {w['allocated_budget']:>8.2f} $ | "
            f"Frei: {w['available_cash']:>8.2f} $ | "
            f"Reserviert: {w['reserved_cash']:>7.2f} $ | "
            f"Realisiert P/L: {w['realized_pl']:>+7.2f} $"
        )
        for pos in w.get("positions", []):
            typer.echo(
                f"   -> Position: {pos['symbol']} | Qty: {pos['qty']:.2f} @ {pos['avg_entry_price']:.2f} $"
            )


@app.command()
def budget(
    strategy_id: str = typer.Argument(..., help="ID der Strategie aus config.toml"),
    amount: float = typer.Argument(..., help="Neues Gesamtbudget in USD"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Passt das Dollar-Budget einer Strategie live in SQLite an."""
    controller = _init_controller(config_file)
    try:
        updated = controller.update_strategy_budget(strategy_id, amount)
    except (KeyError, ValueError) as exc:
        typer.secho(f"Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho(
        f"Budget für '{strategy_id}' auf {updated['allocated_budget']:.2f} $ aktualisiert "
        f"(frei verfügbar: {updated['available_cash']:.2f} $).",
        fg=typer.colors.GREEN,
    )

@app.command()
def rebalance(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Gleicht alle aktiven Strategie-Budgets prozentual am Gesamtwert aus."""
    controller = _init_controller(config_file)
    results = controller.rebalance_budgets()
    if not results:
        typer.echo("Keine aktiven Strategien zum Ausgleichen vorhanden.")
        return

    typer.secho("Strategie-Budgets wurden ausgeglichen:", fg=typer.colors.GREEN)
    for item in results:
        typer.echo(
            f"  {item['strategy_id']:<16} ({item['target_pct']:>5.1f}%) -> "
            f"Ziel-Budget: {item['allocated_budget']:>8.2f} $ | Frei: {item['available_cash']:>8.2f} $"
        )

@app.command()
def api(
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Startet nur die interne REST-API ohne Live-Trading-Runner."""
    import uvicorn
    from trading.api import create_app

    controller = _init_controller(config_file)
    typer.echo(f"Starte API auf http://{controller.config.api.host}:{controller.config.api.port} ...")
    uvicorn.run(
        create_app(controller),
        host=controller.config.api.host,
        port=controller.config.api.port,
        log_level=controller.config.log_level.lower(),
    )

@app.command()
def backfill(
    symbol: str | None = typer.Option(None, "--symbol", "-s", help="Optional einzelnes Symbol (z. B. SPY)"),
    days: int = typer.Option(5, "--days", "-d", min=1, max=365, help="Rückblick in Tagen"),
    limit: int = typer.Option(1000, "--limit", "-l", min=1, max=10000, help="Maximale Anzahl Kerzen pro Symbol"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Lädt historische 1-Minuten-Kerzen von Alpaca nach und speichert sie in SQLite."""
    controller = _init_controller(config_file)
    symbols = [symbol.upper()] if symbol else None
    try:
        results = asyncio.run(controller.backfill_bars(symbols=symbols, lookback_days=days, limit=limit))
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler beim Backfill: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho("=== Historischer Kerzen-Backfill ===", fg=typer.colors.GREEN)
    for item in results:
        typer.echo(
            f"{item['symbol']:<8} | Gespeichert: {item['saved']:>4} Kerzen | "
            f"Von: {item['first_timestamp'] or '-'} | Bis: {item['last_timestamp'] or '-'}"
        )


@app.command()
def bars(
    symbol: str | None = typer.Option(None, "--symbol", "-s", help="Einzelnes Symbol für Kerzen-Details"),
    limit: int = typer.Option(15, "--limit", "-l", min=1, max=500, help="Anzahl der letzten Kerzen"),
    config_file: Path = typer.Option(Path("config.toml"), "--config", "-c", help="Pfad zur config.toml"),
) -> None:
    """Zeigt gespeicherte historische Kerzen oder die Datenbank-Statistik pro Symbol."""
    controller = _init_controller(config_file)
    if symbol is None:
        stats = controller.fetch_bars_stats()
        if not stats:
            typer.echo("Noch keine Kerzen in bars_history gespeichert.")
            return
        typer.echo("=== Gespeicherte Minutenkerzen (bars_history) ===")
        for row in stats:
            typer.echo(
                f"{row['symbol']:<8} | Anzahl: {row['count']:>6} | "
                f"Erste: {row['first_timestamp']} | Letzte: {row['last_timestamp']}"
            )
        return

    recent = controller.fetch_recent_bars(symbol=symbol, limit=limit)
    if not recent:
        typer.echo(f"Keine gespeicherten Kerzen für {symbol.upper()} gefunden.")
        return

    typer.echo(f"=== Letzte {len(recent)} Kerzen für {symbol.upper()} ===")
    for b in recent:
        typer.echo(
            f"[{b['timestamp']}] O: {b['open']:>8.2f} | H: {b['high']:>8.2f} | "
            f"L: {b['low']:>8.2f} | C: {b['close']:>8.2f} | Vol: {b['volume']}"
        )