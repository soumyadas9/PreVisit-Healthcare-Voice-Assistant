from pathlib import Path
import shutil

ROOT = Path.cwd()
APP = ROOT / "frontend" / "src" / "App.jsx"
BACKEND = ROOT / "backend" / "app.py"
CSS = ROOT / "frontend" / "src" / "styles.css"

for f in [APP, BACKEND, CSS]:
    if not f.exists():
        raise SystemExit(f"Missing file: {f}")

jsx = APP.read_text(encoding="utf-8")
py = BACKEND.read_text(encoding="utf-8-sig")
css = CSS.read_text(encoding="utf-8")

def replace_once(source, old, new, label):
    count = source.count(old)
    if count != 1:
        raise SystemExit(
            f"STOP: {label}: expected 1 match, found {count}. "
            "No files have been changed."
        )
    return source.replace(old, new, 1)

# ================= BACKEND =================

# Database migration and profile table
py = replace_once(
    py,
    '        c.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, created TEXT)")',
    '''        c.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, created TEXT)")
        columns = {row["name"] for row in c.execute("PRAGMA table_info(sessions)").fetchall()}
        if "patient_id" not in columns:
            c.execute("ALTER TABLE sessions ADD COLUMN patient_id TEXT")
        c.execute("CREATE TABLE IF NOT EXISTS profiles(patient_id TEXT PRIMARY KEY, allergies TEXT DEFAULT '', conditions TEXT DEFAULT '', medications TEXT DEFAULT '', updated TEXT)")''',
    "database migration"
)

py = replace_once(
    py,
    '        c.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,?,0,?,?)",(sid,lang,"{}",now(),now()))',
    '        c.execute("INSERT OR IGNORE INTO sessions(id,language,summary,submitted,created,updated) VALUES(?,?,?,0,?,?)",(sid,lang,"{}",now(),now()))',
    "session insert"
)

# Multilingual Gemini support
py = replace_once(
    py,
    '    language = "Hindi" if lang.startswith("hi") else "English"',
    '''    language = {
        "hi-IN": "Hindi",
        "mr-IN": "Marathi",
        "en-IN": "English",
        "auto": "the language used in the patient's latest message: English, Hindi, Hinglish, or Marathi"
    }.get(lang, "English")''',
    "Gemini language selection"
)

py = replace_once(
    py,
    '''- The selected conversation language is {language}.
- If Hindi is selected, respond in natural, everyday conversational Hindi.
- Familiar English medical words are fine when they sound natural.
- If the patient naturally mixes Hindi and English, mirror that style.
- If English is selected, respond in clear, natural English.
- Understand Hindi, English, and ordinary Hinglish expressions.
- Do not unnecessarily translate the patient's words in the conversation.''',
    '''- The selected conversation language is {language}.
- If Hindi is selected, respond in natural, everyday conversational Hindi.
- If Marathi is selected, respond in natural, everyday conversational Marathi.
- If English is selected, respond in clear, natural English.
- If Auto-detect is selected, identify the language of the latest patient message and respond in that same language.
- Distinguish Marathi from Hindi wherever possible.
- If the patient naturally mixes Hindi and English, mirror that style.
- Familiar English medical words are fine when they sound natural.
- Understand Hindi, Marathi, English, and ordinary Hinglish.
- Do not unnecessarily translate the patient's words in the conversation.''',
    "Gemini conversation language instructions"
)

# Marathi and automatic language detection in fallback
py = replace_once(
    py,
    '    hi = lang.startswith("hi")',
    '''    hi = lang.startswith("hi")
    mr = lang.startswith("mr")

    if lang == "auto":
        marathi_hints = ["मला", "माझ्या", "आहे", "होतं", "दुखतं", "पासून"]
        hindi_hints = ["मुझे", "मेरे", "है", "हो रहा", "दर्द", "बताइए"]
        mr_score = sum(word in latest for word in marathi_hints)
        hi_score = sum(word in latest for word in hindi_hints)
        mr = mr_score > hi_score
        hi = not mr and bool(re.search(r"[\\u0900-\\u097F]", latest))''',
    "fallback language detection"
)

py = replace_once(
    py,
    '    return q, s',
    '''    if mr:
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

    return q, s''',
    "Marathi fallback questions"
)

