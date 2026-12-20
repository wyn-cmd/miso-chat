// Character editor: changes a character that already exists (card, colours, context, icon, backgrounds, Mind Palace).
// A new character is made on the wizard page (create.js). Every value goes into fields with .value or textContent,
// never innerHTML.
let editing = null;      // name of the character being edited
let loadedColour = ""; // colour as it was loaded (may be a name such as 'Crimson')

function showEditor(show) {
  $("editorSection").hidden = !show;
  $("chatSection").hidden = show;
  $("memSection").hidden = true;
  $("pwSection").hidden = true;
}

function syncColour(from) {
  const hex = from === "text" ? $("edColourText").value.trim() : $("edColour").value;
  const ok = /^#[0-9a-fA-F]{6}$/.test(hex);
  if (from === "text" && ok) $("edColour").value = hex.toLowerCase();
  if (from === "picker") $("edColourText").value = hex.toLowerCase();
  if (from === "text") $("edColourText").classList.toggle("invalid", !ok);
}

// Relationship speed: the editor shows the categories for the chosen scales, never the raw rate to users.
const REL_BANDS = {
  trust: [[2, "Cautious"], [4, "Open"], [5, "Trusting"], [6, "Heart of gold"]],
  affection: [[2, "Fond"], [4, "Attached"], [5, "Devoted"], [6, "Soulmate"]],
};
const REL_FIELDS = {
  trust: { range: "edTrustScale", number: "edTrustScaleNum", fallback: 3, bands: REL_BANDS.trust },
  affection: { range: "edAffectionScale", number: "edAffectionScaleNum", fallback: 2, bands: REL_BANDS.affection },
};
let relSaveTimer = null;

function relationshipCategory(scale, bands) {
  let n = Number(scale);
  if (!Number.isFinite(n)) n = 2;
  n = Math.max(1, Math.min(6, n));
  for (const [top, label] of bands) if (n <= top) return label;
  return bands[bands.length - 1][1];
}

function relationshipValue(key) {
  const field = REL_FIELDS[key];
  let n = Number($(field.range).value);
  if (!Number.isFinite(n)) n = field.fallback;
  return Math.max(1, Math.min(6, n));
}

function setRelationshipValue(key, value) {
  const field = REL_FIELDS[key];
  const n = Math.max(1, Math.min(6, Number(value) || field.fallback));
  const text = n.toFixed(2);
  $(field.range).value = text;
  $(field.number).value = text;
}

function setRelationshipScales(values) {
  for (const key of Object.keys(REL_FIELDS)) {
    const raw = values && values[key];
    setRelationshipValue(key, raw === undefined || raw === null ? REL_FIELDS[key].fallback : raw);
  }
}

function updateRelationshipPreview() {
  const trust = relationshipCategory(relationshipValue("trust"), REL_BANDS.trust);
  const affection = relationshipCategory(relationshipValue("affection"), REL_BANDS.affection);
  $("edRelationshipPreview").textContent = tr("Trust: {trust} · Affection: {affection}", {
    trust: tr(trust), affection: tr(affection),
  });
}

async function saveRelationshipScales() {
  clearTimeout(relSaveTimer);
  relSaveTimer = null;
  const name = editing;
  $("edRelationshipMsg").textContent = tr("Saving...");
  try {
    await api("PUT", "/api/admin/characters/" + encodeURIComponent(name) + "/relationship", {
      trust: relationshipValue("trust"), affection: relationshipValue("affection"),
    });
    if (editing === name) $("edRelationshipMsg").textContent = tr("Saved.");
  } catch (err) {
    if (editing === name) $("edRelationshipMsg").textContent = err.message;
  }
}

function scheduleRelationshipSave() {
  updateRelationshipPreview();
  clearTimeout(relSaveTimer);
  relSaveTimer = setTimeout(saveRelationshipScales, 350);
}

function syncRelationshipInput(key, from) {
  const field = REL_FIELDS[key];
  if (from === "range") {
    setRelationshipValue(key, $(field.range).value);
  } else {
    const raw = $(field.number).value;
    if (raw === "") return;   // waiting for a typed value
    const n = Number(raw);
    if (!Number.isFinite(n) || n < 1 || n > 6) return;
    $(field.range).value = Math.max(1, Math.min(6, n)).toFixed(2);   // leave the typed text alone
  }
  scheduleRelationshipSave();
}

async function openEditor(name) {
  editing = name;
  clearTimeout(relSaveTimer);
  $("edRelationshipMsg").textContent = "";
  $("edErr").textContent = "";
  $("edOk").textContent = "";
  $("edIconErr").textContent = "";
  $("edIconSave").disabled = true;
  loadPalace(name, "");
  fillPalaceWho();
  $("edBgErr").textContent = "";
  $("edBgSave").disabled = true;
  $("edBgNote").textContent = "";
  $("edMusicErr").textContent = "";
  $("edMusicSave").disabled = true;
  $("edMusicFile").value = "";
  $("edExportErr").textContent = "";
  $("editorTitle").textContent = tr("Edit {name}", { name: name });
  const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(name));
  $("edName").value = data.name;
  $("edName").readOnly = false;
  $("edCard").value = data.card;
  $("edContext").value = data.context;
  $("edAuthorNote").value = data.author_note || "";
  setRelationshipScales(data.relationship);
  loadedColour = data.colour || "";
  $("edColourText").value = loadedColour;
  $("edColour").value = /^#[0-9a-fA-F]{6}$/.test(data.colour || "") ? data.colour.toLowerCase() : "#808080";
  $("edSandbox").checked = !!data.sandbox;
  setProfileFields(data.profile);
  renderExamples(data.examples);
  setIconPreview(name, data.has_icon);
  setBgPreview(name, data.backgrounds || []);
  setMusicPreview(name, data.music || []);
  $("edAgenticMsg").textContent = "";
  setAgenticView(data.agentic);
  loadVoice(name);
  $("edColourText").classList.remove("invalid");
  $("edBirthday").value = data.birthday || "";
  setStarSign(data.star_sign);
  $("edSandbox").closest("label").hidden = !(me && me.is_admin);   // sandboxes are an admin feature
  updateRelationshipPreview();
  showEditor(true);
}

// Example messages: one row per exchange, a user message and the character's reply. They live in examples.json
// beside the card and go into the system prompt as a voice reference. Blank rows are ignored on save.
const EXAMPLE_LIMIT = 12;

