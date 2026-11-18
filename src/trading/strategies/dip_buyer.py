from trading.models import Bar, Signal
from trading.strategies.registry import register_strategy
from trading.strategy import Strategy


@register_strategy("dip_buyer")
class DipBuyerStrategy(Strategy):
    """Kauft bei einem prozentualen Rücksetzer und verkauft bei Gewinnziel."""

    def __init__(self, drop_pct: float = 0.005, take_profit_pct: float = 0.01, name: str = "dip_buyer") -> None:
        self.name = name
        self.drop_pct = drop_pct
        self.take_profit_pct = take_profit_pct
        self._reference_price: dict[str, float] = {}

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        ref = self._reference_price.get(bar.symbol)
        if ref is None:
            self._reference_price[bar.symbol] = bar.close
            return Signal(bar.symbol, "HOLD", "Referenzpreis gesetzt", bar.timestamp)

        if current_qty <= 0:
            if bar.close <= ref * (1.0 - self.drop_pct):
                self._reference_price[bar.symbol] = bar.close
                return Signal(bar.symbol, "BUY", f"Dip erreicht ({bar.close:.2f} <= {ref:.2f})", bar.timestamp)
            if bar.close > ref:
                self._reference_price[bar.symbol] = bar.close
        else:
            if bar.close >= ref * (1.0 + self.take_profit_pct):
                self._reference_price[bar.symbol] = bar.close
                return Signal(bar.symbol, "SELL", f"Gewinnziel erreicht ({bar.close:.2f})", bar.timestamp)

        return Signal(bar.symbol, "HOLD", "Warte auf Schwelle", bar.timestamp)