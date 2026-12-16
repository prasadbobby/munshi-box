"""
Liveness check from 2-4 kiosk camera frames.
Claude only *observes* (face count, spoof signs, change between frames);
the live/not-live decision below is deterministic.
No face recognition / identity matching is done.
"""
import base64, io, json
import anthropic
from PIL import Image, ImageChops, ImageStat
from config import ANTHROPIC_KEY

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

# ponytail: fixed threshold, calibrate on real ESP32-CAM frames (static scene noise ~0.5-1.5)
MOTION_MIN = 2.0

_PROMPT = """These {n} images are consecutive frames (about 0.5 s apart) from a welfare-kiosk camera.
Report only what you observe. Reply with ONLY this JSON:
{{"face_counts": [<number of human faces in each frame>],
  "spoof_signs": [<ONLY visible physical evidence that the face is shown on a device or paper held to the camera:
                   e.g. "phone screen bezel", "printed paper edge", "moire pattern", "screen glare", "fingers holding a photo";
                   empty list if none>],
  "pose_or_eyes_changed": <true if head pose, eyes or expression visibly change across frames>}}
Do NOT put lack of movement, same expression or image quality into spoof_signs — movement is measured separately.
A person standing still in front of the camera is normal."""


def _small_gray(b: bytes) -> Image.Image:
    return Image.open(io.BytesIO(b)).convert("L").resize((64, 64))


def motion_score(frames: list[bytes]) -> float:
    """Mean absolute pixel difference between consecutive frames (0-255)."""
    imgs = [_small_gray(f) for f in frames]
    diffs = [ImageStat.Stat(ImageChops.difference(a, b)).mean[0] for a, b in zip(imgs, imgs[1:])]
    return round(sum(diffs) / len(diffs), 2)


def _jpeg(b: bytes) -> str:
    img = Image.open(io.BytesIO(b)).convert("RGB")
    img.thumbnail((1024, 1024))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode()


def observe(frames: list[bytes]) -> dict:
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg(f)}}
               for f in frames]
    content.append({"type": "text", "text": _PROMPT.format(n=len(frames))})
    resp = _client.messages.create(model="claude-sonnet-4-6", max_tokens=300,
                                   messages=[{"role": "user", "content": content}])
    raw = resp.content[0].text
    try:
        d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except (ValueError, json.JSONDecodeError):
        d = {}
    counts = d.get("face_counts")
    if not isinstance(counts, list) or len(counts) != len(frames):
        counts = [0] * len(frames)
    return {
        "face_counts": [int(c) if isinstance(c, (int, float)) else 0 for c in counts],
        "spoof_signs": [str(s) for s in d.get("spoof_signs") or []],
        "pose_or_eyes_changed": bool(d.get("pose_or_eyes_changed")),
    }


def decide(obs: dict, motion: float) -> tuple[bool, str]:
    counts = obs["face_counts"]
    if not counts or min(counts) == 0:
        return False, "No face visible in every frame"
    if max(counts) > 1:
        return False, "More than one face in view"
    if obs["spoof_signs"]:
        return False, "Possible spoof: " + ", ".join(obs["spoof_signs"])
    if motion < MOTION_MIN and not obs["pose_or_eyes_changed"]:
        return False, f"No movement between frames (motion {motion})"
    return True, "Live person detected"


def check(frames: list[bytes]) -> dict:
    if len(frames) < 2:
        raise ValueError("need at least 2 frames")
    frames = frames[:4]
    motion = motion_score(frames)
    obs = observe(frames)
    live, reason = decide(obs, motion)
    return {"live": live, "reason": reason, "motion_score": motion, **obs}


if __name__ == "__main__":
    o = {"face_counts": [1, 1], "spoof_signs": [], "pose_or_eyes_changed": False}
    assert decide(o, 5.0)[0] is True
    assert decide(o, 0.3)[0] is False
    assert decide({**o, "pose_or_eyes_changed": True}, 0.3)[0] is True
    assert decide({**o, "face_counts": [1, 0]}, 5.0)[0] is False
    assert decide({**o, "face_counts": [2, 2]}, 5.0)[0] is False
    assert decide({**o, "spoof_signs": ["phone screen bezel"]}, 5.0)[0] is False
    print("liveness decide() ok")