# Replace submit and doctor routes; add profile API
old_routes = '''@app.post("/api/submit")
def submit():
    b=request.get_json(force=True); sid=b.get("session_id",""); summary=b.get("summary") or {}
    if not sid: return jsonify(error="Missing session ID"),400
    ensure(sid); clean={k:str(summary.get(k) or "").strip() for k in FIELDS}
    with connect() as c: c.execute("UPDATE sessions SET summary=?,submitted=1,updated=? WHERE id=?",(json.dumps(clean,ensure_ascii=False),now(),sid))
    return jsonify(ok=True)
@app.get("/api/doctor")
def doctor():
    with connect() as c: rows=c.execute("SELECT * FROM sessions WHERE submitted=1 ORDER BY updated DESC").fetchall()
    return jsonify(records=[{"session_id":r["id"],"summary":json.loads(r["summary"] or "{}"),"updated":r["updated"]} for r in rows])'''

new_routes = '''@app.route("/api/profile/<patient_id>", methods=["GET", "POST"])
def profile(patient_id):
    if not patient_id or len(patient_id) > 100:
        return jsonify(error="Invalid patient reference"), 400

    if request.method == "GET":
        with connect() as c:
            row = c.execute(
                "SELECT allergies,conditions,medications FROM profiles WHERE patient_id=?",
                (patient_id,)
            ).fetchone()

        return jsonify(profile=dict(row) if row else {
            "allergies": "",
            "conditions": "",
            "medications": ""
        })

    b = request.get_json(force=True) or {}
    clean = {
        k: str(b.get(k) or "").strip()[:2000]
        for k in ("allergies", "conditions", "medications")
    }

    with connect() as c:
        c.execute("""
            INSERT INTO profiles
            (patient_id,allergies,conditions,medications,updated)
            VALUES (?,?,?,?,?)
            ON CONFLICT(patient_id) DO UPDATE SET
            allergies=excluded.allergies,
            conditions=excluded.conditions,
            medications=excluded.medications,
            updated=excluded.updated
        """, (
            patient_id, clean["allergies"], clean["conditions"],
            clean["medications"], now()
        ))

    return jsonify(ok=True, profile=clean)


@app.post("/api/submit")
def submit():
    b = request.get_json(force=True)
    sid = b.get("session_id", "")
    summary = b.get("summary") or {}
    patient_id = (b.get("patient_id") or "").strip()

    if not sid:
        return jsonify(error="Missing session ID"), 400

    ensure(sid)
    clean = {k: str(summary.get(k) or "").strip() for k in FIELDS}

    with connect() as c:
        c.execute(
            "UPDATE sessions SET summary=?,submitted=1,patient_id=?,updated=? WHERE id=?",
            (json.dumps(clean, ensure_ascii=False), patient_id, now(), sid)
        )

    return jsonify(ok=True)


@app.get("/api/doctor")
def doctor():
    with connect() as c:
        rows = c.execute("""
            SELECT s.*,p.allergies,p.conditions,p.medications
            FROM sessions s
            LEFT JOIN profiles p ON s.patient_id=p.patient_id
            WHERE s.submitted=1
            ORDER BY s.updated DESC
        """).fetchall()

    return jsonify(records=[
        {
            "session_id": r["id"],
            "summary": json.loads(r["summary"] or "{}"),
            "profile": {
                "allergies": r["allergies"] or "",
                "conditions": r["conditions"] or "",
                "medications": r["medications"] or ""
            },
            "updated": r["updated"]
        }
        for r in rows
    ])'''

py = replace_once(py, old_routes, new_routes, "profile and doctor API")

# ================= FRONTEND =================

# Default language and persistent patient identity
jsx = replace_once(
    jsx,
    '[lang,L]=useState("en-IN")',
    '[lang,L]=useState(()=>localStorage.getItem("pv-language")||"auto")',
    "default language"
)

jsx = replace_once(
    jsx,
    ' const bottom=useRef(null);',
    ''' const bottom=useRef(null);

 const [patientId]=useState(()=>localStorage.getItem("pv-patient-id")||id());
 const [profile,P]=useState({allergies:"",conditions:"",medications:""});
 const [profileBusy,PB]=useState(false);

 useEffect(()=>{
  localStorage.setItem("pv-patient-id",patientId);
  fetch(`/api/profile/${patientId}`)
   .then(r=>r.json())
   .then(d=>P({...{allergies:"",conditions:"",medications:""},...(d.profile||{})}))
   .catch(()=>N("Could not load saved health profile."));
 },[patientId]);

 useEffect(()=>{
  localStorage.setItem("pv-language",lang);
 },[lang]);''',
    "profile state and loading"
)

