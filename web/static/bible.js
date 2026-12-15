// Story bible and document import. Loaded the first time either one opens (see lazyFeature in app.js),
// so the chat page does not parse them until they are used. Shares app.js's globals ($, api, el, tr, current, busy).

// The story bible: a wiki page of this chat, built from every memory plus the first and last 30 messages.
// Characters met, places visited, items acquired, open questions and key events, with an overview on top.
// With the account switch on it is rebuilt after every dream; otherwise the reader rebuilds it by hand.
let bibleFor = null;

const BIBLE_HEADINGS = {
  characters_met: "Characters met",
  places_visited: "Places visited",
  items_acquired: "Items acquired",
  open_questions: "Open questions",
  key_events: "Key events",
};

function showBible(on) {
  $("bibleSection").hidden = !on;
  $("chatSection").hidden = on;
}

function renderBible(data) {
  $("bibleAuto").checked = !!data.on;
  showBibleNote(data);
  $("bibleErr").textContent = "";
  const body = $("bibleBody");
  body.textContent = "";
  const bible = data.bible;
  if (!bible) {
    $("bibleMeta").textContent = "";
    body.appendChild(el("p", tr("Nothing written yet. Regenerate to build the bible from everything remembered so far."), "muted"));
    return;
  }
  const when = bible.when ? MISO_I18N.date(bible.when) : "";
  $("bibleMeta").textContent = when ? tr("Written {when} for {n} messages", { when: when, n: bible.history }) : "";
  const groups = [];
  if (bible.overview) groups.push([tr("Overview"), el("p", bible.overview, "bible-overview")]);
  for (const [key, title] of Object.entries(BIBLE_HEADINGS)) {
    const items = bible[key] || [];
    if (items.length) {
      const list = el("ul", null, "bible-list");
      for (const item of items) list.appendChild(el("li", item));
      groups.push([tr(title), list]);
    }
  }
  if (!groups.length) {
    body.appendChild(el("p", tr("The last generation found nothing worth listing yet."), "muted"));
    return;
  }
  for (const [title, content] of groups) {
    const part = el("div", null, "bible-part");
    part.append(el("h2", title, "bible-head"), content);
    body.appendChild(part);
  }
}

function showBibleNote(data) {
  if (data.on && data.dream_on) {
    $("bibleAutoNote").textContent = tr("On. The bible is rebuilt after every dream of this character, from what it tidied plus everything else remembered.");
  } else if (data.on) {
    $("bibleAutoNote").textContent = tr("On. No dreams are scheduled for this character, so rebuild the bible by hand when you want it fresh.");
  } else {
    $("bibleAutoNote").textContent = tr("Autobuild after dreams is off. Rebuild the bible by hand here whenever you like.");
  }
}

async function openStoryBible() {
  if (busy || !current) return;
  const who = current;
  $("chatErr").textContent = "";
  $("bibleErr").textContent = "";
  try {
    const data = await api("GET", "/api/story-bible?character=" + encodeURIComponent(who));
    bibleFor = who;
    renderBible(data);
    showBible(true);
  } catch (err) {
    $("chatErr").textContent = err.message;
  }
}

$("bibleBack").addEventListener("click", () => showBible(false));

$("bibleRegen").addEventListener("click", async () => {
  if (!bibleFor || busy) return;
  $("bibleErr").textContent = "";
  $("bibleMsg").textContent = tr("Reading every memory plus the first and last 30 messages...");
  $("bibleRegen").disabled = true;
  try {
    renderBible(await api("POST", "/api/story-bible/regenerate", { character: bibleFor }));
    $("bibleMsg").textContent = tr("Written.");
  } catch (err) {
    $("bibleErr").textContent = err.message;
    $("bibleMsg").textContent = "";
  } finally {
    $("bibleRegen").disabled = false;
  }
});

$("bibleAuto").addEventListener("change", async (e) => {
  if (!bibleFor) return;
  try {
    await api("POST", "/api/settings", { story_bible: e.target.checked });
    renderBible(await api("GET", "/api/story-bible?character=" + encodeURIComponent(bibleFor)));
    $("bibleMsg").textContent = tr("Saved.");
  } catch (err) {
    $("bibleErr").textContent = err.message;
    e.target.checked = !e.target.checked;
  }
});


// Document import: a backstory, novel excerpt or setting document is read once and what it may be worth
// remembering is proposed. Memory Palace entries and memory-bank facts are shown for review; nothing
// enters memory until it is picked here.
let docFor = null;
let docMined = null;

