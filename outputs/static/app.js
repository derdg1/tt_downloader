"use strict";
const $ = (selector) => document.querySelector(selector);
const feed = $("#feed"), seek = $("#seek"), browse = $("#browse"), empty = $("#empty");

const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* privates Fenster */ } },
};

let root = "";
let videos = [];        // alle Videos, neueste zuerst
let mix = [];           // zufällige Reihenfolge für "Für dich"
let list = [];          // aktuell angezeigte Videos
let slides = [];
let current = -1;
let tab = store.get("tab") || "mix";
let folder = null;      // null = alle Ordner
let muted = store.get("sound") !== "on";
let auto = store.get("auto") === "on";
let userPaused = false;
let seeking = false;

// Nur drei <video>-Elemente, die mitwandern: spart Speicher, und iOS merkt sich
// die Ton-Freigabe pro Element.
const pool = [0, 1, 2].map(() => {
  const video = document.createElement("video");
  video.playsInline = true;
  video.preload = "auto";
  video.addEventListener("ended", () => { if (auto && video === active()) go(1); });
  video.addEventListener("error", () => {
    if (video.hasAttribute("src")) showError(video.closest(".slide"));
  });
  return video;
});
const active = () => (current < 0 ? null : pool[current % 3]);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  svg.setAttribute("aria-hidden", "true");
  return svg;
}
function shuffle(items) {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

/* ---------- Feed ---------- */

function show(items, start = 0) {
  pool.forEach(release);
  list = items;
  current = -1;
  slides = items.map(() => el("article", "slide"));
  feed.replaceChildren(...slides);
  empty.hidden = items.length > 0;
  seek.hidden = !items.length;
  if (!items.length) { closeSheet(); return showEmpty(); }
  feed.scrollTop = start * feed.clientHeight;
  activate(start);
}

function showEmpty() {
  const noVideos = !videos.length;
  empty.querySelector("h1").textContent = noVideos ? "Noch keine Videos" : "Noch keine Favoriten";
  empty.querySelector("p").textContent = noVideos
    ? "Lege Videos in diesen Ordner: " + root
    : "Tippe doppelt auf ein Video, um es hier zu speichern.";
  empty.querySelector("button").hidden = !noVideos;
}

function showTab(name) {
  tab = name;
  store.set("tab", name);
  markTab(name);
  show(name === "liked" ? videos.filter((v) => v.liked) : name === "new" ? videos : mix);
}
function markTab(name) {
  document.querySelectorAll("#tabs button").forEach((b) =>
    b.setAttribute("aria-current", String(b.dataset.tab === name)));
}

function release(video) {
  video.pause();
  video.removeAttribute("src");
  video.load();
  video.remove();
}

function fill(index) {
  const slide = slides[index], item = list[index];
  if (slide.childElementCount) return;
  const caption = el("div", "caption");
  const author = el("button", "author", item.author);
  author.addEventListener("click", () => openBrowse(item.folder));
  const title = el("p", "title", item.title);
  title.addEventListener("click", () => title.classList.toggle("open"));
  caption.append(author, title);

  const rail = el("div", "rail");
  const button = (name, action) => {
    const b = el("button", name);
    b.addEventListener("click", action);
    rail.append(b);
  };
  button("like", () => like(index, !item.liked));
  button("ai", openSheet);
  button("auto", toggleAuto);
  button("sound", toggleSound);

  const paused = icon("play");
  paused.classList.add("paused-icon");
  slide.append(paused, caption, rail);
  paintRail(index);
}

function paintRail(index) {
  const slide = slides[index];
  const paint = (name, iconName, label, pressed, aria) => {
    const b = slide.querySelector("." + name);
    if (!b) return;
    b.replaceChildren(icon(iconName), el("span", "", label));
    b.setAttribute("aria-label", aria);
    if (pressed !== null) b.setAttribute("aria-pressed", String(pressed));
  };
  paint("like", "heart", "Like", list[index].liked, "Gefällt mir");
  paint("ai", "ai", "Inhalt", null, "Zusammenfassung anzeigen");
  paint("auto", "next", "Auto", auto, "Automatisch weiter");
  paint("sound", muted ? "mute" : "sound", muted ? "Stumm" : "Ton", null, muted ? "Ton einschalten" : "Stummschalten");
}
const paintAll = () => slides.forEach((s, i) => { if (s.childElementCount) paintRail(i); });

function activate(index) {
  if (index === current || !slides[index]) return;
  current = index;
  userPaused = false;
  setFast(false);
  const near = [index, index + 1, index - 1].filter((i) => slides[i]);
  slides.forEach((slide, i) => {
    slide.inert = i !== index;
    slide.classList.remove("paused");
    if (!near.includes(i) && slide.childElementCount) {
      const video = slide.querySelector("video");
      if (video) release(video);
      slide.replaceChildren();
    }
  });
  for (const i of near) {
    fill(i);
    const video = pool[i % 3];
    if (video.parentElement !== slides[i]) {
      video.src = "/media/" + list[i].id;
      slides[i].prepend(video);
    }
    video.muted = muted;
    video.loop = !auto;
    if (i !== index) {
      video.pause();
      if (video.currentTime) video.currentTime = 0;
    }
  }
  paintSeek();
  paintSheet();
  play();
}

async function play() {
  const video = active();
  if (!video || userPaused || !browse.hidden || document.hidden) return;
  try {
    await video.play();
  } catch (error) {
    // Browser verbietet Ton ohne vorheriges Antippen: stumm weiterspielen.
    if (error.name === "NotAllowedError" && !video.muted) {
      setMuted(true);
      play();
    } else if (error.name === "NotAllowedError") {
      setPaused(true);
    }
  }
}

function setPaused(value) {
  userPaused = value;
  slides[current]?.classList.toggle("paused", value);
  if (value) active()?.pause(); else play();
}

function showError(slide) {
  if (!slide || slide.querySelector(".error")) return;
  slide.append(el("p", "error", "Dieses Video kann der Browser nicht abspielen. Meist hilft es, es in MP4 (H.264) umzuwandeln."));
}

function go(step) {
  const target = slides[current + step];
  if (target) feed.scrollTo({ top: target.offsetTop, behavior: "smooth" });
}

feed.addEventListener("scroll", () => {
  if (!browse.hidden || !feed.clientHeight) return;
  activate(Math.round(feed.scrollTop / feed.clientHeight));
}, { passive: true });
new ResizeObserver(() => {
  if (current >= 0) feed.scrollTop = current * feed.clientHeight;
}).observe(feed);

/* ---------- Aktionen ---------- */

async function like(index, liked) {
  const item = list[index];
  if (item.liked === liked) return;
  const set = (value) => {
    item.liked = value;
    if (list[index] === item) paintRail(index);
  };
  set(liked);
  try {
    const response = await fetch("/api/like", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: item.id, liked }),
    });
    if (!response.ok) throw new Error(response.status);
  } catch {
    set(!liked);
  }
}

