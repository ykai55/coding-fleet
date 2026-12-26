# Admin UX implementation contract

Scope approved by user: React + MUI administration, full configuration UX including directory/ZIP skills and platform model credentials. Preserve single-origin account-based instance reverse proxy. Baseline commit eb21bd1. No automatic git commit requested for this change.

## Ownership

- Frontend agent: `frontend/**` only, React/TypeScript/MUI/Vite, pinned package lock, tests. No API server edits.
- Gateway agent: `gateway/**` only, SPA serving/API facade/security, Dockerfile (build context becomes repository root). No frontend source edits.
- Backend/runtime agent: `controller/**`, `runtime/**` only, drafts/release retrieval/import/credentials and runtime auth distribution; update owned README/tests.
- Main: root Compose/docs, integration tests coordination and final verification/deployment.

## Pages and interaction

- Chinese UI, responsive desktop sidebar/mobile drawer, consistent topbar with own account, visible open development machine and logout actions, clear loading/empty/error states.
- Overview: readiness, quota mode, own instance, admin user counts. Accounts/instances: searchable table, create user dialog, per-user detail tabs quotas/environment, start/stop/restart/rebuild, disable/reset password, explicit env replace opt-in.
- Public draft pages: Models/providers, MCP, Public instructions (rules), Agent base prompts / commands, Skills. All sections edit ONE shared draft without losing unrelated/advanced OpenCode fields. Global Save Draft, Preview Changes, Publish actions; version history loads a release as draft and activates an existing version. Immutable release semantics, next-container-start only.
- Credentials page is separate from the public draft: shared API keys with status-only readback and explicit replacement/deletion, plus centrally managed Codex device authorization, account selection, state and model discovery. OAuth credentials stay in CodexBroker; instances receive scoped platform proxy keys.
- Skills: directory input (webkitdirectory), ZIP input, tree/preview, text edit, binary size/type, execute bit toggle, remove/rename file with validation; import result enters draft, never publishes automatically. Native name comes from SKILL.md frontmatter, not uploaded directory name.
- Models form includes provider ID/type npm/baseURL/model IDs/default model, no embedded shared key. Advanced JSON import/export remains escape hatch; preserve unknown keys on form edits.
- Prompts distinguish additive instructions vs `config.agent.<name>.prompt` base override; both supported, user overrides retained. Raw JSON is not primary UI.
- Avoid committing secrets/browser storage with credentials. Draft save is explicit; local in-memory unsaved state survives navigation. Warn on unsaved full-page navigation. Optimistic revision conflict gets clear reload/retry path, don't overwrite another admin.

## SPA and gateway contract

- One public origin, app `/`, admin SPA `/fleet/` plus named subroutes; login SPA `/fleet/login`. API and assets never swallowed by SPA fallback.
- Vite `base=/fleet/` outputs `dist/index.html`, `dist/assets/*`; gateway serves assets at `/fleet/assets/*` (preserve existing auth-transition.js/bridge assets for OpenChamber).
- HTML meta `<meta name="csrf-token" content="__FLEET_LOGIN_CSRF__">` replaced by gateway only for login shell. Script-src self; MUI style-src self unsafe-inline (or appropriate nonce, no script unsafe-inline).
- Existing endpoints retained: `/api/me` under `/fleet` returns user, csrf, instance_url; users create/disable/password, instance GET/PUT/actions/stats, releases list/publish/activate.
- Add public `GET /fleet/api/login-challenge` -> `{csrf}` plus existing login challenge cookie. Allows new challenge after failed login (single-use). Same challenge flow existing JSON POST login.
- SPA obtains current session via GET me, sends X-CSRF-Token for writes and uses same-origin browser Origin. Logout calls existing endpoint then clears app browser state via existing auth-transition utility and navigates login. Login clears previous user's state then response.redirect (/ or dashboard).
- Add admin-only endpoints below; gateway routes match controller endpoint with `/fleet/api` instead of `/v1`. All writes require admin+CSRF, all secrets body never logged.
- Bootstrap, account creation, and password reset require passwords of at least 8 characters.

## New APIs (both layers same payload)

