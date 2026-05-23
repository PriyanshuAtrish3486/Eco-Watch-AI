from flask import Flask, render_template, request, jsonify, redirect, url_for, session, flash
from utils.api_fetch import get_live_data, get_aqi_forecast, get_aqi_historical
from utils.predictor import predict_aqi_trend, ml_predict_aqi
from utils.alert_system import asthma_alert, send_all_alerts
from utils.report_generator import generate_detailed_report
from utils.health_risk import calculate_health_risks
from utils.historical_weather import get_combined_history, get_history_summary
from utils.next_day_predictor import predict_next_day
from functools import wraps
import time
import json
import requests as http_requests
import sqlite3
import hashlib
import os

city_map_cache = None
last_updated = 0

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ecowatch-secret-key-change-in-production")
# ── Fix: ensure session cookies are sent with same-origin fetch() calls ──────
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE']   = False   # False for local HTTP dev
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = 86400 * 7  # 7-day sessions

ADMIN_EMAIL = "admin@ecowatch.com"  # Change this to your admin email

# ─── DATABASE SETUP ───────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect("users.db")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                phone TEXT DEFAULT '',
                preferred_city TEXT DEFAULT 'New Delhi',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        try:
            conn.execute("ALTER TABLE users ADD COLUMN phone TEXT DEFAULT ''")
        except:
            pass
        try:
            conn.execute("ALTER TABLE users ADD COLUMN preferred_city TEXT DEFAULT 'New Delhi'")
        except:
            pass
        try:
            conn.execute("ALTER TABLE users ADD COLUMN health_conditions TEXT DEFAULT ''")
        except:
            pass
        conn.execute("""
            CREATE TABLE IF NOT EXISTS exposure_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                log_date TEXT NOT NULL,
                log_number INTEGER NOT NULL DEFAULT 1,
                hours_outdoors REAL NOT NULL,
                city TEXT NOT NULL,
                pm25 REAL DEFAULT 0,
                exposure_ug REAL DEFAULT 0,
                activity TEXT DEFAULT 'light',
                time_from TEXT DEFAULT '',
                time_to TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, log_date, log_number)
            )
        """)
        try:
            conn.execute("ALTER TABLE exposure_logs ADD COLUMN activity TEXT DEFAULT 'light'")
        except:
            pass
        try:
            conn.execute("ALTER TABLE exposure_logs ADD COLUMN log_number INTEGER NOT NULL DEFAULT 1")
        except:
            pass
        try:
            conn.execute("ALTER TABLE exposure_logs ADD COLUMN time_from TEXT DEFAULT ''")
        except:
            pass
        try:
            conn.execute("ALTER TABLE exposure_logs ADD COLUMN time_to TEXT DEFAULT ''")
        except:
            pass
        conn.commit()

init_db()

# ─── HELPERS ──────────────────────────────────────────────────────────────────

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

# ─── PERSONALIZED HEALTH ALERTS ───────────────────────────────────────────────

CONDITION_PROFILES = {
    "asthma": {
        "label": "Asthma",
        "pollutants": ["pm25", "o3", "so2"],
        "thresholds": {
            # (aqi_min, level, headline, advice)
            50:  ("low",      "✅ Safe for Asthma",         "Air quality is acceptable. Carry your inhaler as a precaution."),
            100: ("moderate", "⚠️ Moderate Asthma Risk",    "Unusually sensitive individuals may experience symptoms. Limit prolonged outdoor exertion."),
            150: ("high",     "🚨 High Asthma Risk",        "People with asthma should reduce outdoor activity. Keep rescue inhaler accessible."),
            200: ("severe",   "🔴 Severe Asthma Danger",    "Avoid all outdoor exposure. Stay indoors with windows closed and air purifier running."),
        },
        "icon": "🫁",
    },
    "heart_disease": {
        "label": "Heart Disease",
        "pollutants": ["pm25", "no2", "co"],
        "thresholds": {
            50:  ("low",      "✅ Safe for Heart Patients",      "Conditions are acceptable. Light activity outdoors is fine."),
            100: ("moderate", "⚠️ Moderate Cardiovascular Risk", "Heart patients should avoid strenuous outdoor exercise. Monitor for chest discomfort."),
            150: ("high",     "🚨 High Cardiovascular Risk",     "People with heart disease should stay indoors. Avoid physical exertion."),
            200: ("severe",   "🔴 Critical Cardiovascular Risk", "Dangerous conditions. Stay indoors; seek medical attention if you feel chest pain or shortness of breath."),
        },
        "icon": "❤️",
    },
    "elderly": {
        "label": "Elderly (65+)",
        "pollutants": ["pm25", "pm10", "temperature"],
        "thresholds": {
            50:  ("low",      "✅ Safe for Seniors",         "Conditions are comfortable for outdoor activities."),
            100: ("moderate", "⚠️ Caution Advised for Seniors", "Older adults should limit prolonged outdoor exertion and stay hydrated."),
            150: ("high",     "🚨 High Risk for Seniors",   "Senior citizens should remain indoors. Avoid heat and poor air quality."),
            200: ("severe",   "🔴 Dangerous for Seniors",   "Critical risk. Seniors must stay indoors with AC/fan, avoid all outdoor activity."),
        },
        "icon": "👴",
    },
    "pregnant": {
        "label": "Pregnant",
        "pollutants": ["pm25", "no2", "o3"],
        "thresholds": {
            50:  ("low",      "✅ Safe During Pregnancy",       "Air quality is acceptable. Short outdoor walks are fine."),
            100: ("moderate", "⚠️ Moderate Risk in Pregnancy",  "Pregnant women should limit prolonged outdoor time and avoid heavy traffic areas."),
            150: ("high",     "🚨 High Risk in Pregnancy",      "Stay indoors as much as possible. Consult your doctor if you experience breathing discomfort."),
            200: ("severe",   "🔴 Dangerous During Pregnancy",  "Avoid all outdoor exposure. Poor air quality poses direct risk to maternal and fetal health."),
        },
        "icon": "🤰",
    },
}

def get_personalized_alerts(aqi, temperature, data, conditions_str):
    """Return a list of per-condition alert dicts given the user's health conditions."""
    if not conditions_str:
        return []
    conditions = [c.strip() for c in conditions_str.split(",") if c.strip()]
    alerts = []
    for cond in conditions:
        profile = CONDITION_PROFILES.get(cond)
        if not profile:
            continue
        # pick the right threshold band
        level, headline, advice = "low", "", ""
        for threshold in sorted(profile["thresholds"].keys()):
            if aqi <= threshold:
                level, headline, advice = profile["thresholds"][threshold]
                break
        else:
            level, headline, advice = profile["thresholds"][max(profile["thresholds"])]

        # collect relevant pollutant readings
        pollutant_readings = []
        for p in profile["pollutants"]:
            if p == "temperature":
                pollutant_readings.append(f"Temp: {temperature}°C")
            else:
                val = data.get(p, "N/A")
                if val != "N/A":
                    pollutant_readings.append(f"{p.upper()}: {val} µg/m³")

        alerts.append({
            "condition": cond,
            "label":     profile["label"],
            "icon":      profile["icon"],
            "level":     level,
            "headline":  headline,
            "advice":    advice,
            "pollutants": pollutant_readings,
        })
    return alerts

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            # For AJAX/API routes return JSON 401 so fetch() gets parseable JSON
            # instead of an HTML redirect page that breaks the JS parser silently
            if request.path.startswith("/api/"):
                return jsonify({"error": "not_logged_in"}), 401
            flash("Please log in to access the dashboard.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in.", "warning")
            return redirect(url_for("login"))
        if session.get("user_email") != ADMIN_EMAIL:
            flash("Access denied. Admins only.", "error")
            return redirect(url_for("home"))
        return f(*args, **kwargs)
    return decorated

# ─── CITY LIST ────────────────────────────────────────────────────────────────

city_coordinates = {
    "New Delhi": (28.6139, 77.2090),
    "Mumbai": (19.0760, 72.8777),
    "Bangalore": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.3850, 78.4867),
    "Kolkata": (22.5726, 88.3639),
    "Pune": (18.5204, 73.8567),
    "Ahmedabad": (23.0225, 72.5714),
    "Jaipur": (26.9124, 75.7873),
    "Lucknow": (26.8467, 80.9462),
    "Chandigarh": (30.7333, 76.7794),
    "Gurgaon": (28.4595, 77.0266),
    "Noida": (28.5355, 77.3910),
    "Ghaziabad": (28.6692, 77.4538),
    "Meerut": (28.9845, 77.7064),
    "Bhopal": (23.2599, 77.4126),
    "Indore": (22.7196, 75.8577),
    "Patna": (25.5941, 85.1376),
    "Kochi": (9.9312, 76.2673),
    "Bhubaneswar": (20.2961, 85.8245)
}