function openDocImport() {
  if (!current) return;
  docFor = current;
  docMined = null;
  $("docFile").value = "";
  $("docImportBtn").disabled = true;
  $("docResults").textContent = "";
  $("docMsg").textContent = "";
  $("docSaveMsg").textContent = "";
  $("docSave").disabled = true;
  if (!$("docImportDlg").open) $("docImportDlg").showModal();
}

$("docFile").addEventListener("change", () => {
  $("docImportBtn").disabled = !$("docFile").files.length;
});

async function docMine() {
  const file = $("docFile").files[0];
  if (!file || busy) return;
  $("docMsg").textContent = tr("Reading...");
  $("docImportBtn").disabled = true;
  $("docResults").textContent = "";
  $("docSave").disabled = true;
  try {
    const r = await fetch("/api/memory/import-doc?character=" + encodeURIComponent(docFor), {
      method: "POST",
      headers: { "X-Requested-With": "roleplay", "Content-Type": "application/octet-stream",
                 "x-filename": encodeURIComponent(file.name) },
      credentials: "same-origin",
      body: await file.arrayBuffer(),
    });
    if (!r.ok) {
      let data = {};
      try { data = await r.json(); } catch (e) { /* no body */ }
      throw apiError(r.status, data);
    }
    docMined = await r.json();
    renderDocCandidates();
    $("docMsg").textContent = tr("Pick what to keep, then save.");
  } catch (err) {
    $("docMsg").textContent = err.message;
  } finally {
    $("docImportBtn").disabled = false;
  }
}

function renderDocCandidates() {
  const body = $("docResults");
  body.textContent = "";
  const mined = docMined || {};
  const entries = Array.isArray(mined.palace) ? mined.palace : [];
  const facts = Array.isArray(mined.facts) ? mined.facts : [];
  if (!entries.length && !facts.length) {
    body.appendChild(el("p", tr("Nothing worth keeping was found in this document."), "muted"));
    return;
  }
  if (entries.length) {
    const box = el("div", null, "doc-group");
    box.appendChild(el("h3", tr("Mind Palace entries"), "doc-head"));
    entries.forEach((entry, i) => {
      const row = el("label", null, "doc-candidate");
      const pick = el("input");
      pick.type = "checkbox"; pick.checked = true; pick.dataset.kind = "palace"; pick.dataset.index = String(i);
      row.appendChild(pick);
      row.appendChild(el("span", entry.title || tr("Untitled"), "doc-title"));
      if (entry.keys && entry.keys.length) row.appendChild(el("span", "(" + entry.keys.join(", ") + ")", "muted"));
      row.appendChild(el("span", " " + (entry.content || ""), "doc-text"));
      box.appendChild(row);
    });
    body.appendChild(box);
  }
  if (facts.length) {
    const box = el("div", null, "doc-group");
    box.appendChild(el("h3", tr("Memory facts"), "doc-head"));
    facts.forEach((fact, i) => {
      const row = el("label", null, "doc-candidate");
      const pick = el("input");
      pick.type = "checkbox"; pick.checked = true; pick.dataset.kind = "facts"; pick.dataset.index = String(i);
      row.appendChild(pick);
      row.appendChild(el("span", "[" + fact.section + "]", "doc-section"));
      row.appendChild(el("span", " " + (fact.text || ""), "doc-text"));
      box.appendChild(row);
    });
    body.appendChild(box);
  }
  $("docSave").disabled = false;
}

$("docImportBtn").addEventListener("click", docMine);

$("docSave").addEventListener("click", async () => {
  if (!docMined || busy) return;
  const entries = [], facts = [];
  for (const pick of $("docResults").querySelectorAll("input[data-kind]")) {
    if (!pick.checked) continue;
    const item = (docMined[pick.dataset.kind] || [])[Number(pick.dataset.index)];
    if (!item) continue;
    if (pick.dataset.kind === "palace") entries.push(item); else facts.push(item);
  }
  if (!entries.length && !facts.length) {
    $("docSaveMsg").textContent = tr("Nothing picked.");
    return;
  }
  $("docSaveMsg").textContent = tr("Saving...");
  try {
    const data = await api("POST", "/api/memory/import-doc/apply", { character: docFor, entries: entries, facts: facts });
    // the chat sessions were dropped on the server, so the next reply reads the new memory
    $("docSaveMsg").textContent = tr("Saved: {p} palace entries and {f} facts.", { p: data.palace_added, f: data.facts_added });
    $("docSave").disabled = true;
  } catch (err) {
    $("docSaveMsg").textContent = err.message;
  }
});

$("docCancel").addEventListener("click", () => $("docImportDlg").close());
