"""
WebSocket audio pipeline (flask-socketio).

Flow:
  ESP32 connects → join_session(session_id)
  ESP32 sends audio chunks → audio_chunk events (binary PCM or base64)
  On end_recording → STT → Claude → rules engine → reply sent back
  Reply: {text, audio_b64, done, slip}

Why WebSocket over MQTT for audio:
  - Direct binary streaming, no broker hop
  - Lower latency (~1s vs ~2-3s)
  - Native ESP32 WebSocket library (ArduinoWebsockets)
  - MQTT still used for simple device control (boot trigger, status)
"""
import io, wave, base64
from datetime import datetime
from flask_socketio import SocketIO, join_room, emit, disconnect

from models import sessions, schemes as schemes_col
from services import stt, claude_service, rules_engine, slip_generator, tts
from config import SAMPLE_RATE

socketio = SocketIO()

# In-memory audio buffer per session (cleared after each turn)
_audio_buffers: dict[str, list[bytes]] = {}


def init_socketio(app):
    socketio.init_app(app, cors_allowed_origins="*", async_mode="threading")
    return socketio


# ── Connection ────────────────────────────────────────────────────────────────

@socketio.on("connect")
def on_connect():
    print(f"[WS] client connected")


@socketio.on("disconnect")
def on_disconnect():
    print(f"[WS] client disconnected")


# ── Join session room ─────────────────────────────────────────────────────────

@socketio.on("join_session")
def on_join(data: dict):
    session_id = data.get("session_id")
    language   = data.get("language", "en-IN")

    session = sessions.find_one({"session_id": session_id})
    if not session:
        emit("error", {"msg": "session not found"})
        return

    join_room(session_id)
    _audio_buffers[session_id] = []

    # Send the last assistant message so ESP32 can display / play it
    conv = session.get("conversation", [])
    last_reply = next(
        (m["content"] for m in reversed(conv) if m["role"] == "assistant"), ""
    )
    emit("ready", {
        "session_id": session_id,
        "last_reply":  last_reply,
        "language":    session.get("language", "en-IN"),
    })


# ── Audio chunk streaming ─────────────────────────────────────────────────────

@socketio.on("audio_chunk")
def on_audio_chunk(data):
    """
    data: {"session_id": str, "chunk": <base64 PCM bytes>}
    OR binary frame with session_id prepended as 36-byte prefix.
    """
    session_id = data.get("session_id") if isinstance(data, dict) else None
    if not session_id:
        emit("error", {"msg": "session_id required"})
        return

    chunk_b64 = data.get("chunk", "")
    try:
        chunk = base64.b64decode(chunk_b64)
    except Exception:
        return

    if session_id not in _audio_buffers:
        _audio_buffers[session_id] = []
    _audio_buffers[session_id].append(chunk)


# ── End of recording → process ────────────────────────────────────────────────

