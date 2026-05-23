from twilio.rest import Client
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import time
import os

# ✅ Credentials loaded securely from environment variables
# Run these commands in CMD before starting your app (use your own values):
#   setx TWILIO_ACCOUNT_SID "your_twilio_account_sid"
#   setx TWILIO_AUTH_TOKEN  "your_twilio_auth_token"
#   setx EMAIL_ADDRESS      "your_email@gmail.com"
#   setx EMAIL_PASSWORD     "your_app_password"
#   setx ALERT_TO_EMAIL     "your_email@gmail.com"
#   setx WHATSAPP_TO        "+91xxxxxxxxxx"
# Then close and reopen CMD for the values to take effect.

account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
auth_token  = os.environ.get("TWILIO_AUTH_TOKEN")

if not account_sid or not auth_token:
    raise EnvironmentError(
        "❌ Twilio credentials missing!\n"
        "Run in CMD:\n"
        "  setx TWILIO_ACCOUNT_SID 'your_sid'\n"
        "  setx TWILIO_AUTH_TOKEN  'your_token'\n"
        "Then close and reopen CMD."
    )

client = Client(account_sid, auth_token)

# ✅ Email Credentials
EMAIL_ADDRESS  = os.environ.get("EMAIL_ADDRESS",  "")
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "")
ALERT_TO_EMAIL = os.environ.get("ALERT_TO_EMAIL", "")
WHATSAPP_TO    = os.environ.get("WHATSAPP_TO",    "")

if not EMAIL_PASSWORD:
    raise EnvironmentError(
        "❌ EMAIL_PASSWORD missing!\n"
        "Run in CMD:\n"
        "  setx EMAIL_PASSWORD 'your_app_password'\n"
        "Then close and reopen CMD."
    )

# ✅ Alert throttle — only send once per hour per city
# Stores {city: last_sent_timestamp}
_last_alert_sent = {}
ALERT_COOLDOWN_SECONDS = 3600  # 1 hour


def _is_throttled(city: str) -> bool:
    """Returns True if an alert was already sent for this city within the cooldown window."""
    last = _last_alert_sent.get(city, 0)
    return (time.time() - last) < ALERT_COOLDOWN_SECONDS


def _mark_sent(city: str):
    _last_alert_sent[city] = time.time()


def asthma_alert(aqi):
    if aqi <= 100:
        return "Air quality is safe for most users."
    elif aqi <= 150:
        return "Sensitive groups should reduce outdoor exposure."
    elif aqi <= 200:
        return "⚠ Warning: Unsafe air for asthma patients!"
    else:
        return "🚨 Severe Alert: Asthma patients must stay indoors!"


def send_whatsapp_alert(message_text, to_number=None):
    """
    Sends WhatsApp alert via Twilio Sandbox.

    ⚠ IMPORTANT: The recipient MUST have first sent the join keyword
    to whatsapp:+14155238886 from their WhatsApp. Check your Twilio Console
    at: Messaging → Try it Out → Send a WhatsApp Message
    """
    if to_number is None:
        to_number = WHATSAPP_TO
    try:
        if not to_number.startswith("whatsapp:"):
            to_number = f"whatsapp:{to_number}"
        message = client.messages.create(
            from_="whatsapp:+14155238886",
            body=message_text,
            to=to_number
        )
        print(f"✅ WhatsApp alert sent! SID: {message.sid}")
        return message.sid
    except Exception as e:
        print(f"❌ WhatsApp alert failed: {type(e).__name__}: {e}")
        return None


def send_email_alert(subject, body, to_email=None):
    """
    Sends email alert via Gmail SMTP.

    ⚠ IMPORTANT: Gmail requires 2FA enabled to use App Passwords.
    1. Go to myaccount.google.com → Security → 2-Step Verification → turn ON
    2. Then: Security → App Passwords → generate a new one for "Mail"
    3. Set it as environment variable EMAIL_PASSWORD
    """
    if to_email is None:
        to_email = ALERT_TO_EMAIL
    try:
        msg = MIMEMultipart()
        msg['From']    = EMAIL_ADDRESS
        msg['To']      = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'plain'))

        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            server.send_message(msg)

        print(f"✅ Email alert sent to {to_email}!")
        return "Email sent"
    except smtplib.SMTPAuthenticationError:
        print(f"❌ Email auth failed: Check that Gmail 2FA is ON and the App Password is correct.")
        return None
    except Exception as e:
        print(f"❌ Email alert failed: {type(e).__name__}: {e}")
        return None


