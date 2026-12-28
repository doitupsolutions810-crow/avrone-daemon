(function () {
"use strict";
var $ = function (s) { return document.querySelector(s); };
const agents = window.AVRONE_AGENT_INDEX || Object.create(null);
var state = { profiles: [], baseSets: {}, profileId: "", editingProfileId: "", threadId: "",
  busy: false, voiceMode: false, speaking: false, recognition: null,
  voiceStatus: { elevenlabs: false }, notifications: false, activeAudio: null, eventSocket: null };

function make(tag, cls, text) {
  var el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}
function requestHeaders(extra) {
  var token = $("#access-token").value || sessionStorage.getItem("avrone_studio_token") || "";
  var result = Object.assign({}, extra || {});
  if (token) result["X-Admin-Token"] = token;
  return result;
}
async function api(path, options) {
  options = options || {};
  var response = await fetch(path, Object.assign({}, options, { headers: requestHeaders(options.headers || {}) }));
  var type = response.headers.get("content-type") || "";
  var data = type.indexOf("application/json") >= 0 ? await response.json() : await response.text();
  if (!response.ok) {
    var reason = data && typeof data === "object" ? (data.detail || data.error) : data;
    throw new Error(reason || ("Request failed (" + response.status + ")"));
  }
  return data;
}
function setLive(message) { $("#live-status").textContent = message || ""; }
function showPage(page) {
  document.querySelectorAll(".tab").forEach(function (b) { b.classList.toggle("active", b.dataset.page === page); });
  document.querySelectorAll(".page").forEach(function (p) { p.classList.toggle("active", p.id === "page-" + page); });
  if (page === "agents") renderProfiles();
  if (page === "memory") loadMemory();
  if (page === "history") loadHistory();
  if (page === "research") loadResearch();
}
function formatTime(value) {
  if (!value) return "";
  var date = new Date(Number(value) * 1000);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
}
function currentProfile() { return Object.prototype.hasOwnProperty.call(agents, state.profileId) ? agents[state.profileId] : null; }
function addMessage(role, text, meta) {
  var bubble = make("div", "message " + role, text);
  if (meta) bubble.append(make("div", "message-meta", meta));
  $("#messages").append(bubble);
  $("#messages").scrollTop = $("#messages").scrollHeight;
  return bubble;
}
function renderMessages(messages) {
  var panel = $("#messages"); panel.replaceChildren();
  if (!messages.length) {
    var welcome = make("div", "welcome");
    welcome.append(make("div", "welcome-mark", "A"), make("h1", "", "Start a conversation"));
    welcome.append(make("p", "", "Messages in this thread are saved with the selected agent."));
    panel.append(welcome); return;
  }
  messages.forEach(function (m) {
    addMessage(m.role === "user" ? "user" : "assistant", m.content, m.run_id ? "run " + m.run_id : "");
  });
}
async function loadStatus() {
  try {
    var s = await api("/api/status");
    $("#service-status").textContent = s.runner + " · " + (s.provider || "model") + " · " + (s.model || "ready");
  } catch (_) { $("#service-status").textContent = "Connection unavailable"; }
}
async function loadVoiceStatus() {
  try { state.voiceStatus = await api("/api/voice/status"); }
  catch (_) { state.voiceStatus = { elevenlabs: false }; }
  $("#voice-caption").textContent = state.voiceStatus.elevenlabs
    ? "Mic + ElevenLabs speech output configured" : "Mic + browser speech; ElevenLabs is optional";
}
function populateAgentSelectors() {
  ["#active-agent", "#memory-agent", "#history-agent"].forEach(function (selector) {
    var select = $(selector), previous = select.value;
    select.replaceChildren();
    state.profiles.forEach(function (p) {
      var option = make("option", "", p.name); option.value = p.id; select.append(option);
    });
    if (state.profiles.some(function (p) { return p.id === previous; })) select.value = previous;
    else if (state.profileId && state.profiles.some(function (p) { return p.id === state.profileId; })) select.value = state.profileId;
    else if (state.profiles[0]) select.value = state.profiles[0].id;
    if (!state.profiles.length) select.append(make("option", "", "No agents yet"));
  });
}
function renderProfiles() {
  var list = $("#profile-list"); list.replaceChildren();
  $("#agent-count").textContent = state.profiles.length + " active";
  if (!state.profiles.length) { list.append(make("p", "muted", "No agents yet. Create one from a base set to get started.")); return; }
  state.profiles.forEach(function (p) {
    var button = make("button", "profile-item" + (p.id === state.editingProfileId ? " active" : ""));
    button.type = "button"; button.append(make("span", "profile-title", p.name));
    button.append(make("span", "profile-meta", (state.baseSets[p.base_set] || {}).label || p.base_set));
    button.addEventListener("click", function () { editProfile(p.id); }); list.append(button);
  });
}
function renderBaseSets() {
  var select = $("#profile-base"), previous = select.value; select.replaceChildren();
  Object.keys(state.baseSets).forEach(function (id) {
    var option = make("option", "", state.baseSets[id].label); option.value = id; select.append(option);
  });
  if (state.baseSets[previous]) select.value = previous;
  showBaseDescription();
}
function showBaseDescription() { $("#base-description").textContent = (state.baseSets[$("#profile-base").value] || {}).description || ""; }
function clearProfileForm() {
  state.editingProfileId = ""; $("#profile-form").reset();
  $("#profile-form-title").textContent = "New agent"; $("#save-profile").textContent = "Save agent";
  $("#archive-profile").hidden = true; $("#profile-feedback").textContent = "";
  renderProfiles(); showBaseDescription();
}
function editProfile(id) {
  var p = state.profiles.find(function (x) { return x.id === id; }); if (!p) return;
  state.editingProfileId = id; $("#profile-name").value = p.name;
  $("#profile-base").value = p.base_set; $("#profile-instructions").value = p.instructions || "";
  $("#profile-form-title").textContent = "Edit agent"; $("#save-profile").textContent = "Save changes";
  $("#archive-profile").hidden = false; $("#profile-feedback").textContent = "";
  showBaseDescription(); renderProfiles();
}
async function loadProfiles() {
  var result = await api("/api/agent-profiles");
  state.profiles = result.profiles || []; state.baseSets = result.base_sets || {};
  Object.keys(agents).forEach(function (id) { delete agents[id]; });
  state.profiles.forEach(function (profile) { if (profile && typeof profile.id === "string") agents[profile.id] = profile; });
  var saved = localStorage.getItem("avrone_active_profile") || "";
  if (!state.profiles.some(function (p) { return p.id === state.profileId; }))
    state.profileId = state.profiles.some(function (p) { return p.id === saved; }) ? saved : (state.profiles[0] ? state.profiles[0].id : "");
  populateAgentSelectors(); renderProfiles(); renderBaseSets();
  if (state.profileId) {
    var savedThread = sessionStorage.getItem("avrone_thread_" + state.profileId) || "";
    await refreshThreads(Boolean(savedThread), savedThread);
  } else {
    $("#thread-list").replaceChildren(make("p", "muted", "Create an agent to start a conversation."));
    renderMessages([]);
  }
}
function chooseProfile(id) {
  if (!id || !state.profiles.some(function (p) { return p.id === id; })) return;
  state.profileId = id; state.threadId = ""; localStorage.setItem("avrone_active_profile", id);
  populateAgentSelectors(); refreshThreads(true).catch(function (e) { setLive(e.message); });
  if ($("#page-memory").classList.contains("active")) loadMemory();
}
async function refreshThreadListOnly() {
  if (!state.profileId) return;
  var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/threads");
  var list = $("#thread-list"); list.replaceChildren();
  $("#thread-count").textContent = (data.threads || []).length ? String(data.threads.length) : "";
  (data.threads || []).forEach(function (t) {
    var b = make("button", "thread-item" + (t.id === state.threadId ? " active" : ""));
    b.type = "button"; b.append(make("span", "thread-title", t.title));
    b.append(make("span", "thread-meta", formatTime(t.updated_at)));
    b.addEventListener("click", function () { loadThread(t.id); }); list.append(b);
  });
}
async function refreshThreads(openLatest, wanted) {
  var list = $("#thread-list"); list.replaceChildren();
  if (!state.profileId) { list.append(make("p", "muted", "Choose an agent to view saved conversations.")); return; }
  var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/threads");
  var threads = data.threads || []; $("#thread-count").textContent = threads.length ? String(threads.length) : "";
  if (!threads.length) {
    list.append(make("p", "muted", "No saved chats yet."));
    if (openLatest) { state.threadId = ""; renderMessages([]); }
    return;
  }
  threads.forEach(function (t) {
    var b = make("button", "thread-item" + (t.id === state.threadId ? " active" : ""));
    b.type = "button"; b.append(make("span", "thread-title", t.title));
    b.append(make("span", "thread-meta", formatTime(t.updated_at)));
    b.addEventListener("click", function () { loadThread(t.id); }); list.append(b);
  });
  var target = wanted && threads.some(function (t) { return t.id === wanted; }) ? wanted : (openLatest ? threads[0].id : "");
  if (target) await loadThread(target);
}
async function loadThread(id) {
  var data = await api("/api/threads/" + encodeURIComponent(id));
  if (data.thread.profile_id !== state.profileId) return;
  state.threadId = id; sessionStorage.setItem("avrone_thread_" + state.profileId, id);
  renderMessages(data.messages || []); await refreshThreadListOnly(); showPage("chat");
}
$("#profile-base").addEventListener("change", showBaseDescription);
$("#create-agent").addEventListener("click", clearProfileForm);
$("#cancel-profile").addEventListener("click", clearProfileForm);
$("#profile-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  var payload = { name: $("#profile-name").value, base_set: $("#profile-base").value, instructions: $("#profile-instructions").value };
  try {
    var editing = Boolean(state.editingProfileId);
    var path = editing ? "/api/agent-profiles/" + encodeURIComponent(state.editingProfileId) : "/api/agent-profiles";
    var result = await api(path, { method: editing ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    await loadProfiles(); chooseProfile(result.profile.id); editProfile(result.profile.id);
    $("#profile-feedback").textContent = "Saved.";
  } catch (error) { $("#profile-feedback").textContent = error.message; }
});
$("#archive-profile").addEventListener("click", async function () {
  if (!state.editingProfileId || !window.confirm("Archive this agent? Its memory and chat history will be retained.")) return;
  try {
    await api("/api/agent-profiles/" + encodeURIComponent(state.editingProfileId), { method: "DELETE" });
    state.profileId = ""; state.threadId = ""; clearProfileForm(); await loadProfiles();
    $("#profile-feedback").textContent = "Archived. Saved data was retained.";
  } catch (error) { $("#profile-feedback").textContent = error.message; }
});
$("#active-agent").addEventListener("change", function (e) { chooseProfile(e.target.value); });
$("#memory-agent").addEventListener("change", function (e) { chooseProfile(e.target.value); });
$("#history-agent").addEventListener("change", function (e) { chooseProfile(e.target.value); loadHistory(); });
$("#new-thread").addEventListener("click", async function () {
  if (!state.profileId) { showPage("agents"); setLive("Create an agent first."); return; }
  try {
    var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/threads", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: "New conversation" })
    });
    state.threadId = data.thread.id; sessionStorage.setItem("avrone_thread_" + state.profileId, state.threadId);
    renderMessages([]); await refreshThreadListOnly(); $("#message-input").focus();
  } catch (error) { setLive(error.message); }
});

$("#composer").addEventListener("submit", async function (event) {
  event.preventDefault();
  var message = $("#message-input").value.trim(), mode = $("#run-mode").value;
  if (!message || state.busy) return;
  if (mode === "agent" && !state.profileId) { setLive("Create or select an agent first."); showPage("agents"); return; }
  $("#message-input").value = ""; state.busy = true; $("#send-message").disabled = true;
  addMessage("user", message);
  var pending = addMessage("assistant pending", mode === "deep" ? "Reviewing the answer…" : "Working…");
  setLive(mode === "agent" ? "Running " + ((currentProfile() || {}).name || "agent") + "…" : "Avrone is working…");
  var payload = { message: message, mode: mode };
  if (mode === "agent") { payload.agent_profile_id = state.profileId; if (state.threadId) payload.thread_id = state.threadId; }
  try {
    var result = await api("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    pending.remove();
    if (mode === "agent") {
      state.threadId = result.thread_id; sessionStorage.setItem("avrone_thread_" + state.profileId, state.threadId);
      await loadThread(state.threadId);
    } else addMessage("assistant", result.report || result.answer || JSON.stringify(result), result.run_id ? "run " + result.run_id : "");
    setLive("Finished" + (result.run_id ? " · run " + result.run_id : ""));
    var answer = result.report || result.answer || "";
    if (state.voiceMode && answer) await speakReply(answer);
    if ($("#page-history").classList.contains("active")) loadHistory();
    if ($("#page-research").classList.contains("active")) loadResearch();
  } catch (error) {
    pending.remove(); addMessage("assistant", "Request failed: " + error.message); setLive("Request failed.");
  } finally {
    state.busy = false; $("#send-message").disabled = false;
    if (state.voiceMode && !state.speaking && !state.activeAudio) startListening();
  }
});
$("#message-input").addEventListener("keydown", function (e) {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); }
});

