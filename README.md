# Munshi Box — Backend API

## Quick start

```bash
pip install -r requirements.txt
python app.py          # starts on :5000
```

## First run — seed the scheme DB

```bash
curl -X POST http://localhost:5000/api/schemes/seed
# → {"seeded": 16, "total": 16, "skipped": 0}
```

## Full conversation flow

```
1. POST /api/sessions/start              → {session_id, question, audio_b64}
2. POST /api/sessions/<id>/chat          → {reply, done, facts, slip?}
   (repeat until done=true or call /end)
3. GET  /api/sessions/<id>/slip          → HAQ PARCHI slip JSON + print_text
```

## WebSocket (ESP32 audio streaming)

Connect to `ws://HOST:5000/socket.io/`

```
emit("join_session",   {session_id, language})    → "ready"
emit("audio_chunk",    {session_id, chunk: b64})  # stream PCM chunks
emit("end_recording",  {session_id})               → "reply" {text, audio_b64, done, slip?}
```

For the current laptop-mic pipeline (MQTT trigger → laptop records):
```
emit("mqtt_trigger", {session_id, transcript, language}) → "reply"
```

## Why WebSocket over MQTT for audio

| | MQTT | WebSocket |
|--|------|-----------|
| Binary streaming | Awkward | Native |
| Latency | +1-2s (broker hop) | Direct |
| ESP32 library | PubSubClient | ArduinoWebsockets |
| Audio size | Practical limit ~64KB | Unlimited |

MQTT still used for simple control: `munshi/record_start`, `munshi/response` (existing ESP32 code).

## API reference

### Sessions
| Method | Path | Description |
|--------|------|-------------|
| POST | /api/sessions/start | Start session, get opening question |
| POST | /api/sessions/:id/chat | Send text, get next question |
| POST | /api/sessions/:id/end | End session, generate slip |
| GET | /api/sessions/:id/slip | Fetch HAQ PARCHI slip |
| GET | /api/sessions/:id | Full session details |

### Schemes
| Method | Path | Description |
|--------|------|-------------|
| GET | /api/schemes/ | List all schemes |
| POST | /api/schemes/ | Add a scheme |
| PUT | /api/schemes/:id | Update scheme |
| DELETE | /api/schemes/:id | Delete scheme |
| GET | /api/schemes/offline/export | Minimal JSON for SD card |
| POST | /api/schemes/seed | Seed from bundled JSON files |

### Documents
| Method | Path | Description |
|--------|------|-------------|
| POST | /api/documents/:id/check | Upload docs → OCR → mismatch |
| GET | /api/documents/:id/mismatches | Get mismatch results |

### Dashboard (panchayat)
| Method | Path | Description |
|--------|------|-------------|
| GET | /api/dashboard/ | Monthly overview |
| GET | /api/dashboard/blocks | What's blocking people |
| GET | /api/dashboard/languages | Language breakdown |
| POST | /api/dashboard/fee-demand | Report fee demand |

### Follow-up
| Method | Path | Description |
|--------|------|-------------|
| POST | /api/followup/register | Register phone for 15-day reminder |
| GET | /api/followup/due | Reminders due today (for telephony) |
| POST | /api/followup/mark | Mark reminded + outcome |
| DELETE | /api/followup/:id | Opt out / delete phone |

## Scheme input fields Claude extracts

| Field | Type | Example |
|-------|------|---------|
| state | string | "Andhra Pradesh" |
| age | int | 65 |
| gender | "male"\|"female"\|"other" | "female" |
| marital_status | string | "widowed" |
| household_bpl | bool | true |
| has_ration_card | bool | false |
| has_lpg_connection | bool | false |
| annual_income | int (₹/year) | 80000 |
| caste_category | "SC"\|"ST"\|"OBC"\|"general" | "OBC" |
| land_acres | float | 2.5 |
| is_farmer | bool | true |
| disability | bool | false |
| has_school_children | bool | true |
| is_pregnant_or_nursing | bool | false |
| bank_linked_to_aadhaar | bool | true |

## Scheme DB structure

```json
{
  "id": "ignwps",
  "name": "Widow pension (central)",
  "level": "central",
  "state": "all",
  "conditions": [
    {"field": "marital_status", "op": "is",      "value": "widowed"},
    {"field": "age",            "op": "between", "value": [40, 79]},
    {"field": "household_bpl",  "op": "is",      "value": true}
  ],
  "documents": ["aadhaar", "bpl_card", "spouse_death_certificate", "bank_passbook"],
  "apply_at": "district social welfare office",
  "last_verified": "2026-11-01"
}
```

Operators: `is`, `is_not`, `gte`, `lte`, `gt`, `lt`, `in`, `not_in`, `between`

## Privacy
- No voice recordings stored
- Session answers wiped after session ends (only anonymous counts remain)
- Aadhaar number never stored; last 4 digits only if needed
- Phone numbers encrypted; deleted after 90 days or on request
- Dashboard shows counts only; cells < 5 families hidden
