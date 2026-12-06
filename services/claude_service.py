"""
Claude's job: extract structured facts from speech, phrase the next question.
Claude does NOT decide eligibility — the rules engine does that.
"""
import json
import anthropic
from config import ANTHROPIC_KEY

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

# Facts Claude is trying to fill in
FACT_FIELDS = [
    "state", "age", "gender", "marital_status",
    "household_bpl", "has_ration_card", "has_lpg_connection",
    "annual_income", "caste_category", "land_acres", "is_farmer",
    "disability", "disability_pct", "has_school_children",
    "children_classes", "is_pregnant_or_nursing", "first_or_second_child",
    "bank_linked_to_aadhaar", "rural_household", "willing_to_do_manual_work",
]

EXTRACT_PROMPT = """You are a fact extractor for a welfare kiosk.
Given a conversation so far and the user's latest reply, update the known facts.

Return ONLY valid JSON in this exact format:
{
  "facts": {<field>: <value or null>},
  "next_question": "<one short question to ask next, in the user's language>",
  "done": false
}

Fields and their expected types:
- state: string (state name)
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
- Do NOT include guesses. Unknown = omit the field.
- Ask ONE question at a time, in simple language.
- Respond in the same language the user is speaking (Hindi/Telugu/English).
- After 8-10 exchanges or when no new question would change the scheme list, set done=true.
- next_question should be empty string when done=true.
"""


def extract_and_respond(conversation: list, language: str = "en-IN") -> dict:
    """
    conversation: list of {"role": "user"|"assistant", "content": str}
    Returns: {"facts": {}, "next_question": str, "done": bool}
    """
    resp = _client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=400,
        system=EXTRACT_PROMPT,
        messages=conversation,
    )
    text = resp.content[0].text.strip()

    # Strip markdown code blocks if present
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Fallback if Claude gives malformed JSON
        return {"facts": {}, "next_question": "Could you please repeat that?", "done": False}


def explain_results(results: list, language: str = "en-IN") -> str:
    """
    Given scheme results, ask Claude to phrase a simple spoken summary.
    Claude still does NOT decide — it just phrases what the rules engine found.
    """
    if not results:
        return "Based on what you told me, no schemes were found that clearly match. Please visit the office to confirm."

    likely     = [r for r in results if r["result"] == "likely"]
    check_list = [r for r in results if r["result"] == "check_at_office"]

    summary_input = json.dumps({
        "likely": [{"name": r["name"], "apply_at": r["apply_at"]} for r in likely],
        "check_at_office": [{"name": r["name"], "reason": r["reason"]} for r in check_list],
    })

    prompt = f"""You are Munshi, a welfare advisor. The rules engine has determined these scheme results (you did not decide this):
{summary_input}

Explain these results simply in {language} language. Use "may apply" for likely, never promise. Keep it under 4 sentences. Tell the visitor to take the printed slip to the office."""

    resp = _client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=200,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.content[0].text.strip()
