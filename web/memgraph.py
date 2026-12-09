# The memory graph: one character's remembered things as nodes, and the links between them as edges, for the dream page's
# graph view. Nodes come from memory.md (each fact, by its section), the automatic Mind Palace entries, the event memory
# and its outlook lines. Edges are the links the dreams wrote: a CONNECT line joins the facts it names, and an event's
# "after" link joins it to the event that led to it. Facts and events that share several meaningful words get a weaker
# "shared" edge. Nothing here calls a model; it only reads what is saved.
import os
import re

from web import eventgraph, palace

MAX_SHARED = 3        # weaker shared-word edges kept per node, the strongest first
MIN_SHARED = 2        # shared meaningful words needed for a shared-word edge
MIN_FACT_MATCH = 8    # shortest fact text that a connection line is taken to name

# The section names as they appear in memory.md, and the kind each one is drawn as.
SECTION_KIND = {
    "locations": "locations",
    "relationships": "relationships",
    "major plot points": "plot",
    "key facts": "facts",
    "secrets / hidden motivations": "secrets",
    "connections": "connections",
}
KINDS = ("facts", "relationships", "locations", "plot", "secrets", "connections", "palace", "event", "outlook", "other")


def _section_kind(header):
    # The kind for a "## Name" header. Matching ignores case; a header nobody knows is drawn as "other".
    return SECTION_KIND.get(str(header or "").strip().lower(), "other")


def _bank_nodes(text):
    # One node per bullet line under a section header. Header lines and blank lines are not facts.
    nodes, kind = [], "other"
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("## "):
            kind = _section_kind(line[3:])
            continue
        if line.startswith("#") or not line:
            continue
        label = re.sub(r"^[-*+]\s*", "", line).strip()
        if label:
            nodes.append({"id": f"f{len(nodes) + 1}", "kind": kind, "label": label[:140], "full": label})
    return nodes


def _norm(text):
    # Lower case, with bullets and punctuation dropped and spacing collapsed, so "Sam likes tea." matches "Sam likes tea,".
    text = re.sub(r"^[-*+]\s*", "", str(text or "").strip()).lower()
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())


def build(memory_text, palace_entries, graph):
    # The whole graph as {"nodes": [...], "edges": [...], "kinds": {kind: count}}. memory_text is memory.md, palace_entries
    # the character's entries as palace.load_all reads them, graph the event memory (eventgraph.load).
    nodes = _bank_nodes(memory_text)
    edges = []
    # Connection lines name facts already in the bank, so each connection is joined to the facts its text contains.
    facts = [n for n in nodes if n["kind"] != "connections"]
    for conn in (n for n in nodes if n["kind"] == "connections"):
        text = _norm(conn["full"])
        for fact in facts:
            name = _norm(fact["full"])
            if len(name) >= MIN_FACT_MATCH and name in text:
                edges.append({"from": conn["id"], "to": fact["id"], "rel": "connects"})
    # Automatic palace entries are drawn beside the bank, with their own kind.
    for i, e in enumerate(p for p in palace_entries if p.get("auto")):
        title = str(e.get("title") or "").strip() or str(e.get("text") or "").strip()[:80]
        nodes.append({"id": f"p{i + 1}", "kind": "palace", "label": title[:140], "full": str(e.get("text") or title)})
    # Events, with the links the dreams wrote between them, and the outlook lines.
    for node in graph.get("nodes", []):
        label = str(node.get("event") or "").strip()
        full = " | ".join(str(node.get(k) or "") for k in ("actor", "event", "belief", "consequence")).strip(" |")
        nodes.append({"id": "v" + str(node.get("id")), "kind": "event", "label": label[:140], "full": full})
    for ed in graph.get("edges", []):
        if ed.get("rel") in ("then", "caused"):
            edges.append({"from": "v" + str(ed["from"]), "to": "v" + str(ed["to"]), "rel": ed["rel"]})
    for i, line in enumerate(graph.get("evolving", [])):
        text = str(line.get("text") if isinstance(line, dict) else line or "").strip()
        if text:
            nodes.append({"id": f"o{i + 1}", "kind": "outlook", "label": text[:140], "full": text})
    edges += _shared_edges([n for n in nodes if n["kind"] not in ("connections", "outlook")])
    counts = {}
    for n in nodes:
        counts[n["kind"]] = counts.get(n["kind"], 0) + 1
    return {"nodes": nodes, "edges": edges, "kinds": counts}


def _shared_edges(nodes):
    # Pairs of nodes that share at least MIN_SHARED meaningful words. Each node keeps its MAX_SHARED strongest links.
    words = {n["id"]: eventgraph._words(n["full"]) for n in nodes}
    pairs = []
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            shared = len(words[a["id"]] & words[b["id"]])
            if shared >= MIN_SHARED:
                pairs.append((shared, a["id"], b["id"]))
    pairs.sort(reverse=True)
    used = {}
    out = []
    for shared, a, b in pairs:
        if used.get(a, 0) >= MAX_SHARED or used.get(b, 0) >= MAX_SHARED:
            continue
        used[a] = used.get(a, 0) + 1
        used[b] = used.get(b, 0) + 1
        out.append({"from": a, "to": b, "rel": "shared"})
    return out


def read(state_dir, palace_dir):
    # The graph for one character, from its saved files. A missing or damaged file adds nothing.
    try:
        with open(os.path.join(state_dir, "memory.md"), encoding="utf-8") as f:
            memory_text = f.read()
    except OSError:
        memory_text = ""
    entries, _cfg = palace.load_all(palace_dir)
    return build(memory_text, entries, eventgraph.load(eventgraph_path(state_dir)))


def eventgraph_path(state_dir):
    return os.path.join(state_dir, eventgraph.FILE)
