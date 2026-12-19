"use strict";

/* ------------------------------------------------------------------ *
 *  oonoma studio — interface voor MoneyPrinterTurbo
 * ------------------------------------------------------------------ */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const STORE = "oonoma-studio-v1";
const WORDS_PER_SECOND = 2.4; // Nederlandse TTS bij tempo 1.0

/* Sfeer-presets: een startpunt; alles blijft daarna los aan te passen. */
const PRESETS = {
  stil: {
    label: "stil", hint: "traag, zacht, lange shots",
    values: { voice_rate: 0.9, bgm_volume: 0.15, video_clip_duration: 7, video_transition_mode: "FadeIn",
      video_concat_mode: "sequential", image_motion: "zoom", font_name: "BeVietnamPro-Medium.ttf",
      font_size: 46, stroke_width: 1, text_fore_color: "#FFFFFF", subtitle_position: "two_thirds_bottom",
      match_materials_to_script: true, word_by_word: false },
  },
  helder: {
    label: "helder", hint: "rustig tempo, duidelijke tekst",
    values: { voice_rate: 1.0, bgm_volume: 0.2, video_clip_duration: 5, video_transition_mode: "FadeIn",
      video_concat_mode: "sequential", image_motion: "zoom", font_name: "BeVietnamPro-Bold.ttf",
      font_size: 56, stroke_width: 1.5, text_fore_color: "#FFFFFF", subtitle_position: "bottom",
      match_materials_to_script: true, word_by_word: false },
  },
  levendig: {
    label: "levendig", hint: "korte shots, woord voor woord",
    values: { voice_rate: 1.05, bgm_volume: 0.25, video_clip_duration: 3, video_transition_mode: "",
      video_concat_mode: "random", image_motion: "zoom", font_name: "BeVietnamPro-Bold.ttf",
      font_size: 64, stroke_width: 2, text_fore_color: "#FFFFFF", subtitle_position: "center",
      match_materials_to_script: false, word_by_word: true },
  },
};

const DEFAULTS = {
  mode: "story", story: null, parts: ["motto", "slotgedachte", "reflectie"], preset: "stil",
  video_aspect: "9:16", voice: "nl-NL-FennaNeural-Female", bgm: "random", subtitle_enabled: true,
  video_source: "pexels", video_count: 1, terms: "", footage: "auto", pbSelected: [], ...PRESETS.stil.values,
};

let S = { ...DEFAULTS, ...JSON.parse(localStorage.getItem(STORE) || "{}") };
let stories = [];
let scriptDirty = !!S.dirty;
const save = () => localStorage.setItem(STORE, JSON.stringify({ ...S, dirty: scriptDirty, script: $("#script").value, subject: $("#subject").value }));

/* ---------------------------- helpers ----------------------------- */

function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), isErr ? 7000 : 3500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let json = null;
  try { json = await res.json(); } catch { /* geen json */ }
  if (!res.ok || (json && json.status && json.status >= 400)) {
    throw new Error((json && json.message) || `fout ${res.status}`);
  }
  return json && "data" in json ? json.data : json;
}

/* Video-URL's van MPT zijn absoluut (http://127.0.0.1:8080/tasks/...);
   via onze proxy laden we ze als /tasks/... */
function localUrl(u) {
  if (!u) return u;
  try { const p = new URL(u, location.href); return p.pathname + p.search; } catch { return u; }
}

const fmtTime = (sec) => `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, "0")}`;
const countWords = (t) => (t.trim().match(/\S+/g) || []).length;

/* ---------------------------- verbinding -------------------------- */

async function ping() {
  const c = $("#conn");
  try {
    const r = await fetch("/ping");
    if (!r.ok) throw new Error();
    c.className = "conn ok"; $("span", c).textContent = "MoneyPrinterTurbo verbonden";
    return true;
  } catch {
    c.className = "conn err"; $("span", c).textContent = "MoneyPrinterTurbo niet bereikbaar";
    return false;
  }
}

/* ---------------------------- tekst ------------------------------- */

