from pathlib import Path
import tomllib
from typing import Final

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


class StrategyConfig(BaseModel):
    name: str = "sma_cross"
    fast: int = Field(10, gt=0)
    slow: int = Field(30, gt=0)

    @model_validator(mode="after")
    def validate_periods(self) -> "StrategyConfig":
        if self.fast >= self.slow:
            raise ValueError(f"'fast' ({self.fast}) muss kleiner als 'slow' ({self.slow}) sein.")
        return self


class AppConfig(BaseModel):
    symbols: list[str] = Field(..., min_length=1)
    order_qty: int = Field(..., gt=0)
    max_position_qty: int = Field(..., gt=0)
    log_level: str = "INFO"
    log_file: str | None = "logs/trading.log"
    db_path: str = "data/trading.db"
    strategy: StrategyConfig
    secrets: SecretsConfig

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