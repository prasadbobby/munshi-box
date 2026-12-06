import os
from dotenv import load_dotenv

load_dotenv()

# ── API Keys ────────────────────────────────────────────────────────────────────
SARVAM_KEY    = os.getenv("SARVAM_KEY", "")
ANTHROPIC_KEY = os.getenv("ANTHROPIC_KEY", "")
GROQ_KEY      = os.getenv("GROQ_KEY", "")

# ── MongoDB ───────────────────────────────────────────────────────────────────
MONGO_URI = os.getenv("MONGO_URI", "")
DB_NAME   = os.getenv("DB_NAME", "munshi_box")

# ── MQTT (for ESP32 control messages) ────────────────────────────────────────
MQTT_HOST = os.getenv("MQTT_HOST", "")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASS = os.getenv("MQTT_PASS", "")

# ── Audio ─────────────────────────────────────────────────────────────────────
SAMPLE_RATE  = 16000
RECORD_SECS  = 4
SESSION_TTL  = 600  # seconds of silence before auto-wipe

# ── Scheme DB ─────────────────────────────────────────────────────────────────
SCHEME_STALE_DAYS = 90  # records older than this say "check at office"

# ── Phone reminder ────────────────────────────────────────────────────────────
REMINDER_DAYS      = 15
PHONE_RETENTION_DAYS = 90

# ── Flask ─────────────────────────────────────────────────────────────────────
SECRET_KEY   = os.getenv("SECRET_KEY", "dev-secret-change-in-prod")
DEBUG        = True
PORT         = 5000
