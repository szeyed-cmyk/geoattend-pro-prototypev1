# Authorization matrix - GeoAttend Pro v1.4.0

Developer: Syed Abue Tayeb Al-Zeyed

Legend: ✅ allowed · 👁 read-only · ⛔ 403 · ↪ redirect to /login (401 JSON for /api)

| Route | Anonymous | Employee | Manager | Admin |
|---|---|---|---|---|
| / (landing page when LANDING_FIRST=true, else redirect), /landing, /login, /about, /healthz, /manifest.webmanifest, /sw.js | ✅ | ✅ | ✅ | ✅ |
| POST /demo/login/{role} (demo mode only) | ✅ | ✅ | ✅ | ✅ |
| /change-password, POST /logout, POST /lang | ↪ | ✅ | ✅ | ✅ |
| /app, /app/attendance, /app/profile | ↪ | ✅ own data | ⛔ | ⛔ |
| /app/punch-requests (GET own requests, POST new request) | ↪ | ✅ own data | ⛔ | ⛔ |
| /app/leave-requests (GET own requests, POST new request), POST /app/leave-requests/{id}/cancel | ↪ | ✅ own data, cancel only while pending | ⛔ | ⛔ |
| GET /admin/punch-requests | ↪ | ⛔ | ✅ only people who have this manager as approver | ✅ all |
| POST /admin/punch-requests/{id}/approve, /reject | ↪ | ⛔ | ✅ only as the assigned approver, never an own request | ✅ never an own request |
| /admin/my-leave (GET own requests, POST new request), POST /admin/my-leave/{id}/cancel | ↪ | ⛔ | ✅ own data, cancel only while pending | GET opens Leave & holidays, POST ⛔ |
| GET /admin/leave-requests (opens the section in Leave & holidays) | ↪ | ⛔ | ✅ only people who have this manager as approver | ✅ all |
| POST /admin/leave-requests/{id}/approve, /reject | ↪ | ⛔ | ✅ only as the assigned approver, never an own request | ✅ never an own request |
| GET, POST /setup (only while no admin exists, not in demo mode; then 404) | ✅ | - | - | - |
| GET /api/checkin/nonce, POST /api/checkin, GET /api/me/today | ↪ | ✅ own data | ⛔ | ⛔ |
| /admin (dashboard), /admin/more, GET /api/admin/live | ↪ | ⛔ | ✅ | ✅ |
| GET /admin/locations | ↪ | ⛔ | ✅ | ✅ |
| /admin/locations/new, /admin/locations/{id} (GET/POST), toggle | ↪ | ⛔ | ✅ | ✅ |
| POST /admin/locations/{id}/delete | ↪ | ⛔ | ⛔ | ✅ |
| POST /admin/locations/resolve-link (shared Google Maps link to coordinates, CSRF token required) | ↪ | ⛔ | ✅ | ✅ |
| GET /admin/employees, /admin/employees/{id} | ↪ | ⛔ | 👁 | ✅ |
| /admin/employees/new, /{id}/edit, reset-password, reset-device, unlock, logout-all, toggle on an **employee** account | ↪ | ⛔ | ✅ role stays employee | ✅ (demo accounts locked) |
| The same on an **admin or manager** account (also the own account), or with another role in the form | ↪ | ⛔ | ⛔ | ✅ (not on self for role/toggle; demo accounts locked) |
| /admin/import (all steps), template.csv, credentials/{token}, errors/{token} | ↪ | ⛔ | ⛔ | ✅ (token bound to the same admin) |
| GET /admin/leaves | ↪ | ⛔ | ✅ | ✅ |
| POST /admin/leaves, /admin/holidays (add, edit, delete) | ↪ | ⛔ | ✅ (leave of employees) | ✅ |
| /admin/reports, /admin/reports/download | ↪ | ⛔ | ✅ | ✅ |
| /admin/rejections, /admin/selfie/{tap_id} | ↪ | ⛔ | 👁 | ✅ |
| /admin/settings (GET/POST), logo upload/remove, /admin/audit | ↪ | ⛔ | ⛔ | ✅ |
| POST /admin/settings/db-export, /admin/settings/db-import | ↪ | ⛔ | ⛔ | ✅ (403 for everyone in demo mode) |

**Who decides a request (1.4.0):**

| The person who asks | Assigned approver | Another manager | Admin | The person |
|---|---|---|---|---|
| Approver set | ✅ | ⛔ | ✅ (fallback) | ⛔ |
| No approver set | - | ⛔ | ✅ | ⛔ |

- The same rules apply to leave requests and punch requests.
- An approver must be an active admin or manager and cannot be the person. Admins have no approver.
- Managers can choose the approver of an employee account. Only an admin can choose the approver of a manager.
- Recording leave directly (POST /admin/leaves) is separate from requests: a manager can do it for every employee account, but not for the own account or another manager.

**Extra rules:**
- A password change pending blocks everything except /change-password and /logout (403 JSON for the API).
- Inactive users cannot sign in, and their sessions are revoked.
- All unsafe methods require a CSRF token and a same-origin Origin/Referer, on top of the role.
- Tests: tests/test_web.py (role matrix, crawl per role, IDOR, import token binding) and tests/test_security.py, tests/test_v120.py, tests/test_v130.py (every admin-only route as a manager, every admin route as an employee, role escalation) and tests/test_v140.py (approver rules, own requests, other managers).
