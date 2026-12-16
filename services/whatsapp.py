"""Slip delivery: Twilio WhatsApp when configured, always a wa.me link + QR the visitor can scan."""
import base64, io
from urllib.parse import quote
import qrcode
import requests
from config import TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM


def normalize_phone(phone: str) -> str | None:
    digits = "".join(c for c in str(phone) if c.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


def qr_text(slip: dict) -> str:
    """Short version for the QR — a long text makes a QR too dense to scan off a screen."""
    parts = [f"Munshi Box HAQ PARCHI {slip.get('family_code','')}"]
    if slip.get("schemes_likely"):
        parts.append("May apply: " + "; ".join(s["name"] for s in slip["schemes_likely"]))
    if slip.get("schemes_check"):
        parts.append("Check at office: " + "; ".join(s["name"] for s in slip["schemes_check"][:4]))
    if slip.get("carry_these"):
        parts.append("Carry: " + ", ".join(slip["carry_these"][:6]))
    parts.append("No agent needed. Do not pay anyone.")
    return "\n".join(parts)


def qr_png_b64(data: str) -> str:
    img = qrcode.make(data, box_size=4, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def send_twilio(phone10: str, body: str) -> tuple[bool, str]:
    if not (TWILIO_SID and TWILIO_TOKEN):
        return False, "twilio not configured"
    r = requests.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_SID}/Messages.json",
        auth=(TWILIO_SID, TWILIO_TOKEN),
        data={"From": TWILIO_FROM, "To": f"whatsapp:+91{phone10}", "Body": body[:1500]},
        timeout=20,
    )
    if r.status_code in (200, 201):
        return True, r.json().get("sid", "")
    return False, f"twilio {r.status_code}: {r.text[:200]}"


def deliver(slip: dict, full_text: str, phone: str | None = None) -> dict:
    short = qr_text(slip)
    out = {
        "sent": False,
        "via": None,
        "wa_link": "https://wa.me/?text=" + quote(short),
        "qr_png_b64": qr_png_b64("https://wa.me/?text=" + quote(short)),
    }
    if phone:
        p = normalize_phone(phone)
        if not p:
            out["error"] = "invalid Indian mobile number"
            return out
        out["wa_link_to_phone"] = f"https://wa.me/91{p}?text=" + quote(full_text)
        ok, info = send_twilio(p, full_text)
        out["sent"], out["via"], out["detail"] = ok, ("twilio" if ok else None), info
    return out
