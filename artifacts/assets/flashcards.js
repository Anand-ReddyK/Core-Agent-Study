(() => {
  "use strict";

  const data = window.FLASHCARDS_DATA;
  if (!data || !Array.isArray(data.cards)) return;

  const DAY_MS = 86400000;
  const KNOWN_KEY = "cs-fc-known";
  const $ = (id) => document.getElementById(id);
  const esc = (text) => String(text).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

  const dueSoonDays = Number(data.policy?.due_soon_days ?? 1) || 1;
  const weakLevel = Number(data.policy?.weak_level ?? 1.5);

  // Curriculum map: card target → subject/topic chain, for labels and filters.
  const paths = new Map();
  for (const subject of data.subjects || []) {
    for (const topic of subject.topics || []) {
      for (const subtopic of topic.subtopics || []) {
        paths.set(subtopic.id, { subjectId: subject.id, subjectTitle: subject.title, topicId: topic.id, topicTitle: topic.title, title: subtopic.title });
      }
    }
  }
  const pathOf = (target) => paths.get(target) || { subjectId: "other", subjectTitle: "Unclassified", topicId: "other", topicTitle: "Unclassified", title: target };

  let known = {};
  try { known = JSON.parse(localStorage.getItem(KNOWN_KEY) || "{}"); } catch { known = {}; }
  const saveKnown = () => { try { localStorage.setItem(KNOWN_KEY, JSON.stringify(known)); } catch { /* Storage may be restricted for local files. */ } };

  const stamp = $("fc-data-stamp");
  if (data.generated_at) {
    const when = new Date(data.generated_at);
    stamp.textContent = `regenerated ${when.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
  }

  const cards = data.cards.map((card) => ({ ...card, path: pathOf(card.target), dueMs: card.due_at ? Date.parse(card.due_at) : NaN }));
  const now = () => Date.now();

  const selection = { preset: null, subject: "all", topic: "all", subtopic: "all", status: "all", hideKnown: false };
  let queue = [];
  let index = 0;
  let total = 0;
  let revealed = false;
  const session = { practised: 0, good: 0, again: 0, targets: new Set() };

  function matching(card) {
    if (selection.subject !== "all" && card.path.subjectId !== selection.subject) return false;
    if (selection.topic !== "all" && card.path.topicId !== selection.topic) return false;
    if (selection.subtopic !== "all" && card.target !== selection.subtopic) return false;
    if (selection.status === "due" && !(Number.isFinite(card.dueMs) && card.dueMs <= now())) return false;
    if (selection.status === "fresh" && known[card.id]) return false;
    if (selection.hideKnown && known[card.id]) return false;
    const presetTest = selection.preset ? PRESETS[selection.preset].test : null;
    if (presetTest && !presetTest(card)) return false;
    return true;
  }

  const PRESETS = {
    "due-now": { label: "Due now", test: (c) => Number.isFinite(c.dueMs) && c.dueMs <= now() },
    "due-soon": { label: `Due within ${dueSoonDays} day${dueSoonDays === 1 ? "" : "s"}`, test: (c) => Number.isFinite(c.dueMs) && c.dueMs <= now() + dueSoonDays * DAY_MS },
    weak: { label: "Weak recall (streak ≤ 1)", test: (c) => (c.streak ?? 0) <= 1 },
    fresh: { label: "Brand new (never due)", test: (c) => !c.due_at && (c.streak ?? 0) === 0 },
    risk: { label: "At-risk subtopics", test: (c) => { const m = data.mastery?.[c.target]; return !m || m.mastery == null || m.mastery < weakLevel; } },
    mixed: { label: "Mixed 20", test: null },
  };

  function countFor(presetId) {
    const saved = selection.preset;
    selection.preset = presetId;
    const n = cards.filter(matching).length;
    selection.preset = saved;
    return n;
  }

  function shuffled(list) {
    const copy = [...list];
    for (let i = copy.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    return copy;
  }

  function buildQueue() {
    let pool = cards.filter(matching);
    if (selection.preset === "mixed") pool = shuffled(pool).slice(0, Math.min(20, pool.length));
    else if ($("fc-shuffle-check").checked) pool = shuffled(pool);
    else pool.sort((a, b) => (Number.isFinite(a.dueMs) ? a.dueMs : Infinity) - (Number.isFinite(b.dueMs) ? b.dueMs : Infinity));
    return pool;
  }

  function refreshCounts() {
    for (const [id, preset] of Object.entries(PRESETS)) {
      const button = document.querySelector(`#fc-presets [data-preset="${id}"]`);
      if (button) button.querySelector(".fc-count").textContent = countFor(id);
    }
    document.querySelectorAll("#fc-subjects [data-subject]").forEach((button) => {
      const n = cards.filter((c) => c.path.subjectId === button.dataset.subject && matching(c)).length;
      button.querySelector(".fc-count").textContent = n;
    });
  }

  function renderPresets() {
    const row = $("fc-presets");
    row.innerHTML = "";
    for (const [id, preset] of Object.entries(PRESETS)) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.preset = id;
      button.setAttribute("aria-pressed", String(selection.preset === id));
      button.innerHTML = `${esc(preset.label)} <span class="fc-count" aria-hidden="true"></span>`;
      button.addEventListener("click", () => {
        selection.preset = selection.preset === id ? null : id;
        renderPresets();
        startSession(true);
      });
      row.appendChild(button);
    }
  }

  function renderSubjectButtons() {
    const row = $("fc-subjects");
    row.innerHTML = "";
    const seen = new Map();
    for (const card of cards) seen.set(card.path.subjectId, card.path.subjectTitle);
    const subjectIds = (data.subjects || []).map((s) => s.id).filter((id) => seen.has(id));
    if (seen.has("other")) subjectIds.push("other");
    for (const id of subjectIds) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.subject = id;
      button.setAttribute("aria-pressed", String(selection.subject === id));
      button.innerHTML = `${esc(seen.get(id))} <span class="fc-count" aria-hidden="true"></span>`;
      button.addEventListener("click", () => {
        selection.subject = selection.subject === id ? "all" : id;
        selection.preset = null;
        syncSelects();
        renderPresets();
        refreshCounts();
        startSession(true);
      });
      row.appendChild(button);
    }
  }

  function fillSelect(select, options, keep) {
    select.innerHTML = `<option value="all">All ${select.id === "fc-subject-select" ? "subjects" : select.id === "fc-topic-select" ? "topics" : "subtopics"}</option>`;
    for (const { value, label } of options) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.appendChild(option);
    }
    select.value = keep;
    select.disabled = options.length === 0;
  }

  function syncSelects() {
    const subjects = data.subjects || [];
    fillSelect($("fc-subject-select"), subjects.map((s) => ({ value: s.id, label: s.title })), selection.subject);
    const subject = subjects.find((s) => s.id === selection.subject);
    fillSelect($("fc-topic-select"), subject ? subject.topics.map((t) => ({ value: t.id, label: t.title })) : [], selection.topic);
    const topic = subject?.topics.find((t) => t.id === selection.topic);
    fillSelect($("fc-subtopic-select"), topic ? topic.subtopics.map((st) => ({ value: st.id, label: st.title })) : [], selection.subtopic);
  }

  function showEmpty(detail) {
    $("fc-stage").hidden = true;
    $("fc-empty").hidden = false;
    $("fc-summary").hidden = true;
    $("fc-empty-detail").textContent = detail;
    $("fc-queue-count").innerHTML = `<strong>0</strong> cards selected`;
  }

  function startSession(scrollToStage = false) {
    queue = buildQueue();
    index = 0;
    total = queue.length;
    session.practised = 0; session.good = 0; session.again = 0; session.targets.clear();
    refreshCounts();
    $("fc-queue-count").innerHTML = `<strong>${total}</strong> card${total === 1 ? "" : "s"} selected`;
    if (!total) {
      showEmpty("Try a broader group, clear the status filter, or pick a subject button above.");
      return;
    }
    $("fc-empty").hidden = true;
    $("fc-summary").hidden = true;
    $("fc-stage").hidden = false;
    renderCard();
    if (scrollToStage) $("fc-stage").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderCard() {
    const card = queue[index];
    revealed = false;
    $("fc-position").textContent = `Next card · ${queue.length} left in the drawer`;
    $("fc-target").textContent = `${card.path.subjectTitle} · ${card.path.title}`;
    $("fc-front").textContent = card.front;
    $("fc-back").textContent = card.back;
    $("fc-flip").hidden = false;
    $("fc-flip").setAttribute("aria-expanded", "false");
    $("fc-flip").textContent = "Show answer";
    $("fc-answer-zone").hidden = true;
    $("fc-actions").hidden = true;
    $("fc-stage").dataset.known = known[card.id] ? "true" : "false";
  }

  function flip() {
    if (!queue.length || revealed) return;
    revealed = true;
    $("fc-flip").hidden = true;
    $("fc-answer-zone").hidden = false;
    $("fc-actions").hidden = false;
    session.practised += 1;
    session.targets.add(queue[index].path.title);
    $("fc-position").textContent = `Practised ${session.practised} · ${queue.length} left in the drawer`;
    $("fc-answer-zone").focus();
  }

  function grade(good) {
    if (!revealed) return;
    const card = queue[index];
    if (good) {
      known[card.id] = now();
      saveKnown();
      session.good += 1;
      queue.splice(index, 1);
    } else {
      session.again += 1;
      queue.splice(index, 1);
      queue.push(card); // missed cards return at the end of the same round
    }
    if (!queue.length) { finish(); return; }
    index %= queue.length;
    renderCard();
  }

  function finish() {
    $("fc-stage").hidden = true;
    $("fc-empty").hidden = true;
    $("fc-summary").hidden = false;
    const list = $("fc-summary-list");
    list.innerHTML = `
      <li>Practised <strong>${session.practised}</strong> card${session.practised === 1 ? "" : "s"} · recalled <strong>${session.good}</strong> · cycled back <strong>${session.again}</strong>.</li>
      ${session.again ? `<li>“Again” cards stayed in this round and repeat at the end — run the drawer once more soon, or record a real revise session to reschedule them.</li>` : ""}
      <li>Subtopics touched: ${[...session.targets].map(esc).join(", ") || "—"}</li>`;
    $("fc-queue-count").innerHTML = `<strong>${total}</strong> cards · drawer finished`;
  }

  // Wiring ---------------------------------------------------------------
  $("fc-subject-select").addEventListener("change", (event) => { selection.subject = event.target.value; selection.topic = "all"; selection.subtopic = "all"; selection.preset = null; syncSelects(); renderPresets(); refreshCounts(); startSession(true); });
  $("fc-topic-select").addEventListener("change", (event) => { selection.topic = event.target.value; selection.subtopic = "all"; selection.preset = null; syncSelects(); renderPresets(); refreshCounts(); startSession(true); });
  $("fc-subtopic-select").addEventListener("change", (event) => { selection.subtopic = event.target.value; selection.preset = null; renderPresets(); refreshCounts(); startSession(true); });
  $("fc-status-select").addEventListener("change", (event) => { selection.status = event.target.value; renderPresets(); refreshCounts(); startSession(true); });
  $("fc-shuffle-check").addEventListener("change", () => { if (queue.length) startSession(true); });
  $("fc-shuffle").addEventListener("click", () => { $("fc-shuffle-check").checked = true; startSession(true); });
  $("fc-reset").addEventListener("click", () => {
    selection.preset = null; selection.subject = "all"; selection.topic = "all"; selection.subtopic = "all"; selection.status = "all";
    $("fc-shuffle-check").checked = true;
    document.querySelectorAll("#fc-subjects [data-subject]").forEach((b) => b.setAttribute("aria-pressed", "false"));
    syncSelects(); renderPresets(); refreshCounts(); startSession();
  });
  $("fc-start").addEventListener("click", () => startSession(true));
  $("fc-flip").addEventListener("click", flip);
  $("fc-again").addEventListener("click", () => grade(false));
  $("fc-good").addEventListener("click", () => grade(true));
  document.addEventListener("keydown", (event) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName) || event.target.closest("button")) return;
    if (event.key === " " || event.key === "Enter") { event.preventDefault(); flip(); }
    else if (event.key === "1" && revealed) grade(false);
    else if (event.key === "2" && revealed) grade(true);
  });

  renderPresets();
  renderSubjectButtons();
  syncSelects();
  refreshCounts();
  startSession();
})();