function addExampleRow(pair) {
  const list = $("edExamplesList");
  if (list.children.length >= EXAMPLE_LIMIT) {
    $("edExamplesErr").textContent = tr("Up to {n} exchanges. Remove one to add another.", { n: EXAMPLE_LIMIT });
    return null;
  }
  const row = el("div", null, "example-row");
  const head = el("div", null, "example-row-head");
  const label = el("span", tr("Exchange {n}", { n: list.children.length + 1 }), "example-row-title");
  const remove = el("button", tr("Remove"), "ghost small");
  remove.type = "button";
  remove.addEventListener("click", () => {
    row.remove();
    renumberExamples();
  });
  head.append(label, remove);
  const you = el("textarea", null, "example-user");
  you.rows = 2;
  you.maxLength = 1000;
  you.placeholder = tr("What you say to the character");
  you.setAttribute("aria-label", tr("Your message in this example"));
  const them = el("textarea", null, "example-reply");
  them.rows = 3;
  them.maxLength = 2000;
  them.placeholder = tr("How the character answers");
  them.setAttribute("aria-label", tr("The character's reply in this example"));
  if (pair) {
    you.value = pair.user || "";
    them.value = pair.character || "";
  }
  row.append(head, el("span", tr("You"), "example-label"), you, el("span", tr("Character"), "example-label"), them);
  list.appendChild(row);
  return row;
}

function renumberExamples() {
  const rows = $("edExamplesList").children;
  [...rows].forEach((row, i) => {
    const title = row.querySelector(".example-row-title");
    if (title) title.textContent = tr("Exchange {n}", { n: i + 1 });
  });
  updateExampleCount();
}

function updateExampleCount() {
  const rows = $("edExamplesList").children.length;
  $("edExamplesCount").textContent = rows ? tr("{n} of {max}", { n: rows, max: EXAMPLE_LIMIT }) : tr("None yet");
  $("edExamplesAdd").disabled = rows >= EXAMPLE_LIMIT;
}

// The rows as the server expects them. A row with only one half filled in is kept, so the save reports it rather
// than silently dropping what was typed; a row left entirely blank is dropped.
function readExamples() {
  const out = [];
  for (const row of $("edExamplesList").children) {
    const user = row.querySelector(".example-user").value.trim();
    const reply = row.querySelector(".example-reply").value.trim();
    if (user || reply) out.push({ user, character: reply });
  }
  return out;
}

function renderExamples(pairs) {
  $("edExamplesList").textContent = "";
  $("edExamplesErr").textContent = "";
  const list = pairs || [];
  for (const pair of list) addExampleRow(pair);
  if (!list.length) addExampleRow(null);   // one empty row, so the section reads as something to fill in
  updateExampleCount();
}

$("edExamplesAdd").addEventListener("click", () => {
  const row = addExampleRow(null);
  if (row) {
    updateExampleCount();
    row.querySelector(".example-user").focus();
  }
});

function setIconPreview(name, hasIcon) {
  const box = $("edIconPreview");
  box.textContent = "";
  box.classList.toggle("placeholder", !hasIcon);
  if (hasIcon && name) {
    const img = document.createElement("img");
    img.alt = "";
    img.src = "/api/icon/" + encodeURIComponent(name) + "?v=" + Date.now();
    box.appendChild(img);
  } else {
    box.appendChild(faceIcon(editorColour()));
  }
}

// The star sign the saved birthday gives. It is shown after a save, not while the birthday is being typed.
function setStarSign(sign) {
  $("edStarSign").textContent = sign ? tr("Star sign: {sign}", { sign: sign }) : "";
}
$("edBirthday").addEventListener("input", () => setStarSign(""));

// The colour typed or picked for the character; the face placeholder uses it.
function editorColour() {
  const t = ($("edColourText").value || "").trim();
  return /^#[0-9a-f]{6}$/i.test(t) ? t : "";
}

$("edColour").addEventListener("input", () => {
  $("edColourText").value = $("edColour").value;
  if ($("edIconPreview").classList.contains("placeholder")) setIconPreview(editing, false);
});
$("edColourText").addEventListener("input", () => {
  if ($("edIconPreview").classList.contains("placeholder")) setIconPreview(editing, false);
});

