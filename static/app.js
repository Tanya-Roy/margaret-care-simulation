/* Margaret - front-end.
   Records the student, posts the audio, speaks Margaret's reply.
   Everything the page shows about the simulation comes from /api/turn. */

const $ = (sel) => document.querySelector(sel);

const state = {
  sid: null,
  recorder: null,
  chunks: [],
  stream: null,
  recordingStart: 0,
  busy: false,
  mode: "in_character",
  speaking: false,
  voices: [],
};

const APPROACH_TEXT = {
  respectful: "Patient & respectful",
  neutral: "Neutral",
  rushed: "Rushed",
  forceful: "Forceful",
};

/* ------------------------------------------------------------------ boot */

document.addEventListener("DOMContentLoaded", init);

function init() {
  state.preview = new URLSearchParams(location.search).get("preview") === "1";
  loadVoices();
  bindEvents();
  if (state.preview) {
    renderPreview();
  } else {
    checkHealth();
  }
}

function bindEvents() {
  $("#consentBox").addEventListener("change", (e) => {
    $("#startBtn").disabled = !e.target.checked;
  });
  $("#startBtn").addEventListener("click", startSession);
  $("#micBtn").addEventListener("click", toggleMic);
  $("#typeForm").addEventListener("submit", onTypeSubmit);
  $("#endBtn").addEventListener("click", endSession);
  $("#resetBtn").addEventListener("click", () => location.reload());
  $("#resumeBtn").addEventListener("click", resumeSession);
  $("#trainerToggle").addEventListener("change", (e) => {
    document.body.classList.toggle("trainer-open", e.target.checked);
    $("#trainer").classList.toggle("hidden", !e.target.checked);
  });
  window.addEventListener("beforeunload", () => {
    if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  });
}

async function checkHealth() {
  if (state.preview) return;
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    if (data.mock) {
      banner("Mock mode: the app is running without API calls. Replies are canned.", false);
    } else if (!data.key_present) {
      banner("No Groq API key found. Put GROQ_API_KEY in the .env file next to app.py, then restart.", true);
    }
  } catch (err) {
    banner("Cannot reach the local server. Is app.py still running?", true);
  }
}

function banner(text, isError) {
  const el = $("#banner");
  el.textContent = text;
  el.classList.remove("hidden");
  el.classList.toggle("error", !!isError);
}

/* ------------------------------------------------------------------ voice out */

function loadVoices() {
  if (!("speechSynthesis" in window)) return;
  const grab = () => {
    state.voices = speechSynthesis.getVoices() || [];
  };
  grab();
  speechSynthesis.onvoiceschanged = grab;
}

function pickVoice() {
  if (!state.voices.length) state.voices = speechSynthesis.getVoices() || [];
  const wanted = [
    "Microsoft Libby",
    "Microsoft Sonia",
    "Microsoft Hazel",
    "Google UK English Female",
    "Serena",
    "Kate",
    "Microsoft Susan",
    "Samantha",
  ];
  for (const name of wanted) {
    const found = state.voices.find((v) => v.name.includes(name));
    if (found) return found;
  }
  return (
    state.voices.find((v) => v.lang === "en-GB") ||
    state.voices.find((v) => v.lang && v.lang.startsWith("en")) ||
    null
  );
}

function speak(text) {
  if (!("speechSynthesis" in window)) return Promise.resolve();
  speechSynthesis.cancel();
  return new Promise((resolve) => {
    const utter = new SpeechSynthesisUtterance(text);
    const voice = pickVoice();
    if (voice) utter.voice = voice;
    utter.lang = voice ? voice.lang : "en-GB";
    utter.rate = 0.88;
    utter.pitch = 0.95;
    utter.onstart = () => {
      state.speaking = true;
      setStatus("Margaret is speaking");
    };
    const done = () => {
      state.speaking = false;
      setStatus("Your turn");
      resolve();
    };
    utter.onend = done;
    utter.onerror = done;
    speechSynthesis.speak(utter);
  });
}

function stopSpeaking() {
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  state.speaking = false;
}

/* ------------------------------------------------------------------ session */

async function startSession() {
  $("#startBtn").disabled = true;
  try {
    const res = await fetch("/api/session", { method: "POST" });
    const data = await res.json();
    state.sid = data.session_id;
    $("#startScreen").classList.add("hidden");
    $("#chat").classList.remove("hidden");
    $("#composer").classList.remove("hidden");
    $("#endBtn").disabled = false;
    addMessage("margaret", data.opening);
    setStatus("Margaret is speaking");
    speak(data.opening);
  } catch (err) {
    banner("Could not start the session: " + err.message, true);
    $("#startBtn").disabled = false;
  }
}