1. `GET /v1/draft` -> `{revision:integer,release:{id:"draft",config:{},rules:{},skills:{}}}`. Initialize from current active release or empty on first access. No secret credentials in this document.
2. `PUT /v1/draft` body `{revision,release}` -> updated wrapper. Revision compare-and-swap persisted atomically, mismatch409. Validate schema and skills. `id` may be draft; actual publication uses unique release ID through existing POST /v1/releases.
3. `GET /v1/releases/{id}` -> full release `{id,config,rules,skills}` admin-only. Existing releases list summary unchanged. Existing POST creates immutable release, activate separate.
4. `POST /v1/skills/import` -> `{name,files,file_count,total_bytes}`. Body either `{format:"zip",data:<base64-zip>}` or `{format:"directory",files:{"root/SKILL.md":<file>,...}}`. Single skill per import; allow wrapper root directory or root SKILL.md, reject multiple/nested definitions. Normalize paths and executable flags. Does not publish or change draft; returns normalized content for frontend.
5. `GET /v1/credentials` -> `{revision,credentials:[{provider,configured:true,updated_at}]}`.
6. `PUT /v1/credentials/{provider}` body `{key:<nonempty API key>}` -> metadata ONLY `{provider,configured:true,updated_at}`.
7. `DELETE /v1/credentials/{provider}` -> `{provider,configured:false}`. API credentials are held outside releases and never returned. Platform start/restart/rebuild adopts the current credential snapshot into a dedicated native authentication namespace. Set/remove UI explains the adoption timing.
8. `POST /v1/draft/publish` body `{revision,id,activate:false}` -> `{id,current?}`. Atomically validates draft revision and publishes exactly that saved snapshot; stale revision409 creates no release. Frontend uses this route for publication. Raw POST releases remains compatible for explicit import.

## Skill file values and limits

- Keep legacy text string supported.
- Extended object `{base64:<strict-base64>,mode:420|493}` (0644 or0755). Text can be edited by decoding and re-encoding. SKILL.md UTF-8 with valid name/description. Accept ordinary safe relative Unicode paths/spaces, reject absolute/traversal/backslash, duplicate normalized names, symlinks/special devices, nested SKILL.md, file/directory collisions.
- ZIP max16MiB compressed; decoded skill max16MiB, <=512 files, <=4MiB/file. Whole release JSON wire<=32MiB, decoded combined skills<=24MiB; frontend reject early, gateway bounded request body32MiB for new bulk endpoints/releases/draft, controller same. Runtime prior16MiB read ceiling updated to32MiB. Preserve script execute bit (0755) and binary bytes; never restore setuid/owner/group permissions.
- Directory browser API doesn't preserve source Unix mode; allow explicit executable toggle, show this limitation. ZIP Unix execute bit may be retained after sanitization.

## Credentials runtime contract

- Controller persists shared API credentials outside releases under DATA_ROOT/credentials. In development add SOURCE_CREDENTIAL_VOLUME and mount named shared volume there; production bind same absolute root credentials subdir.
- Instances mount ONLY this credential defaults directory read-only at `/platform/credentials`. Snapshot document `defaults.json` contains `{revision,providers:{providerId:{type:"api",key:"..."}}}`; runtime must be able to read it (root-owned group1000 readable directory/file). No secret copied into public config/release/state responses.
- OpenChamber enterprise mode disables personal provider connection. Controller snapshots provider configuration, a system `provider.use` allowlist, and a separate credential file per instance before platform start/restart/rebuild. Runtime synchronizes credentials through the native V2 API under `coding-fleet.<provider>` and isolates managed requests from existing personal accounts. Keys never enter public configuration; rotation creates and activates the new credential before deleting obsolete platform entries. Personal accounts remain stored.
- Existing live containers need rebuild once to receive new read-only credential mount/runtime image. Subsequent credential updates apply on next container start. Main deploy updates control plane, does not automatically restart user's live instance.
- Ordinary provider IDs use shared API-key snapshots. The reserved `fleet-codex` provider uses an instance proxy key, while CodexBroker owns OAuth refresh and Responses forwarding. A shared account switch affects new session bindings; existing bindings remain on their original account.

## Verification

- Meaningful backend tests: draft conflict, immutable releases, skill import boundaries, secret no-readback, platform credential rotation and native namespace isolation, OAuth refresh/revocation races, streaming cancellation, and session-account binding.
- Frontend typecheck/build + state/form tests; real Playwright acceptance through built gateway covers navigation, form draft edits/reload/publish, credentials write-only, ZIP/directory import, account lifecycle, visible logout and OpenChamber controls.
- Use isolated containers and test fake credentials. Do not modify live coding-fleet volumes or read user's real auth. Only main performs final deployment. No model paid requests.
