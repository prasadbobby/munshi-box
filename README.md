# Munshi Box — Backend API

## Quick start

```bash
pip install -r requirements.txt
python app.py          # starts on :5000
```

## Web kiosk (no ESP32 needed)

Open **http://localhost:5000** in Chrome or Safari on the same Mac. Allow the microphone and
camera when asked; browsers only allow them on `localhost` or HTTPS, not on a LAN IP.

| Old hardware | Web kiosk |
|---|---|
| S3 TALK button + laptop mic | 🎤 Tap to speak (or type) |
| S3 NEW / END buttons | New family / End & get slip |
| ESP32-CAM scan button | 📷 Scan document (webcam) or upload a photo |
| ESP32-CAM liveness button | 🙂 Liveness (3 webcam frames) |
| Thermal printer | 🖨 Print on the slip window |
| — | 📊 Schemes, 📱 WhatsApp QR, 🔁 Returning, live facts + integrity panel |

The browser converts speech to 16 kHz WAV and sends it to `POST /api/sessions/transcribe`
(multipart `audio`, `language`) → `{text, language}`; replies play the Sarvam TTS audio.
The page is a single file: `web/index.html`.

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
- Session answers are kept so a returning visitor does not have to repeat them; the link to the
  person is only a salted SHA-256 of (Aadhaar last 4 + DOB) — never the Aadhaar number itself
- Aadhaar / account / PAN numbers never stored; last 4 characters only
- No face recognition: liveness only checks "one real person is in front of the camera"
- Phone numbers encrypted; WhatsApp delivery stores only the last 2 digits
- Dashboard shows counts only; cells < 5 families hidden

---

# New features (hackathon build)

