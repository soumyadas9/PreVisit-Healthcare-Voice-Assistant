from pathlib import Path
from datetime import datetime
import shutil
import sys

BACKEND = Path("backend/app.py")
APP = Path("frontend/src/App.jsx")

for p in (BACKEND, APP):
    if not p.exists():
        raise SystemExit(f"STOP: Could not find {p}. Run this from the project root.")

py = BACKEND.read_text(encoding="utf-8-sig")
jsx = APP.read_text(encoding="utf-8-sig")

def once(src, old, new, label):
    count = src.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected exactly 1 match, found {count}. No files changed.")
    return src.replace(old, new, 1)

# ---------------- BACKEND ----------------

py = once(
    py,
    'FIELDS = ["main_concern","duration","location","severity","pattern","associated_symptoms","triggers","additional_details"]',
    'FIELDS = ["main_concern","duration","location","severity","pattern","associated_symptoms","triggers","additional_details"]\nPROFILE_FIELDS = ["allergies","conditions","medications","past_history"]',
    "Profile field definitions"
)

py = once(
    py,
    'c.execute("CREATE TABLE IF NOT EXISTS profiles(patient_id TEXT PRIMARY KEY, allergies TEXT DEFAULT \'\', conditions TEXT DEFAULT \'\', medications TEXT DEFAULT \'\', updated TEXT)")',
    'c.execute("CREATE TABLE IF NOT EXISTS profiles(patient_id TEXT PRIMARY KEY, allergies TEXT DEFAULT \'\', conditions TEXT DEFAULT \'\', medications TEXT DEFAULT \'\', past_history TEXT DEFAULT \'\', updated TEXT)")\n        profile_columns = {row["name"] for row in c.execute("PRAGMA table_info(profiles)").fetchall()}\n        if "past_history" not in profile_columns:\n            c.execute("ALTER TABLE profiles ADD COLUMN past_history TEXT DEFAULT \'\'")',
    "Profile database migration"
)

py = once(
    py,
    'def empty(): return {k:"" for k in FIELDS}\n\n\ndef gemini(history, old, lang):',
    '''def empty(): return {k:"" for k in FIELDS}


def get_profile(patient_id):
    if not patient_id:
        return {k: "" for k in PROFILE_FIELDS}
    with connect() as c:
        row = c.execute(
            "SELECT allergies,conditions,medications,past_history FROM profiles WHERE patient_id=?",
            (patient_id,)
        ).fetchone()
    return ({k: (row[k] or "") for k in PROFILE_FIELDS}
            if row else {k: "" for k in PROFILE_FIELDS})


def save_profile(patient_id, values):
    if not patient_id:
        return {k: "" for k in PROFILE_FIELDS}
    clean = {
        k: str(values.get(k) or "").strip()[:2000]
        for k in PROFILE_FIELDS
    }
    with connect() as c:
        c.execute("""
            INSERT INTO profiles
            (patient_id,allergies,conditions,medications,past_history,updated)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(patient_id) DO UPDATE SET
            allergies=excluded.allergies,
            conditions=excluded.conditions,
            medications=excluded.medications,
            past_history=excluded.past_history,
            updated=excluded.updated
        """, (
            patient_id, clean["allergies"], clean["conditions"],
            clean["medications"], clean["past_history"], now()
        ))
    return clean


def gemini(history, old, lang, profile):''',
    "Profile helper functions and Gemini signature"
)

py = once(
    py,
    'CURRENT SUMMARY:\n{json.dumps(old, ensure_ascii=False)}',
    '''PERMANENT PATIENT PROFILE:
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
{json.dumps(old, ensure_ascii=False)}''',
    "Gemini staged conversation instructions"
)

py = once(
    py,
    '''  "summary": {json.dumps(empty(), ensure_ascii=False)}
}}''',
    '''  "summary": {json.dumps(empty(), ensure_ascii=False)},
  "profile_updates": {json.dumps({k: "" for k in PROFILE_FIELDS}, ensure_ascii=False)}
}}''',
    "Gemini response schema"
)

py = once(
    py,
    'return obj["reply"], obj["summary"]',
    'return obj["reply"], obj["summary"], obj.get("profile_updates", {})',
    "Gemini return values"
)

py = once(
    py,
    'def fallback(history, old, lang):',
    'def fallback(history, old, lang):',
    "Fallback function check"
)

py = once(
    py,
    '    return q, s\n\n@app.get("/api/health")',
    '    return q, s, {}\n\n@app.get("/api/health")',
    "Fallback return values"
)

# Replace the chat endpoint as a whole, using the next endpoint as its boundary.
chat_start = py.find('@app.post("/api/chat")')
chat_end = py.find('@app.route("/api/profile/<patient_id>"', chat_start)
if chat_start < 0 or chat_end < 0:
    raise RuntimeError("Could not locate the complete chat endpoint. No files changed.")

