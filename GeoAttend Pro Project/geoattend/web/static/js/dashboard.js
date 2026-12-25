/* GeoAttend Pro - admin dashboard charts, map and live feed. Developer: Syed Abue Tayeb Al-Zeyed */
(function () {
  "use strict";
  var GA = window.GA, markers = {}, names = {};
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

  // Office names are user data: build the label with textContent, never as an HTML string.
  function label(name, n) {
    var d = el("div", "ga-cnt"); d.appendChild(el("i", "", String(Number(n)))); d.appendChild(document.createTextNode(name));
    return L.divIcon({ className: "", html: d, iconSize: [0, 0] });
  }

  function charts(D) {
    if (!window.Chart) return;
    Chart.defaults.font.family = "Inter, system-ui, sans-serif"; Chart.defaults.color = "#64748B"; Chart.defaults.font.size = 12;
    new Chart(document.getElementById("donut"), { type: "doughnut", data: { labels: D.donut.labels, datasets: [{ data: D.donut.data,
      backgroundColor: ["#10B981", "#F59E0B", "#EF4444", "#7C5CFC", "#0EA5E9"], borderWidth: 2, borderColor: "#fff", borderRadius: 8, spacing: 2 }] },
      options: { cutout: "78%", responsive: false, plugins: { legend: { display: false } } } });
    var cols = ["#10B981", "#F59E0B", "#EF4444"];
    new Chart(document.getElementById("bars"), { type: "bar", data: { labels: D.bars.labels, datasets: D.bars.series.map(function (s, i) {
      return { label: s.label, data: s.data, backgroundColor: cols[i], borderRadius: 5, maxBarThickness: 46, stack: "a" }; }) },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { stacked: true, grid: { display: false }, border: { display: false } }, y: { stacked: true, beginAtZero: true, grid: { color: "#EEF1F6" }, border: { display: false }, ticks: { precision: 0 } } } } });
  }

  function map(D) {
    var box = document.getElementById("dm");
    if (!window.L || !box || box.offsetWidth === 0 || !D.locations.length) return;
    var m = L.map(box, { zoomControl: false, attributionControl: true, scrollWheelZoom: false });
    L.tileLayer(D.tiles.url, { maxZoom: 19, attribution: D.tiles.attribution }).addTo(m);
    var b = [];
    D.locations.forEach(function (l) {
      L.circle([l.lat, l.lng], { radius: l.r, color: "#2563EB", weight: 2, fillColor: "#3B82F6", fillOpacity: 0.14 }).addTo(m);
      markers[l.id] = L.marker([l.lat, l.lng], { icon: label(l.name, l.n) }).addTo(m); names[l.id] = l.name;
      b.push([l.lat, l.lng]);
    });
    m.fitBounds(b, { padding: [30, 30], maxZoom: 15 });
  }

  function refresh() {
    GA.getJSON("/api/admin/live").then(function (r) {
      if (!r || !r.ok) return;
      Object.keys(r.counts).forEach(function (k) { [].forEach.call(document.querySelectorAll('[data-count="' + k + '"]'), function (e) { e.textContent = r.counts[k]; }); });
      var nyt = document.querySelectorAll('[data-count="not_yet"]'); [].forEach.call(nyt, function (e) { e.textContent = r.counts.not_yet; });
      [].forEach.call(document.querySelectorAll("[data-live-time]"), function (e) { e.textContent = r.time; });
      r.where.forEach(function (w) { if (markers[w.id]) markers[w.id].setIcon(label(names[w.id], w.n)); });
      var feed = document.getElementById("feed"); if (!feed || !r.feed.length) return;
      feed.textContent = "";
      r.feed.slice(0, 7).forEach(function (f) {
        var row = el("div", "row"), av = el("div", "av sm a" + Number(f.color), f.initials), g = el("div", "grow"), bs = el("div", "bs");
        g.appendChild(el("div", "nm", f.name)); g.appendChild(el("div", "sub", f.location));
        var tm = el("div", "tm", f.time); tm.appendChild(el("small", "", "GPS " + f.accuracy)); bs.appendChild(el("span", "badge " + f.badge.replace(/[^a-z-]/g, ""), f.label));
        row.appendChild(av); row.appendChild(g); row.appendChild(bs); row.appendChild(tm); feed.appendChild(row);
      });
    }).catch(function () {});
  }

  document.addEventListener("DOMContentLoaded", function () {
    var D = GA.data("dash-data"); if (!D) return;
    charts(D); map(D);
    setInterval(function () { if (!document.hidden) refresh(); }, 15000);
  });
})();