async function loadExample() {
  const data = await api("GET", "/api/admin/characters/example");
  $("edCard").value = data.card;
  if (data.examples) renderExamples(data.examples);
  const m = /^Colour:\s*(#[0-9a-fA-F]{6})/m.exec(data.card);
  if (m) {
    $("edColourText").value = m[1];
    $("edColour").value = m[1];
  }
  $("edErr").textContent = "";
}

async function saveCharacter(ev) {
  ev.preventDefault();
  $("edErr").textContent = "";
  $("edOk").textContent = "";
  const typed = $("edColourText").value.trim();
  if (typed !== loadedColour && !/^#[0-9a-fA-F]{6}$/.test(typed)) {
    $("edErr").textContent = tr("Colour must be a hex code such as #c0392b.");
    return;
  }
  const newName = $("edName").value.trim();
  const body = {
    card: $("edCard").value,
    context: $("edContext").value,
    author_note: $("edAuthorNote").value,
    relationship: { trust: relationshipValue("trust"), affection: relationshipValue("affection") },
    colour: typed || $("edColour").value,
    birthday: $("edBirthday").value.trim(),
    sandbox: $("edSandbox").checked,
    profile: profileFromForm(),
    examples: readExamples(),
  };
  if (newName && newName !== editing) body.new_name = newName;
  try {
    const saved = await api("PUT", "/api/admin/characters/" + encodeURIComponent(editing), body);
    editing = saved.name;
    $("editorTitle").textContent = tr("Edit {name}", { name: saved.name });
    setProfileFields(saved.profile);
    renderExamples(saved.examples);   // the saved list, so half-typed rows do not linger
    $("edOk").textContent = tr("Saved {name}. Chats pick up the change on their next message.", { name: saved.name });
    $("edColourText").value = saved.colour || $("edColourText").value;
    $("edBirthday").value = saved.birthday || "";
    setStarSign(saved.star_sign);
    await loadCharacters();
  } catch (err) {
    $("edErr").textContent = err.message;
  }
}

// Tags are chips. Enter or a comma adds one; Backspace on an empty box removes the last. Stored lower case,
// so "Dragon" and "dragon" gather the same characters. Limits match TAG_MAX and TAGS_MAX in web/profiles.py.
let edTags = [];
let edTagSuggestions = [];
const TAG_MAX_LEN = 24;
const TAGS_MAX_COUNT = 20;

function setTags(list) {
  edTags = (list || []).slice();
  renderTags();
}

function renderTags() {
  const box = $("edTagBox");
  const input = $("edTagText");
  box.querySelectorAll(".tag-chip").forEach((c) => c.remove());
  for (const tag of edTags) {
    const chip = el("span", "", "tag-chip");
    chip.appendChild(el("span", tag));
    const x = el("button", "\u00d7", "tag-x");
    x.type = "button";
    x.setAttribute("aria-label", tr("Remove tag {tag}", { tag: tag }));
    x.addEventListener("click", () => {
      edTags = edTags.filter((t) => t !== tag);
      renderTags();
      input.focus();
    });
    chip.appendChild(x);
    box.insertBefore(chip, input);
  }
  renderTagSuggestions();
}

function renderTagSuggestions() {
  const list = $("edTagSuggest");
  if (!list) return;
  const used = new Set(edTags);
  const frag = document.createDocumentFragment();
  for (const t of edTagSuggestions) {
    if (!t.key || used.has(t.key)) continue;
    const option = document.createElement("option");
    option.value = t.name;
    option.label = t.name + " (" + t.count + ")";
    frag.appendChild(option);
  }
  list.replaceChildren(frag);
}

// Returns false when the tag was refused; the text stays in the box so it can be shortened.
function addTag(raw) {
  const tag = normalizeTag(raw);
  if (!tag) { $("edTagText").value = ""; return true; }
  if (tag.length > TAG_MAX_LEN) {
    $("edProfileErr").textContent = tr("Tags are {n} characters or fewer.", { n: TAG_MAX_LEN });
    return false;
  }
  if (!edTags.includes(tag)) {
    if (edTags.length >= TAGS_MAX_COUNT) {
      $("edProfileErr").textContent = tr("Use up to {n} tags.", { n: TAGS_MAX_COUNT });
      return false;
    }
    edTags.push(tag);
    renderTags();
  }
  $("edTagText").value = "";
  return true;
}

function flushTagText() {
  addTag($("edTagText").value);
}

// Suggestions are every tag in use not yet added, most used first. Reloaded each time the box gets focus.
async function loadTagSuggestions() {
  try {
    const data = await api("GET", "/api/admin/tags");
    edTagSuggestions = Array.isArray(data.tags)
      ? data.tags.map((t) => ({ name: t.name, key: normalizeTag(t.name), count: t.count }))
      : [];
    renderTagSuggestions();
  } catch (err) {
    // Suggestions are optional; typing a tag still works.
  }
}

$("edTagText").addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === ",") {
    e.preventDefault();
    addTag(e.target.value);
  } else if (e.key === "Backspace" && !e.target.value && edTags.length) {
    edTags.pop();
    renderTags();
  }
});
$("edTagText").addEventListener("blur", flushTagText);
$("edTagText").addEventListener("focus", loadTagSuggestions);
$("edTagBox").addEventListener("click", (e) => {
  if (e.target === $("edTagBox")) $("edTagText").focus();
});

// The profile card: headline, summary and tags. Shown on the home page; never sent to the roleplay prompt.
function setProfileFields(profile) {
  loadTagSuggestions();   // ready before the admin clicks into the tag box
  $("edHeadline").value = profile ? profile.headline : "";
  $("edInfo").value = profile ? profile.info : "";
  setTags(profile ? profile.tags : []);
  $("edProfileNote").textContent = profile && profile.auto ? tr("Written by the AI. Edit it and save to make it yours.") : "";
  $("edProfileErr").textContent = "";
}

function profileFromForm() {
  flushTagText();
  return { headline: $("edHeadline").value, info: $("edInfo").value, tags: edTags.slice() };
}

// Drafts the profile from the card in the box. Nothing is saved until the admin saves the character.
async function autoFillProfile() {
  $("edProfileErr").textContent = "";
  const card = $("edCard").value;
  if (!card.trim()) { $("edProfileErr").textContent = tr("Write the character card first."); return; }
  const filled = $("edHeadline").value.trim() || $("edInfo").value.trim() || edTags.length;
  if (filled && !window.confirm(tr("Replace the headline, summary and tags with new ones from the AI?"))) return;
  $("edProfileAuto").disabled = true;
  $("edProfileNote").textContent = tr("Writing...");
  try {
    const data = await api("POST", "/api/admin/characters/draft", { card });
    $("edHeadline").value = data.headline;
    $("edInfo").value = data.info;
    setTags(data.tags || []);
    $("edProfileNote").textContent = tr("Drafted by the AI. Check it, then save the character.");
  } catch (err) {
    $("edProfileErr").textContent = err.message;
    $("edProfileNote").textContent = "";
  } finally {
    $("edProfileAuto").disabled = false;
  }
}

async function uploadIcon() {
  const file = $("edIconFile").files[0];
  if (!file || !editing) return;
  $("edIconErr").textContent = "";
  try {
    const r = await fetch("/api/admin/characters/" + encodeURIComponent(editing) + "/icon", {
      method: "POST",
      headers: { "X-Requested-With": "roleplay", "Content-Type": file.type || "application/octet-stream" },
      credentials: "same-origin",
      body: file,
    });
    if (!r.ok) {
      let detail = "Upload failed.";
      try { detail = (await r.json()).detail || detail; } catch (e) { /* not json */ }
      throw new Error(typeof detail === "string" ? detail : "Upload failed.");
    }
    $("edIconFile").value = "";
    $("edIconSave").disabled = true;
    setIconPreview(editing, true);
    await loadCharacters();
  } catch (err) {
    $("edIconErr").textContent = err.message;
  }
}

// ---- Backgrounds: several per character, each saved as it is added.
const BG_MAX = 10;
let bgItems = [];      // saved backgrounds: { id }

function setBgPreview(name, ids) {
  bgItems = (ids || []).map((id) => ({ id }));
  renderBgList();
}

