// Theme switcher, light/dark toggle, live screenshot preview, and install tabs for Miso Chat's product page.
(function () {
  const LOOKS = {
    moon: { label: "Moonlit", prefix: "moonlit", note: "Cool slate, silver-teal accents, flat tonal depth" },
    lantern: { label: "Lantern", prefix: "lantern", note: "Warm soot and washi paper, Young Serif, amber lamp glow" },
    plexiglass: { label: "Plexiglass", prefix: "dusk", note: "Frosted translucent glass panes over glowing blue orbs" },
    hyacinth: { label: "Hyacinth", prefix: "hyacinth", note: "Classic 1.4.1 midnight canvas with electric sky and violet" },
  };
  const LOOK_ORDER = ["moon", "lantern", "plexiglass", "hyacinth"];
  const LOOK_KEY = "miso_site_look";
  const MODE_KEY = "miso_site_mode";

  const root = document.documentElement;
  let currentLook = "moon";
  let currentMode = "dark";
  let currentView = "chat";
  let currentDevice = "desktop";

  try {
    const savedLook = localStorage.getItem(LOOK_KEY);
    if (savedLook && LOOKS[savedLook]) currentLook = savedLook;
    const savedMode = localStorage.getItem(MODE_KEY);
    if (savedMode === "light" || savedMode === "dark") currentMode = savedMode;
  } catch (e) { /* storage unavailable */ }

  function updatePreview() {
    const info = LOOKS[currentLook];
    const img = document.getElementById("previewImg");
    const stage = document.getElementById("previewStage");
    const label = document.getElementById("previewLabel");
    if (!img) return;
    img.src = "screenshots/" + info.prefix + "-" + currentDevice + "-" + currentView + ".png";
    img.alt = info.label + " theme " + currentView + " view on " + currentDevice;
    stage.classList.toggle("phone", currentDevice === "phone");
    if (label) label.textContent = info.label + " / " + currentView + " (" + currentDevice + ")";
  }

  function applyTheme() {
    root.dataset.look = currentLook;
    root.dataset.theme = currentMode;
    try {
      localStorage.setItem(LOOK_KEY, currentLook);
      localStorage.setItem(MODE_KEY, currentMode);
    } catch (e) { /* storage unavailable */ }

    const info = LOOKS[currentLook];
    const labelEl = document.getElementById("lookBtnLabel");
    if (labelEl) labelEl.textContent = info.label;

    document.querySelectorAll("[data-pick-look]").forEach((el) => {
      const active = el.dataset.pickLook === currentLook;
      if (el.getAttribute("role") === "menuitemradio") el.setAttribute("aria-checked", String(active));
      else el.setAttribute("aria-pressed", String(active));
    });

    const modeBtn = document.getElementById("modeToggle");
    if (modeBtn) {
      const isDark = currentMode === "dark";
      modeBtn.setAttribute("aria-label", isDark ? "Switch to light mode" : "Switch to dark mode");
      modeBtn.title = isDark ? "Switch to light mode" : "Switch to dark mode";
      const sun = modeBtn.querySelector(".icon-sun");
      const moon = modeBtn.querySelector(".icon-moon");
      if (sun) sun.hidden = !isDark;
      if (moon) moon.hidden = isDark;
    }

    updatePreview();
  }

  function setLook(look) {
    if (!LOOKS[look]) return;
    currentLook = look;
    applyTheme();
  }

  function toggleMode() {
    currentMode = currentMode === "dark" ? "light" : "dark";
    applyTheme();
  }

  function randBetween(a, b) {
    return a + Math.random() * (b - a);
  }

  // Same drifting circle field as Miso Chat's common.js (circleField + mountPageField).
  function mountAmbientField() {
    if (!document.body || document.querySelector(".ambient-field")) return;
    const field = document.createElement("span");
    field.className = "ambient-field";
    field.setAttribute("aria-hidden", "true");
    for (let i = 0; i < 3; i++) {
      const c = document.createElement("span");
      c.className = "ambient-circle";
      c.style.setProperty("--tone", "var(--tone-" + ((i % 3) + 1) + ")");
      c.style.setProperty("--a", Math.round(randBetween(14, 30)) + "%");
      c.style.setProperty("--s", randBetween(20, 39).toFixed(1) + "cqmax");
      for (let k = 0; k < 4; k++) {
        c.style.setProperty("--x" + k, randBetween(-10, 110).toFixed(1) + "cqw");
        c.style.setProperty("--y" + k, randBetween(-10, 110).toFixed(1) + "cqh");
      }
      const pace = 71 + Math.floor(Math.random() * 10);
      const start = Math.random();
      c.style.setProperty("--cd", pace.toFixed(1) + "s");
      c.style.setProperty("--cs", (-start * pace).toFixed(1) + "s");
      field.appendChild(c);
    }
    document.body.prepend(field);
  }

  function initControls() {
    mountAmbientField();
    const menuBtn = document.getElementById("lookMenuBtn");
    const menu = document.getElementById("lookMenu");
    const cycleBtn = document.getElementById("cycleLookBtn");
    const modeBtn = document.getElementById("modeToggle");

    if (menuBtn && menu) {
      menuBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const open = menu.hidden;
        menu.hidden = !open;
        menuBtn.setAttribute("aria-expanded", String(open));
      });
      document.addEventListener("click", (e) => {
        if (!menu.hidden && !menu.contains(e.target) && e.target !== menuBtn) {
          menu.hidden = true;
          menuBtn.setAttribute("aria-expanded", "false");
        }
      });
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !menu.hidden) {
          menu.hidden = true;
          menuBtn.setAttribute("aria-expanded", "false");
          menuBtn.focus();
        }
      });
    }

    if (cycleBtn) {
      cycleBtn.addEventListener("click", () => {
        const idx = LOOK_ORDER.indexOf(currentLook);
        setLook(LOOK_ORDER[(idx + 1) % LOOK_ORDER.length]);
      });
    }

    if (modeBtn) modeBtn.addEventListener("click", toggleMode);

    document.querySelectorAll("[data-pick-look]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setLook(btn.dataset.pickLook);
        if (menu) {
          menu.hidden = true;
          if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
        }
      });
    });

    document.querySelectorAll("[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        currentView = btn.dataset.view;
        document.querySelectorAll("[data-view]").forEach((b) => {
          b.setAttribute("aria-pressed", String(b === btn));
        });
        updatePreview();
      });
    });

    document.querySelectorAll("[data-device]").forEach((btn) => {
      btn.addEventListener("click", () => {
        currentDevice = btn.dataset.device;
        document.querySelectorAll("[data-device]").forEach((b) => {
          b.setAttribute("aria-pressed", String(b === btn));
        });
        updatePreview();
      });
    });

    // Install tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.setAttribute("aria-selected", String(b === btn));
        });
        document.querySelectorAll(".install-panel").forEach((p) => {
          p.hidden = p.id !== "panel-" + target;
        });
      });
    });

    // Copy buttons
    document.querySelectorAll(".copy-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pre = btn.parentElement.querySelector("pre");
        if (!pre) return;
        try {
          await navigator.clipboard.writeText(pre.textContent.trim());
          const prev = btn.textContent;
          btn.textContent = "Copied";
          setTimeout(() => { btn.textContent = prev; }, 1400);
        } catch (e) { /* clipboard blocked */ }
      });
    });

    applyTheme();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initControls);
  else initControls();
})();
