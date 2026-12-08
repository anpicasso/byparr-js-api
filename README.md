# Byparr JS API

A small, authenticated session API for executing JavaScript in Byparr's browser environment. Unofficial companion to [Byparr](https://github.com/ThePhaseless/Byparr), not an upstream feature.

## Why a companion, not a fork?

Byparr's HTTP extraction API does not expose a remote Playwright/CDP connection or arbitrary JavaScript evaluation. This service runs **both APIs in one container**. `combined.py` imports the original Byparr FastAPI app, mounts our session app at `/js`, and runs both startup/shutdown lifecycles. It uses the official Byparr image and its existing `src.utils.get_browser()` factory. No upstream files are modified, no Docker socket is mounted, and no additional Python packages are installed.

It owns **new browser sessions**; it cannot attach to a page created by Byparr's `/v1` or `/load`. The original `/v1`, `/load`, `/health` and `/docs` remain available unchanged. `/v1` creates and closes a browser per request; `/load` reuses a browser within one URL batch. Our sessions keep their own browser alive across evaluation requests. This uses Playwright internally, not a CDP endpoint. The factory is an internal upstream interface: image upgrades require testing, even though no fork is maintained.

## Start

The provided deployment requires Docker Compose and an available port 8191. The image runs as UID 1000; ensure that UID can read the secret file.

```bash
git clone https://github.com/anpicasso/byparr-js-api.git
cd byparr-js-api
install -d -m 700 secrets
(umask 077; openssl rand -hex 32 > secrets/token)
# Create once, or reuse the existing network:
docker network inspect egress-proxy >/dev/null 2>&1 || docker network create egress-proxy
docker compose up -d --wait
```

Bound only to `127.0.0.1:8191`. The shared network makes an independently deployed proxy reachable; it does **not** automatically enable a proxy. Set `proxy` on session creation to opt in. No Tailscale credentials or proxy service are bundled.

An external secret file can be selected with `COMPANION_TOKEN_FILE=/absolute/path/token docker compose up -d`. Never commit tokens. Do not publish this port publicly; use an authenticated SSH tunnel for remote administration.

## Images and replacing vanilla

Compose defaults to `ghcr.io/thephaseless/byparr:latest`; it does not build an image. Our Python files are mounted read-only and the startup command runs `combined:app`. `latest` is a moving tag, not an automatic updater: use `docker compose pull && docker compose up -d --wait` to upgrade, then run the tests. Internal upstream APIs can change. To pin a tested image, set `BYPARR_IMAGE=ghcr.io/thephaseless/byparr@sha256:<digest>` in `.env` or the command environment.

Test on an unused host port first (`BYPARR_PORT=8192 docker compose up -d --wait`). Once verified, stop vanilla, recreate this service without the port override to take over `8191`, verify both APIs, then remove the old container. Keep the proxy in its independent deployment. Existing `/v1` clients retain their URL; previous standalone JS clients must change from `:8192/sessions` to `:8191/js/sessions`.

The two-session limit applies only to `/js`, not upstream `/v1` concurrency. Container resource limits cover both. The Docker health check uses lightweight `/js/health`; upstream `/health` still launches a browser and checks connectivity.

## API

All session routes require `Authorization: Bearer <token>`. `/js/health` is public and contains no session data. Upstream authentication behavior is unchanged: the JS token does not protect `/v1`; `/load` supports upstream `OWUI_API_KEY`. Keep the entire service private. API docs: `/docs` (upstream), `/js/docs` (sessions). There is no CORS allowance.

- `POST /js/sessions`: open a page; optional `proxy`, `wait_for` JavaScript predicate and `timeout_ms`.
- `POST /js/sessions/{id}/evaluate`: execute `script` with optional JSON `arg`; return `{ "result": ... }`.
- `DELETE /js/sessions/{id}`: close the browser and release resources.

Example Python client (stdlib only):

```python
import json
from pathlib import Path
from urllib.request import Request, urlopen

token = Path("secrets/token").read_text().strip()

def call(method, path, payload=None):
    request = Request(
        "http://127.0.0.1:8191" + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method=method,
    )
    with urlopen(request, timeout=150) as response:
        raw = response.read()
        return json.loads(raw) if raw else None

session = call("POST", "/js/sessions", {
    "url": "https://example.com",
    # Optional: "proxy": "http://tailscale-proxy:1055",
    "wait_for": "() => document.title.length > 0",
})
try:
    print(call("POST", f"/js/sessions/{session['id']}/evaluate", {
        "script": "() => ({title: document.title, url: location.href})",
    }))
finally:
    call("DELETE", f"/js/sessions/{session['id']}")
```

`script` may be an async function and use browser `fetch()`. It executes in the same page/context that was opened and validated, retaining cookies and the configured proxy. Browser origin/CORS rules still apply. Use `wait_for` for site-specific readiness; opening a page is **not proof** of an anti-bot check passing. There is no universal CAPTCHA solver or guarantee of success, and single-use verification tokens must not be treated as reusable cookies.

## Limits and security

Defaults: two sessions, five-minute idle TTL, one worker. Requests are serialized per session. Timed-out evaluation closes the session rather than leaving JavaScript running. Shutdown closes sessions; restarts lose them. Request bodies and returned results are bounded.

**Trusted operators only. Arbitrary JavaScript is not sandboxed from the browser session or its network access.** A token holder can read page data and make requests to services reachable from the container, including through its proxy. Do not use personal logged-in profiles, mount credentials, or share this API with untrusted tenants. Loopback binding is not authentication; the bearer token remains mandatory.

## Tests

Offline lifecycle/security tests use fake browser objects, not live third-party verification:

```bash
docker compose run --rm --no-deps \
  -v "$PWD/test_companion.py:/app/test_companion.py:ro" \
  -v "$PWD/test_combined.py:/app/test_combined.py:ro" \
  --entrypoint /app/.venv/bin/python companion -m unittest -v test_companion test_combined
```

Live smoke test on the running deployment (local browser fixture plus ipify egress check through the separate proxy):

```bash
docker compose exec -T companion /app/.venv/bin/python < test_live.py
```

Verified against Byparr 3.1.1 (`latest` at testing, digest `sha256:c66fa161187b8fa527bfad7eefa2647ea1c553f77df68cbffd6fe83366d1787b`): original `/v1`, `/load`, `/health`, `/v1` proxy header, offline auth/lifecycle tests, real JavaScript execution, same-context cookies, browser POST, persistent page state, deletion, and proxy egress. These checks do not establish a universal anti-bot success rate.

## License

GPL-3.0-or-later. The Byparr image and bundled dependencies retain their upstream licenses. This repository does not vendor or modify Byparr's source.