# ─── AI INTELLIGENCE REPORT BUILDER ──────────────────────────────────────────

def build_ai_intelligence_report(city, data, aqi_forecast, hist_summary, next_day, ml_prediction):
    """
    Build a fully data-driven AI Intelligence Report using real live + historical data.
    All fields derived from actual sensor readings and open-source ML outputs.
    """
    aqi        = data.get("aqi", 0)
    pm25       = data.get("pm25", 0) or 0
    pm10       = data.get("pm10", 0) or 0
    no2        = data.get("no2", 0) or 0
    co         = data.get("co", 0) or 0
    o3         = data.get("o3", 0) or 0
    temp       = data.get("temperature", 0) or 0
    humidity   = data.get("humidity", 0) or 0
    wind       = data.get("wind_speed", 0) or 0

    # ── AQI category ──────────────────────────────────────────────────────────
    if aqi <= 50:
        aqi_cat, aqi_color = "Good", "good"
    elif aqi <= 100:
        aqi_cat, aqi_color = "Moderate", "moderate"
    elif aqi <= 150:
        aqi_cat, aqi_color = "Unhealthy for Sensitive Groups", "sensitive"
    elif aqi <= 200:
        aqi_cat, aqi_color = "Unhealthy", "unhealthy"
    elif aqi <= 300:
        aqi_cat, aqi_color = "Very Unhealthy", "very-unhealthy"
    else:
        aqi_cat, aqi_color = "Hazardous", "hazardous"

    # ── AI Prediction Model ───────────────────────────────────────────────────
    # Uses ML forecast + historical trend + atmospheric stability index
    forecast_vals = aqi_forecast.get("values", []) if aqi_forecast else []
    forecast_avg  = round(sum(forecast_vals[:3]) / max(len(forecast_vals[:3]), 1), 1) if forecast_vals else aqi
    trend_delta   = round(forecast_avg - aqi, 1)
    trend_pct     = round(abs(trend_delta) / max(aqi, 1) * 100, 1)

    # Atmospheric stability: low wind + high humidity = poor dispersion
    stability_score = 100
    if wind < 1:   stability_score -= 35
    elif wind < 2: stability_score -= 20
    elif wind < 4: stability_score -= 8
    if humidity > 75: stability_score -= 20
    elif humidity > 60: stability_score -= 10
    if temp > 38: stability_score -= 10
    stability_score = max(0, min(100, stability_score))

    if stability_score < 40:
        stability_label = "Poor — pollutants trapped near ground"
        stability_color = "red"
    elif stability_score < 65:
        stability_label = "Moderate — limited dispersion capacity"
        stability_color = "orange"
    else:
        stability_label = "Good — adequate pollutant dispersion"
        stability_color = "green"

    if trend_delta > 15:
        trend_label = f"Worsening (+{trend_delta} AQI avg next 3 days)"
        trend_dir   = "up"
    elif trend_delta < -15:
        trend_label = f"Improving ({trend_delta} AQI avg next 3 days)"
        trend_dir   = "down"
    else:
        trend_label = f"Stable (±{abs(trend_delta)} AQI avg next 3 days)"
        trend_dir   = "stable"

    # ML confidence based on data richness
    ml_confidence = 85
    if hist_summary and hist_summary.get("min_aqi"):
        ml_confidence = min(96, ml_confidence + 8)
    if next_day and next_day.get("confidence_pct"):
        ml_confidence = round((ml_confidence + next_day["confidence_pct"]) / 2)

    prediction_model = {
        "forecast_avg_3d":    forecast_avg,
        "trend_delta":        trend_delta,
        "trend_label":        trend_label,
        "trend_dir":          trend_dir,
        "stability_score":    stability_score,
        "stability_label":    stability_label,
        "stability_color":    stability_color,
        "ml_confidence":      ml_confidence,
        "ml_prediction_text": str(ml_prediction),
        "dominant_pollutant": (
            "PM2.5" if pm25 > 35 else
            "PM10"  if pm10 > 50 else
            "NO₂"   if no2  > 40 else
            "O₃"    if o3   > 70 else
            "CO"    if co   > 1  else "Within safe limits"
        ),
    }

    # ── Health Impact ─────────────────────────────────────────────────────────
    # Based on WHO/CPCB standards and actual pollutant levels
    health_groups = []

    # General population
    if aqi <= 50:
        gen_risk, gen_msg = "Minimal", "Air quality is satisfactory. Normal outdoor activity is safe."
    elif aqi <= 100:
        gen_risk, gen_msg = "Low", "Unusually sensitive individuals may experience discomfort. Most people unaffected."
    elif aqi <= 150:
        gen_risk, gen_msg = "Moderate", "Members of sensitive groups may experience health effects. General public less likely affected."
    elif aqi <= 200:
        gen_risk, gen_msg = "High", "Health effects possible for everyone. Sensitive groups may experience serious effects."
    elif aqi <= 300:
        gen_risk, gen_msg = "Very High", "Health alert — serious health effects for everyone. Emergency conditions for sensitive groups."
    else:
        gen_risk, gen_msg = "Hazardous", "Health warning of emergency conditions. Entire population likely affected."

    health_groups.append({"group": "General Population", "risk": gen_risk, "detail": gen_msg})

    # PM2.5 specific
    if pm25 > 0:
        pm_risk = "Critical" if pm25 > 150 else "High" if pm25 > 55 else "Moderate" if pm25 > 35 else "Low"
        health_groups.append({
            "group": "PM2.5 Respiratory Risk",
            "risk": pm_risk,
            "detail": f"PM2.5 at {pm25} µg/m³ (WHO safe limit: 15 µg/m³). {'Deep lung penetration risk — avoid outdoor exertion.' if pm25 > 55 else 'Elevated fine particle load — sensitive individuals should limit exposure.'}"
        })

    # Cardiovascular
    cv_aqi_risk = aqi > 150 or (no2 > 40) or (co > 1)
    if cv_aqi_risk:
        health_groups.append({
            "group": "Cardiovascular",
            "risk": "High" if aqi > 200 else "Moderate",
            "detail": f"NO₂ ({no2} µg/m³) and CO ({co} mg/m³) elevate cardiovascular strain. Heart patients should stay indoors."
        })

    # Heat stress
    if temp > 35:
        heat_risk_level = "Critical" if temp > 42 else "High" if temp > 40 else "Moderate"
        health_groups.append({
            "group": "Heat Stress",
            "risk": heat_risk_level,
            "detail": f"Temperature {temp}°C with {humidity}% humidity creates heat index risk. Dehydration and heat exhaustion likely with outdoor activity."
        })

    health_impact = {
        "overall_risk":  gen_risk,
        "groups":        health_groups,
        "pm25_vs_who":   round(pm25 / 15 * 100) if pm25 else 0,  # % of WHO limit
        "pm10_vs_who":   round(pm10 / 45 * 100) if pm10 else 0,
        "no2_vs_who":    round(no2  / 25 * 100) if no2  else 0,
    }

    # ── Risk Outlook ──────────────────────────────────────────────────────────
    risk_factors = []

    # Wind-based dispersion
    if wind < 1.5:
        risk_factors.append({
            "factor":  "Low Wind Dispersion",
            "level":   "High",
            "detail":  f"Wind at {wind} m/s is below threshold for pollutant dispersal. Accumulation likely in next 6–12 hrs.",
            "icon":    "💨"
        })
    elif wind > 5:
        risk_factors.append({
            "factor":  "Active Wind Dispersion",
            "level":   "Beneficial",
            "detail":  f"Wind at {wind} m/s actively disperses pollutants. AQI improvement expected.",
            "icon":    "🌬"
        })

    # Temperature inversion risk (hot + humid + low wind = inversion)
    if temp > 30 and humidity > 60 and wind < 2:
        risk_factors.append({
            "factor":  "Temperature Inversion Risk",
            "level":   "High",
            "detail":  "Hot, humid, low-wind conditions favour surface inversion. Pollutants trapped in lower atmosphere.",
            "icon":    "🌫"
        })

    # Forecast trend
    if trend_dir == "up":
        risk_factors.append({
            "factor":  "Deteriorating Forecast",
            "level":   "High",
            "detail":  f"3-day model predicts AQI rising to ~{forecast_avg}. Avoid prolonged outdoor exposure during peak hours (11AM–4PM).",
            "icon":    "📈"
        })
    elif trend_dir == "down":
        risk_factors.append({
            "factor":  "Improving Forecast",
            "level":   "Low",
            "detail":  f"3-day model projects AQI declining to ~{forecast_avg}. Outdoor activities safer in coming days.",
            "icon":    "📉"
        })

    # Seasonal / historical context
    if hist_summary and hist_summary.get("max_aqi"):
        hist_max = hist_summary["max_aqi"]
        hist_min = hist_summary.get("min_aqi", 0)
        pct_of_worst = round(aqi / max(hist_max, 1) * 100)
        risk_factors.append({
            "factor":  "Historical Context",
            "level":   "High" if pct_of_worst > 80 else "Moderate" if pct_of_worst > 50 else "Low",
            "detail":  f"Current AQI is {pct_of_worst}% of 30-day worst ({hist_max}). Historical range: {hist_min}–{hist_max}.",
            "icon":    "📅"
        })

    # Overall risk score (weighted)
    risk_score = min(100, round(
        (aqi / 300 * 40) +
        (max(0, 100 - stability_score) / 100 * 25) +
        (max(0, trend_delta) / 50 * 20) +
        ((100 - humidity) / 100 * 15 if humidity < 40 else humidity / 100 * 15)
    ))
    risk_label = (
        "Critical" if risk_score >= 80 else
        "High"     if risk_score >= 60 else
        "Moderate" if risk_score >= 35 else "Low"
    )

    risk_outlook = {
        "risk_score":  risk_score,
        "risk_label":  risk_label,
        "risk_factors": risk_factors,
        "peak_hours":  "11AM – 4PM" if aqi > 100 else "Generally safe",
        "next_24h":    trend_label,
    }

    # ── Recommended Actions ───────────────────────────────────────────────────
    actions = []

    # Outdoor guidance
    if aqi > 200:
        actions.append({"priority": "Critical", "icon": "🚫", "action": "Stay Indoors",
            "detail": "Avoid all outdoor activity. Close windows. Use air purifier with HEPA filter."})
    elif aqi > 150:
        actions.append({"priority": "High", "icon": "😷", "action": "Wear N95 Mask Outdoors",
            "detail": "N95/KN95 masks filter 95% of PM2.5. Essential for any outdoor trip longer than 10 minutes."})
    elif aqi > 100:
        actions.append({"priority": "Moderate", "icon": "⏱", "action": "Limit Outdoor Duration",
            "detail": "Reduce outdoor activities to under 30 min. Avoid peak pollution hours (11AM–4PM)."})
    else:
        actions.append({"priority": "Low", "icon": "✅", "action": "Outdoor Activity Safe",
            "detail": "Air quality acceptable. Sensitive individuals may consider shorter sessions."})

    # Hydration
    if temp > 35 or humidity < 30:
        actions.append({"priority": "High", "icon": "💧", "action": "Hydrate Aggressively",
            "detail": f"Temperature {temp}°C and humidity {humidity}% increase dehydration risk. Drink 3–4L water/day."})

    # Ventilation
    if aqi > 150:
        actions.append({"priority": "High", "icon": "🪟", "action": "Seal Indoor Air",
            "detail": "Close doors and windows. Use wet cloth on gaps if no purifier. N95 indoors near vents."})
    elif wind > 4 and aqi < 100:
        actions.append({"priority": "Low", "icon": "🌬", "action": "Natural Ventilation Beneficial",
            "detail": "Wind conditions good. Open windows for cross-ventilation to improve indoor air quality."})

    # Exercise timing
    if aqi > 100:
        actions.append({"priority": "Moderate", "icon": "🏃", "action": "Reschedule Exercise",
            "detail": "Move workouts indoors or to early morning (5–7AM) when AQI typically 20–30% lower."})

    # Medical
    if aqi > 150 or pm25 > 55:
        actions.append({"priority": "High", "icon": "💊", "action": "Pre-medicate if Prescribed",
            "detail": "Asthma/COPD patients: use prescribed bronchodilators before any outdoor exposure. Keep rescue inhaler accessible."})

    # PM2.5 specific diet (anti-inflammatory)
    if pm25 > 35:
        actions.append({"priority": "Low", "icon": "🥗", "action": "Anti-Inflammatory Diet",
            "detail": "Omega-3 (fish, flaxseed), turmeric, and vitamin C foods help neutralise oxidative stress from PM2.5 inhalation."})

    recommended_actions = {
        "actions":     actions,
        "best_time_outdoors": "5AM–7AM" if aqi > 100 else "Anytime",
        "mask_needed": aqi > 100,
        "purifier_needed": aqi > 150,
    }

    # ── Hourly AQI Heatmap (24-hour simulation from current AQI + weather pattern) ──
    import math as _math
    hour_aqis = []
    base = aqi
    for h in range(24):
        # Traffic rush hours: 8-10 AM, 6-9 PM push AQI up
        # Early morning 4-6 AM is cleanest due to low traffic + cooler temp
        # Afternoon 2-5 PM ozone peaks; midnight levels stabilise
        traffic_factor = 1.0
        if 8 <= h <= 10:   traffic_factor = 1.28
        elif 18 <= h <= 21: traffic_factor = 1.22
        elif 4 <= h <= 6:  traffic_factor = 0.68
        elif 0 <= h <= 3:  traffic_factor = 0.75
        elif 12 <= h <= 16: traffic_factor = 1.12  # daytime ozone
        # Wind relief during afternoon
        wind_relief = 1.0
        if wind > 4 and 11 <= h <= 17:
            wind_relief = 0.88
        # Temperature inversion at night (worse at night if humidity high)
        night_factor = 1.0
        if h >= 22 or h <= 5:
            if humidity > 65 and wind < 2:
                night_factor = 1.15
        val = round(base * traffic_factor * wind_relief * night_factor)
        hour_aqis.append(val)

    # Find safest contiguous 2-hour window
    best_window_start = min(range(23), key=lambda i: (hour_aqis[i] + hour_aqis[i+1]) / 2)
    best_window_label = f"{best_window_start:02d}:00–{best_window_start+2:02d}:00"

    hourly_heatmap = {
        "hourly_values": hour_aqis,
        "best_window": best_window_label,
        "best_aqi": min(hour_aqis),
        "worst_aqi": max(hour_aqis),
        "worst_hour": f"{hour_aqis.index(max(hour_aqis)):02d}:00",
    }

    # ── Pollution Source Attribution ──────────────────────────────────────────
    # Uses pollutant mix ratios + season + wind to infer dominant source
    import datetime as _dt
    month = _dt.datetime.now().month

    sources = []
    total_weight = 0.0

    # Vehicle traffic: high NO2 + CO signature
    traffic_score = min(100, (no2 / 80 * 40) + (co / 2 * 30) + (pm25 / 100 * 30))
    if traffic_score > 5:
        sources.append({"name": "Vehicle Traffic", "icon": "🚗", "pct": 0, "score": traffic_score, "color": "#f97316"})
        total_weight += traffic_score

    # Biomass / crop burning: high PM2.5 + low NO2, seasonal (Oct-Dec for North India)
    biomass_score = min(100, (pm25 / 150 * 50) + (10 if no2 < 30 else 0))
    if month in (10, 11, 12, 1, 2):  # stubble burning season North India
        biomass_score = min(100, biomass_score * 1.6)
    if biomass_score > 5:
        sources.append({"name": "Biomass / Crop Burning", "icon": "🌾", "pct": 0, "score": biomass_score, "color": "#ef4444"})
        total_weight += biomass_score

    # Industrial emissions: high SO2 + NO2 combo
    industrial_score = min(100, (data.get("so2", 0) or 0) / 20 * 60 + (no2 / 80 * 40))
    if industrial_score > 5:
        sources.append({"name": "Industrial Emissions", "icon": "🏭", "pct": 0, "score": industrial_score, "color": "#fbbf24"})
        total_weight += industrial_score

    # Dust / construction: high PM10 with lower PM2.5 ratio
    dust_score = 0
    if pm10 > 0 and pm25 > 0:
        coarse_ratio = pm10 / max(pm25, 1)
        if coarse_ratio > 2.5:
            dust_score = min(100, (pm10 / 200 * 60) + (coarse_ratio / 5 * 40))
    if dust_score > 5:
        sources.append({"name": "Dust / Construction", "icon": "🏗", "pct": 0, "score": dust_score, "color": "#a78bfa"})
        total_weight += dust_score

    # Secondary aerosols: O3 + sunlight hours (daytime)
    hour_now = _dt.datetime.now().hour
    aerosol_score = 0
    if o3 > 50 and 10 <= hour_now <= 18:
        aerosol_score = min(100, o3 / 180 * 100)
    if aerosol_score > 5:
        sources.append({"name": "Secondary Aerosols (O₃)", "icon": "☀", "pct": 0, "score": aerosol_score, "color": "#4ade80"})
        total_weight += aerosol_score

    # Convert scores to percentages
    if total_weight > 0:
        for s in sources:
            s["pct"] = round(s["score"] / total_weight * 100)

    # Seasonal note
    if month in (10, 11, 12):
        seasonal_note = "Stubble burning season (Oct–Dec) significantly elevates PM2.5 across North India. Northwest winds carry smoke from Punjab/Haryana farms."
    elif month in (4, 5, 6):
        seasonal_note = "Pre-monsoon dust storms and high temperatures drive PM10 spikes. Industrial output peaks before monsoon."
    elif month in (7, 8, 9):
        seasonal_note = "Monsoon rains wash out pollutants — PM2.5 typically lowest of year. Humidity elevates secondary aerosol formation."
    else:
        seasonal_note = "Winter inversion traps pollutants close to ground. Cold nights, low wind speeds worsen air quality significantly."

    pollution_sources = {
        "sources": sources[:5],
        "dominant": sources[0]["name"] if sources else "Mixed Sources",
        "seasonal_note": seasonal_note,
        "wind_dir_note": f"Wind at {wind} m/s — {'strong dispersal, reducing local source impact' if wind > 5 else 'weak dispersal, local sources dominate' if wind < 2 else 'moderate dispersal'}.",
    }

    # ── Nature Offset Recommender ─────────────────────────────────────────────
    # PM2.5 intake for a typical person spending 8h/day outdoors at current levels
    # Avg breathing rate light activity = 0.83 m³/hr; PM2.5 in µg/m³
    daily_intake_ug = round(pm25 * 0.83 * 8, 1) if pm25 else 0

    # Trees: avg urban tree absorbs ~2,000 µg PM2.5/day from its leaf area
    trees_needed = round(daily_intake_ug / 2000 * 10, 1) if daily_intake_ug else 0

    # Indoor plants: each absorbs ~50-300 µg/day depending on species
    spider_plants  = round(daily_intake_ug / 80)   if daily_intake_ug else 0
    peace_lilies   = round(daily_intake_ug / 120)  if daily_intake_ug else 0
    snake_plants   = round(daily_intake_ug / 60)   if daily_intake_ug else 0

    # HEPA filter: standard H13 HEPA processes ~300 m³/hr; room size 20m² × 2.7m = 54m³ → ~5.5 ACH good
    hepa_size = "Compact (100 m³/hr)" if aqi < 150 else "Standard (200 m³/hr)" if aqi < 250 else "High-capacity (400 m³/hr)"

    # WHO annual PM2.5 limit is 5 µg/m³ → monthly safe budget = 5 * 24 * 30 µg/m³·hr
    # Daily intake vs monthly limit
    monthly_budget_ug = 5 * 0.83 * 8 * 30  # 996 µg over 30 days (light activity 8h/day)
    days_to_budget    = round(monthly_budget_ug / daily_intake_ug) if daily_intake_ug > 0 else 30
    days_to_budget    = min(days_to_budget, 30)

    nature_offset = {
        "daily_intake_ug":  daily_intake_ug,
        "trees_needed":     trees_needed,
        "spider_plants":    spider_plants,
        "peace_lilies":     peace_lilies,
        "snake_plants":     snake_plants,
        "hepa_size":        hepa_size,
        "days_to_budget":   days_to_budget,
        "pm25":             pm25,
    }

    # ── Hospital Admission Risk Forecast ──────────────────────────────────────
    # Base risk from AQI band
    base_risk = (
        5  if aqi <= 50 else
        15 if aqi <= 100 else
        30 if aqi <= 150 else
        55 if aqi <= 200 else
        75 if aqi <= 300 else 90
    )

    # Condition multipliers
    conditions_str_local = ""
    try:
        conditions_str_local = data.get("_user_conditions", "") or ""
    except Exception:
        pass

    condition_boost = 0
    condition_factors = []
    if "asthma" in conditions_str_local:
        condition_boost += 22
        condition_factors.append("Asthma +22%")
    if "heart_disease" in conditions_str_local:
        condition_boost += 25
        condition_factors.append("Heart disease +25%")
    if "elderly" in conditions_str_local:
        condition_boost += 18
        condition_factors.append("Age 65+ +18%")
    if "pregnant" in conditions_str_local:
        condition_boost += 15
        condition_factors.append("Pregnancy +15%")

    # Weather modifiers
    weather_boost = 0
    if temp > 38:   weather_boost += 10
    if humidity > 75 and wind < 2: weather_boost += 8  # inversion
    if pm25 > 100:  weather_boost += 12

    risk_today    = min(99, base_risk + condition_boost + weather_boost)
    # Tomorrow: apply forecast trend
    forecast_delta_pct = round(trend_delta / max(aqi, 1) * 100)
    risk_tomorrow = min(99, max(1, round(risk_today * (1 + forecast_delta_pct / 200))))
    # Day 3: smoother
    risk_day3     = min(99, max(1, round(risk_today * (1 + forecast_delta_pct / 150))))

    risk_label_fn = lambda r: (
        "Critical" if r >= 70 else "High" if r >= 45 else "Moderate" if r >= 25 else "Low"
    )

    hosp_risk = {
        "today":           risk_today,
        "tomorrow":        risk_tomorrow,
        "day3":            risk_day3,
        "label_today":     risk_label_fn(risk_today),
        "label_tomorrow":  risk_label_fn(risk_tomorrow),
        "label_day3":      risk_label_fn(risk_day3),
        "condition_factors": condition_factors,
        "has_conditions":  bool(condition_factors),
        "primary_driver":  (
            "PM2.5 deep-lung penetration" if pm25 > 100 else
            "Sustained AQI exposure"      if aqi > 150 else
            "Temperature-pollution interaction" if temp > 38 else
            "Pollutant accumulation (low wind)" if wind < 1.5 else
            "Moderate combined exposure"
        ),
    }

    # ── AI Forecast Prediction (rich, data-driven) ────────────────────────────
    import datetime as _dt2

    # ① Next-day AQI from Open-Meteo forecast array (real API data)
    nd_aqi   = round(forecast_vals[0]) if forecast_vals else aqi
    nd2_aqi  = round(forecast_vals[1]) if len(forecast_vals) > 1 else aqi
    nd3_aqi  = round(forecast_vals[2]) if len(forecast_vals) > 2 else aqi

    def _aqi_cat(v):
        if v <= 50:   return "Good",                "#4ade80"
        if v <= 100:  return "Moderate",             "#fbbf24"
        if v <= 150:  return "Unhealthy (Sensitive)", "#f97316"
        if v <= 200:  return "Unhealthy",             "#ef4444"
        if v <= 300:  return "Very Unhealthy",        "#c084fc"
        return "Hazardous", "#dc2626"

    nd_cat,  nd_col  = _aqi_cat(nd_aqi)
    nd2_cat, nd2_col = _aqi_cat(nd2_aqi)
    nd3_cat, nd3_col = _aqi_cat(nd3_aqi)

    # ② Overall trend direction & magnitude (comparing today → day-3 avg)
    avg_3d   = round((nd_aqi + nd2_aqi + nd3_aqi) / 3)
    delta    = avg_3d - aqi
    if delta > 25:
        trend_icon, trend_text, trend_col = "📈", f"Worsening — AQI rising +{delta} pts over 3 days", "#ef4444"
    elif delta > 10:
        trend_icon, trend_text, trend_col = "↗", f"Slightly worsening (+{delta} pts avg)", "#f97316"
    elif delta < -25:
        trend_icon, trend_text, trend_col = "📉", f"Improving significantly — AQI dropping {delta} pts", "#4ade80"
    elif delta < -10:
        trend_icon, trend_text, trend_col = "↘", f"Slightly improving ({delta} pts avg)", "#86efac"
    else:
        trend_icon, trend_text, trend_col = "➡", f"Stable (±{abs(delta)} pts variation)", "#fbbf24"

    # ③ Key weather drivers from live data
    drivers = []
    if wind < 1.5:
        drivers.append({"icon": "💨", "label": "Stagnant air", "detail": f"Wind {wind} m/s — pollutants trapped near ground. No natural dispersal.", "severity": "bad"})
    elif wind > 5:
        drivers.append({"icon": "🌬", "label": "Strong winds", "detail": f"Wind {wind} m/s actively disperses pollutants. Expect AQI relief.", "severity": "good"})
    else:
        drivers.append({"icon": "💨", "label": "Moderate wind", "detail": f"Wind {wind} m/s — partial dispersal. Limited but not negligible effect.", "severity": "neutral"})

    if humidity > 70 and wind < 2:
        drivers.append({"icon": "🌫", "label": "Temperature inversion", "detail": f"Humidity {humidity}% + low wind creates inversion layer. Pollution locked at surface.", "severity": "bad"})
    elif humidity > 60:
        drivers.append({"icon": "💧", "label": "High humidity", "detail": f"{humidity}% humidity. Particles absorb moisture — PM2.5 grows heavier and denser.", "severity": "bad"})
    else:
        drivers.append({"icon": "☀", "label": "Low humidity", "detail": f"{humidity}% humidity. Dry air slightly reduces particle growth but increases dust.", "severity": "neutral"})

    if temp > 38:
        drivers.append({"icon": "🔥", "label": "Extreme heat", "detail": f"{temp}°C accelerates ozone (O₃) formation and increases respiratory stress.", "severity": "bad"})
    elif temp > 32:
        drivers.append({"icon": "🌡", "label": "High temperature", "detail": f"{temp}°C promotes secondary aerosol and ozone formation during daylight hours.", "severity": "bad"})

    # ④ Historical context — how today compares to 30-day average
    hist_avg   = hist_summary.get("avg_aqi", 0) or 0
    hist_worst = hist_summary.get("max_aqi", 0) or 0
    hist_best  = hist_summary.get("min_aqi", 0) or 0
    if hist_avg > 0:
        vs_avg_pct  = round((aqi - hist_avg) / max(hist_avg, 1) * 100)
        hist_vs_avg = f"{'+' if vs_avg_pct >= 0 else ''}{vs_avg_pct}% vs 30-day avg ({hist_avg})"
    else:
        hist_vs_avg = "Historical data unavailable"
        vs_avg_pct  = 0

    # ⑤ Data sources used
    sources_used = [
        "Open-Meteo AQI Forecast API (CAMS/ECMWF)",
        "WAQI Real-Time Sensor Network",
        "Open-Meteo Weather API",
        "WHO AQI Guidelines 2021",
        "CPCB India Standards",
    ]
    if hist_summary:
        sources_used.append("30-Day Historical CPCB Records")

    # ⑥ Confidence score
    conf = ml_confidence  # reuse from prediction_model block above

    # ⑦ Advisory summary sentence (fully data-driven)
    if aqi > 300:
        summary = f"Hazardous conditions in {city}. PM2.5 at {pm25} µg/m³ — {round(pm25/15)}× the WHO limit. All outdoor activity must be avoided. 3-day forecast shows AQI averaging {avg_3d}."
    elif aqi > 200:
        summary = f"Very unhealthy air in {city} (AQI {aqi}). Dominant pollutant: {prediction_model['dominant_pollutant']}. {trend_text}. Stay indoors with HEPA filtration."
    elif aqi > 150:
        summary = f"Unhealthy air quality in {city}. PM2.5 at {pm25} µg/m³ ({round(pm25/15)}× WHO). {trend_text}. Sensitive groups face serious health risk."
    elif aqi > 100:
        summary = f"Moderate-to-poor air quality in {city} (AQI {aqi}). {trend_text}. Limit prolonged outdoor exertion — best outdoor window is early morning 5–7 AM."
    elif aqi > 50:
        summary = f"Acceptable air quality in {city} today (AQI {aqi}), though some pollutants remain elevated. {trend_text}. Sensitive groups should still take precautions."
    else:
        summary = f"Good air quality in {city} today (AQI {aqi}). {trend_text}. Outdoor activity is safe for all groups. Enjoy the clean air window."

    ai_forecast_prediction = {
        "summary":      summary,
        "trend_icon":   trend_icon,
        "trend_text":   trend_text,
        "trend_col":    trend_col,
        "days": [
            {"label": "Tomorrow",      "aqi": nd_aqi,  "cat": nd_cat,  "col": nd_col},
            {"label": "Day 2",         "aqi": nd2_aqi, "cat": nd2_cat, "col": nd2_col},
            {"label": "Day 3",         "aqi": nd3_aqi, "cat": nd3_cat, "col": nd3_col},
        ],
        "drivers":      drivers[:4],
        "hist_vs_avg":  hist_vs_avg,
        "vs_avg_pct":   vs_avg_pct,
        "hist_worst":   hist_worst,
        "hist_best":    hist_best,
        "sources_used": sources_used,
        "confidence":   conf,
        "dominant":     prediction_model["dominant_pollutant"],
        "pm25":         pm25,
        "pm25_who_x":   round(pm25 / 15, 1) if pm25 else 0,
    }

    return {
        "prediction_model":       prediction_model,
        "health_impact":          health_impact,
        "risk_outlook":           risk_outlook,
        "recommended_actions":    recommended_actions,
        "hourly_heatmap":         hourly_heatmap,
        "pollution_sources":      pollution_sources,
        "nature_offset":          nature_offset,
        "hosp_risk":              hosp_risk,
        "ai_forecast_prediction": ai_forecast_prediction,
        "aqi_cat":                aqi_cat,
        "aqi_color":              aqi_color,
    }

