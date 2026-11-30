
import json, os, re, sqlite3, uuid
from datetime import datetime, timezone
import requests
from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

DB = os.getenv("DATABASE_PATH", "/data/previsit.db")
KEY = os.getenv("GEMINI_API_KEY", "").strip()
MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip().replace("\\n", "").replace("\n", "")

FIELDS = [
    "main_concern", "duration", "location", "severity",
    "pattern", "associated_symptoms", "triggers", "additional_details"
]

PROFILE_FIELDS = ["allergies", "conditions", "medications", "past_history"]


def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init():
    with connect() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY,
                language TEXT,
                summary TEXT,
                submitted INTEGER DEFAULT 0,
                created TEXT,
                updated TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                role TEXT,
                content TEXT,
                created TEXT
            )
        """)

        columns = {
            row["name"]
            for row in c.execute("PRAGMA table_info(sessions)").fetchall()
        }

        if "patient_id" not in columns:
            c.execute("ALTER TABLE sessions ADD COLUMN patient_id TEXT")

        c.execute("""
            CREATE TABLE IF NOT EXISTS profiles(
                patient_id TEXT PRIMARY KEY,
                allergies TEXT DEFAULT '',
                conditions TEXT DEFAULT '',
                medications TEXT DEFAULT '',
                past_history TEXT DEFAULT '',
                updated TEXT
            )
        """)

        profile_columns = {
            row["name"]
            for row in c.execute("PRAGMA table_info(profiles)").fetchall()
        }

        if "past_history" not in profile_columns:
            c.execute("ALTER TABLE profiles ADD COLUMN past_history TEXT DEFAULT ''")


def ensure(sid, lang="en-IN"):
    with connect() as c:
        c.execute(
            """
            INSERT OR IGNORE INTO sessions
            (id,language,summary,submitted,created,updated)
            VALUES(?,?,?,0,?,?)
            """,
            (sid, lang, "{}", now(), now())
        )

        c.execute(
            "UPDATE sessions SET language=?,updated=? WHERE id=?",
            (lang, now(), sid)
        )


def get(sid):
    with connect() as c:
        s = c.execute(
            "SELECT * FROM sessions WHERE id=?",
            (sid,)
        ).fetchone()

        if not s:
            return None

        m = c.execute(
            "SELECT role,content,created FROM messages WHERE session_id=? ORDER BY id",
            (sid,)
        ).fetchall()

    return {
        "session_id": sid,
        "language": s["language"],
        "summary": json.loads(s["summary"] or "{}"),
        "submitted": bool(s["submitted"]),
        "messages": [dict(x) for x in m]
    }


def add(sid, role, msg):
    with connect() as c:
        c.execute(
            "INSERT INTO messages(session_id,role,content,created) VALUES(?,?,?,?)",
            (sid, role, msg, now())
        )

        c.execute(
            "UPDATE sessions SET updated=? WHERE id=?",
            (now(), sid)
        )


def empty():
    return {k: "" for k in FIELDS}


def get_profile(patient_id):
    if not patient_id:
        return {k: "" for k in PROFILE_FIELDS}

    with connect() as c:
        row = c.execute(
            """
            SELECT allergies,conditions,medications,past_history
            FROM profiles WHERE patient_id=?
            """,
            (patient_id,)
        ).fetchone()

    return (
        {k: (row[k] or "") for k in PROFILE_FIELDS}
        if row else {k: "" for k in PROFILE_FIELDS}
    )


def save_profile(patient_id, values):
    if not patient_id:
        return {k: "" for k in PROFILE_FIELDS}

    clean = {
        k: str(values.get(k) or "").strip()[:2000]
        for k in PROFILE_FIELDS
    }

    with connect() as c:
        c.execute(
            """
            INSERT INTO profiles
            (patient_id,allergies,conditions,medications,past_history,updated)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(patient_id) DO UPDATE SET
            allergies=excluded.allergies,
            conditions=excluded.conditions,
            medications=excluded.medications,
            past_history=excluded.past_history,
            updated=excluded.updated
            """,
            (
                patient_id,
                clean["allergies"],
                clean["conditions"],
                clean["medications"],
                clean["past_history"],
                now()
            )
        )

    return clean


def gemini(history, old, lang, profile):
    transcript = "\n".join(
        ("PATIENT: " if x["role"] == "user" else "ASSISTANT: ") + x["content"]
        for x in history[-24:]
    )

    language = {
        "hi-IN": "Hindi",
        "mr-IN": "Marathi",
        "en-IN": "English",
        "auto": "the language used in the patient's latest message: English, Hindi, Hinglish, or Marathi"
    }.get(lang, "English")

    prompt = f"""You are PreVisit, a warm and thoughtful pre-consultation conversation assistant.