function renderBgList() {
  const box = $("edBgList");
  box.textContent = "";
  const items = bgItems;
  if (!items.length) box.appendChild(el("p", tr("No backgrounds yet."), "muted"));
  for (const item of items) {
    const thumb = el("div", "", "bg-thumb");
    const src = "/api/background/" + encodeURIComponent(editing) + "?b=" + encodeURIComponent(item.id);
    const isVid = isVideoArt(item.id);
    let media;
    if (isVid) {
      // A video background previews as itself, muted, so the list shows what the page will loop. Its still
      // frame stands in until the video has enough bytes to draw.
      media = document.createElement("video");
      media.muted = true;
      media.loop = true;
      media.playsInline = true;
      media.preload = "metadata";
      media.setAttribute("muted", "");
      media.setAttribute("playsinline", "");
      media.setAttribute("webkit-playsinline", "");
      media.setAttribute("aria-hidden", "true");
      media.poster = "/api/background/" + encodeURIComponent(editing) + "?b=" + encodeURIComponent(posterFor(item.id));
      setArtSources(media, src, artFallbackUrl(editing, item.id));
    } else {
      media = document.createElement("img");
      media.alt = "";
      media.src = src;
    }
    const rm = el("button", tr("Remove"), "ghost small");
    rm.type = "button";
    rm.setAttribute("aria-label", tr("Remove this background"));
    rm.addEventListener("click", () => removeBackground(item));
    thumb.append(media, rm);
    box.appendChild(thumb);
  }
  $("edBgNote").textContent = tr("{n} of {max} backgrounds.", { n: items.length, max: BG_MAX });
}

async function removeBackground(item) {
  $("edBgErr").textContent = "";
  try {
    await api("DELETE", "/api/admin/characters/" + encodeURIComponent(editing) + "/backgrounds/" + encodeURIComponent(item.id));
    const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(editing));
    setBgPreview(editing, data.backgrounds || []);
    await loadCharacters();
  } catch (err) {
    $("edBgErr").textContent = err.message;
  }
}

// ---- Mind Palace: entries the server adds to the prompt when one of their keys appears in the chat.
let palaceEntries = [];

const PALACE_LOGIC = [
  ["and_any", "Secondary: any one"],
  ["and_all", "Secondary: all"],
  ["not_any", "Secondary: none"],
  ["not_all", "Secondary: not all"],
];

function palaceField(tag, attrs) {
  const el = document.createElement(tag);
  Object.entries(attrs).forEach(([k, v]) => { if (k === "text") el.textContent = v; else el.setAttribute(k, v); });
  return el;
}

function palaceLabel(text, control) {
  const label = document.createElement("label");
  label.className = "palace-field";
  label.append(palaceField("span", { text }), control);
  return label;
}

function renderPalaceList(list, entries, readOnly) {
  list.replaceChildren();
  entries.forEach((entry, index) => {
    const wrap = document.createElement("div");
    wrap.className = "palace-entry";
    // The id and the automatic flag are not shown as fields, but they must survive an edit.
    wrap.dataset.id = entry.id || "";
    wrap.dataset.auto = entry.auto ? "1" : "";
    if (entry.auto) wrap.appendChild(palaceField("p", { class: "muted palace-auto", text: tr("Added automatically") }));
    const title = palaceField("input", { placeholder: tr("Title (optional)"), "aria-label": tr("Entry title"), "data-field": "title" });
    title.value = entry.title;
    const keys = palaceField("input", { placeholder: tr("Keys, comma separated"), "aria-label": tr("Keys that trigger this entry"), "data-field": "keys" });
    keys.value = entry.keys.join(", ");
    const secondary = palaceField("input", { placeholder: tr("Secondary keys (optional)"), "aria-label": tr("Secondary keys"), "data-field": "secondary" });
    secondary.value = entry.secondary.join(", ");
    const logic = palaceField("select", { "aria-label": tr("Secondary key logic"), "data-field": "logic" });
    PALACE_LOGIC.forEach(([value, text]) => {
      const opt = palaceField("option", { value, text: tr(text) });
      logic.append(opt);
    });
    logic.value = entry.logic;
    const constant = palaceField("input", { type: "checkbox", "data-field": "constant" });
    constant.checked = entry.constant;
    const enabled = palaceField("input", { type: "checkbox", "data-field": "enabled" });
    enabled.checked = entry.enabled;
    const whole = palaceField("input", { type: "checkbox", "data-field": "whole" });
    whole.checked = entry.whole;
    const depth = palaceField("input", { type: "number", min: "1", max: "30", step: "1", "aria-label": tr("Scan depth"), "data-field": "depth" });
    depth.value = entry.depth;
    const order = palaceField("input", { type: "number", min: "0", max: "1000", step: "1", "aria-label": tr("Insertion order"), "data-field": "order" });
    order.value = entry.order;
    const content = palaceField("textarea", { rows: "3", "aria-label": tr("Entry content"), "data-field": "content" });
    content.value = entry.content;
    const remove = palaceField("button", { type: "button", class: "ghost", text: tr("Remove") });
    remove.addEventListener("click", () => {
      const live = readPalaceList(list);
      live.splice(index, 1);
      renderPalaceList(list, live, readOnly);
    });
    const options = palaceField("div", { class: "palace-options" });
    options.append(
      palaceLabel(tr("Secondary keys"), secondary),
      palaceLabel(tr("Logic"), logic),
      palaceLabel(tr("Scan depth (messages)"), depth),
      palaceLabel(tr("Order (higher = kept first)"), order),
      palaceLabel(tr("Always on"), constant),
      palaceLabel(tr("Enabled"), enabled),
      palaceLabel(tr("Whole words only"), whole),
    );
    if (readOnly) {
      wrap.querySelectorAll("input, select, textarea").forEach((f) => { f.disabled = true; });
      remove.hidden = true;
    }
    wrap.append(title, keys, options, content, remove);
    list.append(wrap);
  });
}

function renderPalace(readOnly = false) {
  renderPalaceList($("edPalaceList"), palaceEntries, readOnly);
}

function readPalaceList(list) {
  // Reads what is typed in a list of entries, so nothing is lost when rows change.
  return [...list.children].map((wrap) => {
    const field = (name) => wrap.querySelector(`[data-field="${name}"]`);
    const list = (name) => field(name).value.split(",").map((k) => k.trim()).filter(Boolean);
    return {
      id: wrap.dataset.id || "",
      auto: wrap.dataset.auto === "1",
      title: field("title").value.trim(),
      keys: list("keys"),
      secondary: list("secondary"),
      logic: field("logic").value,
      content: field("content").value,
      constant: field("constant").checked,
      enabled: field("enabled").checked,
      whole: field("whole").checked,
      depth: Number(field("depth").value) || 6,
      order: Number(field("order").value),
    };
  });
}

function readPalaceForm() {
  // Keeps what is typed when a row is removed or the list is saved.
  palaceEntries = readPalaceList($("edPalaceList"));
}