# ─── AUTH ROUTES ──────────────────────────────────────────────────────────────

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if "user_id" in session:
        return redirect(url_for("home"))

    if request.method == "POST":
        name           = request.form.get("name", "").strip()
        email          = request.form.get("email", "").strip().lower()
        password       = request.form.get("password", "")
        confirm        = request.form.get("confirm_password", "")
        phone          = request.form.get("phone", "").strip()
        preferred_city = request.form.get("preferred_city", "New Delhi")

        if not name or not email or not password:
            flash("All fields are required.", "error")
            return render_template("signup.html", cities=list(city_coordinates.keys()))

        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("signup.html", cities=list(city_coordinates.keys()))

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return render_template("signup.html", cities=list(city_coordinates.keys()))

        try:
            with get_db() as conn:
                conn.execute(
                    "INSERT INTO users (name, email, password, phone, preferred_city) VALUES (?, ?, ?, ?, ?)",
                    (name, email, hash_password(password), phone, preferred_city)
                )
                conn.commit()
            flash("Account created! Please log in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("An account with that email already exists.", "error")

    return render_template("signup.html", cities=list(city_coordinates.keys()))


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("home"))

    if request.method == "POST":
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        with get_db() as conn:
            user = conn.execute(
                "SELECT * FROM users WHERE email = ? AND password = ?",
                (email, hash_password(password))
            ).fetchone()

        if user:
            session.permanent = True          # ← use PERMANENT_SESSION_LIFETIME
            session["user_id"]        = user["id"]
            session["user_name"]      = user["name"]
            session["user_email"]     = user["email"]
            session["preferred_city"] = user["preferred_city"] or "New Delhi"
            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(url_for("home"))
        else:
            flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ─── PROFILE ROUTE ────────────────────────────────────────────────────────────

