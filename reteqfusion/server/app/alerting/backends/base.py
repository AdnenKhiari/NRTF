from __future__ import annotations

from abc import ABC, abstractmethod

from app.models.alert import AlertEvent


class AlertBackend(ABC):
    """Abstract alert sink. Implement to add new notification channels."""

    @abstractmethod
    async def send(self, event: AlertEvent) -> None:
        ...

    @property
    def name(self) -> str:
        return self.__class__.__name__