async function loadPalace(name, uid) {
  // uid picks one account's palace to look at (admins only, read-only). An empty uid is the starting palace.
  $("edPalaceMsg").textContent = "";
  const viewing = !!uid;
  const query = viewing ? "?user=" + encodeURIComponent(uid) : "";
  try {
    const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(name) + "/palace" + query);
    palaceEntries = data.entries;
    $("edPalaceRecursive").checked = !!data.recursive;
    $("edPalaceBudget").value = data.budget;
  } catch (err) {
    palaceEntries = [];
    $("edPalaceMsg").textContent = err.message;
  }
  for (const id of ["edPalaceRecursive", "edPalaceBudget"]) $(id).disabled = viewing;
  $("edPalaceAdd").hidden = viewing;
  $("edPalaceImport").hidden = viewing;
  $("edPalaceSave").hidden = viewing;
  renderPalace(viewing);
}

async function fillPalaceWho() {
  // Admins can look at a non-admin account's palace for this character. The select lists those accounts.
  const sel = $("edPalaceWho");
  $("edPalaceWhoRow").hidden = !(me && me.is_admin);
  sel.replaceChildren(palaceField("option", { value: "", text: tr("Starting palace (editable)") }));
  if (!me || !me.is_admin) return;
  try {
    const data = await api("GET", "/api/admin/users");
    for (const u of data.users) {
      if (!u.is_admin) sel.append(palaceField("option", { value: String(u.id), text: tr("Account {name} (read-only)", { name: u.username }) }));
    }
  } catch (err) {
    $("edPalaceMsg").textContent = err.message;
  }
}

function addPalaceEntry() {
  readPalaceForm();
  palaceEntries.push({ title: "", keys: [], secondary: [], logic: "and_any", content: "", constant: false,
                       enabled: true, whole: true, depth: 6, order: 100 });
  renderPalace();
}

async function savePalace() {
  if (!editing) return;
  readPalaceForm();
  $("edPalaceMsg").textContent = "";
  try {
    const data = await api("POST", "/api/admin/characters/" + encodeURIComponent(editing) + "/palace",
      { entries: palaceEntries, recursive: $("edPalaceRecursive").checked, budget: Number($("edPalaceBudget").value) });
    palaceEntries = data.entries;
    $("edPalaceRecursive").checked = !!data.recursive;
    $("edPalaceBudget").value = data.budget;
    renderPalace();
    $("edPalaceMsg").textContent = tr("Saved.");
  } catch (err) {
    $("edPalaceMsg").textContent = err.message;
  }
}

async function importLorebook() {
  // A SillyTavern World Info or JanitorAI lorebook file, added to the starting palace.
  const pick = $("edPalaceFile");
  const file = pick.files[0];
  if (!file || !editing) {
    $("edPalaceMsg").textContent = tr("Choose a lorebook JSON file first.");
    return;
  }
  $("edPalaceMsg").textContent = tr("Importing...");
  try {
    const r = await fetch("/api/admin/characters/" + encodeURIComponent(editing) + "/palace/import", {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-Requested-With": "roleplay", "Content-Type": "application/json" },
      body: await file.text(),
    });
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty body */ }
    if (!r.ok) throw apiError(r.status, data);
    palaceEntries = data.entries || palaceEntries;
    $("edPalaceRecursive").checked = !!data.recursive;
    $("edPalaceBudget").value = data.budget;
    renderPalace(false);
    $("edPalaceMsg").textContent = [tr("{n} entries imported.", { n: data.added })]
      .concat(data.notes || []).join(" ");
  } catch (err) {
    $("edPalaceMsg").textContent = err.message;
  } finally {
    pick.value = "";
  }
}

async function sendBackground(name, file) {
  // Adds one background for a character. Throws with the server's message if it is refused.
  const r = await fetch("/api/admin/characters/" + encodeURIComponent(name) + "/backgrounds", {
    method: "POST",
    headers: { "X-Requested-With": "roleplay", "Content-Type": file.type || "application/octet-stream" },
    credentials: "same-origin",
    body: file,
  });
  if (!r.ok) {
    let detail = "Upload failed.";
    try { detail = (await r.json()).detail || detail; } catch (e) { /* not json */ }
    throw new Error(typeof detail === "string" ? detail : "Upload failed.");
  }
}

async function uploadBackground() {
  const files = Array.from($("edBgFile").files || []);
  if (!files.length || !editing) return;
  $("edBgErr").textContent = "";
  let failed = "";
  for (const file of files) {
    try {
      await sendBackground(editing, file);
    } catch (err) {
      failed = err.message;
      break;
    }
  }
  $("edBgFile").value = "";
  $("edBgSave").disabled = true;
  if (failed) $("edBgErr").textContent = failed;
  try {
    const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(editing));
    setBgPreview(editing, data.backgrounds || []);
  } catch (err) {
    $("edBgErr").textContent = err.message;
  }
  await loadCharacters();
}

// A still picture may be up to 10 MB, an animated one up to 100 MB and a video up to 50 MB. The client checks the
// largest of these figures; the server checks the rest.
const BG_IMAGE_MAX = 100 * 1024 * 1024;
const BG_VIDEO_MAX = 50 * 1024 * 1024;

function backgroundTooBig(file) {
  return file.size > (String(file.type || "").startsWith("video/") ? BG_VIDEO_MAX : BG_IMAGE_MAX);
}

function onBgFilesChosen() {
  const files = Array.from($("edBgFile").files || []);
  if (!files.length) return;
  const tooBig = files.some(backgroundTooBig);
  const over = bgItems.length + files.length > BG_MAX;
  $("edBgErr").textContent = tooBig ? tr("A background video can be up to 50 MB, and an animated picture up to 100 MB.") : over ? tr("A character can have up to 10 backgrounds. Remove one first.") : "";
  $("edBgSave").disabled = tooBig || over;
}

// ---- Theme music: up to three tracks per character. They play in its chat and while its card is open.
const MUSIC_MAX = 3;
const MUSIC_UPLOAD_MAX = 60 * 1024 * 1024;
let musicItems = [];   // saved tracks: { id, title, duration }

function setMusicPreview(name, items) {
  musicItems = items || [];
  renderMusicList();
}

function renderMusicList() {
  themeMusic.renderList($("edMusicList"), musicItems, { onMove: moveMusic, onRemove: removeMusic });
  $("edMusicNote").textContent = tr("{n} of {max} tracks.", { n: musicItems.length, max: MUSIC_MAX });
  $("edMusicFile").disabled = musicItems.length >= MUSIC_MAX;
  if (musicItems.length >= MUSIC_MAX) $("edMusicSave").disabled = true;
}