All features below are tested end-to-end against the real backend (Claude, Sarvam, MongoDB —
nothing mocked). See [Testing](#testing).

## 1. Scheme matcher with gaps
Every scheme is scored against the visitor's facts. Each result says **why**:
`match_pct`, `missing` (facts we still need to know) and `unmet` (conditions that rule it out,
in plain words). Schemes from other states are hidden once the state is known.
The slip now shows what to confirm at the office and the total monthly pension amount.

```
GET /api/sessions/:id/schemes
→ {likely: [...], check_at_office: [...], not_eligible: [...], monthly_benefit_total}
   each item: {id, name, result, match_pct, missing: ["annual_income"], unmet: ["age must be at least 60"], apply_at, documents}
```

## 2. Returning-visitor recognition
* Scanning an Aadhaar fills **age** (from DOB) and **gender** automatically, so Munshi doesn't ask.
* If the same Aadhaar (last 4 + DOB) visited before, earlier answers are restored and Munshi
  greets them as a returning visitor ("I came last week" → no re-entry).
* Or resume directly without a camera:

```
POST /api/sessions/resume  {"aadhaar_last4": "4821", "dob": "15/06/1984", "language": "te-IN"}
→ {returning: true, session_id, question, prior_facts, last_visit, previous_family_code}
```
Already-known facts are passed to Claude every turn, so it never re-asks them.

## 3. Grievance filing by voice
If the visitor complains during the conversation ("I applied for PM-Kisan 6 months ago but no
money came", "the VRO asked for ₹500"), Claude detects it, a ticket is filed and the
conversation continues. Bribe demands also set the session's fee-demand flag.

```
chat response → "grievance": {"ticket": "GRV-7Q2KX9", "issue_type": "bribe_demand", "scheme": "PM-KISAN", "summary_en": "..."}

POST  /api/grievances/            {"text": "...", "session_id"?, "language"?}   file directly
GET   /api/grievances/?status=open                                              list / filter
GET   /api/grievances/:ticket                                                   track
PATCH /api/grievances/:ticket     {"status": "in_progress|resolved|rejected", "note": "..."}
GET   /api/dashboard/grievances                                                 counts by type × status
```
`issue_type`: payment_not_received, application_pending, application_rejected, bribe_demand, document_problem, other.

## 4. WhatsApp slip delivery
```
POST /api/sessions/:id/whatsapp   {}                      → QR code only
POST /api/sessions/:id/whatsapp   {"phone": "98765 43210"} → also sends via Twilio if configured
→ {sent, via, wa_link, qr_png_b64, wa_link_to_phone?}
```
* **Works with zero setup:** the kiosk shows a QR; the visitor scans it with their phone camera and
  WhatsApp opens with the slip ready to save/forward.
* To send automatically, fill `TWILIO_SID`, `TWILIO_TOKEN` (and `TWILIO_FROM`) in `config.py`.
  Without them, `sent` is `false` and the QR / link still work.

## 5. Integrity / agent-assist flags (anti-corruption)
Each session is checked and marked `clean` or `review` (flagged sessions are **not** rejected,
only sent for officer review):

| Flag | Trigger |
|---|---|
| Prompt manipulation | "ignore previous instructions…" style speech (blocked + counted) |
| Coached answers | the same answer changed 3+ times |
| Spoken vs Aadhaar | spoken gender differs, or spoken age differs by > 2 years |
| Document mismatch | name / DOB differ across Aadhaar, passbook, PAN, ration card |
| Liveness failed | no / several faces, phone screen or printed photo |
| Possible agent | the same Aadhaar used in 3+ sessions within 24 h |
| Bribe reported | visitor reported a fee / bribe demand |

```
GET /api/sessions/:id/integrity   → {status, flags[], checked_at}
GET /api/dashboard/flagged        → sessions needing review (no names)
```
Chat, scan and liveness responses also include `integrity`. The slip carries `integrity_status`.

## 6. Face liveness (ESP32-CAM)
2–4 frames ~0.5 s apart. Claude only **observes** (face count, phone bezel / paper edge / moiré,
whether pose changed); the decision is deterministic: exactly one face in every frame, no spoof
evidence, and movement between frames (pixel motion ≥ `MOTION_MIN` or a visible pose change).
No face recognition or identity matching.

```
POST /api/sessions/:id/liveness   multipart: frames=<jpg> (2-4×)   or  JSON {"frames_b64": [...]}
→ {live, reason, motion_score, face_counts, spoof_signs, pose_or_eyes_changed, integrity}
```
`MOTION_MIN` (services/liveness.py) is a calibration knob — check `motion_score` on real
ESP32-CAM frames of a still person and set it just above that.

## Also fixed
* Aadhaar + PAN (or any two documents) are now compared — before, only Aadhaar + passbook triggered the check.
* `land_acres` kept as a decimal (0.5 acre was becoming 0 and failing crop insurance).
* Prompt-injection reply is in the session's language (was always Telugu).
* Thermal-printer slip text is pure ASCII.

---

# Hardware (in `munshi-desktop/`)

| Sketch | Board (FQBN) | Role |
|---|---|---|
| `munshi_cam/munshi_cam.ino` | AI Thinker ESP32-CAM (`esp32:esp32:esp32cam`) | document scan + liveness |
| `munshi_s3/munshi_s3.ino` | ESP32S3 Dev Module (`esp32:esp32:esp32s3`) | talk / end / new buttons, status LED, thermal printer |

Both compile with zero warnings on esp32 core 3.3.12 + PubSubClient 2.8 + ArduinoJson 7.4.
(Older `munshi_box/munshi_box.ino` and `esp32_munshi_mqtt.ino` are superseded: the old CAM sketch
used GPIO 0 — the camera clock — as a button and built its JSON body in a 64-byte buffer.)

**ESP32-CAM** — buttons to GND: GPIO 13 = scan (long-press 1 s cycles aadhaar → bank_passbook →
pan_card → ration_card), GPIO 14 = liveness. Flash LED lights during document capture. Uploads raw JPEG
as multipart (no base64). Set `API_BASE` to the laptop's LAN IP (the `Running on http://<ip>:5000` line).

**ESP32-S3** — BOOT = talk, GPIO 4 = end + print slip, GPIO 5 = new family. On-board RGB LED:
blue listening, yellow thinking, green ready, red error; white/purple flash for document OK / mismatch.
Optional 58 mm TTL thermal printer: printer RX ← GPIO 17, 9600 baud.

**MQTT topics** (broker `mqtt.quadbrik.com`)

| Topic | From → To | Payload |
|---|---|---|
| `munshi/record_start` | S3 → bridge | record 4 s and reply |
| `munshi/new` / `munshi/end` | S3 → bridge | new session / end + slip |
| `munshi/session_id` (retained) | bridge → CAM | active session id |
| `munshi/response` | bridge → S3 | Munshi's reply text |
| `munshi/status` | bridge → S3 | listening / thinking / ready / error |
| `munshi/slip` | bridge → S3 | ASCII slip for the printer |
| `munshi/doc_result` | CAM → S3 | `DOC … OK`, `MISMATCH …`, `LIVE OK`, `NOT LIVE …`, `ERR …` |

Run the bridge on the laptop: `python munshi_laptop_mqtt.py` (env: `API` default
`http://localhost:5000`, `LANG_CODE` default `te-IN`, `MUNSHI_MUTE=1` to silence laptop speech;
`pip install pyttsx3` for laptop speech — the bridge runs without it).

---

# Desktop app (`munshi-desktop/munshi_desktop.py`)
Right panel → **⭐ Features**: 📊 Schemes, 🙂 Liveness (pick 2-4 frames), 📱 WhatsApp (QR window),
🛡 Integrity, 🔁 Returning (Aadhaar last 4 + DOB). Grievance tickets, blocked manipulation attempts,
returning-visitor restores and review flags appear automatically in the chat / warnings pane.

---

# Testing
Test data lives in `munshi-desktop/test_data/` — all **fake**:
* `face_1.jpg`, `face_2.jpg`: AI-generated faces (thispersondoesnotexist.com, StyleGAN2 — not real people)
* `make_test_data.py` builds SPECIMEN-watermarked Aadhaar / passbook / PAN / ration card images and
  liveness frame sets (`live_*`, `static_photo_*`, `phone_spoof_*`, `two_faces_*`, `no_face_*`)

```bash
python app.py                                  # backend
cd ../munshi-desktop/test_data
python make_test_data.py                       # (re)generate images
python test_all_features.py                    # 69 API checks, every feature
python test_gui.py                             # 17 checks driving the real Tk app
MUNSHI_MUTE=1 python ../munshi_laptop_mqtt.py & python test_bridge.py   # 6 MQTT checks
arduino-cli compile --fqbn esp32:esp32:esp32cam ../munshi_cam
arduino-cli compile --fqbn esp32:esp32:esp32s3  ../munshi_s3
```
Not covered by automated tests: speaking into the real microphone, flashing the boards, and the
Twilio send (needs your Twilio account).