def build_ai_intelligence_report(aqi, temperature, humidity=None, wind_speed=None):
    """
    Builds a structured AI Intelligence Report string.
    Returns: (whatsapp_block, email_block)
    """

    # ── Pollution Level Assessment ──────────────────────────────────────────────
    if aqi > 300:
        pollution_level = "🔴 Hazardous"
        pollution_detail = "Serious risk to entire population. Avoid ALL outdoor activity."
    elif aqi > 200:
        pollution_level = "🟠 Very Unhealthy"
        pollution_detail = "Health warnings for all groups. Minimise time outdoors."
    elif aqi > 150:
        pollution_level = "🟡 Unhealthy"
        pollution_detail = "Sensitive groups severely affected; general public at risk."
    elif aqi > 100:
        pollution_level = "🟢 Moderate"
        pollution_detail = "Acceptable for most; prolonged exposure risky for sensitives."
    else:
        pollution_level = "✅ Good"
        pollution_detail = "Air quality satisfactory. Little or no risk."

    # ── Pollution Trend Forecast ─────────────────────────────────────────────────
    if aqi > 200:
        trend = "📈 Worsening — elevated emissions + atmospheric trapping detected"
    elif aqi > 150:
        trend = "⚠ Fluctuating — pollution likely to persist through the day"
    elif aqi > 100:
        trend = "➡ Stable — no major improvement expected in next few hours"
    else:
        trend = "📉 Improving — conditions trending toward cleaner air"

    # ── Heat-Humidity Stress Index ───────────────────────────────────────────────
    if humidity is not None:
        feels_factor = temperature + 0.33 * humidity - 4.0
        if feels_factor > 42:
            heat_stress = f"🔥 Extreme heat stress (feels like ~{feels_factor:.0f}°C)"
        elif feels_factor > 35:
            heat_stress = f"⚠ Moderate heat stress (feels like ~{feels_factor:.0f}°C)"
        else:
            heat_stress = f"✅ Comfortable heat index (~{feels_factor:.0f}°C)"
    else:
        if temperature > 40:
            heat_stress = "🔥 Extreme heat stress"
        elif temperature > 35:
            heat_stress = "⚠ Moderate heat stress"
        else:
            heat_stress = "✅ Normal thermal conditions"

    # ── Wind Dispersion Capacity ─────────────────────────────────────────────────
    if wind_speed is not None:
        if wind_speed >= 5:
            wind_note = f"💨 Good dispersion (wind {wind_speed} m/s) — pollutants clearing"
        elif wind_speed >= 2:
            wind_note = f"🌬 Partial dispersion (wind {wind_speed} m/s) — moderate mixing"
        else:
            wind_note = f"😶‍🌫 Low dispersion (wind {wind_speed} m/s) — pollutants accumulating"
    else:
        wind_note = "🌬 Wind data unavailable — dispersion unknown"

    # ── Risk Summary ─────────────────────────────────────────────────────────────
    risk_factors = []
    if aqi > 150:
        risk_factors.append("High particulate load")
    if temperature > 38:
        risk_factors.append("Heat amplifies pollutant absorption")
    if humidity is not None and humidity > 75:
        risk_factors.append("High humidity worsens respiratory stress")
    if wind_speed is not None and wind_speed < 2:
        risk_factors.append("Stagnant air trapping pollutants")
    risk_summary = " | ".join(risk_factors) if risk_factors else "No compounding risk factors"

    wa_block = f"""
🤖 *AI Intelligence Report*
━━━━━━━━━━━━━━━━━━━━━━
• Pollution Level  : {pollution_level}
  {pollution_detail}
• Trend            : {trend}
• Heat-Humidity    : {heat_stress}
• Wind Dispersion  : {wind_note}
• Risk Factors     : {risk_summary}
━━━━━━━━━━━━━━━━━━━━━━"""

    em_block = f"""
🤖 AI INTELLIGENCE REPORT
{'─'*40}
  Pollution Level  : {pollution_level}
  Detail           : {pollution_detail}
  Trend            : {trend}
  Heat-Humidity    : {heat_stress}
  Wind Dispersion  : {wind_note}
  Risk Factors     : {risk_summary}
{'─'*40}"""

    return wa_block, em_block