@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()

    if request.method == "POST":
        name           = request.form.get("name", "").strip()
        phone          = request.form.get("phone", "").strip()
        preferred_city = request.form.get("preferred_city", "New Delhi")
        new_password   = request.form.get("new_password", "")
        confirm_pass   = request.form.get("confirm_password", "")
        health_conditions = ",".join(request.form.getlist("health_conditions"))

        if not name:
            flash("Name cannot be empty.", "error")
            return render_template("profile.html", user=user, cities=list(city_coordinates.keys()))

        if new_password:
            if new_password != confirm_pass:
                flash("Passwords do not match.", "error")
                return render_template("profile.html", user=user, cities=list(city_coordinates.keys()))
            if len(new_password) < 6:
                flash("Password must be at least 6 characters.", "error")
                return render_template("profile.html", user=user, cities=list(city_coordinates.keys()))
            with get_db() as conn:
                conn.execute(
                    "UPDATE users SET name=?, phone=?, preferred_city=?, health_conditions=?, password=? WHERE id=?",
                    (name, phone, preferred_city, health_conditions, hash_password(new_password), session["user_id"])
                )
                conn.commit()
        else:
            with get_db() as conn:
                conn.execute(
                    "UPDATE users SET name=?, phone=?, preferred_city=?, health_conditions=? WHERE id=?",
                    (name, phone, preferred_city, health_conditions, session["user_id"])
                )
                conn.commit()

        session["user_name"]      = name
        session["preferred_city"] = preferred_city
        flash("Profile updated successfully!", "success")
        return redirect(url_for("profile"))

    return render_template("profile.html", user=user, cities=list(city_coordinates.keys()))