async function refreshMusic() {
  const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(editing));
  setMusicPreview(editing, data.music || []);
  await loadCharacters(false);
}

function musicBase() {
  return "/api/admin/characters/" + encodeURIComponent(editing) + "/music";
}

function onMusicFileChosen() {
  const file = $("edMusicFile").files[0];
  $("edMusicErr").textContent = "";
  if (!file) { $("edMusicSave").disabled = true; return; }
  if (file.size > MUSIC_UPLOAD_MAX) {
    $("edMusicErr").textContent = tr("A track can be up to 60 MB.");
    $("edMusicSave").disabled = true;
    return;
  }
  $("edMusicSave").disabled = musicItems.length >= MUSIC_MAX;
}

async function uploadMusic() {
  const file = $("edMusicFile").files[0];
  if (!file || !editing) return;
  $("edMusicErr").textContent = "";
  try {
    await themeMusic.upload(musicBase(), file, file.name.replace(/\.[^.]+$/, ""));
  } catch (err) {
    $("edMusicErr").textContent = err.message;
  }
  $("edMusicFile").value = "";
  $("edMusicSave").disabled = true;
  try {
    await refreshMusic();
  } catch (err) {
    $("edMusicErr").textContent = err.message;
  }
}

async function moveMusic(id, direction) {
  const ids = musicItems.map((t) => t.id);
  const at = ids.indexOf(id);
  const to = at + direction;
  if (to < 0 || to >= ids.length) return;
  [ids[at], ids[to]] = [ids[to], ids[at]];
  $("edMusicErr").textContent = "";
  try {
    await api("PUT", musicBase() + "/order", { ids: ids });
    await refreshMusic();
  } catch (err) {
    $("edMusicErr").textContent = err.message;
  }
}

async function removeMusic(id) {
  $("edMusicErr").textContent = "";
  try {
    await api("DELETE", musicBase() + "/" + encodeURIComponent(id));
    await refreshMusic();
  } catch (err) {
    $("edMusicErr").textContent = err.message;
  }
}

// ---- Agentic mode and the emotion pictures under it. Both live in the character folder, so they travel
// with the character. The pictures are what the chat shows beside a reply's name; an emoticon stands in
// when one is missing.
const EMOTION_ORDER = ["relaxed", "happy", "sad", "angry", "confused", "flustered", "steamy"];
let agenticView = null;

function agenticBase() {
  return "/api/admin/characters/" + encodeURIComponent(editing) + "/agentic";
}

function setAgenticView(view) {
  agenticView = view || { agentic: false, emotions: false, images: [], labels: {}, emoticons: {} };
  $("edAgentic").checked = !!agenticView.agentic;
  $("edEmotions").checked = !!agenticView.emotions;
  renderEmotionGrid();
}

function renderEmotionGrid() {
  const box = $("edEmotionGrid");
  box.textContent = "";
  const images = new Set(agenticView.images || []);
  const theEmoticons = agenticView.emoticons || {};
  for (const name of EMOTION_ORDER) {
    const cell = el("div", null, "emotion-cell");
    const label = (agenticView.labels || {})[name] || name;
    cell.appendChild(el("div", label, "emotion-name"));
    if (images.has(name)) {
      const img = document.createElement("img");
      img.className = "emotion-pic";
      img.alt = "";
      img.src = "/api/expression/" + encodeURIComponent(editing) + "/" + name + "?v=" + Date.now();
      cell.appendChild(img);
    } else {
      cell.appendChild(el("div", theEmoticons[name] || "", "emotion-emote"));
    }
    const pick = document.createElement("input");
    pick.type = "file";
    pick.accept = "image/png,image/jpeg,image/webp,image/gif";
    pick.setAttribute("aria-label", tr("Picture for {emotion}", { emotion: label }));
    pick.addEventListener("change", () => {
      const file = pick.files[0];
      pick.value = "";
      if (file) uploadEmotion(name, file);
    });
    cell.appendChild(pick);
    if (images.has(name)) {
      const del = el("button", tr("Remove"), "ghost small");
      del.type = "button";
      del.addEventListener("click", () => removeEmotion(name));
      cell.appendChild(del);
    }
    box.appendChild(cell);
  }
}

async function saveAgentic(agentic, emotions) {
  $("edAgenticMsg").textContent = tr("Saving...");
  try {
    const view = await api("PUT", agenticBase(), { agentic: agentic, emotions: emotions });
    setAgenticView(view);
    $("edAgenticMsg").textContent = view.agentic ? tr("Agentic mode on.") : tr("Agentic mode off.");
    if (typeof loadCharacters === "function") loadCharacters(false).catch(() => {});
  } catch (err) {
    $("edAgenticMsg").textContent = err.message;
  }
}

async function saveEmotions(emotions) {
  $("edEmotionMsg").textContent = tr("Saving...");
  try {
    const view = await api("PUT", agenticBase(), { agentic: $("edAgentic").checked, emotions: emotions });
    setAgenticView(view);
    $("edEmotionMsg").textContent = view.emotions ? tr("Emotion pictures on.") : tr("Emotion pictures off.");
    if (typeof loadCharacters === "function") loadCharacters(false).catch(() => {});
  } catch (err) {
    $("edEmotionMsg").textContent = err.message;
  }
}

async function uploadEmotion(name, file) {
  $("edEmotionMsg").textContent = tr("Uploading...");
  try {
    const r = await fetch("/api/admin/characters/" + encodeURIComponent(editing) + "/expression/" + encodeURIComponent(name), {
      method: "POST",
      headers: { "X-Requested-With": "roleplay", "Content-Type": file.type || "application/octet-stream" },
      credentials: "same-origin",
      body: file,
    });
    let data = {};
    try { data = await r.json(); } catch (e) { /* no body */ }
    if (!r.ok) throw apiError(r.status, data);
    setAgenticView(data);
    $("edEmotionMsg").textContent = tr("Picture saved.");
    if (typeof loadCharacters === "function") loadCharacters(false).catch(() => {});
  } catch (err) {
    $("edEmotionMsg").textContent = err.message;
  }
}