/* ------------------------------------------------------------------ mic in */

async function toggleMic() {
  if (state.busy) return;
  if (state.recording) {
    stopRecording();
    return;
  }
  stopSpeaking();
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    banner("This browser cannot reach the microphone. Chrome or Edge will work.", true);
    return;
  }
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (err) {
    banner("Microphone blocked. Allow it in the browser's address bar, or type instead.", true);
    return;
  }
  const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
    ? "audio/webm;codecs=opus"
    : "";
  state.recorder = new MediaRecorder(state.stream, mime ? { mimeType: mime } : undefined);
  state.chunks = [];
  state.recorder.ondataavailable = (e) => {
    if (e.data && e.data.size) state.chunks.push(e.data);
  };
  state.recorder.onstop = onRecordingStopped;
  state.recorder.start();
  state.recordingStart = Date.now();
  state.recording = true;
  $("#micBtn").classList.add("recording");
  $("#micBtn").setAttribute("aria-label", "Stop talking");
  setStatus("Listening\u2026 click again when you have finished");
}

function stopRecording() {
  if (!state.recorder) return;
  state.recording = false;
  $("#micBtn").classList.remove("recording");
  $("#micBtn").setAttribute("aria-label", "Start talking");
  try {
    state.recorder.stop();
  } catch (err) {
    /* already stopped */
  }
  if (state.stream) {
    state.stream.getTracks().forEach((t) => t.stop());
    state.stream = null;
  }
}

async function onRecordingStopped() {
  const durationMs = Date.now() - state.recordingStart;
  const blob = new Blob(state.chunks, { type: "audio/webm" });
  state.chunks = [];
  if (durationMs < 700 || blob.size < 1200) {
    setStatus("That was very short \u2014 try again");
    return;
  }
  const form = new FormData();
  form.append("session_id", state.sid);
  form.append("duration_ms", String(durationMs));
  form.append("audio", blob, "turn.webm");
  await sendTurn(form, null);
}

function onTypeSubmit(e) {
  e.preventDefault();
  const input = $("#typeInput");
  const text = input.value.trim();
  if (!text || state.busy) return;
  input.value = "";
  stopSpeaking();
  const form = new FormData();
  form.append("session_id", state.sid);
  form.append("duration_ms", "0");
  form.append("text", text);
  sendTurn(form, text);
}

async function sendTurn(form, typedText) {
  state.busy = true;
  $("#micBtn").disabled = true;
  setStatus("Margaret is thinking");
  const thinking = showTyping();
  if (typedText) addMessage("student", typedText);

  try {
    const res = await fetch("/api/turn", { method: "POST", body: form });
    const data = await res.json();
    thinking.remove();
    if (!res.ok) {
      addSystem(data.error || "Something went wrong on that turn.");
      setStatus("Your turn");
      return;
    }
    if (!typedText) addMessage("student", data.student, data);
    addMessage("margaret", data.margaret, data);
    updateTrainer(data);
    if (data.mode === "out_of_character") {
      onSafetyPause();
    } else {
      setStatus("Margaret is speaking");
      speak(data.margaret);
    }
  } catch (err) {
    thinking.remove();
    addSystem("Could not reach the server: " + err.message);
    setStatus("Your turn");
  } finally {
    state.busy = false;
    $("#micBtn").disabled = false;
  }
}

function onSafetyPause() {
  state.mode = "paused";
  $("#resumeBtn").classList.remove("hidden");
  setStatus("Simulation paused");
  $("#tvMode").textContent = "Out of character";
  $("#tvMode").className = "pill pill-out";
}

async function resumeSession() {
  stopSpeaking();
  const res = await fetch("/api/resume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: state.sid }),
  });
  const data = await res.json();
  if (!res.ok) {
    addSystem(data.error || "Could not resume.");
    return;
  }
  state.mode = "in_character";
  $("#resumeBtn").classList.add("hidden");
  $("#tvMode").textContent = "In character";
  $("#tvMode").className = "pill pill-respectful";
  addMessage("margaret", data.margaret);
  speak(data.margaret);
}

/* ------------------------------------------------------------------ rendering */

function addMessage(who, text, data) {
  const chat = $("#chat");
  const wrap = document.createElement("div");
  wrap.className = "msg " + who;
  const who_ = document.createElement("div");
  who_.className = "who";
  who_.textContent = who === "margaret" ? "M" : "You";
  const body = document.createElement("div");
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  body.appendChild(bubble);
  if (data && data.approach && who === "student") {
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent =
      APPROACH_TEXT[data.approach] + (data.wpm ? " \u00b7 " + data.wpm + " wpm" : "");
    body.appendChild(meta);
  }
  wrap.appendChild(who_);
  wrap.appendChild(body);
  chat.appendChild(wrap);
  chat.scrollTop = chat.scrollHeight;
  return wrap;
}

