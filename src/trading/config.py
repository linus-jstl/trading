from pathlib import Path
import tomllib
from typing import Any, Final

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PAPER_BASE_URL: Final[str] = "https://paper-api.alpaca.markets"
DATA_BASE_URL: Final[str] = "https://data.alpaca.markets"
IEX_STREAM_URL: Final[str] = "wss://stream.data.alpaca.markets/v2/iex"
TRADE_STREAM_URL: Final[str] = "wss://paper-api.alpaca.markets/stream"


class SecretsConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    alpaca_api_key: SecretStr = Field(..., min_length=5)
    alpaca_api_secret: SecretStr = Field(..., min_length=5)
    api_token: SecretStr | None = Field(default=None, min_length=16)

class ApiConfig(BaseModel):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])

class BudgetControllerConfig(BaseModel):
    enabled: bool = False

class StrategyInstanceConfig(BaseModel):
    id: str = Field(..., min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    type: str = Field(..., min_length=1)
    enabled: bool = True
    budget: float = Field(..., gt=0)
    target_pct: float | None = Field(None, gt=0, le=100)
    symbols: list[str] = Field(default_factory=list)
    order_qty: int = Field(1, gt=0)
    max_position_qty: int = Field(10, gt=0)
    params: dict[str, Any] = Field(default_factory=dict)

class StrategyConfig(BaseModel):
    name: str = "sma_cross"
    fast: int = Field(10, gt=0)
    slow: int = Field(30, gt=0)

    @model_validator(mode="after")
    def validate_periods(self) -> "StrategyConfig":
        if self.fast >= self.slow:
            raise ValueError(f"'fast' ({self.fast}) muss kleiner als 'slow' ({self.slow}) sein.")
        return self

class WarmupConfig(BaseModel):
    enabled: bool = True
    min_bars: int = Field(200, ge=0, le=10000)
    lookback_days: int = Field(5, ge=1, le=365)

class AppConfig(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["SPY"])
    order_qty: int = Field(1, gt=0)
    max_position_qty: int = Field(10, gt=0)
    log_level: str = "INFO"
    log_file: str | None = "logs/trading.log"
    db_path: str = "data/trading.db"
    strategies: list[StrategyInstanceConfig] = Field(default_factory=list)
    secrets: SecretsConfig
    budget_controller: BudgetControllerConfig = Field(default_factory=BudgetControllerConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    warmup: WarmupConfig = Field(default_factory=WarmupConfig)

    @model_validator(mode="after")
    def validate_api_security(self) -> "AppConfig":
        if self.api.enabled and self.secrets.api_token is None:
            raise ValueError(
                "API ist aktiviert ([api] enabled = true), aber 'API_TOKEN' fehlt in der .env-Datei."
            )
        return self

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_single_strategy(cls, data: Any) -> Any:
        """Wandelt eine ältere [strategy]-Sektion oder StrategyConfig automatisch in [[strategies]] um."""
        if isinstance(data, dict) and not data.get("strategies") and data.get("strategy") is not None:
            raw_legacy = data["strategy"]
            if isinstance(raw_legacy, StrategyConfig):
                legacy = raw_legacy.model_dump()
            elif isinstance(raw_legacy, dict):
                legacy = dict(raw_legacy)
            else:
                return data

            strat_type = str(legacy.pop("name", "sma_cross"))
            data = dict(data)
            data["strategies"] = [
                {
                    "id": strat_type,
                    "type": strat_type,
                    "enabled": True,
                    "budget": 10000.0,
                    "symbols": data.get("symbols", ["SPY"]),
                    "order_qty": data.get("order_qty", 1),
                    "max_position_qty": data.get("max_position_qty", 10),
                    "params": legacy,
                }
            ]
        return data

    @model_validator(mode="after")
    def validate_strategies(self) -> "AppConfig":
        if not self.strategies:
            raise ValueError("Mindestens eine Strategie muss in [[strategies]] konfiguriert sein.")

        seen_ids: set[str] = set()
        for strat in self.strategies:
            if strat.id in seen_ids:
                raise ValueError(f"Doppelte Strategie-ID in config.toml: '{strat.id}'")
            seen_ids.add(strat.id)
            if not strat.symbols:
                strat.symbols = list(self.symbols)
            strat.symbols = [s.upper() for s in strat.symbols]

        enabled_strats = [s for s in self.strategies if s.enabled]
        if enabled_strats:
            explicit_pcts = [s.target_pct for s in enabled_strats if s.target_pct is not None]
            if explicit_pcts:
                total_pct = sum(explicit_pcts)
                if total_pct > 100.0 + 1e-6:
                    raise ValueError(
                        f"Summe von 'target_pct' aller aktiven Strategien darf 100% nicht überschreiten (ist {total_pct:.2f}%)."
                    )
            else:
                total_budget = sum(s.budget for s in enabled_strats)
                for s in enabled_strats:
                    s.target_pct = round((s.budget / total_budget) * 100.0, 4)

        self.symbols = [s.upper() for s in self.symbols]
        return self

    @property
    def all_symbols(self) -> list[str]:
        """Liefert alle eindeutigen Symbole über globale Config und aktive Strategien."""
        merged: list[str] = []
        for sym in self.symbols:
            if sym not in merged:
                merged.append(sym)
        for strat in self.strategies:
            if strat.enabled:
                for sym in strat.symbols:
                    if sym not in merged:
                        merged.append(sym)
        return merged

    @property
    def base_url(self) -> str:
        return PAPER_BASE_URL

    @property
    def data_base_url(self) -> str:
        return DATA_BASE_URL

    @property
    def stream_url(self) -> str:
        return IEX_STREAM_URL

    @property
    def trade_stream_url(self) -> str:
        return TRADE_STREAM_URL


def load_config(config_path: Path = Path("config.toml")) -> AppConfig:
    if not config_path.exists():
        raise FileNotFoundError(f"Konfigurationsdatei nicht gefunden: {config_path}")

    with config_path.open("rb") as f:
        raw_toml = tomllib.load(f)

    secrets = SecretsConfig()
    return AppConfig(**raw_toml, secrets=secrets)