# Security audit - GeoAttend Pro v1.4.0

Developer: Syed Abue Tayeb Al-Zeyed
Date: 2026-12-24 (1.4.0 review). Scope: all code in "GeoAttend Pro Project/", the deployment files and the dependencies.
Method: manual review against OWASP ASVS 4 (L2) and the OWASP PWA/mobile web checklist, plus automated tests and scanners.

## Score: 95 / 100

| Area | Weight | Score | Notes |
|---|---|---|---|
| Authentication and passwords | 15 | 14 | argon2id (t=3, m=64 MiB, p=2), policy, lockout, limits, forced change; -1: no list of common passwords (R11) |
| Sessions | 10 | 10 | server-side, rotation, idle and absolute timeouts, revocable Remember me, revoke-all |
| Access control (RBAC/IDOR) | 15 | 15 | three layers with central role guards, object checks on every account action and every request, no self-approval, tests that walk every admin route |
| CSRF and same-origin | 10 | 10 | synchroniser token plus Origin/Referer on every unsafe request |
| XSS, CSP and headers | 15 | 15 | strict CSP for scripts and styles, no inline code on any page |
| Check-in integrity / anti-cheat | 15 | 12 | strong server checks; fake-GPS apps cannot be fully detected (R1) |
| Uploads and file handling | 5 | 5 | sniff, size caps, Pillow re-encode, random names, private storage |
| Data export, backup and restore | 5 | 5 | every Excel/CSV cell escaped; JSON backup without secrets, strict all-or-nothing restore |
| PWA / service worker | 5 | 5 | static-only cache, no-store everywhere else, cleared on logout |
| Dependencies and supply chain | 5 | 4 | hash-pinned lock; 1 open Pillow advisory without a fix, not reachable here (R10) |
| **Total** | **100** | **95** | |

## Automated evidence
| Tool | Result |
|---|---|
| pytest | 406 tests, 97% line coverage, on Python 3.11 / 3.12 / 3.13 from a fresh unzip |
| ruff (with flake8-bandit "S" rules) | 0 findings |
| bandit 1.9.4 | 0 findings (every "# nosec" carries a reason: constant markup, mode names, the localhost load-test tool) |
| semgrep 1.190 (p/python, p/security-audit, p/secrets) | 0 findings, 147 files |
| pip-audit 2.10 on requirements.lock | 1 advisory without a fixed release: Pillow CVE-2026-137940, not reachable in this app (R10). Nothing else |

## Controls

