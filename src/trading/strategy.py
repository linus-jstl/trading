from abc import ABC, abstractmethod

from trading.models import Bar, Signal


class Strategy(ABC):
    """Abstrakte Basisklasse für alle Handelsstrategien (ohne Netzwerk-/DB-Zugriff)."""

    name: str

    @abstractmethod
    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        """Verarbeitet eine abgeschlossene Minutenkerze und liefert ein Signal."""