# Preserve selected language instead of letting the session response override it
jsx = replace_once(
    jsx,
    ';if(d.language)L(d.language)',
    '',
    "preserve saved language"
)

# Voice auto mode uses English as browser recognition fallback.
# Manual Hindi and Marathi use their own speech locales.
jsx = replace_once(
    jsx,
    '  rec.lang=lang;',
    '  rec.lang=lang==="auto"?"en-IN":lang;',
    "voice locale"
)

# Profile save and new visit functions
jsx = replace_once(
    jsx,
    ' async function submit(){B(true);try{let r=await fetch("/api/submit",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session_id:sid,summary})});if(!r.ok)throw Error("Submission failed");T(true);N("Summary submitted for clinician review.")}catch(e){N(e.message)}finally{B(false)}}',
    ''' async function saveProfile(){
  PB(true);
  try{
   const r=await fetch(`/api/profile/${patientId}`,{
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify(profile)
   });
   if(!r.ok)throw Error("Could not save health profile.");
   N("Health profile saved for future visits.");
   return true;
  }catch(e){
   N(e.message||"Profile save failed.");
   return false;
  }finally{
   PB(false);
  }
 }

 function startNewVisit(){
  if(!confirm("Start a new visit? Your saved health profile will be kept."))return;

  keepListeningRef.current=false;
  voiceSessionRef.current++;

  const active=recognitionRef.current;
  recognitionRef.current=null;

  if(active){
   active.onresult=null;
   active.onend=null;
   active.onerror=null;
   try{active.stop();}catch(e){}
  }

  S(id());
  M([]);
  U(blank());
  D("");
  T(false);
  Q(false);
  N("A new visit has been started. Your health profile is saved.");
 }

 async function submit(){
  B(true);
  try{
   const saved=await saveProfile();
   if(!saved)throw Error("Please check your health profile and try again.");

   const r=await fetch("/api/submit",{
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session_id:sid,patient_id:patientId,summary})
   });

   if(!r.ok)throw Error("Submission failed");
   T(true);
   N("Summary submitted for clinician review.");
  }catch(e){
   N(e.message||"Submission failed.");
  }finally{
   B(false);
  }
 }''',
    "profile save and new visit functions"
)

# New visit button
jsx = replace_once(
    jsx,
    '<button className="light" onClick={()=>{if(confirm("Start a new demo patient?")){S(id());M([]);U(blank());T(false);N("New demo intake started.")}}}><Plus size={15}/> New demo</button>',
    '<button className="light" onClick={startNewVisit}><Plus size={15}/> New visit</button>',
    "new visit button"
)

# Language selector
jsx = replace_once(
    jsx,
    '<select value={lang} onChange={e=>L(e.target.value)}><option value="en-IN">English</option><option value="hi-IN">हिन्दी (Hindi)</option></select>',
    '<select value={lang} onChange={e=>L(e.target.value)}><option value="auto">Auto-detect</option><option value="en-IN">English</option><option value="hi-IN">हिन्दी (Hindi)</option><option value="mr-IN">मराठी (Marathi)</option></select>',
    "language dropdown"
)

# Marathi welcome heading
jsx = replace_once(
    jsx,
    'lang==="hi-IN"?"आज आप यहाँ किस परेशानी के लिए आए हैं?":"What brings you here today?"',
    'lang==="hi-IN"?"आज आप यहाँ किस परेशानी के लिए आए हैं?":lang==="mr-IN"?"आज तुम्हाला कोणत्या त्रासाबद्दल बोलायचे आहे?":"What brings you here today?"',
    "Marathi welcome heading"
)

# Marathi welcome paragraph
jsx = replace_once(
    jsx,
    'lang==="hi-IN"?"बताइए कि आपको क्या परेशानी हो रही है। आप जितना चाहें, उतना विस्तार से बता सकते हैं।":"Start by describing what\'s been bothering you. Share as much or as little as you like."',
    'lang==="hi-IN"?"बताइए कि आपको क्या परेशानी हो रही है। आप जितना चाहें, उतना विस्तार से बता सकते हैं।":lang==="mr-IN"?"तुम्हाला काय त्रास होत आहे ते सांगा. तुम्हाला जितके सांगायचे आहे तितके मोकळेपणाने सांगा.":"Start by describing what\'s been bothering you. Share as much or as little as you like."',
    "Marathi welcome paragraph"
)