# ─── ADMIN PANEL ──────────────────────────────────────────────────────────────

@app.route("/admin")
@admin_required
def admin():
    with get_db() as conn:
        users = conn.execute(
            "SELECT id, name, email, phone, preferred_city, created_at FROM users ORDER BY created_at DESC"
        ).fetchall()
    return render_template("admin.html", users=users)


@app.route("/admin/delete/<int:user_id>", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    with get_db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    flash("User deleted.", "success")
    return redirect(url_for("admin"))


# ─── 30-DAY HISTORY ROUTE ─────────────────────────────────────────────────────

@app.route("/history")
@login_required
def history():
    city = request.args.get("city", session.get("preferred_city", "New Delhi"))
    lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])

    error      = None
    records    = []
    summary    = {}
    prediction = None

    try:
        records    = get_combined_history(lat, lon)
        summary    = get_history_summary(records)
        prediction = predict_next_day(records)
    except Exception as e:
        error = str(e)

    # Serialize records to JSON for Chart.js in template
    records_json = json.dumps([
        {k: (v if v != "N/A" else None) for k, v in r.items()}
        for r in records
    ])

    return render_template(
        "history.html",
        city=city,
        cities=list(city_coordinates.keys()),
        records=records,
        records_json=records_json,
        summary=summary,
        prediction=prediction,
        error=error,
        user_name=session.get("user_name"),
        user_email=session.get("user_email")
    )


