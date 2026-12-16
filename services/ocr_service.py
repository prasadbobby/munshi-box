"""
Document OCR via Claude Vision + name mismatch detection.
Supports: Aadhaar, bank passbook, ration card.
Aadhaar number never stored; only last 4 digits returned.
"""
import re
import base64
import json
import anthropic
from config import ANTHROPIC_KEY

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

DOC_PROMPTS = {
    "aadhaar": """Extract from this document image (Aadhaar card or any ID):
- name: Full name exactly as printed (English or transliterated)
- dob: Date of birth in DD/MM/YYYY format (or null)
- aadhaar_last4: Last 4 digits of any 12-digit ID number visible (or null)
- gender: male/female/other (or null)

Return ONLY valid JSON: {"name": "...", "dob": "...", "aadhaar_last4": "...", "gender": "..."}
If a field is not visible, use null.""",

    "bank_passbook": """Extract from this document image (bank passbook, PAN card, or any ID):
- name: Account holder's / person's name exactly as printed
- dob: Date of birth in DD/MM/YYYY format if visible (or null)
- bank_name: Bank name if this is a passbook (or null)
- account_last4: Last 4 digits of account number if visible (or null)
- ifsc: IFSC code if visible (or null)

Return ONLY valid JSON: {"name": "...", "dob": "...", "bank_name": "...", "account_last4": "...", "ifsc": "..."}
If a field is not visible, use null.""",

    "ration_card": """Extract from this document image (ration card or any ID):
- name: Head of family / person's name exactly as printed
- dob: Date of birth in DD/MM/YYYY format if visible (or null)
- card_number_last4: Last 4 digits of card number if visible (or null)
- state: State name if visible (or null)
- category: BPL/APL/AAY/PHH or null

Return ONLY valid JSON: {"name": "...", "dob": "...", "card_number_last4": "...", "state": "...", "category": "..."}
If a field is not visible, use null.""",

    "pan_card": """Extract from this document image (PAN card or any ID):
- name: Name exactly as printed
- dob: Date of birth in DD/MM/YYYY format (or null)
- pan_last4: Last 4 characters of the 10-character PAN number if visible (or null)

Return ONLY valid JSON: {"name": "...", "dob": "...", "pan_last4": "..."}
If a field is not visible, use null.""",
}

DEFAULT_PROMPT = """Extract the person's full name and any visible ID number (last 4 digits only) from this document.
Return ONLY valid JSON: {"name": "...", "id_last4": "..."}"""


_MAX_PX = 7900  # Claude Vision hard limit is 8000; stay under


def _resize_if_needed(image_bytes: bytes) -> tuple[bytes, str]:
    """Resize image so neither dimension exceeds _MAX_PX. Returns (bytes, media_type)."""
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(image_bytes))
        w, h = img.size
        if max(w, h) > _MAX_PX:
            scale = _MAX_PX / max(w, h)
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return buf.getvalue(), "image/jpeg"
    except ImportError:
        # Pillow not installed — just pass through and let Claude reject if too large
        pass

    # Detect media type from magic bytes
    if image_bytes[:3] == b"\xff\xd8\xff":
        return image_bytes, "image/jpeg"
    elif image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return image_bytes, "image/png"
    return image_bytes, "image/jpeg"


def extract_fields_vision(image_bytes: bytes, doc_type: str = "aadhaar") -> dict:
    """Use Claude Vision to extract structured fields from a document image."""
    image_bytes, media_type = _resize_if_needed(image_bytes)
    b64 = base64.standard_b64encode(image_bytes).decode()

    prompt = DOC_PROMPTS.get(doc_type, DEFAULT_PROMPT)

    resp = _client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=256,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
                {"type": "text",  "text": prompt},
            ],
        }],
    )

    text = resp.content[0].text.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]

    try:
        fields = json.loads(text)
        # Safety: strip any accidentally returned full numbers
        for key in ("aadhaar_last4", "account_last4", "card_number_last4", "id_last4"):
            if key in fields and fields[key] and len(str(fields[key])) > 4:
                fields[key] = str(fields[key])[-4:]
        return {k: v for k, v in fields.items() if v is not None}
    except json.JSONDecodeError:
        # Best-effort: try to find a name in the raw text
        m = re.search(r'"name"\s*:\s*"([^"]+)"', text)
        return {"name": m.group(1)} if m else {}


# ── Name normalization ────────────────────────────────────────────────────────

HONORIFICS = re.compile(
    r"\b(shri|smt|mr|mrs|ms|dr|kumari|kumar|late|sh|km)\b\.?",
    re.IGNORECASE,
)

def normalize_name(name: str) -> str:
    name = name.strip().lower()
    name = HONORIFICS.sub("", name)
    name = re.sub(r"[.\-]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name


def compare_names(name_a: str, name_b: str) -> dict:
    na, nb = normalize_name(name_a), normalize_name(name_b)
    if na == nb:
        return {"match": True, "score": 100, "issue": None}

    # Word-level Jaccard (no extra deps)
    sa, sb = set(na.split()), set(nb.split())
    union = sa | sb
    score = int(100 * len(sa & sb) / len(union)) if union else 0

    if score >= 85:
        return {"match": True, "score": score, "issue": None}
    elif score >= 65:
        return {"match": False, "score": score,
                "issue": f"Spelling differs: '{name_a}' vs '{name_b}' — may still be same person."}
    else:
        return {"match": False, "score": score,
                "issue": f"Names differ: '{name_a}' vs '{name_b}' — verify at office."}


# ── Main check function ───────────────────────────────────────────────────────

def check_documents(doc_images: dict) -> list:
    """
    doc_images: {"aadhaar": <bytes>, "bank_passbook": <bytes>, ...}
    Returns list of mismatch dicts (empty = all clear).
    """
    extracted = {}
    for doc_type, img_bytes in doc_images.items():
        try:
            fields = extract_fields_vision(img_bytes, doc_type)
            extracted[doc_type] = fields
            print(f"[OCR] {doc_type}: {fields}")
        except Exception as e:
            print(f"[OCR] {doc_type} failed: {e}")

    mismatches = []
    doc_types = list(extracted.keys())

    for i in range(len(doc_types)):
        for j in range(i + 1, len(doc_types)):
            d1, d2 = doc_types[i], doc_types[j]
            f1, f2 = extracted[d1], extracted[d2]

            if "name" in f1 and "name" in f2:
                result = compare_names(f1["name"], f2["name"])
                if not result["match"]:
                    mismatches.append({
                        "doc1": d1, "doc2": d2, "field": "Name",
                        "value1": f1["name"], "value2": f2["name"],
                        "issue": result["issue"], "score": result["score"],
                    })

            if "dob" in f1 and "dob" in f2 and f1["dob"] != f2["dob"]:
                mismatches.append({
                    "doc1": d1, "doc2": d2, "field": "Date of birth",
                    "value1": f1["dob"], "value2": f2["dob"],
                    "issue": f"DOB differs: {f1['dob']} vs {f2['dob']}.",
                    "score": 0,
                })

    return mismatches
