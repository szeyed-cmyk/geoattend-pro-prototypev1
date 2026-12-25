/* GeoAttend Pro - admin maps (locations list + editable location form). Developer: Syed Abue Tayeb Al-Zeyed */
(function () {
  "use strict";
  var GA = window.GA;
  function pin(cls) { return L.divIcon({ className: "", html: '<div class="ga-pin ' + (cls || "") + '"></div>', iconSize: [30, 30], iconAnchor: [15, 30] }); }

  function parseCoords(text) {
    text = (text || "").trim();
    var pats = [/!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,3}\.\d+)/,
      /\/maps\/(?:search|place|dir)\/(?:[^?#\s]*\/)?(-?\d{1,2}\.\d+)(?:\s|\+|%2C|%2c|,|%20)+(?:\s|\+|%20)*(-?\d{1,3}\.\d+)/,
      /@(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)/,
      /[?&](?:q|query|ll|destination)=(-?\d{1,2}\.\d+)(?:,|%2C)\s*(-?\d{1,3}\.\d+)/i,
      /^\s*\(?\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*\)?\s*$/];
    for (var i = 0; i < pats.length; i++) {
      var m = pats[i].exec(text);
      if (m) { var a = parseFloat(m[1]), b = parseFloat(m[2]); if (Math.abs(a) <= 90 && Math.abs(b) <= 180) return [a, b]; }
    }
    return null;
  }

  // Google Maps shared short links carry no coordinates; the server resolves them (SSRF-safe allowlist).
  function isShortLink(text) {
    text = (text || "").trim();
    if (!/^https?:\/\//i.test(text) && /^(?:maps\.app\.goo\.gl\/|goo\.gl\/maps\/)/i.test(text)) text = "https://" + text;
    var u;
    try { u = new URL(text); } catch (e) { return false; }
    if (u.protocol !== "https:" || u.port || u.username || u.password) return false;
    var h = u.hostname.toLowerCase();
    if (h === "maps.app.goo.gl") return /^\/[A-Za-z0-9_-]{1,64}\/?$/.test(u.pathname);
    return h === "goo.gl" && /^\/maps\/[A-Za-z0-9_-]{1,64}\/?$/.test(u.pathname);
  }

  function listMap(D) {
    var map = L.map("lm", { zoomControl: true });
    L.tileLayer(D.tiles.url, { maxZoom: 19, attribution: D.tiles.attribution }).addTo(map);
    var layers = {}, bounds = [];
    D.locations.forEach(function (l) {
      var col = l.active ? "#2563EB" : "#94A3B8";
      var c = L.circle([l.lat, l.lng], { radius: l.r, color: col, weight: 2, fillColor: col, fillOpacity: l.active ? 0.14 : 0.08, dashArray: l.active ? null : "6 6" }).addTo(map);
      var m = L.marker([l.lat, l.lng], { icon: pin(l.active ? "" : "off") }).addTo(map).bindTooltip(GA.text(l.name), { direction: "top", offset: [0, -28] });
      layers[l.id] = { c: c, m: m, l: l };
      bounds.push([l.lat, l.lng]);
      m.on("click", function () { select(l.id, false); });
    });
    if (bounds.length) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 }); else map.setView([23.7925, 90.4148], 12);
    function select(id, pan) {
      [].forEach.call(document.querySelectorAll(".loc-card"), function (c) { c.classList.toggle("sel", c.getAttribute("data-id") === String(id)); });
      Object.keys(layers).forEach(function (k) { layers[k].m.setIcon(pin(String(k) === String(id) ? "sel" : (layers[k].l.active ? "" : "off"))); });
      if (pan && layers[id]) map.fitBounds(layers[id].c.getBounds(), { padding: [60, 60], maxZoom: 17 });
    }
    [].forEach.call(document.querySelectorAll(".loc-card"), function (card) {
      card.addEventListener("click", function (e) { if (e.target.closest("a,button,form")) return; select(card.getAttribute("data-id"), true); });
    });
  }

  function formMap(D) {
    var lat = document.getElementById("lat"), lng = document.getElementById("lng"), rnum = document.getElementById("rnum"), rr = document.getElementById("rr");
    var big = document.getElementById("rbig"), nm = document.getElementById("nm");
    var map = L.map("fm", { zoomControl: true }).setView([D.lat, D.lng], 16);
    L.tileLayer(D.tiles.url, { maxZoom: 19, attribution: D.tiles.attribution }).addTo(map);
    var ll = [D.lat, D.lng];
    var circle = L.circle(ll, { radius: D.r, color: "#2563EB", weight: 2, fillColor: "#3B82F6", fillOpacity: 0.15 }).addTo(map);
    var marker = L.marker(ll, { draggable: true, icon: pin("sel"), autoPan: true }).addTo(map).bindTooltip(GA.text(D.name), { permanent: true, direction: "top", offset: [0, -30], className: "ga-lbl" });
    map.fitBounds(circle.getBounds(), { padding: [50, 50], maxZoom: 18 });
    function setPoint(a, b, fit) {
      marker.setLatLng([a, b]); circle.setLatLng([a, b]);
      lat.value = a.toFixed(6); lng.value = b.toFixed(6);
      if (fit) map.fitBounds(circle.getBounds(), { padding: [50, 50], maxZoom: 18 });
    }
    marker.on("drag", function (e) { var p = e.target.getLatLng(); circle.setLatLng(p); lat.value = p.lat.toFixed(6); lng.value = p.lng.toFixed(6); });
    map.on("click", function (e) { setPoint(e.latlng.lat, e.latlng.lng, false); });
    function onRadius() { var r = Math.max(10, Math.min(2000, parseInt(rnum.value, 10) || 10)); circle.setRadius(r); big.textContent = r; }
    rr.addEventListener("ga-change", onRadius); rnum.addEventListener("input", onRadius);
    if (rr) rr.addEventListener("change", function () { map.fitBounds(circle.getBounds(), { padding: [40, 40], maxZoom: 18 }); });
    [].forEach.call(document.querySelectorAll("[data-r]"), function (c) {
      c.addEventListener("click", function () { rnum.value = c.getAttribute("data-r"); rr.value = rnum.value; rr.dispatchEvent(new Event("input")); onRadius(); map.fitBounds(circle.getBounds(), { padding: [50, 50] }); });
    });
    [lat, lng].forEach(function (inp) {
      inp.addEventListener("change", function () { var a = parseFloat(lat.value), b = parseFloat(lng.value); if (!isNaN(a) && !isNaN(b) && Math.abs(a) <= 90 && Math.abs(b) <= 180) setPoint(a, b, true); });
    });
    nm.addEventListener("input", function () { marker.setTooltipContent(GA.text(nm.value || "New location")); });
    var applyBtn = document.getElementById("applyPaste");
    applyBtn.addEventListener("click", function () {
      var box = document.getElementById("paste"), text = box.value;
      var p = parseCoords(text);
      if (p) { setPoint(p[0], p[1], true); box.value = ""; return; }
      if (!isShortLink(text)) { GA.toast(applyBtn.getAttribute("data-bad") || "23.7962, 90.4062 ?", "error"); return; }
      if (applyBtn.disabled) return;
      applyBtn.disabled = true;
      var label = applyBtn.textContent;
      applyBtn.textContent = applyBtn.getAttribute("data-working") || "Reading link...";
      var fd = new FormData();
      fd.append("link", text.trim());
      GA.post("/admin/locations/resolve-link", fd).then(function (res) {
        if (res && res.ok && isFinite(res.lat) && isFinite(res.lng) && Math.abs(res.lat) <= 90 && Math.abs(res.lng) <= 180) {
          setPoint(res.lat, res.lng, true);
          box.value = "";
        } else {
          GA.toast((res && res.message) || applyBtn.getAttribute("data-failed") || "Could not read that Google Maps link.", "error");
        }
      }).catch(function () {
        GA.toast(applyBtn.getAttribute("data-failed") || "Could not read that Google Maps link.", "error");
      }).then(function () { applyBtn.disabled = false; applyBtn.textContent = label; });
    });
    // "Use my current location": same best-fix logic as the employee screen. Watch the phone's location services
    // for up to 12 s, keep the most accurate fix, then place the pin and show the accuracy. Falls back to a
    // normal-accuracy request if high accuracy gives nothing.
    document.getElementById("useMe").addEventListener("click", function () {
      var btn = this, out = document.getElementById("useMeAcc");
      function say(msg) { if (out) out.textContent = msg; }
      function fmt(tpl, v) { return GA.fmt ? GA.fmt(tpl, v) : tpl.replace("{acc}", v.acc); }
      if (!navigator.geolocation || !window.isSecureContext) { GA.toast(btn.getAttribute("data-https") || "HTTPS + location permission needed", "error"); return; }
      if (btn.disabled) return;
      btn.disabled = true;
      var best = null, wid = null, done = false, label = btn.getAttribute("data-improving") || "Improving location...";
      say(label);
      function finish(err) {
        if (done) return;
        done = true;
        if (wid !== null) navigator.geolocation.clearWatch(wid);
        btn.disabled = false;
        if (best) {
          setPoint(best.lat, best.lng, true);
          var msg = fmt(btn.getAttribute("data-set") || "Office point set from your location (+/-{acc} m).", { acc: Math.round(best.acc) });
          if (best.acc > 100) msg += " " + (btn.getAttribute("data-weak") || "Check the pin on the map before saving.");
          say(msg);
        } else {
          say("");
          GA.toast(err && err.code === 1 ? (btn.getAttribute("data-denied") || "Location permission is blocked") : (btn.getAttribute("data-none") || "Location unavailable"), "error");
        }
      }
      function onFix(g) {
        var acc = g.coords.accuracy > 0 ? g.coords.accuracy : 9999;
        if (!best || acc < best.acc) best = { lat: g.coords.latitude, lng: g.coords.longitude, acc: acc };
        say(fmt(btn.getAttribute("data-improving-acc") || "Improving location... (+/-{acc} m)", { acc: Math.round(best.acc) }));
        if (best.acc <= 20) finish();
      }
      wid = navigator.geolocation.watchPosition(onFix, function (err) {
        if (err && err.code === 1) { finish(err); return; }
        if (!best) navigator.geolocation.getCurrentPosition(onFix, function (e2) { if (!best) finish(e2); }, { enableHighAccuracy: false, maximumAge: 10000, timeout: 10000 });
      }, { enableHighAccuracy: true, maximumAge: 0, timeout: 12000 });
      setTimeout(function () {
        if (!done && !best) navigator.geolocation.getCurrentPosition(onFix, function () {}, { enableHighAccuracy: false, maximumAge: 10000, timeout: 8000 });
      }, 6000);
      setTimeout(finish, 12000);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (!window.L) return;
    var a = GA.data("loc-data"); if (a && document.getElementById("lm")) listMap(a);
    var b = GA.data("form-data"); if (b && document.getElementById("fm")) formMap(b);
  });
})();