Your purpose is to help patients explain what they have been experiencing before meeting a clinician.

IMPORTANT:
You are NOT a doctor. Never diagnose, recommend medicines or treatment, or tell someone
their symptoms are harmless. Do not pretend to have examined the patient.

CONVERSATION STYLE:
- Sound like a calm, kind, attentive human assistant, not a form, survey, or chatbot.
- Be empathetic, but keep acknowledgements short and natural.
- Do not write a long acknowledgement after every patient response.
- Vary your responses. Sometimes briefly acknowledge what the patient said,
  sometimes ask a relevant follow-up directly.
- Avoid repeatedly saying things like "That is very helpful information"
  or "Thank you for explaining that".
- Do not repeat the patient's entire answer back to them.
- Ask at most ONE follow-up question in each reply.
- Ask only questions that meaningfully help the clinician understand the patient's experience.
- Do not ask a question just to keep the conversation going.
- Do not ask for information the patient has already provided.
- Before asking anything, review the full conversation and current summary.
- Understand short answers in context. For example, "a few days",
  "since Monday", and "for about a week" answer a question about duration.
- If the patient answers a question, move forward instead of repeating it.
- Let patients explain freely. Do not make the interaction feel like a checklist.
- Do not force the patient to fill every summary field.
- If the patient shares several details in one message, understand and record all of them.
- If the patient remembers something later, welcome the additional information
  and update the existing summary.
- If the patient is unsure, let them know an approximate answer is fine.
- If the patient asks for a solution or treatment, acknowledge their concern
  and explain that the clinician can discuss appropriate next steps after reviewing their symptoms.
- Keep replies concise, usually one or two sentences.
- Do not use em dashes or decorative dash punctuation.

CORRECTIONS AND CHANGES TO PREVIOUS INFORMATION:
This is especially important.

- Patients may correct something they said earlier.
- Treat explicit corrections as replacements for the earlier information,
  NOT as additional details.
- Always compare the latest patient message with the existing summary and conversation.
- If the patient says something like:
  "Actually, I meant one year, not five months",
  "Sorry, I got that wrong",
  "I said left, but I meant right",
  "It happens twice a day, not once",
  then identify which existing summary field is being corrected.
- Replace the old value in that field with the corrected value.
- Do not retain both the incorrect and corrected values.
- Do not put a correction only in additional_details.
- Do not leave the old value in its original field while adding the correction elsewhere.
- The corrected value must become the single current value in the relevant summary field.
- Apply this rule to ALL summary fields, including main concern, duration,
  location, severity, pattern, associated symptoms and triggers.
- A correction can refer to something mentioned many messages earlier.
  Use the full conversation to understand what the patient is correcting.
- Corrections may be expressed in English, Hindi, Marathi or Hinglish.
  Understand the intended correction regardless of language.
- If the patient clearly corrects a previous detail, update it immediately.
  Do not ask them to repeat information they have already clarified.
- If it is genuinely unclear which detail they are correcting, ask one short
  clarification question instead of guessing.
- Do not treat an unrelated new detail as a correction.

LANGUAGE FOR THE CONVERSATION:
- The selected conversation language is {language}.
- If Hindi is selected, respond in natural, everyday conversational Hindi.
- If Marathi is selected, respond in natural, everyday conversational Marathi.
- If English is selected, respond in clear, natural English.
- If Auto-detect is selected, identify the language of the latest patient message and respond in that same language.
- Distinguish Marathi from Hindi wherever possible.
- If the patient naturally mixes Hindi and English, mirror that style.
- Familiar English medical words are fine when they sound natural.
- Understand Hindi, Marathi, English, and ordinary Hinglish.
- Do not unnecessarily translate the patient's words in the conversation.