async function removeEmotion(name) {
  $("edEmotionMsg").textContent = tr("Removing...");
  try {
    const view = await api("DELETE", "/api/admin/characters/" + encodeURIComponent(editing)
      + "/expression/" + encodeURIComponent(name));
    setAgenticView(view);
    $("edEmotionMsg").textContent = tr("Picture removed.");
    if (typeof loadCharacters === "function") loadCharacters(false).catch(() => {});
  } catch (err) {
    $("edEmotionMsg").textContent = err.message;
  }
}

// ---- the voice a character gives the speech server: a default voice, a language and an optional clip.
const VOICE_SAMPLE_MAX = 20 * 1024 * 1024;
let voicePreviewAudio = null;

function stopVoicePreview() {
  if (!voicePreviewAudio) return;
  try { voicePreviewAudio.pause(); } catch (e) { /* already stopped */ }
  if (voicePreviewAudio.src) {
    try { URL.revokeObjectURL(voicePreviewAudio.src); } catch (e) { /* already revoked */ }
  }
  voicePreviewAudio = null;
}

function voiceBase() {
  return "/api/admin/characters/" + encodeURIComponent(editing) + "/voice";
}

function fillVoiceLangs() {
  const sel = $("edVoiceLang");
  if (!sel || sel.dataset.filled) return;
  sel.dataset.filled = "1";
  const list = window.ttsLanguages || [{ code: "en", name: "English" }];
  sel.appendChild(new Option(tr("Server default"), ""));
  for (const item of list) sel.appendChild(new Option(item.name + " (" + item.code + ")", item.code));
}

async function loadVoice(name) {
  fillVoiceLangs();
  stopVoicePreview();
  $("edVoiceErr").textContent = "";
  $("edVoiceFile").value = "";
  $("edVoiceSave").disabled = true;
  $("edVoiceRemove").hidden = true;
  $("edVoiceNote").textContent = "";
  try {
    const data = await api("GET", "/api/admin/characters/" + encodeURIComponent(name) + "/voice");
    $("edVoiceVoice").value = data.voice || "";
    $("edVoiceLang").value = data.lang || "";
    $("edVoiceRemove").hidden = !data.sample;
    $("edVoiceNote").textContent = data.sample
      ? tr("A reference clip is saved.")
      : tr("No clip. The voice and language above are used on their own.");
  } catch (err) {
    $("edVoiceErr").textContent = err.message;
  }
}

async function saveVoice() {
  if (!editing) return;
  $("edVoiceErr").textContent = "";
  try {
    const data = await api("PUT", voiceBase(), { voice: $("edVoiceVoice").value, lang: $("edVoiceLang").value });
    $("edVoiceNote").textContent = data.sample
      ? tr("Voice saved.")
      : tr("Voice saved. It is used without a clip.");
  } catch (err) {
    $("edVoiceErr").textContent = err.message;
  }
}

