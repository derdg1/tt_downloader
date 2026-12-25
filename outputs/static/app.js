"use strict";
const $ = (selector) => document.querySelector(selector);
const feed = $("#feed"), seek = $("#seek"), browse = $("#browse"), empty = $("#empty");

const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* privates Fenster */ } },
};

let root = "";
let phone = true;       // Zusammenfassung macht das iPhone, nicht der Server
let videos = [];        // alle Videos, neueste zuerst
let mix = [];           // zufällige Reihenfolge für "Für dich"
let list = [];          // aktuell angezeigte Videos
let slides = [];         // wächst mit, siehe grow()
let height = 0;          // Höhe einer Seite, damit Scrollen kein Layout erzwingt
const filled = new Set(); // Seiten mit Inhalt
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
  video.addEventListener("timeupdate", () => { if (video === active()) paintSeek(); });
  // Nachbarn erst laden, wenn das aktuelle Video läuft: Es bekommt die ganze Leitung.
  video.addEventListener("playing", () => { if (video === active()) prepareSoon(150); });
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
  slides = [];
  filled.clear();
  clearTimeout(prepareTimer);
  feed.replaceChildren();
  grow(start);
  empty.hidden = items.length > 0;
  seek.hidden = !items.length;
  if (!items.length) { closeSheet(); return showEmpty(); }
  height = feed.clientHeight;
  feed.scrollTop = start * height;
  activate(start);
}

