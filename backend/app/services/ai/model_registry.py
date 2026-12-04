from __future__ import annotations
import logging
import pickle
import re
from pathlib import Path
from threading import RLock
from typing import Any

import yaml
from app.config import settings

logger = logging.getLogger("cpsid.ai")
BACKEND_ROOT = Path(__file__).resolve().parents[3]


class ModelRegistry:
    """YAML-backed registry that imports only adapters explicitly listed in config."""
    def __init__(self, config_path: str | Path):
        configured = Path(config_path).expanduser()
        self.config_path = (configured if configured.is_absolute() else BACKEND_ROOT / configured).resolve()
        self.entries: dict[str, dict[str, Any]] = {}
        self._loaded: dict[str, Any] = {}
        self._adapters: dict[str, Any] = {}
        self._errors: dict[str, str] = {}
        self._lock = RLock()
        self.load_config()

    @staticmethod
    def resolve_artifact_path(value: str | Path) -> Path:
        path = Path(value).expanduser()
        return (path if path.is_absolute() else BACKEND_ROOT / path).resolve()

    @staticmethod
    def _safe_error(exc: Exception, artifact_path: Path) -> str:
        if isinstance(exc, FileNotFoundError):
            return "Configured model artifact was not found. Check the registered path and deployment files."
        if isinstance(exc, (ImportError, ModuleNotFoundError)):
            dependency = getattr(exc, "name", None) or "model dependency"
            return f"Required model dependency is missing or incompatible ({dependency}); install the pinned backend requirements."
        if isinstance(exc, (pickle.UnpicklingError, EOFError)):
            return "Artifact could not be deserialized; it may be corrupt or incompatible with this Python environment."
        message = str(exc)
        for path in (str(BACKEND_ROOT), str(artifact_path.parent), str(artifact_path)):
            if path:
                message = message.replace(path, "<backend>")
        message = re.sub(r"(?i)[a-z]:\\[^\s:'\"]+", "<path>", message)
        message = re.sub(r"/(?:[^\s:]+/)+[^\s:]*", "<path>", message)
        message = message.strip()
        if len(message) > 240:
            message = message[:237] + "..."
        label = "Artifact compatibility check failed" if isinstance(exc, (ValueError, TypeError, AttributeError)) else "Model loading or health check failed"
        return f"{label} ({type(exc).__name__})" + (f": {message}" if message else ".")

    def load_config(self) -> None:
        with self._lock:
            raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) if self.config_path.exists() else {"models": []}
            models = raw.get("models", []) if isinstance(raw, dict) else []
            self.entries = {entry["name"]: entry for entry in models}

    def _adapter(self, entry: dict[str, Any]):
        name = entry["adapter"]
        if name not in self._adapters:
            # All import targets are trusted, static config owned by the application.
            if name == "forecasting":
                from app.services.ai.forecasting.service import ForecastingAdapter
                self._adapters[name] = ForecastingAdapter()
            elif name == "pooling":
                from app.services.ai.pooling.service import PoolingAdapter
                self._adapters[name] = PoolingAdapter()
            elif name == "routing":
                from app.services.ai.routing.service import RoutingAdapter
                self._adapters[name] = RoutingAdapter()
            else:
                raise ValueError(f"Unregistered adapter: {name}")
        return self._adapters[name]

    def status(self) -> list[dict[str, Any]]:
        result = []
        for name, entry in self.entries.items():
            if not entry.get("enabled", True):
                state, detail = "Disabled", "Model disabled in registry configuration"
            elif name in self._loaded:
                state = "Available"
                detail = ("Route integration loaded; provider connectivity is checked when optimizing routes"
                          if entry.get("adapter") == "routing" else "Model loaded and health check passed")
            elif name in self._errors:
                state, detail = "Error", self._errors[name]
            elif entry.get("adapter") == "routing" and not self.resolve_artifact_path(entry.get("model_dir", "")).is_dir():
                state, detail = "Not Installed", "Model 3 route integration directory was not found"
            elif entry.get("adapter") == "pooling" and not self.resolve_artifact_path(entry.get("model_dir", "")).is_dir():
                state, detail = "Not Installed", "Configured Model 2 reference directory was not found"
            elif entry.get("adapter") not in {"pooling", "routing"} and not self.resolve_artifact_path(entry["model_file"]).exists():
                state, detail = "Not Installed", "Configured model file was not found"
            else:
                state, detail = "Not Installed", "Model implementation is configured but has not been loaded; reload to check adapter health"
            result.append({"name": name, "purpose": entry["purpose"], "version": entry.get("version", "unversioned"), "status": state, "detail": detail, "model_file": entry.get("model_file") or entry.get("model_dir")})
        return result

    def get(self, name: str) -> dict[str, Any]:
        if name not in self.entries:
            raise KeyError(f"Unknown model: {name}")
        return self.entries[name]

    def reload(self, name: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            self.load_config()
            targets = [name] if name else list(self.entries)
            outcomes = []
            for key in targets:
                entry = self.get(key)
                self._loaded.pop(key, None)
                self._errors.pop(key, None)
                try:
                    if not entry.get("enabled", True):
                        outcomes.append({"name": key, "status": "Disabled", "detail": "Disabled in configuration"}); continue
                    is_pooling = entry.get("adapter") == "pooling"
                    is_routing = entry.get("adapter") == "routing"
                    configured_path = entry.get("model_dir") if is_pooling or is_routing else entry.get("model_file", "")
                    path = self.resolve_artifact_path(configured_path)
                    if (is_pooling or is_routing) and not path.is_dir():
                        raise FileNotFoundError("Configured model integration directory was not found")
                    if not is_pooling and not is_routing and not path.is_file():
                        raise FileNotFoundError("Configured model file was not found")
                    model = self._adapter(entry).load(str(path))
                    if not self._adapter(entry).health_check(model):
                        raise RuntimeError("Adapter health check failed")
                    self._loaded[key] = model
                    detail = ("Route integration loaded; provider connectivity is checked when optimizing routes"
                              if is_routing else "Loaded and health check passed")
                    outcomes.append({"name": key, "status": "Available", "detail": detail})
                except Exception as exc:
                    configured_path = entry.get("model_dir") if entry.get("adapter") in {"pooling", "routing"} else entry.get("model_file", "")
                    artifact_path = self.resolve_artifact_path(configured_path)
                    detail = self._safe_error(exc, artifact_path)
                    self._errors[key] = detail
                    logger.exception("Model reload failed", extra={"model": key})
                    outcomes.append({"name": key, "status": "Error", "detail": detail})
            return outcomes

    def predict(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        entry = self.get(name)
        if not entry.get("enabled", True):
            raise RuntimeError("Model is disabled")
        if name not in self._loaded:
            raise RuntimeError(f"Model is unavailable: {name}; check status and reload after installation")
        try:
            expected_inputs = set(entry.get("input_schema", []))
            supplied_inputs = set(payload)
            missing = sorted(expected_inputs - supplied_inputs)
            extra = sorted(supplied_inputs - expected_inputs)
            if missing or extra:
                raise ValueError(f"Invalid input fields; missing: {missing or 'none'}, unexpected: {extra or 'none'}")
            result = self._adapter(entry).predict(self._loaded[name], payload)
            expected_outputs = entry.get("output_schema", [])
            expected_outputs = set(expected_outputs.keys()) if isinstance(expected_outputs, dict) else set(expected_outputs)
            if not isinstance(result, dict) or not expected_outputs.issubset(result):
                raise ValueError("Adapter returned an invalid output format")
            logger.info("Model prediction completed", extra={"model": name, "version": entry.get("version")})
            return result
        except Exception:
            logger.exception("Model prediction failed", extra={"model": name})
            raise


registry = ModelRegistry(settings.model_registry_path)
