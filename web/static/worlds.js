// Worlds and scenarios editors (settings panels). Loaded the first time the Worlds panel or the Scenarios card opens
// (see lazyFeature in app.js). Shares app.js's globals ($, api, el, tr, worldCache).

// ---- Worlds (settings panel)
const WORLD_SECTIONS = ["locations", "magic", "rules", "civilisations", "factions", "technology", "other"];
let worldEditing = null;   // the world ID being edited; null while a new one is made

function renderWorldEditor() {
  const pick = $("worldPick");
  pick.textContent = "";
  pick.appendChild(new Option(tr("New world"), ""));
  for (const w of worldCache.worlds) pick.appendChild(new Option(w.name, w.id));
  pick.value = worldEditing || "";
  const def = $("worldDefault");
  def.textContent = "";
  def.appendChild(new Option("None", ""));
  for (const w of worldCache.worlds) def.appendChild(new Option(w.name, w.id));
  def.value = worldCache.default || "";
}

function openWorld(id) {
  worldEditing = id || null;
  const item = id ? worldCache.worlds.find((w) => w.id === id) : null;
  $("worldName").value = item ? item.name : "";
  $("worldSummary").value = item ? item.summary : "";
  for (const key of WORLD_SECTIONS) $("world_" + key).value = item ? (item.sections[key] || []).join("\n") : "";
  $("worldDelete").hidden = !item;
  $("worldEditor").hidden = false;
  $("worldMsg").textContent = "";
  renderWorldEditor();
  updateWorldCounters();
}

// The token limits, the same numbers as web/worlds.py (ENTRY_TOKENS, SECTION_TOKENS). The server refuses an over-limit
// save; this only shows the count while the user types.
const WORLD_ENTRY_TOKENS = 300;
const WORLD_SECTION_TOKENS = { locations: 1500, magic: 1500, rules: 1500, civilisations: 1500, factions: 1500, technology: 1500, other: 1500 };
const WORLD_TITLES = { locations: "Locations", magic: "Magic systems", rules: "Rules", civilisations: "Civilisations", factions: "Factions", technology: "Technology", other: "Other details" };
const WORLD_SUMMARY_TOKENS = 250;

// The same estimate as worlds.estimate_tokens: about four characters a token, counted in characters, not UTF-16 units.
function worldTokens(text) {
  return Math.ceil(Array.from(text).length / 4);
}

// Each line is one entry, stored the way web/worlds.py normalise_entry stores it: whitespace squeezed, the [NEW] tag and
// a leading bullet dropped. A number is kept.
function worldEntry(s) {
  return s.split(/\s+/).filter(Boolean).join(" ").replace(/\s*\[new\]/gi, "").replace(/^[-*•]\s+/, "").trim();
}

function worldEntries(text) {
  return text.split("\n").map(worldEntry).filter(Boolean);
}

// The summary is one entry, so it shows its count under its own box.
function updateSummaryCounter() {
  const list = $("worldSummary_entries");
  const cost = worldTokens(worldEntries($("worldSummary").value).join(" "));
  list.textContent = "";
  const li = document.createElement("li");
  li.classList.toggle("over", cost > WORLD_SUMMARY_TOKENS);
  const label = document.createElement("span");
  label.textContent = tr("Summary");
  const count = document.createElement("span");
  count.textContent = `${cost} / ${WORLD_SUMMARY_TOKENS}`;
  li.append(label, count);
  list.appendChild(li);
}

// Each entry shows its own count under its box, and the section totals sit at the foot beside the save button.
function updateWorldCounters() {
  updateSummaryCounter();
  const totals = $("worldTotals");
  totals.textContent = "";
  for (const key of WORLD_SECTIONS) {
    const entries = worldEntries($("world_" + key).value);
    const list = $("world_" + key + "_entries");
    list.textContent = "";
    list.hidden = entries.length === 0;
    let total = 0;
    entries.forEach((text, i) => {
      const cost = worldTokens(text);
      total += cost;
      const li = document.createElement("li");
      li.classList.toggle("over", cost > WORLD_ENTRY_TOKENS);
      const label = document.createElement("span");
      const head = Array.from(text).slice(0, 36).join("");
      label.textContent = `${i + 1}. ${head}${Array.from(text).length > 36 ? "..." : ""}`;
      const count = document.createElement("span");
      count.textContent = `${cost} / ${WORLD_ENTRY_TOKENS}`;
      li.append(label, count);
      list.appendChild(li);
    });
    const limit = WORLD_SECTION_TOKENS[key];
    const part = document.createElement("span");
    part.classList.toggle("over", total > limit);
    part.textContent = tr("{section} {total} / {limit}", { section: tr(WORLD_TITLES[key]), total: total, limit: limit });
    totals.appendChild(part);
  }
}

for (const key of WORLD_SECTIONS) $("world_" + key).addEventListener("input", updateWorldCounters);
$("worldSummary").addEventListener("input", updateSummaryCounter);

