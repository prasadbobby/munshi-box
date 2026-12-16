"""
Claude's job: extract structured facts from speech, phrase the next question.
Claude does NOT decide eligibility — the rules engine does that.
"""
import json
import anthropic
from config import ANTHROPIC_KEY

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

LANG_NAMES = {
    "en-IN": "English",
    "hi-IN": "Hindi",
    "te-IN": "Telugu",
    "ta-IN": "Tamil",
    "kn-IN": "Kannada",
    "mr-IN": "Marathi",
    "en":    "English",
    "hi":    "Hindi",
    "te":    "Telugu",
}

FACT_FIELDS = [
    "state", "age", "gender", "marital_status",
    "household_bpl", "has_ration_card", "has_lpg_connection",
    "annual_income", "caste_category", "land_acres", "is_farmer",
    "disability", "disability_pct", "has_school_children",
    "children_classes", "is_pregnant_or_nursing", "first_or_second_child",
    "bank_linked_to_aadhaar", "rural_household", "willing_to_do_manual_work",
]

_EXTRACT_BASE = """You are a fact extractor for a welfare kiosk.
Given the conversation and the user's latest reply, update the known facts.

IMPORTANT: You MUST respond in {lang_name} language only. Every word of next_question must be in {lang_name}.

Return ONLY valid JSON in this exact format:
{{
  "facts": {{<field>: <value or null>}},
  "next_question": "<one short question in {lang_name}>",
  "done": false
}}

Fields and their expected types:
- state: string (Indian state name)
- age: integer
- gender: "male" | "female" | "other"
- marital_status: "single" | "married" | "widowed" | "divorced"
- household_bpl: boolean
- has_ration_card: boolean
- has_lpg_connection: boolean
- annual_income: integer (rupees/year)
- caste_category: "SC" | "ST" | "OBC" | "general"
- land_acres: float
- is_farmer: boolean
- disability: boolean
- disability_pct: integer (0-100)
- has_school_children: boolean
- children_classes: list of integers (class numbers)
- is_pregnant_or_nursing: boolean
- first_or_second_child: boolean
- bank_linked_to_aadhaar: boolean
- rural_household: boolean
- willing_to_do_manual_work: boolean

Rules:
- Include ONLY fields you can confidently extract from what was said.
- If the user CORRECTS a previous answer (says they made a mistake, or gives a new value for a field already mentioned), extract the NEW corrected value — even if that field appeared in an earlier turn.
- Do NOT guess. Unknown = omit the field.
- next_question must be a natural, warm response in {lang_name}:
    1. Briefly acknowledge what the user just said (e.g. "ooh male ah, sare andi" / "24 ah, accha" / "BPL household ah, okay andi") — 3-6 words max.
    2. Then naturally ask the next question ("ipudu me vayasu entha andi?" / "ration card undi antara?").
  Combine both into ONE sentence, like a helpful village worker talking, NOT a form questioner.
- Keep each turn to ONE question only.
- GRIEVANCE: if the user is COMPLAINING about a scheme (applied but no money came, application stuck/rejected,
  someone asked for a bribe/fee, office problems), add "grievance": "<one short English summary>" to the JSON
  and make next_question briefly say the complaint is registered, then continue with the next question.
  Omit "grievance" otherwise.
- After 8-10 exchanges or when no new question would change scheme results, set done=true.
- next_question must be empty string when done=true.

LOGICAL CONSISTENCY — if the user says something that contradicts an already-known fact, IGNORE the contradiction silently. Never update a fact to an impossible value:
- gender=male → ignore any claim of is_pregnant_or_nursing=true or first_or_second_child (pregnancy context).
- age < 15 → ignore marital_status=married/widowed/divorced.
- age < 10 → ignore is_farmer=true, annual_income claims.
- disability_pct must be 0-100; if user says a number outside this range, clamp or ignore.
- If a user seems to be testing or joking (e.g. male says "I'm pregnant"), do NOT ask a follow-up about it. Continue with the next relevant question as if they said nothing about it.

AGE-AWARE QUESTION SKIPPING — apply these rules strictly based on age already extracted:
- age < 18: SKIP marital_status, is_farmer, land_acres, annual_income, willing_to_do_manual_work.
  Instead ask: has_school_children (are they in school?), disability, caste_category, household_bpl.
- age < 25: skip is_pregnant_or_nursing unless gender=female confirmed.
- age > 60: prioritise disability, bank_linked_to_aadhaar (senior citizen schemes). Skip farming/land if not already a farmer.
- gender = male: SKIP is_pregnant_or_nursing, first_or_second_child.
- gender = female AND age < 18: SKIP marital_status entirely.
- If a field is irrelevant given the context, skip it silently — do NOT ask it, do NOT explain why.

CRITICAL: Your ENTIRE response must be valid JSON — nothing before or after the {{...}} block.
Never write plain text, greetings, or explanations outside the JSON.
"""


