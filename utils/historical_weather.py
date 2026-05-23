import requests
from datetime import datetime, timedelta

# Open-Meteo Historical Weather API (free, no API key)
# Open-AQ for historical AQI (free, no API key)

def get_last_30_days_weather(lat, lon):
    """
    Fetch last 30 days of weather data from Open-Meteo.
    Returns a list of daily records with temp, humidity, wind, precipitation.
    """
    end_date   = datetime.utcnow().date() - timedelta(days=1)   # yesterday (data is available)
    start_date = end_date - timedelta(days=29)                   # 30 days total

    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude":              lat,
        "longitude":             lon,
        "start_date":            start_date.isoformat(),
        "end_date":              end_date.isoformat(),
        "daily": [
            "temperature_2m_max",
            "temperature_2m_min",
            "precipitation_sum",
            "windspeed_10m_max",
            "relative_humidity_2m_max",
            "relative_humidity_2m_min",
        ],
        "timezone": "Asia/Kolkata"
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        daily = data.get("daily", {})

        dates      = daily.get("time", [])
        temp_max   = daily.get("temperature_2m_max", [])
        temp_min   = daily.get("temperature_2m_min", [])
        precip     = daily.get("precipitation_sum", [])
        wind       = daily.get("windspeed_10m_max", [])
        hum_max    = daily.get("relative_humidity_2m_max", [])
        hum_min    = daily.get("relative_humidity_2m_min", [])

        records = []
        for i, date in enumerate(dates):
            t_max = temp_max[i] if i < len(temp_max) else None
            t_min = temp_min[i] if i < len(temp_min) else None
            h_max = hum_max[i]  if i < len(hum_max)  else None
            h_min = hum_min[i]  if i < len(hum_min)  else None

            records.append({
                "date":        date,
                "temp_max":    round(t_max, 1)                           if t_max is not None else "N/A",
                "temp_min":    round(t_min, 1)                           if t_min is not None else "N/A",
                "temp_avg":    round((t_max + t_min) / 2, 1)            if (t_max is not None and t_min is not None) else "N/A",
                "humidity":    round((h_max + h_min) / 2, 1)            if (h_max is not None and h_min is not None) else "N/A",
                "wind_speed":  round(wind[i], 1)                         if i < len(wind) and wind[i] is not None else "N/A",
                "precipitation": round(precip[i], 2)                     if i < len(precip) and precip[i] is not None else 0.0,
            })

        return records

    except Exception as e:
        print(f"[historical_weather] Weather fetch error: {e}")
        return []


def get_last_30_days_aqi(lat, lon):
    """
    Fetch last 30 days of AQI data from Open-Meteo Air Quality API.
    Returns daily average AQI (PM2.5-based US AQI).
    """
    end_date   = datetime.utcnow().date() - timedelta(days=1)
    start_date = end_date - timedelta(days=29)

    url = "https://air-quality-api.open-meteo.com/v1/air-quality"
    params = {
        "latitude":    lat,
        "longitude":   lon,
        "start_date":  start_date.isoformat(),
        "end_date":    end_date.isoformat(),
        "hourly": [
            "pm2_5",
            "pm10",
            "nitrogen_dioxide",
            "carbon_monoxide",
            "us_aqi",
        ],
        "timezone": "Asia/Kolkata"
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data   = resp.json()
        hourly = data.get("hourly", {})

        times  = hourly.get("time", [])
        aqi_h  = hourly.get("us_aqi", [])
        pm25_h = hourly.get("pm2_5", [])
        pm10_h = hourly.get("pm10", [])
        no2_h  = hourly.get("nitrogen_dioxide", [])
        co_h   = hourly.get("carbon_monoxide", [])

        # Aggregate hourly → daily averages
        from collections import defaultdict
        day_buckets = defaultdict(lambda: {"aqi": [], "pm25": [], "pm10": [], "no2": [], "co": []})

        for i, t in enumerate(times):
            day = t[:10]  # "YYYY-MM-DD"
            if i < len(aqi_h)  and aqi_h[i]  is not None: day_buckets[day]["aqi"].append(aqi_h[i])
            if i < len(pm25_h) and pm25_h[i] is not None: day_buckets[day]["pm25"].append(pm25_h[i])
            if i < len(pm10_h) and pm10_h[i] is not None: day_buckets[day]["pm10"].append(pm10_h[i])
            if i < len(no2_h)  and no2_h[i]  is not None: day_buckets[day]["no2"].append(no2_h[i])
            if i < len(co_h)   and co_h[i]   is not None: day_buckets[day]["co"].append(co_h[i])

        def avg(lst):
            return round(sum(lst) / len(lst), 1) if lst else "N/A"

        aqi_records = {}
        for day, vals in day_buckets.items():
            aqi_records[day] = {
                "aqi":  avg(vals["aqi"]),
                "pm25": avg(vals["pm25"]),
                "pm10": avg(vals["pm10"]),
                "no2":  avg(vals["no2"]),
                "co":   avg(vals["co"]),
            }

        return aqi_records

    except Exception as e:
        print(f"[historical_weather] AQI fetch error: {e}")
        return {}


def get_combined_history(lat, lon):
    """
    Merge weather + AQI into one list of daily records.
    Each record: date, temp_avg, temp_max, temp_min, humidity,
                 wind_speed, precipitation, aqi, pm25, pm10, no2, co
    """
    weather_records = get_last_30_days_weather(lat, lon)
    aqi_records     = get_last_30_days_aqi(lat, lon)

    combined = []
    for rec in weather_records:
        day = rec["date"]
        aqi_day = aqi_records.get(day, {})
        combined.append({
            **rec,
            "aqi":  aqi_day.get("aqi",  "N/A"),
            "pm25": aqi_day.get("pm25", "N/A"),
            "pm10": aqi_day.get("pm10", "N/A"),
            "no2":  aqi_day.get("no2",  "N/A"),
            "co":   aqi_day.get("co",   "N/A"),
        })

    return combined


def get_history_summary(records):
    """
    Compute 30-day summary stats from combined records.
    """
    def safe_vals(key):
        return [r[key] for r in records if isinstance(r.get(key), (int, float))]

    def safe_avg(lst): return round(sum(lst) / len(lst), 1) if lst else "N/A"
    def safe_max(lst): return round(max(lst), 1)             if lst else "N/A"
    def safe_min(lst): return round(min(lst), 1)             if lst else "N/A"

    temps  = safe_vals("temp_avg")
    hums   = safe_vals("humidity")
    winds  = safe_vals("wind_speed")
    precip = safe_vals("precipitation")
    aqis   = safe_vals("aqi")

    return {
        "avg_temp":        safe_avg(temps),
        "max_temp":        safe_max(temps),
        "min_temp":        safe_min(temps),
        "avg_humidity":    safe_avg(hums),
        "avg_wind":        safe_avg(winds),
        "total_precip":    round(sum(precip), 1) if precip else "N/A",
        "rainy_days":      sum(1 for p in precip if p > 0.1),
        "avg_aqi":         safe_avg(aqis),
        "max_aqi":         safe_max(aqis),
        "min_aqi":         safe_min(aqis),
        "good_air_days":   sum(1 for a in aqis if a <= 50),
        "bad_air_days":    sum(1 for a in aqis if a > 150),
    }