/* Nur so viele Seiten anlegen, wie bald gebraucht werden. */
function grow(index) {
  const end = Math.min(list.length, index + 30);
  if (slides.length >= Math.min(list.length, index + 10)) return;
  const added = [];
  while (slides.length < end) {
    const slide = el("article", "slide");
    slides.push(slide);
    added.push(slide);
  }
  feed.append(...added);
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
  if (filled.has(index)) return;
  filled.add(index);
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
const paintAll = () => filled.forEach(paintRail);

const thumbUrl = (item) => "/thumb/" + item.id + "?v=" + item.mtime;

function attach(index) {
  const video = pool[index % 3];
  if (video.parentElement !== slides[index]) {
    video.poster = thumbUrl(list[index]);
    video.src = "/media/" + list[index].id + "?v=" + list[index].mtime;
    slides[index].prepend(video);
  }
  if (video.muted !== muted) video.muted = muted;
  video.loop = !auto;
}

/* Läuft mitten im Wischen: nur das Nötigste. Der Rest folgt in prepare(). */
function activate(index) {
  if (index === current || !slides[index]) return;
  active()?.pause();
  slides[current]?.classList.remove("paused");
  current = index;
  userPaused = false;
  setFast(false);
  fill(index);
  attach(index);
  slides[index].inert = false;
  paintSeek();
  paintSheet();
  play();
  prepareSoon(1500);  // falls das Video nicht anläuft
}

let prepareTimer = 0;
let lastScroll = 0;
function prepareSoon(delay) {
  clearTimeout(prepareTimer);
  prepareTimer = setTimeout(prepare, delay);
}
/* Aufräumen und Nachbarn vorbereiten, sobald der Feed ruht. */
function prepare() {
  if (current < 0) return;
  if (performance.now() - lastScroll < 120) return prepareSoon(120);
  grow(current);
  const near = [current, current + 1, current - 1].filter((i) => slides[i]);
  for (const i of [...filled]) {
    if (near.includes(i)) continue;
    const video = slides[i].querySelector("video");
    if (video) release(video);
    slides[i].replaceChildren();
    filled.delete(i);
  }
  for (const i of near) {
    if (i === current) continue;
    fill(i);
    attach(i);
    slides[i].inert = true;
    const video = pool[i % 3];
    if (video.currentTime) video.currentTime = 0;
  }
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
  lastScroll = performance.now();
  if (browse.hidden && height) activate(Math.round(feed.scrollTop / height));
}, { passive: true });
new ResizeObserver(() => {
  if (feed.clientHeight === height) return;
  height = feed.clientHeight;
  if (current >= 0) feed.scrollTop = current * height;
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
  if ($("#speed").hidden === !on) return;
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
seek.addEventListener("input", () => {
  seeking = true;
  const video = active();
  if (video && Number.isFinite(video.duration)) video.currentTime = seek.value / 1000 * video.duration;
  paintSeek();
});
for (const type of ["change", "pointerup", "pointercancel", "blur"]) {
  seek.addEventListener(type, () => { seeking = false; });
}

/* ---------- Durchsuchen ---------- */

const PAGE = 60;
let found = [];
/* Kacheln portionsweise anlegen, sobald das Ende der Liste näher kommt. */
const more = new IntersectionObserver((entries) => {
  if (entries.some((entry) => entry.isIntersecting)) addTiles();
}, { root: browse, rootMargin: "800px" });

function addTiles() {
  const grid = $("#grid");
  const start = grid.childElementCount;
  const source = found;
  grid.append(...source.slice(start, start + PAGE).map((item, offset) => {
    const tile = el("button", "tile");
    const image = el("img");
    image.loading = "lazy";
    image.decoding = "async";
    image.alt = "";
    image.addEventListener("error", () => image.remove());
    image.src = thumbUrl(item);
    tile.append(image, el("span", "", item.title));
    tile.addEventListener("click", () => {
      closeBrowse();
      markTab(null);
      show(source, start + offset);
    });
    return tile;
  }));
  more.disconnect();
  if (grid.childElementCount < source.length) more.observe(grid.lastElementChild);
}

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
  more.disconnect();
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
  found = videos.filter((v) => {
    const haystack = (v.title + " " + v.author + " " + v.folder + " " + (v.analysis
      ? [v.analysis.summary, ...v.analysis.tags, v.analysis.transcript].join(" ") : "")).toLowerCase();
    return (folder === null || v.folder === folder) && words.every((w) => haystack.includes(w));
  });
  $("#count").textContent = found.length === 1 ? "1 Video" : found.length + " Videos";
  paintJobs();
  $("#grid").replaceChildren();
  addTiles();
}

/* ---------- Lokale KI-Analyse ---------- */

let jobs = { current: null, waiting: [], next: 0 };
let lastError = "";
const errors = new Map();        // Video-ID -> Fehlermeldung
let pollTimer = 0;
let expected = new Set();        // Videos, deren Antwort vom iPhone noch aussteht
let expectUntil = 0;
let helpOpen = false;

function openSheet() {
  $("#sheet").hidden = false;
  paintSheet();
  // Fürs iPhone gleich vorbereiten, dann genügt ein Tipp zum Zusammenfassen.
  const item = list[current];
  if (phone && item && !item.ready && jobs.current !== item.id && !errors.has(item.id)) analyze({ id: item.id });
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
      + (analysis.transcript === null ? " Ohne Gesprochenes: Die Spracherkennung ist nicht eingerichtet." : "")));
  } else if (!running && !waiting && !errors.has(item.id)) {
    nodes.push(el("p", "", !phone ? "Noch nicht analysiert. Die Analyse läuft komplett auf deinen eigenen Geräten."
      : item.ready ? "Vorbereitet. Dein iPhone kann das Video jetzt mit Apple Intelligence zusammenfassen."
        : "Noch nicht vorbereitet. Der Server schreibt zuerst Gesprochenes mit, danach fasst dein iPhone lokal zusammen."));
  }
  if (running) nodes.push(el("p", "dim", (phone ? "Wird gerade vorbereitet." : "Wird gerade analysiert.") + " Das kann ein paar Minuten dauern."));
  else if (waiting) nodes.push(el("p", "dim", phone ? "Wartet auf die Vorbereitung." : "Wartet auf die Analyse."));
  else if (errors.has(item.id)) nodes.push(el("p", "problem", errors.get(item.id)));
  const handOver = phone && item.ready;
  if (handOver) nodes.push(shortcutHelp());
  $("#sheet-body").replaceChildren(...nodes);
  $("#analyze").hidden = running || waiting;
  $("#analyze").textContent = handOver ? (analysis ? "Neu zusammenfassen" : "Auf dem iPhone zusammenfassen")
    : phone ? "Video vorbereiten" : analysis ? "Neu analysieren" : "Video analysieren";
}

