from collections import deque
from collections.abc import Sequence

from trading.models import Bar, Signal
from trading.strategies.registry import register_strategy
from trading.strategy import Strategy

@register_strategy("sma_cross")
class SmaCrossStrategy(Strategy):
    """Einfache SMA-Crossover-Strategie als Referenz-Implementierung."""

    def __init__(self, fast: int = 10, slow: int = 30, name: str = "sma_cross") -> None:
        if fast <= 0 or slow <= 0 or fast >= slow:
            raise ValueError(f"Ungültige SMA-Perioden: fast={fast}, slow={slow}")
        self.name = name
        self.fast = fast
        self.slow = slow
        self._closes: dict[str, deque[float]] = {}
        self._prev_diff: dict[str, float] = {}

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        history = self._closes.setdefault(bar.symbol, deque(maxlen=self.slow))
        history.append(bar.close)

        if len(history) < self.slow:
            return Signal(
                symbol=bar.symbol,
                side="HOLD",
                reason=f"Warm-up ({len(history)}/{self.slow} Kerzen)",
                timestamp=bar.timestamp,
            )

        prices = list(history)
        fast_sma = sum(prices[-self.fast :]) / self.fast
        slow_sma = sum(prices) / self.slow
        diff = fast_sma - slow_sma
        prev_diff = self._prev_diff.get(bar.symbol)
        self._prev_diff[bar.symbol] = diff

        if prev_diff is None:
            return Signal(
                symbol=bar.symbol,
                side="HOLD",
                reason=f"Initialer SMA-Wert gesetzt (fast={fast_sma:.2f}, slow={slow_sma:.2f})",
                timestamp=bar.timestamp,
            )

        if prev_diff <= 0 < diff:
            if current_qty <= 0:
                return Signal(
                    symbol=bar.symbol,
                    side="BUY",
                    reason=f"Bullish Crossover (fast={fast_sma:.2f} > slow={slow_sma:.2f})",
                    timestamp=bar.timestamp,
                )
            return Signal(
                symbol=bar.symbol,
                side="HOLD",
                reason="Bullish Crossover, aber Position bereits offen",
                timestamp=bar.timestamp,
            )

        if prev_diff >= 0 > diff:
            if current_qty > 0:
                return Signal(
                    symbol=bar.symbol,
                    side="SELL",
                    reason=f"Bearish Crossover (fast={fast_sma:.2f} < slow={slow_sma:.2f})",
                    timestamp=bar.timestamp,
                )
            return Signal(
                symbol=bar.symbol,
                side="HOLD",
                reason="Bearish Crossover, aber keine offene Position",
                timestamp=bar.timestamp,
            )

        return Signal(
            symbol=bar.symbol,
            side="HOLD",
            reason=f"Kein Crossover (fast={fast_sma:.2f}, slow={slow_sma:.2f})",
            timestamp=bar.timestamp,
        )

    @property
    def warmup_bars_needed(self) -> int:
        return self.slow + 5

    def warm_up(self, bars: Sequence[Bar]) -> int:
        self._closes.clear()
        self._prev_diff.clear()
        return super().warm_up(bars)