function storyParts(st) {
  const s = st.sections, parts = [];
  if (st.motto) parts.push({ key: "motto", label: "motto", text: st.motto });
  if (s.voorwoord) parts.push({ key: "voorwoord", label: "voorwoord", text: s.voorwoord.text });
  if (s.songtekst) parts.push({ key: "songtekst", label: "songtekst", text: s.songtekst, song: true });
  (s.kerngedachten || []).forEach((k, i) =>
    parts.push({ key: `kern${i}`, label: k.heading || `kerngedachte ${i + 1}`, text: k.text }));
  if (s.slotgedachte) parts.push({ key: "slotgedachte", label: "slotgedachte", text: s.slotgedachte.text });
  if (s.reflectie) parts.push({ key: "reflectie", label: "vraag om mee te nemen", text: s.reflectie });
  return parts;
}

function songForSpeech(text, refrainOnce) {
  const seen = new Set();
  return text.split(/\n\s*\n/).map((block) => {
    const body = block.replace(/^\[[^\]]+\]\s*/gm, "").trim();
    if (!body) return "";
    if (refrainOnce && seen.has(body)) return "";
    seen.add(body);
    return body;
  }).filter(Boolean).join("\n\n");
}

function endSentence(t) {
  t = t.trim();
  return /[.!?…”"]$/.test(t) ? t : t + ".";
}

function composeScript() {
  const st = stories.find((x) => x.id === S.story);
  if (!st) return;
  const out = storyParts(st)
    .filter((p) => S.parts.includes(p.key))
    .map((p) => p.song ? songForSpeech(p.text, $("#refrain-once").checked)
                       : p.key === "motto" ? endSentence(p.text.charAt(0).toUpperCase() + p.text.slice(1)) : p.text);
  $("#script").value = out.join("\n\n");
  $("#subject").value = st.title;
  scriptDirty = false;
  updateMeta();
}

function renderParts() {
  const st = stories.find((x) => x.id === S.story);
  if (!st) return;
  $("#story-sub").textContent = `${st.collection} · ${st.subtitle}`;
  const box = $("#parts");
  box.innerHTML = "";
  for (const p of storyParts(st)) {
    const b = document.createElement("button");
    b.className = "chip" + (S.parts.includes(p.key) ? " on" : "");
    b.innerHTML = `${p.label}<small>${countWords(p.song ? songForSpeech(p.text, true) : p.text)}w</small>`;
    b.onclick = () => {
      if (scriptDirty && !confirm("Je hebt het script aangepast. Opnieuw samenstellen overschrijft die aanpassingen. Doorgaan?")) return;
      S.parts = S.parts.includes(p.key) ? S.parts.filter((k) => k !== p.key) : [...S.parts, p.key];
      renderParts(); composeScript(); save();
    };
    box.appendChild(b);
  }
}

function updateMeta() {
  const w = countWords($("#script").value);
  $("#words").textContent = `${w} woorden`;
  const sec = w / (WORDS_PER_SECOND * (S.voice_rate || 1));
  $("#duration").textContent = `≈ ${fmtTime(sec)} gesproken` + (sec > 180 ? " — lang voor een short" : "");
}

function setMode(mode) {
  S.mode = mode;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.mode === mode));
  $$(".mode").forEach((m) => m.classList.toggle("hidden", m.dataset.mode !== mode));
  if (mode === "story") composeScript();
  save();
}

async function aiScript() {
  const subject = $("#ai-subject").value.trim();
  if (!subject) return toast("Vul eerst een onderwerp in.", true);
  const btn = $("#ai-go"); btn.disabled = true; btn.textContent = "schrijven…";
  try {
    const d = await api("/api/v1/scripts", { method: "POST", body: {
      video_subject: subject, video_language: "nl-NL", paragraph_number: +$("#ai-paras").value || 2,
    } });
    $("#script").value = d.video_script;
    $("#subject").value = subject;
    scriptDirty = true; updateMeta(); save();
  } catch (e) { toast("Script schrijven mislukt: " + e.message, true); }
  finally { btn.disabled = false; btn.textContent = "schrijf script"; }
}

async function suggestTerms() {
  const script = $("#script").value.trim();
  if (!script) return toast("Er is nog geen script.", true);
  const btn = $("#terms-go"); btn.disabled = true; btn.textContent = "denken…";
  try {
    const d = await api("/api/v1/terms", { method: "POST", body: {
      video_subject: $("#subject").value || "video", video_script: script, amount: 6,
      match_materials_to_script: !!S.match_materials_to_script,
    } });
    $("#terms").value = (d.video_terms || []).join(", ");
    S.terms = $("#terms").value; save();
  } catch (e) { toast("Zoekwoorden voorstellen mislukt: " + e.message, true); }
  finally { btn.disabled = false; btn.textContent = "stel voor"; }
}