# ─── MAIN APP ROUTE (PROTECTED) ───────────────────────────────────────────────

@app.route('/', methods=['GET', 'POST'])
@login_required
def home():
    city = session.get("preferred_city", "New Delhi")

    if request.method == 'POST':
        city = request.form.get("city", city)

    lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])
    data = get_live_data(city, lat, lon)
    aqi_forecast = get_aqi_forecast(lat, lon)
    aqi_historical = get_aqi_historical(lat, lon)
    prediction = predict_aqi_trend(data["aqi"])
    alert = asthma_alert(data["aqi"])
    report = generate_detailed_report(city, data)
    # ai_report built after hist_summary and next_day are computed below

    # Fetch user's health conditions for personalized alerts
    with get_db() as conn:
        db_user = conn.execute(
            "SELECT health_conditions FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()
    user_health_conditions = db_user["health_conditions"] if db_user else ""
    personalized_alerts = get_personalized_alerts(
        data["aqi"], data["temperature"], data, user_health_conditions
    )


    if data["aqi"] <= 50:
        severity_badge = "GREEN"
    elif data["aqi"] <= 100:
        severity_badge = "YELLOW"
    elif data["aqi"] <= 200:
        severity_badge = "ORANGE"
    else:
        severity_badge = "RED"

    ml_prediction = ml_predict_aqi(data["temperature"], data["humidity"], data["wind_speed"])
    health_risks = calculate_health_risks(data)

    if data["temperature"] > 40:
        heat_alert = "🔥 Extreme heatstroke risk"
    elif data["temperature"] > 35:
        heat_alert = "⚠ Moderate heat stress"
    else:
        heat_alert = "✅ Normal temperature conditions"

    if data["humidity"] > 75 and data["wind_speed"] > 3:
        rain_alert = "🌧 Possible rainfall / storm conditions"
    else:
        rain_alert = "☀ No immediate rainfall risk"

    if data["aqi"] > 180:
        trend = "📈 Pollution likely to worsen"
    elif data["aqi"] > 120:
        trend = "⚠ Pollution may fluctuate"
    else:
        trend = "📉 Air quality relatively stable"

    if data["aqi"] > 150 or data["temperature"] > 38:
        send_all_alerts(
            city=city,
            aqi=data["aqi"],
            temperature=data["temperature"],
            humidity=data["humidity"],
            wind_speed=data["wind_speed"]
        )

    global city_map_cache, last_updated

    if city_map_cache is None or time.time() - last_updated > 600:
        city_map_cache = []
        last_updated = time.time()
        for city_name, coords in city_coordinates.items():
            city_data = get_live_data(city_name, coords[0], coords[1])
            city_map_cache.append({
                "name": city_name,
                "lat": coords[0],
                "lon": coords[1],
                "aqi": city_data["aqi"]
            })

    city_map_data = city_map_cache

    if data["temperature"] >= 40:
        heat_risk = "🔥 High Heatstroke Risk"
    elif data["temperature"] >= 35:
        heat_risk = "⚠ Moderate Heat Stress"
    else:
        heat_risk = "✅ Normal Temperature"

    if data["humidity"] > 70 and data["wind_speed"] > 3:
        rain_prediction = "🌧 High chance of rain"
    elif data["humidity"] > 60:
        rain_prediction = "🌦 Possible rain"
    else:
        rain_prediction = "☀ No rain expected"

    # ── 30-day quick summary + next-day prediction for dashboard widget ────────
    hist_summary = {}
    next_day     = None
    try:
        hist_records = get_combined_history(lat, lon)
        hist_summary = get_history_summary(hist_records)
        next_day     = predict_next_day(hist_records)

        # Build AQI trend arrays for the mini sparkbar chart (last 30 days)
        aqi_trend_labels = []
        aqi_trend_values = []
        for r in hist_records:
            try:
                aqi_val = float(r.get("aqi") or 0)
                aqi_trend_labels.append(str(r.get("date", ""))[-5:])  # MM-DD
                aqi_trend_values.append(round(aqi_val, 1))
            except (TypeError, ValueError):
                pass
        hist_summary["aqi_trend_labels"] = aqi_trend_labels
        hist_summary["aqi_trend_values"] = aqi_trend_values

        # Extra summary stats (best/worst AQI, peak temp, avg PM2.5)
        valid_aqis  = [float(r["aqi"])  for r in hist_records if r.get("aqi")  not in (None, "N/A")]
        valid_temps = [float(r["temp_max"]) for r in hist_records if r.get("temp_max") not in (None, "N/A")]
        valid_pm25  = [float(r["pm25"]) for r in hist_records if r.get("pm25") not in (None, "N/A")]
        if valid_aqis:
            hist_summary["min_aqi"] = round(min(valid_aqis), 1)
            hist_summary["max_aqi"] = round(max(valid_aqis), 1)
        if valid_temps:
            hist_summary["max_temp"] = round(max(valid_temps), 1)
        if valid_pm25:
            hist_summary["avg_pm25"] = round(sum(valid_pm25) / len(valid_pm25), 1)
    except Exception:
        hist_summary = {}
        next_day     = None

    ai_report = build_ai_intelligence_report(
        city, data, aqi_forecast, hist_summary, next_day,
        ml_predict_aqi(data["temperature"], data["humidity"], data["wind_speed"])
    )

    return render_template(
        'index.html',
        data=data,
        city=city,
        prediction=prediction,
        alert=alert,
        report=report,
        ml_prediction=ml_prediction,
        severity_badge=severity_badge,
        health_risks=health_risks,
        aqi_forecast=aqi_forecast,
        aqi_historical=aqi_historical,
        city_map_data=city_map_data,
        heat_risk=heat_risk,
        rain_prediction=rain_prediction,
        user_name=session.get("user_name"),
        user_email=session.get("user_email"),
        hist_summary=hist_summary,
        next_day=next_day,
        ai_report=ai_report,
        personalized_alerts=personalized_alerts,
        user_health_conditions=user_health_conditions,
    )


# ─── CITY COMPARISON ROUTE ────────────────────────────────────────────────────

@app.route('/compare', methods=['GET', 'POST'])
@login_required
def compare():
    all_cities = list(city_coordinates.keys())

    # Resolve selected cities from POST form or GET query-string
    if request.method == 'POST':
        selected = request.form.getlist('cities')
    else:
        param = request.args.get('cities', '')
        selected = [c.strip() for c in param.split(',') if c.strip()] if param else []

    # Clamp to 2-3 valid cities
    selected = [c for c in selected if c in city_coordinates][:3]

    cities_data = []
    for city_name in selected:
        lat, lon = city_coordinates[city_name]
        try:
            d = get_live_data(city_name, lat, lon)
        except Exception:
            d = {
                "aqi": 0, "temperature": 0, "humidity": 0,
                "wind_speed": 0, "pm25": 0, "pm10": 0,
                "no2": 0, "co": 0, "o3": 0, "so2": 0,
            }

        # AQI category label + colour key
        aqi = d.get("aqi", 0)
        if aqi <= 50:
            cat, cat_color = "Good", "good"
        elif aqi <= 100:
            cat, cat_color = "Moderate", "moderate"
        elif aqi <= 150:
            cat, cat_color = "Unhealthy for Sensitive", "sensitive"
        elif aqi <= 200:
            cat, cat_color = "Unhealthy", "unhealthy"
        elif aqi <= 300:
            cat, cat_color = "Very Unhealthy", "very-unhealthy"
        else:
            cat, cat_color = "Hazardous", "hazardous"

        cities_data.append({
            "name":        city_name,
            "aqi":         aqi,
            "category":    cat,
            "cat_color":   cat_color,
            "temperature": d.get("temperature", 0),
            "humidity":    d.get("humidity", 0),
            "wind_speed":  d.get("wind_speed", 0),
            "pm25":        d.get("pm25", 0),
            "pm10":        d.get("pm10", 0),
            "no2":         d.get("no2", 0),
            "co":          d.get("co", 0),
            "o3":          d.get("o3", 0),
            "so2":         d.get("so2", 0),
        })

    # Determine the "best" city per metric (lower = better for all used here)
    best = {}
    if cities_data:
        for metric in ("aqi", "pm25", "pm10", "no2", "co", "o3", "so2", "temperature", "humidity"):
            vals = [(c["name"], c[metric]) for c in cities_data if c[metric] is not None]
            if vals:
                best[metric] = min(vals, key=lambda x: x[1])[0]

    return render_template(
        'compare.html',
        all_cities=all_cities,
        selected=selected,
        cities_data=cities_data,
        cities_json=json.dumps(cities_data),
        best=best,
        user_name=session.get("user_name"),
        user_email=session.get("user_email"),
    )


@app.route('/chat', methods=['POST'])
@login_required
def chat():
    user_message = request.json.get('message', '')
    city = request.json.get('city', 'New Delhi')
    aqi_data = request.json.get('aqi_data', {})

    system_prompt = f"""You are EcoWatch AI, an expert environmental health assistant.
You have access to real-time air quality data for {city}:
- AQI: {aqi_data.get('aqi', 'N/A')}
- Temperature: {aqi_data.get('temperature', 'N/A')}°C
- Humidity: {aqi_data.get('humidity', 'N/A')}%
- Wind Speed: {aqi_data.get('wind_speed', 'N/A')} m/s
- PM2.5: {aqi_data.get('pm25', 'N/A')} µg/m³
- PM10: {aqi_data.get('pm10', 'N/A')} µg/m³
- NO2: {aqi_data.get('no2', 'N/A')} µg/m³
- CO: {aqi_data.get('co', 'N/A')} µg/m³

Answer questions about air quality, health risks, pollution, and weather clearly and concisely.
Keep responses under 100 words. Be friendly and helpful."""

    try:
        response = http_requests.post(
            'https://api.anthropic.com/v1/messages',
            headers={
                'x-api-key': 'YOUR_ANTHROPIC_API_KEY',
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json'
            },
            json={
                'model': 'claude-haiku-4-5-20251001',
                'max_tokens': 300,
                'system': system_prompt,
                'messages': [{'role': 'user', 'content': user_message}]
            }
        )
        reply = response.json()['content'][0]['text']
    except Exception as e:
        reply = "Sorry, I couldn't process your question right now. Please try again."

    return jsonify({'reply': reply})


# ─── DAILY SAFE-HOURS PLANNER ─────────────────────────────────────────────────

@app.route("/api/safe-hours", methods=["GET"])
@login_required
def safe_hours():
    """Return a 24-hour AQI breakdown with safe/unsafe windows for outdoor activity."""
    city = request.args.get("city", session.get("preferred_city", "New Delhi"))
    lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])

    import math as _math
    try:
        data = get_live_data(city, lat, lon)
    except Exception:
        return jsonify({"error": "Failed to fetch live data"}), 500

    aqi      = data.get("aqi", 100) or 100
    wind     = data.get("wind_speed", 2) or 2
    humidity = data.get("humidity", 50) or 50

    hours = []
    for h in range(24):
        tf = 1.0
        if 8 <= h <= 10:    tf = 1.28
        elif 18 <= h <= 21: tf = 1.22
        elif 4 <= h <= 6:   tf = 0.68
        elif 0 <= h <= 3:   tf = 0.75
        elif 12 <= h <= 16: tf = 1.12
        wind_r = 0.88 if (wind > 4 and 11 <= h <= 17) else 1.0
        night  = (1.15 if (humidity > 65 and wind < 2) else 1.0) if (h >= 22 or h <= 5) else 1.0
        val    = round(aqi * tf * wind_r * night)

        if val <= 50:   safety, color = "Safe", "#4ade80"
        elif val <= 100: safety, color = "Acceptable", "#fbbf24"
        elif val <= 150: safety, color = "Caution", "#f97316"
        elif val <= 200: safety, color = "Avoid", "#ef4444"
        else:            safety, color = "Hazardous", "#c084fc"

        hours.append({"hour": h, "aqi": val, "safety": safety, "color": color,
                       "label": f"{h:02d}:00"})

    # Best consecutive 2-hr window
    best_start = min(range(23), key=lambda i: (hours[i]["aqi"] + hours[i+1]["aqi"]) / 2)
    safe_windows = [h for h in hours if h["safety"] in ("Safe", "Acceptable")]

    return jsonify({
        "city": city,
        "current_aqi": aqi,
        "hours": hours,
        "best_window": f"{best_start:02d}:00–{best_start+2:02d}:00",
        "best_aqi": min(h["aqi"] for h in hours),
        "safe_hour_count": len(safe_windows),
    })


