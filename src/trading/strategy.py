from abc import ABC, abstractmethod
from collections.abc import Sequence

from trading.models import Bar, Signal


class Strategy(ABC):
    """Abstrakte Basisklasse für alle Handelsstrategien (ohne Netzwerk-/DB-Zugriff)."""

    name: str

    @property
    def warmup_bars_needed(self) -> int:
        """Empfohlene Mindestanzahl historischer Kerzen für das Start-Warm-up."""
        return 100

    def warm_up(self, bars: Sequence[Bar]) -> int:
        """Befüllt interne Indikatoren chronologisch mit historischen Kerzen (ohne Orderauslösung)."""
        ordered = sorted(bars, key=lambda b: b.timestamp)
        for bar in ordered:
            self.on_bar(bar, current_qty=0.0)
        return len(ordered)

    @abstractmethod
    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        """Verarbeitet eine abgeschlossene Minutenkerze und liefert ein Signal."""