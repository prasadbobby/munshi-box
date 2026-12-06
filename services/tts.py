"""Text-to-Speech via Sarvam AI. Returns audio bytes (WAV)."""
import requests
from config import SARVAM_KEY

LANG_TO_VOICE = {
    "hi-IN": "meera",
    "te-IN": "arvind",
    "en-IN": "maya",
}


def synthesize(text: str, language: str = "en-IN") -> bytes | None:
    """Returns WAV bytes or None on error."""
    voice = LANG_TO_VOICE.get(language, "maya")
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
                "model": "bulbul:v1",
            },
            timeout=30,
        )
        resp.raise_for_status()
        # Sarvam returns base64-encoded audio in JSON
        import base64
        audio_b64 = resp.json().get("audios", [""])[0]
        return base64.b64decode(audio_b64) if audio_b64 else None
    except Exception as e:
        print(f"[TTS] error: {e}")
        return None
