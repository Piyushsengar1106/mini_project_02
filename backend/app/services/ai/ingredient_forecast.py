from __future__ import annotations

import math
from datetime import timedelta


UNIT_FACTORS = {
    "g": ("mass", 1.0), "gram": ("mass", 1.0), "grams": ("mass", 1.0),
    "kg": ("mass", 1000.0), "kilogram": ("mass", 1000.0), "kilograms": ("mass", 1000.0),
    "ml": ("volume", 1.0), "millilitre": ("volume", 1.0), "millilitres": ("volume", 1.0), "milliliter": ("volume", 1.0), "milliliters": ("volume", 1.0),
    "l": ("volume", 1000.0), "litre": ("volume", 1000.0), "litres": ("volume", 1000.0), "liter": ("volume", 1000.0), "liters": ("volume", 1000.0),
}


def convert_quantity(value: float, source: str, target: str) -> float | None:
    """Convert only explicit mass/volume units or identical units; never infer density."""
    s, t = source.strip().casefold(), target.strip().casefold()
    if s == t:
        return value
    sf, tf = UNIT_FACTORS.get(s), UNIT_FACTORS.get(t)
    if not sf or not tf or sf[0] != tf[0]:
        return None
    return value * sf[1] / tf[1]


def recursive_product_forecast(outlet_code: str, product_id: str, observations, predictor):
    """Forecast the seven days following 14 explicit, contiguous daily observations."""
    ordered = sorted(observations, key=lambda item: item.sales_date)
    if len(ordered) < 14:
        return None, "fewer than 14 explicit daily sales observations"
    ordered = ordered[-14:]
    if any((ordered[i].sales_date - ordered[i - 1].sales_date).days != 1 for i in range(1, 14)):
        return None, "sales history has missing dates; missing days are not assumed to be zero"
    values = [float(item.units_sold) for item in ordered]
    predictions = []
    for offset in range(1, 8):
        day = ordered[-1].sales_date + timedelta(days=offset)
        features = {
            "Outlet": outlet_code, "ProductId": product_id,
            "Lag_1": values[-1], "Lag_7": values[-7],
            "Rolling_Mean_7": sum(values[-7:]) / 7,
            "Rolling_Mean_14": sum(values[-14:]) / 14,
            "DayOfWeek": day.weekday(), "Month": day.month, "DayOfYear": day.timetuple().tm_yday,
        }
        value = float(predictor(features))
        if not math.isfinite(value):
            raise ValueError("Forecast model returned a non-finite prediction")
        value = max(0.0, value)
        predictions.append({"date": day.isoformat(), "units_sold": value})
        values.append(value)
    return predictions, None