### Authentication
- argon2id hashes; verification takes the same time for unknown users (a dummy hash).
- Password policy:
  - at least 10 characters (max 128) and 3 of 4 character classes, for every password: own, temporary, reset and bulk import
  - since 1.3.0 there is no check for common words or for the username inside the password (owner's decision, see R11)
  - no reuse of the current password
- Usernames may be any printable text of 1-100 characters. They are trimmed, normalised (Unicode NFC) and compared in lower case, so two accounts cannot differ only in capitals. Invisible and control characters are removed, and every page escapes the name.
- Temporary passwords set by an admin or manager are always flagged "must change at first login". The app cannot be used until they are changed.
- Brute force:
  - 5 failed passwords lock the account for 15 minutes (an admin can unlock)
  - per-IP limit of 20 attempts per 10 minutes and per-user limit of 10 per 10 minutes
  - password-change and demo-login limits
- The first admin is created on the one-time /setup page, or from ADMIN_PASSWORD (headless installs) with a forced change. Production refuses to start without a 32+ character SECRET_KEY.
- Demo accounts:
  - can only sign in when DEMO_MODE=true
  - cannot be edited, reset or have their password changed
  - DEMO_PASSWORD is never rendered

### Sessions
- The signed cookie "ga_session" (HttpOnly, SameSite=Lax, or None+Secure in iframe mode; Secure in production) holds only a random session id. The server stores its SHA-256 in user_sessions.
- A new session id and a new CSRF token are issued at login (session fixation is prevented).
- Without "Remember me" the cookie has no Max-Age or Expires, so it ends with the browser. Idle timeout: 60 minutes for staff, 12 hours for employees. Absolute: 12 hours.
- Logout deletes the server session and sends "Clear-Site-Data: cache, storage". JS also tells the service worker to drop its caches.
- These revoke every session of the user:
  - admin password reset
  - role change
  - "Sign out everywhere"
  - deactivation
- A user's own password change keeps only the current device.

### Remember me (new in 1.2.0)
Code: "geoattend/security/remember.py". Tests: "tests/test_v120.py".
- **Opt-in.** The box is not ticked by default. It is on every sign-in form: sign-in, first-run setup and the one-click demo buttons.
- **Cookie.** "ga_remember" is HttpOnly, SameSite=Lax (None; Secure in iframe mode), Secure on HTTPS, Path=/ and Max-Age 30 days (REMEMBER_ME_DAYS, 1-90). It holds a random id and a random secret. It never holds a username or password, and nothing about the sign-in is written to localStorage.
- **Server side.** The remember_tokens table stores only the SHA-256 of the secret, compared in constant time.
- **Rotation.** Each time the token opens a new session the secret is replaced. The 30 days are counted from the sign-in and are not extended.
- **Theft detection.** An old secret used more than 2 minutes after it was replaced revokes the token (the 2 minutes let two tabs restore together).
- **Revocation.** Sign-out deletes the token and the session and clears the cookie with Max-Age=0. Password change or reset, role change, deactivation and "Sign out everywhere" delete all of the user's tokens. A user keeps at most 10.
- **Limit of the feature.** Anyone who can use an unlocked browser profile with a remembered sign-in is signed in. Do not tick it on shared computers.

### Access control
- Three layers: admin (everything), manager (daily work) and employee (own data only). Guards are FastAPI dependencies (deps.employee, staff, admin) on every route. The matrix is in AUTHZ-MATRIX.md.
- Employees never receive other employees' data. Admin pages, selfies, reports and the live API return 403 to employees, and every admin-only route returns 403 to managers. Tests cover all of this.
- **Managers (1.3.0)** can add and edit offices, handle punch requests, leave and holidays, and manage accounts whose role is employee. Three checks stop escalation:
  - each account action loads the target first and refuses admin and manager accounts, including the manager's own account
  - a form that carries any role other than "employee" is refused, also when the field is sent twice; an account edited by a manager keeps its role
  - settings, logo, office delete, bulk import, audit log, backup and restore use the admin guard
- Menus and buttons hide what a role cannot use. This is only for clarity; the server decides.
- Import previews and one-time credential files are bound to the admin who created them, expire after 1 hour and are deleted on first download.
- Admins cannot demote or deactivate themselves.

### Approvals and leave requests (new in 1.4.0)
Code: "geoattend/services/approvals.py", "geoattend/services/leave_requests.py", "geoattend/web/routes/leave_requests.py". Tests: "tests/test_v140.py".
- **Who decides.** The approver set on the person's account, or any admin. Another manager gets 403 for the same address, also with a guessed request number, and does not see the request in lists or counters. The same check guards punch requests.
- **No self-approval.** The person who asked is refused with 403 in every role, before any other rule. An account cannot be its own approver: the form, the bulk import and the restore all check it.
- **Who can be an approver.** Only an active admin or manager. The id from the form is looked up and checked on the server. When that account is deactivated, deleted or becomes an employee, the link is removed in the same transaction and the requests go to the admins.
- **Own data only.** People see and cancel only their own requests. The number of another person's request gives 404. Cancel works only while the request is pending.
- **One decision.** The person's row is locked and the status is read again before anything is written. Leave, status and audit entry are saved together or not at all. Six decisions sent at the same moment gave one leave on SQLite and on PostgreSQL.
- **Input.** Type from a fixed list, valid dates in the right order, not more than 31 days back or 366 days ahead, no overlap with own pending requests or recorded leave, reason and note limited in length and escaped on every page. 30 new requests per person in 10 minutes.
- **Private reasons.** The reason is shown only to the person, the approver and admins. It is not copied to the leave record or the audit log. The approver's note is shown to the person and kept in the audit log, which only admins can read.
- **Restore.** Approver links in a backup file are checked like in the form; a link to the same person, an employee or an inactive account is left empty.

### CSRF and same-origin
- Every router depends on csrf_guard:
  - POST/PUT/PATCH/DELETE need the session's token (form field or X-CSRF-Token header, compared in constant time)
  - a present Origin, or else Referer, must match Host
  - "Origin: null" is refused
- No CORS headers are ever sent. The API is same-origin only.

### Headers (both modes are tested)
- Content-Security-Policy:
  - default-src 'self'; script-src 'self'
  - style-src 'self' (no 'unsafe-inline')
  - img-src 'self' data: blob: plus the tile host
  - connect-src 'self'; worker-src 'self'; manifest-src 'self'
  - object-src 'none'; base-uri 'none'; form-action 'self'; frame-src 'none'
  - frame-ancestors 'none'
  - upgrade-insecure-requests when Secure
- Also sent:
  - X-Frame-Options DENY
  - X-Content-Type-Options nosniff
  - Referrer-Policy strict-origin-when-cross-origin
  - Permissions-Policy: geolocation=(self) and camera, microphone, payment, USB, etc. all ()
  - COOP same-origin, CORP same-origin, X-Permitted-Cross-Domain-Policies none
  - HSTS (1 year) on HTTPS
  - Cache-Control: no-store on all dynamic responses
  - no Server header
- **Iframe mode** (FRAME_ANCESTORS set, used for the Vibe96 live demo):
  - frame-ancestors 'self' plus the listed https origins (anything else is dropped)
  - no X-Frame-Options
  - cookies SameSite=None; Secure
  - script-src adds only https://vibe96.com, for its demo badge script
  - geolocation=(self "https://vibe96.com")
- Errors return generic pages. No stack traces, and /docs and /openapi.json are disabled. A last-resort middleware keeps the headers even on crashes.

### Check-in integrity (server decides)
The checks run in this order:
1. role
2. per-user rate limit (6 per minute)
3. signed nonce: itsdangerous, bound to the user, valid 180 s, single use (unique hash in used_nonces), so replays are rejected
4. coordinates finite and valid, accuracy > 0
5. location check mode of the nearest allowed office (Balanced by default; Strict uses the accuracy limit, default 150 m)
6. duplicate-tap cooldown
7. allowed active locations
8. haversine distance ≤ radius
9. optional device binding (random HttpOnly device cookie, SHA-256 stored)
10. optional selfie (re-encoded)
11. impossible-jump flag (>1 km at > max km/h; saved but flagged for review)

Time is always server UTC, converted to the company time zone. Every refusal is stored in tap_rejections with the reason, position, accuracy, distance and IP, and shown in Admin > Rejected attempts.

### Uploads
- Body size is capped by middleware (MAX_UPLOAD_MB + 1). Only the restore address has its own cap (MAX_DB_IMPORT_MB + 1); in demo mode it keeps the small one.
- Images:
  - magic-byte check, Pillow verify, a decompression-bomb guard and EXIF orientation
  - alpha flattened to white, re-encoded to JPEG with metadata stripped
  - random token name, stored in DATA_DIR (not web-served), served only to staff with no-store
- Spreadsheets: extension plus magic sniffing; xlsx is opened read-only by openpyxl; row cap (5,000); CSV must be UTF-8.

### Data export
- Every value written to xlsx or CSV goes through safe(). Values starting with = + - @, tab or CR (including full-width variants) get a leading apostrophe. Tests prove "=HYPERLINK(...)" exports as text.

### Database backup and restore (new in 1.3.0)
Code: "geoattend/services/backup.py", "geoattend/web/routes/backup.py". Tests: "tests/test_v130.py".
- **Who.** Admin role only, POST only, CSRF token and same-origin check. Both routes return 403 when DEMO_MODE=true, and the buttons are disabled there with a notice.
- **What is never in the file.** Password hashes, device hashes, lockout counters, sessions, Remember me tokens, nonces, SECRET_KEY and other environment values. The download is sent with no-store.
- **What is in the file.** Names, usernames, attendance positions, IP addresses in the taps and the audit log. Treat it as personal data (R12).
- **Checks before anything is written.** File name, content type, size (default 25 MB), UTF-8, valid JSON without duplicate keys or NaN, app name and format version, exactly the known tables and fields, strict types and lengths, unique ids, names and dates, links between tables, coordinates and settings limits. Error texts name the place, not the content.
- **All or nothing.** One transaction with a lock deletes and inserts; any error rolls back. A safety copy of the current data is written first (file mode 0600, newest 5 kept, never web-served).
- **No password takeover.** The file cannot set a password: a file with a password_hash field is refused. Accounts that exist on this server keep their current hash. New ones get the argon2id hash of a random value that is thrown away, and must_change_password.
- **No lock-out.** The admin who restores keeps the account, role and password whatever the file says. All sessions and remembered sign-ins end; this admin gets a new session.
- **Traceable.** db_export, db_import and db_import_failed are written to the audit log. The restore adds missing audit entries and never removes one.
- **Limit.** 10 restore attempts per admin in 10 minutes.

### PWA / service worker
- Same-origin manifest with scope "/". The SW is versioned (ga-static-1.4.0) and deletes old caches on activate.
- It caches only /static/ assets and the offline page. Navigations are network-only, with the offline page as fallback. /api/, HTML and .xlsx are never cached (they are also no-store).
- Caches are cleared on logout (message plus Clear-Site-Data). The SW ignores messages from other origins. /sw.js is served no-cache.
- No tokens in localStorage or sessionStorage. Auth is only the HttpOnly cookie.

### Outbound requests: Google Maps shared-link lookup (new in 1.0.2)
Until 1.0.1 the server made no outbound requests for users. 1.0.2 adds one: when an admin or (since 1.3.0) a manager pastes a Google Maps **shared short link** (https://maps.app.goo.gl/... or https://goo.gl/maps/...) on Add/Edit location, the server follows it to Google Maps and reads the coordinates. Code: `geoattend/services/maplink.py`; entry points: POST /admin/locations/resolve-link and the location form posts. SSRF controls:

- **Who can trigger it.** Admins and managers (`deps.staff`); employees get 403, anonymous users are sent to login. Every POST needs the CSRF token and a same-origin Origin/Referer. Only text that is itself an https short link on those two hosts is ever fetched; coordinates and full Google links are parsed locally.
- **Allowlist.** The first URL must be https with host exactly `maps.app.goo.gl`, or `goo.gl` with a path starting `/maps/`. Every redirect target must be https and on the allowlist: maps.app.goo.gl, goo.gl, google.com, www.google.com, maps.google.com, consent.google.com, and Google country domains (google.<cc>, google.co.<cc>, google.com.<cc>, optionally www. or maps.) matched by the anchored regex `^(?:www\.|maps\.)?google\.(?:(?:co|com)\.)?[a-z]{2}$`. A redirect to any other host is refused, even if it carries coordinates.
- **URL checks.** http downgrades, IP-literal hosts (IPv4 and IPv6), explicit ports, user names/passwords, backslashes, control characters and URLs over 2,000 characters are refused.
- **Redirects.** Redirects are never followed automatically. At most 3 are followed by hand; a longer chain fails with "too_many_hops".
- **Address checks and DNS rebinding.** The host is resolved first and every returned address must be public (loopback, private, link-local including 169.254.169.254, multicast, reserved and unspecified addresses are refused). The TLS socket then connects to that checked address, so there is no second DNS lookup; SNI and certificate verification still use the host name.
- **Limits.** 5 s timeout for the whole lookup; no cookies are sent or stored; environment proxies are not used; redirect response bodies are not read; a 200 page is read up to 64 KB only to look for coordinates. Lookups are limited to 20 per user per minute.
- **Output.** Coordinates are range-checked (-90..90, -180..180). Failures are written to the audit log with the host and a short reason code only, never the query string. The admin sees a friendly message asking them to copy the numbers instead.
- **Tests.** `tests/test_shortlink_102.py` covers the good redirect chain (the user's link), disallowed hosts, http downgrade, too many hops, timeout, IP literals, ports, credentials, private DNS answers, and that the endpoint needs an admin or manager and CSRF. The HTTP layer is mocked, so tests never use the network.

### Supply chain and operations
- requirements.lock pins every transitive package with sha256 hashes. start.bat, start.sh and the Dockerfile install with --require-hashes.
- The Docker image runs as a non-root user.
- Secrets live only in .env (git-ignored and excluded from the ZIP).
- The audit log records admin and manager actions (who, what, target, IP and time) and cannot be edited from the app.
- Housekeeping purges used nonces, expired sessions, 180-day-old rejections and stale import files.

## Residual risks (honest)
- **R1 - Fake GPS (main residual).** A browser cannot prove a location is real. Mock-location apps on rooted Android or jailbroken iPhones can feed false coordinates. Mitigations:
  - server distance and accuracy checks
  - the impossible-jump flag
  - device binding
  - optional selfie
  - rejected-attempt log
  - the admin "where is everyone" view

  For high-stakes sites, combine with selfie review or spot checks.
- **R2 - In-process rate limiting.** Limits live in the memory of one process. With several workers or instances, each keeps its own counters. Lockout is stored in the database, so it is global. Use one instance, or put a proxy rate limit in front for very large deployments.
- **R3 - Remember me on shared devices.** A 30-day sign-in on a shared or stolen unlocked device stays usable until sign-out or until an admin uses "Sign out everywhere". The box is off by default. (The former R3, inline styles, was closed in 1.2.0.)
- **R4 - GPS accuracy depends on the device.** Indoor readings can be weaker than the limit. Admins can raise the accuracy limit or the radius per office.
- **R8 - Location check modes (1.0.1).** Balanced (default) accepts a tap up to min(accuracy, radius) beyond the radius, and Lenient accepts when the accuracy circle overlaps the zone. Both can therefore accept a check-in from just outside the fence, and a modified client can report a large accuracy value (capped at 500 m in Balanced, 1500 m in Lenient). Mitigations: every such tap is saved with its accuracy and a "Low accuracy" flag shown on the dashboard, the flagged list and the raw report; optional device binding (one phone per employee); optional selfie; impossible-jump flag; signed single-use nonces; server-side evaluation. Offices that need a tight fence can choose Strict. Browser location can also be spoofed by fake-GPS apps on rooted or developer-mode phones; no web app can fully prevent that.
- **R5 - OpenStreetMap tiles** are loaded from tile.openstreetmap.org (the only third-party origin). This reveals map views to the tile server. Self-host tiles via MAP_TILE_URL if needed.
- **R6 - Import previews** keep the chosen temporary passwords in a server-side JSON file for up to 1 hour (in DATA_DIR, never web-served) until confirmed.
- **R7 - Demo deployments** are public by design. Demo data is fake and demo accounts are locked against changes. DEMO_PASSWORD comes from the environment and is never shown. Visitors can add offices and employees as demo admin or manager.
- **R10 - Pillow CVE-2026-137940 (no fixed release yet).** pip-audit reports it for Pillow 13.0.0, the newest version. A crafted integer TIFF can crash a program that runs ImageMath divide or modulo by -1. GeoAttend Pro never imports ImageMath and never opens TIFF: uploads must pass a PNG/JPEG/WebP signature check and Pillow is told to use only those three decoders. Update Pillow when a fixed version is released.
- **R9 - Shared-link lookup depends on Google (1.0.2).** The lookup sends the short link to Google from the server, which reveals to Google that someone looked up that place (not who). If Google changes its redirect format or the server has no outbound internet access, the lookup fails; the admin can always copy the numbers instead, which needs no network. On the public demo, demo admins and managers can also use the lookup; the per-user rate limit and the allowlist keep this from becoming an open proxy.
- **R11 - Common passwords are allowed (1.3.0).** "Password123" meets the length and mix rule. Mitigations: 10+ characters, account lockout after 5 wrong tries, per-IP and per-user limits, argon2id. Ask staff to choose a phrase that is not easy to guess.
- **R13 - Managers can still record leave directly (1.4.0).** As in 1.3.0, a manager may enter, change or delete leave for any employee account, and may choose an employee's approver. This is needed for daily work, for example a sick call by phone, but it is a second way beside the approval. It never works for the manager's own account or for another manager, and each action is in the audit log. Give the Manager role only to people you trust with this.
- **R12 - Backup files hold personal data.** They are plain JSON without a signature. Store them encrypted or in a private place, and restore only files you downloaded yourself: whoever edits a file can change records, but cannot set a password.