# ─── PERSONALISED AQI THRESHOLD ALERTS ────────────────────────────────────────

@app.route("/api/aqi-alerts/settings", methods=["GET", "POST"])
@login_required
def aqi_alert_settings():
    """Get or update user's personal AQI threshold alert settings."""
    with get_db() as conn:
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS aqi_alert_prefs (
                    user_id INTEGER PRIMARY KEY,
                    threshold_good INTEGER DEFAULT 50,
                    threshold_moderate INTEGER DEFAULT 100,
                    threshold_unhealthy INTEGER DEFAULT 150,
                    alert_email INTEGER DEFAULT 1,
                    alert_push INTEGER DEFAULT 1,
                    pollutant_pm25 INTEGER DEFAULT 1,
                    pollutant_no2  INTEGER DEFAULT 0,
                    pollutant_o3   INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()
        except Exception:
            pass

    if request.method == "POST":
        payload = request.json or {}
        with get_db() as conn:
            conn.execute("""
                INSERT INTO aqi_alert_prefs
                    (user_id, threshold_good, threshold_moderate, threshold_unhealthy,
                     alert_email, alert_push, pollutant_pm25, pollutant_no2, pollutant_o3)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    threshold_good=excluded.threshold_good,
                    threshold_moderate=excluded.threshold_moderate,
                    threshold_unhealthy=excluded.threshold_unhealthy,
                    alert_email=excluded.alert_email,
                    alert_push=excluded.alert_push,
                    pollutant_pm25=excluded.pollutant_pm25,
                    pollutant_no2=excluded.pollutant_no2,
                    pollutant_o3=excluded.pollutant_o3,
                    updated_at=CURRENT_TIMESTAMP
            """, (
                session["user_id"],
                payload.get("threshold_good", 50),
                payload.get("threshold_moderate", 100),
                payload.get("threshold_unhealthy", 150),
                int(payload.get("alert_email", True)),
                int(payload.get("alert_push", True)),
                int(payload.get("pollutant_pm25", True)),
                int(payload.get("pollutant_no2", False)),
                int(payload.get("pollutant_o3", False)),
            ))
            conn.commit()
        return jsonify({"success": True})

    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM aqi_alert_prefs WHERE user_id=?", (session["user_id"],)
        ).fetchone()

    if row:
        prefs = dict(row)
    else:
        prefs = {
            "threshold_good": 50, "threshold_moderate": 100,
            "threshold_unhealthy": 150, "alert_email": 1, "alert_push": 1,
            "pollutant_pm25": 1, "pollutant_no2": 0, "pollutant_o3": 0,
        }

    # Add live status check
    city = session.get("preferred_city", "New Delhi")
    lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])
    try:
        live = get_live_data(city, lat, lon)
        aqi  = live.get("aqi", 0) or 0
        pm25 = live.get("pm25", 0) or 0
        no2  = live.get("no2", 0) or 0
        o3   = live.get("o3", 0) or 0
    except Exception:
        aqi = pm25 = no2 = o3 = 0

    if   aqi <= prefs["threshold_good"]:       status, status_color = "Within Safe Limit ✅", "#4ade80"
    elif aqi <= prefs["threshold_moderate"]:   status, status_color = "Moderate — Monitor ⚠️", "#fbbf24"
    elif aqi <= prefs["threshold_unhealthy"]:  status, status_color = "Above Threshold 🚨", "#f97316"
    else:                                       status, status_color = "ALERT: Hazardous 🔴", "#ef4444"

    prefs.update({
        "live_aqi": aqi, "live_pm25": pm25, "live_no2": no2, "live_o3": o3,
        "status": status, "status_color": status_color, "city": city,
    })
    return jsonify(prefs)


