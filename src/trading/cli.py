import asyncio
from pathlib import Path

from pydantic import ValidationError
import typer

from trading.alpaca_rest import AlpacaApiError
from trading.config import load_config
from trading.controller import TradingController
from trading.logging_setup import setup_logging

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
