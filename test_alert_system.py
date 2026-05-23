"""
╔══════════════════════════════════════════════════════════════╗
║         EcoWatch Alert System — Diagnostic Test Suite        ║
║  Run: python test_alert_system.py                            ║
║  Each test prints ✅ PASS or ❌ FAIL with a clear reason.    ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import sys
import time
import smtplib
import traceback
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
# Best practice: load from environment variables.
# Fallback to hardcoded values only for local testing.

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.environ.get("TWILIO_AUTH_TOKEN",  "")
WHATSAPP_TO        = os.environ.get("WHATSAPP_TO",        "")   # Your number
WHATSAPP_FROM      = os.environ.get("WHATSAPP_FROM",      "+14155238886")    # Twilio sandbox number

EMAIL_ADDRESS      = os.environ.get("EMAIL_ADDRESS",      "")
EMAIL_PASSWORD     = os.environ.get("EMAIL_PASSWORD",     "")
EMAIL_TO           = os.environ.get("EMAIL_TO",           "")

# ─── HELPERS ──────────────────────────────────────────────────────────────────

PASS = "✅ PASS"
FAIL = "❌ FAIL"
SKIP = "⏭  SKIP"

results = []

def report(name, status, detail=""):
    tag = f"[{status}]"
    line = f"{tag:<12} {name}"
    if detail:
        line += f"\n             → {detail}"
    print(line)
    results.append((name, status))

def separator(title=""):
    if title:
        print(f"\n{'─'*20} {title} {'─'*20}")
    else:
        print("─" * 60)

# ══════════════════════════════════════════════════════════════
# TEST 1 — Check Required Libraries Are Installed
# ══════════════════════════════════════════════════════════════
separator("1. LIBRARY CHECKS")

def test_library(lib_name, import_name=None):
    import importlib
    try:
        importlib.import_module(import_name or lib_name)
        report(f"Library: {lib_name}", PASS)
        return True
    except ImportError as e:
        report(f"Library: {lib_name}", FAIL, f"Install with: pip install {lib_name}  →  {e}")
        return False

twilio_ok = test_library("twilio")
test_library("smtplib",   "smtplib")   # stdlib — always present
test_library("email",     "email")     # stdlib — always present

# ══════════════════════════════════════════════════════════════
# TEST 2 — Validate Twilio Credentials (REST API call)
# ══════════════════════════════════════════════════════════════
separator("2. TWILIO CREDENTIAL CHECK")

twilio_client = None
if twilio_ok:
    try:
        from twilio.rest import Client
        twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
        account = twilio_client.api.accounts(TWILIO_ACCOUNT_SID).fetch()
        report("Twilio credentials valid", PASS, f"Account status: {account.status}")
    except Exception as e:
        report("Twilio credentials valid", FAIL, str(e))
        twilio_client = None
else:
    report("Twilio credentials valid", SKIP, "twilio library not installed")

# ══════════════════════════════════════════════════════════════
# TEST 3 — Check WhatsApp Sandbox Opt-In
# ══════════════════════════════════════════════════════════════
separator("3. WHATSAPP SANDBOX OPT-IN CHECK")

if twilio_client:
    try:
        to_wa = f"whatsapp:{WHATSAPP_TO}"
        # Fetch recent messages to/from this number to check if they've interacted
        messages = twilio_client.messages.list(to=to_wa, limit=5)
        if messages:
            last = messages[0]
            report("WhatsApp opt-in (recent message found)", PASS,
                   f"Last message on {last.date_sent}, status: {last.status}")
        else:
            messages_from = twilio_client.messages.list(from_=to_wa, limit=5)
            if messages_from:
                report("WhatsApp opt-in (message from user found)", PASS,
                       "User has messaged the sandbox before")
            else:
                report("WhatsApp opt-in", FAIL,
                       f"No messages found for {WHATSAPP_TO}.\n"
                       f"             → From WhatsApp, send the join keyword to +14155238886.\n"
                       f"             → Find your keyword at: Twilio Console → Messaging → Try WhatsApp")
    except Exception as e:
        report("WhatsApp opt-in check", FAIL, str(e))
else:
    report("WhatsApp opt-in check", SKIP, "Twilio client not available")

# ══════════════════════════════════════════════════════════════
# TEST 4 — Send a Real WhatsApp Test Message
# ══════════════════════════════════════════════════════════════
separator("4. WHATSAPP SEND TEST")

if twilio_client:
    try:
        to_wa   = f"whatsapp:{WHATSAPP_TO}"
        from_wa = f"whatsapp:{WHATSAPP_FROM}"
        msg = twilio_client.messages.create(
            from_=from_wa,
            body="🧪 EcoWatch Alert Test\nThis is a diagnostic message from test_alert_system.py.\nIf you see this, WhatsApp alerts are working! ✅",
            to=to_wa
        )
        report("Send WhatsApp message", PASS, f"SID: {msg.sid}  |  Status: {msg.status}")
    except Exception as e:
        err = str(e)
        hint = ""
        if "63007" in err or "not opted" in err.lower():
            hint = "The recipient has NOT sent the join keyword to the sandbox."
        elif "21608" in err:
            hint = "The 'from' number is not WhatsApp-enabled in your Twilio account."
        elif "20003" in err or "authenticate" in err.lower():
            hint = "Invalid Twilio credentials (Account SID or Auth Token is wrong)."
        report("Send WhatsApp message", FAIL, f"{err}  |  {hint}" if hint else err)
else:
    report("Send WhatsApp message", SKIP, "Twilio client not available")

# ══════════════════════════════════════════════════════════════
# TEST 5 — Gmail SMTP Authentication Check
# ══════════════════════════════════════════════════════════════
separator("5. GMAIL SMTP AUTH CHECK")

smtp_ok = False
try:
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
        server.login(EMAIL_ADDRESS, EMAIL_PASSWORD.replace(" ", ""))
        smtp_ok = True
        report("Gmail SMTP login", PASS, f"Authenticated as {EMAIL_ADDRESS}")
except smtplib.SMTPAuthenticationError as e:
    report("Gmail SMTP login", FAIL,
           "Wrong email/password, OR Gmail 2FA is OFF, OR App Password not used.\n"
           "             → myaccount.google.com → Security → 2-Step Verification → ON\n"
           "             → Then: Security → App Passwords → generate one for 'Mail'")
except smtplib.SMTPConnectError as e:
    report("Gmail SMTP login", FAIL, f"Cannot connect to smtp.gmail.com:465  →  {e}")
except Exception as e:
    report("Gmail SMTP login", FAIL, str(e))

# ══════════════════════════════════════════════════════════════
# TEST 6 — Send a Real Test Email
# ══════════════════════════════════════════════════════════════
separator("6. EMAIL SEND TEST")

if smtp_ok:
    try:
        msg = MIMEMultipart()
        msg["From"]    = EMAIL_ADDRESS
        msg["To"]      = EMAIL_TO
        msg["Subject"] = "🧪 EcoWatch Alert — Diagnostic Test Email"
        body = (
            "EcoWatch Alert System — Diagnostic Test\n"
            "=========================================\n\n"
            "If you received this email, your Gmail SMTP setup is working correctly. ✅\n\n"
            "Sent by: test_alert_system.py"
        )
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
            server.login(EMAIL_ADDRESS, EMAIL_PASSWORD.replace(" ", ""))
            server.send_message(msg)
        report("Send test email", PASS, f"Email delivered to {EMAIL_TO}")
    except Exception as e:
        report("Send test email", FAIL, str(e))
else:
    report("Send test email", SKIP, "SMTP login failed — fix Test 5 first")

# ══════════════════════════════════════════════════════════════
# TEST 7 — Alert Logic Unit Tests (no network needed)
# ══════════════════════════════════════════════════════════════
separator("7. ALERT LOGIC UNIT TESTS")

def asthma_alert(aqi):
    if aqi <= 100:
        return "Air quality is safe for most users."
    elif aqi <= 150:
        return "Sensitive groups should reduce outdoor exposure."
    elif aqi <= 200:
        return "⚠ Warning: Unsafe air for asthma patients!"
    else:
        return "🚨 Severe Alert: Asthma patients must stay indoors!"

test_cases = [
    (50,  "Air quality is safe for most users."),
    (100, "Air quality is safe for most users."),
    (101, "Sensitive groups should reduce outdoor exposure."),
    (150, "Sensitive groups should reduce outdoor exposure."),
    (151, "⚠ Warning: Unsafe air for asthma patients!"),
    (200, "⚠ Warning: Unsafe air for asthma patients!"),
    (201, "🚨 Severe Alert: Asthma patients must stay indoors!"),
    (400, "🚨 Severe Alert: Asthma patients must stay indoors!"),
]

all_logic_pass = True
for aqi, expected in test_cases:
    got = asthma_alert(aqi)
    if got == expected:
        report(f"asthma_alert(AQI={aqi})", PASS)
    else:
        report(f"asthma_alert(AQI={aqi})", FAIL, f"Expected: {expected!r}\n             Got:      {got!r}")
        all_logic_pass = False

# ══════════════════════════════════════════════════════════════
# TEST 8 — Throttle Mechanism Test
# ══════════════════════════════════════════════════════════════
separator("8. THROTTLE / COOLDOWN LOGIC TEST")

_last_alert_sent = {}
ALERT_COOLDOWN_SECONDS = 3600

def _is_throttled(city):
    last = _last_alert_sent.get(city, 0)
    return (time.time() - last) < ALERT_COOLDOWN_SECONDS

def _mark_sent(city):
    _last_alert_sent[city] = time.time()

# Fresh city should NOT be throttled
if not _is_throttled("TestCity"):
    report("Throttle: fresh city not blocked", PASS)
else:
    report("Throttle: fresh city not blocked", FAIL, "City was throttled before any alert was sent")

# After marking sent, should be throttled
_mark_sent("TestCity")
if _is_throttled("TestCity"):
    report("Throttle: city blocked after send", PASS)
else:
    report("Throttle: city blocked after send", FAIL, "City was NOT throttled after marking sent")

# Different city should NOT be throttled
if not _is_throttled("OtherCity"):
    report("Throttle: different city not blocked", PASS)
else:
    report("Throttle: different city not blocked", FAIL, "Different city was incorrectly throttled")

# Simulate cooldown expiry by backdating the timestamp
_last_alert_sent["TestCity"] = time.time() - (ALERT_COOLDOWN_SECONDS + 1)
if not _is_throttled("TestCity"):
    report("Throttle: cooldown expires correctly", PASS)
else:
    report("Throttle: cooldown expires correctly", FAIL, "City still throttled after cooldown window passed")

# ══════════════════════════════════════════════════════════════
# TEST 9 — Environment Variable Security Check
# ══════════════════════════════════════════════════════════════
separator("9. SECURITY CHECK")

using_hardcoded = []
if not TWILIO_ACCOUNT_SID:
    using_hardcoded.append("TWILIO_ACCOUNT_SID")
if not TWILIO_AUTH_TOKEN:
    using_hardcoded.append("TWILIO_AUTH_TOKEN")
if not EMAIL_PASSWORD:
    using_hardcoded.append("EMAIL_PASSWORD")

if not using_hardcoded:
    report("Credentials loaded from env vars", PASS)
else:
    report("Credentials loaded from env vars", FAIL,
           f"These are hardcoded (exposed!): {', '.join(using_hardcoded)}\n"
           f"             → Set them as environment variables:\n"
           f"               export TWILIO_ACCOUNT_SID='...'  TWILIO_AUTH_TOKEN='...'  EMAIL_PASSWORD='...'")

# ══════════════════════════════════════════════════════════════
# SUMMARY
# ══════════════════════════════════════════════════════════════
separator("SUMMARY")

passed = sum(1 for _, s in results if s == PASS)
failed = sum(1 for _, s in results if s == FAIL)
skipped = sum(1 for _, s in results if s == SKIP)
total  = len(results)

print(f"\n  Total : {total}   ✅ Passed: {passed}   ❌ Failed: {failed}   ⏭  Skipped: {skipped}\n")

if failed == 0:
    print("🎉 All tests passed! Your alert system should be working correctly.")
else:
    print(f"⚠  {failed} test(s) failed. Fix the issues above and re-run this script.")

separator()
sys.exit(0 if failed == 0 else 1)
