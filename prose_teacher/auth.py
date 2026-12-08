"""OpenRouter credentials: OPENROUTER_API_KEY, or a key from the OAuth PKCE flow, stored for later runs.

The flow follows https://openrouter.ai/docs/guides/overview/auth/oauth. A local
callback server on a free port receives the code; with --headless the user
copies the code from the page instead.
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import socket
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

AUTH_URL = "https://openrouter.ai/auth"
EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
KEY_LABEL = "prose-teacher"


class NoKey(RuntimeError):
    pass


def new_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def auth_url(code_challenge: str, callback: str | None, state: str | None) -> str:
    params = {"code_challenge": code_challenge, "code_challenge_method": "S256", "key_label": KEY_LABEL}
    if callback:
        params["callback_url"] = callback
    if state:
        params["state"] = state
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def exchange(code: str, verifier: str) -> str:
    body = json.dumps({"code": code, "code_verifier": verifier, "code_challenge_method": "S256"}).encode()
    req = urllib.request.Request(EXCHANGE_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        key = json.loads(resp.read()).get("key")
    if not key:
        raise NoKey("OpenRouter returned no key")
    return key


class CallbackServer:
    """Waits for OpenRouter's redirect on 127.0.0.1, and on ::1 when the system has it."""

    PAGE = b"<!DOCTYPE html><meta charset=utf-8><title>prose-teacher</title><p>prose-teacher is signed in to OpenRouter. You can close this tab.</p>"

    def __init__(self, state: str):
        self.state, self.code, self.error = state, None, None
        self._done = threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                code, state = q.get("code", [None])[0], q.get("state", [None])[0]
                if not code or state != outer.state:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b"Sign-in failed: the reply did not match this request.")
                    return
                outer.code = code
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(outer.PAGE)
                outer._done.set()

            def log_message(self, *args):
                pass

        self._servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)]
        self.port = self._servers[0].server_address[1]

        class V6(http.server.ThreadingHTTPServer):
            address_family = socket.AF_INET6

        try:
            self._servers.append(V6(("::1", self.port), Handler))
        except OSError:
            pass
        for s in self._servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @property
    def callback(self) -> str:
        return f"http://localhost:{self.port}/callback"

    def wait(self, timeout: float = 300) -> str | None:
        self._done.wait(timeout)
        for s in self._servers:
            s.shutdown()
            s.server_close()
        return self.code


def login(headless: bool = False, out=sys.stderr) -> str:
    verifier = new_verifier()
    if headless:
        url = auth_url(challenge(verifier), None, None)
        print(f"Open this page, approve, and paste the code it shows:\n\n  {url}\n", file=out)
        code = input("Code: ").strip()
    else:
        state = secrets.token_urlsafe(16)
        server = CallbackServer(state)
        url = auth_url(challenge(verifier), server.callback, state)
        print(f"Opening OpenRouter to sign in. If no browser opens, visit:\n\n  {url}\n", file=out)
        webbrowser.open(url)
        code = server.wait()
        if not code:
            raise NoKey("no answer from OpenRouter within five minutes; run `prose-teacher login --headless` to paste a code instead")
    key = exchange(code, verifier)
    store_key(key)
    print(f"Signed in. The key is stored in {credentials_path()}.", file=out)
    return key


def credentials_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "prose-teacher" / "openrouter.json"


def store_key(key: str) -> None:
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"key": key}, f)
    os.chmod(path, 0o600)


def stored_key() -> str | None:
    path = credentials_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text()).get("key") or None
    except (OSError, json.JSONDecodeError):
        return None


def forget_key() -> bool:
    path = credentials_path()
    if path.exists():
        path.unlink()
        return True
    return False


def api_key(interactive: bool | None = None) -> str:
    """OPENROUTER_API_KEY first, then the stored key, then a browser sign-in when a person is at the terminal."""
    key = os.environ.get("OPENROUTER_API_KEY") or stored_key()
    if key:
        return key
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
    if interactive:
        return login()
    raise NoKey("no OpenRouter key: set OPENROUTER_API_KEY, or run `prose-teacher login`")
