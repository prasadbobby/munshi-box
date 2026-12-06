"""Speech-to-Text: Sarvam primary, Groq fallback."""
import io, wave, json, requests
from groq import Groq
from config import SARVAM_KEY, GROQ_KEY, SAMPLE_RATE

KEYTERMS = [
    "Andhra Pradesh", "Telangana", "Rajasthan", "Maharashtra", "Tamil Nadu",
    "Karnataka", "Uttar Pradesh", "Bihar", "Odisha", "West Bengal",
    "Aadhaar", "BPL", "ration card", "widow", "widower", "pension",
    "SC", "ST", "OBC", "disability", "land", "income", "farmer",
    "scholarship", "maternity", "LPG", "ration", "job card",
]


def build_wav(pcm_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm_bytes)
    return buf.getvalue()


def transcribe_sarvam(wav_bytes: bytes, language: str = "unknown") -> tuple[str, str]:
    resp = requests.post(
        "https://api.sarvam.ai/speech-to-text",
        headers={"api-subscription-key": SARVAM_KEY},
        files={"file": ("audio.wav", wav_bytes, "audio/wav")},
        data={
            "model": "saaras:v4",
            "language_code": language,
            "mode": "transcribe",
            "keyterms": json.dumps(KEYTERMS),
        },
        timeout=30,
    )
    resp.raise_for_status()
    result  = resp.json()
    text    = result.get("transcript", "").strip()
    lang    = result.get("language_code", "en-IN")
    return text, lang


def transcribe_groq(wav_bytes: bytes) -> tuple[str, str]:
    g = Groq(api_key=GROQ_KEY)
    r = g.audio.transcriptions.create(
        file=("audio.wav", wav_bytes, "audio/wav"),
        model="whisper-large-v3-turbo",
        language="en",
        response_format="text",
    )
    return r.strip(), "en-IN"


def transcribe(wav_bytes: bytes, language: str = "unknown") -> tuple[str, str]:
    """Returns (transcript, language_code). Sarvam primary, Groq fallback."""
    try:
        text, lang = transcribe_sarvam(wav_bytes, language)
        if text and text not in (".", ",", "?"):
            return text, lang
    except Exception as e:
        print(f"[STT] Sarvam error: {e} → Groq fallback")
    return transcribe_groq(wav_bytes)
