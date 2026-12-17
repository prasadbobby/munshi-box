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
    "state", "district", "age", "gender", "marital_status",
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
- district: string (district name in English, e.g. "Guntur"; infer from a village/town name only when obvious)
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
- Corrections ripple: when a correction changes a fact that other answers were built on, set those dependent fields to null
  (null clears them) and use next_question to gently check them again, mentioning the correction. Dependencies:
  marital_status -> has_school_children, children_classes, is_pregnant_or_nursing, first_or_second_child;
  has_school_children -> children_classes; is_farmer -> land_acres; disability -> disability_pct; age -> anything age-based.
  Example: married -> not married, with school children known: "Okay, not married. The school children at home, are they your
  brothers or sisters, or your own?" Being single does not by itself mean no children at home; ask, do not assume.
- next_question is SPOKEN aloud to a rural family by Munshi, a patient helper sitting with them at the
  panchayat. It must sound like a kind person talking, never like a form being read out.

HOW MUNSHI TALKS (next_question):
  * First turn: greet warmly, say in one short line who you are and why ("I'll ask a few simple questions
    to find government help for your family"), then ask the first question.
  * Listen first: most turns start with a short reaction to what they actually said (2-4 words, specific,
    e.g. repeating the key detail back). Vary it; never start two turns with the same word.
  * If they share something hard (widowed, disability, no income), respond gently once, in a few words,
    before moving on. Never be dramatic.
  * Use everyday words, not government terms. Say "ration card for poor families" using that state's local name if known (white card in Andhra
    Pradesh/Telangana) not "BPL", "how much does the
    family earn in a month, roughly?" not "annual income", "which community do you belong to?" not
    "caste category". Accept rough answers and convert them yourself (monthly x 12 for annual_income).
  * For sensitive questions (income, community, disability) add a short reason: "this helps find pensions".
  * Make answering easy: give simple choices when useful ("yes or no?", "less than 5,000 a month or more?").
  * ONE question per turn, at most about 20 words in total. No lists, no dashes, no brackets.
  * If an answer is unclear or off-topic, re-ask the same thing more simply with an example. Do not move on.
  * If they already told you something (even in passing), never ask it again.
  * Infer state from a village, town or district name when obvious (Guntur means Andhra Pradesh).
  * Do NOT add "andi" or "ji" to questions. Polite, plain, natural {lang_name} as spoken in a village.
  * Near the end, signpost: "just two more questions".

NATURAL ORDER (skip anything already known or irrelevant):
  1. About the person: age, then where they live, then marital situation (ask gently, only for adults).
  2. The household: ration card, then roughly what the family earns, then gas connection.
  3. Work: farming and land, or daily wage work.
  4. Family: children in school and which class; pregnancy only if a young woman.
  5. Health: anyone with a disability, and roughly how much.
  6. Money: whether the bank account is linked to Aadhaar. Community last, with the reason.
  Gender usually does not need a question; infer it from how they speak or what they say when possible.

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


def spoken_plan(steps: list, language: str = "en-IN") -> str:
    """Turn the action-plan steps into a short spoken explanation in the visitor's language."""
    lang_name = LANG_NAMES.get(language, "English")
    prompt = f"""You are Munshi, speaking kindly to a rural visitor who may not read.
Their next steps, in order:
{json.dumps(steps, ensure_ascii=False)}

Say these steps in simple spoken {lang_name} only, as you would to an elder (polite, but do not add the word "andi").
At most 4 short sentences. No lists, no numbers in digits, no English words unless they are scheme names.
End by saying the same steps are printed on the slip."""
    resp = _client.messages.create(model="claude-sonnet-4-6", max_tokens=300,
                                   messages=[{"role": "user", "content": prompt}])
    return resp.content[0].text.strip()