new_chat = '''@app.post("/api/chat")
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

        summary = {
            **old,
            **{k: str(proposed.get(k) or old.get(k) or "") for k in FIELDS}
        }

        # Only explicitly supplied, non-empty new details update the permanent profile.
        merged_profile = dict(profile)
        for key in PROFILE_FIELDS:
            value = str((profile_updates or {}).get(key) or "").strip()
            if value:
                merged_profile[key] = (
                    (merged_profile[key] + "; " + value).strip("; ")
                    if merged_profile[key] and value.lower() not in merged_profile[key].lower()
                    else merged_profile[key] or value
                )

        profile = save_profile(patient_id, merged_profile) if patient_id else merged_profile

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


'''
py = py[:chat_start] + new_chat + py[chat_end:]

# Replace the profile endpoint.
profile_start = py.find('@app.route("/api/profile/<patient_id>"')
profile_end = py.find('@app.post("/api/submit")', profile_start)
if profile_start < 0 or profile_end < 0:
    raise RuntimeError("Could not locate the profile endpoint. No files changed.")

new_profile = '''@app.route("/api/profile/<patient_id>", methods=["GET", "POST"])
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


'''
py = py[:profile_start] + new_profile + py[profile_end:]

py = once(
    py,
    'SELECT s.*,p.allergies,p.conditions,p.medications',
    'SELECT s.*,p.allergies,p.conditions,p.medications,p.past_history',
    "Doctor profile query"
)

py = once(
    py,
    '"medications": r["medications"] or ""\n            },',
    '"medications": r["medications"] or "",\n                "past_history": r["past_history"] or ""\n            },',
    "Doctor profile response"
)

# ---------------- FRONTEND ----------------

jsx = once(
    jsx,
    'const [profile,P]=useState({allergies:"",conditions:"",medications:""});',
    'const [profile,P]=useState({allergies:"",conditions:"",medications:"",past_history:""});',
    "Frontend profile state"
)

jsx = once(
    jsx,
    'P({...{allergies:"",conditions:"",medications:""},...(d.profile||{})})',
    'P({...{allergies:"",conditions:"",medications:"",past_history:""},...(d.profile||{})})',
    "Frontend profile loading"
)

jsx = once(
    jsx,
    '    language:lang\n   })',
    '    language:lang,\n    patient_id:patientId\n   })',
    "Patient ID in chat request"
)

jsx = once(
    jsx,
    '  U({...blank(),...d.summary});\n  Z(d.mode);',
    '  U({...blank(),...d.summary});\n  if(d.profile)P({...{allergies:"",conditions:"",medications:"",past_history:""},...d.profile});\n  Z(d.mode);',
    "Receive updated permanent profile"
)

jsx = once(
    jsx,
    '  <label>Current medications<textarea rows={2} value={profile.medications} placeholder="Medication names, if any" onChange={e=>P(p=>({...p,medications:e.target.value}))}/></label>',
    '  <label>Current medications<textarea rows={2} value={profile.medications} placeholder="Medication names, if any" onChange={e=>P(p=>({...p,medications:e.target.value}))}/></label>\n  <label>Past medical or surgical history<textarea rows={2} value={profile.past_history} placeholder="Previous illnesses, surgeries, or hospitalisations" onChange={e=>P(p=>({...p,past_history:e.target.value}))}/></label>',
    "Past history profile field"
)

jsx = once(
    jsx,
    ' <div><small>Current medications</small><p>{r.profile?.medications||"Not provided"}</p></div>',
    ' <div><small>Current medications</small><p>{r.profile?.medications||"Not provided"}</p></div>\n <div><small>Past medical or surgical history</small><p>{r.profile?.past_history||"Not provided"}</p></div>',
    "Doctor past history display"
)

# ---------------- VALIDATE BEFORE WRITING ----------------

# Basic structural checks: Python syntax and expected feature markers.
compile(py, str(BACKEND), "exec")

required_backend = [
    "PROFILE_FIELDS", "def get_profile(", "def save_profile(",
    "def gemini(history, old, lang, profile):",
    '"profile_updates"', '"past_history": r["past_history"] or ""'
]
required_frontend = [
    "past_history", "patient_id:patientId",
    "if(d.profile)P("
]
for marker in required_backend:
    if marker not in py:
        raise RuntimeError(f"Backend validation failed: missing {marker!r}. No files changed.")
for marker in required_frontend:
    if marker not in jsx:
        raise RuntimeError(f"Frontend validation failed: missing {marker!r}. No files changed.")

# Create backups only after every transformation and validation succeeds.
stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
for p in (BACKEND, APP):
    shutil.copy2(p, p.with_name(p.name + ".backup-" + stamp))

BACKEND.write_text(py, encoding="utf-8")
APP.write_text(jsx, encoding="utf-8")

print("SUCCESS: PreVisit updates applied.")
print("Backups created beside app.py and App.jsx with timestamp:", stamp)
print("Updated: permanent past history, profile-aware Gemini chat, staged history instructions, and doctor view.")