# Marathi sample message
jsx = replace_once(
    jsx,
    'onClick={()=>D(lang==="hi-IN"?"मुझे पिछले कुछ दिनों से पेट में दर्द हो रहा है।":"I\'ve been having stomach pain for the last few days.")}',
    'onClick={()=>D(lang==="hi-IN"?"मुझे पिछले कुछ दिनों से पेट में दर्द हो रहा है।":lang==="mr-IN"?"मला गेल्या काही दिवसांपासून पोटात दुखत आहे.":"I\'ve been having stomach pain for the last few days.")}',
    "Marathi sample message"
)

jsx = replace_once(
    jsx,
    'lang==="hi-IN"?"एक उदाहरण आज़माएँ":"Try a sample message"',
    'lang==="hi-IN"?"एक उदाहरण आज़माएँ":lang==="mr-IN"?"नमुना संदेश वापरून पाहा":"Try a sample message"',
    "Marathi sample button"
)

jsx = replace_once(
    jsx,
    'placeholder={lang==="hi-IN"?"यहाँ लिखें या माइक दबाकर बोलें…":"Type here, or tap the mic and speak?"}',
    'placeholder={lang==="hi-IN"?"यहाँ लिखें या माइक दबाकर बोलें…":lang==="mr-IN"?"इथे लिहा किंवा माइक दाबून बोला…":"Type here, or tap the mic and speak?"}',
    "Marathi composer placeholder"
)

# New visit after submission
jsx = replace_once(
    jsx,
    '{submitted?<div className="submitted"><Check size={16}/> Summary submitted for clinician review.</div>:<div className="composer">',
    '{submitted?<div><div className="submitted"><Check size={16}/> Summary submitted for clinician review.</div><button className="light" style={{marginTop:12}} onClick={startNewVisit}><Plus size={15}/> Start a new visit</button></div>:<div className="composer">',
    "new visit after submit"
)

# Profile UI before visit summary
jsx = replace_once(
    jsx,
    '<aside><div className="aside-head"><ClipboardList/>',
    '''<aside>
 <div className="aside-head"><ShieldCheck/><div><b>My health profile</b><small>Saved separately and reused across visits</small></div></div>
 <div className="fields profile-fields">
  <label>Allergies<textarea rows={2} value={profile.allergies} placeholder="List allergies, or write none known" onChange={e=>P(p=>({...p,allergies:e.target.value}))}/></label>
  <label>Existing medical conditions<textarea rows={2} value={profile.conditions} placeholder="Conditions previously diagnosed by a clinician" onChange={e=>P(p=>({...p,conditions:e.target.value}))}/></label>
  <label>Current medications<textarea rows={2} value={profile.medications} placeholder="Medication names, if any" onChange={e=>P(p=>({...p,medications:e.target.value}))}/></label>
  <button className="light" disabled={profileBusy} onClick={saveProfile}>{profileBusy?"Saving…":"Save health profile"}</button>
 </div>
 <div className="aside-head"><ClipboardList/>''',
    "health profile UI"
)

# Profile data in doctor view
jsx = replace_once(
    jsx,
    '<div className="record-grid">{F.map(([k,l])=><div><small>{l}</small><p>{r.summary[k]||"Not provided"}</p></div>)}</div>',
    '''<div className="record-grid">
 <div><small>Allergies</small><p>{r.profile?.allergies||"Not provided"}</p></div>
 <div><small>Existing conditions</small><p>{r.profile?.conditions||"Not provided"}</p></div>
 <div><small>Current medications</small><p>{r.profile?.medications||"Not provided"}</p></div>
 {F.map(([k,l])=><div key={k}><small>{l}</small><p>{r.summary[k]||"Not provided"}</p></div>)}
 </div>''',
    "doctor profile display"
)

# CSS
if ".profile-fields" not in css:
    css += """
.profile-fields{
  padding:12px 0 16px;
  border-bottom:1px solid #edf0f4;
  margin-bottom:16px;
  max-height:none;
  overflow:visible;
}
.profile-fields .light{
  justify-self:start;
}
"""

# Validate backend syntax before writing anything.
compile(py, str(BACKEND), "exec")

# Backups
for f in [APP, BACKEND, CSS]:
    shutil.copy2(f, str(f) + ".backup-before-features")

# Write updated files
APP.write_text(jsx, encoding="utf-8")
BACKEND.write_text(py, encoding="utf-8")
CSS.write_text(css, encoding="utf-8")

print("")
print("SUCCESS! PreVisit updates applied.")
print("Backups created with .backup-before-features suffix.")
print("Added Marathi, Auto-detect, saved health profile, new visit and doctor profile.")
print("Existing microphone logic was preserved.")