/* ---------------------------- beeld & stem ------------------------ */

const CONTROLS = ["voice_rate", "bgm_volume", "video_clip_duration", "video_transition_mode", "video_concat_mode",
  "image_motion", "font_name", "font_size", "stroke_width", "text_fore_color", "subtitle_position",
  "match_materials_to_script", "word_by_word", "subtitle_enabled", "video_source", "video_count"];
const OUTPUTS = { voice_rate: ["#rate-out", (v) => `${Math.round(v * 100)}%`],
  bgm_volume: ["#bgm-out", (v) => `${Math.round(v * 100)}%`],
  video_clip_duration: ["#clip-out", (v) => `${v} s`], font_size: ["#font-out", (v) => `${v}`],
  stroke_width: ["#stroke-out", (v) => `${v}`] };

function syncControls() {
  for (const k of CONTROLS) {
    const el = $("#" + k);
    if (el.type === "checkbox") el.checked = !!S[k]; else el.value = S[k];
    if (OUTPUTS[k]) $(OUTPUTS[k][0]).textContent = OUTPUTS[k][1](S[k]);
  }
  $("#voice").value = S.voice;
  $("#bgm").value = S.bgm;
  $("#terms").value = S.terms || "";
  $$("#aspect button").forEach((b) => b.classList.toggle("active", b.dataset.v === S.video_aspect));
  $$(".preset").forEach((b) => b.classList.toggle("active", b.dataset.p === S.preset));
}

function bindControls() {
  for (const k of CONTROLS) {
    const el = $("#" + k);
    el.addEventListener("input", () => {
      S[k] = el.type === "checkbox" ? el.checked : el.type === "range" || el.type === "number" ? +el.value : el.value;
      if (PRESETS[S.preset] && k in PRESETS[S.preset].values) S.preset = "eigen";
      syncControls(); updateMeta(); save();
    });
  }
  $("#voice").onchange = (e) => { S.voice = e.target.value; save(); };
  $("#bgm").onchange = (e) => { S.bgm = e.target.value; save(); };
  $("#terms").oninput = (e) => { S.terms = e.target.value; save(); };
  $$("#aspect button").forEach((b) => b.onclick = () => { S.video_aspect = b.dataset.v; syncControls(); save(); });

  const box = $("#presets");
  for (const [key, p] of Object.entries(PRESETS)) {
    const b = document.createElement("button");
    b.className = "preset"; b.dataset.p = key;
    b.innerHTML = `<b>${p.label}</b><span>${p.hint}</span>`;
    b.onclick = () => { Object.assign(S, p.values); S.preset = key; syncControls(); updateMeta(); save(); };
    box.appendChild(b);
  }
}

async function loadMusic() {
  try {
    const d = await api("/api/v1/musics");
    const sel = $("#bgm");
    for (const f of d.files || []) {
      const o = document.createElement("option");
      o.value = f.file; o.textContent = f.name.replace(/\.\w+$/, "");
      sel.appendChild(o);
    }
    sel.value = S.bgm;
    if (sel.value !== S.bgm) { S.bgm = "random"; sel.value = "random"; }
  } catch { /* MPT nog niet bereikbaar */ }
}

/* ---------------------------- Pixabay ----------------------------- */

const PB = { page: 1, q: "", hits: [] };
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function setFootage(v) {
  S.footage = v;
  $$("#footage button").forEach((b) => b.classList.toggle("active", b.dataset.v === v));
  $$(".footage").forEach((el) => el.classList.toggle("hidden", el.dataset.footage !== v));
  if (v === "pixabay" && !$("#pb-q").value) $("#pb-q").value = (S.terms || "").split(",")[0].trim();
  save();
}

function showPixabayLink(info) {
  $("#pb-connect").classList.toggle("hidden", info.set);
  $("#pb-main").classList.toggle("hidden", !info.set);
  $("#pb-linked").textContent = info.set ? `Pixabay gekoppeld (sleutel …${info.hint})` : "";
}

