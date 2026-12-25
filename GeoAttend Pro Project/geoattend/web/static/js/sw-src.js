/* GeoAttend Pro service worker v__VERSION__ - Developer: Syed Abue Tayeb Al-Zeyed
 * Security rules:
 *  - only same-origin static assets (/static/...) and the offline page are cached;
 *  - authenticated HTML, API (/api/...) and report downloads are NEVER cached (network only);
 *  - caches are versioned and old versions are deleted on activate; the app clears all caches on logout.
 */
"use strict";
const VERSION = "__VERSION__";
const CACHE = "ga-static-" + VERSION;
const OFFLINE = "/static/offline.html?v=" + VERSION;
const SHELL = [
  OFFLINE,
  "/static/css/app.css?v=" + VERSION,
  "/static/js/app.js?v=" + VERSION,
  "/static/fonts/inter-latin-var.woff2?v=" + VERSION,
  "/static/fonts/plus-jakarta-sans-latin-var.woff2?v=" + VERSION,
  "/static/icons/icon-192.png?v=" + VERSION,
  "/static/icons/favicon.svg?v=" + VERSION
];

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("message", function (event) {
  if (event.origin && event.origin !== self.location.origin) return;
  if (event.data && event.data.type === "logout") {
    event.waitUntil(caches.keys().then(function (keys) { return Promise.all(keys.map(function (k) { return caches.delete(k); })); }));
  }
});

function isStatic(url) {
  return url.origin === self.location.origin && url.pathname.indexOf("/static/") === 0 && url.pathname.indexOf("/static/js/sw-src.js") !== 0;
}

self.addEventListener("fetch", function (event) {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;           // map tiles etc: browser default
  if (isStatic(url)) {
    event.respondWith(caches.open(CACHE).then(function (c) {
      return c.match(req).then(function (hit) {
        return hit || fetch(req).then(function (res) {
          if (res.ok && res.type === "basic") c.put(req, res.clone());
          return res;
        });
      });
    }));
    return;
  }
  if (req.mode === "navigate") {                               // pages: network only, offline page on failure
    event.respondWith(fetch(req).catch(function () { return caches.match(OFFLINE); }));
  }
  // everything else (API, downloads): not intercepted, never cached
});
