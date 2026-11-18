from collections.abc import Callable
from typing import Any

from trading.strategy import Strategy

StrategyFactory = Callable[..., Strategy]

_STRATEGY_REGISTRY: dict[str, StrategyFactory] = {}


def register_strategy(strategy_type: str) -> Callable[[StrategyFactory], StrategyFactory]:
    """Decorator zum Registrieren einer Strategie-Klasse unter einem Typnamen."""

    def decorator(cls: StrategyFactory) -> StrategyFactory:
        key = strategy_type.strip().lower()
        if key in _STRATEGY_REGISTRY:
            raise ValueError(f"Strategie-Typ '{key}' ist bereits registriert.")
        _STRATEGY_REGISTRY[key] = cls
        return cls

    return decorator


def create_strategy(strategy_type: str, instance_id: str, params: dict[str, Any] | None = None) -> Strategy:
    """Erzeugt eine Strategie-Instanz aus dem Typnamen und den Parametern aus config.toml."""
    key = strategy_type.strip().lower()
    factory = _STRATEGY_REGISTRY.get(key)
    if factory is None:
        available = ", ".join(sorted(_STRATEGY_REGISTRY)) or "keine"
        raise ValueError(f"Unbekannter Strategie-Typ '{strategy_type}'. Verfügbar: {available}")

    kwargs = dict(params or {})
    return factory(name=instance_id, **kwargs)


def available_strategies() -> list[str]:
    return sorted(_STRATEGY_REGISTRY.keys())