async function saveWorld() {
  $("worldMsg").textContent = "";
  const sections = {};
  for (const key of WORLD_SECTIONS) {
    sections[key] = $("world_" + key).value.split("\n").map((s) => s.trim()).filter(Boolean);
  }
  const body = { name: $("worldName").value, summary: $("worldSummary").value, sections };
  try {
    const saved = worldEditing
      ? await api("PUT", "/api/worlds/" + encodeURIComponent(worldEditing), body)
      : await api("POST", "/api/worlds", body);
    await refreshWorldCache();
    openWorld(saved.id);
    $("worldMsg").textContent = tr("Saved.");
    if (current) await refreshStory();
  } catch (err) {
    $("worldMsg").textContent = err.message;
  }
}

async function deleteWorld() {
  if (!worldEditing) return;
  if (!confirm(tr("Delete this world? Novels that used it fall back to the account default."))) return;
  try {
    await api("DELETE", "/api/worlds/" + encodeURIComponent(worldEditing));
    worldEditing = null;
    $("worldEditor").hidden = true;
    await refreshWorldCache();
    if (current) await refreshStory();
  } catch (err) {
    $("worldMsg").textContent = err.message;
  }
}

async function saveDefaultWorld() {
  try {
    const data = await api("POST", "/api/worlds/default", { world: $("worldDefault").value || null });
    worldCache.default = data.default;
    $("worldDefaultMsg").textContent = tr("Saved.");
    if (current) await refreshStory();
  } catch (err) {
    $("worldDefaultMsg").textContent = err.message;
  }
}

// ---- Scenarios (settings panel): the account's opening messages, and how a new chat gets one.
let scenarioCache = { scenarios: [], mode: "off", fixed: null };
let scenarioEditing = null;   // the scenario ID being edited; null while a new one is made

async function refreshScenarioCache() {
  scenarioCache = await api("GET", "/api/scenarios");
  renderScenarioEditor();
}

function renderScenarioEditor() {
  const pick = $("scenarioPick");
  pick.replaceChildren(new Option(tr("New scenario"), ""));
  for (const s of scenarioCache.scenarios) pick.appendChild(new Option(s.name, s.id));
  pick.value = scenarioEditing || "";
  $("scenarioDelete").hidden = !scenarioEditing;

  $("scenarioMode").value = scenarioCache.mode;
  const fixed = $("scenarioFixed");
  fixed.replaceChildren();
  for (const s of scenarioCache.scenarios) fixed.appendChild(new Option(s.name, s.id));
  if (scenarioCache.fixed) fixed.value = scenarioCache.fixed;
  $("scenarioFixedRow").hidden = scenarioCache.mode !== "fixed";
}

function openScenario(id) {
  scenarioEditing = id || null;
  const item = id ? scenarioCache.scenarios.find((s) => s.id === id) : null;
  $("scenarioName").value = item ? item.name : "";
  $("scenarioText").value = item ? item.text : "";
  $("scenarioEditor").hidden = false;
  $("scenarioMsg").textContent = "";
  renderScenarioEditor();
}

async function saveScenario() {
  $("scenarioMsg").textContent = "";
  const body = { name: $("scenarioName").value, text: $("scenarioText").value };
  try {
    const saved = scenarioEditing
      ? await api("PUT", "/api/scenarios/" + encodeURIComponent(scenarioEditing), body)
      : await api("POST", "/api/scenarios", body);
    await refreshScenarioCache();
    openScenario(saved.id);
    $("scenarioMsg").textContent = tr("Saved.");
  } catch (err) {
    $("scenarioMsg").textContent = err.message;
  }
}

async function deleteScenario() {
  if (!scenarioEditing) return;
  if (!confirm(tr("Delete this scenario? A new chat that used it will stop offering an opening."))) return;
  try {
    await api("DELETE", "/api/scenarios/" + encodeURIComponent(scenarioEditing));
    scenarioEditing = null;
    $("scenarioEditor").hidden = true;
    await refreshScenarioCache();
  } catch (err) {
    $("scenarioMsg").textContent = err.message;
  }
}

async function saveScenarioMode() {
  $("scenarioModeMsg").textContent = "";
  const mode = $("scenarioMode").value;
  const fixed = mode === "fixed" ? ($("scenarioFixed").value || null) : null;
  if (mode === "fixed" && !fixed) {
    $("scenarioModeMsg").textContent = tr("Pick a scenario for new chats.");
    return;
  }
  try {
    const data = await api("POST", "/api/scenarios/mode", { mode, fixed });
    scenarioCache.mode = data.mode;
    scenarioCache.fixed = data.fixed;
    renderScenarioEditor();
    $("scenarioModeMsg").textContent = tr("Saved.");
  } catch (err) {
    $("scenarioModeMsg").textContent = err.message;
  }
}


$("newScenarioBtn").addEventListener("click", () => openScenario(null));
$("scenarioPick").addEventListener("change", (e) => openScenario(e.target.value || null));
$("scenarioSave").addEventListener("click", saveScenario);
$("scenarioDelete").addEventListener("click", deleteScenario);
$("scenarioMode").addEventListener("change", (e) => { $("scenarioFixedRow").hidden = e.target.value !== "fixed"; });
$("scenarioModeSave").addEventListener("click", saveScenarioMode);
$("newWorldBtn").addEventListener("click", () => openWorld(null));
$("worldPick").addEventListener("change", (e) => openWorld(e.target.value || null));
$("worldSave").addEventListener("click", saveWorld);
$("worldDelete").addEventListener("click", deleteWorld);
$("worldDefaultSave").addEventListener("click", saveDefaultWorld);
