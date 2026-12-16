import os
from dotenv import load_dotenv

load_dotenv()

# ── API Keys ─────────────────────────────────────────────────────────────────
SARVAM_KEY    = os.getenv("SARVAM_KEY", "")
ANTHROPIC_KEY = os.getenv("ANTHROPIC_KEY", "")
GROQ_KEY      = os.getenv("GROQ_KEY", "")

# ── MongoDB ───────────────────────────────────────────────────────────────────
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
DB_NAME   = os.getenv("DB_NAME", "munshi_box")

# ── MQTT ──────────────────────────────────────────────────────────────────────
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASS = os.getenv("MQTT_PASS", "")

# ── Audio ─────────────────────────────────────────────────────────────────────
SAMPLE_RATE  = 16000
RECORD_SECS  = 4
SESSION_TTL  = 600

# ── Scheme DB ─────────────────────────────────────────────────────────────────
SCHEME_STALE_DAYS    = 90
REMINDER_DAYS        = 15
PHONE_RETENTION_DAYS = 90

# ── Flask ─────────────────────────────────────────────────────────────────────
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key")
DEBUG      = os.getenv("DEBUG", "true").lower() == "true"
PORT       = int(os.getenv("PORT", "5000"))

# ── WhatsApp (Twilio) ─────────────────────────────────────────────────────────
TWILIO_SID   = os.getenv("TWILIO_SID", "")
TWILIO_TOKEN = os.getenv("TWILIO_TOKEN", "")
TWILIO_FROM  = os.getenv("TWILIO_FROM", "whatsapp:+14155238886")

# ── Returning-user key salt ───────────────────────────────────────────────────
USER_KEY_SALT = os.getenv("USER_KEY_SALT", "default-salt")
