// Runs synchronously in <head> right after redesign.css (#uiTheme), so the chosen look's stylesheet
// loads before first paint without triggering a CSP inline-script block (script-src 'self').
try {
  var rpUi = localStorage.getItem("rp_ui");
  var rpLook = ["classic", "moon", "lantern", "plexiglass", "dusk"].indexOf(rpUi) < 0 ? "moon" : rpUi;
  if (rpLook === "dusk") rpLook = "plexiglass";
  if (rpLook === "classic") {
    var ui = document.getElementById("uiTheme");
    if (ui) ui.disabled = true;
    for (const h of ["/static/tokens.css", "/static/base.css"]) {
      const l = document.querySelector('link[href="' + h + '"]');
      if (l) l.disabled = true;
    }
  }
  if (rpLook === "moon" || rpLook === "lantern" || rpLook === "plexiglass") {
    document.documentElement.dataset.look = rpLook;
    document.write('<link id="lookSheet" rel="stylesheet" href="/static/' + rpLook + '.css">');
  }
} catch (e) { /* storage blocked: common.js will apply the default look */ }