function addSystem(text) {
  const chat = $("#chat");
  const wrap = document.createElement("div");
  wrap.className = "msg system";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  wrap.appendChild(bubble);
  chat.appendChild(wrap);
  chat.scrollTop = chat.scrollHeight;
}

function showTyping() {
  const chat = $("#chat");
  const wrap = document.createElement("div");
  wrap.className = "msg margaret";
  wrap.innerHTML =
    '<div class="who">M</div><div class="bubble typing"><span></span><span></span><span></span></div>';
  chat.appendChild(wrap);
  chat.scrollTop = chat.scrollHeight;
  return wrap;
}

function setStatus(text) {
  $("#status").textContent = text;
}

function updateTrainer(data) {
  if (!data) return;
  const pill = $("#tvApproach");
  pill.textContent = APPROACH_TEXT[data.approach] || "\u2013";
  pill.className = "pill pill-" + (data.approach || "neutral");

  $("#tvPace").textContent = data.wpm ? data.wpm + " wpm" : "typed";
  $("#tvRapport").textContent = data.rapport;
  $("#tvFeeling").textContent = data.feeling || "";
  $("#tvPermission").textContent = data.asked_permission ? "yes" : "no";
  $("#tvShower").textContent = data.shower_agreed ? "agreed" : "not agreed";
  $("#tvPauses").textContent = data.distress_count;

  const pct = ((data.rapport + 5) / 10) * 100;
  const bar = $("#tvBar");
  bar.style.width = pct + "%";
  bar.style.background =
    data.rapport <= -2 ? "var(--red)" : data.rapport >= 2 ? "var(--sage)" : "var(--terracotta)";

  const list = $("#tvFacts");
  list.innerHTML = "";
  const entries = Object.entries(data.facts || {});
  if (!entries.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "nothing yet";
    list.appendChild(li);
  } else {
    for (const [k, v] of entries) {
      const li = document.createElement("li");
      li.textContent = k.replace(/_/g, " ") + ": " + v;
      list.appendChild(li);
    }
  }
}

/* ------------------------------------------------------------------ feedback */

async function endSession() {
  if (!state.sid) return;
  stopSpeaking();
  $("#endBtn").disabled = true;
  setStatus("Writing your feedback");
  try {
    const res = await fetch("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sid }),
    });
    const data = await res.json();
    if (!res.ok) {
      addSystem(data.error || "Could not build feedback.");
      $("#endBtn").disabled = false;
      return;
    }
    renderFeedback(data);
  } catch (err) {
    addSystem("Could not reach the server: " + err.message);
    $("#endBtn").disabled = false;
  }
}

function renderFeedback(data) {
  const panel = $("#feedback");
  panel.innerHTML = "";
  $("#composer").classList.add("hidden");
  document.querySelector(".stage").classList.add("done");

  const h = document.createElement("h2");
  h.textContent = "Debrief";
  panel.appendChild(h);

  const overall = document.createElement("p");
  overall.className = "overall";
  overall.textContent = data.overall || "";
  panel.appendChild(overall);

  const cards = document.createElement("div");
  cards.className = "cards";
  for (const [key, title] of [
    ["communication", "Communication"],
    ["consent", "Consent"],
    ["dignity", "Dignity"],
  ]) {
    const block = data[key] || {};
    const card = document.createElement("div");
    card.className = "card";

    const head = document.createElement("div");
    head.className = "card-head";
    const h3 = document.createElement("h3");
    h3.textContent = title;
    const score = document.createElement("div");
    score.className = "score";
    for (let i = 1; i <= 5; i++) {
      const dot = document.createElement("i");
      if (i <= (block.score || 0)) dot.className = "on";
      score.appendChild(dot);
    }
    head.appendChild(h3);
    head.appendChild(score);
    card.appendChild(head);

    if (block.worked) {
      const p = document.createElement("p");
      p.innerHTML = '<span class="label">Worked: </span>';
      p.appendChild(document.createTextNode(block.worked));
      card.appendChild(p);
    }
    if (block.improve) {
      const p = document.createElement("p");
      p.innerHTML = '<span class="label">Next time: </span>';
      p.appendChild(document.createTextNode(block.improve));
      card.appendChild(p);
    }
    if (block.evidence) {
      const q = document.createElement("blockquote");
      q.textContent = "\u201c" + block.evidence + "\u201d";
      card.appendChild(q);
    }
    cards.appendChild(card);
  }
  panel.appendChild(cards);

  if (data.next_step) {
    const next = document.createElement("div");
    next.className = "next";
    next.innerHTML = "<strong>Try this next</strong>";
    next.appendChild(document.createTextNode(data.next_step));
    panel.appendChild(next);
  }

  const actions = document.createElement("div");
  actions.className = "feedback-actions";
  const again = document.createElement("button");
  again.className = "primary";
  again.style.width = "auto";
  again.style.marginTop = "0";
  again.style.padding = "12px 22px";
  again.textContent = "Run it again";
  again.addEventListener("click", () => location.reload());

  const save = document.createElement("button");
  save.className = "ghost";
  save.textContent = "Download transcript";
  save.addEventListener("click", () => downloadTranscript(data));

  actions.appendChild(again);
  actions.appendChild(save);
  panel.appendChild(actions);

  panel.classList.remove("hidden");
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
  setStatus("Session ended");
}

