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
    status = "open" if open_only else "all"
    try:
        items = asyncio.run(controller.fetch_orders(status=status))
    except AlpacaApiError as exc:
        typer.secho(f"API-Fehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not items:
        typer.echo("Keine Orders gefunden.")
        return

    typer.echo(f"=== Orders ({status}) ===")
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

    typer.echo(f"Starte IEX-Stream für Symbole: {', '.join(controller.config.symbols)} (Strg+C zum Beenden)...")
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
    typer.echo(
        f"Starte Trading-Runner (Strategie: {controller.config.strategy.name}, "
        f"Symbole: {', '.join(controller.config.symbols)})..."
    )
    try:
        asyncio.run(controller.run_bot())
    except AlpacaStreamAuthError as exc:
        typer.secho(f"Authentifizierungsfehler: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt:
        typer.echo("\nRunner durch Benutzer beendet.")