async function loadMemory() {
  if (!state.profileId) { $("#memory-list").replaceChildren(make("p", "muted", "Create or select an agent first.")); return; }
  $("#memory-agent").value = state.profileId;
  try {
    var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/memory");
    var list = $("#memory-list"); list.replaceChildren();
    if (!data.items.length) { list.append(make("p", "muted", "No saved memories yet. Agents can save durable facts while they work.")); return; }
    data.items.forEach(function (item) {
      var row = make("article", "memory-row"); row.append(make("div", "memory-key", item.key));
      row.append(make("p", "memory-value", item.value));
      row.append(make("div", "memory-meta", (item.source || "agent") + " · " + formatTime(item.ts)));
      var remove = make("button", "button danger small", "Delete"); remove.type = "button";
      remove.addEventListener("click", async function () {
        if (!window.confirm('Delete memory "' + item.key + '"?')) return;
        try { await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/memory?key=" + encodeURIComponent(item.key), { method: "DELETE" }); loadMemory(); }
        catch (error) { $("#memory-feedback").textContent = error.message; }
      });
      row.append(remove); list.append(row);
    });
  } catch (error) { $("#memory-list").replaceChildren(make("p", "muted", error.message)); }
}
$("#memory-form").addEventListener("submit", async function (event) {
  event.preventDefault(); if (!state.profileId) return;
  try {
    var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/memory", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: $("#memory-key").value, value: $("#memory-value").value })
    });
    $("#memory-key").value = ""; $("#memory-value").value = "";
    $("#memory-feedback").textContent = "Saved " + data.key + "."; await loadMemory();
  } catch (error) { $("#memory-feedback").textContent = error.message; }
});
$("#refresh-memory").addEventListener("click", loadMemory);