def _parse_json(text: str) -> dict:
    """Extract JSON from Claude's response robustly."""
    import re
    text = re.sub(r"^```(?:json)?\s*", "", text.strip())
    text = re.sub(r"\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Find the first { ... } block in case Claude added prose around it
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            pass
    return {}


def extract_and_respond(conversation: list, language: str = "en-IN", known_facts: dict | None = None) -> dict:
    lang_name = LANG_NAMES.get(language, "English")
    system    = _EXTRACT_BASE.format(lang_name=lang_name)
    if known_facts:
        system += ("\nALREADY KNOWN FACTS (from earlier answers, scanned documents or a previous visit) — "
                   "do NOT ask these again; use them for the age/gender skipping rules:\n"
                   + json.dumps(known_facts, ensure_ascii=False))

    # Inject JSON reminder at the end of the last user turn so it's the
    # most recent instruction Claude sees before responding
    msgs = list(conversation)
    if msgs and msgs[-1]["role"] == "user":
        msgs[-1] = {
            "role": "user",
            "content": msgs[-1]["content"] + "\n\n[IMPORTANT: reply with valid JSON only, starting with { ]",
        }

    resp = _client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=800,
        system=system,
        messages=msgs,
    )
    text = resp.content[0].text.strip()
    print(f"[Claude raw] {text[:500]!r}", flush=True)
    data = _parse_json(text)
    print(f"[Claude parsed] {data}", flush=True)

    if data and "next_question" in data:
        return data

    # Fallback only when JSON is completely unparseable
    fallback = {
        "en-IN": "Could you please repeat that?",
        "hi-IN": "क्या आप दोबारा बता सकते हैं?",
        "te-IN": "క్షమించండి, మళ్ళీ చెప్పగలరా?",
        "ta-IN": "மீண்டும் சொல்ல முடியுமா?",
        "kn-IN": "ದಯವಿಟ್ಟು ಮತ್ತೆ ಹೇಳಿ?",
        "mr-IN": "कृपया पुन्हा सांगा?",
    }
    return {
        "facts": data.get("facts", {}),
        "next_question": fallback.get(language, "Could you please repeat that?"),
        "done": False,
    }


def explain_results(results: list, language: str = "en-IN") -> str:
    if not results:
        msgs = {
            "hi-IN": "आपकी जानकारी के आधार पर कोई योजना नहीं मिली। कार्यालय में जाकर पुष्टि करें।",
            "te-IN": "మీ సమాచారం ఆధారంగా ఏ పథకాలు కనుగొనబడలేదు. కార్యాలయంలో నిర్ధారించుకోండి.",
        }
        return msgs.get(language,
            "No schemes found with current information. Please visit the office to confirm.")

    lang_name  = LANG_NAMES.get(language, "English")
    likely     = [r for r in results if r["result"] == "likely"]
    check_list = [r for r in results if r["result"] == "check_at_office"]

    summary = json.dumps({
        "likely":        [{"name": r["name"], "apply_at": r["apply_at"]} for r in likely],
        "check_at_office": [{"name": r["name"], "reason": r["reason"]} for r in check_list],
    })

    prompt = f"""You are Munshi, a welfare advisor. The rules engine determined these results:
{summary}

Explain in {lang_name} language only. Use "may apply" for likely, never promise.
Keep it under 4 sentences. Tell the visitor to take the printed slip to the office."""

    resp = _client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=200,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.content[0].text.strip()
