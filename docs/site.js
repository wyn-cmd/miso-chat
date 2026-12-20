// Theme switcher, light/dark toggle, live screenshot preview, and install tabs for Miso Chat's product page.
(function () {
  const LOOKS = {
    moon: {
      label: "Moonlit",
      prefix: "moonlit",
      themeColor: { dark: "#0b1016", light: "#eff3f7" },
    },
    lantern: {
      label: "Lantern",
      prefix: "lantern",
      themeColor: { dark: "#18130f", light: "#f5eedf" },
    },
    plexiglass: {
      label: "Plexiglass",
      prefix: "dusk",
      themeColor: { dark: "#071320", light: "#f4f9ff" },
    },
    hyacinth: {
      label: "Hyacinth",
      prefix: "hyacinth",
      themeColor: { dark: "#020307", light: "#f6f8fc" },
    },
  };
  const LOOK_ORDER = ["moon", "lantern", "plexiglass", "hyacinth"];
  const LOOK_KEY = "miso_site_look";
  const MODE_KEY = "miso_site_mode";
  const RELEASE_CACHE_KEY = "miso_site_latest_release";
  const RELEASE_CACHE_TTL_MS = 15 * 60 * 1000;
  const RELEASES_API = "https://api.github.com/repos/wyn-cmd/miso-chat/releases/latest";
  const VERSION_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/;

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

  function applyReleaseVersion(rawTag) {
    if (typeof rawTag !== "string") return;
    const version = rawTag.trim().replace(/^v/i, "");
    if (!VERSION_RE.test(version)) return;

    document.querySelectorAll("[data-release-badge]").forEach((el) => {
      el.textContent = "v" + version;
    });
    document.querySelectorAll("[data-release-download]").forEach((el) => {
      el.textContent = "Download v" + version;
    });
    document.querySelectorAll("[data-release-packages]").forEach((el) => {
      el.textContent =
        "# Debian / Ubuntu\n" +
        "sudo apt install ./miso-chat_" + version + "_all.deb\n\n" +
        "# Fedora / RPM\n" +
        "sudo dnf install ./miso-chat-" + version + "-1.noarch.rpm";
    });
  }

  async function syncLatestRelease() {
    try {
      const cached = sessionStorage.getItem(RELEASE_CACHE_KEY);
      if (cached) {
        const parsed = JSON.parse(cached);
        if (parsed && parsed.tag && Date.now() - parsed.at < RELEASE_CACHE_TTL_MS) {
          applyReleaseVersion(parsed.tag);
          return;
        }
      }
    } catch (e) { /* storage unavailable */ }

    if (typeof fetch !== "function") return;
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), 4000) : null;
    try {
      const res = await fetch(RELEASES_API, {
        headers: { Accept: "application/vnd.github+json" },
        signal: controller ? controller.signal : undefined,
      });
      if (!res.ok) return;
      const data = await res.json();
      if (!data || !data.tag_name) return;
      applyReleaseVersion(data.tag_name);
      try {
        sessionStorage.setItem(
          RELEASE_CACHE_KEY,
          JSON.stringify({ tag: data.tag_name, at: Date.now() })
        );
      } catch (e) { /* storage unavailable */ }
    } catch (e) {
      /* offline or rate-limited: keep the version baked into index.html */
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  let dom = {};

  function updatePreview() {
    const info = LOOKS[currentLook];
    if (!dom.previewImg) return;
    const nextSrc = "screenshots/" + info.prefix + "-" + currentDevice + "-" + currentView + ".png";
    if (dom.previewImg.getAttribute("src") !== nextSrc) {
      dom.previewImg.classList.add("is-swapping");
      dom.previewImg.src = nextSrc;
    }
    dom.previewImg.alt = info.label + " theme " + currentView + " view on " + currentDevice;
    if (dom.previewStage) dom.previewStage.classList.toggle("phone", currentDevice === "phone");
    if (dom.previewLabel) dom.previewLabel.textContent = info.label + " / " + currentView + " (" + currentDevice + ")";
  }

  function applyTheme() {
    root.dataset.look = currentLook;
    root.dataset.theme = currentMode;
    try {
      localStorage.setItem(LOOK_KEY, currentLook);
      localStorage.setItem(MODE_KEY, currentMode);
    } catch (e) { /* storage unavailable */ }

    const info = LOOKS[currentLook];
    if (dom.metaTheme && info.themeColor && info.themeColor[currentMode]) {
      dom.metaTheme.setAttribute("content", info.themeColor[currentMode]);
    }
    if (dom.labelEl) dom.labelEl.textContent = info.label;

    dom.lookButtons.forEach((el) => {
      const active = el.dataset.pickLook === currentLook;
      if (el.getAttribute("role") === "menuitemradio") el.setAttribute("aria-checked", String(active));
      else el.setAttribute("aria-pressed", String(active));
    });

    if (dom.modeBtn) {
      const isDark = currentMode === "dark";
      const label = isDark ? "Switch to light mode" : "Switch to dark mode";
      dom.modeBtn.setAttribute("aria-label", label);
      dom.modeBtn.title = label;
      if (dom.sunIcon) dom.sunIcon.hidden = !isDark;
      if (dom.moonIcon) dom.moonIcon.hidden = isDark;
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
    const previewImg = document.getElementById("previewImg");
    const viewButtons = Array.from(document.querySelectorAll("[data-view]"));
    const deviceButtons = Array.from(document.querySelectorAll("[data-device]"));
    const tabButtons = Array.from(document.querySelectorAll(".tab-btn"));
    const installPanels = Array.from(document.querySelectorAll(".install-panel"));

    dom = {
      previewImg,
      previewStage: document.getElementById("previewStage"),
      previewLabel: document.getElementById("previewLabel"),
      metaTheme: document.querySelector('meta[name="theme-color"]'),
      labelEl: document.getElementById("lookBtnLabel"),
      modeBtn,
      sunIcon: modeBtn ? modeBtn.querySelector(".icon-sun") : null,
      moonIcon: modeBtn ? modeBtn.querySelector(".icon-moon") : null,
      lookButtons: Array.from(document.querySelectorAll("[data-pick-look]")),
    };

    if (previewImg) {
      const clearSwapping = () => previewImg.classList.remove("is-swapping");
      previewImg.addEventListener("load", clearSwapping);
      previewImg.addEventListener("error", clearSwapping);
    }

    if (menuBtn && menu) {
      const menuItems = Array.from(menu.querySelectorAll('[role="menuitemradio"]'));
      menuBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const open = menu.hidden;
        menu.hidden = !open;
        menuBtn.setAttribute("aria-expanded", String(open));
        if (open) {
          const active = menuItems.find((el) => el.getAttribute("aria-checked") === "true") || menuItems[0];
          if (active) active.focus();
        }
      });
      menu.addEventListener("keydown", (e) => {
        const idx = menuItems.indexOf(document.activeElement);
        if (e.key === "ArrowDown") {
          e.preventDefault();
          menuItems[(idx + 1) % menuItems.length].focus();
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          menuItems[(idx - 1 + menuItems.length) % menuItems.length].focus();
        } else if (e.key === "Home") {
          e.preventDefault();
          menuItems[0].focus();
        } else if (e.key === "End") {
          e.preventDefault();
          menuItems[menuItems.length - 1].focus();
        }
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

    dom.lookButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        setLook(btn.dataset.pickLook);
        if (menu) {
          menu.hidden = true;
          if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
        }
      });
    });

    viewButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        currentView = btn.dataset.view;
        viewButtons.forEach((b) => {
          b.setAttribute("aria-pressed", String(b === btn));
        });
        updatePreview();
      });
    });

    deviceButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        currentDevice = btn.dataset.device;
        deviceButtons.forEach((b) => {
          b.setAttribute("aria-pressed", String(b === btn));
        });
        updatePreview();
      });
    });

    // Install tabs
    tabButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        tabButtons.forEach((b) => {
          b.setAttribute("aria-selected", String(b === btn));
        });
        installPanels.forEach((p) => {
          p.hidden = p.id !== "panel-" + target;
        });
      });
    });

    // Copy buttons
    document.querySelectorAll(".copy-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pre = btn.parentElement.querySelector("pre");
        if (!pre) return;
        const prev = btn.textContent;
        try {
          await navigator.clipboard.writeText(pre.textContent.trim());
          btn.textContent = "Copied";
        } catch (e) {
          btn.textContent = "Copy failed";
        }
        setTimeout(() => { btn.textContent = prev; }, 1400);
      });
    });

    applyTheme();
    syncLatestRelease();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initControls);
  else initControls();
})();
