# Implementation contract

User-approved scope: trusted internal team; single Linux Docker host; one full OpenChamber/OpenCode per user; browser username/password login; persistent development home; CPU/memory/disk caps; administrator environment and public configs; user custom providers/skills/MCP/prompts. No sudo or nested Docker baseline. Public releases apply only at container start; user skills win public conflicts; public rules/prompts can be disabled/replaced.

## Ownership

- Gateway agent owns `gateway/` including its Dockerfile, dependencies, tests, HTML/CSS/JS. Python 3.13 + FastAPI, httpx, websockets, argon2, SQLite. No Docker socket.
- Controller agent owns `controller/` including its Dockerfile, dependencies and tests. Python 3.13 + FastAPI + Docker SDK, XFS provisioning. Internal authenticated API only.
- Runtime agent owns `runtime/` including image, entrypoint, configuration release/materialization logic and tests. Reuse validated /opt layout and pinned OpenChamber revision111c4bf9d18618944fb17ac4a90c30ea4bdb31f7 / OpenCode1.18.30.
- Main agent owns root Compose, example env, README, integration tests and final review.
- Do not edit another owner's files; propose interface changes to main agent.

## Deployment names / paths

- Compose project `coding-fleet`; services `gateway` (port8080), `controller` (port8090); instances dynamically created `coding-user-<32hex-id>`.
- Gateway to controller: `CONTROLLER_URL=http://controller:8090`, `CONTROLLER_TOKEN` shared opaque secret. HTTP `Authorization: Bearer <token>` required except /health.
- Gateway SQLite `/data/platform.sqlite`, initial admin `ADMIN_USERNAME` / `ADMIN_PASSWORD` (bootstrap only, password minimum 8 characters).
- Host data root `DATA_ROOT` default `/srv/coding-fleet`, mounted to controller at the SAME absolute path. Instance home source `<DATA_ROOT>/users/<id>/home`, user root includes all quota-accounted data. User id validated exact 32 lowercase hex.
- Releases host `<DATA_ROOT>/releases/<release-id>`; current marker `<DATA_ROOT>/releases/current` contains immutable release-id. Controller mounts releases read-only `/platform/releases` and user home `/home/openchamber`. Runtime selects release at container entrypoint and saves personal state/snapshots under home.
- Image `coding-fleet-runtime:1.0`, passed via `INSTANCE_IMAGE` env; runtime start waits for managed OpenCode health.
- Internal Docker networks created by controller per instance; gateway joins each instance network for proxy. `GATEWAY_CONTAINER` env identifies gateway container (Compose sets fixed `coding-fleet-gateway`).
- Per-instance Web backend requires an unguessable `OPENCHAMBER_UI_PASSWORD` even on bridge networks. Gateway automates upstream /auth/session with that password and maintains backend cookie. Password held by controller, returned only through authenticated controller API. Strip user Authorization/application auth session routing as needed; frontend should see authenticated upstream session. This avoids relying exclusively on bridge isolation for no-password backends. Never return backend password to browser.
- Public routing: `PLATFORM_ORIGIN` default `http://localhost:8080` is the only accepted public origin. Login and management live under `/fleet/`; all other HTTP/SSE/WS requests proxy to the authenticated account's own backend without changing the browser origin. Cookies are host-only; application cookies are account-namespaced. Login/logout/account switches clear private browser application state. Public process health is `/fleet/health`; authenticated `/health` proxies application health. HTTPS is provided by the production entrypoint.

## Controller API contract

JSON errors `{ "detail": "..." }`, meaningful 4xx/5xx. Actions bounded timeouts. Return 503 if Docker/preflight unavailable; health shouldn't require Docker. All runtime details returned ONLY internal.

- `GET /v1/system` -> `{quota_mode, quota_enforced, ready, errors:[], image, data_root}`.
- `GET /v1/instances` -> list of instance records.
- `GET /v1/instances/{id}` -> record.
- `PUT /v1/instances/{id}` JSON `{cpu:2,memory_mb:2048,disk_gb:20,env?:{}}` -> record; create/update desired limits. Omitted env preserves existing values (new instances use an empty map); explicit `{}` clears env. Env keys validated and reserved runtime/auth/platform variables prohibited. No arbitrary image/mount/network input from API.
- `POST /v1/instances/{id}/start` / `stop` / `restart` / `rebuild` -> record. Restart is container stop/start (new public release adopted); rebuild preserves home and uses configured image. Rebuild used for environment updates.
- `DELETE /v1/instances/{id}` -> remove container/network, preserve home by default; no automatic user data deletion.
- `GET /v1/instances/{id}/stats` -> `{cpu_percent,memory_bytes,memory_limit_bytes,disk_used_bytes,disk_limit_bytes,disk_enforced,status}`; unknown metrics null, never fabricate enforcement.
- record `{id,status,cpu,memory_mb,disk_gb,env,backend_url,backend_password,applied_release?,image,error?}`. Status includes stopped/running/missing/error. Controller state stored atomically under data root; exclude password/env values from logs.
- `GET /v1/releases` -> `{current, releases:[{id,created_at?}]}`.
- `POST /v1/releases` JSON `{id,config:{},rules:{stableId:body},skills:{skillName:{"SKILL.md":body,"scripts/foo.sh":body}}}` -> release summary. Validate safe relative paths, SKILL frontmatter name, max sizes, forbid traversal; create immutable version only.
- `POST /v1/releases/{id}/activate` -> `{current:id}`; only atomic marker update, do not restart instances.

## Public release schema

`release.json` file under each release directory contains `{id,config,rules,skills}` as above. Missing current marker means no public defaults, boot succeeds. Runtime retains selected release id in `~/.config/coding-fleet/state.json`; personal choices survive new releases. Stable rule IDs; explicit overrides reset/follow choices via user-accessible file or small UI endpoint. Never overwrite/delete unknown personal support files. Invalid publication cannot destroy last active user configuration.

## Gateway product minimum

- Platform form login/logout; initial admin account; admin users create/disable/password reset with an 8-character minimum; ordinary user own instance status/start/stop/restart; admin set quotas/env, rebuild instances, publish/activate public release JSON.
- Password hashes, opaque revocable server-side sessions, host-only HttpOnly cookie, CSRF validation for writes and Origin for WS; disable/logout terminates existing proxy streams. No credentials in HTML/API responses.
- Unauthenticated navigation redirects to same-origin `/fleet/login`; gateway proxies full path HTTP, SSE, WS to the session account after authorization. Reserve `/fleet/*` for platform UI/auth, not application API. Explicit `/fleet/` remains the management dashboard; missing/stopped instances land there. Logout revokes the current session family and its active proxy streams. Different accounts use independent browser sessions.
- Automate instance password handshake and preserve its cookie; browser never needs second password. Backend 401 can refresh credentials once, no unbounded request replay. No redirects to arbitrary origins or arbitrary host proxying.
- Secrets hidden from public instance record. Allow retries while instance starting.

## Development vs production

- `QUOTA_MODE=xfs` default: controller refuses instance provisioning unless filesystem and project quota enforcement are verified. Host controller needs narrow explicit quota capabilities/mounts documented by implementation.
- `QUOTA_MODE=development` opt-in: named volume homes permitted for Docker Desktop portability; UI explicitly says disk quota is NOT enforced; production mode cannot silently fall back.
- Tests use isolated containers/volumes/networks and dummy credentials. No actual model calls. Do not mutate host Docker settings, firewall or existing resources. Use unique names. No broad prune.
- No git commits requested. Record commands, workdir, statuses, relevant logs. Respect existing prototypes/research, leave them intact.