async function loadHistory() {
  if (!state.profileId) $("#history-threads").replaceChildren(make("p", "muted", "Create an agent to start a conversation."));
  else {
    $("#history-agent").value = state.profileId;
    var data = await api("/api/agent-profiles/" + encodeURIComponent(state.profileId) + "/threads");
    var list = $("#history-threads"); list.replaceChildren();
    if (!data.threads.length) list.append(make("p", "muted", "No conversations saved for this agent."));
    data.threads.forEach(function (t) {
      var button = make("button", "thread-item"); button.type = "button";
      button.append(make("span", "thread-title", t.title)); button.append(make("span", "thread-meta", formatTime(t.updated_at)));
      button.addEventListener("click", function () { loadThread(t.id); }); list.append(button);
    });
  }
  try {
    var runs = await api("/api/runs"), runList = $("#run-history"); runList.replaceChildren();
    if (!runs.length) runList.append(make("p", "muted", "No run logs yet."));
    runs.slice(0, 40).forEach(function (run) {
      var button = make("button", "run-item"); button.type = "button";
      button.append(make("span", "thread-title", run.prompt || "Untitled run"));
      button.append(make("span", "thread-meta", run.run_id + " · " + formatTime(run.started)));
      button.addEventListener("click", function () { inspectRun(run.run_id); }); runList.append(button);
    });
  } catch (error) { $("#run-history").replaceChildren(make("p", "muted", error.message)); }
}
async function inspectRun(id) {
  try {
    var events = await api("/api/runs/" + encodeURIComponent(id));
    $("#run-detail").hidden = false;
    $("#run-detail").textContent = events.map(function (e) {
      var d = e.data || {}, content = d.output || d.result || d.answer || d.message || "";
      return e.kind + " · " + e.agent + "\n" + String(content).slice(0, 1000);
    }).join("\n\n");
  } catch (error) { $("#run-detail").hidden = false; $("#run-detail").textContent = error.message; }
}
$("#refresh-history").addEventListener("click", function () { loadHistory().catch(function (e) { setLive(e.message); }); });