function setMuted(value) {
  muted = value;
  pool.forEach((video) => { video.muted = value; });
  paintAll();
}
function toggleSound() {
  setMuted(!muted);
  store.set("sound", muted ? "off" : "on");
  // load() innerhalb des Antippens gibt den Ton auf iOS auch für die Nachbarvideos frei.
  if (!muted) pool.forEach((v) => { if (v !== active() && v.hasAttribute("src")) v.load(); });
  play();
}
function toggleAuto() {
  auto = !auto;
  store.set("auto", auto ? "on" : "off");
  pool.forEach((video) => { video.loop = !auto; });
  paintAll();
}
function setFast(on) {
  pool.forEach((video) => { video.playbackRate = on ? 2 : 1; });
  $("#speed").hidden = !on;
}

/* Antippen = Pause, Doppeltippen = Like, Halten = 2× */
let tapTimer = 0, holdTimer = 0, held = false, lastTap = 0;
// composedPath statt target.closest: Die Knöpfe ersetzen beim Klick ihr Icon,
// das Ziel hängt dann nicht mehr im Dokument.
const onControls = (event) => event.composedPath().some((n) => n.matches?.("button, .title"));
feed.addEventListener("pointerdown", (event) => {
  held = false;
  if (event.button || onControls(event)) return;
  clearTimeout(holdTimer);
  holdTimer = setTimeout(() => { held = true; setFast(true); }, 450);
});
for (const type of ["pointerup", "pointercancel", "pointerleave"]) {
  feed.addEventListener(type, () => { clearTimeout(holdTimer); setFast(false); });
}
feed.addEventListener("contextmenu", (event) => event.preventDefault());
feed.addEventListener("click", (event) => {
  if (held || onControls(event) || current < 0) return;
  clearTimeout(tapTimer);
  if (event.timeStamp - lastTap < 280) {
    const box = slides[current].getBoundingClientRect();
    const heart = icon("heart");
    heart.classList.add("burst");
    heart.style.left = event.clientX - box.left + "px";
    heart.style.top = event.clientY - box.top + "px";
    heart.addEventListener("animationend", () => heart.remove());
    slides[current].append(heart);
    like(current, true);
  } else {
    const index = current;
    tapTimer = setTimeout(() => { if (index === current) setPaused(!userPaused); }, 280);
  }
  lastTap = event.timeStamp;
});

