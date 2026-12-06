"""
Document OCR + name mismatch detection.
Photo → OCR → normalize name → fuzzy match across documents.
Aadhaar number never stored; only last 4 digits shown if needed.
"""
import re
import base64
import requests
from io import BytesIO
from config import SARVAM_KEY

try:
    from PIL import Image
    import pytesseract
    TESSERACT_OK = True
except ImportError:
    TESSERACT_OK = False

try:
    from rapidfuzz import fuzz
    FUZZ_OK = True
except ImportError:
    FUZZ_OK = False


# ── OCR ───────────────────────────────────────────────────────────────────────

def _ocr_tesseract(image_bytes: bytes) -> str:
    img = Image.open(BytesIO(image_bytes))
    return pytesseract.image_to_string(img, lang="eng+hin+tel")


def ocr_image(image_bytes: bytes) -> str:
    """Extract text from document image. Returns raw OCR string."""
    if TESSERACT_OK:
        return _ocr_tesseract(image_bytes)
    raise RuntimeError("No OCR backend available. Install pytesseract+Pillow.")


# ── Name normalization ────────────────────────────────────────────────────────

HONORIFICS = re.compile(
    r"\b(shri|smt|mr|mrs|ms|dr|kumari|kumar|late|sh|km)\b\.?",
    re.IGNORECASE
)
INITIALS = re.compile(r"\b([A-Z])\.\s*")


def normalize_name(name: str) -> str:
    name = name.strip().lower()
    name = HONORIFICS.sub("", name)
    # Expand single initials: "K. Devi" → "k devi" (can't expand, just strip dot)
    name = INITIALS.sub(r"\1 ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name


# ── Field extraction from OCR text ───────────────────────────────────────────

def extract_fields(ocr_text: str) -> dict:
    """Best-effort extraction of name and DOB from raw OCR."""
    fields = {}

    # DOB patterns: DD/MM/YYYY, DD-MM-YYYY, DD Month YYYY
    dob_match = re.search(
        r"\b(\d{2}[/\-]\d{2}[/\-]\d{4})\b", ocr_text
    )
    if dob_match:
        fields["dob"] = dob_match.group(1)

    # Name heuristic: line after "Name:" or "नाम:" or "పేరు:"
    name_match = re.search(
        r"(?:Name|नाम|పేరు)\s*[:\-]\s*(.+)", ocr_text, re.IGNORECASE
    )
    if name_match:
        fields["name"] = name_match.group(1).strip()

    # Aadhaar: 12-digit number — extract but only return last 4
    aadhaar_match = re.search(r"\b(\d{4})\s*(\d{4})\s*(\d{4})\b", ocr_text)
    if aadhaar_match:
        fields["aadhaar_last4"] = aadhaar_match.group(3)
        # ponytail: never store full Aadhaar number

    return fields


# ── Fuzzy matching ────────────────────────────────────────────────────────────

def compare_names(name_a: str, name_b: str) -> dict:
    """
    Returns {
      "match": bool,
      "score": int (0-100),
      "issue": str or None
    }
    """
    na = normalize_name(name_a)
    nb = normalize_name(name_b)

    if na == nb:
        return {"match": True, "score": 100, "issue": None}

    if FUZZ_OK:
        score = fuzz.token_sort_ratio(na, nb)
    else:
        # Fallback: Jaccard on words
        set_a = set(na.split())
        set_b = set(nb.split())
        union = set_a | set_b
        score = int(100 * len(set_a & set_b) / len(union)) if union else 0

    if score >= 90:
        return {"match": True, "score": score, "issue": None}
    elif score >= 70:
        return {
            "match": False,
            "score": score,
            "issue": f"Spelling differs: '{name_a}' vs '{name_b}' — likely same person but strict systems may reject.",
        }
    else:
        return {
            "match": False,
            "score": score,
            "issue": f"Names differ significantly: '{name_a}' vs '{name_b}' — may be different people or initials.",
        }


def check_documents(doc_images: dict) -> list:
    """
    doc_images: {"aadhaar": <bytes>, "ration_card": <bytes>, ...}
    Returns list of mismatch dicts.
    """
    extracted = {}
    for doc_type, img_bytes in doc_images.items():
        try:
            text   = ocr_image(img_bytes)
            fields = extract_fields(text)
            extracted[doc_type] = fields
        except Exception as e:
            print(f"[OCR] {doc_type} failed: {e}")

    mismatches = []
    doc_types = list(extracted.keys())

    for i in range(len(doc_types)):
        for j in range(i + 1, len(doc_types)):
            d1, d2 = doc_types[i], doc_types[j]
            f1, f2 = extracted[d1], extracted[d2]

            # Check name
            if "name" in f1 and "name" in f2:
                result = compare_names(f1["name"], f2["name"])
                if not result["match"]:
                    mismatches.append({
                        "doc1":  d1,
                        "doc2":  d2,
                        "field": "Name",
                        "value1": f1["name"],
                        "value2": f2["name"],
                        "issue": result["issue"],
                        "score": result["score"],
                    })

            # Check DOB (must match exactly)
            if "dob" in f1 and "dob" in f2:
                if f1["dob"] != f2["dob"]:
                    mismatches.append({
                        "doc1":  d1,
                        "doc2":  d2,
                        "field": "Date of birth",
                        "value1": f1["dob"],
                        "value2": f2["dob"],
                        "issue": f"Date of birth differs: {f1['dob']} vs {f2['dob']}.",
                        "score": 0,
                    })

    return mismatches