async function loadResearch() {
  try {
    var data = await api("/api/research");
    $("#research-state").textContent = data.enabled
      ? data.items.length + " durable research notes available. Related future runs can receive relevant lessons."
      : "The shared feed is readable, but durable lesson learning is disabled by AVRONE_LESSONS. Findings remain in their run bridge.";
    var list = $("#research-list"); list.replaceChildren();
    if (!data.items.length) list.append(make("p", "muted", "No shared research notes yet. Agents can use research_note to publish findings or conclusions."));
    data.items.forEach(function (item) {
      var card = make("article", "research-card");
      card.append(make("h2", "", item.topic || item.kind || "Research finding"));
      card.append(make("p", "research-value", item.value));
      card.append(make("div", "research-meta", item.kind + " · " + (item.agent || "agent") + " · " + formatTime(item.ts) + (item.run_id ? " · run " + item.run_id : "")));
      list.append(card);
    });
  } catch (error) { $("#research-state").textContent = "Research feed unavailable: " + error.message; }
}
$("#refresh-research").addEventListener("click", loadResearch);

async function speakReply(text) {
  var spoken = String(text).slice(0, 5000); if (!spoken) return;
  if (state.voiceStatus.elevenlabs) {
    try {
      var response = await fetch("/api/voice/speak", { method: "POST",
        headers: requestHeaders({ "Content-Type": "application/json" }), body: JSON.stringify({ text: spoken }) });
      if (!response.ok) throw new Error("Speech service " + response.status);
      var audio = $("#voice-audio"), blob = await response.blob();
      if (state.activeAudio) state.activeAudio.pause();
      state.speaking = true; state.activeAudio = audio; audio.src = URL.createObjectURL(blob);
      audio.onended = function () {
        URL.revokeObjectURL(audio.src); state.activeAudio = null; state.speaking = false;
        if (state.voiceMode) startListening();
      };
      await audio.play(); return;
    } catch (_) { state.speaking = false; state.activeAudio = null; }
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel(); state.speaking = true;
    var utterance = new SpeechSynthesisUtterance(spoken);
    utterance.onend = function () { state.speaking = false; if (state.voiceMode) startListening(); };
    utterance.onerror = function () { state.speaking = false; if (state.voiceMode) startListening(); };
    window.speechSynthesis.speak(utterance);
  } else {
    $("#voice-caption").textContent = "Speech output is not supported by this browser."; startListening();
  }
}
function updateVoiceButton() {
  $("#voice-toggle").textContent = state.voiceMode ? "Stop voice mode" : "Voice mode off";
  $("#voice-toggle").setAttribute("aria-pressed", String(state.voiceMode));
  $("#voice-toggle").classList.toggle("primary", state.voiceMode);
}
function startListening() {
  if (!state.voiceMode || state.busy || state.speaking || state.recognition) return;
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) { $("#voice-caption").textContent = "This browser does not support microphone transcription."; return; }
  var recog = new Recognition(); state.recognition = recog;
  recog.lang = navigator.language || "en-US"; recog.continuous = false; recog.interimResults = false; recog.maxAlternatives = 1;
  recog.onstart = function () { $("#voice-caption").textContent = "Listening… speak your request."; };
  recog.onresult = function (event) {
    var transcript = event.results && event.results[0] && event.results[0][0] ? event.results[0][0].transcript : "";
    if (transcript.trim()) { $("#message-input").value = transcript.trim(); $("#composer").requestSubmit(); }
  };
  recog.onerror = function (event) {
    if (event.error === "not-allowed" || event.error === "service-not-allowed") {
      state.voiceMode = false; updateVoiceButton(); $("#voice-caption").textContent = "Microphone permission was denied.";
    } else $("#voice-caption").textContent = "Microphone: " + (event.error || "unavailable");
  };
  recog.onend = function () {
    state.recognition = null;
    if (state.voiceMode && !state.busy && !state.speaking && !state.activeAudio) setTimeout(startListening, 450);
  };
  try { recog.start(); } catch (error) { state.recognition = null; $("#voice-caption").textContent = error.message; }
}
function stopVoice() {
  state.voiceMode = false;
  if (state.recognition) { try { state.recognition.stop(); } catch (_) {} state.recognition = null; }
  if (state.activeAudio) { state.activeAudio.pause(); state.activeAudio = null; }
  state.speaking = false;
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  updateVoiceButton(); $("#voice-caption").textContent = "Voice mode is off.";
}
$("#voice-toggle").addEventListener("click", function () {
  if (state.voiceMode) { stopVoice(); return; }
  if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) {
    $("#voice-caption").textContent = "Microphone transcription is not supported by this browser."; return;
  }
  state.voiceMode = true; updateVoiceButton(); startListening();
});

