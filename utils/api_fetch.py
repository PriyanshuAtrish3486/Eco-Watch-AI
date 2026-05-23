import requests
from datetime import datetime, timezone

WEATHER_API_KEY = "f4fbd32b83efba4a512f66931197652a"

city_coordinates = {
    "New Delhi": (28.6139, 77.2090),
    "Gurgaon": (28.4595, 77.0266),
    "Noida": (28.5355, 77.3910),
    "Ghaziabad": (28.6692, 77.4538),
    "Meerut": (28.9845, 77.7064),
    "Jaipur": (26.9124, 75.7873),
    "Chandigarh": (30.7333, 76.7794),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
    "Ahmedabad": (23.0225, 72.5714),
    "Bangalore": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.3850, 78.4867),
    "Kochi": (9.9312, 76.2673),
    "Kolkata": (22.5726, 88.3639),
    "Bhubaneswar": (20.2961, 85.8245),
    "Bhopal": (23.2599, 77.4126)
}


def get_live_data(city=None, lat=None, lon=None):
    if lat is None or lon is None:
        lat, lon = city_coordinates.get(city, city_coordinates["New Delhi"])

    # Weather API
    weather_url = (
        f"https://api.openweathermap.org/data/2.5/weather"
        f"?lat={lat}&lon={lon}&appid={WEATHER_API_KEY}&units=metric"
    )
    weather_response = requests.get(weather_url).json()

    # AQI API
    aqi_url = (
        f"https://api.openweathermap.org/data/2.5/air_pollution"
        f"?lat={lat}&lon={lon}&appid={WEATHER_API_KEY}"
    )
    aqi_response = requests.get(aqi_url).json()

    components = aqi_response["list"][0]["components"]
    pm25 = components["pm2_5"]
    aqi_scaled = round(pm25 * 4)

    return {
        "temperature": weather_response["main"]["temp"],
        "humidity": weather_response["main"]["humidity"],
        "wind_speed": weather_response["wind"]["speed"],
        "aqi": aqi_scaled,
        "pm25": round(pm25, 2),
        "pm10": round(components.get("pm10", 0), 2),
        "co": round(components.get("co", 0), 2),
        "no2": round(components.get("no2", 0), 2),
        "o3": round(components.get("o3", 0), 2),
        "so2": round(components.get("so2", 0), 2),
    }


def get_aqi_historical(lat, lon):
    import time

    now = int(time.time())
    one_week_ago = now - (7 * 24 * 3600)

    today_url = (
        f"https://api.openweathermap.org/data/2.5/air_pollution/history"
        f"?lat={lat}&lon={lon}&start={now - 86400}&end={now}&appid={WEATHER_API_KEY}"
    )
    week_url = (
        f"https://api.openweathermap.org/data/2.5/air_pollution/history"
        f"?lat={lat}&lon={lon}&start={one_week_ago - 86400}&end={one_week_ago}&appid={WEATHER_API_KEY}"
    )

    today_data = requests.get(today_url).json()
    week_data = requests.get(week_url).json()

    def extract_hourly(data):
        hours = []
        values = []
        for item in data.get("list", [])[:24]:
            dt = datetime.fromtimestamp(item["dt"], tz=timezone.utc)
            hours.append(dt.strftime("%H:00"))
            pm25 = item["components"]["pm2_5"]
            values.append(round(pm25 * 4))
        return hours, values

    today_hours, today_values = extract_hourly(today_data)
    _, week_values = extract_hourly(week_data)

    max_len = max(len(today_values), len(week_values))
    today_values += [None] * (max_len - len(today_values))
    week_values  += [None] * (max_len - len(week_values))
    today_hours  += [f"{i}:00" for i in range(len(today_hours), max_len)]

    return {
        "labels": today_hours,
        "today": today_values,
        "last_week": week_values
    }


def get_aqi_forecast(lat, lon):
    """
    OpenWeather free plan returns ~5 days of AQI forecast (hourly data).
    We group by day and average, returning however many days are available.
    The chart title in index.html will dynamically show the correct count.
    """
    url = (
        f"https://api.openweathermap.org/data/2.5/air_pollution/forecast"
        f"?lat={lat}&lon={lon}&appid={WEATHER_API_KEY}"
    )

    response = requests.get(url)
    data = response.json()

    daily = {}

    for item in data.get("list", []):
        dt = datetime.fromtimestamp(item["dt"], tz=timezone.utc)
        day_label = dt.strftime("%a %d %b")   # e.g. "Fri 01 May"
        pm25 = item["components"]["pm2_5"]
        aqi_val = round(pm25 * 4)

        if day_label not in daily:
            daily[day_label] = []
        daily[day_label].append(aqi_val)

    forecast_days   = []
    forecast_values = []

    # ✅ Take ALL available days (don't slice to 7 — API gives max 5 on free plan)
    for day, values in daily.items():
        forecast_days.append(day)
        forecast_values.append(round(sum(values) / len(values)))

    return {
        "labels": forecast_days,
        "values": forecast_values,
        "days_count": len(forecast_days)   # ✅ pass count to template for dynamic title
    }