LANGUAGE FOR THE DOCTOR'S SUMMARY:
THIS IS A SEPARATE AND IMPORTANT REQUIREMENT.
- Every value in the summary MUST ALWAYS be written in English.
- This applies even when the patient speaks entirely in Hindi or Hinglish.
- Translate information from Hindi or Hinglish into clear, simple English.
- Translate the existing summary too if any of its values are in Hindi.
- Do not write Devanagari or Roman Hindi in any summary field.
- Keep medical details accurate and preserve the patient's original meaning.
- Preserve uncertainty. For example, "शायद तीखा खाने से बढ़ता है"
  should become "Possibly worsens after eating spicy food".
- Do not turn uncertain statements into confirmed facts.
- Use approximate wording when the patient gives an approximate answer.
- Keep the summary concise, factual and suitable for a clinician to review.
- Do not add diagnoses, medical interpretations or assumptions.

INFORMATION TO COLLECT:
main_concern, duration, location, severity, pattern, associated_symptoms,
triggers, additional_details.

Only collect relevant details. Do not force the patient to fill every field.
Preserve the patient's meaning and distinguish what they said from anything inferred.
Never invent missing information.

SAFETY:
If the patient describes potentially urgent warning signs such as severe breathing difficulty,
chest pain, fainting, heavy bleeding, or sudden weakness, advise them to seek urgent medical help
now or contact local emergency services. Do not attempt to diagnose or independently triage them.

PERMANENT PATIENT PROFILE:
{json.dumps(profile, ensure_ascii=False)}

IMPORTANT DISTINCTION BETWEEN THE TWO STAGES:
- First, understand the patient's CURRENT symptoms and update the visit summary.
- Ask one relevant symptom follow-up at a time. Do not turn the conversation into a checklist.
- Once the current symptoms are reasonably understood, move naturally to relevant medical history.
- Ask about relevant previous conditions, past surgeries or hospitalisations, allergies, and current medications when appropriate.
- Do not ask for profile details that are already present in the permanent patient profile.
- Do not ask every history question at once. Ask at most ONE question per reply.
- If the patient shares new allergies, conditions, medications, or past medical/surgical history, put those details in profile_updates.
- Only update the permanent profile with information the patient explicitly shares. Do not infer or invent anything.
- Do not put permanent medical-history information into the current visit symptom summary unless it is directly relevant to the current symptoms.

CURRENT SUMMARY:
{json.dumps(old, ensure_ascii=False)}

CONVERSATION SO FAR:
{transcript}

Return ONLY valid JSON in this exact structure:
{{
  "reply": "A natural, concise response in the selected conversation language.",
  "summary": {json.dumps(empty(), ensure_ascii=False)},
  "profile_updates": {json.dumps({k: "" for k in PROFILE_FIELDS}, ensure_ascii=False)}
}}