@socketio.on("end_recording")
def on_end_recording(data: dict):
    """
    ESP32 sends this when user releases the BOOT button (or VAD triggers).
    data: {"session_id": str, "language": str (optional override)}
    """
    session_id = data.get("session_id")
    if not session_id:
        emit("error", {"msg": "session_id required"})
        return

    session = sessions.find_one({"session_id": session_id})
    if not session:
        emit("error", {"msg": "session not found"})
        return

    if session.get("done"):
        emit("error", {"msg": "session already ended"})
        return

    lang   = data.get("language") or session.get("language", "en-IN")
    chunks = _audio_buffers.pop(session_id, [])

    if not chunks:
        emit("reply", {"text": "No audio received. Press BOOT and speak.", "session_id": session_id})
        return

    # Build WAV from raw PCM chunks
    pcm_all = b"".join(chunks)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm_all)
    wav_bytes = buf.getvalue()

    # RMS check
    import numpy as np
    samples = np.frombuffer(pcm_all, dtype=np.int16).astype(np.float32)
    rms = float(np.sqrt(np.mean(samples ** 2))) / 32768.0 if len(samples) else 0
    print(f"[WS] session={session_id} rms={rms:.4f}")

    if rms < 0.005:
        reply_text = "Audio too quiet. Please speak louder and try again."
        emit("reply", {"text": reply_text, "session_id": session_id, "audio_b64": _tts_b64(reply_text, lang)})
        return

    # STT
    try:
        transcript, detected_lang = stt.transcribe(wav_bytes, lang)
    except Exception as e:
        emit("error", {"msg": f"STT failed: {e}"})
        return

    if not transcript:
        reply_text = "Could not understand. Please speak clearly and try again."
        emit("reply", {"text": reply_text, "session_id": session_id, "audio_b64": _tts_b64(reply_text, lang)})
        return

    print(f"[WS] transcript: {transcript!r}  lang={detected_lang}")

    # Update conversation + extract facts
    conv = session.get("conversation", [])
    conv.append({"role": "user", "content": transcript})

    result    = claude_service.extract_and_respond(conv, language=detected_lang)
    new_facts = {**session.get("facts", {}), **result.get("facts", {})}
    reply_q   = result.get("next_question", "")
    done      = result.get("done", False)

    conv.append({"role": "assistant", "content": reply_q})

    sessions.update_one(
        {"session_id": session_id},
        {"$set": {
            "conversation": conv,
            "facts":        new_facts,
            "language":     detected_lang,
            "last_active":  datetime.utcnow(),
        }}
    )

    response = {
        "session_id":  session_id,
        "transcript":  transcript,
        "language":    detected_lang,
        "text":        reply_q,
        "audio_b64":   _tts_b64(reply_q, detected_lang),
        "done":        done,
        "facts":       new_facts,
    }

    if done:
        all_schemes    = list(schemes_col.find({}, {"_id": 0}))
        scheme_results = rules_engine.evaluate_all(all_schemes, new_facts)
        slip = slip_generator.generate(
            session={"language": detected_lang},
            scheme_results=scheme_results,
            doc_mismatches=session.get("doc_mismatches", []),
        )
        sessions.update_one(
            {"session_id": session_id},
            {"$set": {"slip": slip, "done": True, "ended_at": datetime.utcnow()}}
        )
        response["slip"] = slip

        # Explain results in spoken form
        explanation = claude_service.explain_results(scheme_results, detected_lang)
        response["text"]      = explanation
        response["audio_b64"] = _tts_b64(explanation, detected_lang)

    emit("reply", response, room=session_id)


# ── MQTT bridge: BOOT button press → trigger a session turn ──────────────────
# (Used when ESP32 uses MQTT control + WebSocket audio)

@socketio.on("mqtt_trigger")
def on_mqtt_trigger(data: dict):
    """
    ESP32 can send this instead of streaming raw audio —
    for the current laptop-mic pipeline where audio is recorded on the laptop.
    data: {"session_id": str, "transcript": str, "language": str}
    """
    session_id = data.get("session_id")
    transcript = data.get("transcript", "").strip()
    lang       = data.get("language", "en-IN")

    if not session_id or not transcript:
        emit("error", {"msg": "session_id and transcript required"})
        return

    session = sessions.find_one({"session_id": session_id})
    if not session:
        emit("error", {"msg": "session not found"})
        return

    conv = session.get("conversation", [])
    conv.append({"role": "user", "content": transcript})

    result    = claude_service.extract_and_respond(conv, language=lang)
    new_facts = {**session.get("facts", {}), **result.get("facts", {})}
    reply_q   = result.get("next_question", "")
    done      = result.get("done", False)

    conv.append({"role": "assistant", "content": reply_q})
    sessions.update_one(
        {"session_id": session_id},
        {"$set": {"conversation": conv, "facts": new_facts, "last_active": datetime.utcnow()}}
    )

    response = {
        "session_id": session_id,
        "text":       reply_q,
        "audio_b64":  _tts_b64(reply_q, lang),
        "done":       done,
    }

    if done:
        all_schemes    = list(schemes_col.find({}, {"_id": 0}))
        scheme_results = rules_engine.evaluate_all(all_schemes, new_facts)
        slip = slip_generator.generate({"language": lang}, scheme_results,
                                        session.get("doc_mismatches", []))
        sessions.update_one({"session_id": session_id},
                             {"$set": {"slip": slip, "done": True}})
        response["slip"] = slip
        response["text"] = claude_service.explain_results(scheme_results, lang)
        response["audio_b64"] = _tts_b64(response["text"], lang)

    emit("reply", response)


# ── Helper ────────────────────────────────────────────────────────────────────

def _tts_b64(text: str, lang: str) -> str | None:
    audio = tts.synthesize(text, lang)
    return base64.b64encode(audio).decode() if audio else None
