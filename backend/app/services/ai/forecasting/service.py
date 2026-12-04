from typing import Any
import math
import joblib
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
from app.services.ai.base_model import ModelAdapter

FEATURES = ["Outlet", "ProductId", "Lag_1", "Lag_7", "Rolling_Mean_7", "Rolling_Mean_14", "DayOfWeek", "Month", "DayOfYear"]


class ForecastInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Outlet: str | int
    # The saved pipeline sends ProductId through a numeric transformer.
    ProductId: int = Field(ge=0)
    Lag_1: float = Field(allow_inf_nan=False)
    Lag_7: float = Field(allow_inf_nan=False)
    Rolling_Mean_7: float = Field(allow_inf_nan=False)
    Rolling_Mean_14: float = Field(allow_inf_nan=False)
    DayOfWeek: int = Field(ge=0, le=6)
    Month: int = Field(ge=1, le=12)
    DayOfYear: int = Field(ge=1, le=366)


class ForecastingAdapter(ModelAdapter):
    def load(self, path: str) -> Any:
        # joblib/pickle artifacts can execute code; install only trusted model files.
        return joblib.load(path)

    def health_check(self, model: Any) -> bool:
        """Validate the real pipeline schema and run one finite shape-checked smoke prediction."""
        if not callable(getattr(model, "predict", None)):
            raise RuntimeError("Loaded artifact does not provide a predict method")
        feature_names = getattr(model, "feature_names_in_", None)
        if feature_names is None or list(feature_names) != FEATURES:
            raise RuntimeError("Artifact feature names/order do not match the registered nine-feature schema")
        if getattr(model, "n_features_in_", None) != len(FEATURES):
            raise RuntimeError("Artifact feature count does not match the registered nine-feature schema")

        # Pick an outlet category from the fitted transformer so health checking
        # exercises the same preprocessor with a known categorical value.
        try:
            preprocessor = model.named_steps["preprocess"]
            outlet_encoder = preprocessor.named_transformers_["outlet"]
            outlet = outlet_encoder.categories_[0][0]
            if hasattr(outlet, "item"):
                outlet = outlet.item()
        except (AttributeError, KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Artifact preprocessing does not expose the expected fitted Outlet encoder") from exc

        probe = {
            "Outlet": outlet, "ProductId": 0, "Lag_1": 0.0, "Lag_7": 0.0,
            "Rolling_Mean_7": 0.0, "Rolling_Mean_14": 0.0,
            "DayOfWeek": 0, "Month": 1, "DayOfYear": 1,
        }
        self.predict(model, probe)
        return True

    def predict(self, model: Any, payload: dict[str, Any]) -> dict[str, Any]:
        validated = ForecastInput.model_validate(payload)
        frame = pd.DataFrame([[getattr(validated, feature) for feature in FEATURES]], columns=FEATURES)
        prediction = model.predict(frame)
        if len(prediction) != 1:
            raise ValueError("Forecast model must return exactly one prediction per input row")
        value = float(prediction[0])
        if not math.isfinite(value):
            raise ValueError("Forecast model returned a non-finite prediction")
        return {"predictions": [{"Units_Sold": value}], "target": "Units_Sold", "features": FEATURES}
