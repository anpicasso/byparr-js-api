"""Opt-in smoke test: real browser POST locally, then egress verification via proxy."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8191"
TOKEN = Path(os.environ.get("COMPANION_TOKEN_FILE", "/run/secrets/companion_token")).read_text().strip()


def call(method, path, body=None, token=TOKEN):
    request = Request(BASE + path, method=method,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urlopen(request, timeout=150) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>Companion fixture</title><p id='value'>ready</p>")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"echo": body, "cookie": self.headers.get("Cookie", "")}).encode())


def main():
    try:
        call("POST", "/js/sessions", {"url": "https://example.com"}, token="invalid")
        raise AssertionError("unauthorized request accepted")
    except HTTPError as error:
        assert error.code in (401, 403)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    session = None
    try:
        fixture_url = f"http://127.0.0.1:{server.server_port}"
        vanilla = call("POST", "/v1", {"cmd": "request.get", "url": fixture_url}, token="")
        assert vanilla["status"] == "ok" and vanilla["solution"]["status"] == 200, vanilla
        assert "Companion fixture" in vanilla["solution"]["response"]
        loaded = call("POST", "/load", {"urls": [fixture_url]}, token="")
        assert "ready" in loaded[0]["page_content"], loaded
        assert "version" in call("GET", "/health", token="")
        print("PASS: original /v1, /load and /health without JS credentials")
        session = call("POST", "/js/sessions", {
            "url": f"http://127.0.0.1:{server.server_port}",
            "wait_for": "() => document.querySelector('#value')?.textContent === 'ready'",
        })
        path = "/js/sessions/" + session["id"]
        result = call("POST", path + "/evaluate", {
            "script": """async (arg) => {
                document.cookie = 'companion_test=yes; SameSite=Lax';
                document.querySelector('#value').textContent = arg.value;
                const response = await fetch('/echo', {method:'POST',
                    headers:{'Content-Type':'application/json'}, body:JSON.stringify(arg)});
                return {status:response.status, data:await response.json()};
            }""", "arg": {"value": "verified"},
        })["result"]
        assert result["status"] == 200 and result["data"]["echo"] == {"value": "verified"}, result
        assert "companion_test=yes" in result["data"]["cookie"], result
        result = call("POST", path + "/evaluate", {
            "script": "() => document.querySelector('#value').textContent"})["result"]
        assert result == "verified", result
        call("DELETE", path)
        session = None
        try:
            call("POST", path + "/evaluate", {"script": "() => true"})
            raise AssertionError("deleted session usable")
        except HTTPError as error:
            assert error.code == 404
        print("PASS: auth; real browser readiness, JS, same-context cookies, POST, persistence, delete")
    finally:
        if session:
            call("DELETE", "/js/sessions/" + session["id"])
        server.shutdown()
        server.server_close()
    proxy = os.environ.get("TEST_PROXY", "http://tailscale-proxy:1055")
    from urllib.request import ProxyHandler, build_opener
    with build_opener(ProxyHandler({"https": proxy})).open("https://api.ipify.org?format=json", timeout=30) as response:
        expected_ip = json.load(response)["ip"]
    request = Request(BASE + '/v1', data=json.dumps({
        'cmd': 'request.get', 'url': 'https://api.ipify.org?format=json'}).encode(),
        headers={'Content-Type': 'application/json', 'X-Proxy-Server': proxy})
    with urlopen(request, timeout=150) as response:
        vanilla = json.load(response)
    assert vanilla['status'] == 'ok' and expected_ip in vanilla['solution']['response'], vanilla
    print('PASS: original /v1 X-Proxy-Server egress')
    session = call("POST", "/js/sessions", {"url": "https://api.ipify.org?format=json", "proxy": proxy})
    try:
        result = call("POST", "/js/sessions/" + session["id"] + "/evaluate", {
            "script": "() => JSON.parse(document.body.innerText)"})["result"]
        assert result["ip"] == expected_ip, result
        print("PASS: real browser egress matches independent HTTP proxy")
    finally:
        call("DELETE", "/js/sessions/" + session["id"])


if __name__ == "__main__":
    main()
