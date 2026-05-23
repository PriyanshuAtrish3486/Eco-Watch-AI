"""
next_day_predictor.py
Predicts next-day weather & AQI from the last 30 days of Open-Meteo data.

AQI prediction  →  RandomForestRegressor (aqi_model.pkl)
                   Features: temperature, humidity, wind_speed
                   Trained with scikit-learn; loaded via joblib.

All other metrics (temp, humidity, wind, precipitation, PM2.5/PM10)
→  exponentially-weighted moving average + linear trend nudge
   (same statistical approach as the original predictor).
"""

import os
import warnings
from datetime import datetime, timedelta

import joblib
import pandas as pd

# ── Model path ────────────────────────────────────────────────────────────────
_MODEL_PATH = os.path.join(os.path.dirname(__file__), "aqi_model.pkl")
_rf_model = None   # lazy-loaded once on first call

def _load_model():
    global _rf_model
    if _rf_model is None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            _rf_model = joblib.load(_MODEL_PATH)
    return _rf_model


def _ml_predict_aqi(temperature, humidity, wind_speed):
    """
    Use the RandomForestRegressor to predict AQI.
    Returns a float, or None if the model can't be loaded / inputs are missing.
    """
    if temperature is None or humidity is None or wind_speed is None:
        return None
    try:
        model = _load_model()
        df = pd.DataFrame(
            [[float(temperature), float(humidity), float(wind_speed)]],
            columns=["temperature", "humidity", "wind_speed"],
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pred = model.predict(df)
        return float(pred[0])
    except Exception:
        return None


# ── Statistical helpers (unchanged from original) ─────────────────────────────

def _safe(val):
    """Return float or None."""
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _weighted_avg(values, decay=0.92):
    """
    Exponentially weighted average — recent days get more weight.
    decay < 1 means older values matter less.
    """
    total_w = 0.0
    total   = 0.0
    w = 1.0
    for v in reversed(values):       # most recent first
        if v is not None:
            total   += v * w
            total_w += w
        w *= decay
    return total / total_w if total_w else None


def _linear_trend(values):
    """
    Simple least-squares slope over the last N valid points.
    Returns expected change per day (slope).
    """
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    n = len(pts)
    if n < 3:
        return 0.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x_mean = sum(xs) / n
    y_mean = sum(ys) / n
    num = sum((xs[i] - x_mean) * (ys[i] - y_mean) for i in range(n))
    den = sum((xs[i] - x_mean) ** 2 for i in range(n))
    return num / den if den else 0.0


def _stat_predict(series):
    """Weighted avg + half the trend nudge (statistical baseline)."""
    wa    = _weighted_avg(series)
    trend = _linear_trend(series)
    if wa is None:
        return None
    return round(wa + trend * 0.5, 1)


# ── Advisory helpers (unchanged) ──────────────────────────────────────────────

def _aqi_category(aqi):
    if aqi is None:
        return "Unknown", "—"
    if aqi <= 50:
        return "Good", "✅ Air quality is satisfactory. Safe for all."
    elif aqi <= 100:
        return "Moderate", "⚠ Acceptable air quality. Sensitive people should limit prolonged outdoor exertion."
    elif aqi <= 150:
        return "Unhealthy for Sensitive Groups", "😷 Children, elderly & those with respiratory conditions should reduce outdoor activity."
    elif aqi <= 200:
        return "Unhealthy", "🚫 Everyone may begin to experience health effects. Wear mask outdoors."
    elif aqi <= 300:
        return "Very Unhealthy", "☣ Health alert — everyone should avoid prolonged outdoor exertion."
    else:
        return "Hazardous", "🔴 Emergency conditions. Stay indoors."


def _heat_advice(temp):
    if temp is None:
        return "—"
    if temp >= 42:
        return "🔥 Extreme heat — heatstroke risk very high. Stay indoors."
    elif temp >= 38:
        return "🥵 Very hot — avoid outdoor activity between 11am–4pm."
    elif temp >= 33:
        return "⚠ Warm — stay hydrated and limit strenuous outdoor activity."
    elif temp >= 25:
        return "✅ Pleasant temperature — normal outdoor activities fine."
    else:
        return "🧥 Cool — light layers recommended."


def _rain_advice(precip, humidity):
    if precip is None:
        return "☀ No significant rainfall expected."
    if precip >= 10:
        return "🌧 Heavy rainfall likely — carry umbrella, expect waterlogging."
    elif precip >= 3:
        return "🌦 Moderate rain expected — carry umbrella."
    elif precip >= 0.5:
        return "🌂 Light showers possible."
    elif humidity and humidity > 75:
        return "🌫 High humidity — mist or drizzle possible."
    else:
        return "☀ No significant rainfall expected."


def _wind_advice(wind):
    if wind is None:
        return "—"
    if wind >= 50:
        return "🌪 Strong winds — secure loose objects, avoid tall trees."
    elif wind >= 30:
        return "💨 Moderately strong winds — caution while driving."
    elif wind >= 15:
        return "🍃 Breezy — pleasant conditions."
    else:
        return "😌 Calm winds."


def _confidence(n_records, ml_used):
    """
    Confidence label.  ML model earns a small bonus because it captures
    non-linear feature interactions that the stat model misses.
    """
    if n_records >= 25:
        base_label, base_pct = "High",   92
    elif n_records >= 15:
        base_label, base_pct = "Medium", 75
    elif n_records >= 7:
        base_label, base_pct = "Low",    55
    else:
        base_label, base_pct = "Very Low", 35

    if ml_used and n_records >= 7:
        base_pct = min(98, base_pct + 4)   # small ML bonus, capped

    return base_label, base_pct


# ── Main public function ───────────────────────────────────────────────────────

def predict_next_day(records):
    """
    Given a list of 30-day combined records (from get_combined_history),
    returns a dict with next-day predictions for all key metrics.

    AQI is predicted by the RandomForestRegressor (aqi_model.pkl).
    If the model is unavailable, falls back to the statistical predictor.
    """
    if not records:
        return None

    tomorrow_label = (datetime.utcnow() + timedelta(days=1)).strftime("%A, %d %B %Y")
    tomorrow       = (datetime.utcnow() + timedelta(days=1)).strftime("%Y-%m-%d")

    # Extract time-series (oldest → newest)
    temp_avg  = [_safe(r.get("temp_avg"))      for r in records]
    temp_max  = [_safe(r.get("temp_max"))      for r in records]
    temp_min  = [_safe(r.get("temp_min"))      for r in records]
    humidity  = [_safe(r.get("humidity"))      for r in records]
    wind      = [_safe(r.get("wind_speed"))    for r in records]
    precip    = [_safe(r.get("precipitation")) for r in records]
    aqi_hist  = [_safe(r.get("aqi"))           for r in records]
    pm25      = [_safe(r.get("pm25"))          for r in records]
    pm10      = [_safe(r.get("pm10"))          for r in records]

    valid_aqi = [v for v in aqi_hist if v is not None]
    n_valid   = len(valid_aqi)

    # ── Stat predictions for weather metrics ──────────────────────────────────
    p_temp_avg = _stat_predict(temp_avg)
    p_temp_max = _stat_predict(temp_max)
    p_temp_min = _stat_predict(temp_min)
    p_humidity = _stat_predict(humidity)
    p_wind     = _stat_predict(wind)
    p_precip   = max(0.0, _stat_predict(precip) or 0.0)
    p_pm25     = max(0.0, _stat_predict(pm25)   or 0.0)
    p_pm10     = max(0.0, _stat_predict(pm10)   or 0.0)

    if p_humidity is not None:
        p_humidity = max(0.0, min(100.0, p_humidity))

    # ── ML AQI prediction ─────────────────────────────────────────────────────
    ml_aqi   = _ml_predict_aqi(p_temp_avg, p_humidity, p_wind)
    ml_used  = ml_aqi is not None

    if ml_used:
        # Blend: 70 % ML  +  30 % statistical baseline
        # This softens outlier RF predictions when historical data is thin.
        stat_aqi = max(0.0, _stat_predict(aqi_hist) or 0.0)
        if n_valid >= 15:
            # Enough history — trust the RF more
            p_aqi = round(0.70 * ml_aqi + 0.30 * stat_aqi, 1)
        else:
            # Thin history — lean on the stat model
            p_aqi = round(0.40 * ml_aqi + 0.60 * stat_aqi, 1)
        p_aqi = max(0.0, p_aqi)
        aqi_source = "ML (RandomForest)"
    else:
        # Fallback: pure statistical prediction
        p_aqi      = max(0.0, _stat_predict(aqi_hist) or 0.0)
        aqi_source = "Statistical"

    # ── Advisory labels ───────────────────────────────────────────────────────
    aqi_cat, aqi_advice      = _aqi_category(p_aqi)
    confidence_lbl, conf_pct = _confidence(n_valid, ml_used)

    avg_aqi_30 = round(sum(valid_aqi) / len(valid_aqi), 1) if valid_aqi else None
    if avg_aqi_30 and p_aqi:
        diff = round(p_aqi - avg_aqi_30, 1)
        if diff > 10:
            aqi_trend_label = f"📈 +{diff} worse than 30-day avg"
        elif diff < -10:
            aqi_trend_label = f"📉 {diff} better than 30-day avg"
        else:
            aqi_trend_label = "➡ Similar to 30-day avg"
    else:
        aqi_trend_label = "—"

    return {
        "date":            tomorrow,
        "date_label":      tomorrow_label,
        "temp_avg":        p_temp_avg,
        "temp_max":        p_temp_max,
        "temp_min":        p_temp_min,
        "humidity":        p_humidity,
        "wind_speed":      p_wind,
        "precipitation":   round(p_precip, 2),
        "aqi":             round(p_aqi, 1),
        "pm25":            round(p_pm25, 1),
        "pm10":            round(p_pm10, 1),
        "aqi_category":    aqi_cat,
        "aqi_advice":      aqi_advice,
        "heat_advice":     _heat_advice(p_temp_avg),
        "rain_advice":     _rain_advice(p_precip, p_humidity),
        "wind_advice":     _wind_advice(p_wind),
        "aqi_trend":       aqi_trend_label,
        "confidence":      confidence_lbl,
        "confidence_pct":  conf_pct,
        "based_on_days":   n_valid,
        # Extra metadata — useful for the dashboard "how was this computed?" tooltip
        "aqi_source":      aqi_source,
        "ml_available":    ml_used,
    }