function updateNotificationsButton() { $("#notifications-toggle").textContent = state.notifications ? "Notifications on" : "Notifications off"; }
$("#notifications-toggle").addEventListener("click", async function () {
  if (state.notifications) {
    state.notifications = false; localStorage.setItem("avrone_research_notifications", "off"); updateNotificationsButton(); return;
  }
  if (!("Notification" in window)) { $("#research-state").textContent = "Browser notifications are not supported; in-app updates still work."; return; }
  var permission = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
  if (permission === "granted") { state.notifications = true; localStorage.setItem("avrone_research_notifications", "on"); }
  else $("#research-state").textContent = "Notifications were not enabled. Findings remain visible in Research.";
  updateNotificationsButton();
});
function connectEvents() {
  var token = requestHeaders()["X-Admin-Token"] || "";
  var query = token ? "?token=" + encodeURIComponent(token) : "";
  var scheme = location.protocol === "https:" ? "wss:" : "ws:";
  var socket = new WebSocket(scheme + "//" + location.host + "/ws/events" + query);
  state.eventSocket = socket;
  socket.onmessage = function (event) {
    var e; try { e = JSON.parse(event.data); } catch (_) { return; }
    if (e.kind === "agent.message_received" && e.data) {
      var messageType = String(e.data.message_type || "message");
      if (["finding", "proposal", "handoff", "review_request"].indexOf(messageType) >= 0) {
        var sender = String(e.data.sender || "another agent").slice(0, 80);
        var recipient = String(e.data.recipient || "an agent").slice(0, 80);
        var label = messageType.replace(/_/g, " ");
        setLive(sender + " sent a " + label + " to " + recipient + ".");
        if (state.notifications && "Notification" in window && Notification.permission === "granted")
          new Notification("AVRONE agent collaboration", { body: sender + " sent a " + label + "." });
      }
    }
    if (e.kind === "tool.result" && e.data && e.data.tool === "research_note") {
      var output = String(e.data.output || e.data.result || "");
      if (output.indexOf("NEWLY LEARNED") >= 0) {
        setLive("A new research finding was saved for related future work.");
        if (state.notifications && "Notification" in window && Notification.permission === "granted")
          new Notification("Avrone research discovery", { body: "A durable finding was saved by an agent." });
        if ($("#page-research").classList.contains("active")) loadResearch();
      }
    }
    if (e.kind === "error") setLive("Agent event: " + String((e.data || {}).message || "agent error").slice(0, 160));
  };
  socket.onclose = function () { if (state.eventSocket === socket) { state.eventSocket = null; setTimeout(connectEvents, 1800); } };
  socket.onerror = function () { socket.close(); };
}
document.querySelectorAll(".tab").forEach(function (b) {
  b.addEventListener("click", function () { showPage(b.dataset.page); });
});
$("#save-token").addEventListener("click", function () {
  sessionStorage.setItem("avrone_studio_token", $("#access-token").value); $("#access-token").value = "";
  $("#service-status").textContent = "Access token saved for this session";
  if (state.eventSocket) state.eventSocket.close();
  loadStatus(); loadProfiles().catch(function (e) { setLive(e.message); });
});
state.notifications = localStorage.getItem("avrone_research_notifications") === "on" &&
  "Notification" in window && Notification.permission === "granted";
updateNotificationsButton();
$("#run-mode").addEventListener("change", function () {
  $("#message-input").placeholder = $("#run-mode").value === "agent" ? "Message your selected agent…" : "Ask Avrone…";
});
loadStatus(); loadVoiceStatus();
loadProfiles().catch(function (error) {
  $("#service-status").textContent = "Workspace unavailable: " + error.message;
  $("#profile-list").replaceChildren(make("p", "muted", error.message));
});
connectEvents();
})();