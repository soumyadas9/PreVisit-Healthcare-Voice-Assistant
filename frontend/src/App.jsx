
import {useEffect,useState,useRef} from "react";
import {HeartPulse,Mic,Send,Stethoscope,UserRound,ClipboardList,ShieldCheck,Languages,Plus,Check,AudioLines} from "lucide-react";

const F=[
 ["main_concern","Main concern"],
 ["duration","Duration"],
 ["location","Location"],
 ["severity","Severity"],
 ["pattern","Pattern"],
 ["associated_symptoms","Other symptoms"],
 ["triggers","Triggers"],
 ["additional_details","Additional details"]
];

const blank=()=>Object.fromEntries(F.map(([k])=>[k,""]));
const id=()=>`pv-${Date.now()}-${Math.random().toString(36).slice(2,7)}`;

export default function App(){
 const [view,V]=useState("patient"),[sid,S]=useState(()=>localStorage.getItem("pv-id")||id()),[lang,L]=useState(()=>localStorage.getItem("pv-language")||"auto"),[msgs,M]=useState([]),[summary,U]=useState(blank()),[draft,D]=useState(""),[busy,B]=useState(false),[listening,Q]=useState(false),[submitted,T]=useState(false),[notice,N]=useState(""),[mode,Z]=useState(""),[records,R]=useState([]);

 const messagesBox=useRef(null);

 const [patientId,setPatientId]=useState(()=>localStorage.getItem("pv-patient-id")||id());
 const [profile,P]=useState({allergies:"",conditions:"",medications:"",past_history:""});
 const [profileBusy,PB]=useState(false);

 useEffect(()=>{
  localStorage.setItem("pv-patient-id",patientId);
  fetch(`/api/profile/${patientId}`)
   .then(r=>r.json())
   .then(d=>P({...{allergies:"",conditions:"",medications:"",past_history:""},...(d.profile||{})}))
   .catch(()=>N("Could not load saved health profile."));
 },[patientId]);

 useEffect(()=>{
  localStorage.setItem("pv-language",lang);
 },[lang]);

 const recognitionRef=useRef(null);
 const keepListeningRef=useRef(false);
 const voiceBaseRef=useRef("");
 const voiceFinalRef=useRef("");
 const voiceSessionRef=useRef(0);

 useEffect(()=>{
  localStorage.setItem("pv-id",sid);
  fetch(`/api/session/${sid}`)
   .then(r=>r.json())
   .then(d=>{
    M(d.messages||[]);
    U({...blank(),...(d.summary||{})});
    T(!!d.submitted);
   })
   .catch(()=>N("Cannot connect to server. Is Docker running?"));
 },[sid]);

 // Scroll only the chat messages area, not the entire page.
 useEffect(()=>{
  const box=messagesBox.current;
  if(box){
   box.scrollTo({top:box.scrollHeight,behavior:"smooth"});
  }
 },[msgs,busy]);

 useEffect(()=>{
  if(view==="doctor"){
   fetch("/api/doctor")
    .then(r=>r.json())
    .then(d=>R(d.records||[]))
    .catch(()=>N("Could not load doctor view."));
  }
 },[view,submitted]);

 async function send(text=draft){
  const message=text.trim();

  if(!message||busy||submitted)return;

  keepListeningRef.current=false;
  voiceSessionRef.current+=1;

  const active=recognitionRef.current;
  recognitionRef.current=null;

  if(active){
   active.onresult=null;
   active.onend=null;
   active.onerror=null;
   active.onstart=null;

   try{
    active.stop();
   }catch(e){}
  }

  voiceBaseRef.current="";
  voiceFinalRef.current="";

  Q(false);
  D("");

  M(p=>[...p,{role:"user",content:message}]);
  B(true);

  try{
   let r=await fetch("/api/chat",{
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({
     session_id:sid,
     message:message,
     language:lang,
     patient_id:patientId
    })
   });

   let d=await r.json();

   if(!r.ok)throw Error(d.error);

   M(p=>[...p,{role:"assistant",content:d.reply}]);
   U({...blank(),...d.summary});

   if(d.profile){
    P({...{allergies:"",conditions:"",medications:"",past_history:""},...d.profile});
   }

   Z(d.mode);

   N(
    d.mode==="Demo fallback"
    ?"Local demo fallback is active. Check your API key to enable Gemini."
    :"You can add more details later; your conversation is saved."
   );

  }catch(e){
   N(e.message||"Message failed.");
   D(message);
  }finally{
   B(false);
  }
 }

 function voice(){
  if(keepListeningRef.current){
   keepListeningRef.current=false;
   voiceSessionRef.current++;

   const active=recognitionRef.current;
   recognitionRef.current=null;

   active?.stop();

   Q(false);
   N("Recording stopped. Your recognised text has been kept.");
   return;
  }

  let SR=window.SpeechRecognition||window.webkitSpeechRecognition;

  if(!SR){
   N("Voice input is unavailable in this browser. Try Chrome, or type instead.");
   return;
  }

  const session=++voiceSessionRef.current;

  keepListeningRef.current=true;
  voiceBaseRef.current=draft.trim();
  voiceFinalRef.current="";

  function startRecognition(){
   if(!keepListeningRef.current||session!==voiceSessionRef.current)return;

   let rec=new SR();
   recognitionRef.current=rec;

   rec.lang=lang==="auto"?"en-IN":lang;
   rec.continuous=true;
   rec.interimResults=true;

   rec.onstart=()=>{
    if(session!==voiceSessionRef.current)return;

    Q(true);
    N("Listening... You can pause while speaking. Tap Stop when finished.");
   };

   rec.onresult=e=>{
    if(!keepListeningRef.current||session!==voiceSessionRef.current)return;

    let interim="";

    for(let i=e.resultIndex;i<e.results.length;i++){
     let spoken=e.results[i][0].transcript.trim();

     if(e.results[i].isFinal){
      if(spoken){
       voiceFinalRef.current+=(voiceFinalRef.current?" ":"")+spoken;
      }
     }else{
      interim+=(interim?" ":"")+spoken;
     }
    }

    let combined=[
     voiceBaseRef.current,
     voiceFinalRef.current,
     interim
    ].filter(Boolean).join(" ");

    D(combined);
   };

   rec.onerror=e=>{
    if(session!==voiceSessionRef.current)return;

    if(["not-allowed","service-not-allowed","audio-capture"].includes(e.error)){
     keepListeningRef.current=false;
     Q(false);
     N("Microphone error: "+e.error+". Your recognised text has been kept.");
    }else if(e.error!=="no-speech"){
     N("Speech recognition interrupted. Trying to reconnect...");
    }
   };

   rec.onend=()=>{
    if(session!==voiceSessionRef.current)return;

    Q(false);

    if(keepListeningRef.current){
     window.setTimeout(startRecognition,350);
    }
   };

   try{
    rec.start();
   }catch(e){
    if(keepListeningRef.current&&session===voiceSessionRef.current){
     window.setTimeout(startRecognition,700);
    }
   }
  }

  startRecognition();
 }

 async function saveProfile(){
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

 async function startNewVisit(){
  if(!confirm("Start a new visit for the same patient? Your health profile will be saved and retained."))return;

  const saved=await saveProfile();
  if(!saved)return;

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
  Z("");
  N("New visit started. Your saved health profile has been retained.");
 }

 function startNewDemo(){
  if(!confirm("Start a completely new demo patient? The current patient's profile will not be carried over."))return;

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

  const newPatientId=id();
  setPatientId(newPatientId);

  P({allergies:"",conditions:"",medications:"",past_history:""});

  S(id());
  M([]);
  U(blank());
  D("");
  T(false);
  Q(false);
  Z("");

  N("A completely new demo patient has been created.");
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
 }

 const filled=Object.values(summary).filter(x=>String(x||"").trim()).length;

 return <div className="shell">

  <header>
   <div className="brand">
    <HeartPulse/>
    <div>
     <b>PreVisit</b>
     <small>YOUR STORY, BEFORE THE VISIT</small>
    </div>
   </div>

   <nav>
    <button className={view==="patient"?"on":""} onClick={()=>V("patient")}>
     <UserRound size={16}/> Patient
    </button>
    <button className={view==="doctor"?"on":""} onClick={()=>V("doctor")}>
     <Stethoscope size={16}/> Doctor view
    </button>
   </nav>

   <span className="demo"><ShieldCheck size={15}/> Demo environment</span>
  </header>

  {view==="patient"?<main>

   <section>
    <div className="eyebrow">BEFORE YOUR APPOINTMENT</div>

    <div className="title-row">
     <div>
      <h1>Let's get your story ready.</h1>
      <p>Tell us what you've been experiencing. Speak naturally — there's no form to fill out.</p>
     </div>

     <div style={{display:"flex",gap:8,flexWrap:"wrap"}}>
      <button className="light" onClick={startNewVisit}>
       <Plus size={15}/> New visit
      </button>
      <button className="light" onClick={startNewDemo}>
       <UserRound size={15}/> New demo
      </button>
     </div>
    </div>

    <div className="lang">
     <span><Languages size={15}/> Conversation language</span>
     <select value={lang} onChange={e=>L(e.target.value)}>
      <option value="auto">Auto-detect</option>
      <option value="en-IN">English</option>
      <option value="hi-IN">हिन्दी (Hindi)</option>
      <option value="mr-IN">मराठी (Marathi)</option>
     </select>
    </div>

    <div className="chat">
     <div className="chat-head">
      <span className="avatar"><AudioLines size={18}/></span>
      <div>
       <b>PreVisit assistant</b>
       <small>Here to help you explain, not diagnose.</small>
      </div>
      <i/>
     </div>

     <div className="messages" ref={messagesBox}>
      {!msgs.length&&<div className="welcome">
       <span className="welcome-icon"><AudioLines/></span>

       <h3>
        {lang==="hi-IN"?"आज आप यहाँ किस परेशानी के लिए आए हैं?":lang==="mr-IN"?"आज तुम्हाला कोणत्या त्रासाबद्दल बोलायचे आहे?":"What brings you here today?"}
       </h3>

       <p>
        {lang==="hi-IN"?"बताइए कि आपको क्या परेशानी हो रही है। आप जितना चाहें, उतना विस्तार से बता सकते हैं।":lang==="mr-IN"?"तुम्हाला काय त्रास होत आहे ते सांगा. तुम्हाला जितके सांगायचे आहे तितके मोकळेपणाने सांगा.":"Start by describing what's been bothering you. Share as much or as little as you like."}
       </p>

       <button className="suggest" onClick={()=>D(lang==="hi-IN"?"मुझे पिछले कुछ दिनों से पेट में दर्द हो रहा है।":lang==="mr-IN"?"मला गेल्या काही दिवसांपासून पोटात दुखत आहे.":"I've been having stomach pain for the last few days.")}>
        {lang==="hi-IN"?"एक उदाहरण आज़माएँ":lang==="mr-IN"?"नमुना संदेश वापरून पाहा":"Try a sample message"}
       </button>
      </div>}

      {msgs.map((m,i)=><div className={"msg "+m.role} key={i}>
       {m.role==="assistant"&&<span className="tiny"><AudioLines size={13}/></span>}
       <div>{m.content}</div>
      </div>)}

      {busy&&<div className="msg assistant">
       <span className="tiny"><AudioLines size={13}/></span>
       <div>Thinking…</div>
      </div>}
     </div>

     {submitted?<div>
      <div className="submitted"><Check size={16}/> Summary submitted for clinician review.</div>
      <button className="light" style={{marginTop:12}} onClick={startNewVisit}>
       <Plus size={15}/> Start a new visit
      </button>
     </div>:<div className="composer">
      <textarea
       rows="2"
       value={draft}
       onChange={e=>D(e.target.value)}
       placeholder={lang==="hi-IN"?"यहाँ लिखें या माइक दबाकर बोलें…":lang==="mr-IN"?"इथे लिहा किंवा माइक दाबून बोला…":"Type here, or tap the mic and speak?"}
       onKeyDown={e=>{
        if(e.key==="Enter"&&!e.shiftKey){
         e.preventDefault();
         send();
        }
       }}
      />

      <div>
       <button className="mic" onClick={voice}>
        <Mic size={17}/>{listening?"Stop":"Speak"}
       </button>
       <small>Enter to send</small>
       <button className="send" disabled={!draft.trim()||busy} onClick={()=>send()}>
        <Send size={15}/> Send
       </button>
      </div>
     </div>}
    </div>

    {notice&&<p className="notice">{notice}</p>}

    <p className="privacy">
     <ShieldCheck size={14}/> Use fictional information only. This prototype is not for real patient records.
    </p>
   </section>

   <aside>
    <div className="aside-head">
     <ShieldCheck/>
     <div>
      <b>My health profile</b>
      <small>Saved separately and reused across visits</small>
     </div>
    </div>

    <div className="fields profile-fields">
     <label>Allergies
      <textarea rows={2} value={profile.allergies} placeholder="List allergies, or write none known" onChange={e=>P(p=>({...p,allergies:e.target.value}))}/>
     </label>

     <label>Existing medical conditions
      <textarea rows={2} value={profile.conditions} placeholder="Conditions previously diagnosed by a clinician" onChange={e=>P(p=>({...p,conditions:e.target.value}))}/>
     </label>

     <label>Current medications
      <textarea rows={2} value={profile.medications} placeholder="Medication names, if any" onChange={e=>P(p=>({...p,medications:e.target.value}))}/>
     </label>

     <label>Past medical or surgical history
      <textarea rows={2} value={profile.past_history} placeholder="Previous illnesses, surgeries, or hospitalisations" onChange={e=>P(p=>({...p,past_history:e.target.value}))}/>
     </label>

     <button className="light" disabled={profileBusy} onClick={saveProfile}>
      {profileBusy?"Saving…":"Save health profile"}
     </button>
    </div>

    <div className="aside-head">
     <ClipboardList/>
     <div>
      <b>Your visit summary</b>
      <small>Updates as you share more</small>
     </div>
    </div>

    <div className="progress">
     <span style={{width:(filled/F.length*100)+"%"}}/>
    </div>

    <small className="count">{filled} of {F.length} sections filled · Patient-reported</small>

    <div className="fields">
     {F.map(([k,label])=><label key={k}>
      {label}
      <textarea rows={2} value={summary[k]||""} placeholder="Not shared yet" onChange={e=>U(p=>({...p,[k]:e.target.value}))}/>
     </label>)}
    </div>

    <div className="aside-foot">
     <p><ShieldCheck size={14}/> Review and correct anything that doesn't sound right.</p>

     <button className="submit" disabled={!filled||busy||submitted} onClick={submit}>
      {submitted?<><Check size={15}/> Submitted</>:"Confirm & submit summary"}
     </button>

     <small>A clinician must verify all information. No diagnosis or treatment is provided.</small>
    </div>
   </aside>

  </main>:<main className="doctor">

   <div className="eyebrow">CLINICIAN WORKSPACE</div>
   <h1>Pre-consultation overview</h1>
   <p>Patient-submitted information, ready for review before the appointment.</p>

   {!records.length?<div className="empty">
    <h3>No submitted summaries yet</h3>
    <p>Complete an intake and submit the summary to see it here.</p>
   </div>:records.map(r=><article key={r.session_id}>

    <b>Demo patient</b>
    <small>Reference: {r.session_id.slice(0,14)}</small>

    {/* Permanent patient health profile */}
    <div className="record-section">
     <h3>Patient health profile</h3>

     <div className="record-grid">
      <div>
       <small>Allergies</small>
       <p>{r.profile?.allergies||"Not provided"}</p>
      </div>

      <div>
       <small>Existing conditions</small>
       <p>{r.profile?.conditions||"Not provided"}</p>
      </div>

      <div>
       <small>Current medications</small>
       <p>{r.profile?.medications||"Not provided"}</p>
      </div>

      <div>
       <small>Past medical or surgical history</small>
       <p>{r.profile?.past_history||"Not provided"}</p>
      </div>
     </div>
    </div>

    {/* Current visit information */}
    <div className="record-section visit-section">
     <h3>Current visit</h3>

     <div className="record-grid">
      {F.map(([k,l])=><div key={k}>
       <small>{l}</small>
       <p>{r.summary[k]||"Not provided"}</p>
      </div>)}
     </div>
    </div>

    <p className="privacy">Patient-reported information only. Verify directly with the patient.</p>
   </article>)}

  </main>}

  <footer>
   PreVisit · Hackathon prototype
   <span>Designed to help patients be heard.</span>
  </footer>
 </div>;
}
