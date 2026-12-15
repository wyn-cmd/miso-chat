// Check-ins, dreaming and the relationship panel's admin controls. Loaded the first time one of them opens
// (see lazyFeature in app.js). Shares app.js's globals ($, api, el, tr, current, busy, metricRow, setMetric).

// Scheduled check-ins: a character's own schedule, set in Settings, Check-in. Off by default.
// The page shows the time in the reader's own time zone, which is the one saved with the schedule.
let ciFor = null;   // the character whose check-in settings are open

async function openCheckin() {
  if (busy || !current) return;
  const who = current;
  $("ciMsg").textContent = "";
  try {
    const data = await api("GET", "/api/checkins?character=" + encodeURIComponent(who));
    ciFor = who;
    $("ciEnabled").checked = data.enabled;
    $("ciEvery").value = String(data.every_days || 1);
    const modeVal = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(String(data.mode || "")) : String(data.mode || "").replace(/"/g, "");
    const modeRadio = document.querySelector('input[name="ciMode"][value="' + modeVal + '"]');
    if (modeRadio) modeRadio.checked = true;
    $("ciAt").value = data.at;
    $("ciStart").value = data.start;
    $("ciEnd").value = data.end;
    showCheckinNote(data);
  } catch (err) {
    $("ciMsg").textContent = err.message;
  }
}

function showCheckinNote(data) {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const every = Number(data.every_days) || 1;
  if (!data.enabled) {
    $("ciNote").textContent = tr("Off. {name} will not message you on its own.", { name: ciFor || tr("This character") });
  } else if (data.next) {
    $("ciNote").textContent = tr("Today's check-in is set for {next} ({zone}). It is skipped if the server is not running then.", { next: data.next, zone: zone });
  } else if (every === 1) {
    $("ciNote").textContent = tr("On. Once a day, in {zone}. It is skipped if the server is not running at the chosen time.", { zone: zone });
  } else {
    $("ciNote").textContent = tr("On. Once every {n} days, in {zone}. It is skipped if the server is not running at the chosen time.", { n: every, zone: zone });
  }
}


// Autonomous dreaming: the quiet hours for this character, saved with the browser's time zone.
let dreamFor = null;
let dreamItems = [];

function showDreamLast(data) {
  $("dreamServerNote").hidden = data.server_on;
  const every = Math.max(Number(data.every_days) || 1, Number(data.floor_days) || 1);
  $("dreamEverySelect").value = String(data.every_days || 1);
  $("dreamEvery").textContent = every === 1 ? tr("A dream can run each night.") : tr("A dream runs at most once every {n} days.", { n: every });
  const last = data.last;
  if (!last) {
    dreamItems = [];
    $("dreamBubblesBtn").disabled = true;
    $("dreamLast").textContent = tr("No dream yet.");
    return;
  }
  dreamItems = Array.isArray(last.items) && last.items.length
    ? last.items
    : (last.note ? [{ kind: "NOTE", text: last.note }] : []);
  $("dreamBubblesBtn").disabled = !dreamItems.length;
  const when = last.when ? MISO_I18N.date(last.when) : "";
  const events = last.events ? tr(", {events} events recorded, {evolved} changes noted", { events: last.events, evolved: last.evolved || 0 }) : "";
  $("dreamLast").textContent = tr("Last dream {when}: {note} ({added} added, {updated} updated, {removed} removed, {dropped} palace entries dropped{events}).", {
    when: when,
    note: last.note || tr("nothing needed tidying"),
    added: last.added,
    updated: last.updated,
    removed: last.removed,
    dropped: last.dropped,
    events: events,
  });
}

// The last dream's work as bubbles: one per memory change, palace drop, event, change of outlook or note. A bubble
// shows a short label and no more than a line of text; clicking it opens the full line.
const DREAM_KIND_LABELS = {
  ADD: "Learned",
  UPDATE: "Corrected",
  REMOVE: "Forgot",
  LINK: "Linked",
  DROP: "Dropped",
  EVENT: "Happened",
  EVOLVE: "Changed",
  NOTE: "Noted",
};

function dreamKindLabel(kind) {
  return tr(DREAM_KIND_LABELS[String(kind || "").toUpperCase()] || "Noted");
}

function dreamLine(text) {
  return String(text || "").replace(/^\[[^\]]+\]\s*/, "").replace(/\s+/g, " ").trim();
}

