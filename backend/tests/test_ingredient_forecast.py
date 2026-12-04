from datetime import date, timedelta
from types import SimpleNamespace

from app.services.ai.ingredient_forecast import convert_quantity, recursive_product_forecast


def test_explicit_unit_conversions_do_not_guess_density():
    assert convert_quantity(1, "kg", "g") == 1000
    assert convert_quantity(1500, "ml", "L") == 1.5
    assert convert_quantity(1, "kg", "L") is None
    assert convert_quantity(1, "each", "piece") is None


def test_recursive_forecast_updates_lags_and_rejects_date_gaps():
    start = date(2025, 1, 1)
    rows = [SimpleNamespace(sales_date=start + timedelta(days=i), units_sold=float(i + 1)) for i in range(14)]
    seen = []

    def predictor(features):
        seen.append(features)
        return features["Lag_1"] + 1

    predictions, reason = recursive_product_forecast("O1", "P1", rows, predictor)
    assert reason is None
    assert len(predictions) == 7
    assert seen[0]["Lag_1"] == 14
    assert seen[0]["Lag_7"] == 8
    assert seen[1]["Lag_1"] == predictions[0]["units_sold"]
    assert seen[1]["Rolling_Mean_7"] != seen[0]["Rolling_Mean_7"]

    rows[-1].sales_date += timedelta(days=1)
    predictions, reason = recursive_product_forecast("O1", "P1", rows, predictor)
    assert predictions is None
    assert "missing dates" in reason
