/* GeoAttend Pro - landing page screenshot tabs. Developer: Syed Abue Tayeb Al-Zeyed */
(function () {
  "use strict";
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; }
  document.addEventListener("DOMContentLoaded", function () {
    var shots = window.GA && window.GA.data("shots"), img = $("sI");
    if (!shots || !img) return;
    var tail = img.getAttribute("src").split("?")[1] || "";
    function url(f) { return "/static/img/landing/" + f + (tail ? "?" + tail : ""); }
    function icon() {
      var ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), u = document.createElementNS(ns, "use");
      s.setAttribute("class", "i"); s.setAttribute("aria-hidden", "true"); u.setAttribute("href", "#i-check"); s.appendChild(u); return s;
    }
    function show(key) {
      var d = shots.filter(function (x) { return x[0] === key; })[0]; if (!d) return;
      [].forEach.call(document.querySelectorAll("#tabs button"), function (b) { var on = b.dataset.t === key; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
      $("stage").classList.toggle("mob", !d[3]);
      if (d[3]) { img.src = url(d[3]); img.alt = d[2]; $("sB").textContent = d[2]; }
      $("sK").textContent = d[1]; $("sT").textContent = d[2]; $("sP").textContent = d[4];
      var ul = $("sL"); ul.textContent = "";
      d[5].forEach(function (x) { var li = el("li"); li.appendChild(icon()); li.appendChild(el("span", "", x)); ul.appendChild(li); });
      var box = $("thumbs"); box.textContent = "";
      shots.forEach(function (x) {
        if (x[0] === key || !x[3]) return;
        var b = el("button"), im = el("img"); b.type = "button"; b.setAttribute("aria-label", x[2]); im.src = url(x[3]); im.alt = ""; im.loading = "lazy";
        b.appendChild(im); b.addEventListener("click", function () { show(x[0]); }); box.appendChild(b);
      });
    }
    [].forEach.call(document.querySelectorAll("#tabs button"), function (b) { b.type = "button"; b.addEventListener("click", function () { show(b.dataset.t); }); });
    // the "Remember me" box at the bottom mirrors the one in the demo form
    [].forEach.call(document.querySelectorAll("[data-mirror]"), function (m) {
      var main = document.querySelector(m.dataset.mirror); if (!main) return;
      m.addEventListener("change", function () { main.checked = m.checked; });
      main.addEventListener("change", function () { m.checked = main.checked; });
    });
    show("dashboard");
  });
})();