function dreamShort(text) {
  const line = dreamLine(text);
  return line.length > 18 ? line.slice(0, 18) + "…" : line;
}

function scatterDreamBubbles() {
  const field = $("dreamBubbleField");
  const bubbles = Array.from(field.querySelectorAll(".dream-bubble"));
  if (!bubbles.length) return;
  const fw = field.clientWidth, fh = field.clientHeight;
  const sizes = bubbles.map((b) => ({ b, bw: b.offsetWidth, bh: b.offsetHeight }));
  const maxW = Math.max(...sizes.map((s) => s.bw), 1);
  const cols = Math.max(1, Math.floor(fw / (maxW + 8)));
  const rows = Math.max(1, Math.ceil(bubbles.length / cols));
  const cw = fw / cols, ch = fh / rows;
  sizes.forEach(({ b, bw, bh }, i) => {
    const x = (i % cols) * cw + Math.max(0, cw - bw - 4) * Math.random();
    const y = Math.floor(i / cols) * ch + Math.max(0, ch - bh - 4) * Math.random();
    b.style.left = Math.max(3, Math.min(fw - bw - 3, x)) + "px";
    b.style.top = Math.max(3, Math.min(fh - bh - 3, y)) + "px";
  });
}

function openDreamBubbles() {
  if (!dreamItems.length) return;
  const field = $("dreamBubbleField");
  field.textContent = "";
  for (const item of dreamItems) {
    const kind = String(item.kind || "NOTE").toUpperCase();
    const text = String(item.text || "");
    const bubble = el("button", null, "dream-bubble");
    bubble.type = "button";
    bubble.dataset.kind = kind;
    bubble.dataset.text = text;
    bubble.append(el("span", dreamKindLabel(kind), "dream-bubble-kind"), el("span", dreamShort(text), "dream-bubble-text"));
    bubble.setAttribute("aria-label", dreamKindLabel(kind) + ": " + dreamLine(text));
    field.appendChild(bubble);
  }
  if (!$("dreamBubblesDlg").open) $("dreamBubblesDlg").showModal();
  requestAnimationFrame(scatterDreamBubbles);
}

function showDreamItem(kind, text) {
  $("dreamItemKind").textContent = dreamKindLabel(kind);
  $("dreamItemText").textContent = dreamLine(text);
  if (!$("dreamItemDlg").open) $("dreamItemDlg").showModal();
}

let dreamDrag = null;

$("dreamBubbleField").addEventListener("pointerdown", (e) => {
  const bubble = e.target.closest(".dream-bubble");
  if (!bubble) return;
  const rect = bubble.getBoundingClientRect();
  dreamDrag = { bubble, id: e.pointerId, dx: e.clientX - rect.left, dy: e.clientY - rect.top, x: e.clientX, y: e.clientY, moved: false };
  bubble.setPointerCapture(e.pointerId);
  bubble.classList.add("dragging");
  e.preventDefault();
});

$("dreamBubbleField").addEventListener("pointermove", (e) => {
  if (!dreamDrag || e.pointerId !== dreamDrag.id) return;
  const field = $("dreamBubbleField");
  const fr = field.getBoundingClientRect(), br = dreamDrag.bubble.getBoundingClientRect();
  let x = e.clientX - fr.left - dreamDrag.dx;
  let y = e.clientY - fr.top - dreamDrag.dy;
  x = Math.max(3, Math.min(fr.width - br.width - 3, x));
  y = Math.max(3, Math.min(fr.height - br.height - 3, y));
  dreamDrag.bubble.style.left = x + "px";
  dreamDrag.bubble.style.top = y + "px";
  if (Math.abs(e.clientX - dreamDrag.x) > 4 || Math.abs(e.clientY - dreamDrag.y) > 4) dreamDrag.moved = true;
});

function endDreamDrag(open) {
  if (!dreamDrag) return;
  const d = dreamDrag;
  dreamDrag = null;
  d.bubble.classList.remove("dragging");
  if (open && !d.moved) showDreamItem(d.bubble.dataset.kind, d.bubble.dataset.text);
}