async function savePixabayKey(key) {
  const btn = $("#pb-save"); btn.disabled = true; btn.textContent = "controleren…";
  try {
    const d = await api("/studio/settings", { method: "POST", body: { pixabay_api_key: key } });
    showPixabayLink(d.pixabay);
    $("#pb-key").value = "";
    if (d.pixabay.set) toast("Pixabay is gekoppeld.");
  } catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; btn.textContent = "koppelen"; }
}

async function pixabaySearch(more = false) {
  const q = $("#pb-q").value.trim();
  if (!q) return toast("Typ eerst een zoekterm.", true);
  if (!more) { PB.page = 1; PB.q = q; PB.hits = []; $("#pb-results").innerHTML = ""; } else PB.page++;
  const btn = $("#pb-go"); btn.disabled = true;
  try {
    const d = await api(`/studio/pixabay/search?q=${encodeURIComponent(PB.q)}&page=${PB.page}&per_page=24`);
    PB.hits.push(...d.hits);
    renderResults(d.hits);
    if (!PB.hits.length) $("#pb-results").innerHTML = `<p class="muted">Niets gevonden. Probeer een Engelse zoekterm.</p>`;
    $("#pb-more").classList.toggle("hidden", PB.hits.length >= d.total || !d.hits.length);
  } catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; }
}

function renderResults(hits) {
  const box = $("#pb-results");
  for (const h of hits) {
    const b = document.createElement("button");
    b.className = "clip"; b.dataset.id = h.id;
    b.title = `${h.tags} — ${h.user} (Pixabay)`;
    b.innerHTML = `<img loading="lazy" src="${esc(h.thumbnail)}" alt=""><span class="d">${h.duration}s</span>`;
    b.onmouseenter = () => {
      if (!h.preview || $("video", b)) return;
      const v = Object.assign(document.createElement("video"), { src: h.preview, muted: true, loop: true, playsInline: true, autoplay: true });
      b.appendChild(v);
    };
    b.onmouseleave = () => $("video", b)?.remove();
    b.onclick = () => toggleClip(h);
    box.appendChild(b);
  }
  markSelected();
}

function toggleClip(h) {
  const i = S.pbSelected.findIndex((x) => x.id === h.id);
  if (i >= 0) S.pbSelected.splice(i, 1);
  else S.pbSelected.push({ id: h.id, thumbnail: h.thumbnail, duration: h.duration, tags: h.tags });
  markSelected(); save();
}

function markSelected() {
  $$("#pb-results .clip").forEach((c) => {
    const i = S.pbSelected.findIndex((x) => x.id === +c.dataset.id);
    c.classList.toggle("on", i >= 0);
    $(".n", c)?.remove();
    if (i >= 0) c.insertAdjacentHTML("beforeend", `<span class="n">${i + 1}</span>`);
  });
  const tray = $("#pb-tray"); tray.innerHTML = "";
  S.pbSelected.forEach((h, i) => {
    const d = document.createElement("div");
    d.className = "sel"; d.title = h.tags;
    d.innerHTML = `<img src="${esc(h.thumbnail)}" alt=""><span class="n">${i + 1}</span><button class="x" title="weghalen">×</button>`;
    $(".x", d).onclick = () => toggleClip(h);
    tray.appendChild(d);
  });
  if (S.pbSelected.length) {
    const total = S.pbSelected.reduce((a, h) => a + (h.duration || 0), 0);
    tray.insertAdjacentHTML("beforeend", `<span class="sum">${S.pbSelected.length} clips · ${fmtTime(total)} beeld</span>`);
  }
}

function bindPixabay() {
  $$("#footage button").forEach((b) => b.onclick = () => setFootage(b.dataset.v));
  $("#pb-save").onclick = () => { const k = $("#pb-key").value.trim(); if (k) savePixabayKey(k); };
  $("#pb-key").onkeydown = (e) => { if (e.key === "Enter") $("#pb-save").click(); };
  $("#pb-unlink").onclick = () => { if (confirm("Pixabay ontkoppelen?")) savePixabayKey(""); };
  $("#pb-go").onclick = () => pixabaySearch();
  $("#pb-q").onkeydown = (e) => { if (e.key === "Enter") pixabaySearch(); };
  $("#pb-more").onclick = () => pixabaySearch(true);
  markSelected();
  setFootage(S.footage);
}