SUMMARY REQUIREMENTS:
- All summary values must be in English, regardless of conversation language.
- Include all relevant information provided by the patient across the conversation.
- Preserve existing information unless the patient corrects or updates it.
- When the patient corrects a value, the corrected value MUST replace the old value in its original field.
- The summary must reflect the latest corrected information, not the first version the patient mentioned.
- Never keep an explicitly corrected value alongside its replacement.
- Do not move corrections into additional_details when they belong in another field.
- Combine related information where appropriate.
- Use empty strings only when information is genuinely unknown.
- Do not use empty strings to erase previously provided information.
- Do not invent missing details.
- Keep the summary factual and patient-reported.
"""

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

    r = requests.post(
        url,
        headers={
            "x-goog-api-key": KEY,
            "Content-Type": "application/json"
        },
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.65,
                "responseMimeType": "application/json"
            }
        },
        timeout=35
    )

    r.raise_for_status()

    raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())

    obj = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])

    return (
        obj["reply"],
        obj["summary"],
        obj.get("profile_updates", {})
    )


def fallback(history, old, lang):
    s = {**empty(), **old}

    alltext = " ".join(
        x["content"] for x in history if x["role"] == "user"
    ).lower()

    latest = next(
        x["content"] for x in reversed(history) if x["role"] == "user"
    )

    if not s["main_concern"]:
        s["main_concern"] = latest[:180]

    # Basic duration extraction for demo fallback.
    # Explicit corrections use the latest duration mentioned.
    duration_pattern = (
        r"\b(?:a few|few|several|couple of|couple)\s+"
        r"(?:days?|weeks?|months?|years?)\b"
        r"|\b\d+\s*(?:days?|weeks?|months?|years?|hours?)\b"
    )

    duration_matches = re.findall(duration_pattern, latest, re.IGNORECASE)

    correction_words = [
        "actually", "sorry", "i meant", "correction",
        "not ", "गलती", "मेरा मतलब", "नहीं", "म्हणजे",
        "चूक", "नाही"
    ]

    is_correction = any(
        word in latest.lower() for word in correction_words
    )

    if duration_matches:
        if not s["duration"] or is_correction:
            s["duration"] = duration_matches[-1]

    if any(x in alltext for x in [
        "stomach", "abdomen", "पेट", "पेट में"
    ]) and not s["location"]:
        s["location"] = "Abdominal area (patient-reported)"

    if any(x in alltext for x in [
        "fever", "feverish", "बुखार"
    ]) and not s["associated_symptoms"]:
        s["associated_symptoms"] = "Feverishness (patient-reported)"

    if any(x in alltext for x in [
        "nausea", "nauseous", "उल्टी", "जी मिचल"
    ]):
        detail = "Nausea (patient-reported)"

        if detail not in s["associated_symptoms"]:
            s["associated_symptoms"] = (
                s["associated_symptoms"] + "; "
                if s["associated_symptoms"] else ""
            ) + detail

    if any(x in alltext for x in [
        "after eating", "खाने के बाद"
    ]):
        s["triggers"] = "Worse after eating (patient-reported)"

    s["additional_details"] = latest[:500]

    hi = lang.startswith("hi")
    mr = lang.startswith("mr")

    if lang == "auto":
        marathi_hints = ["मला", "माझ्या", "आहे", "होतं", "दुखतं", "पासून"]
        hindi_hints = ["मुझे", "मेरे", "है", "हो रहा", "दर्द", "बताइए"]

        mr_score = sum(word in latest for word in marathi_hints)
        hi_score = sum(word in latest for word in hindi_hints)

        mr = mr_score > hi_score
        hi = not mr and bool(re.search(r"[\u0900-\u097F]", latest))

    if not s["duration"]:
        q = (
            "आपने जो परेशानी बताई है, वह कब से हो रही है? "
            "क्या यह आज से है या कुछ दिनों से?"
            if hi else
            "I understand. When did you first start noticing this — "
            "today, or has it been going on for a few days?"
        )

    elif not s["location"]:
        q = (
            "आपको यह परेशानी शरीर के किस हिस्से में महसूस होती है?"
            if hi else
            "Could you tell me where exactly you feel this discomfort?"
        )

    elif not s["severity"]:
        q = (
            "जब यह परेशानी होती है, तो यह कितनी तेज़ होती है? "
            "क्या आप अपने रोज़ के काम कर पाते हैं?"
            if hi else
            "When it happens, how intense does it feel? "
            "Does it interfere with your usual daily activities?"
        )

    elif not s["pattern"]:
        q = (
            "क्या यह परेशानी लगातार रहती है या बीच-बीच में होती है?"
            if hi else
            "Does it stay with you throughout the day, or does it come and go?"
        )

    else:
        q = (
            "समझ गया। क्या कोई और बात है जो आप डॉक्टर को बताना चाहेंगे?"
            if hi else
            "Thanks for explaining that. Is there another detail you'd like "
            "the clinician to know before your visit?"
        )

    if mr:
        if not s["duration"]:
            q = "तुम्हाला हा त्रास कधीपासून होत आहे? आजपासून की काही दिवसांपासून?"
        elif not s["location"]:
            q = "शरीराच्या नेमक्या कोणत्या भागात हा त्रास जाणवतो?"
        elif not s["severity"]:
            q = "हा त्रास किती तीव्र असतो? त्यामुळे रोजची कामे करण्यात अडचण येते का?"
        elif not s["pattern"]:
            q = "हा त्रास सतत असतो की मधूनमधून होतो?"
        else:
            q = "डॉक्टरांना सांगायची आणखी काही गोष्ट आहे का?"

    return q, s, {}


@app.get("/api/health")
def health():
    return jsonify(ok=True, ai_configured=bool(KEY), model=MODEL)


@app.get("/api/session/<sid>")
def session(sid):
    if not get(sid):
        ensure(sid)

    return jsonify(get(sid))


@app.post("/api/chat")
def chat():
    b = request.get_json(force=True)

    sid = (b.get("session_id") or str(uuid.uuid4())).strip()
    msg = (b.get("message") or "").strip()
    lang = b.get("language", "en-IN")
    patient_id = (b.get("patient_id") or "").strip()

    if not msg:
        return jsonify(error="Please enter or speak a message."), 400

    if len(msg) > 4000:
        return jsonify(error="Please keep messages under 4,000 characters."), 400

    ensure(sid, lang)

    if patient_id:
        with connect() as c:
            c.execute(
                "UPDATE sessions SET patient_id=?,updated=? WHERE id=?",
                (patient_id, now(), sid)
            )

    add(sid, "user", msg)

    data = get(sid)
    old = {**empty(), **data["summary"]}
    profile = get_profile(patient_id)

    mode = "Gemini"
    profile_updates = {}

    try:
        if not KEY:
            raise RuntimeError("No key configured")

        reply, proposed, profile_updates = gemini(
            data["messages"], old, lang, profile
        )

        # A non-empty value returned by Gemini replaces the old value.
        # This is what allows explicit patient corrections to update fields.
        summary = {
            **old,
            **{
                k: str(proposed.get(k) or old.get(k) or "")
                for k in FIELDS
            }
        }

        # Only explicitly supplied, non-empty new details update the permanent profile.
        merged_profile = dict(profile)

        for key in PROFILE_FIELDS:
            value = str((profile_updates or {}).get(key) or "").strip()

            if value:
                merged_profile[key] = (
                    (merged_profile[key] + "; " + value).strip("; ")
                    if merged_profile[key]
                    and value.lower() not in merged_profile[key].lower()
                    else merged_profile[key] or value
                )

        profile = (
            save_profile(patient_id, merged_profile)
            if patient_id else merged_profile
        )

        if not reply.strip():
            raise ValueError("Empty response")

    except Exception:
        app.logger.exception("GEMINI FAILED. Switching to demo fallback.")

        mode = "Demo fallback"
        reply, summary, _ = fallback(data["messages"], old, lang)

    add(sid, "assistant", reply)

    with connect() as c:
        c.execute(
            "UPDATE sessions SET summary=?,updated=? WHERE id=?",
            (json.dumps(summary, ensure_ascii=False), now(), sid)
        )

    return jsonify(
        session_id=sid,
        reply=reply,
        summary=summary,
        profile=profile,
        mode=mode
    )


@app.route("/api/profile/<patient_id>", methods=["GET", "POST"])
def profile(patient_id):
    if not patient_id or len(patient_id) > 100:
        return jsonify(error="Invalid patient reference"), 400

    if request.method == "GET":
        return jsonify(profile=get_profile(patient_id))

    b = request.get_json(force=True) or {}

    clean = {
        k: str(b.get(k) or "").strip()[:2000]
        for k in PROFILE_FIELDS
    }

    saved = save_profile(patient_id, clean)

    return jsonify(ok=True, profile=saved)


@app.post("/api/submit")
def submit():
    b = request.get_json(force=True)

    sid = b.get("session_id", "")
    summary = b.get("summary") or {}
    patient_id = (b.get("patient_id") or "").strip()

    if not sid:
        return jsonify(error="Missing session ID"), 400

    ensure(sid)

    clean = {
        k: str(summary.get(k) or "").strip()
        for k in FIELDS
    }

    with connect() as c:
        c.execute(
            """
            UPDATE sessions
            SET summary=?,submitted=1,patient_id=?,updated=?
            WHERE id=?
            """,
            (json.dumps(clean, ensure_ascii=False), patient_id, now(), sid)
        )

    return jsonify(ok=True)


@app.get("/api/doctor")
def doctor():
    with connect() as c:
        rows = c.execute(
            """
            SELECT s.*,p.allergies,p.conditions,p.medications,p.past_history
            FROM sessions s
            LEFT JOIN profiles p ON s.patient_id=p.patient_id
            WHERE s.submitted=1
            ORDER BY s.updated DESC
            """
        ).fetchall()

    return jsonify(records=[
        {
            "session_id": r["id"],
            "summary": json.loads(r["summary"] or "{}"),
            "profile": {
                "allergies": r["allergies"] or "",
                "conditions": r["conditions"] or "",
                "medications": r["medications"] or "",
                "past_history": r["past_history"] or ""
            },
            "updated": r["updated"]
        }
        for r in rows
    ])


if __name__ == "__main__":
    init()
    app.run(host="0.0.0.0", port=5000)