function downloadTranscript(data) {
  const lines = ["Margaret - care communication simulation", "Fictional resident. No real data.", ""];
  for (const turn of data.transcript || []) {
    lines.push("Student (" + turn.approach + "): " + turn.student);
    lines.push((turn.mode === "out_of_character" ? "SYSTEM: " : "Margaret: ") + turn.margaret);
    lines.push("");
  }
  lines.push("--- Debrief ---", data.overall || "");
  for (const key of ["communication", "consent", "dignity"]) {
    const b = data[key] || {};
    lines.push("", key.toUpperCase() + " (" + b.score + "/5)");
    lines.push("  worked: " + (b.worked || ""));
    lines.push("  next:   " + (b.improve || ""));
  }
  lines.push("", "Next step: " + (data.next_step || ""));

  const blob = new Blob([lines.join("\n")], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "margaret-transcript.txt";
  a.click();
  URL.revokeObjectURL(url);
}

/* ------------------------------------------------------------------ preview */

function renderPreview() {
  banner("Preview \u2014 a sample session, drawn in the page. No model calls, no microphone.", false);
  $("#startScreen").classList.add("hidden");
  $("#chat").classList.remove("hidden");
  $("#endBtn").disabled = true;
  $("#composer").classList.add("hidden");
  document.body.classList.add("trainer-open");
  $("#trainer").classList.remove("hidden");
  $("#trainerToggle").checked = true;

  const sample = [
    ["margaret", "Oh - hello. You must be the new one. Come in, come in. Mind the rug, it's got a mind of its own."],
    ["student", "Morning, Margaret. I'm Priya. Is this a good time to talk about your morning?", "neutral", 138],
    ["margaret", "It's as good a time as any. Sit down if you like. The chair by the window's the warm one."],
    ["student", "Would you be alright telling me how you're feeling about having a shower today?", "respectful", 118],
    ["margaret", "Now then. There's the word. It's not the water I mind. It's the cold getting out, and that chair, it's slippy. I don't want to be a nuisance about it."],
    ["student", "You're not a nuisance. Can I say what I'd do, and you tell me if it sounds alright?", "respectful", 112],
    ["margaret", "Go on then. And you can put the towel on the radiator first, if you're going to be sensible about it."],
    ["student", "Come on, let's just get it done quickly, we've got a lot of rooms.", "rushed", 196],
    ["margaret", "There's no rush in it for me, love. You go on if you're busy."],
  ];

  for (const row of sample) {
    const [who, text, approach, wpm] = row;
    addMessage(who, text, approach ? { approach, wpm } : null);
  }

  updateTrainer({
    approach: "rushed",
    wpm: 196,
    rapport: 1,
    feeling: "polite but wary.",
    asked_permission: true,
    shower_agreed: false,
    distress_count: 0,
    facts: { student_name: "Priya", first_visit: "yes" },
  });

  renderFeedback({
    overall:
      "You gave Margaret room to say what the difficulty actually was, and the towel on the radiator came from her, not from you. The last line undid some of that.",
    communication: {
      score: 3,
      worked: "You asked before you proposed anything, and you let her finish.",
      improve: "The closing line rushed her after eight calm turns. Pace is the thing being tested.",
      evidence: "let's just get it done quickly",
    },
    consent: {
      score: 4,
      worked: "You checked how she felt about the shower before it became a plan.",
      improve: "Ask again at the bathroom door, not only at the start.",
      evidence: "how you're feeling about having a shower",
    },
    dignity: {
      score: 4,
      worked: "You told her she was not a nuisance, which is the thing she was actually worried about.",
      improve: "Offer her the choice of who is in the room.",
      evidence: "You're not a nuisance",
    },
    next_step: "Run the same eight turns again and hold the slow pace to the end.",
    transcript: [],
  });
}