/* ---------------------------- maken ------------------------------- */

function buildParams() {
  const terms = (S.terms || "").split(",").map((t) => t.trim()).filter(Boolean);
  const bgm = S.bgm === "random" ? { bgm_type: "random", bgm_file: "" }
            : S.bgm === "" ? { bgm_type: "", bgm_file: "" }
            : { bgm_type: "custom", bgm_file: S.bgm };
  return {
    video_subject: $("#subject").value.trim() || "video",
    video_script: $("#script").value.trim(),
    video_terms: terms.length ? terms : null,
    video_aspect: S.video_aspect,
    video_concat_mode: S.video_concat_mode,
    video_transition_mode: S.video_transition_mode || null,
    video_clip_duration: S.video_clip_duration,
    video_count: S.video_count,
    video_source: S.video_source,
    video_language: "nl-NL",
    match_materials_to_script: !!S.match_materials_to_script,
    image_motion: S.image_motion,
    voice_name: S.voice,
    voice_rate: S.voice_rate,
    voice_volume: 1.0,
    ...bgm,
    bgm_volume: S.bgm_volume,
    subtitle_enabled: !!S.subtitle_enabled,
    subtitle_position: S.subtitle_position,
    subtitle_display_mode: S.word_by_word ? "word_by_word" : "sentence",
    font_name: S.font_name,
    font_size: S.font_size,
    text_fore_color: S.text_fore_color,
    stroke_color: "#000000",
    stroke_width: S.stroke_width,
  };
}

const STAGES = [[0, "voorbereiden"], [10, "stem opnemen"], [30, "ondertitels maken"],
  [40, "beelden zoeken en downloaden"], [50, "video monteren"], [95, "afronden"]];
const stageFor = (p) => STAGES.filter(([n]) => p >= n).pop()[1];

async function make() {
  const params = buildParams();
  if (!params.video_script) return toast("Er is nog geen script om voor te lezen.", true);
  const usePixabay = S.footage === "pixabay";
  if (usePixabay && !S.pbSelected.length) return toast("Kies eerst een of meer clips op Pixabay.", true);
  const btn = $("#make"); btn.disabled = true;
  $("#job").classList.remove("hidden"); $("#result").innerHTML = "";
  try {
    if (usePixabay) {
      setProgress(1, `${S.pbSelected.length} clips van Pixabay ophalen en klaarzetten…`);
      const { files } = await api("/studio/pixabay/import", { method: "POST", body: { ids: S.pbSelected.map((h) => h.id) } });
      Object.assign(params, {
        video_source: "local", video_concat_mode: "sequential", video_terms: null,
        video_materials: files.map((f) => ({ provider: "local", url: f, duration: 0 })),
      });
    }
    setProgress(2, "opdracht versturen…");
    const { task_id } = await api("/api/v1/videos", { method: "POST", body: params });
    localStorage.setItem(STORE + "-job", task_id);
    await follow(task_id);
  } catch (e) {
    setProgress(0, ""); $("#job").classList.add("hidden");
    toast("Starten mislukt: " + e.message, true);
  } finally { btn.disabled = false; }
}

function setProgress(p, text) {
  $("#bar").style.width = `${Math.max(2, p)}%`;
  $("#job-status").textContent = text;
}

