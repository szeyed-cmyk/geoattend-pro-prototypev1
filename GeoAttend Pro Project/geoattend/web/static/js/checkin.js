/* GeoAttend Pro - employee check-in screen. Developer: Syed Abue Tayeb Al-Zeyed
 * The browser only *shows* distances; the server re-checks everything (time, distance, accuracy, nonce, device).
 *
 * Location comes from the phone's location services (GPS + Wi-Fi + mobile network), via the browser Geolocation API:
 *  - watchPosition(enableHighAccuracy, maximumAge 0) runs while the page is visible and keeps every recent fix;
 *  - the BEST fix (lowest accuracy value) from the last 30 s is used, so a single bad reading is not fatal;
 *  - if the best fix is not good enough when the user taps, we keep listening for up to 15 s ("Improving location...")
 *    and send as soon as a good fix arrives;
 *  - if high accuracy gives nothing, we fall back to a normal-accuracy request.
 */
(function () {
  "use strict";
  var GA = window.GA;
  var D, T, U, sim = false, busy = false, map = null, meMarker = null, meCircle = null, circles = {};
  var fixes = [], latest = null, watchId = null, fallbackId = null, lowId = null, lastFixAt = 0, denied = false, gotAny = false;
  var improving = false, improveTimer = null, improveStart = 0, improveSelfie = null;
  var BEST_WINDOW_MS = 30000, IMPROVE_MS = 20000, APPROX_M = 1000, HIGH_WAIT_MS = 12000;
  var MODE_CAP = { balanced: 500, lenient: 1500 };

  function $(id) { return document.getElementById(id); }
  function tr(k, v) { return GA.fmt((T && T[k]) || k, v); }
  function dist(m) { return m < 1000 ? Math.round(m) + " " + U.m : (m / 1000).toFixed(1) + " " + U.km; }
  function setText(id, s) { var el = $(id); if (el) el.textContent = s; }

  function nearest(lat, lng) {
    var best = null, bd = Infinity;
    D.locations.forEach(function (l) { var d = GA.haversine(lat, lng, l.lat, l.lng); if (d < bd) { bd = d; best = l; } });
    return best ? { loc: best, d: bd } : null;
  }

  function limitFor(loc) { return loc && loc.acc ? loc.acc : D.minAcc; }
  function modeFor(loc) { return loc && loc.mode ? loc.mode : "balanced"; }

  /* Same rules as the server (the server decides; this only decides whether to wait for a better fix). */
  function verdict(p) {
    var n = nearest(p.lat, p.lng);
    if (!n) return { ok: false, good: false };
    var mode = modeFor(n.loc), r = n.loc.r, limit = limitFor(n.loc), cap, allowed;
    if (mode === "strict") { cap = limit; allowed = r; }
    else if (mode === "lenient") { cap = MODE_CAP.lenient; allowed = r + p.acc; }
    else { cap = MODE_CAP.balanced; allowed = r + Math.min(p.acc, r); }
    var ok = p.acc <= cap && n.d <= allowed;
    return { ok: ok, good: ok && p.acc <= limit && n.d <= r, n: n, mode: mode };
  }

  /* ---------------- best-fix tracking ---------------- */
  function now() { return Date.now(); }

  function addFix(g) {
    var acc = g.coords.accuracy;
    if (typeof acc !== "number" || !isFinite(acc) || acc <= 0) acc = 9999;
    var f = { lat: g.coords.latitude, lng: g.coords.longitude, acc: acc, t: now() };
    if (!isFinite(f.lat) || !isFinite(f.lng)) return;
    latest = f; lastFixAt = f.t; gotAny = true; denied = false;
    fixes.push(f);
    fixes = fixes.filter(function (x) { return f.t - x.t <= 2 * BEST_WINDOW_MS; });
    $("permHelp").classList.add("hidden");
    onFix();
  }

  function bestFix() {
    var t = now(), best = null;
    fixes.forEach(function (f) {
      if (t - f.t > BEST_WINDOW_MS) return;
      if (!best || f.acc < best.acc - 0.5) best = f;
    });
    if (!best && latest && t - latest.t <= 2 * BEST_WINDOW_MS) best = latest;
    return best;
  }

  function clearTimers() {
    if (fallbackId) { clearTimeout(fallbackId); fallbackId = null; }
    if (lowId) { clearTimeout(lowId); lowId = null; }
  }

  function stopWatch() {
    if (watchId !== null) { navigator.geolocation.clearWatch(watchId); watchId = null; }
    clearTimers();
  }

  function lowAccuracyOnce() {
    navigator.geolocation.getCurrentPosition(addFix, function () {}, { enableHighAccuracy: false, maximumAge: 10000, timeout: 20000 });
  }

  function startWatch() {
    if (sim || watchId !== null || denied) return;
    if (!window.isSecureContext) { showCard("https"); return; }
    if (!navigator.geolocation) { showCard("unsupported"); return; }
    var started = now();
    watchId = navigator.geolocation.watchPosition(addFix, onError, { enableHighAccuracy: true, maximumAge: 0, timeout: 30000 });
    // high accuracy gave nothing in time (common indoors at first): ask for a normal-accuracy fix too
    fallbackId = setTimeout(function () { fallbackId = null; if (lastFixAt < started) lowAccuracyOnce(); }, HIGH_WAIT_MS);
    // the watch stopped delivering (phone in power saving, tab restored): ask again with normal accuracy
    lowId = setInterval(function () { if (now() - lastFixAt > 45000) lowAccuracyOnce(); }, 45000);
  }

  function onError(err) {
    if (sim) return;
    if (err && err.code === 1) { denied = true; stopWatch(); showCard("denied"); render(); return; }
    if (!gotAny) lowAccuracyOnce();
    if (!gotAny) showCard(err && err.code === 2 ? "off" : "nofix");
  }

  /* ---------------- guidance cards ---------------- */
  function li(text) { var e = document.createElement("li"); e.textContent = text; return e; }
  function steps(title, items) {
    var w = document.createElement("div"); w.className = "loc-steps";
    var b = document.createElement("b"); b.textContent = title; w.appendChild(b);
    var ol = document.createElement("ol"); items.forEach(function (s) { ol.appendChild(li(s)); }); w.appendChild(ol);
    return w;
  }
  function showCard(kind, acc) {
    var box = $("permHelp"), body = $("permText");
    if (!box || !body) return;
    body.textContent = "";
    box.classList.remove("hidden", "bad", "warn", "info");
    var title = document.createElement("b"), p = document.createElement("p");
    p.style.margin = "4px 0 0";
    if (kind === "approx") {
      box.classList.add("warn");
      title.textContent = tr("Precise location is off");
      p.textContent = tr("Your phone only shares an approximate position (±{acc}). Turn on precise location:", { acc: dist(acc) });
      body.appendChild(title); body.appendChild(p);
      body.appendChild(steps(tr("Android"), [
        tr("Open Settings > Location and turn on \"Google Location Accuracy\" (or \"Improve Location Accuracy\")."),
        tr("In Chrome, tap the lock icon next to the address > Permissions > Location > turn on \"Use precise location\".")
      ]));
      body.appendChild(steps(tr("iPhone"), [
        tr("Open Settings > Privacy & Security > Location Services and make sure it is on."),
        tr("Tap Safari Websites, choose \"While Using the App\" and turn on \"Precise Location\".")
      ]));
    } else if (kind === "denied") {
      box.classList.add("bad");
      title.textContent = tr("Location permission is blocked");
      body.appendChild(title);
      body.appendChild(steps(tr("How to allow it"), [
        tr("Tap the lock (or tune) icon next to the address in the browser, open Permissions / Site settings and set Location to Allow."),
        tr("Android: Settings > Apps > your browser > Permissions > Location > Allow. Keep the phone's Location switch on."),
        tr("iPhone: Settings > Privacy & Security > Location Services > Safari Websites > While Using the App."),
        tr("Then reload this page.")
      ]));
    } else if (kind === "weak") {
      box.classList.add("warn");
      title.textContent = tr("Location is not accurate enough yet (±{acc})", { acc: dist(acc) });
      p.textContent = tr("Turn on Wi-Fi to improve indoor accuracy. Wi-Fi does not need to be connected to a network.");
      body.appendChild(title); body.appendChild(p);
      var p2 = document.createElement("p"); p2.style.margin = "4px 0 0";
      p2.textContent = tr("Also check that precise location is on, and move near a window if you can. Then tap again.");
      body.appendChild(p2);
    } else if (kind === "server") {
      box.classList.add("warn");
      title.textContent = tr("Not saved: {reason}", { reason: acc || "" });
      body.appendChild(title);
      if (p.acc > APPROX_M) {
        body.appendChild(steps(tr("Precise location is off"), [
          tr("Open Settings > Location and turn on \"Google Location Accuracy\" (or \"Improve Location Accuracy\")."),
          tr("Tap Safari Websites, choose \"While Using the App\" and turn on \"Precise Location\".")
        ]));
      } else {
        var p3 = document.createElement("p"); p3.style.margin = "4px 0 0";
        p3.textContent = tr("Turn on Wi-Fi to improve indoor accuracy. Wi-Fi does not need to be connected to a network.");
        body.appendChild(p3);
      }
    } else if (kind === "off") {
      box.classList.add("bad");
      title.textContent = tr("Location is turned off or unavailable");
      body.appendChild(title);
      body.appendChild(steps(tr("How to allow it"), [
        tr("Android: swipe down from the top and turn on Location. Also check Settings > Location."),
        tr("iPhone: Settings > Privacy & Security > Location Services and make sure it is on."),
        tr("Then reload this page.")
      ]));
    } else if (kind === "https") {
      box.classList.add("bad"); body.appendChild(document.createTextNode(tr("GPS needs a secure (HTTPS) connection. Ask your admin for the https:// link.")));
    } else if (kind === "unsupported") {
      box.classList.add("bad"); body.appendChild(document.createTextNode(tr("This browser cannot share your location. Use Chrome or Safari.")));
    } else {
      box.classList.add("warn"); body.appendChild(document.createTextNode(tr("Waiting for your phone's location. Turn on Location and Wi-Fi, then wait a few seconds.")));
    }
  }

  /* ---------------- map ---------------- */
  function simPoint() {
    var target = null;
    D.locations.forEach(function (l) { if (l.name === "Project Office 1") target = l; });
    target = target || D.locations[0];
    return target ? { lat: target.lat + 0.00008, lng: target.lng + 0.00006, acc: 8 } : null;
  }

  function initMap() {
    if (!window.L || !$("mm") || map) return;
    map = L.map("mm", { zoomControl: false, attributionControl: true });
    L.tileLayer(D.tiles.url, { maxZoom: 19, attribution: D.tiles.attribution }).addTo(map);
    var bounds = [];
    D.locations.forEach(function (l) {
      circles[l.id] = L.circle([l.lat, l.lng], { radius: l.r, color: "#2563EB", weight: 2, fillColor: "#3B82F6", fillOpacity: 0.12 }).addTo(map);
      L.marker([l.lat, l.lng], { icon: L.divIcon({ className: "", html: '<div class="ga-pin"></div>', iconSize: [30, 30], iconAnchor: [15, 30] }), keyboard: false })
        .addTo(map).bindTooltip(GA.text(l.name), { direction: "top", offset: [0, -28] });
      bounds.push([l.lat, l.lng]);
    });
    if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 16 }); else map.setView([23.7925, 90.4148], 13);
  }

  function updateMap(p, inside) {
    if (!map) return;
    var ll = [p.lat, p.lng];
    if (!meMarker) {
      meMarker = L.marker(ll, { icon: L.divIcon({ className: "", html: '<div class="ga-me"></div>', iconSize: [18, 18], iconAnchor: [9, 9] }), keyboard: false }).addTo(map);
      meCircle = L.circle(ll, { radius: p.acc, color: "#3B82F6", weight: 1, fillOpacity: 0.08 }).addTo(map);
      map.setView(ll, 16);
    } else { meMarker.setLatLng(ll); meCircle.setLatLng(ll).setRadius(p.acc); }
    Object.keys(circles).forEach(function (id) {
      circles[id].setStyle(inside && String(inside.id) === id ? { color: "#10B981", fillColor: "#10B981" } : { color: "#2563EB", fillColor: "#3B82F6" });
    });
  }

  /* ---------------- rendering ---------------- */
  function render() {
    var p = sim ? simPoint() : bestFix(), btn = $("checkBtn");
    if (!D.locations.length) {
      setText("zoneTitle", tr("No office assigned - contact your admin."));
      setText("checkSub", tr("Out of range")); btn.disabled = true; return;
    }
    if (!p) {
      btn.disabled = true; btn.classList.add("off");
      setText("checkSub", denied ? tr("Location permission is blocked") : tr("Waiting for GPS…"));
      $("checkSub").classList.remove("hidden");
      return;
    }
    var n = nearest(p.lat, p.lng), inside = n && n.d <= n.loc.r ? n.loc : null;
    var v = sim ? { ok: true, good: true } : verdict(p), limit = limitFor(n.loc), weak = !v.good, approx = p.acc > APPROX_M;
    setText("locName", n.loc.name);
    setText("locSub", (n.loc.address ? n.loc.address + " · " : "") + dist(n.loc.r));
    var gps = $("gps"); gps.classList.remove("wait"); gps.classList.toggle("bad", weak || (!inside && !approx));
    gps.lastElementChild.textContent = "±" + dist(p.acc);
    setText("accLbl", "GPS ±" + dist(p.acc)); setText("accLink", "GPS ±" + dist(p.acc));
    setText("edgeLbl", tr("Edge") + " · " + dist(n.loc.r));
    var zone = $("zone"), fill = Math.min(100, n.d / (n.loc.r * 1.5) * 100);
    $("meterFill").style.width = fill.toFixed(1) + "%";
    zone.classList.toggle("out", !inside); $("meter").classList.toggle("out", !inside);
    if (inside) {
      setText("zoneTitle", tr("You are inside {name}", { name: inside.name }));
      setText("zoneText", tr("{dist} from the centre · GPS ±{acc}", { dist: dist(n.d), acc: dist(p.acc) }) + (sim ? " · " + tr("Simulated position (demo)") : ""));
    } else {
      setText("zoneTitle", tr("You are {dist} from the nearest office", { dist: dist(n.d) }));
      setText("zoneText", tr("{name} · allowed radius {r}. Move about {more} closer to check in.", { name: n.loc.name, r: dist(n.loc.r), more: dist(Math.max(1, n.d - n.loc.r)) }));
    }
    [].forEach.call(document.querySelectorAll("#offices .opill"), function (el) {
      var l = D.locations.filter(function (x) { return String(x.id) === el.getAttribute("data-id"); })[0];
      if (!l) return;
      var d = GA.haversine(p.lat, p.lng, l.lat, l.lng);
      el.querySelector("[data-dist]").textContent = dist(d);
      el.classList.toggle("in", d <= l.r); el.classList.toggle("near", d > l.r && d <= l.r * 3);
    });
    // The button stays usable whenever we have a fix: a weak reading gets up to 20 s of improvement,
    // and the server then accepts it or explains exactly why not.
    var canTap = !busy && !denied;
    btn.disabled = !canTap; btn.classList.toggle("off", !canTap);
    btn.classList.toggle("improving", improving); btn.classList.toggle("out", canTap && !inside && !improving);
    if (improving) {
      var left = Math.max(0, Math.ceil((IMPROVE_MS - (now() - improveStart)) / 1000));
      setText("checkSub", tr("Improving location… (±{acc})", { acc: dist(p.acc) }) + " " + left + "s");
    }
    else if (weak) setText("checkSub", tr("Tap to improve location (±{acc})", { acc: dist(p.acc) }));
    else setText("checkSub", inside ? "" : tr("Out of range"));
    $("checkSub").classList.toggle("hidden", canTap && !improving && !weak);
    updateMap(p, inside);
  }

  function onFix() {
    if (sim) { render(); return; }
    var p = bestFix();
    if (p && improving && verdict(p).good) { var s = improveSelfie; stopImproving(); render(); send(p, s); return; }
    if (p && !improving && $("permHelp").getAttribute("data-kind") !== "keep") {
      if (p.acc > APPROX_M) showCard("approx", p.acc);
      else if (verdict(p).good) $("permHelp").classList.add("hidden");
    }
    render();
  }

  /* ---------------- improving state ---------------- */
  function startImproving(selfieFile) {
    improving = true; improveStart = now(); improveSelfie = selfieFile || null;
    $("permHelp").classList.add("hidden");
    var btn = $("checkBtn");
    btn.style.setProperty("--improve", "0");
    improveTimer = setInterval(function () {
      var frac = Math.min(1, (now() - improveStart) / IMPROVE_MS);
      btn.style.setProperty("--improve", String(frac));
      if (frac >= 1) finishImproving(); else render();
    }, 250);
    render();
  }

  function stopImproving() {
    improving = false; improveSelfie = null;
    if (improveTimer) { clearInterval(improveTimer); improveTimer = null; }
    $("checkBtn").classList.remove("improving");
  }

  function finishImproving() {
    var s = improveSelfie, p = bestFix();
    stopImproving();
    // After up to 20 s send the best fix. The server accepts weak-but-allowed fixes (flagged "low accuracy")
    // and otherwise answers with the exact reason, distance and accuracy.
    if (p) send(p, s);
    render();
  }

  /* ---------------- tap ---------------- */
  function applyToday(today) {
    if (!today) return;
    setText("tFirst", today.first); setText("tFirstAp", today.firstAp);
    setText("tLast", today.last); setText("tLastAp", today.lastAp);
    setText("tHours", today.hours);
    if (today.count) setText("checkLabel", tr("Tap again"));
  }

  function showSuccess(r) {
    setText("sTitle", r.kind === "in" ? tr("Checked in at") : tr("Tap saved at"));
    setText("sTime", r.time + " " + r.ap);
    setText("sGreet", tr("Have a great day, {name}!", { name: D.firstName }));
    setText("sOffice", r.location); setText("sDist", r.distance); setText("sRad", tr("of {r}", { r: r.radius }));
    setText("sAcc", r.accuracy); setText("sDate", r.date);
    setText("sHint", r.kind === "in" ? tr("This was your first tap today, so it counts as check-in. Tap again any time - your last tap becomes check-out.")
                                     : tr("Your last tap counts as check-out. Tap again any time before you leave."));
    var fl = $("sFlag"); fl.classList.toggle("hidden", !r.flagged);
    if (r.flagged) setText("sFlagText", tr("Flagged for review: {reason}", { reason: r.flagReason || "" }));
    var ov = $("success"); ov.classList.add("show"); ov.scrollTop = 0;
    var c = ov.querySelector("[data-close]"); if (c) c.focus();
  }

  function tap(selfieFile) {
    if (busy || improving) return;
    if (sim) { send(simPoint(), selfieFile); return; }
    var p = bestFix();
    if (!p || denied) return;
    if (D.selfie && !selfieFile) { var si = $("selfieInput"); if (si) { si.value = ""; si.click(); } return; }
    if (!verdict(p).good) { startImproving(selfieFile); return; }
    send(p, selfieFile);
  }

  function send(p, selfieFile) {
    if (busy || !p) return;
    if (!sim && D.selfie && !selfieFile) { var si = $("selfieInput"); if (si) { si.value = ""; si.click(); } return; }
    busy = true; $("checkBtn").classList.add("busy"); render();
    var f = new FormData();
    f.append("nonce", D.nonce);
    f.append("lat", String(p.lat)); f.append("lng", String(p.lng)); f.append("accuracy", String(p.acc));
    if (sim) f.append("simulate", "1");
    if (selfieFile) f.append("selfie", selfieFile);
    GA.post("/api/checkin", f).then(function (r) {
      if (r.nonce) D.nonce = r.nonce;
      if (r.ok) { applyToday(r.today); showSuccess(r); if (navigator.vibrate) navigator.vibrate(60); }
      else {
        GA.toast(r.message || r.error || "Error", "error");
        if (r.reason === "poor_accuracy" || r.reason === "outside") {
          showCard("server", r.message || "");
          $("permHelp").setAttribute("data-kind", "keep");
          setTimeout(function () { $("permHelp").removeAttribute("data-kind"); }, 30000);
        }
      }
    }).catch(function () {
      GA.toast(tr("Network problem - your tap was not saved. Try again."), "error");
      GA.getJSON("/api/checkin/nonce").then(function (r) { if (r && r.nonce) D.nonce = r.nonce; }).catch(function () {});
    }).then(function () { busy = false; $("checkBtn").classList.remove("busy"); render(); });
  }

  function clock() {
    var base = new Date(D.serverNow), skew = base.getTime() - Date.now();
    var m = /([+-]\d\d):?(\d\d)$/.exec(D.serverNow), offMin = m ? (parseInt(m[1], 10) * 60 + (m[1][0] === "-" ? -1 : 1) * parseInt(m[2], 10)) : 0;
    setInterval(function () {
      var d = new Date(Date.now() + skew + offMin * 60000), h = d.getUTCHours(), mi = d.getUTCMinutes();
      var h12 = h % 12 === 0 ? 12 : h % 12, s = (h12 < 10 ? "0" : "") + h12 + ":" + (mi < 10 ? "0" : "") + mi;
      if (D.lang === "bn") s = s.replace(/[0-9]/g, function (c) { return "০১২৩৪৫৬৭৮৯"[+c]; });
      setText("clk", s); setText("clkAp", h < 12 ? U.AM : U.PM);
    }, 10000);
  }

  document.addEventListener("DOMContentLoaded", function () {
    D = GA.data("page-data"); if (!D) return;
    T = D.t; U = D.units;
    initMap(); clock();
    $("checkBtn").addEventListener("click", function () { tap(null); });
    var si = $("selfieInput");
    if (si) si.addEventListener("change", function () { if (si.files && si.files[0]) tap(si.files[0]); });
    var st = $("simToggle");
    if (st) st.addEventListener("change", function () {
      sim = st.checked;
      if (sim) { stopWatch(); if (improving) stopImproving(); $("permHelp").classList.add("hidden"); render(); }
      else { startWatch(); render(); }
    });
    [].forEach.call(document.querySelectorAll("#success [data-close]"), function (b) { b.addEventListener("click", function () { $("success").classList.remove("show"); }); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") $("success").classList.remove("show"); });
    // stop the watch when the page is hidden / left (saves battery); restart when it is shown again
    window.addEventListener("pagehide", stopWatch);
    window.addEventListener("pageshow", function () { startWatch(); });
    document.addEventListener("visibilitychange", function () { if (document.hidden) stopWatch(); else startWatch(); });
    // re-evaluate the 30 s window even when no new fix arrives
    setInterval(function () { if (!document.hidden && !sim) render(); }, 5000);
    startWatch();
    if (!D.locations.length) render();
  });
})();
