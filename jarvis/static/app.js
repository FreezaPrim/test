/* JARVIS interface: chat, voice in/out, wake word, telemetry. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const root = document.documentElement;

  const S = {
    status: null, ws: null, busy: false, gotTokens: false, recording: false, speaking: false,
    error: false, attachments: [], followUntil: 0, current: null, currentRaw: "", currentTools: {},
    settings: loadSettings(),
  };

  function loadSettings() {
    try { return JSON.parse(localStorage.getItem("jarvis-settings")) || {}; } catch { return {}; }
  }
  function saveSettings() {
    try { localStorage.setItem("jarvis-settings", JSON.stringify(S.settings)); } catch { /* private mode */ }
  }

  // ------------------------------------------------------------------ state
  const LABELS = { idle: "STANDBY", listening: "LISTENING", thinking: "PROCESSING", speaking: "RESPONDING", error: "FAULT" };
  function refreshState() {
    let s = "idle";
    if (S.error) s = "error";
    else if (S.recording) s = "listening";
    else if (S.busy && !S.gotTokens) s = "thinking";
    else if (S.speaking || S.busy) s = "speaking";
    document.body.className = "state-" + s;
    $("#state-label").textContent = s === "idle" && $("#t-wake").checked ? `SAY "${wakeWord().toUpperCase()}"` : LABELS[s];
  }
  function flashError() { S.error = true; refreshState(); setTimeout(() => { S.error = false; refreshState(); }, 2500); }
  const wakeWord = () => (S.status && S.status.wake_word) || "jarvis";
  const title = () => (S.status && S.status.user_title) || "sir";

  function toast(text, kind = "") {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = text;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 6000);
  }

  // --------------------------------------------------------------- markdown
  function esc(t) { return t.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
  function md(t) {
    const blocks = [];
    let h = esc(t).replace(/```(\w*)\n?([\s\S]*?)(```|$)/g, (_, _l, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000`; });
    h = h.replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
      .replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, "$1<i>$2</i>")
      .replace(/\n/g, "<br>");
    return h.replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre>${blocks[i]}</pre>`);
  }

  // -------------------------------------------------------------------- log
  function addMsg(who, html, cls) {
    const el = document.createElement("div");
    el.className = "msg " + cls;
    el.innerHTML = `<span class="who">${who}</span><div class="body">${html}</div>`;
    $("#log").appendChild(el);
    scrollLog();
    return el;
  }
  function addProto(text, done = false) {
    const el = document.createElement("div");
    el.className = "proto" + (done ? " done" : "");
    el.textContent = text;
    $("#log").appendChild(el);
    scrollLog();
    return el;
  }
  const scrollLog = () => { const p = $(".panel.right"); p.scrollTop = p.scrollHeight; };
  function setCaption(t) { $("#caption").textContent = t.length > 240 ? "…" + t.slice(-240) : t; }

  // -------------------------------------------------------------------- TTS
  const Speaker = {
    buf: "", inCode: false, pending: 0, voice: null,
    enabled: () => $("#t-voice").checked && "speechSynthesis" in window,
    feed(t) { if (this.enabled()) { this.buf += t; this.process(false); } },
    flush() { if (this.enabled()) this.process(true); this.buf = ""; this.inCode = false; },
    process(final) {
      for (;;) {
        if (this.inCode) {
          const i = this.buf.indexOf("```");
          if (i < 0) { if (final) this.buf = ""; return; }
          this.buf = this.buf.slice(i + 3); this.inCode = false; continue;
        }
        const fence = this.buf.indexOf("```");
        const seg = fence >= 0 ? this.buf.slice(0, fence) : this.buf;
        const parts = seg.split(/(?<=[.!?…:;])\s+/);
        if (fence >= 0 || final) {
          parts.forEach((p) => this.say(p));
          if (fence >= 0) { this.buf = this.buf.slice(fence + 3); this.inCode = true; continue; }
          this.buf = ""; return;
        }
        parts.slice(0, -1).forEach((p) => this.say(p));
        this.buf = parts[parts.length - 1];
        return;
      }
    },
    clean(t) {
      return t.replace(/https?:\/\/\S+/g, "the link").replace(/[*_#>`~|]/g, "").replace(/\s+/g, " ").trim();
    },
    say(text) {
      text = this.clean(text);
      if (!text || !/[a-z0-9]/i.test(text)) return;
      const u = new SpeechSynthesisUtterance(text);
      if (this.voice) u.voice = this.voice;
      u.rate = +(S.settings.rate || 1.0);
      u.pitch = +(S.settings.pitch || 0.9);
      this.pending++;
      u.onstart = () => { S.speaking = true; refreshState(); };
      u.onend = u.onerror = () => {
        this.pending = Math.max(0, this.pending - 1);
        if (this.pending === 0) {
          S.speaking = false; refreshState();
          if ($("#t-wake").checked) S.followUntil = Date.now() + 7000; // carry on without the wake word
        }
      };
      speechSynthesis.speak(u);
    },
    cancel() { if ("speechSynthesis" in window) speechSynthesis.cancel(); this.pending = 0; this.buf = ""; this.inCode = false; S.speaking = false; refreshState(); },
  };

  const PREFERRED_VOICES = ["Daniel", "Arthur", "Microsoft Ryan", "Microsoft George", "Google UK English Male", "Oliver", "Thomas", "Microsoft Thomas", "en-GB"];
  function loadVoices() {
    if (!("speechSynthesis" in window)) return;
    const voices = speechSynthesis.getVoices();
    if (!voices.length) return;
    const sel = $("#s-voice");
    sel.innerHTML = voices.map((v, i) => `<option value="${i}">${esc(v.name)} (${v.lang})</option>`).join("");
    let pick = voices.findIndex((v) => v.name === S.settings.voice);
    if (pick < 0) {
      for (const want of PREFERRED_VOICES) {
        pick = voices.findIndex((v) => v.name.includes(want) || v.lang === want);
        if (pick >= 0) break;
      }
    }
    if (pick < 0) pick = Math.max(0, voices.findIndex((v) => v.lang.startsWith("en")));
    sel.value = pick;
    Speaker.voice = voices[pick];
  }

  // -------------------------------------------------------------- websocket
  function connect() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    S.ws = ws;
    ws.onopen = () => setLight("link", "on");
    ws.onclose = () => { setLight("link", "off"); S.busy = false; refreshState(); setTimeout(connect, 2000); };
    ws.onmessage = (e) => onServer(JSON.parse(e.data));
  }

  function onServer(m) {
    switch (m.type) {
      case "start":
        S.busy = true; S.gotTokens = false; S.currentRaw = "";
        S.current = addMsg("JARVIS", "", "ai");
        S.current.querySelector(".body").classList.add("cursor");
        setCaption(""); setSendMode(true); refreshState();
        break;
      case "token":
        if (!S.current) break;
        S.gotTokens = true; S.currentRaw += m.text;
        S.current.querySelector(".body").innerHTML = md(S.currentRaw);
        setCaption(S.currentRaw.replace(/```[\s\S]*?(```|$)/g, " [code] "));
        Speaker.feed(m.text); scrollLog(); refreshState();
        break;
      case "tool_start": {
        const args = Object.values(m.args || {}).map((v) => JSON.stringify(v)).join(", ");
        S.currentTools[m.name] = addProto(`▸ PROTOCOL // ${m.name}(${args.slice(0, 80)})`);
        highlightProtocol(m.name, true);
        S.gotTokens = false; refreshState();
        // keep the reply bubble below the protocol lines
        if (S.current) $("#log").appendChild(S.current);
        break;
      }
      case "tool_end": {
        const el = S.currentTools[m.name];
        if (el) { el.textContent = `✓ ${m.name} complete`; el.classList.add("done"); }
        highlightProtocol(m.name, false);
        break;
      }
      case "done":
        if (S.current) {
          const body = S.current.querySelector(".body");
          body.classList.remove("cursor");
          if (m.cancelled && !S.currentRaw) body.textContent = "— interrupted —";
        }
        Speaker.flush();
        S.busy = false; S.current = null; S.currentTools = {};
        setSendMode(false); refreshState();
        break;
      case "error":
        if (S.current) S.current.remove();
        addMsg("SYSTEM FAULT", esc(m.text), "error");
        Speaker.say(`I'm afraid I've hit a problem, ${title()}.`);
        S.busy = false; S.current = null; setSendMode(false); flashError();
        break;
      case "notify":
        addMsg("JARVIS", md(m.text), "ai");
        toast(m.text); Speaker.say(m.text);
        break;
      case "reset_ok":
        $("#log").innerHTML = ""; setCaption("");
        break;
    }
  }

  function send(text) {
    text = (text || "").trim();
    if (!text) return;
    if (!S.ws || S.ws.readyState !== WebSocket.OPEN) { toast("Interface link offline - is server.py running?", "warn"); return; }
    if (S.busy) S.ws.send(JSON.stringify({ type: "stop" }));
    Speaker.cancel();
    const imgs = S.attachments.map((a) => a.data);
    const preview = S.attachments.map((a) => `<img src="${a.url}" alt="">`).join("");
    addMsg((title() || "you").toUpperCase(), md(text) + preview, "user");
    S.ws.send(JSON.stringify({ type: "chat", text, images: imgs }));
    S.attachments = []; renderAttachments();
    $("#input").value = "";
  }

  function setSendMode(stop) {
    const b = $("#btn-send");
    b.textContent = stop ? "STOP" : "SEND";
    b.classList.toggle("stop", stop);
  }

  function highlightProtocol(name, on) {
    document.querySelectorAll("#protocols li").forEach((li) => { if (li.dataset.name === name) li.classList.toggle("active", on); });
  }
  function setLight(id, cls) { $("#light-" + id).className = "light " + cls; }

  // ------------------------------------------------------------ microphone
  const Mic = { stream: null, ctx: null, analyser: null, data: null, level: 0 };

  async function ensureMic() {
    if (Mic.stream) return true;
    try {
      Mic.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) {
      toast("Microphone access was denied.", "warn");
      return false;
    }
    Mic.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = Mic.ctx.createMediaStreamSource(Mic.stream);
    Mic.analyser = Mic.ctx.createAnalyser();
    Mic.analyser.fftSize = 1024;
    Mic.data = new Float32Array(Mic.analyser.fftSize);
    src.connect(Mic.analyser);
    return true;
  }
  function micRms() {
    if (!Mic.analyser) return 0;
    Mic.analyser.getFloatTimeDomainData(Mic.data);
    let sum = 0;
    for (let i = 0; i < Mic.data.length; i++) sum += Mic.data[i] * Mic.data[i];
    return Math.sqrt(sum / Mic.data.length);
  }

  // Record a clip with MediaRecorder and send it to local Whisper.
  function makeRecorder() {
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t));
    const rec = new MediaRecorder(Mic.stream, mime ? { mimeType: mime } : undefined);
    const chunks = [];
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.done = new Promise((res) => { rec.onstop = () => res(new Blob(chunks, { type: rec.mimeType })); });
    rec.start();
    return rec;
  }
  async function whisper(blob) {
    const r = await fetch("/api/transcribe", { method: "POST", body: blob, headers: { "Content-Type": blob.type || "application/octet-stream" } });
    if (!r.ok) throw new Error(await r.text());
    return (await r.json()).text || "";
  }
  const BrowserSR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const useWhisper = () => S.status && S.status.stt === "whisper";

  // ---- push to talk
  const PTT = { rec: null, sr: null };
  async function startPTT() {
    if (S.recording) return;
    Speaker.cancel();
    if (S.busy && S.ws) S.ws.send(JSON.stringify({ type: "stop" }));
    if (useWhisper()) {
      if (!(await ensureMic())) return;
      PTT.rec = makeRecorder();
    } else if (BrowserSR) {
      const sr = new BrowserSR();
      sr.lang = "en-GB"; sr.interimResults = true; sr.continuous = true;
      let finalText = "";
      sr.onresult = (e) => {
        let interim = "";
        for (let i = e.resultIndex; i < e.results.length; i++) {
          if (e.results[i].isFinal) finalText += e.results[i][0].transcript; else interim += e.results[i][0].transcript;
        }
        $("#input").value = finalText + interim;
      };
      sr.onend = () => { if (PTT.sr === sr) { PTT.sr = null; send($("#input").value); stopPTTVisual(); } };
      sr.start(); PTT.sr = sr;
      ensureMic();
    } else {
      toast("No speech recognition available. Install faster-whisper (see README).", "warn");
      return;
    }
    S.recording = true; $("#btn-mic").classList.add("rec"); refreshState();
  }
  async function stopPTT() {
    if (!S.recording) return;
    if (PTT.rec) {
      const rec = PTT.rec; PTT.rec = null;
      rec.stop(); stopPTTVisual();
      S.busy = true; S.gotTokens = false; refreshState();
      try {
        const text = await whisper(await rec.done);
        S.busy = false; refreshState();
        if (text) send(text); else toast("I didn't catch that.");
      } catch (e) { S.busy = false; refreshState(); toast("Transcription failed: " + e.message, "warn"); }
    } else if (PTT.sr) {
      PTT.sr.stop(); // onend sends the text
    }
  }
  function stopPTTVisual() { S.recording = false; $("#btn-mic").classList.remove("rec"); refreshState(); }

  // ---- hands-free wake word
  const Wake = { on: false, timer: null, rec: null, voiceStart: 0, lastVoice: 0, noise: 0.01, sr: null };

  async function setWake(on) {
    Wake.on = on;
    if (!on) {
      clearInterval(Wake.timer); Wake.timer = null;
      if (Wake.rec) { Wake.rec.stop(); Wake.rec = null; }
      if (Wake.sr) { const sr = Wake.sr; Wake.sr = null; sr.stop(); }
      refreshState(); return;
    }
    if (useWhisper()) {
      if (!(await ensureMic())) { $("#t-wake").checked = false; return; }
      Wake.timer = setInterval(vadTick, 50);
    } else if (BrowserSR) {
      startWakeSR();
    } else {
      toast("Wake word needs speech recognition (install faster-whisper).", "warn");
      $("#t-wake").checked = false; Wake.on = false;
    }
    toast(`Listening for "${wakeWord()}"…`);
    refreshState();
  }

  function vadTick() {
    if (S.speaking || S.recording || (S.busy && !Wake.rec)) return; // don't listen to ourselves
    const rms = micRms();
    const now = performance.now();
    const threshold = Math.max(0.015, Wake.noise * 3.2);
    const voiced = rms > threshold;
    if (!Wake.rec) {
      if (!voiced) { Wake.noise = Wake.noise * 0.97 + rms * 0.03; return; }
      Wake.rec = makeRecorder(); Wake.voiceStart = Wake.lastVoice = now;
      return;
    }
    if (voiced) Wake.lastVoice = now;
    const silentFor = now - Wake.lastVoice, length = now - Wake.voiceStart;
    if (silentFor > 900 || length > 15000) {
      const rec = Wake.rec; Wake.rec = null; rec.stop();
      if (Wake.lastVoice - Wake.voiceStart < 350) return; // a click or a cough
      rec.done.then(whisper).then(onHeard).catch(() => {});
    }
  }

  function startWakeSR() {
    const sr = new BrowserSR();
    sr.lang = "en-GB"; sr.continuous = true; sr.interimResults = false;
    sr.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal && !S.speaking) onHeard(e.results[i][0].transcript);
    };
    sr.onend = () => { if (Wake.sr === sr) setTimeout(() => Wake.on && startWakeSR(), 300); };
    sr.start(); Wake.sr = sr;
  }

  function onHeard(text) {
    text = (text || "").trim();
    if (!text || !Wake.on) return;
    const w = wakeWord().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`(^|\\W)(hey|ok|okay|hi)?\\W*${w}\\b[\\s,.!?]*`, "i");
    if (re.test(text)) {
      const rest = text.replace(re, " ").replace(/^[\s,.!?]+|[\s,]+$/g, "");
      if (rest.replace(/\W/g, "").length > 1) send(rest);
      else { Speaker.say(`Yes, ${title()}?`); S.followUntil = Date.now() + 9000; }
    } else if (Date.now() < S.followUntil) {
      send(text);
    }
  }

  // ------------------------------------------------------------ animation
  function animate() {
    let target = 0;
    if (S.recording || (Wake.rec && Wake.on)) target = Math.min(1, micRms() * 9);
    else if (S.speaking) target = 0.35 + 0.35 * Math.abs(Math.sin(performance.now() / 110)) * Math.random();
    else if (S.busy) target = 0.15 + 0.1 * Math.sin(performance.now() / 200);
    Mic.level += (target - Mic.level) * 0.3;
    root.style.setProperty("--level", Mic.level.toFixed(3));
    requestAnimationFrame(animate);
  }

  // ------------------------------------------------------------ telemetry
  const cpuHistory = [];
  async function pollSystem() {
    try {
      const d = await (await fetch("/api/system")).json();
      setMeter("cpu", d.cpu); setMeter("ram", d.ram); setMeter("disk", d.disk);
      setMeter("battery", d.battery, d.battery == null ? "AC" : `${d.battery}%${d.plugged ? "⚡" : ""}`, true);
      $("#f-os").textContent = d.os;
      $("#f-uptime").textContent = `${d.uptime_h} h`;
      $("#f-ram").textContent = `${d.ram_used_gb} / ${d.ram_total_gb} GB`;
      cpuHistory.push(d.cpu); if (cpuHistory.length > 60) cpuHistory.shift();
      drawGraph();
    } catch { /* server restarting */ }
  }
  function setMeter(key, value, label, invert = false) {
    const m = document.querySelector(`.meter[data-key="${key}"]`);
    const v = value == null ? 100 : value;
    m.querySelector("i").style.width = v + "%";
    m.querySelector("b").textContent = label || `${Math.round(v)}%`;
    m.classList.toggle("hot", invert ? v < 20 : v > 85);
  }
  function drawGraph() {
    const c = $("#cpu-graph"), g = c.getContext("2d");
    const css = getComputedStyle(root).getPropertyValue("--accent").trim() || "#35d6ff";
    g.clearRect(0, 0, c.width, c.height);
    g.strokeStyle = "rgba(53,214,255,.12)";
    for (let y = 0; y < c.height; y += 14) { g.beginPath(); g.moveTo(0, y); g.lineTo(c.width, y); g.stroke(); }
    if (cpuHistory.length < 2) return;
    g.beginPath();
    cpuHistory.forEach((v, i) => {
      const x = (i / 59) * c.width, y = c.height - (v / 100) * (c.height - 4) - 2;
      i ? g.lineTo(x, y) : g.moveTo(x, y);
    });
    g.strokeStyle = css; g.lineWidth = 1.5; g.shadowColor = css; g.shadowBlur = 6; g.stroke(); g.shadowBlur = 0;
  }
  function tickClock() {
    const now = new Date();
    $("#clock-time").textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    $("#clock-date").textContent = now.toLocaleDateString([], { weekday: "short", day: "2-digit", month: "short", year: "numeric" }).toUpperCase();
  }

  // ---------------------------------------------------------- attachments
  function addFiles(files) {
    [...files].filter((f) => f.type.startsWith("image/")).slice(0, 4).forEach((f) => {
      const r = new FileReader();
      r.onload = () => { S.attachments.push({ url: r.result, data: r.result.split(",")[1] }); renderAttachments(); };
      r.readAsDataURL(f);
    });
  }
  function renderAttachments() {
    const box = $("#attachments");
    box.innerHTML = "";
    S.attachments.forEach((a, i) => {
      const chip = document.createElement("div");
      chip.className = "chip";
      chip.innerHTML = `<img src="${a.url}" alt="attachment"><button type="button" title="Remove">×</button>`;
      chip.querySelector("button").onclick = () => { S.attachments.splice(i, 1); renderAttachments(); };
      box.appendChild(chip);
    });
  }

  // ------------------------------------------------------------- startup
  async function fetchStatus() {
    try {
      S.status = await (await fetch("/api/status")).json();
    } catch { S.status = null; }
    const st = S.status;
    if (!st) { setLight("core", "off"); return; }
    setLight("core", st.llm.online ? (st.llm.model_ready ? "on" : "warn") : "off");
    setLight("ear", st.stt === "whisper" ? "on" : BrowserSR ? "warn" : "off");
    $("#f-model").textContent = st.llm.model;
    $("#f-stt").textContent = st.stt === "whisper" ? "WHISPER (LOCAL)" : BrowserSR ? "BROWSER" : "NONE";
    $("#wake-word").textContent = st.wake_word.toUpperCase();
    $("#protocols").innerHTML = st.tools.map((t) => `<li data-name="${t}">${t}</li>`).join("");
  }

  function greeting() {
    const h = new Date().getHours();
    const part = h < 5 ? "evening" : h < 12 ? "morning" : h < 18 ? "afternoon" : "evening";
    const st = S.status;
    let line = `Good ${part}, ${title()}. All systems are online.`;
    if (!st) line = `Good ${part}, ${title()}. I can't reach my own server, which is rather awkward.`;
    else if (!st.llm.online) line = `Good ${part}, ${title()}. I'm unable to reach my neural core. Please start Ollama.`;
    else if (!st.llm.model_ready) line = `Good ${part}, ${title()}. The model ${st.llm.model} isn't installed yet. Run: ollama pull ${st.llm.model}`;
    addMsg("JARVIS", esc(line), "ai");
    setCaption(line);
    Speaker.say(line);
  }

  async function boot() {
    const lines = [
      "> Initializing neural interface .............. OK",
      "> Loading language core (Gemma) .............. ",
      "> Calibrating audio subsystems ............... ",
      "> Establishing secure local link ............. OK",
      "> Running diagnostics ........................ OK",
    ];
    const log = $("#boot-log");
    const statusPromise = fetchStatus();
    for (let i = 0; i < lines.length; i++) {
      log.textContent += lines[i];
      if (i === 1) { await statusPromise; log.textContent += S.status?.llm.model_ready ? "OK" : "WARNING"; }
      if (i === 2) log.textContent += S.status?.stt === "whisper" ? "OK (offline)" : "OK (browser)";
      log.textContent += "\n";
      await new Promise((r) => setTimeout(r, 280));
    }
    log.textContent += "\nAll systems nominal.";
    $("#boot-btn").classList.remove("hidden");
    $("#boot-btn").focus();
  }

  function wire() {
    $("#boot-btn").onclick = () => {
      $("#boot").classList.add("fade");
      setTimeout(() => $("#boot").remove(), 900);
      greeting();
      $("#input").focus();
    };
    $("#chat-form").onsubmit = (e) => {
      e.preventDefault();
      if (S.busy && !$("#input").value.trim()) { S.ws.send(JSON.stringify({ type: "stop" })); Speaker.cancel(); return; }
      send($("#input").value);
    };
    const mic = $("#btn-mic");
    mic.onclick = () => (S.recording ? stopPTT() : startPTT());
    $("#btn-attach").onclick = () => $("#file").click();
    $("#file").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
    $("#input").addEventListener("paste", (e) => addFiles([...e.clipboardData.files]));
    document.addEventListener("dragover", (e) => e.preventDefault());
    document.addEventListener("drop", (e) => { e.preventDefault(); addFiles(e.dataTransfer.files); });
    $("#btn-clear").onclick = () => S.ws && S.ws.send(JSON.stringify({ type: "reset" }));
    $("#t-wake").onchange = (e) => setWake(e.target.checked);
    $("#t-voice").onchange = (e) => { if (!e.target.checked) Speaker.cancel(); };

    // Hold SPACE (outside the text box) to talk; ESC to interrupt.
    const typing = () => ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName) || $("#settings").open;
    document.addEventListener("keydown", (e) => {
      if (e.code === "Space" && !e.repeat && !typing() && !document.getElementById("boot")) { e.preventDefault(); startPTT(); }
      if (e.key === "Escape") { Speaker.cancel(); if (S.busy && S.ws) S.ws.send(JSON.stringify({ type: "stop" })); }
    });
    document.addEventListener("keyup", (e) => { if (e.code === "Space" && S.recording && !typing()) { e.preventDefault(); stopPTT(); } });

    // Settings
    const dlg = $("#settings");
    $("#btn-settings").onclick = () => { loadVoices(); dlg.showModal(); };
    $("#s-rate").value = S.settings.rate || 1.0;
    $("#s-pitch").value = S.settings.pitch || 0.9;
    $("#s-voice").onchange = (e) => {
      Speaker.voice = speechSynthesis.getVoices()[+e.target.value];
      S.settings.voice = Speaker.voice?.name; saveSettings();
    };
    $("#s-rate").oninput = (e) => { S.settings.rate = e.target.value; saveSettings(); };
    $("#s-pitch").oninput = (e) => { S.settings.pitch = e.target.value; saveSettings(); };
    $("#s-test").onclick = () => { Speaker.cancel(); Speaker.say(`At your service, ${title()}.`); };
    if ("speechSynthesis" in window) { speechSynthesis.onvoiceschanged = loadVoices; loadVoices(); }
  }

  wire();
  connect();
  boot();
  tickClock(); setInterval(tickClock, 1000);
  pollSystem(); setInterval(pollSystem, 2000);
  setInterval(fetchStatus, 15000);
  requestAnimationFrame(animate);
  refreshState();
})();