def build_next_day_forecast(forecast: dict | None):
    """
    Builds a Next-Day Forecast block from a predict_next_day() result dict.
    Returns: (whatsapp_block, email_block)
    """
    if not forecast:
        wa = "\n📅 *Next-Day Forecast*\n  Data not available at this time."
        em = "\n📅 NEXT-DAY FORECAST\n  Data not available at this time."
        return wa, em

    p_aqi      = forecast.get("predicted_aqi",      "N/A")
    p_temp     = forecast.get("predicted_temp",     "N/A")
    p_humidity = forecast.get("predicted_humidity", "N/A")
    p_wind     = forecast.get("predicted_wind_speed","N/A")
    label      = forecast.get("forecast_label",     "Unknown")
    confidence = forecast.get("confidence",         "N/A")

    try:
        aqi_val = float(p_aqi)
        if aqi_val > 200:
            advisory = "🚨 Plan to stay indoors all day"
        elif aqi_val > 150:
            advisory = "⚠ Limit outdoor activities tomorrow"
        elif aqi_val > 100:
            advisory = "🟡 Sensitive groups take precautions"
        else:
            advisory = "✅ Conditions expected to be manageable"
    except (TypeError, ValueError):
        advisory = "Advisory unavailable"

    temp_str     = f"{p_temp}°C"     if p_temp     != "N/A" else "N/A"
    humidity_str = f"{p_humidity}%"  if p_humidity != "N/A" else "N/A"
    wind_str     = f"{p_wind} m/s"   if p_wind     != "N/A" else "N/A"
    conf_str     = f"{confidence}%"  if confidence != "N/A" else "N/A"

    wa_block = f"""
📅 *Next-Day Forecast*
━━━━━━━━━━━━━━━━━━━━━━
• Predicted AQI    : {p_aqi}  ({label})
• Temperature      : {temp_str}
• Humidity         : {humidity_str}
• Wind Speed       : {wind_str}
• Model Confidence : {conf_str}
• Advisory         : {advisory}
━━━━━━━━━━━━━━━━━━━━━━"""

    em_block = f"""
📅 NEXT-DAY FORECAST
{'─'*40}
  Predicted AQI    : {p_aqi}  ({label})
  Temperature      : {temp_str}
  Humidity         : {humidity_str}
  Wind Speed       : {wind_str}
  Model Confidence : {conf_str}
  Advisory         : {advisory}
{'─'*40}"""

    return wa_block, em_block


def send_all_alerts(city, aqi, temperature, humidity=None, wind_speed=None, next_day_forecast=None):
    """
    Master function — sends BOTH WhatsApp + Email with FULL detailed message.
    Throttled to once per hour per city to avoid spam and rate limits.
    """

    # ✅ Throttle check — skip if already sent within cooldown window
    if _is_throttled(city):
        print(f"⏳ Alert for {city} skipped — already sent within the last hour.")
        return

    # ---- Heat Analysis ----
    if temperature > 40:
        heat_alert = "🔥 Extreme heatstroke risk"
    elif temperature > 35:
        heat_alert = "⚠ Moderate heat stress"
    else:
        heat_alert = "✅ Normal temperature conditions"

    # ---- Weather Risk ----
    if humidity is not None and wind_speed is not None:
        if humidity > 75 and wind_speed > 3:
            rain_alert = "🌧 Possible rainfall / storm conditions"
        else:
            rain_alert = "☀ No immediate rainfall risk"
    else:
        rain_alert = "☀ No immediate rainfall risk"

    # ---- AQI Status ----
    if aqi > 200:
        aqi_status = "🚨 Unhealthy air conditions detected"
    elif aqi > 150:
        aqi_status = "⚠ Unhealthy for sensitive groups"
    else:
        aqi_status = "⚠ Moderate air quality"

    wa_ai_report, em_ai_report = build_ai_intelligence_report(aqi, temperature, humidity, wind_speed)
    wa_forecast,  em_forecast  = build_next_day_forecast(next_day_forecast)

    whatsapp_message = f"""
🌍 *EcoWatch AI Intelligence Alert*

📍 Location: {city}

🌫 *Air Quality*
AQI: {aqi}
{aqi_status}

🫁 *Health Impact*
• Respiratory irritation risk
• Asthma & heart patients vulnerable
• Children & elderly at risk

🌡 *Heat Analysis*
Temperature: {temperature}°C
{heat_alert}

🌧 *Weather Risk*
{rain_alert}
{wa_ai_report}
{wa_forecast}

🛡 *Recommended Actions*
• Limit outdoor exposure 🚫
• Wear N95 mask 😷
• Stay hydrated 💧
• Keep indoor air clean 🏠

⚙ Real-time AI-driven environmental monitoring
– EcoWatch AI
"""

    email_subject = f"🚨 EcoWatch Alert: {city} — AQI {aqi} Detected"
    email_body = f"""
EcoWatch AI Intelligence Alert
================================

📍 Location   : {city}

🌫 AIR QUALITY
   AQI        : {aqi}
   Status     : {aqi_status}

🫁 HEALTH IMPACT
   • Respiratory irritation risk
   • Asthma & heart patients vulnerable
   • Children & elderly at risk

🌡 HEAT ANALYSIS
   Temperature : {temperature}°C
   Risk        : {heat_alert}

🌧 WEATHER RISK
   {rain_alert}
{em_ai_report}
{em_forecast}

🛡 RECOMMENDED ACTIONS
   • Limit outdoor exposure
   • Wear N95 mask
   • Stay hydrated
   • Keep indoor air clean

--
⚙ Real-time AI-driven environmental monitoring
– EcoWatch AI
"""

    wa_result    = send_whatsapp_alert(whatsapp_message)
    email_result = send_email_alert(email_subject, email_body)

    # ✅ Only mark as sent if at least one channel succeeded
    if wa_result or email_result:
        _mark_sent(city)
        print(f"✅ Alert marked as sent for {city}. Next alert allowed in 1 hour.")
    else:
        print(f"⚠ Both channels failed for {city}. Alert NOT throttled — will retry on next trigger.")