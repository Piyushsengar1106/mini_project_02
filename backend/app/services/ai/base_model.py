from abc import ABC, abstractmethod
from typing import Any


class ModelAdapter(ABC):
    """Explicit adapter contract. Adapters load trusted artifacts only."""

    @abstractmethod
    def load(self, path: str) -> Any: ...

    @abstractmethod
    def predict(self, model: Any, payload: dict[str, Any]) -> dict[str, Any]: ...

    def health_check(self, model: Any) -> bool:
        return model is not None