// The voice and language are enough to hear the result, so a clip is not needed to check the settings.
async function previewVoice() {
  if (!editing) return;
  const btn = $("edVoicePreview");
  $("edVoiceErr").textContent = "";
  stopVoicePreview();
  btn.disabled = true;
  try {
    const r = await fetch(voiceBase() + "/preview", {
      method: "POST", credentials: "same-origin",
      headers: { "X-Requested-With": "roleplay" },
    });
    if (!r.ok) {
      let detail = tr("The speech server could not be reached.");
      try {
        const j = await r.json();
        if (j.detail) detail = typeof j.detail === "string" ? j.detail : detail;
      } catch (e) { /* not json */ }
      throw new Error(detail);
    }
    const audio = new Audio(URL.createObjectURL(await r.blob()));
    voicePreviewAudio = audio;
    const cleanup = () => { if (voicePreviewAudio === audio) stopVoicePreview(); };
    audio.addEventListener("ended", cleanup);
    audio.addEventListener("error", cleanup);
    await audio.play();
  } catch (err) {
    stopVoicePreview();
    $("edVoiceErr").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}

function onVoiceFileChosen() {
  const file = $("edVoiceFile").files[0];
  $("edVoiceErr").textContent = "";
  if (file && file.size > VOICE_SAMPLE_MAX) {
    $("edVoiceErr").textContent = tr("A voice sample can be up to 20 MB.");
    $("edVoiceSave").disabled = true;
    return;
  }
  $("edVoiceSave").disabled = !file || !editing;
}

async function uploadVoice() {
  const file = $("edVoiceFile").files[0];
  if (!file || !editing) return;
  $("edVoiceErr").textContent = "";
  try {
    const r = await fetch(voiceBase() + "/sample", {
      method: "POST", credentials: "same-origin",
      headers: { "X-Requested-With": "roleplay" }, body: file,
    });
    if (!r.ok) {
      let detail = tr("That clip could not be saved.");
      try { const j = await r.json(); if (j.detail) detail = typeof j.detail === "string" ? j.detail : detail; } catch (e) { /* not json */ }
      throw new Error(detail);
    }
    const data = await r.json();
    $("edVoiceRemove").hidden = !data.sample;
    $("edVoiceFile").value = "";
    $("edVoiceSave").disabled = true;
    $("edVoiceNote").textContent = tr("Reference clip saved.");
  } catch (err) {
    $("edVoiceErr").textContent = err.message;
  }
}

async function removeVoice() {
  if (!editing) return;
  $("edVoiceErr").textContent = "";
  try {
    await api("DELETE", voiceBase() + "/sample");
    $("edVoiceRemove").hidden = true;
    $("edVoiceNote").textContent = tr("Reference clip removed.");
  } catch (err) {
    $("edVoiceErr").textContent = err.message;
  }
}

// Export downloads the zip through fetch, so a failure shows here instead of as a blank page.
async function exportCharacter() {
  if (!editing) return;
  $("edExportErr").textContent = "";
  const hist = $("edExportHistory").checked ? "1" : "0";
  try {
    const r = await fetch("/api/admin/characters/" + encodeURIComponent(editing) + "/export?history=" + hist, { credentials: "same-origin" });
    if (!r.ok) {
      let detail = "Export failed.";
      try { detail = (await r.json()).detail || detail; } catch (e) { /* not json */ }
      throw new Error(typeof detail === "string" ? detail : "Export failed.");
    }
    const m = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = m ? m[1] : "character.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch (err) {
    $("edExportErr").textContent = err.message;
  }
}

$("editorForm").addEventListener("submit", saveCharacter);
$("editorBack").addEventListener("click", () => { stopVoicePreview(); showEditor(false); showChat(); renderUsage(); });
$("edExample").addEventListener("click", () => loadExample().catch((e) => { $("edErr").textContent = e.message; }));
$("edColourText").addEventListener("input", () => syncColour("text"));
$("edColour").addEventListener("input", () => syncColour("picker"));
$("edIconFile").addEventListener("change", () => {
  const f = $("edIconFile").files[0];
  const tooBig = !!f && f.size > 10 * 1024 * 1024;
  $("edIconErr").textContent = tooBig ? tr("Icon uploads can be up to 10 MB.") : "";
  $("edIconSave").disabled = !f || !editing || tooBig;
});
$("edIconSave").addEventListener("click", uploadIcon);
for (const [key, field] of Object.entries(REL_FIELDS)) {
  $(field.range).addEventListener("input", () => syncRelationshipInput(key, "range"));
  $(field.range).addEventListener("change", () => { syncRelationshipInput(key, "range"); saveRelationshipScales(); });
  $(field.number).addEventListener("input", () => syncRelationshipInput(key, "number"));
  $(field.number).addEventListener("change", () => {
    const raw = $(field.number).value;
    const n = raw === "" ? REL_FIELDS[key].fallback : Number(raw);
    setRelationshipValue(key, Number.isFinite(n) ? n : REL_FIELDS[key].fallback);   // clamps the typed value
    syncRelationshipInput(key, "number");
    saveRelationshipScales();
  });
}
$("edPalaceAdd").addEventListener("click", addPalaceEntry);
$("edPalaceSave").addEventListener("click", savePalace);
$("edBgSave").addEventListener("click", uploadBackground);
$("edBgFile").addEventListener("change", onBgFilesChosen);
$("edMusicSave").addEventListener("click", uploadMusic);
$("edMusicFile").addEventListener("change", onMusicFileChosen);
$("edAgentic").addEventListener("change", () => saveAgentic($("edAgentic").checked, $("edEmotions").checked));
$("edEmotions").addEventListener("change", () => saveEmotions($("edEmotions").checked));
$("edVoiceVoice").addEventListener("change", saveVoice);
$("edVoiceLang").addEventListener("change", saveVoice);
$("edVoicePreview").addEventListener("click", previewVoice);
$("edVoiceFile").addEventListener("change", onVoiceFileChosen);
$("edVoiceSave").addEventListener("click", uploadVoice);
$("edVoiceRemove").addEventListener("click", removeVoice);
$("edPalaceWho").addEventListener("change", () => { if (editing) loadPalace(editing, $("edPalaceWho").value); });

// ---- Settings: the account's own Mind Palace for the open character. Each account has its own copy.
async function openMyPalace() {
  if (!current) return;
  $("palMsg").textContent = "";
  try {
    const data = await api("GET", "/api/character-palace?character=" + encodeURIComponent(current));
    $("palRecursive").checked = !!data.recursive;
    $("palBudget").value = data.budget;
    $("palEpisodes").checked = data.episodes !== false;
    setAutoFields(data.auto);
    renderPalaceList($("palList"), data.entries, false);
  } catch (err) {
    $("chatErr").textContent = err.message;
    return;
  }
  $("palaceDlg").showModal();
}

// The automatic-entry controls in the Mind Palace dialog.
// The number of automatic entries is set only once the automatic entries are switched on.
function showAutoLimit() {
  $("palAutoLimitRow").hidden = !$("palAutoOn").checked;
}

function setAutoFields(auto) {
  $("palAutoOn").checked = !!(auto && auto.enabled);
  $("palAutoEvery").value = auto ? auto.every : 3;
  $("palAutoLimit").value = auto ? Math.min(20, Math.max(2, auto.limit)) : 12;
  showAutoLimit();
}

$("palAutoOn").addEventListener("change", showAutoLimit);

function readAutoFields() {
  return { enabled: $("palAutoOn").checked, every: Number($("palAutoEvery").value), limit: Number($("palAutoLimit").value) };
}

async function saveMyPalace() {
  if (!current) return;
  $("palMsg").textContent = "";
  try {
    const data = await api("POST", "/api/character-palace?character=" + encodeURIComponent(current), {
      entries: readPalaceList($("palList")),
      recursive: $("palRecursive").checked,
      budget: Number($("palBudget").value),
      auto: readAutoFields(),
      episodes: $("palEpisodes").checked,
    });
    setAutoFields(data.auto);
    renderPalaceList($("palList"), data.entries, false);
    $("palMsg").textContent = tr("Saved. Applies from your next message.");
  } catch (err) {
    $("palMsg").textContent = err.message;
  }
}

function addMyPalaceEntry() {
  const entries = readPalaceList($("palList"));
  entries.push({ title: "", keys: [], secondary: [], logic: "and_any", content: "", constant: false,
                 enabled: true, whole: true, depth: 6, order: 100 });
  renderPalaceList($("palList"), entries, false);
}

async function importMyLorebook() {
  // A SillyTavern World Info or JanitorAI lorebook file, added to this account's own palace.
  const pick = $("palFile");
  const file = pick.files[0];
  if (!file || !current) {
    $("palMsg").textContent = tr("Choose a lorebook JSON file first.");
    return;
  }
  $("palMsg").textContent = tr("Importing...");
  try {
    const r = await fetch("/api/character-palace/import?character=" + encodeURIComponent(current), {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-Requested-With": "roleplay", "Content-Type": "application/json" },
      body: await file.text(),
    });
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty body */ }
    if (!r.ok) throw apiError(r.status, data);
    $("palRecursive").checked = !!data.recursive;
    $("palBudget").value = data.budget;
    $("palEpisodes").checked = data.episodes !== false;
    setAutoFields(data.auto);
    renderPalaceList($("palList"), data.entries, false);
    $("palMsg").textContent = [tr("{n} entries imported.", { n: data.added })]
      .concat(data.notes || []).join(" ");
  } catch (err) {
    $("palMsg").textContent = err.message;
  } finally {
    pick.value = "";
  }
}

$("edPalaceImport").addEventListener("click", () => $("edPalaceFile").click());
$("edPalaceFile").addEventListener("change", importLorebook);
$("palImport").addEventListener("click", () => $("palFile").click());
$("palFile").addEventListener("change", importMyLorebook);
$("palAdd").addEventListener("click", addMyPalaceEntry);
$("palSave").addEventListener("click", saveMyPalace);
$("palClose").addEventListener("click", () => $("palaceDlg").close());
$("edExport").addEventListener("click", exportCharacter);
$("edProfileAuto").addEventListener("click", autoFillProfile);