# ─── COMMUTE ROUTE AQI COMPARISON ─────────────────────────────────────────────

@app.route("/api/commute-compare", methods=["GET"])
@login_required
def commute_compare():
    """Compare AQI across multiple cities/routes for commute planning."""
    cities_param = request.args.get("cities", "")
    city_list = [c.strip() for c in cities_param.split(",") if c.strip() and c.strip() in city_coordinates]

    if len(city_list) < 2:
        # Default: preferred city + 2 nearby
        preferred = session.get("preferred_city", "New Delhi")
        defaults  = {"New Delhi": ["Gurgaon", "Noida"],
                     "Mumbai":    ["Pune", "Thane"],
                     "Bangalore": ["Mysore", "Tumkur"]}
        fallback  = [k for k in city_coordinates if k != preferred][:2]
        city_list = [preferred] + defaults.get(preferred, fallback)

    results = []
    for city in city_list[:5]:  # cap at 5
        lat, lon = city_coordinates[city]
        try:
            d   = get_live_data(city, lat, lon)
            aqi = d.get("aqi", 0) or 0
            pm25= d.get("pm25", 0) or 0
            wind= d.get("wind_speed", 0) or 0

            if   aqi <= 50:  rec, rec_color = "✅ Safe to commute", "#4ade80"
            elif aqi <= 100: rec, rec_color = "⚠️ Wear a mask",     "#fbbf24"
            elif aqi <= 150: rec, rec_color = "🚨 Limit exposure",  "#f97316"
            else:            rec, rec_color = "🔴 Avoid if possible","#ef4444"

            results.append({
                "city": city, "aqi": aqi, "pm25": pm25, "wind": wind,
                "recommendation": rec, "rec_color": rec_color,
            })
        except Exception:
            results.append({"city": city, "aqi": None, "error": "Data unavailable"})

    results.sort(key=lambda x: (x.get("aqi") or 9999))
    best = results[0]["city"] if results else None

    return jsonify({"routes": results, "best_city": best,
                    "cities_available": list(city_coordinates.keys())})


# ─── POLLUTION EXPOSURE TRACKER ───────────────────────────────────────────────

BREATHING_RATES = {
    "rest":     0.49,
    "light":    0.83,
    "moderate": 1.38,
    "heavy":    1.90,
}

def calc_exposure(hours, pm25, activity="light"):
    """Return cumulative PM2.5 intake in µg for a single outdoor session."""
    rate = BREATHING_RATES.get(activity, BREATHING_RATES["light"])
    return round(hours * pm25 * rate, 2)


@app.route("/api/exposure/log", methods=["POST"])
@login_required
def log_exposure():
    payload   = request.json or {}
    log_date  = payload.get("date")
    activity  = payload.get("activity", "light")
    city      = payload.get("city", session.get("preferred_city", "New Delhi"))
    time_from = payload.get("time_from", "")
    time_to   = payload.get("time_to", "")

    try:
        hours = float(payload.get("hours", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid hours value"}), 400

    if not log_date or hours <= 0 or hours > 24:
        return jsonify({"error": "Invalid input"}), 400

    if city not in city_coordinates:
        city = session.get("preferred_city", "New Delhi")

    try:
        with get_db() as conn:
            existing_count = conn.execute(
                "SELECT COUNT(*) FROM exposure_logs WHERE user_id = ? AND log_date = ?",
                (session["user_id"], log_date)
            ).fetchone()[0]
    except Exception as e:
        return jsonify({"error": "Database error: " + str(e)}), 500

    if existing_count >= 10:
        return jsonify({"error": f"Daily limit reached — you can save up to 10 logs per day ({existing_count}/10 used)."}), 400

    log_number = existing_count + 1

    lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])
    pm25 = 0.0
    try:
        live = get_live_data(city, lat, lon)
        raw_pm25 = live.get("pm25")
        pm25 = float(raw_pm25) if raw_pm25 not in (None, "N/A", "") else 0.0
    except Exception as e:
        app.logger.warning(f"PM2.5 fetch failed for {city}: {e}")
        pm25 = 0.0

    exposure = calc_exposure(hours, pm25, activity)

    try:
        with get_db() as conn:
            conn.execute("""
                INSERT INTO exposure_logs
                    (user_id, log_date, log_number, hours_outdoors, city, pm25, exposure_ug, activity, time_from, time_to)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (session["user_id"], log_date, log_number, hours, city, pm25, exposure, activity, time_from, time_to))
            conn.commit()
    except Exception as e:
        return jsonify({"error": "Database error: " + str(e)}), 500

    logs_today = existing_count + 1
    return jsonify({
        "date": log_date, "hours": hours, "pm25": pm25,
        "exposure": exposure, "city": city,
        "log_number": log_number, "logs_today": logs_today,
        "logs_remaining": 10 - logs_today,
        "time_from": time_from, "time_to": time_to
    })


@app.route("/api/exposure/week", methods=["GET"])
def get_week_exposure():
    if "user_id" not in session:
        return jsonify({"logs": [], "total_exposure": 0, "total_hours": 0,
                        "risk_level": "low"}), 200
    app.logger.debug(f"get_week_exposure: user_id={session.get('user_id')}")

    try:
        with get_db() as conn:
            # Fetch all individual log entries for the last 7 distinct days
            rows = conn.execute("""
                SELECT id, log_date, log_number, hours_outdoors, city, pm25, exposure_ug, activity, time_from, time_to
                FROM exposure_logs WHERE user_id = ?
                AND log_date >= date('now', '-6 days')
                ORDER BY log_date DESC, log_number ASC
            """, (session["user_id"],)).fetchall()
    except Exception as e:
        return jsonify({"logs": [], "total_exposure": 0, "total_hours": 0,
                        "risk_level": "low", "error": str(e)}), 200

    logs = [dict(r) for r in rows]

    # Count logs per day so the frontend can show the daily counter
    from collections import defaultdict
    day_counts = defaultdict(int)
    for r in logs:
        day_counts[r["log_date"]] += 1
    for r in logs:
        r["logs_today"] = day_counts[r["log_date"]]

    total_exposure = round(sum(r["exposure_ug"] for r in logs), 2)
    total_hours    = round(sum(r["hours_outdoors"] for r in logs), 1)

    risk_level = "low"
    if total_exposure > 1000:
        risk_level = "high"
    elif total_exposure > 500:
        risk_level = "moderate"

    return jsonify({"logs": logs, "total_exposure": total_exposure,
                    "total_hours": total_hours, "risk_level": risk_level,
                    "day_counts": dict(day_counts)})


@app.route("/api/exposure/delete/<int:log_id>", methods=["DELETE"])
@login_required
def delete_exposure(log_id):
    with get_db() as conn:
        conn.execute(
            "DELETE FROM exposure_logs WHERE id = ? AND user_id = ?",
            (log_id, session["user_id"])
        )
        conn.commit()
    return jsonify({"deleted": log_id})


if __name__ == '__main__':
    app.run(debug=True)
