// The memory graph on the dream page: one character's remembered things as a small physics layout, in the way Obsidian's
// graph view lays out notes. Points take their colours from the --graph-* tokens, so they follow the look in use. Drag a
// point to move it; hover to read it. Nothing here changes the saved memory.
(function () {
  const KINDS = ["facts", "relationships", "locations", "plot", "secrets", "connections", "palace", "event", "outlook", "other"];
  const KIND_LABEL = {
    facts: "Key facts", relationships: "Relationships", locations: "Locations", plot: "Plot points",
    secrets: "Secrets", connections: "Connections", palace: "Mind Palace (automatic)", event: "Events",
    outlook: "Outlook changes", other: "Other",
  };
  // Resting length of a link, and how hard it pulls. Links the dreams wrote pull hardest; shared words only loosely.
  const REST = { connects: 70, then: 60, caused: 60, shared: 120 };
  const PULL = { connects: 0.03, then: 0.025, caused: 0.025, shared: 0.004 };
  const FALLBACK = { facts: "#4cc4ff", relationships: "#9b8cff", locations: "#4ade80", plot: "#ff8a8a", secrets: "#b6c2d6",
    connections: "#e9eff9", palace: "#5fb4d8", event: "#7fa8ff", outlook: "#8494ad", other: "#6b7a92" };

  let sim = null;          // { nodes, links, w, h, alpha }
  let colours = {};        // kind -> css colour, resolved from the theme
  let edgeColour = "#888";
  let textColour = "#eee";
  let hover = null;
  let drag = null;
  let frame = 0;
  let dpr = 1;
  let canvas = null;
  let ctx = null;

  const $ = (id) => document.getElementById(id);

  // Resolves the theme's colours. A probe element turns each var() into a plain colour the canvas can use.
  function resolveColours() {
    const probe = document.createElement("span");
    probe.style.display = "none";
    document.body.appendChild(probe);
    const read = (value, fallback) => {
      probe.style.color = value;
      const got = getComputedStyle(probe).color;
      return got && got !== "rgba(0, 0, 0, 0)" && got !== "" ? got : fallback;
    };
    const out = {};
    for (const k of KINDS) out[k] = read(`var(--graph-${k})`, FALLBACK[k]);
    edgeColour = read("var(--border-strong)", "#888");
    textColour = read("var(--ink)", "#eee");
    probe.remove();
    return out;
  }

  function shortText(text, max) {
    const s = String(text || "");
    return s.length > max ? s.slice(0, max - 1) + "..." : s;
  }

  // Lays the nodes out on a circle to start with, then lets the forces settle them.
  function startLayout(data, w, h) {
    const n = data.nodes.length;
    const byId = {};
    const nodes = data.nodes.map((d, i) => {
      const a = (i / Math.max(n, 1)) * Math.PI * 2;
      const node = Object.assign({}, d, {
        x: w / 2 + Math.cos(a) * w * 0.3, y: h / 2 + Math.sin(a) * h * 0.3, vx: 0, vy: 0, deg: 0, fixed: false,
      });
      byId[d.id] = node;
      return node;
    });
    const links = [];
    for (const e of data.edges) {
      const a = byId[e.from];
      const b = byId[e.to];
      if (!a || !b || a === b) continue;
      links.push({ a, b, rel: e.rel });
      a.deg += 1;
      b.deg += 1;
    }
    return { nodes, links, w, h, alpha: 1 };
  }

  // One step of the physics: every point pushes the others away, each link pulls its ends toward its resting length, and
  // a weak pull keeps the whole graph in the middle. Damping stops it from ringing; alpha cools it to rest.
  function step(s) {
    const { nodes, links } = s;
    const k = s.alpha;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) {
          dx = Math.random() - 0.5;
          dy = Math.random() - 0.5;
          d2 = 0.5;
        }
        const d = Math.sqrt(d2);
        const f = (900 * k) / d2;
        const ux = dx / d;
        const uy = dy / d;
        a.vx += ux * f;
        a.vy += uy * f;
        b.vx -= ux * f;
        b.vy -= uy * f;
      }
    }
    for (const l of links) {
      const dx = l.b.x - l.a.x;
      const dy = l.b.y - l.a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 0.01;
      const f = (d - (REST[l.rel] || 90)) * (PULL[l.rel] || 0.02) * k;
      const fx = (dx / d) * f;
      const fy = (dy / d) * f;
      l.a.vx += fx;
      l.a.vy += fy;
      l.b.vx -= fx;
      l.b.vy -= fy;
    }
    const cx = s.w / 2;
    const cy = s.h / 2;
    for (const p of nodes) {
      if (p.fixed) {
        p.vx = 0;
        p.vy = 0;
        continue;
      }
      p.vx = (p.vx + (cx - p.x) * 0.004 * k) * 0.8;
      p.vy = (p.vy + (cy - p.y) * 0.004 * k) * 0.8;
      p.x = Math.min(s.w - 12, Math.max(12, p.x + p.vx));
      p.y = Math.min(s.h - 12, Math.max(12, p.y + p.vy));
    }
    s.alpha *= 0.985;
  }

  function radius(p) {
    return 4 + Math.min(p.deg, 6) * 1.2;
  }

  function draw(s) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, s.w, s.h);
    ctx.lineWidth = 1;
    for (const l of s.links) {
      ctx.globalAlpha = l.rel === "shared" ? 0.25 : 0.6;
      ctx.strokeStyle = edgeColour;
      ctx.beginPath();
      ctx.moveTo(l.a.x, l.a.y);
      ctx.lineTo(l.b.x, l.b.y);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    const labelAll = s.nodes.length <= 45;
    ctx.font = "12px " + (getComputedStyle(document.body).fontFamily || "sans-serif");
    for (const p of s.nodes) {
      const r = radius(p);
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = colours[p.kind] || colours.other;
      ctx.fill();
      if (p === hover || p === drag) {
        ctx.lineWidth = 2;
        ctx.strokeStyle = textColour;
        ctx.stroke();
      }
      if (labelAll || p === hover) {
        // A label that would run past the right edge is drawn on the left of its point instead.
        const text = shortText(p.label, 30);
        const width = ctx.measureText(text).width;
        const left = p.x + r + 4 + width > s.w - 4;
        ctx.fillStyle = textColour;
        ctx.fillText(text, left ? p.x - r - 4 - width : p.x + r + 4, p.y + 4);
      }
    }
  }

  function pointAt(s, x, y) {
    let best = null;
    let bestD = Infinity;
    for (const p of s.nodes) {
      const d = Math.hypot(p.x - x, p.y - y);
      if (d <= radius(p) + 5 && d < bestD) {
        best = p;
        bestD = d;
      }
    }
    return best;
  }

  function localPoint(e) {
    const rect = canvas.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  function setDetail(p) {
    const text = p ? `${KIND_LABEL[p.kind] || KIND_LABEL.other}: ${p.full || p.label}` : tr("Hover a point to read it. Drag to move it.");
    $("dreamGraphDetail").textContent = text;
  }

  function loop() {
    if (!sim) return;
    if (sim.alpha > 0.005 || drag) step(sim);
    draw(sim);
    frame = requestAnimationFrame(loop);
  }

  function buildLegend(kinds) {
    const legend = $("dreamGraphLegend");
    legend.textContent = "";
    for (const k of KINDS) {
      const count = (kinds && kinds[k]) || 0;
      if (!count) continue;
      const item = document.createElement("span");
      item.className = "dream-graph-key";
      const dot = document.createElement("span");
      dot.className = "dream-graph-dot";
      dot.style.background = colours[k] || colours.other;
      item.append(dot, document.createTextNode(`${tr(KIND_LABEL[k])} ${count}`));
      legend.append(item);
    }
  }

  function fitCanvas() {
    const w = Math.max(280, Math.floor(canvas.getBoundingClientRect().width));
    const h = Math.max(320, Math.min(520, Math.round(w * 0.7)));
    dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.height = h + "px";
    return { w, h };
  }

  async function openGraph() {
    if (typeof dreamFor === "undefined" || !dreamFor) return;
    let data;
    try {
      data = await api("GET", "/api/dreams/graph?character=" + encodeURIComponent(dreamFor));
    } catch (err) {
      $("dreamGraphDetail").textContent = tr("The memory graph could not be loaded.");
      $("dreamGraphDlg").showModal();
      return;
    }
    // The dialog is shown first, so the canvas has its real width when it is sized.
    if (!$("dreamGraphDlg").open) $("dreamGraphDlg").showModal();
    colours = resolveColours();
    buildLegend(data.kinds);
    const empty = !data.nodes || !data.nodes.length;
    $("dreamGraphEmpty").hidden = !empty;
    canvas.hidden = empty;
    const size = fitCanvas();
    sim = empty ? null : startLayout(data, size.w, size.h);
    hover = null;
    drag = null;
    setDetail(null);
    cancelAnimationFrame(frame);
    if (sim) loop();
  }

  function closeGraph() {
    cancelAnimationFrame(frame);
    sim = null;
    drag = null;
    hover = null;
    if ($("dreamGraphDlg").open) $("dreamGraphDlg").close();
  }

  function init() {
    canvas = $("dreamGraphCanvas");
    ctx = canvas.getContext("2d");
    $("dreamGraphBtn").addEventListener("click", openGraph);
    $("dreamGraphClose").addEventListener("click", closeGraph);
    $("dreamGraphDlg").addEventListener("close", () => {
      cancelAnimationFrame(frame);
      sim = null;
    });

    canvas.addEventListener("pointerdown", (e) => {
      if (!sim) return;
      const pt = localPoint(e);
      const p = pointAt(sim, pt.x, pt.y);
      if (!p) return;
      drag = p;
      p.fixed = true;
      sim.alpha = Math.max(sim.alpha, 0.3);
      canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!sim) return;
      const pt = localPoint(e);
      if (drag) {
        drag.x = Math.min(sim.w - 12, Math.max(12, pt.x));
        drag.y = Math.min(sim.h - 12, Math.max(12, pt.y));
        sim.alpha = Math.max(sim.alpha, 0.1);
        return;
      }
      const p = pointAt(sim, pt.x, pt.y);
      if (p !== hover) {
        hover = p;
        setDetail(p);
        canvas.style.cursor = p ? "pointer" : "default";
      }
    });
    const release = () => {
      if (drag) drag.fixed = false;
      drag = null;
    };
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("pointerleave", () => {
      if (!drag) {
        hover = null;
        setDetail(null);
      }
    });

    // The colours follow the look: when the theme changes while the graph is open, they are read again.
    new MutationObserver(() => {
      if (!sim) return;
      colours = resolveColours();
      buildLegend(countKinds(sim.nodes));
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-look", "class"] });

    window.addEventListener("resize", () => {
      if (!sim || !$("dreamGraphDlg").open) return;
      const size = fitCanvas();
      sim.w = size.w;
      sim.h = size.h;
      sim.alpha = Math.max(sim.alpha, 0.2);
    });
  }

  function countKinds(nodes) {
    const out = {};
    for (const p of nodes) out[p.kind] = (out[p.kind] || 0) + 1;
    return out;
  }

  init();
})();
