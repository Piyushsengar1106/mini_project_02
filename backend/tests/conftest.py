import os
import tempfile
from pathlib import Path

_test_data = tempfile.TemporaryDirectory(prefix="cpsid-tests-")
_backend = Path(__file__).resolve().parents[1]
os.environ["DATABASE_URL"] = f"sqlite:///{_test_data.name}/test.db"
os.environ["JWT_SECRET"] = "test-only-secret-with-at-least-32-characters"
os.environ["MODEL_REGISTRY_PATH"] = str(_backend / "model_configs" / "model_registry.yaml")