async function follow(taskId) {
  $("#make").disabled = true;
  $("#job").classList.remove("hidden");
  const started = Date.now();
  for (;;) {
    let t;
    try { t = await api(`/api/v1/tasks/${taskId}`); }
    catch (e) { setProgress(0, "status ophalen mislukt: " + e.message); await sleep(4000); continue; }
    const p = t.progress || 0;
    const mins = Math.floor((Date.now() - started) / 60000);
    if (t.state === 1) {
      setProgress(100, "klaar");
      localStorage.removeItem(STORE + "-job");
      showResult(t.videos || t.combined_videos || []);
      loadHistory();
      break;
    }
    if (t.state === -1) {
      setProgress(p, "");
      localStorage.removeItem(STORE + "-job");
      toast(`Mislukt${t.failed_stage ? ` bij ${t.failed_stage}` : ""}: ${t.error || "onbekende fout"}`, true);
      $("#job-status").textContent = `mislukt — ${t.error || "zie het logboek van MoneyPrinterTurbo"}`;
      loadHistory();
      break;
    }
    setProgress(p, `${stageFor(p)}… ${p}%` + (mins ? ` · ${mins} min bezig` : ""));
    await sleep(2000);
  }
  $("#make").disabled = false;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function videoCard(url) {
  const u = localUrl(url);
  const d = document.createElement("div");
  d.className = "video";
  d.innerHTML = `<video controls playsinline preload="metadata" src="${u}"></video>
    <div class="actions"><a href="${u}" download>downloaden</a><a href="${u}" target="_blank">openen</a></div>`;
  return d;
}

function showResult(videos) {
  const r = $("#result"); r.innerHTML = "";
  videos.forEach((v) => r.appendChild(videoCard(v)));
}

async function loadHistory() {
  const box = $("#history");
  try {
    const d = await api("/api/v1/tasks?page=1&page_size=24");
    box.innerHTML = "";
    const tasks = (d.tasks || []).filter((t) => t.state === 1 || t.state === -1);
    if (!tasks.length) { box.innerHTML = `<p class="muted">Nog niets gemaakt.</p>`; return; }
    for (const t of tasks) {
      const ok = t.state === 1 && (t.videos || []).length;
      const el = document.createElement("div");
      el.className = "hist" + (ok ? "" : " failed");
      const title = t.params?.video_subject || t.script?.slice(0, 40) || t.task_id.slice(0, 8);
      el.innerHTML = (ok ? `<video preload="metadata" src="${localUrl(t.videos[0])}#t=1" controls></video>` : `<p class="muted">mislukt</p>`)
        + `<div class="t"></div><div class="s"><span>${ok ? "" : "fout"}</span><button class="link danger">verwijderen</button></div>`;
      $(".t", el).textContent = title;
      $(".link", el).onclick = async () => {
        if (!confirm("Deze video verwijderen?")) return;
        try { await api(`/api/v1/tasks/${t.task_id}`, { method: "DELETE" }); el.remove(); }
        catch (e) { toast("Verwijderen mislukt: " + e.message, true); }
      };
      box.appendChild(el);
    }
  } catch (e) {
    box.innerHTML = `<p class="muted">Lijst niet beschikbaar (${e.message}).</p>`;
  }
}

/* ---------------------------- start ------------------------------- */

async function init() {
  bindControls();
  syncControls();
  bindPixabay();
  fetch("/studio/config").then((r) => r.json()).then((c) => showPixabayLink(c.pixabay)).catch(() => {});

  stories = await (await fetch("/stories.json")).json();
  const sel = $("#story");
  const groups = {};
  for (const st of stories) {
    (groups[st.collection] ||= Object.assign(document.createElement("optgroup"), { label: st.collection }))
      .appendChild(Object.assign(document.createElement("option"), { value: st.id, textContent: st.title }));
  }
  Object.values(groups).forEach((g) => sel.appendChild(g));
  if (!stories.some((x) => x.id === S.story)) S.story = stories[0]?.id;
  sel.value = S.story;
  sel.onchange = () => { S.story = sel.value; renderParts(); composeScript(); save(); };
  $("#refrain-once").onchange = composeScript;

  $$(".tab").forEach((t) => t.onclick = () => setMode(t.dataset.mode));
  $("#script").oninput = () => { scriptDirty = true; updateMeta(); save(); };
  $("#subject").oninput = save;
  $("#ai-go").onclick = aiScript;
  $("#terms-go").onclick = suggestTerms;
  $("#make").onclick = make;
  $("#refresh").onclick = loadHistory;

  renderParts();
  const saved = { script: S.script, subject: S.subject, dirty: S.dirty };
  setMode(S.mode);
  // eigen aanpassingen of eigen/AI-tekst van de vorige keer terugzetten
  if (saved.script != null && (S.mode !== "story" || saved.dirty)) {
    $("#script").value = saved.script; $("#subject").value = saved.subject || "";
    scriptDirty = !!saved.dirty; updateMeta();
  }

  if (await ping()) {
    loadMusic(); loadHistory();
    const pending = localStorage.getItem(STORE + "-job");
    if (pending) follow(pending);
  }
  setInterval(ping, 15000);
}

init();