$("dreamBubbleField").addEventListener("pointerup", (e) => {
  if (dreamDrag && e.pointerId === dreamDrag.id) endDreamDrag(true);
});
$("dreamBubbleField").addEventListener("pointercancel", () => endDreamDrag(false));
$("dreamBubbleField").addEventListener("keydown", (e) => {
  const bubble = e.target.closest(".dream-bubble");
  if (!bubble || (e.key !== "Enter" && e.key !== " ")) return;
  e.preventDefault();
  showDreamItem(bubble.dataset.kind, bubble.dataset.text);
});

async function openDreams() {
  if (busy || !current) return;
  const who = current;
  $("dreamMsg").textContent = "";
  dreamItems = [];
  $("dreamBubblesBtn").disabled = true;
  try {
    const data = await api("GET", "/api/dreams?character=" + encodeURIComponent(who));
    dreamFor = who;
    $("dreamEnabled").checked = data.enabled;
    $("dreamStart").value = data.start;
    $("dreamEnd").value = data.end;
    showDreamLast(data);
  } catch (err) {
    $("dreamMsg").textContent = err.message;
  }
}


// The relationship with the user: affection, trust and the level. Read only, except for admins.
async function openAttitude() {
  if (busy || !current) return;
  $("attitudeMsg").textContent = "";
  try {
    const a = await api("GET", "/api/character-attitude?character=" + encodeURIComponent(current));
    showAttitude(a);
  } catch (err) {
    $("attitudeMsg").textContent = err.message;
  }
}

// An admin setting the scores by hand. The server checks the admin flag again, so a non-admin call is refused.
async function saveAttitudeAdmin() {
  if (!current || !(me && me.is_admin)) return;
  $("attMsg").textContent = "";
  try {
    const a = await api("POST", "/api/character-attitude", {
      character: current,
      affection: Number($("attAffectionInput").value),
      trust: Number($("attTrustInput").value),
    });
    showAttitude(a);
    setMarried(current, !!(a.enabled && a.level === "married"));
    $("attMsg").textContent = tr("Saved.");
  } catch (err) {
    $("attMsg").textContent = err.message;
  }
}

// An admin setting the mood by hand. An empty emotion lets the numbers decide it.
async function saveMoodAdmin() {
  if (!current || !(me && me.is_admin)) return;
  $("moodMsg").textContent = "";
  try {
    const m = await api("POST", "/api/character-state", {
      character: current,
      energy: Number($("moodEnergyInput").value),
      affinity: Number($("moodAffinityInput").value),
      emotion: $("moodEmotion").value || null,
    });
    showMood(m);
    $("moodEmotion").value = "";
    $("moodMsg").textContent = tr("Saved.");
  } catch (err) {
    $("moodMsg").textContent = err.message;
  }
}


$("dreamSave").addEventListener("click", async () => {
  if (!dreamFor || busy) return;
  $("dreamMsg").textContent = "";
  try {
    const data = await api("POST", "/api/dreams", {
      character: dreamFor,
      enabled: $("dreamEnabled").checked,
      every_days: Number($("dreamEverySelect").value),
      start: $("dreamStart").value,
      end: $("dreamEnd").value,
      tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    showDreamLast(data);
    $("dreamMsg").textContent = tr("Saved.");
  } catch (err) {
    $("dreamMsg").textContent = err.message;
  }
});
$("dreamBubblesClose").addEventListener("click", () => $("dreamBubblesDlg").close());
$("dreamItemClose").addEventListener("click", () => $("dreamItemDlg").close());
$("ciSave").addEventListener("click", async () => {
  if (!ciFor || busy) return;
  $("ciMsg").textContent = "";
  const mode = document.querySelector('input[name="ciMode"]:checked').value;
  try {
    const data = await api("POST", "/api/checkins", {
      character: ciFor,
      enabled: $("ciEnabled").checked,
      every_days: Number($("ciEvery").value),
      mode,
      at: $("ciAt").value,
      start: $("ciStart").value,
      end: $("ciEnd").value,
      tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    showCheckinNote(data);
    $("ciMsg").textContent = tr("Saved.");
  } catch (err) {
    $("ciMsg").textContent = err.message;
  }
});
