/* GeoAttend Pro - small admin helpers. Developer: Syed Abue Tayeb Al-Zeyed */
(function () {
  "use strict";
  function genPassword() {
    var A = "ABCDEFGHJKLMNPQRSTUVWXYZ", a = "abcdefghijkmnopqrstuvwxyz", d = "23456789", s = "@#%*";
    var all = A + a + d, buf = new Uint32Array(12), out = "";
    crypto.getRandomValues(buf);
    for (var i = 0; i < 12; i++) out += all[buf[i] % all.length];
    var pick = function (set, n) { return set[n % set.length]; };
    return pick(A, buf[0]) + pick(a, buf[1]) + pick(d, buf[2]) + pick(s, buf[3]) + out.slice(4);
  }
  document.addEventListener("DOMContentLoaded", function () {
    [].forEach.call(document.querySelectorAll("[data-genpw]"), function (b) {
      b.addEventListener("click", function () { var el = document.querySelector(b.getAttribute("data-genpw")); if (el) { el.value = genPassword(); el.focus(); el.select(); } });
    });
    [].forEach.call(document.querySelectorAll("[data-autosubmit-file]"), function (inp) {
      inp.addEventListener("change", function () {
        if (!inp.files || !inp.files.length) return;
        var f = inp.form || (inp.getAttribute("form") && document.getElementById(inp.getAttribute("form")));
        if (f) f.submit();
      });
    });
    // employee form: admins have no approver
    var role = document.querySelector("select#role"), apf = document.getElementById("apfield");
    if (role && apf) role.addEventListener("change", function () { apf.classList.toggle("hidden", role.value === "admin"); });
    // reports: show only the fields that matter for the chosen report
    var form = document.getElementById("repForm");
    if (form) {
      var sync = function () {
        var cur = (form.querySelector("input[name=type]:checked") || {}).value || "daily";
        [].forEach.call(form.querySelectorAll("[data-for]"), function (el) {
          var on = el.getAttribute("data-for").split(" ").indexOf(cur) >= 0;
          el.classList.toggle("hidden", !on);
          [].forEach.call(el.querySelectorAll("input,select"), function (i) { i.disabled = !on; });
        });
      };
      [].forEach.call(form.querySelectorAll("input[name=type]"), function (r) { r.addEventListener("change", sync); });
      sync();
    }
  });
})();