document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (!browse.hidden) {
    if (event.key === "Escape") closeBrowse();
    return;
  }
  if (event.key === " " && event.target.closest("button, summary")) return;
  if (event.target === seek && event.key.startsWith("Arrow")) return;
  const actions = {
    ArrowDown: () => go(1), ArrowUp: () => go(-1),
    " ": () => setPaused(!userPaused),
    l: () => like(current, !list[current].liked),
    i: () => ($("#sheet").hidden ? openSheet() : closeSheet()),
    Escape: closeSheet,
    m: toggleSound, a: toggleAuto,
    ArrowRight: () => { active().currentTime += 5; },
    ArrowLeft: () => { active().currentTime -= 5; },
  };
  const action = actions[event.key.length === 1 ? event.key.toLowerCase() : event.key];
  if (!action || current < 0) return;
  event.preventDefault();
  action();
});

/* ---------- Fortschritt ---------- */

function paintSeek() {
  const video = active();
  const share = video && video.duration ? video.currentTime / video.duration : 0;
  if (!seeking) seek.value = Number.isFinite(share) ? share * 1000 : 0;
  seek.style.setProperty("--p", seek.value / 10 + "%");
}
(function tick() { paintSeek(); requestAnimationFrame(tick); })();
seek.addEventListener("input", () => {
  seeking = true;
  const video = active();
  if (video && Number.isFinite(video.duration)) video.currentTime = seek.value / 1000 * video.duration;
});
for (const type of ["change", "pointerup", "pointercancel", "blur"]) {
  seek.addEventListener(type, () => { seeking = false; });
}

/* ---------- Durchsuchen ---------- */

const thumbs = new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) {
    const video = target.querySelector("video");
    if (isIntersecting && !video) {
      const thumb = el("video");
      thumb.muted = true;
      thumb.playsInline = true;
      thumb.preload = "metadata";
      thumb.tabIndex = -1;
      thumb.src = "/media/" + target.dataset.id + "#t=0.5";
      target.prepend(thumb);
    } else if (!isIntersecting && video) {
      release(video);
    }
  }
}, { root: browse, rootMargin: "200px" });

function openBrowse(selected = null, query = "") {
  folder = selected;
  $("#query").value = query;
  browse.hidden = false;
  $("#stage").inert = true;
  active()?.pause();
  paintBrowse();
  browse.scrollTop = 0;
}
function closeBrowse() {
  browse.hidden = true;
  $("#stage").inert = false;
  thumbs.disconnect();
  $("#grid").querySelectorAll("video").forEach(release);
  $("#grid").replaceChildren();
  play();
}
function paintBrowse() {
  const folders = [...new Set(videos.map((v) => v.folder))].sort((a, b) => a.localeCompare(b, "de"));
  if (folder !== null && !folders.includes(folder)) folder = null;
  $("#folders").hidden = folders.length < 2;
  $("#folders").replaceChildren(...[null, ...folders].map((name) => {
    const chip = el("button", "", name === null ? "Alle" : name || "Hauptordner");
    chip.setAttribute("aria-pressed", String(name === folder));
    chip.addEventListener("click", () => { folder = name; paintBrowse(); });
    return chip;
  }));
  const words = $("#query").value.toLowerCase().split(/\s+/).filter(Boolean);
  const found = videos.filter((v) => {
    const haystack = (v.title + " " + v.author + " " + v.folder + " " + (v.analysis
      ? [v.analysis.summary, ...v.analysis.tags, v.analysis.transcript].join(" ") : "")).toLowerCase();
    return (folder === null || v.folder === folder) && words.every((w) => haystack.includes(w));
  });
  $("#count").textContent = found.length === 1 ? "1 Video" : found.length + " Videos";
  paintJobs();
  thumbs.disconnect();
  $("#grid").querySelectorAll("video").forEach(release);
  $("#grid").replaceChildren(...found.map((item, index) => {
    const tile = el("button", "tile");
    tile.dataset.id = item.id;
    tile.append(el("span", "", item.title));
    tile.addEventListener("click", () => {
      closeBrowse();
      markTab(null);
      show(found, index);
    });
    thumbs.observe(tile);
    return tile;
  }));
}

/* ---------- Lokale KI-Analyse ---------- */

let jobs = { current: null, waiting: [], next: 0 };
let lastError = "";
const errors = new Map();        // Video-ID -> Fehlermeldung
let pollTimer = 0;

function openSheet() {
  $("#sheet").hidden = false;
  paintSheet();
}
function closeSheet() { $("#sheet").hidden = true; }

