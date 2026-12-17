"""Text-to-Speech via Sarvam AI. Returns audio bytes (WAV)."""
import requests
from config import SARVAM_KEY

LANG_TO_VOICE = {
    "en-IN": "simran",
    "hi-IN": "neha",
    "te-IN": "kavitha",  # change here to switch the Telugu voice
    "ta-IN": "roopa",
    "kn-IN": "roopa",
    "mr-IN": "neha",
}


def synthesize(text: str, language: str = "en-IN") -> bytes | None:
    """Returns WAV bytes or None on error."""
    voice = LANG_TO_VOICE.get(language, "neha")
    try:
        resp = requests.post(
            "https://api.sarvam.ai/text-to-speech",
            headers={
                "api-subscription-key": SARVAM_KEY,
                "Content-Type": "application/json",
            },
            json={
                "text": text,
                "target_language_code": language,
                "speaker": voice,
                "pitch": 0,
                "pace": 0.9,
                "loudness": 1.5,
                "speech_sample_rate": 16000,
                "enable_preprocessing": True,
                "model": "bulbul:v3",
            },
            timeout=30,
        )
        resp.raise_for_status()
        # Sarvam returns base64-encoded audio in JSON
        import base64
        audio_b64 = resp.json().get("audios", [""])[0]
        return base64.b64decode(audio_b64) if audio_b64 else None
    except requests.HTTPError as e:
        print(f"[TTS] error: {e} — body: {e.response.text[:500]}")
        return None
    except Exception as e:
        print(f"[TTS] error: {e}")
        return None