/* Der Kurzbefehl bekommt die Adressen der Videos, eine pro Zeile, und erledigt den Rest. */
const SHORTCUT = "Clipfeed";
const BATCH = 20;
function handToPhone(items) {
  expected = new Set(items.map((item) => item.id));
  expectUntil = Date.now() + items.length * 3 * 60 * 1000;
  expected.forEach((id) => errors.delete(id));
  helpOpen = false;
  paintSheet();
  $("#sheet").scrollTop = 0;
  const text = items.map((item) => location.origin + "/api/phone/" + item.id).join("\n");
  location.href = "shortcuts://run-shortcut?name=" + SHORTCUT + "&input=text&text=" + encodeURIComponent(text);
  poll();
}
const openForPhone = () => videos.filter((v) => v.ready && !v.analysis);
function shortcutHelp() {
  const details = el("details");
  const steps = el("ol");
  for (const text of [
    "Kurzbefehle-App öffnen, neuen Kurzbefehl anlegen und genau „" + SHORTCUT + "“ nennen.",
    "„Text teilen“: Kurzbefehleingabe, nach neuen Zeilen.",
    "„Mit jedem wiederholen“: der geteilte Text. Alle weiteren Aktionen kommen in diese Schleife.",
    "„Inhalte von URL abrufen“: Variable Wiederholungsobjekt, direkt dahinter /prompt-ohne-bild",
    "„Inhalte von URL abrufen“: Wiederholungsobjekt, dahinter /bild.jpg",
    "„Text aus Bild extrahieren“: das Ergebnis aus Schritt 5.",
    "„Modell verwenden“: Modell „Auf dem Gerät“. Als Anfrage das Ergebnis aus Schritt 4, direkt dahinter das aus Schritt 6. Ausgabe: Text.",
    "„Inhalte von URL abrufen“: Wiederholungsobjekt, dahinter /ergebnis. Methode POST, Anfrage als JSON, ein Textfeld mit dem Schlüssel text und der Antwort des Modells als Wert.",
    "Mit Bildern, falls „Auf dem Gerät“ bei dir Fotos versteht: in Schritt 4 /prompt verwenden, Schritt 6 weglassen und in Schritt 7 statt des Textes das Bild aus Schritt 5 einsetzen.",
  ]) steps.append(el("li", "", text));
  details.append(el("summary", "", "Kurzbefehl einmalig einrichten"), steps);
  details.open = helpOpen;
  details.addEventListener("toggle", () => { helpOpen = details.open; });
  return details;
}

function paintJobs() {
  const open = jobs.waiting.length + (jobs.current ? 1 : 0);
  const missing = videos.filter((v) => !(phone ? v.ready : v.analysis)).length;
  $("#ai-status").textContent = open ? (phone ? "Vorbereitung" : "Analyse") + " läuft, noch " + open
    : lastError || (phone ? (missing ? missing + " nicht vorbereitet" : "Alle fürs iPhone vorbereitet")
      : missing ? missing + " noch nicht analysiert" : "Alle Videos analysiert");
  $("#analyze-all").textContent = jobs.waiting.length ? "Anhalten" : phone ? "Alle vorbereiten" : "Alle analysieren";
  const waitingForPhone = phone ? openForPhone().length : 0;
  $("#phone-row").hidden = !waitingForPhone;
  $("#phone-status").textContent = waitingForPhone + " bereit fürs iPhone";
  $("#summarize-next").textContent = waitingForPhone > BATCH ? "Nächste " + BATCH + " zusammenfassen" : "Zusammenfassen";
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
      if (item && event.ready) item.ready = true;
      if (item && event.analysis) {
        item.analysis = event.analysis;
        expected.delete(event.id);
      }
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
  if (jobs.current || jobs.waiting.length || (expected.size && Date.now() < expectUntil)) pollTimer = setTimeout(poll, 2000);
}

$("#close-sheet").addEventListener("click", closeSheet);
$("#analyze").addEventListener("click", () => {
  const item = list[current];
  if (phone && item.ready) handToPhone([item]); else analyze({ id: item.id });
});
$("#summarize-next").addEventListener("click", () => handToPhone(openForPhone().slice(0, BATCH)));
$("#analyze-all").addEventListener("click", () =>
  analyze(jobs.waiting.length ? { cancel: true } : { all: true }));

/* ---------- Start ---------- */

async function load() {
  try {
    const response = await fetch("/api/videos");
    if (!response.ok) throw new Error(response.status);
    ({ root, phone, videos } = await response.json());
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
let queryTimer = 0;
$("#query").addEventListener("input", () => {
  clearTimeout(queryTimer);
  queryTimer = setTimeout(() => { if (!browse.hidden) paintBrowse(); }, 150);
});
$("#rescan").addEventListener("click", load);
empty.querySelector("button").addEventListener("click", load);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return active()?.pause();
  play();
  if (expected.size) poll();  // zurück aus der Kurzbefehle-App
});
load();
