/* GeoAttend Pro - shared UI helpers. Developer: Syed Abue Tayeb Al-Zeyed
 * No inline scripts anywhere (strict CSP). Page data comes from data-json attributes.
 */
(function () {
  "use strict";
  var GA = window.GA = window.GA || {};

  GA.csrf = function () { return document.body ? document.body.getAttribute("data-csrf") || "" : ""; };
  GA.data = function (id) {
    var el = document.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.getAttribute("data-json")); } catch (e) { return null; }
  };
  // Leaflet treats strings as HTML; names typed by users must go in as text.
  GA.text = function (s) { var e = document.createElement("span"); e.textContent = s; return e; };
  GA.toast = function (msg, kind) {
    var box = document.getElementById("toasts");
    if (!box) return;
    var el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = msg;
    box.appendChild(el);
    requestAnimationFrame(function () { el.classList.add("show"); });
    setTimeout(function () { el.classList.remove("show"); setTimeout(function () { el.remove(); }, 300); }, 4200);
  };
  GA.fmt = function (tpl, vals) {
    return String(tpl).replace(/\{(\w+)\}/g, function (m, k) { return vals && vals[k] !== undefined ? vals[k] : m; });
  };
  GA.haversine = function (a, b, c, d) {
    var R = 6371008.8, t = Math.PI / 180, dl = (c - a) * t, dg = (d - b) * t;
    var h = Math.sin(dl / 2) * Math.sin(dl / 2) + Math.cos(a * t) * Math.cos(c * t) * Math.sin(dg / 2) * Math.sin(dg / 2);
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
  };
  GA.post = function (url, form) {
    return fetch(url, { method: "POST", body: form, credentials: "same-origin", headers: { "X-CSRF-Token": GA.csrf(), "Accept": "application/json" } })
      .then(function (r) { return r.json().catch(function () { return { ok: false, message: "HTTP " + r.status }; }); });
  };
  GA.getJSON = function (url) {
    return fetch(url, { credentials: "same-origin", headers: { "Accept": "application/json" } }).then(function (r) { return r.json(); });
  };
  GA.clearCaches = function () {
    try {
      if (navigator.serviceWorker && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage({ type: "logout" });
      if (window.caches) caches.keys().then(function (ks) { ks.forEach(function (k) { caches.delete(k); }); });
    } catch (e) { /* ignore */ }
  };

  function ready(fn) { if (document.readyState !== "loading") fn(); else document.addEventListener("DOMContentLoaded", fn); }

  ready(function () {
    // flash messages rendered by the server
    [].forEach.call(document.querySelectorAll("[data-flash]"), function (el, i) {
      setTimeout(function () { el.classList.add("show"); }, 60 + i * 120);
      setTimeout(function () { el.classList.remove("show"); }, 5200 + i * 120);
    });
    // show / hide password
    [].forEach.call(document.querySelectorAll("[data-eye]"), function (b) {
      b.addEventListener("click", function () {
        var inp = document.querySelector(b.getAttribute("data-eye"));
        if (inp) inp.type = inp.type === "password" ? "text" : "password";
      });
    });
    // confirm dangerous actions
    [].forEach.call(document.querySelectorAll("form[data-confirm]"), function (f) {
      f.addEventListener("submit", function (e) { if (!window.confirm(f.getAttribute("data-confirm"))) e.preventDefault(); });
    });
    // clear caches on logout
    [].forEach.call(document.querySelectorAll("form[data-logout]"), function (f) { f.addEventListener("submit", GA.clearCaches); });
    // auto-submit selects
    [].forEach.call(document.querySelectorAll("[data-autosubmit]"), function (s) { s.addEventListener("change", function () { s.form.submit(); }); });
    // range <-> number sync
    [].forEach.call(document.querySelectorAll("input[type=range][data-range]"), function (r) {
      var num = document.querySelector(r.getAttribute("data-range"));
      function paint() { var p = (r.value - r.min) / (r.max - r.min) * 100; r.style.setProperty("--p", p + "%"); }
      r.addEventListener("input", function () { if (num) num.value = r.value; paint(); r.dispatchEvent(new Event("ga-change")); });
      if (num) num.addEventListener("input", function () { var v = parseInt(num.value, 10); if (!isNaN(v)) { r.value = v; paint(); r.dispatchEvent(new Event("ga-change")); } });
      paint();
    });
    // password strength / rules
    var np = document.getElementById("newpw");
    if (np) {
      var cf = document.getElementById("confirmpw"), match = document.getElementById("match"), bars = document.querySelectorAll("#strength i");
      var check = function () {
        var v = np.value, rules = { len: v.length >= 10, up: /[A-Z]/.test(v), low: /[a-z]/.test(v), num: /[0-9]/.test(v) || /[^A-Za-z0-9]/.test(v) };
        var score = 0;
        Object.keys(rules).forEach(function (k) {
          var el = document.querySelector('[data-rule="' + k + '"]');
          if (el) el.classList.toggle("ok", rules[k]);
          if (rules[k]) score++;
        });
        [].forEach.call(bars, function (b, i) { b.className = i < score ? "s" + score : ""; });
        if (match && cf) match.classList.toggle("ok", cf.value.length > 0 && cf.value === v);
      };
      np.addEventListener("input", check);
      if (cf) cf.addEventListener("input", check);
      check();
    }
    // copy buttons
    [].forEach.call(document.querySelectorAll("[data-copy]"), function (b) {
      b.addEventListener("click", function () {
        var el = document.querySelector(b.getAttribute("data-copy"));
        if (el && navigator.clipboard) navigator.clipboard.writeText(el.value || el.textContent);
      });
    });
    // PWA install prompt
    var deferred = null;
    window.addEventListener("beforeinstallprompt", function (e) {
      e.preventDefault(); deferred = e;
      [].forEach.call(document.querySelectorAll("[data-install]"), function (b) { b.classList.remove("hidden"); });
    });
    [].forEach.call(document.querySelectorAll("[data-install]"), function (b) {
      b.addEventListener("click", function () { if (deferred) { deferred.prompt(); deferred = null; b.classList.add("hidden"); } });
    });
  });

  // service worker (scope "/"); only registered on secure contexts
  if ("serviceWorker" in navigator && window.isSecureContext && window.top === window.self) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {}); });
  }
})();

// Language dropdown: switch as soon as a language is picked (no inline handlers - strict CSP)
document.addEventListener("change", function (e) {
  var s = e.target;
  if (s && s.classList && s.classList.contains("js-lang")) { s.form.submit(); }
});