function paintSheet() {
  const item = list[current];
  if ($("#sheet").hidden || !item) return;
  const { analysis } = item;
  const running = jobs.current === item.id;
  const waiting = jobs.waiting.includes(item.id);
  const nodes = [];
  if (analysis) {
    nodes.push(el("p", "", analysis.summary));
    const tags = el("div", "tags");
    for (const tag of analysis.tags) {
      const chip = el("button", "", tag);
      chip.addEventListener("click", () => openBrowse(null, tag));
      tags.append(chip);
    }
    nodes.push(tags);
    if (analysis.transcript) {
      const details = el("details");
      details.append(el("summary", "", "Gesprochener Text"), el("p", "", analysis.transcript));
      nodes.push(details);
    }
    nodes.push(el("p", "dim", "Erstellt mit " + analysis.model + ", kann Fehler enthalten."
      + (analysis.transcript === null ? " Nur anhand der Bilder: Die Spracherkennung ist nicht eingerichtet." : "")));
  } else if (!running && !waiting && !errors.has(item.id)) {
    nodes.push(el("p", "", "Noch nicht analysiert. Die Analyse läuft komplett auf dem Rechner, auf dem Clipfeed gestartet ist."));
  }
  if (running) nodes.push(el("p", "dim", "Wird gerade analysiert. Das kann ein paar Minuten dauern."));
  else if (waiting) nodes.push(el("p", "dim", "Wartet auf die Analyse."));
  else if (errors.has(item.id)) nodes.push(el("p", "problem", errors.get(item.id)));
  $("#sheet-body").replaceChildren(...nodes);
  $("#analyze").hidden = running || waiting;
  $("#analyze").textContent = analysis ? "Neu analysieren" : "Video analysieren";
}

function paintJobs() {
  const open = jobs.waiting.length + (jobs.current ? 1 : 0);
  const missing = videos.filter((v) => !v.analysis).length;
  $("#ai-status").textContent = open ? "Analyse läuft, noch " + open
    : lastError || (missing ? missing + " noch nicht analysiert" : "Alle Videos analysiert");
  $("#analyze-all").textContent = jobs.waiting.length ? "Anhalten" : "Alle analysieren";
  $("#analyze-all").hidden = jobs.waiting.length ? false : Boolean(open) || !missing;
}

async function analyze(body) {
  lastError = "";
  if (body.id) errors.delete(body.id); else if (body.all) errors.clear();
  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(response.status);
  } catch {
    lastError = "Server nicht erreichbar.";
    if (body.id) errors.set(body.id, lastError);
  }
  await poll();
}

async function poll() {
  clearTimeout(pollTimer);
  try {
    const response = await fetch("/api/analysis?since=" + jobs.next);
    if (!response.ok) throw new Error(response.status);
    jobs = await response.json();
    for (const event of jobs.events) {
      const item = videos.find((v) => v.id === event.id);
      if (item && event.analysis) item.analysis = event.analysis;
      if (event.error) {
        errors.set(event.id, event.error);
        lastError = event.error;
      } else {
        errors.delete(event.id);
      }
    }
  } catch { /* beim nächsten Mal erneut versuchen */ }
  // Offenen "Gesprochener Text" nicht bei jeder Abfrage zuklappen
  const state = JSON.stringify([jobs.current, jobs.waiting.length, jobs.next]);
  if (state !== poll.last || jobs.events?.length || lastError) {
    poll.last = state;
    paintSheet();
  }
  paintJobs();
  clearTimeout(pollTimer);
  if (jobs.current || jobs.waiting.length) pollTimer = setTimeout(poll, 2000);
}

$("#close-sheet").addEventListener("click", closeSheet);
$("#analyze").addEventListener("click", () => analyze({ id: list[current].id }));
$("#analyze-all").addEventListener("click", () =>
  analyze(jobs.waiting.length ? { cancel: true } : { all: true }));

/* ---------- Start ---------- */

async function load() {
  try {
    const response = await fetch("/api/videos");
    if (!response.ok) throw new Error(response.status);
    ({ root, videos } = await response.json());
  } catch {
    if (videos.length) return;
    empty.hidden = false;
    empty.querySelector("h1").textContent = "Server nicht erreichbar";
    empty.querySelector("p").textContent = "Starte ihn mit ./start.sh und versuche es erneut.";
    empty.querySelector("button").hidden = false;
    return;
  }
  mix = shuffle(videos);
  showTab(["mix", "new", "liked"].includes(tab) ? tab : "mix");
  if (!browse.hidden) paintBrowse();
  poll();
}
$("#tabs").addEventListener("click", (event) => {
  const name = event.target.dataset.tab;
  if (!name) return;
  if (name === "mix") mix = shuffle(videos);
  showTab(name);
});
$("#open-browse").addEventListener("click", () => openBrowse());
$("#close-browse").addEventListener("click", closeBrowse);
$("#query").addEventListener("input", paintBrowse);
$("#rescan").addEventListener("click", load);
empty.querySelector("button").addEventListener("click", load);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) active()?.pause(); else play();
});
load();
