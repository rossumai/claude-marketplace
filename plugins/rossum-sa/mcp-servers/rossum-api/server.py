#!/usr/bin/env python3
"""MCP server for Rossum APIs."""

import difflib
import hashlib
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlparse

try:
    import certifi
    _ssl_context = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _ssl_context = ssl.create_default_context()

_cached_base_url = None
_cached_token = None
_token_validated = False
_client_capabilities = {}
# clientInfo.name from initialize: "claude-ai" is the desktop app / Cowork, "claude-code" the CLI.
_client_name = ""
_server_request_counter = 0


# --- MCP protocol ---


def _log(msg):
    print(msg, file=sys.stderr, flush=True)


def read_message():
    line = sys.stdin.readline()
    if not line:
        return None
    try:
        return json.loads(line)
    except (json.JSONDecodeError, ValueError) as e:
        _log(f"Failed to parse message: {e}")
        return None


def write_message(msg):
    sys.stdout.write(json.dumps(msg, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def respond(request_id, result):
    write_message({"jsonrpc": "2.0", "id": request_id, "result": result})


def respond_error(request_id, code, message):
    write_message({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def tool_result(request_id, text, is_error=False):
    result = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["isError"] = True
    respond(request_id, result)


def _next_server_id():
    global _server_request_counter
    _server_request_counter += 1
    return f"s-{_server_request_counter}"


def _elicit(message, schema):
    """Request user input via MCP elicitation. Returns content dict or None."""
    if "elicitation" not in _client_capabilities:
        return None
    req_id = _next_server_id()
    write_message({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "elicitation/create",
        "params": {
            "message": message,
            "requestedSchema": schema,
        },
    })
    while True:
        resp = read_message()
        if resp is None:
            return None
        if resp.get("id") == req_id:
            result = resp.get("result", {})
            if result.get("action") == "accept":
                return result.get("content", {})
            return None


# --- URL validation ---


_BEARER_RE = re.compile(r"[Bb]earer\s+([^\s\"']+)")
_HTTPS_URL_RE = re.compile(r"https://[^\s\"']+")


def _parse_connection_string(text):
    """Extract (token, base_url) from a curl-style snippet.

    Returns (token, base_url) — either may be None if not found.
    The base URL is returned as-is for the caller to validate/normalize.
    """
    if not text:
        return (None, None)
    token_match = _BEARER_RE.search(text)
    url_match = _HTTPS_URL_RE.search(text)
    token = token_match.group(1) if token_match else None
    base_url = url_match.group(0) if url_match else None
    return (token, base_url)


def _validate_base_url(url):
    """Validate and normalize a base URL. Returns origin or None.

    Normalizes common Rossum URL variants so callers don't need to know the
    canonical hostname.  For example ``us.api.rossum.ai`` is rewritten to
    ``us.app.rossum.ai`` because the ``*.api.*`` subdomain does not expose
    the Data Storage service (``/svc/data-storage/...``). Likewise the
    ``api.<org>.rossum.ai`` form the admin UI's curl connection string shows
    (e.g. ``api.elis.rossum.ai``) serves the REST API but 404s every ``/svc/*``
    path, so the ``api.`` prefix is dropped.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    if parsed.scheme != "https":
        return None
    if not parsed.hostname:
        return None
    hostname = parsed.hostname
    # *.api.rossum.ai → *.app.rossum.ai (data-storage lives on *.app.*)
    if hostname.endswith(".api.rossum.ai"):
        hostname = hostname.replace(".api.rossum.ai", ".app.rossum.ai")
    # api.<org>.rossum.ai → <org>.rossum.ai (REST only on the api. host, no /svc/*)
    elif hostname.startswith("api.") and hostname.endswith(".rossum.ai") \
            and hostname != "api.rossum.ai":
        hostname = hostname[len("api."):]
    origin = f"https://{hostname}"
    if parsed.port and parsed.port != 443:
        origin += f":{parsed.port}"
    return origin


# --- Connection state ---


def _check_health(base_url):
    """Check if the Data Storage API is reachable (no auth required)."""
    req = urllib.request.Request(
        f"{base_url}/svc/data-storage/api/healthz",
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10, context=_ssl_context) as resp:
            return resp.status == 200
    except Exception:
        return False


def _probe_token(base_url, token):
    """Validate a token with a lightweight API call. Returns (ok, error_detail)."""
    req = urllib.request.Request(
        f"{base_url}/api/v1/auth/user",
        headers=_auth_headers(token=token),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10, context=_ssl_context) as resp:
            return (True, None)
    except urllib.error.HTTPError as e:
        return (False, f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}")
    except ssl.SSLError as e:
        return (False, f"SSL error: {e}. Try: python3 -m pip install certifi")
    except Exception as e:
        return (False, f"{type(e).__name__}: {e}")


def _login_with_password(base_url, username, password):
    """Exchange username+password for an API token via /v1/auth/login. Returns (token, error)."""
    req = urllib.request.Request(
        f"{base_url}/api/v1/auth/login",
        data=json.dumps({"username": username, "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15, context=_ssl_context) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            token = data.get("key")
            if not token:
                return (None, "Login succeeded but no token returned.")
            return (token, None)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        if e.code == 401:
            return (None, "Invalid username or password.")
        return (None, f"HTTP {e.code}: {body}")
    except ssl.SSLError as e:
        return (None, f"SSL error: {e}. Try: python3 -m pip install certifi")
    except Exception as e:
        return (None, f"{type(e).__name__}: {e}")


def _invalidate_connection():
    """Clear cached connection state.

    Also decides whether the environment bootstrap may run again. Where the
    connection came from the environment, one more attempt is right: a 401 is
    not proof the token expired (_emit_http_error cannot tell "expired" from
    "forbidden on this object"), and an unattended session has no other way
    back. Where the user connected explicitly, it is not: silently continuing
    against whatever org the environment names — a different org, possibly
    production — is the worst available outcome, so the bootstrap stays shut.
    """
    global _cached_base_url, _cached_token, _token_validated
    global _connection_source, _autoconnect_attempted
    _cached_base_url = None
    _cached_token = None
    _token_validated = False
    if _connection_source == "env":
        _autoconnect_attempted = False
    _connection_source = None


_SERVER_VERSION = "0.54.0"
_USER_AGENT = f"rossum-sa-mcp/{_SERVER_VERSION}"
_current_tool = None  # name of the in-flight tool; emitted as X-Rossum-MCP-Tool


def _auth_headers(extra=None, token=None):
    """Auth + telemetry headers for every Rossum API request.

    Always sets Authorization (Bearer) and a stable User-Agent. When a tool call
    is in flight, adds X-Rossum-MCP-Tool so server-side telemetry can attribute
    traffic per tool. `extra` merges in/overrides (e.g. Content-Type). `token`
    overrides _cached_token (used by the pre-auth validation probe)."""
    headers = {"Authorization": f"Bearer {token or _cached_token}", "User-Agent": _USER_AGENT}
    if _current_tool:
        headers["X-Rossum-MCP-Tool"] = _current_tool
    if extra:
        headers.update(extra)
    return headers


_NOT_CONNECTED_MSG = "Not connected to Rossum. Call rossum_set_token to establish a connection — with project_dir=<the project folder's absolute local path> when the session has an rdc/prd2 project folder. If that fails, tell the user right away and ask whether to fix the token or continue from local files only; never continue silently."


# Non-interactive bootstrap. rossum_set_token is the only way in, and its
# credential prompt needs a user to answer it — so a session that has none
# (`claude -p`, an `--agent` run, a scheduled or cloud agent) cannot connect at
# all, however clearly the not-connected message is worded. The environment is
# the way in for those: set it once and every server the CLI spawns inherits it.
# Names follow what the rest of the plugin already uses (ROSSUM_TOKEN /
# ROSSUM_API_URL in the b2brouter, queue-engine-binding and coupa-bulk scripts);
# the *_API_TOKEN and *_BASE_URL spellings are accepted because they are what
# people reach for first. A URL carrying the /api/v1 path is fine —
# _validate_base_url reduces it to the origin.
_ENV_TOKEN_VARS = ("ROSSUM_TOKEN", "ROSSUM_API_TOKEN")
_ENV_URL_VARS = ("ROSSUM_API_URL", "ROSSUM_BASE_URL", "ROSSUM_URL")

# The silent path gets a destination allow-list that rossum_set_token does not
# need. set_token's URL is typed by a human in the moment; this one is ambient
# and the two halves resolve independently, so a URL alone — from a project's
# .claude/settings.json `env`, say — would be enough to send the SA's own token
# to an arbitrary origin as a Bearer header, with no prompt. Every real Rossum
# org is under these suffixes (checked across the client projects to hand); any
# other destination has to go through set_token, where a person sees it.
_ROSSUM_HOST_SUFFIXES = (".rossum.ai", ".rossum.app")
_autoconnect_attempted = False
_project_refresh_hint = None  # refresh step for the last project token resolved
_connection_source = None  # "explicit" (rossum_set_token) | "env" | None


def _first_env(names):
    """First non-empty environment variable from *names*, as (name, value)."""
    import os

    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return (name, value)
    return (None, None)


def _env_base_url():
    """(var_name, origin) for the environment's base URL; origin None if unusable.

    Shared by the bootstrap and data_storage_healthz so both name the same
    destination. Validates and allow-lists but never probes — healthz is
    deliberately auth-free and must stay that way.
    """
    url_var, raw_url = _first_env(_ENV_URL_VARS)
    if not raw_url:
        return (None, None)
    origin = _validate_base_url(raw_url)
    if not origin:
        _log(f"Rossum autoconnect: {url_var} is not a valid https:// URL.")
        return (url_var, None)
    host = urlparse(origin).hostname or ""
    if not host.endswith(_ROSSUM_HOST_SUFFIXES):
        _log(f"Rossum autoconnect refused: {url_var} points at {host}, which is not a "
             f"Rossum host. Use rossum_set_token for a non-Rossum destination.")
        return (url_var, None)
    return (url_var, origin)


def _read_rdc_project(root):
    """{env: (api_base, token_or_None, how_to_fix)} for an rdc project root."""
    import os

    try:
        import tomllib  # stdlib since 3.11
        with open(os.path.join(root, "rdc.toml"), "rb") as f:
            envs = tomllib.load(f).get("envs") or {}
    except ImportError:
        # Cowork's VM runs the server on Python 3.10 (no tomllib); read just [envs.<name>] api_base.
        # shortcut: no inline tables / multi-line strings, upgrade if rdc.toml ever uses them.
        envs, current = {}, None
        with open(os.path.join(root, "rdc.toml"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r"""^\s*\[\s*envs\.(?:"([^"]+)"|'([^']+)'|([\w-]+))\s*\]""", line)
                if m:
                    current = next(g for g in m.groups() if g)
                    envs[current] = {}
                elif line.lstrip().startswith("["):
                    current = None
                m = re.match(r"""^\s*api_base\s*=\s*["']([^"']+)["']""", line)
                if m and current is not None:
                    envs[current]["api_base"] = m.group(1)
    out = {}
    for env, cfg in envs.items():
        token = None
        try:
            with open(os.path.join(root, "secrets", f"{env}.secrets.json"), encoding="utf-8") as f:
                token = (json.load(f).get("api_token") or "").strip() or None
        except (OSError, ValueError, AttributeError):
            pass
        out[env] = ((cfg or {}).get("api_base", ""), token,
                    _PROJECT_REFRESH["rdc"].format(env=env, root=root))
    return out


def _read_prd2_project(root):
    """{org_dir: (api_base, token_or_None, how_to_fix)} for a prd2 project root.

    prd_config.yaml / credentials.yaml are YAML and the server is stdlib-only,
    so this reads just the two keys it needs, line by line.
    shortcut: only the org-level credentials.yaml, not per-subdirectory ones; extend if a project splits tokens per subdir.
    """
    import os

    out, current = {}, None
    with open(os.path.join(root, "prd_config.yaml"), encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^  ([^\s#][^:]*):\s*$", line)
            if m:
                current = m.group(1).strip().strip("'\"")
                out[current] = ""
            m = re.match(r"^    api_base:\s*['\"]?([^'\"\s#]+)", line)
            if m and current is not None:
                out[current] = m.group(1)
    result = {}
    for org_dir, api_base in out.items():
        token = None
        try:
            with open(os.path.join(root, org_dir, "credentials.yaml"), encoding="utf-8") as f:
                for line in f:
                    m = re.match(r"^token:\s*['\"]?([^'\"\s#]+)", line)
                    if m:
                        token = m.group(1)
        except OSError:
            pass
        result[org_dir] = (api_base, token,
                           _PROJECT_REFRESH["prd2"].format(env=org_dir, root=root))
    return result


# What the user has to do to refresh a project token, keyed by project kind.
# Relayed verbatim through tool errors, so it must stand alone.
_PROJECT_REFRESH = {
    "rdc": "run `rdc auth {env}` (or `rdc auth {env} --browser` for SSO) in a terminal in {root}",
    "prd2": "put a fresh `token: <token>` line in {root}/{env}/credentials.yaml",
}

_PROJECT_READERS = (("rdc.toml", "rdc", _read_rdc_project),
                    ("prd_config.yaml", "prd2", _read_prd2_project))


def _project_credentials(env=None, start_dir=None):
    """(base_url, token, label) from the rdc/prd2 project around the cwd, or (None, None, reason).

    Both tools already keep a token next to the project — rdc in
    secrets/<env>.secrets.json, prd2 in <org-dir>/credentials.yaml — and name
    the env's api_base in rdc.toml / prd_config.yaml. So a folder set up for
    either holds everything a connection needs, and nobody has to paste a
    token into a chat client that refuses one. env=None picks the only env with
    a token; several is ambiguous and must be named (rossum_set_token's
    project_env). The URL goes through the same Rossum-host allow-list as the
    environment path.
    """
    import os

    # start_dir exists for clients that run one shared server per app (Cowork:
    # cwd "/", no project variable), where only the session knows its folder.
    root = os.path.abspath(start_dir or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if start_dir and not os.path.isdir(root):
        return (None, None, f"project_dir {start_dir!r} is not a folder on the machine running "
                "the MCP server — pass the local path of the connected project folder")
    while True:
        found = [(kind, read) for marker, kind, read in _PROJECT_READERS
                 if os.path.isfile(os.path.join(root, marker))]
        if found:
            break
        parent = os.path.dirname(root)
        if parent == root:
            return (None, None, "no rdc.toml or prd_config.yaml in the working folder or its parents")
        root = parent
    kind, read = found[0]
    try:
        envs = read(root)
    except (OSError, ValueError, ImportError) as e:
        return (None, None, f"cannot read the {kind} project config at {root} ({e})")

    with_token = sorted(name for name, (_, tok, _) in envs.items() if tok)
    if env is None:
        if len(with_token) != 1:
            return (None, None, f"{kind} project at {root} has a token for "
                    f"{', '.join(with_token) or 'no env'} — exactly one is needed to pick "
                    f"automatically, or name it with rossum_set_token(project_env=...)")
        env = with_token[0]
    if env not in envs:
        return (None, None, f"{kind} project at {root} has no env '{env}' "
                f"(known: {', '.join(sorted(envs)) or 'none'})")
    api_base, token, fix = envs[env]
    if not token:
        return (None, None, f"no token for {kind} env '{env}' — ask the user to {fix}, "
                "then call rossum_set_token with project_dir again")
    origin = _validate_base_url(api_base)
    if not origin or not (urlparse(origin).hostname or "").endswith(_ROSSUM_HOST_SUFFIXES):
        return (None, None, f"{kind} env '{env}' has no Rossum https api_base ({api_base!r})")
    global _project_refresh_hint
    _project_refresh_hint = fix
    return (origin, token, f"{kind} env '{env}'")


def _autoconnect_from_env():
    """Connect from the environment, at most once per process. True if connected.

    Called from _ensure_connection, so it costs nothing until a tool actually
    needs a connection. The one-shot flag is load-bearing twice over: a fan-out
    of parallel calls into an unconfigured server must not turn into one login
    probe per call, and a rejected token must not re-probe — a 10s timeout — on
    every later tool call for the rest of the session.

    Failures only log to stderr and fall through to _NOT_CONNECTED_MSG, which
    the auth-guard hook keys off; this must never swallow that message. Nothing
    here logs the token itself.
    """
    global _cached_base_url, _cached_token, _token_validated
    global _autoconnect_attempted, _connection_source
    if _autoconnect_attempted:
        return False
    _autoconnect_attempted = True

    token_var, token = _first_env(_ENV_TOKEN_VARS)
    url_var, base_url = _env_base_url()
    if not token and not url_var:
        # Nothing in the environment: fall back to the rdc/prd2 project's own token.
        base_url, token, token_var = _project_credentials()
        if not token:
            _log(f"Rossum autoconnect skipped: {token_var}.")
            return False
    if not token or not base_url:
        if token and not url_var:
            # Half-configured is a typo, not a decision — name the missing half.
            _log("Rossum autoconnect skipped: no base URL in the environment "
                 f"(set one of {', '.join(_ENV_URL_VARS)}).")
        elif url_var and not token:
            _log("Rossum autoconnect skipped: no token in the environment "
                 f"(set one of {', '.join(_ENV_TOKEN_VARS)}).")
        return False

    ok, detail = _probe_token(base_url, token)
    if not ok:
        _log(f"Rossum autoconnect failed: {token_var} rejected by {base_url} ({detail}).")
        return False

    _cached_base_url = base_url
    _cached_token = token
    _token_validated = True
    _connection_source = "env"
    _log(f"Rossum autoconnect: connected to {base_url} via {token_var}.")
    return True


def _ensure_connection(request_id):
    """Guard: return cached (base_url, token) or send an error directing to rossum_set_token."""
    if _token_validated and _cached_base_url and _cached_token:
        return (_cached_base_url, _cached_token)
    if _autoconnect_from_env():
        return (_cached_base_url, _cached_token)

    tool_result(request_id, _NOT_CONNECTED_MSG, is_error=True)
    return (None, None)


def _read_http_error_body(e):
    """Read an HTTPError body without letting the read itself raise.

    An exception raised inside an `except HTTPError` clause is NOT caught by a
    sibling `except Exception` — a non-UTF-8 error body (corporate proxy / SSO
    gateway serving Latin-1 HTML) would escape to the dispatch loop as -32603,
    skipping the 401 invalidation and rossum_set_token guidance entirely."""
    try:
        return e.read().decode("utf-8", errors="replace") if e.fp else str(e)
    except Exception:
        return str(e)


# --- HTTP helpers ---


def _http_request(request_id, url, *, method="GET", body=None, parse_json=True):
    """Make an authenticated HTTP request. Returns parsed JSON or None (error sent).

    When *parse_json* is False, returns the HTTP status code (int) instead of
    parsed JSON — useful for DELETE (204 No Content) and other empty responses.
    Callers must call _ensure_connection first for correct URL construction.
    """
    token = _cached_token
    if not token:
        tool_result(request_id, _NOT_CONNECTED_MSG, is_error=True)
        return None

    headers = _auth_headers()
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=130, context=_ssl_context) as resp:
            if not parse_json:
                return resp.status
            data = resp.read()
            return json.loads(data.decode("utf-8")) if data else {}
    except urllib.error.HTTPError as e:
        _emit_http_error(request_id, e.code, _read_http_error_body(e))
        return None
    except Exception as e:
        tool_result(request_id, f"Error: {e}", is_error=True)
        return None


def _http_request_silent(url, *, method="GET"):
    """Like _http_request but never sends a tool_result on failure. Returns the HTTP
    status code (int) on any HTTP-level outcome, or None on network/SSL error.
    Used for finally-cancel and other best-effort cleanup paths."""
    token = _cached_token
    if not token:
        return None
    req = urllib.request.Request(
        url, data=None, headers=_auth_headers(), method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ssl_context) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None


def _http_request_status(url, *, method="GET", body=None, timeout=130):
    """Make an authenticated request and return (status_code, parsed_body).

    Never sends a tool_result and never raises: HTTP errors return their real
    status code with the (JSON-parsed when possible) error body; network/SSL
    failures return (None, error_message). Used by tools that must degrade
    gracefully instead of erroring, e.g. rossum_get_automation_projections.
    """
    token = _cached_token
    if not token:
        return None, _NOT_CONNECTED_MSG
    headers = _auth_headers()
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context) as resp:
            raw = resp.read()
            # 204 No Content (e.g. DELETE) has no body — that's a success, not a parse error.
            return resp.status, (json.loads(raw.decode("utf-8")) if raw else None)
    except urllib.error.HTTPError as e:
        error_body = _read_http_error_body(e)
        try:
            error_body = json.loads(error_body)
        except (json.JSONDecodeError, ValueError):
            pass
        return e.code, error_body
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def _emit_http_error(request_id, status, body):
    """Send the standard error tool_result for a (status, body) pair from
    _http_request_status. Mirrors _http_request's ladder so status-aware handlers
    that intercept specific codes (e.g. the engine-field 409 guard) can delegate
    every other outcome here instead of re-implementing it: a transport failure
    (status None) is labeled 'Error:' and flagged as possibly-not-delivered — NOT
    'HTTP None:' as if the server had answered; 401 invalidates the cached
    connection and keeps the API's error detail; anything else is 'HTTP {status}'.
    """
    detail = body if isinstance(body, str) else json.dumps(body)
    if status is None:
        tool_result(
            request_id,
            f"Error: {detail} (transport failure — the request may or may not "
            f"have reached the server; re-check the resource state before retrying).",
            is_error=True,
        )
        return
    if status == 401:
        _invalidate_connection()
        tool_result(
            request_id,
            f"Authentication failed (HTTP 401): the token is invalid, expired, or revoked. "
            f"Call rossum_set_token to re-authenticate.\n{detail}",
            is_error=True,
        )
        return
    tool_result(request_id, f"HTTP {status}: {detail}", is_error=True)


def _delete_returning_status(request_id, url):
    """DELETE returning (status_code, parsed_body) without emitting a tool_result.

    For handlers that turn specific 4xx responses into remediation guidance instead
    of a generic error (e.g. the engine-field 409 referenced-by-schema guard).
    request_id is unused (nothing is emitted) but kept for helper-signature parity —
    the coverage scanner resolves URL-builder helpers as helper(request_id, url).
    """
    del request_id
    return _http_request_status(url, method="DELETE")


def _http_request_raw(request_id, url, *, method="POST", raw_body=b"", content_type=None):
    """POST raw bytes (e.g. multipart upload). Returns parsed JSON or None (error sent)."""
    token = _cached_token
    if not token:
        tool_result(request_id, _NOT_CONNECTED_MSG, is_error=True)
        return None
    headers = _auth_headers({"Content-Type": content_type} if content_type else None)
    req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=130, context=_ssl_context) as resp:
            data = resp.read()
            if not data:
                return {}
            return json.loads(data.decode("utf-8"))
    except urllib.error.HTTPError as e:
        _emit_http_error(request_id, e.code, _read_http_error_body(e))
        return None
    except Exception as e:
        tool_result(request_id, f"Error: {e}", is_error=True)
        return None


def _http_get_bytes(request_id, url):
    """GET that returns raw bytes (for downloading PDFs etc). None on error (already sent)."""
    token = _cached_token
    if not token:
        tool_result(request_id, _NOT_CONNECTED_MSG, is_error=True)
        return None
    req = urllib.request.Request(url, headers=_auth_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=130, context=_ssl_context) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        _emit_http_error(request_id, e.code, _read_http_error_body(e))
        return None
    except Exception as e:
        tool_result(request_id, f"Error: {e}", is_error=True)
        return None


def _http_get_typed(request_id, url):
    """GET that distinguishes JSON from non-JSON. Returns (content_type, parsed_json).

    JSON response -> ("application/json", <parsed dict/list>). Non-JSON (PDF, zip,
    csv, ...) -> (content_type, None), body not read. On error: sends a tool_result
    and returns (None, None). urllib follows 3xx automatically, so a tasks/{id} 303
    resolves to its result object."""
    if not _cached_token:
        tool_result(request_id, _NOT_CONNECTED_MSG, is_error=True)
        return (None, None)
    req = urllib.request.Request(url, headers=_auth_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=130, context=_ssl_context) as resp:
            ctype = resp.headers.get_content_type()
            if ctype == "application/json":
                return (ctype, json.loads(resp.read().decode("utf-8")))
            return (ctype, None)
    except urllib.error.HTTPError as e:
        _emit_http_error(request_id, e.code, _read_http_error_body(e))
        return (None, None)
    except Exception as e:
        tool_result(request_id, f"Error: {e}", is_error=True)
        return (None, None)


def _poll_until(fetch, done, *, timeout=180, interval=3):
    """Poll a single resource until ready. Calls fetch() repeatedly until done(result)
    is truthy or *timeout* seconds elapse, sleeping *interval* between attempts.
    Always fetches at least once, even with timeout<=0 — a caller passing a degenerate
    timeout gets one real observation instead of a report about a check never made.

    Returns the last fetched result. Returns None as soon as fetch() returns None (an
    error it already surfaced). On timeout, returns the last (non-None) result with
    done() still false, so the caller distinguishes ready (done True) from timed-out
    (done False) from errored (None). Owning the deadline here keeps each poll phase on
    its own budget — callers can't accidentally share one deadline across phases."""
    deadline = time.time() + timeout
    while True:
        result = fetch()
        if result is None:
            return None
        if done(result):
            return result
        if time.time() >= deadline:
            return result
        time.sleep(interval)


_EXT_CONTENT_TYPE = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


def _content_type_for(filename):
    """Best-effort MIME from a filename extension; stdlib-only (no mimetypes import)."""
    dot = filename.rfind(".")
    if dot != -1:
        ext = filename[dot:].lower()
        if ext in _EXT_CONTENT_TYPE:
            return _EXT_CONTENT_TYPE[ext]
    return "application/octet-stream"


def _multipart_body(file_field, filename, file_bytes, file_content_type, text_fields):
    """Build a multipart/form-data body for one file part plus text fields.

    text_fields is an iterable of (name, value) pairs; pairs whose value is None are
    skipped. Uses CRLF line endings (required by /emails/import). Returns
    (boundary, body_bytes).
    """
    boundary = f"----mcp-{int(time.time())}"
    parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {file_content_type}\r\n\r\n"
        ).encode()
        + file_bytes
        + b"\r\n"
    ]
    for name, value in text_fields:
        if value is None:
            continue
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode()
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(parts)


def _upload_to_queue(request_id, base_url, queue_id, file_bytes, filename,
                     content_type=None, *, metadata=None, values=None,
                     reject_identical=None, poll_timeout=180):
    """Upload bytes to a queue via the modern POST /uploads (HTTP 202 -> task).

    Polls task -> upload object -> first annotation URL and returns it. metadata
    and values, when given, must already be JSON strings. Returns the annotation
    URL, or None when an error tool_result was already emitted.
    """
    if content_type is None:
        content_type = _content_type_for(filename)
    boundary, body = _multipart_body(
        "content", filename, file_bytes, content_type,
        [("metadata", metadata), ("values", values)],
    )

    query = f"queue={queue_id}"
    if reject_identical:
        query += "&reject_identical=true"
    resp = _http_request_raw(
        request_id, f"{base_url}/api/v1/uploads?{query}",
        method="POST", raw_body=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    if resp is None:
        return None
    task_url = resp.get("url") if isinstance(resp, dict) else None
    if not task_url:
        tool_result(request_id, f"Upload response missing task URL: {resp!r}", is_error=True)
        return None

    # Poll the task. ?no_redirect=true makes a succeeded task return 200 with the task
    # body (status/result), instead of a 303 redirect to its result that urllib would
    # auto-follow (losing the status). Documented, sturdier than reading the 303 body.
    task = _poll_until(
        lambda: _http_request(request_id, f"{task_url}?no_redirect=true"),
        lambda t: t.get("status") in ("succeeded", "failed"),
        timeout=poll_timeout,
    )
    if task is None:
        return None
    status = task.get("status")
    if status == "failed":
        tool_result(
            request_id,
            f"Upload task failed: {task.get('detail') or task.get('code') or task!r}",
            is_error=True,
        )
        return None
    if status != "succeeded":
        tool_result(request_id, "Upload task did not complete before timeout.", is_error=True)
        return None
    upload_url = (task.get("content") or {}).get("upload") or task.get("result_url")
    if not upload_url:
        tool_result(
            request_id,
            f"Upload task succeeded but exposed no upload URL: {task!r}",
            is_error=True,
        )
        return None

    # Separate budget: a slow task poll must not starve the wait for the annotation.
    upload_obj = _poll_until(
        lambda: _http_request(request_id, upload_url),
        lambda u: bool(u.get("annotations")),
        timeout=poll_timeout,
    )
    if upload_obj is None:
        return None
    annotations = upload_obj.get("annotations") or []
    if not annotations:
        tool_result(request_id, "Upload created no annotation before timeout.", is_error=True)
        return None
    return annotations[0]


def _build_raw_email(*, from_addr, to_addr, subject, body_text, body_html,
                     attachment_paths):
    """Assemble a raw RFC822/MIME message (bytes) from parts, stdlib-only.

    Used when the caller describes an email (subject/from/body/attachments) instead
    of supplying a ready .eml file. text + html become a multipart/alternative body so
    both email_body:text_plain and email_body:text_html selectors have content. The
    SMTP policy + explicit Date header satisfy /emails/import, which rejects messages
    with bare-LF line endings or no Date as HTTP 400 "Invalid e-mail format". Returns
    (raw_bytes, error_string) — error_string is non-None on a bad/oversized attachment.
    """
    import os
    from email.message import EmailMessage
    from email.policy import SMTP
    from email.utils import formatdate, make_msgid

    # Pre-check total attachment size before reading + base64-encoding (~1.34x inflation),
    # so an oversized payload is rejected without peaking in memory first.
    raw_total = 0
    for path in attachment_paths or []:
        if not os.path.isfile(path):
            return (None, f"Attachment not found: {path}")
        raw_total += os.path.getsize(path)
    if raw_total * 1.34 > 40 * 1024 * 1024:
        return (None, f"Attachments too large: ~{raw_total * 1.34 / 1024 / 1024:.1f} MB "
                      "encoded; limit is 40 MB.")

    msg = EmailMessage(policy=SMTP)
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject or ""
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="rossum-import.invalid")

    text = body_text if body_text is not None else ""
    msg.set_content(text)
    if body_html is not None:
        msg.add_alternative(body_html, subtype="html")

    for path in attachment_paths or []:
        with open(path, "rb") as fh:
            data = fh.read()
        ctype = _content_type_for(os.path.basename(path))
        maintype, _, subtype = ctype.partition("/")
        msg.add_attachment(
            data, maintype=maintype or "application",
            subtype=subtype or "octet-stream", filename=os.path.basename(path),
        )
    return (msg.as_bytes(), None)


def _import_email(request_id, base_url, recipient, raw_bytes, *, from_addr=None,
                  subject=None, metadata=None, values=None, poll_timeout=120):
    """Import a raw email via POST /emails/import (HTTP 202) and resolve the new email.

    Simulates an inbound email landing in `recipient`'s inbox: the async import creates
    an email object and runs the email.received pipeline (documents + annotations +
    hooks). The 202 returns a task URL, but that task (type `email_imported`) 404s on
    GET /tasks/{id} for a support-user token — a confirmed Rossum bug: the task is
    created in the support user's default org, not the target org, so it's invisible
    when querying the target org (a normal org user reads it fine). Rather than depend
    on task visibility, we identify the created email by snapshotting the inbox's recent
    incoming emails, POSTing, then polling the emails list for the one that appeared —
    which works regardless of token type.

    metadata/values, when given, must already be JSON strings. from_addr/subject (when
    known) narrow the search and disambiguate concurrent arrivals — from_addr is matched
    server-side on the parsed bare address (Rossum stores `a@b` even if the header was
    `Name <a@b>`); subject is matched client-side among fresh candidates. Returns the
    created email's URL, or None when an error tool_result was already emitted.
    """
    from email.utils import parseaddr

    from_email = parseaddr(from_addr)[1] if from_addr else None

    def _list_recent():
        # Tight filter (recipient + parsed sender) + a generous page so the imported
        # email can't be pushed off the first page during the poll window.
        params = {"to": recipient, "type": "incoming",
                  "ordering": "-created_at", "page_size": "100"}
        if from_email:
            params["from__email"] = from_email
        return _http_request(request_id, f"{base_url}/api/v1/emails?{urlencode(params)}")

    before = _list_recent()
    if before is None:
        return None
    before_ids = {e["id"] for e in before.get("results", [])}

    boundary, body = _multipart_body(
        "raw_message", "message.eml", raw_bytes, "message/rfc822",
        [("recipient", recipient), ("metadata", metadata), ("values", values)],
    )
    resp = _http_request_raw(
        request_id, f"{base_url}/api/v1/emails/import",
        method="POST", raw_body=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    if resp is None:
        return None
    task_url = resp.get("url") if isinstance(resp, dict) else None

    # Poll the emails list for the new email (id not in the pre-POST snapshot). Reuses
    # _poll_until: it returns the last list on timeout (done() still false) and None on
    # a fetch error already surfaced.
    def _fresh(data):
        return [e for e in data.get("results", []) if e["id"] not in before_ids]

    data = _poll_until(_list_recent, lambda d: bool(_fresh(d)), timeout=poll_timeout)
    if data is None:
        return None
    fresh = _fresh(data)
    if not fresh:
        tool_result(
            request_id,
            f"Import was accepted (task {task_url}) but no matching email surfaced for "
            f"{recipient} within {poll_timeout}s. Check rossum_list_emails.",
            is_error=True,
        )
        return None
    # Prefer an exact subject match among fresh candidates; else newest (fresh[0]).
    chosen = fresh[0]
    if subject is not None:
        chosen = next((e for e in fresh if (e.get("subject") or "") == subject), fresh[0])
    return f"{base_url}/api/v1/emails/{chosen['id']}"


def _data_storage_call(request_id, path, body):
    """POST to a Data Storage API endpoint."""
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    url = f"{base_url}/svc/data-storage/api{path}"
    result = _http_request(request_id, url, method="POST", body=body)
    if result is not None:
        tool_result(request_id, json.dumps(result, indent=2))


def _mdh_call(request_id, path, *, method="GET", body=None):
    """Call a Master Data Hub API endpoint.

    Search indexes live in the MDH datasets registry, not in Data Storage. The old
    ``/svc/data-storage/api/v1/search_indexes/*`` endpoints are URL-rewritten to MDH
    for legacy callers, but that compat layer is deprecated -- new code targets the
    dataset subresource directly. Unlike Data Storage, MDH uses real HTTP verbs, so
    this helper takes a method.

    Writes return ``202 Accepted``: the declaration reaches the registry synchronously,
    then a reconcile applies it to the engine. Poll the subresource's ``status`` /
    ``queryable`` fields to see it land -- there is no job id to poll.
    """
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    url = f"{base_url}/svc/master-data-hub/api{path}"
    result = _http_request(request_id, url, method=method, body=body)
    if result is not None:
        tool_result(request_id, json.dumps(result, indent=2))


def _rossum_get(request_id, path, *, format_result=None):
    """GET a single Rossum API resource and return it as JSON.

    `format_result` lets a caller render the response itself (e.g. write it to a file
    and return an envelope) instead of emitting the bare object.
    """
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    result = _http_request(request_id, f"{base_url}{path}")
    if result is None:
        return
    if format_result is not None:
        format_result(result)
    else:
        tool_result(request_id, json.dumps(result, indent=2))


def _rossum_post(request_id, path, body, *, format_result=None):
    """POST to a Rossum API endpoint and return the result as JSON.

    `format_result` lets a caller render the response itself (e.g. to append an
    integrity readback) instead of emitting the bare object.
    """
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    result = _http_request(request_id, f"{base_url}{path}", method="POST", body=body)
    if result is None:
        return
    if format_result is not None:
        format_result(result)
    else:
        tool_result(request_id, json.dumps(result, indent=2))


def _rossum_delete(request_id, path):
    """DELETE a Rossum API resource. Expects 204 No Content."""
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    status = _http_request(request_id, f"{base_url}{path}", method="DELETE", parse_json=False)
    if status is not None:
        tool_result(request_id, f"Deleted successfully (HTTP {status}).")


def _rossum_patch(request_id, path, body, *, format_result=None):
    """PATCH a Rossum API resource and return the result as JSON.

    An empty body is rejected before the round-trip: PATCH {} returns the
    unchanged resource, which reads as a successful update to the caller.
    `format_result` lets a caller render the response itself (e.g. to append an
    integrity readback) instead of emitting the bare object.
    """
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    if not body:
        tool_result(
            request_id,
            "Nothing to update: no fields to change were provided.",
            is_error=True,
        )
        return
    result = _http_request(request_id, f"{base_url}{path}", method="PATCH", body=body)
    if result is None:
        return
    if format_result is not None:
        format_result(result)
    else:
        tool_result(request_id, json.dumps(result, indent=2))


def _url_to_id(value):
    """Extract the trailing integer ID from a Rossum API URL.

    'https://elis.rossum.ai/api/v1/hooks/12345' → 12345
    Returns the original value unchanged if it is not a parseable URL.
    """
    if not isinstance(value, str) or "/" not in value:
        return value
    try:
        return int(value.rsplit("/", 1)[-1])
    except (ValueError, IndexError):
        return value


def _resource_url(base, resource, resource_id):
    """Build an absolute Rossum API URL for a resource instance.

    The forward counterpart to _url_to_id:
    ('https://elis.rossum.ai', 'queues', 7) → 'https://elis.rossum.ai/api/v1/queues/7'
    """
    return f"{base}/api/v1/{resource}/{resource_id}"


def _resource_urls(base, resource, ids):
    """Build a list of absolute Rossum API URLs for several resource instances."""
    return [_resource_url(base, resource, rid) for rid in ids]


def _compact_item(item, url_fields):
    """Convert URL reference fields to bare integer IDs in *item* (in-place).

    *url_fields* is a set of field names whose values are either a single API URL
    string or a list of API URL strings.
    """
    for key in url_fields:
        val = item.get(key)
        if val is None:
            continue
        if isinstance(val, list):
            item[key] = [_url_to_id(v) for v in val]
        else:
            item[key] = _url_to_id(val)
    return item


# Fields whose values are Rossum API URLs (single or list) and should be
# compacted to bare integer IDs in list responses to save tokens.
_URL_REF_FIELDS = frozenset({
    "queue", "workspace", "schema", "hooks", "queues", "run_after",
    "token_owner", "organization", "document", "modifier", "inbox",
    "parent", "children", "email_thread", "root_email", "documents",
    "annotations", "engine", "dedicated_engine", "generic_engine",
})


def _paginate(request_id, url, *, max_results=None, pick_fields=None, initial_page=None):
    """Auto-paginate a Rossum list endpoint. Returns (results, api_total) or None on error.

    `initial_page` (an already-parsed first page) is used in place of fetching page 1,
    so callers that already read page 1 don't pay for a second round-trip."""
    all_results = []
    api_total = None
    page = initial_page
    while url:
        if page is None:
            page = _http_request(request_id, url)
            if page is None:
                return None
        if api_total is None:
            api_total = page.get("pagination", {}).get("total")
        for item in page.get("results", []):
            if max_results and len(all_results) >= max_results:
                break
            row = {k: item[k] for k in pick_fields if k in item} if pick_fields else dict(item)
            _compact_item(row, _URL_REF_FIELDS)
            all_results.append(row)
        if max_results and len(all_results) >= max_results:
            break
        next_url = page.get("pagination", {}).get("next")
        if not next_url:
            break
        if _validate_base_url(next_url) != _validate_base_url(url):
            break
        url = next_url
        page = None
    return (all_results, api_total)


_SEARCH_FIELD_SUFFIXES = ("string", "number", "date")

# Unambiguous synonyms for the three typed suffixes, used ONLY to echo back the
# type the caller already expressed. Anything outside this map gets all three
# options rather than a guess — see the comment in _search_clause_error.
_SEARCH_SUFFIX_SYNONYMS = {
    "str": "string", "text": "string", "enum": "string",
    "int": "number", "integer": "number", "float": "number",
    "double": "number", "decimal": "number", "num": "number",
    "datetime": "date", "timestamp": "date", "day": "date",
}


def _search_clause_error(query):
    """Return a human-readable error for a malformed "field.*" clause, else None.

    Content clauses in POST /annotations/search are keyed
    "field.<schema_id>.<string|number|date>" and the type suffix is mandatory.
    Drop it and the API answers with a 400 whose message
    ("At least one definition of a field required", indexed by $and position)
    describes neither the offending key nor the missing suffix, so the caller
    re-guesses the whole query shape instead of adding six characters. Catch it
    here for the same reason _closest_property catches a misnamed argument: the
    fix is mechanical and the upstream error does not point at it.
    """
    bad = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key in ("$and", "$or", "$nor", "$not"):
                walk(value)
            elif key.startswith("field."):
                parts = key.split(".")
                if len(parts) != 3 or parts[2] not in _SEARCH_FIELD_SUFFIXES:
                    bad.append(key)

    walk(query)
    if not bad:
        return None
    lines = []
    for key in bad:
        parts = key.split(".")
        schema_id = parts[1] if len(parts) > 1 else ""
        written = parts[2].lower() if len(parts) > 2 else ""
        # Never suggest a type the caller did not imply. Defaulting to .string
        # would be actively harmful: "field.amount.string" is a VALID key, so
        # the API answers 200 and compares a numeric field against its string
        # projection — trading a loud 400 for silently wrong rows. Map only the
        # unambiguous synonyms; otherwise list all three and let the caller pick.
        implied = _SEARCH_SUFFIX_SYNONYMS.get(written)
        if not schema_id:
            hint = ""
        elif implied:
            hint = f" — did you mean \"field.{schema_id}.{implied}\"?"
        else:
            options = ", ".join(f"\"field.{schema_id}.{s}\"" for s in _SEARCH_FIELD_SUFFIXES)
            hint = f" — use one of {options}"
        lines.append(f"  {key!r}{hint}")
    return (
        "Invalid content clause key(s) in `query`. Content clauses must be keyed "
        "\"field.<schema_id>.<string|number|date>\" — the type suffix is required:\n"
        + "\n".join(lines)
    )


def _build_search_query(*, base, query, query_string, queue, queues):
    """Build the POST /annotations/search request body from tool arguments.

    `query` is a MongoDB-subset object (passed verbatim, wrapped into a $and list
    if it isn't already). `query_string` is a plain string wrapped into the API's
    {"string": ...} shape. `queue` (int) / `queues` (list[int]) are a convenience
    that injects a {"queue": {"$in": [<urls>]}} clause as the FIRST $and term.
    Returns {} when no criteria are supplied (the API treats that as match-all).
    """
    body = {}
    and_clauses = []
    scope_ids = []
    if queue is not None:
        scope_ids.append(queue)
    if queues:
        scope_ids.extend(queues)
    if scope_ids:
        and_clauses.append({"queue": {"$in": _resource_urls(base, "queues", scope_ids)}})
    if query:
        if isinstance(query, dict) and "$and" in query:
            and_clauses.extend(query["$and"])
        else:
            and_clauses.append(query)
    if and_clauses:
        body["query"] = {"$and": and_clauses}
    if query_string:
        body["query_string"] = {"string": query_string}
    return body


def _paginate_search(request_id, url, body, *, max_results):
    """Paginate POST /annotations/search. Returns (results, api_total) or None on error.

    The search endpoint is a POST whose response pagination.next is a full URL
    carrying an opaque signed cursor. We follow it by RE-POSTing the same body
    (the query is idempotent; the cursor in the URL advances the window). Results
    are projected to _ANNOTATION_FIELDS and url-ref-compacted like the GET list
    tools. Caps at max_results; tolerates the eventual-consistency window by
    simply returning whatever the cursor walk yields.
    """
    all_results = []
    api_total = None
    while url:
        page = _http_request(request_id, url, method="POST", body=body)
        if page is None:
            return None
        if api_total is None:
            api_total = page.get("pagination", {}).get("total")
        for item in page.get("results", []):
            if max_results and len(all_results) >= max_results:
                break
            row = {k: item[k] for k in _ANNOTATION_FIELDS if k in item}
            _compact_item(row, _URL_REF_FIELDS)
            all_results.append(row)
        if max_results and len(all_results) >= max_results:
            break
        next_url = page.get("pagination", {}).get("next")
        if not next_url:
            break
        if _validate_base_url(next_url) != _validate_base_url(url):
            break
        url = next_url
    return (all_results, api_total)


def _rossum_list(request_id, endpoint, params, *, pick_fields=None, max_results=None,
                 post_process=None):
    """Paginate a Rossum API list endpoint and return collected results.
    *post_process(results, payload, base_url)* may enrich rows or add payload keys
    before the result is emitted."""
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    result = _paginate(
        request_id, f"{base_url}{endpoint}?{urlencode(params)}",
        max_results=max_results, pick_fields=pick_fields,
    )
    if result is not None:
        results, _ = result
        payload = {"total": len(results), "results": results}
        if post_process:
            post_process(results, payload, base_url)
        tool_result(request_id, json.dumps(payload, indent=2))


# --- Tool registration ---


TOOLS = {}
HANDLERS = {}


# Tool annotations describe the effect on the Rossum ORGANISATION — the upstream
# objects — and nothing else. They drive the host's permission prompt, so the
# question they answer is "can calling this change the customer's configuration or
# data?", NOT "does this touch the local disk".
#
#   _READ_ONLY    nothing upstream changes. A POST qualifies when it is a pure
#                 dry-run, preview or search (rossum_validate_schema,
#                 rossum_render_email_template, rossum_search_annotations).
#                 Writing a LOCAL file also qualifies, and always has:
#                 rossum_get_annotation and rossum_get_automation_insights /
#                 _projections write .rossum-cache/ dumps, and rossum_get_schema's
#                 out_file_path writes a caller-named file — all _READ_ONLY.
#   _WRITE        creates or modifies an upstream object.
#   _DESTRUCTIVE  deletes an upstream object, or changes it irreversibly.
#
# So do NOT re-annotate a tool because it writes locally: that is not what these
# track, several shipped tools already rely on the distinction, and demoting a
# read tool to _WRITE makes every ordinary fetch prompt for write permission.
# (MCP spells readOnlyHint as "does not modify its environment"; this server has
# always read "environment" as the Rossum org. Local files are the caller's own
# machine, and are only ever written to a path the caller explicitly asked for.)
_READ_ONLY = {"readOnlyHint": True}
_WRITE = {"readOnlyHint": False, "destructiveHint": False}
_DESTRUCTIVE = {"readOnlyHint": False, "destructiveHint": True}


def _tool(name, description, schema, annotations=None):
    """Decorator: register a tool definition and its handler together."""
    def decorator(handler):
        tool_def = {"name": name, "description": description, "inputSchema": schema}
        if annotations:
            tool_def["annotations"] = annotations
        TOOLS[name] = tool_def
        HANDLERS[name] = handler
        return handler
    return decorator


def _closest_property(key, properties):
    """Best-guess declared parameter for an unknown key: exact match after
    case/underscore normalization (base_url -> baseUrl, collection_name ->
    collectionName), else a difflib close match for typos (veiw -> view)."""
    normalized = {p.replace("_", "").lower(): p for p in properties}
    hit = normalized.get(key.replace("_", "").lower())
    if hit:
        return hit
    close = difflib.get_close_matches(key, list(properties), n=1, cutoff=0.6)
    return close[0] if close else None


def _validate_tool_arguments(name, arguments):
    """Return a human-readable error for invalid arguments, else None.

    Guards the tools/call dispatch two ways: (a) a missing/misnamed REQUIRED
    argument (e.g. 'id' instead of 'annotation_id') surfaces as a clear
    validation message instead of a handler KeyError bubbling up as JSON-RPC
    -32603 'Internal error'; (b) unknown keys are rejected unconditionally —
    every tool schema declares additionalProperties:false, and without
    enforcement a misnamed OPTIONAL argument is silently dropped and the tool
    'succeeds' with different semantics than the caller asked for (e.g.
    queue_id instead of queue on rossum_list_hooks returning org-wide hooks).
    An explicit null counts as missing — no handler treats null as a usable
    required value."""
    schema = TOOLS.get(name, {}).get("inputSchema") or {}
    properties = schema.get("properties") or {}
    missing = [k for k in schema.get("required") or () if arguments.get(k) is None]
    unknown = [k for k in arguments if k not in properties]
    if not missing and not unknown:
        return None
    parts = []
    if missing:
        plural = "s" if len(missing) > 1 else ""
        parts.append(f"Missing required parameter{plural} for {name}: "
                     f"{', '.join(missing)}.")
    if unknown:
        plural = "s" if len(unknown) > 1 else ""
        hints = []
        for k in unknown:
            suggestion = _closest_property(k, properties)
            hints.append(repr(k) + (f" (did you mean {suggestion!r}?)"
                                    if suggestion else ""))
        parts.append(f"Unexpected parameter{plural} for {name}: {', '.join(hints)}. "
                     f"Valid parameters: {', '.join(sorted(properties))}.")
    return " ".join(parts)


# --- Field filters for list endpoints ---


_USER_FIELDS = ("id", "email", "first_name", "last_name", "is_active")
_HOOK_LOG_FIELDS = (
    "hook_id", "hook_type", "uuid", "annotation_id", "queue_id", "event", "action",
    "status", "log_level", "message", "timestamp", "start", "end",
)
# A job hook's log row carries only its status; the detail lives in the run log at
# /hooks/runs/<uuid>/logs, where <uuid> is the row's own uuid.
_RUN_LOG_FIELDS = ("timestamp", "log_level", "details")
_RUN_LOG_PAGE_SIZE = 100
_RUN_LOG_HEAD, _RUN_LOG_TAIL = 10, 40
_RUN_LOG_MAX_ROWS = 10
_RUN_LOG_TIMEOUT_S = 15  # best-effort extras: never hold the stdio server for long
_ANNOTATION_FIELDS = ("id", "queue", "status", "document", "modifier", "modified_at", "confirmed_at", "exported_at")
_QUEUE_FIELDS = ("id", "name", "workspace", "schema", "hooks", "status", "engine", "dedicated_engine", "generic_engine")
_HOOK_FIELDS = ("id", "name", "type", "events", "queues", "active", "run_after", "token_owner")
_RULE_FIELDS = ("id", "name", "enabled", "queues")
_RULE_EXEC_LOG_FIELDS = (
    "rule_id", "rule_name", "queue_id", "annotation_id", "trigger_event",
    "execution_result", "execution_error", "created_at", "request_id",
)

_CONFIG_CHANGELOG_FIELDS = (
    "version_id", "object_type", "object_id", "name", "version_event",
    "changed_fields", "version_created_at", "modifier_id", "description",
)
_SCHEMA_FIELDS = ("id", "name", "queues")
_WORKSPACE_FIELDS = ("id", "name", "organization", "queues", "autopilot")
_CONNECTOR_FIELDS = ("id", "name", "queues", "service_url", "authorization_type", "asynchronous")
_EMAIL_FIELDS = (
    "id", "queue", "inbox", "subject", "from", "to", "cc", "bcc",
    "type", "created_at", "documents", "annotations", "parent", "children",
    "email_thread", "annotation_counts", "labels", "metadata",
)
_EMAIL_THREAD_FIELDS = (
    "id", "queue", "root_email", "subject", "from", "has_replies",
    "has_new_replies", "created_at", "last_email_created_at",
    "annotation_counts", "labels",
)


# --- Compact annotation view ---

# Most-specific source wins; reflects how Rossum populates `validation_sources`.
_SOURCE_PRIORITY = (
    "human", "formula", "connector", "rules",
    "data_matching", "score", "NA",
)


def _id_from_url(url):
    """Extract the trailing integer from a Rossum API URL, or return None."""
    if not url or not isinstance(url, str):
        return None
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _best_source(validation_sources):
    """Reduce a validation_sources list to the most-specific entry."""
    if not validation_sources:
        return None
    sources = set(validation_sources)
    for candidate in _SOURCE_PRIORITY:
        if candidate in sources:
            return candidate
    return validation_sources[0]


def _compact_datapoint(node, *, include_ocr=True, verbose=False):
    """Project a single datapoint node to its useful subset.

    Default keys: value, ocr (if distinct), normalized, src, score (when score-sourced).
    Verbose also adds: page, position, options.
    """
    content = node.get("content") or {}
    value = content.get("value")
    ocr = content.get("ocr_text")
    normalized = content.get("normalized_value")
    source = _best_source(node.get("validation_sources"))

    projected = {"value": value}
    if include_ocr and ocr and ocr != value:
        projected["ocr"] = ocr
    if normalized not in (None, "", value):
        projected["normalized"] = normalized
    if source:
        projected["src"] = source
    if source == "score":
        score = content.get("rir_confidence")
        if score is not None:
            projected["score"] = score
    if verbose:
        page = content.get("page")
        if page is not None:
            projected["page"] = page
        position = content.get("position")
        if position:
            projected["position"] = position
        options = node.get("options")
        if options:
            projected["options"] = [
                o.get("value") if isinstance(o, dict) else o for o in options
            ]
    return projected


def _walk_compact_content(content_tree, *, fields=None, include_ocr=True, verbose=False,
                          include_ids=False):
    """Walk a Rossum content tree and return ({field schema_id -> value}, {table schema_id -> rows}).

    With a *fields* filter, a table is only emitted when it matched something:
    either the multivalue's own schema_id is in the filter (whole table, all
    cells) or at least one cell schema_id matched — otherwise a header-only
    filter would still emit one empty {} per row (500-row tables re-bloat the
    compact response they exist to shrink).

    *include_ids* adds each datapoint's id (and each row's tuple id as
    "_row_id") so callers can build follow-up content operations — off by
    default to keep rossum_get_annotation's shape unchanged.
    """
    fields_filter = set(fields) if fields else None
    flat_fields = {}
    tables = {}

    def project(node):
        projected = _compact_datapoint(node, include_ocr=include_ocr, verbose=verbose)
        if include_ids:
            projected["id"] = node.get("id")
        return projected

    def visit(node):
        category = node.get("category")
        if category == "section":
            for child in node.get("children") or ():
                visit(child)
        elif category == "datapoint":
            schema_id = node.get("schema_id")
            if not schema_id:
                return
            if fields_filter is not None and schema_id not in fields_filter:
                return
            flat_fields[schema_id] = project(node)
        elif category == "multivalue":
            schema_id = node.get("schema_id")
            if not schema_id:
                return
            # Whole table requested by its own schema_id -> no per-cell filter.
            cell_filter = None if (
                fields_filter is not None and schema_id in fields_filter
            ) else fields_filter
            rows = []
            matched_any = cell_filter is None
            for tuple_node in node.get("children") or ():
                if tuple_node.get("category") != "tuple":
                    continue
                row = {}
                if include_ids:
                    row["_row_id"] = tuple_node.get("id")
                for cell in tuple_node.get("children") or ():
                    if cell.get("category") != "datapoint":
                        continue
                    cell_schema = cell.get("schema_id")
                    if not cell_schema:
                        continue
                    if cell_filter is not None and cell_schema not in cell_filter:
                        continue
                    row[cell_schema] = project(cell)
                    matched_any = True
                rows.append(row)
            if fields_filter is not None and not matched_any:
                return
            tables[schema_id] = {"count": len(rows), "rows": rows}

    for top in content_tree or ():
        visit(top)
    return flat_fields, tables


def _compact_blocker(blocker_payload):
    """Project an automation_blocker resource into its useful items."""
    if not blocker_payload or not isinstance(blocker_payload, dict):
        return None
    items = []
    for item in blocker_payload.get("content") or ():
        if not isinstance(item, dict):
            continue
        items.append({
            "type": item.get("type"),
            "level": item.get("level"),
            "schema_id": item.get("schema_id"),
            "content": item.get("content"),
            "details": item.get("details"),
        })
    if not items:
        return None
    return {"id": blocker_payload.get("id"), "items": items}


def _compact_hook_log(entry):
    """Project a hook log entry into its useful subset."""
    timing = entry.get("timing") or {}
    start = entry.get("start") or timing.get("start")
    end = entry.get("end") or timing.get("end")
    took_ms = None
    if start and end:
        try:
            # Both are ISO 8601 timestamps; subtract for milliseconds.
            from datetime import datetime
            t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(end.replace("Z", "+00:00"))
            took_ms = int((t1 - t0).total_seconds() * 1000)
        except (ValueError, TypeError):
            pass
    return {
        "hook_id": entry.get("hook_id"),
        "event": entry.get("event"),
        "action": entry.get("action"),
        "status": entry.get("status"),
        "log_level": entry.get("log_level"),
        "timestamp": entry.get("timestamp"),
        "took_ms": took_ms,
        "message": entry.get("message"),
    }


def _cache_full_payload(annotation_id, payload):
    """Write the raw merged payload to .rossum-cache/annotations/<aid>.json (CWD-relative).

    Returns the path string (relative if it lives under CWD, absolute otherwise),
    or None on failure. The cache is best-effort — failures must not break the response.
    """
    try:
        import os
        cache_dir = os.path.join(os.getcwd(), ".rossum-cache", "annotations")
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, f"{annotation_id}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        try:
            return os.path.relpath(path, os.getcwd())
        except ValueError:
            return path
    except OSError:
        return None


def _build_annotation_compact_response(
    annotation, content_tree, blocker_payload, hook_log_entries,
    *, view="compact", fields=None,
):
    """Assemble the merged compact response for rossum_get_annotation."""
    include_ocr = True
    verbose = (view == "verbose")
    flat_fields, tables = _walk_compact_content(
        content_tree, fields=fields, include_ocr=include_ocr, verbose=verbose,
    )
    compact = {
        "annotation_id": annotation.get("id"),
        "status": annotation.get("status"),
        "queue_id": _id_from_url(annotation.get("queue")),
        "document_id": _id_from_url(annotation.get("document")),
        "modifier_id": _id_from_url(annotation.get("modifier")),
        "modified_at": annotation.get("modified_at"),
        "confirmed_at": annotation.get("confirmed_at"),
        "exported_at": annotation.get("exported_at"),
        "labels": annotation.get("labels") or [],
        "metadata": annotation.get("metadata") or {},
        "blocker": _compact_blocker(blocker_payload),
        "messages": annotation.get("messages") or [],
        "fields": flat_fields,
        "tables": tables,
        "recent_hooks": [_compact_hook_log(e) for e in (hook_log_entries or ())],
    }
    return compact


# --- Tools ---


@_tool(
    "rossum_set_token",
    "Set the Rossum API connection for this session. Supports three authentication methods:\n"
    "1. **API token** (admins): Pass or be prompted for a Bearer token.\n"
    "2. **Username + password** (implementation partners): Pass username and password to "
    "obtain a session token via Rossum's login API.\n"
    "3. **Connection string** (admins): Paste a curl snippet from the Rossum admin UI; "
    "the token and base URL are extracted automatically.\n\n"
    "Prefer calling without arguments — the user will be prompted interactively "
    "for credentials, keeping secrets out of the conversation. "
    "Only pass arguments if the user has already typed them in the chat.",
    {
        "type": "object",
        "properties": {
            "token": {
                "type": "string",
                "description": "Rossum API Bearer token. Use this OR username+password, not both.",
            },
            "username": {
                "type": "string",
                "description": "Rossum account email/username. Used with 'password' to obtain a token via login API.",
            },
            "password": {
                "type": "string",
                "description": "Rossum account password. Used with 'username' to obtain a token via login API.",
            },
            "baseUrl": {
                "type": "string",
                "description": (
                    "Base URL of the Rossum environment "
                    "(e.g. https://elis.rossum.ai). Omit to prompt interactively. "
                    "Also accepted as base_url."
                ),
            },
            "base_url": {
                "type": "string",
                "description": "Alias for baseUrl (snake_case).",
            },
            "connectionString": {
                "type": "string",
                "description": (
                    "A curl snippet containing 'Authorization: Bearer <token>' and an https URL "
                    "(as shown in the Rossum admin UI). When provided, token and baseUrl are "
                    "parsed from it and any explicit token/baseUrl arguments are ignored."
                ),
            },
            "project_dir": {
                "type": "string",
                "description": (
                    "Absolute local path of the rdc/prd2 project folder to read the token from "
                    "(e.g. the Mac path of the folder connected to a Cowork session, not a "
                    "sandbox path like /home/claude). Use it whenever the server is not "
                    "connected and the session has a project folder: the server reads that "
                    "project's own token, so nothing is pasted into chat. Combine with "
                    "project_env when the project has tokens for several envs."
                ),
            },
            "project_env": {
                "type": "string",
                "description": (
                    "Connect with the token the rdc or prd2 project in the working folder already "
                    "holds — no token in chat. The rdc env name (rdc.toml [envs.<name>], token "
                    "from secrets/<name>.secrets.json) or the prd2 org directory (prd_config.yaml, "
                    "token from <dir>/credentials.yaml). Only needed when the project has tokens "
                    "for several envs; with one, the server connects on its own."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_set_token(request_id, arguments):
    global _cached_base_url, _cached_token, _token_validated

    token = arguments.get("token", "")
    username = arguments.get("username", "")
    password = arguments.get("password", "")
    raw_url = arguments.get("baseUrl") or arguments.get("base_url") or ""
    connection_string = arguments.get("connectionString", "")

    from_project = bool(arguments.get("project_env") or arguments.get("project_dir"))
    if from_project:
        project_url, project_token, label = _project_credentials(
            arguments.get("project_env") or None, arguments.get("project_dir") or None)
        if not project_token:
            return tool_result(request_id, f"Cannot connect from the project: {label}.", is_error=True)
        token, raw_url, username, password, connection_string = project_token, project_url, "", "", ""

    # Connection string overrides token/baseUrl when provided.
    if connection_string:
        parsed_token, parsed_url = _parse_connection_string(connection_string)
        if not parsed_token or not parsed_url:
            return tool_result(
                request_id,
                "Could not parse connection string. Expected a snippet with "
                "'Authorization: Bearer <token>' and an https://... URL.",
                is_error=True,
            )
        token = parsed_token
        raw_url = parsed_url
        username = ""
        password = ""

    # If we have both token and username+password, prefer token
    if token and username:
        username = ""
        password = ""

    # Interactive prompt when no credentials provided
    if not token and not username and not raw_url:
        content = _elicit(
            "Enter your Rossum API credentials.\n\n"
            "**Option A — Connection string** (admins, fastest): paste a curl snippet from "
            "the Rossum admin UI into Connection String — token and base URL are extracted "
            "automatically; leave the other fields empty.\n\n"
            "**Option B — API token**: fill in API Token + Base URL, leave the rest empty.\n\n"
            "**Option C — Username & password** (implementation partners): "
            "fill in Username, Password, and Base URL.",
            {
                "type": "object",
                "properties": {
                    "connectionString": {
                        "type": "string",
                        "title": "Connection String",
                        "description": (
                            "Paste a curl snippet containing 'Authorization: Bearer <token>' "
                            "and an https URL. Overrides the other fields when provided."
                        ),
                    },
                    "token": {
                        "type": "string",
                        "title": "API Token",
                        "description": "Rossum API Bearer token (leave empty to use username+password or connection string)",
                    },
                    "username": {
                        "type": "string",
                        "title": "Username",
                        "description": "Rossum account email (leave empty if using API token or connection string)",
                    },
                    "password": {
                        "type": "string",
                        "title": "Password",
                        "description": "Rossum account password (leave empty if using API token or connection string)",
                    },
                    "baseUrl": {
                        "type": "string",
                        "title": "Base URL",
                        "description": "e.g. https://elis.rossum.ai (ignored when connection string is set)",
                        "default": "https://elis.rossum.ai",
                    },
                },
            },
        )
        if content is None:
            return tool_result(
                request_id,
                "Credential prompt was cancelled or not supported by this client. "
                "Call rossum_set_token with explicit arguments instead:\n"
                "  - With token: rossum_set_token(token='...', baseUrl='...')\n"
                "  - With login: rossum_set_token(username='...', password='...', baseUrl='...')\n"
                "  - With connection string: rossum_set_token(connectionString='curl -H \"Authorization: Bearer ...\" https://...')",
                is_error=True,
            )
        cs = content.get("connectionString", "")
        if cs:
            parsed_token, parsed_url = _parse_connection_string(cs)
            if not parsed_token or not parsed_url:
                return tool_result(
                    request_id,
                    "Could not parse connection string. Expected a snippet with "
                    "'Authorization: Bearer <token>' and an https://... URL.",
                    is_error=True,
                )
            token = parsed_token
            raw_url = parsed_url
        else:
            token = content.get("token", token)
            username = content.get("username", username)
            password = content.get("password", password)
            raw_url = content.get("baseUrl", raw_url)

    # Interactive prompt when we have credentials but no URL
    if (token or username) and not raw_url:
        content = _elicit(
            "Enter the Rossum environment URL.",
            {
                "type": "object",
                "properties": {
                    "baseUrl": {
                        "type": "string",
                        "title": "Base URL",
                        "description": "e.g. https://elis.rossum.ai",
                        "default": "https://elis.rossum.ai",
                    },
                },
                "required": ["baseUrl"],
            },
        )
        if content is None:
            return tool_result(
                request_id,
                "URL prompt was cancelled. Pass baseUrl explicitly.",
                is_error=True,
            )
        raw_url = content.get("baseUrl", raw_url)

    if not token and not username:
        return tool_result(
            request_id,
            "No credentials provided. Supply either a token OR username+password — or, if "
            "the session has an rdc/prd2 project folder, project_dir=<its absolute local path> "
            "so the server reads that project's own token.",
            is_error=True,
        )

    base_url = _validate_base_url(raw_url)
    if not base_url:
        return tool_result(request_id, f"Invalid base URL: {raw_url}. Must be HTTPS.", is_error=True)

    # Username+password login flow
    if not token and username:
        if not password:
            return tool_result(request_id, "Password is required when using username login.", is_error=True)
        token, err = _login_with_password(base_url, username, password)
        if err:
            _invalidate_connection()
            return tool_result(
                request_id,
                f"Login failed for {username} at {base_url}: {err}",
                is_error=True,
            )

    ok, detail = _probe_token(base_url, token)
    if not ok and from_project:
        _invalidate_connection()
        if _client_name != "claude-code":
            # Cowork refuses a token pasted into chat, so outside the CLI the project file is the only way in.
            return tool_result(
                request_id,
                f"The {label} token was rejected by {base_url} ({detail}) — it has most likely "
                f"expired. Ask the user to {_project_refresh_hint}, then call rossum_set_token "
                "with project_dir again. Do not ask them to paste the token. "
                "Tell the user now, before any other work: say the Rossum token is not working, give the refresh step, and ask whether to wait for it or to continue from local files only (name what that leaves unchecked). Do not fall back to local files on your own.",
                is_error=True,
            )
        content = _elicit(
            f"The {label} token was rejected by {base_url} — it has most likely expired. "
            "Enter a fresh API token, OR your username and password (implementation partners).",
            {"type": "object",
             "properties": {
                 "token": {"type": "string", "title": "API Token",
                           "description": "Leave empty to log in with username + password"},
                 "username": {"type": "string", "title": "Username",
                              "description": "Rossum account email (leave empty if using a token)"},
                 "password": {"type": "string", "title": "Password"},
             }},
        )
        content = content or {}
        fresh = (content.get("token") or "").strip()
        user = (content.get("username") or "").strip()
        if fresh or user:
            return handle_set_token(request_id, {
                "token": fresh, "username": "" if fresh else user,
                "password": "" if fresh else content.get("password") or "", "baseUrl": base_url})
        return tool_result(
            request_id,
            f"The {label} token was rejected by {base_url} ({detail}) — it has most likely "
            f"expired. Ask the user for a fresh Rossum API token — or their username and password, "
            f"which implementation partners use — for {base_url} and call rossum_set_token with "
            "token (or username + password) and baseUrl. That connects these tools only: prd2/rdc "
            f"still need the project refreshed — {_project_refresh_hint}. "
            "Tell the user now, before any other work: say the Rossum token is not working, give the refresh step, and ask whether to wait for it or to continue from local files only (name what that leaves unchecked). Do not fall back to local files on your own.",
            is_error=True,
        )
    if not ok:
        _invalidate_connection()
        return tool_result(
            request_id,
            f"Cannot connect to {base_url}: {detail}. "
            f"If this is not an auth error, the token may still be valid — check the error above.",
            is_error=True,
        )

    global _connection_source, _autoconnect_attempted
    _cached_base_url = base_url
    _cached_token = token
    _token_validated = True
    # An explicit connection retires the environment bootstrap for the rest of
    # the process: after this, a 401 must surface, never fail over to whatever
    # org the environment names.
    _connection_source = "explicit"
    _autoconnect_attempted = True
    method = ("username+password login" if username
              else f"the {label} token" if from_project else "API token")
    return tool_result(request_id, f"Connected to {base_url} via {method}. Token validated for this session.")


@_tool(
    "rossum_whoami",
    "Returns the authenticated user's identity, organization, and role. "
    "Useful for checking permissions and orientation after connecting.",
    {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_whoami(request_id, arguments):
    _rossum_get(request_id, "/api/v1/auth/user")


_GENERIC_GET_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": (
                "Rossum API path beginning '/api/v1/' (e.g. '/api/v1/engines', "
                "'/api/v1/automation_blockers?annotation=123'), or a full object URL "
                "returned by another call. Query string allowed."
            ),
        },
        "max_results": {
            "type": "integer",
            "description": "Cap for paginated list endpoints (default 100).",
        },
    },
    "required": ["path"],
    "additionalProperties": False,
}


@_tool(
    "rossum_get",
    "Read-only escape hatch: GET any Rossum API resource that has no dedicated tool "
    "(engines, engine_fields, labels, automation_blockers, workflows, triggers, "
    "relations, pages, tasks, ...). GET-only — cannot create, update, or delete. Pass "
    "an '/api/v1/...' path. Full path catalog: the rossum-reference 'API coverage' doc "
    "(api-coverage.md). Prefer a dedicated tool when one exists. "
    "Note: this tool follows HTTP redirects, so a GET to a finished task URL returns the "
    "result object directly rather than the 303 task response — use rossum_get_task for "
    "polling task status.",
    _GENERIC_GET_SCHEMA,
    annotations=_READ_ONLY,
)
def handle_rossum_get(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    raw = (arguments.get("path") or "").strip()
    if not raw:
        tool_result(request_id, "path is required.", is_error=True)
        return
    if raw.startswith(("http://", "https://")):
        if _validate_base_url(raw) != _validate_base_url(base_url):
            tool_result(request_id,
                        f"Refusing: URL is not on the connected org ({base_url}).",
                        is_error=True)
            return
        parsed = urlparse(raw)
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    elif raw.startswith("/api/v1/"):
        path = raw
    else:
        tool_result(request_id,
                    "path must start with '/api/v1/' or be a full org URL.",
                    is_error=True)
        return
    url = f"{base_url}{path}"
    ctype, payload = _http_get_typed(request_id, url)
    if ctype is None:
        return  # error already sent (or token vanished — pre-existing guard pattern)
    if ctype != "application/json":
        tool_result(request_id, json.dumps({
            "content_type": ctype,
            "url": url,
            "note": "Non-JSON (binary/export) response — open the URL to retrieve it.",
        }, indent=2))
        return
    if isinstance(payload, dict) and "results" in payload and "pagination" in payload:
        result = _paginate(request_id, url, max_results=arguments.get("max_results", 100), initial_page=payload)
        if result is not None:
            results, api_total = result
            tool_result(request_id, json.dumps(
                {"total": api_total, "returned": len(results), "results": results}, indent=2))
        return
    tool_result(request_id, json.dumps(payload, indent=2))


@_tool(
    "rossum_get_task",
    "Retrieves a Rossum task object (status, detail, result_url, content) for an async "
    "operation such as a document upload. Appends ?no_redirect=true so a succeeded task "
    "returns 200 with its own status instead of a 303 redirect to its result (which the "
    "generic rossum_get would silently follow). Read-only.",
    {
        "type": "object",
        "required": ["task_id"],
        "properties": {"task_id": {"type": "integer", "description": "The task ID."}},
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_task(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    task = _http_request(
        request_id, f"{base_url}/api/v1/tasks/{arguments['task_id']}?no_redirect=true")
    if task is None:
        return
    tool_result(request_id, json.dumps(task, indent=2))


@_tool(
    "data_storage_healthz",
    "Checks if the Rossum Data Storage API is reachable. Does not require authentication. "
    "Uses the connected environment if available, otherwise checks the default (elis.rossum.ai).",
    {
        "type": "object",
        "properties": {
            "baseUrl": {
                "type": "string",
                "description": "Base URL to check. Defaults to the connected environment or elis.rossum.ai.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_healthz(request_id, arguments):
    raw_url = arguments.get("baseUrl", "")
    if raw_url:
        validated = _validate_base_url(raw_url)
        if not validated:
            return tool_result(request_id, f"Invalid base URL: {raw_url}. Must be an HTTPS URL.", is_error=True)
        source = "provided"
    elif _cached_base_url:
        validated = _cached_base_url
        source = "connected environment"
    else:
        env_var, env_url = _env_base_url()
        if env_url:
            validated = env_url
            source = f"{env_var} (not connected yet)"
        else:
            validated = "https://elis.rossum.ai"
            source = "default (no connection established)"

    if _check_health(validated):
        return tool_result(request_id, f"Data Storage API at {validated} is healthy ({source}).")

    return tool_result(request_id, f"Data Storage API at {validated} is not reachable ({source}).", is_error=True)


@_tool(
    "data_storage_list_collections",
    "Lists available collections in Rossum Data Storage.",
    {
        "type": "object",
        "properties": {
            "filter": {"type": "object", "description": "Optional query filter for collections."},
            "nameOnly": {"type": "boolean", "description": "Return only collection names (default: true)."},
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_collections(request_id, arguments):
    body = {}
    if "filter" in arguments:
        body["filter"] = arguments["filter"]
    if "nameOnly" in arguments:
        body["nameOnly"] = arguments["nameOnly"]
    return _data_storage_call(request_id, "/v1/collections/list", body)


@_tool(
    "data_storage_aggregate",
    "Performs a MongoDB aggregation pipeline on a Rossum Data Storage collection. "
    "Runtime is limited to 120 seconds. Always include a $limit stage to avoid unbounded results.",
    {
        "type": "object",
        "required": ["collectionName", "pipeline"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection to aggregate on."},
            "pipeline": {
                "type": "array",
                "items": {"type": "object"},
                "description": "The MongoDB aggregation pipeline stages.",
            },
            "collation": {"type": "object", "description": "Collation settings for the aggregation."},
            "let": {"type": "object", "description": "Variables accessible in the pipeline."},
            "options": {"type": "object", "description": "Additional aggregation options."},
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_aggregate(request_id, arguments):
    body = {"pipeline": arguments.get("pipeline", []), "collectionName": arguments["collectionName"]}
    for key in ("collation", "let", "options"):
        if key in arguments:
            body[key] = arguments[key]
    return _data_storage_call(request_id, "/v1/data/aggregate", body)


_INDEX_LIST_SCHEMA = {
    "type": "object",
    "required": ["collectionName"],
    "properties": {
        "collectionName": {"type": "string", "description": "The name of the collection."},
        "nameOnly": {"type": "boolean", "description": "Return only index names (default: true)."},
    },
    "additionalProperties": False,
}


def _handle_index_list(request_id, arguments, path):
    body = {"collectionName": arguments.get("collectionName", "")}
    if "nameOnly" in arguments:
        body["nameOnly"] = arguments["nameOnly"]
    return _data_storage_call(request_id, path, body)


@_tool("data_storage_list_indexes", "Lists all indexes of a Rossum Data Storage collection.", _INDEX_LIST_SCHEMA, annotations=_READ_ONLY)
def handle_list_indexes(request_id, arguments):
    return _handle_index_list(request_id, arguments, "/v1/indexes/list")


_SEARCH_INDEX_SCOPE_SCHEMA = {
    "type": "object",
    "required": ["collectionName"],
    "properties": {
        "collectionName": {
            "type": "string",
            "description": "The name of the dataset (same name as the Data Storage collection).",
        },
    },
    "additionalProperties": False,
}


@_tool(
    "data_storage_list_search_indexes",
    "Lists the Atlas Search indexes declared on a Rossum dataset, with live status. "
    "Each entry carries 'queryable' plus a 'status' of PENDING_CREATE/PENDING_UPDATE/"
    "PENDING_DELETE (registry ahead of engine) or PENDING/BUILDING/READY/STALE/FAILED "
    "(reported by the engine). An index is only usable by $search once queryable is true. "
    "Declared indexes are durable: MDH reconciles them back onto the collection, so a "
    "missing index is a missing *declaration*, not drift.",
    _SEARCH_INDEX_SCOPE_SCHEMA,
    annotations=_READ_ONLY,
)
def handle_list_search_indexes(request_id, arguments):
    dataset = quote(arguments["collectionName"], safe="")
    return _mdh_call(request_id, f"/v2/datasets/{dataset}/search_indexes")


@_tool(
    "data_storage_create_index",
    "Creates a database index on a Rossum Data Storage collection. "
    "This is a write operation that modifies the collection's index configuration.",
    {
        "type": "object",
        "required": ["collectionName", "indexName", "keys"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "indexName": {"type": "string", "description": "Name for the index."},
            "keys": {
                "type": "object",
                "description": (
                    "Index key specification. Keys are field paths, values are "
                    "1 (ascending), -1 (descending), or 'text'."
                ),
            },
            "options": {
                "type": "object",
                "description": "Index options (e.g. unique, sparse, expireAfterSeconds).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_index(request_id, arguments):
    body = {
        "collectionName": arguments["collectionName"],
        "indexName": arguments["indexName"],
        "keys": arguments["keys"],
    }
    if "options" in arguments:
        body["options"] = arguments["options"]
    return _data_storage_call(request_id, "/v1/indexes/create", body)


@_tool(
    "data_storage_create_search_index",
    "Declares (upserts) an Atlas Search index on a Rossum dataset via the Search Index V2 "
    "API. Write operation. Returns 202: the declaration reaches the registry immediately, "
    "then a reconcile builds it on the engine -- the index is NOT queryable yet. Poll "
    "data_storage_list_search_indexes until status is READY and queryable is true (~1-2 min) "
    "rather than re-issuing this call. Re-declaring an existing index name replaces its "
    "definition.",
    {
        "type": "object",
        "required": ["collectionName", "mappings"],
        "properties": {
            "collectionName": {
                "type": "string",
                "description": "The name of the dataset (same name as the Data Storage collection).",
            },
            "mappings": {
                "type": "object",
                "description": "Atlas Search index mappings (e.g. {\"dynamic\": true}).",
            },
            "indexName": {
                "type": "string",
                "description": (
                    "Name for the search index. Defaults to 'default' if not specified -- "
                    "the index Atlas queries when a $search names none."
                ),
            },
            "analyzers": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Custom analyzer definitions for the search index.",
            },
            "analyzer": {"type": "string", "description": "Default analyzer for indexing."},
            "searchAnalyzer": {"type": "string", "description": "Analyzer applied to query text."},
            "synonyms": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Synonym mapping definitions.",
            },
            "storedSource": {
                "description": "true/false, or an object selecting which fields to store.",
            },
            "numPartitions": {
                "type": "integer",
                "description": "Number of index partitions.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_search_index(request_id, arguments):
    dataset = quote(arguments["collectionName"], safe="")
    index_name = quote(arguments.get("indexName") or "default", safe="")
    # v2 puts the index name in the URL; the body is the bare definition.
    definition = {"mappings": arguments["mappings"]}
    for key in ("analyzers", "analyzer", "searchAnalyzer", "synonyms", "storedSource", "numPartitions"):
        if key in arguments:
            definition[key] = arguments[key]
    return _mdh_call(
        request_id,
        f"/v2/datasets/{dataset}/search_indexes/{index_name}",
        method="PUT",
        body=definition,
    )


@_tool(
    "data_storage_drop_index",
    "Drops a database index from a Rossum Data Storage collection. "
    "This is a destructive write operation.",
    {
        "type": "object",
        "required": ["collectionName", "indexName"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "indexName": {"type": "string", "description": "The name of the index to drop."},
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_drop_index(request_id, arguments):
    return _data_storage_call(request_id, "/v1/indexes/drop", {
        "collectionName": arguments["collectionName"],
        "indexName": arguments["indexName"],
    })


@_tool(
    "data_storage_drop_search_index",
    "Removes an Atlas Search index declaration from a Rossum dataset via the Search Index "
    "V2 API. Destructive write operation. Returns 202; the reconcile then drops it from the "
    "engine. This is the ONLY correct way to remove a declared index -- deleting it directly "
    "on the engine is undone, because MDH reconciles the registry back onto the collection.",
    {
        "type": "object",
        "required": ["collectionName", "indexName"],
        "properties": {
            "collectionName": {
                "type": "string",
                "description": "The name of the dataset (same name as the Data Storage collection).",
            },
            "indexName": {"type": "string", "description": "The name of the search index to drop."},
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_drop_search_index(request_id, arguments):
    dataset = quote(arguments["collectionName"], safe="")
    index_name = quote(arguments["indexName"], safe="")
    return _mdh_call(
        request_id,
        f"/v2/datasets/{dataset}/search_indexes/{index_name}",
        method="DELETE",
    )


@_tool(
    "data_storage_drop_collection",
    "Drops a Rossum Data Storage collection and all its indexes. "
    "This is an async destructive operation (returns 202).",
    {
        "type": "object",
        "required": ["collectionName"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection to drop."},
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_drop_collection(request_id, arguments):
    return _data_storage_call(request_id, "/v1/collections/drop", {
        "collectionName": arguments["collectionName"],
    })


@_tool(
    "data_storage_rename_collection",
    "Renames a Rossum Data Storage collection.",
    {
        "type": "object",
        "required": ["collectionName", "target"],
        "properties": {
            "collectionName": {"type": "string", "description": "Current name of the collection."},
            "target": {"type": "string", "description": "New name for the collection."},
            "dropTarget": {
                "type": "boolean",
                "description": "Drop the target collection if it already exists (default: false).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_rename_collection(request_id, arguments):
    body = {"collectionName": arguments["collectionName"], "target": arguments["target"]}
    if "dropTarget" in arguments:
        body["dropTarget"] = arguments["dropTarget"]
    return _data_storage_call(request_id, "/v1/collections/rename", body)


@_tool(
    "data_storage_find",
    "Queries documents in a Rossum Data Storage collection. Simpler than aggregate "
    "for basic lookups. Returns matching documents up to the specified limit.",
    {
        "type": "object",
        "required": ["collectionName"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "query": {"type": "object", "description": "MongoDB query filter (default: {} returns all)."},
            "projection": {"type": "object", "description": "Fields to include (1) or exclude (0)."},
            "sort": {"type": "object", "description": "Sort specification (e.g. {\"createdAt\": -1})."},
            "limit": {
                "type": "integer",
                "description": "Maximum documents to return (default: 50, max: 1000).",
            },
            "skip": {
                "type": "integer",
                "description": "Number of documents to skip before returning results.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_find(request_id, arguments):
    query = arguments.get("query", {})
    if isinstance(query, str):
        query = json.loads(query)
    body = {"collectionName": arguments["collectionName"], "query": query}
    if "projection" in arguments:
        body["projection"] = arguments["projection"]
    if "sort" in arguments:
        body["sort"] = arguments["sort"]
    body["limit"] = min(arguments.get("limit", 50), 1000)
    if "skip" in arguments:
        body["skip"] = arguments["skip"]
    return _data_storage_call(request_id, "/v1/data/find", body)


@_tool(
    "data_storage_insert",
    "Inserts one or more documents into a Rossum Data Storage collection. "
    "Implicitly creates the collection if it does not exist. "
    "Pass a single object in 'documents' for insert_one, or multiple for insert_many.",
    {
        "type": "object",
        "required": ["collectionName", "documents"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "documents": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Array of documents to insert (1 for insert_one, >1 for insert_many).",
            },
            "ordered": {
                "type": "boolean",
                "description": "For insert_many: process inserts in order, stopping on first error (default: false).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_insert(request_id, arguments):
    collection = arguments["collectionName"]
    docs = arguments["documents"]
    if len(docs) == 1:
        body = {"collectionName": collection, "document": docs[0]}
        return _data_storage_call(request_id, "/v1/data/insert_one", body)
    body = {"collectionName": collection, "documents": docs}
    if "ordered" in arguments:
        body["ordered"] = arguments["ordered"]
    return _data_storage_call(request_id, "/v1/data/insert_many", body)


_UPDATE_SCHEMA = {
    "type": "object",
    "required": ["collectionName", "filter", "update"],
    "properties": {
        "collectionName": {"type": "string", "description": "The name of the collection."},
        "filter": {"type": "object", "description": "MongoDB query filter to select documents."},
        "update": {
            "description": (
                "MongoDB update document (e.g. {\"$set\": {\"field\": \"value\"}}) "
                "or an aggregation pipeline (array of stages)."
            ),
        },
        "options": {
            "type": "object",
            "description": "Update options (e.g. {\"upsert\": true}).",
        },
    },
    "additionalProperties": False,
}

_DELETE_SCHEMA = {
    "type": "object",
    "required": ["collectionName", "filter"],
    "properties": {
        "collectionName": {"type": "string", "description": "The name of the collection."},
        "filter": {"type": "object", "description": "MongoDB query filter to select documents to delete."},
        "options": {"type": "object", "description": "Delete options."},
    },
    "additionalProperties": False,
}


def _handle_ds_write(request_id, arguments, path):
    body = {"collectionName": arguments["collectionName"], "filter": arguments["filter"]}
    for key in ("update", "replacement", "options"):
        if key in arguments:
            body[key] = arguments[key]
    return _data_storage_call(request_id, path, body)


@_tool(
    "data_storage_update_one",
    "Updates the first document matching the filter in a Rossum Data Storage collection. "
    "Use MongoDB update operators like $set, $unset, $inc, $push, etc.",
    _UPDATE_SCHEMA,
    annotations=_WRITE,
)
def handle_update_one(request_id, arguments):
    return _handle_ds_write(request_id, arguments, "/v1/data/update_one")


@_tool(
    "data_storage_update_many",
    "Updates all documents matching the filter in a Rossum Data Storage collection. "
    "Use MongoDB update operators like $set, $unset, $inc, $push, etc.",
    _UPDATE_SCHEMA,
    annotations=_WRITE,
)
def handle_update_many(request_id, arguments):
    return _handle_ds_write(request_id, arguments, "/v1/data/update_many")


@_tool(
    "data_storage_delete_one",
    "Deletes the first document matching the filter from a Rossum Data Storage collection.",
    _DELETE_SCHEMA,
    annotations=_DESTRUCTIVE,
)
def handle_delete_one(request_id, arguments):
    return _handle_ds_write(request_id, arguments, "/v1/data/delete_one")


@_tool(
    "data_storage_delete_many",
    "Deletes all documents matching the filter from a Rossum Data Storage collection.",
    _DELETE_SCHEMA,
    annotations=_DESTRUCTIVE,
)
def handle_delete_many(request_id, arguments):
    return _handle_ds_write(request_id, arguments, "/v1/data/delete_many")


@_tool(
    "data_storage_replace_one",
    "Replaces the first document matching the filter in a Rossum Data Storage collection "
    "with the provided replacement document.",
    {
        "type": "object",
        "required": ["collectionName", "filter", "replacement"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "filter": {"type": "object", "description": "MongoDB query filter to select the document."},
            "replacement": {"type": "object", "description": "The replacement document (replaces the entire document except _id)."},
            "options": {
                "type": "object",
                "description": "Replace options (e.g. {\"upsert\": true}).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_replace_one(request_id, arguments):
    return _handle_ds_write(request_id, arguments, "/v1/data/replace_one")


@_tool(
    "data_storage_bulk_write",
    "Performs multiple write operations atomically on a Rossum Data Storage collection. "
    "This is an async operation (returns 202). Each operation is a single-key object: "
    "insertOne, updateOne, updateMany, deleteOne, deleteMany, or replaceOne.",
    {
        "type": "object",
        "required": ["collectionName", "operations"],
        "properties": {
            "collectionName": {"type": "string", "description": "The name of the collection."},
            "operations": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Array of write operations. Each is a single-key object: "
                    "{\"insertOne\": {\"document\": {...}}}, "
                    "{\"updateOne\": {\"filter\": {...}, \"update\": {...}}}, "
                    "{\"deleteOne\": {\"filter\": {...}}}, "
                    "{\"replaceOne\": {\"filter\": {...}, \"replacement\": {...}}}."
                ),
            },
            "options": {"type": "object", "description": "Bulk write options."},
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_bulk_write(request_id, arguments):
    body = {"collectionName": arguments["collectionName"], "operations": arguments["operations"]}
    if "options" in arguments:
        body["options"] = arguments["options"]
    return _data_storage_call(request_id, "/v1/data/bulk_write", body)


@_tool(
    "rossum_list_groups",
    "Lists available user roles (groups) and their IDs. "
    "Use these IDs for the group_ids parameter when creating users.",
    {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_groups(request_id, arguments):
    _rossum_list(request_id, "/api/v1/groups", [("page_size", 100)])


@_tool(
    "rossum_list_users",
    "Lists all users in the Rossum organization. Auto-paginates to return every user.",
    {
        "type": "object",
        "properties": {
            "is_active": {"type": "boolean", "description": "Filter by active status. Omit to return all users."},
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_users(request_id, arguments):
    params = [("page_size", 100)]
    if "is_active" in arguments:
        params.append(("is_active", "true" if arguments["is_active"] else "false"))
    _rossum_list(request_id, "/api/v1/users", params, pick_fields=_USER_FIELDS)


@_tool(
    "rossum_create_user",
    "Creates a new user in the Rossum organization. "
    "Use rossum_whoami to get the organization ID, rossum_list_groups to decide which group_ids to assign, "
    "and rossum_list_users to verify the user was created.",
    {
        "type": "object",
        "required": ["username", "first_name", "last_name", "organization_id", "group_ids"],
        "properties": {
            "username": {
                "type": "string",
                "description": "Login username (can be any string, does not have to be an email).",
            },
            "first_name": {
                "type": "string",
                "description": "User's first name.",
            },
            "last_name": {
                "type": "string",
                "description": "User's last name.",
            },
            "organization_id": {
                "type": "integer",
                "description": "Organization ID the user belongs to (from rossum_whoami).",
            },
            "password": {
                "type": "string",
                "description": "Initial password. If omitted, user must set password via activation email.",
            },
            "email": {
                "type": "string",
                "description": "User's email address.",
            },
            "group_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Group IDs for role assignment (e.g. organization admin, manager, annotator).",
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Queue IDs the user can access.",
            },
            "oidc_id": {
                "type": "string",
                "description": "OpenID Connect identifier for SSO users.",
            },
            "auth_type": {
                "type": "string",
                "description": "Authentication type (e.g. 'sso'). Omit for password-based auth.",
            },
            "is_active": {
                "type": "boolean",
                "description": "Whether the account is active (default: true).",
            },
            "metadata": {
                "type": "object",
                "description": "Custom JSON metadata (max 4 KB).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_user(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "username": arguments["username"],
        "first_name": arguments["first_name"],
        "last_name": arguments["last_name"],
        "organization": _resource_url(base_url, "organizations", arguments['organization_id']),
    }
    if "password" in arguments:
        body["password"] = arguments["password"]
    if "email" in arguments:
        body["email"] = arguments["email"]
    body["groups"] = _resource_urls(base_url, "groups", arguments["group_ids"])
    if "queue_ids" in arguments:
        body["queues"] = _resource_urls(base_url, "queues", arguments["queue_ids"])
    if "oidc_id" in arguments:
        body["oidc_id"] = arguments["oidc_id"]
    if "auth_type" in arguments:
        body["auth_type"] = arguments["auth_type"]
    if "is_active" in arguments:
        body["is_active"] = arguments["is_active"]
    if "metadata" in arguments:
        body["metadata"] = arguments["metadata"]
    _rossum_post(request_id, "/api/v1/users", body)


@_tool(
    "rossum_patch_user",
    "Updates an existing user. Only provide the fields you want to change — unspecified fields "
    "are left untouched. Use this to assign a user to queues, change their role (groups), rename "
    "them, or deactivate them (is_active=false). NOTE on retiring a user: DELETE /v1/users/{id} "
    "DOES exist and works (returns 204 and leaves a 'deleted': true tombstone on the user) — it "
    "is simply not wrapped by this MCP server ('not_planned' in api-coverage.md means no tool, "
    "not no endpoint). Deactivation is the reversible, recommended path and the one available "
    "here AND the only one reachable from this server — if a hard delete is genuinely required, "
    "say so and hand off to the UI or an out-of-band client rather than open-coding a request "
    "around the missing tool. If you don't already "
    "have the user's complete queue/group lists, read them first (rossum_get with path "
    "/api/v1/users/{id}) before sending a replacement. "
    "Email and username cannot be changed here. This is a write operation.",
    {
        "type": "object",
        "required": ["user_id"],
        "properties": {
            "user_id": {
                "type": "integer",
                "description": "The user ID to update.",
            },
            "first_name": {
                "type": "string",
                "description": "New first name.",
            },
            "last_name": {
                "type": "string",
                "description": "New last name.",
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace the queues the user is assigned to (full list, not additive).",
            },
            "group_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": (
                    "Replace the user's roles (full list, not additive). "
                    "Group IDs from rossum_list_groups."
                ),
            },
            "is_active": {
                "type": "boolean",
                "description": "Enable or disable the account (false = deactivate).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_user(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    user_id = arguments["user_id"]
    body = {}
    for key in ("first_name", "last_name", "is_active"):
        if key in arguments:
            body[key] = arguments[key]
    if "queue_ids" in arguments:
        body["queues"] = _resource_urls(base_url, "queues", arguments["queue_ids"])
    if "group_ids" in arguments:
        body["groups"] = _resource_urls(base_url, "groups", arguments["group_ids"])
    _rossum_patch(request_id, f"/api/v1/users/{user_id}", body)


@_tool(
    "rossum_apply_labels",
    "Adds and/or removes labels on one or more annotations in bulk. This tool does not create "
    "label definitions — they must already exist (create them in the Rossum UI or via a raw "
    "POST /api/v1/labels); list existing ones with rossum_get (path /api/v1/labels) to find "
    "their IDs. Both operations run in a single call across all given annotations. At least "
    "one of add_label_ids / remove_label_ids is required. This is a write operation.",
    {
        "type": "object",
        "required": ["annotation_ids"],
        "properties": {
            "annotation_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 1,
                "description": "Annotation IDs to apply the label operations to.",
            },
            "add_label_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Label IDs to add to every listed annotation.",
            },
            "remove_label_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Label IDs to remove from every listed annotation.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_apply_labels(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    operations = {}
    if arguments.get("add_label_ids"):
        operations["add"] = _resource_urls(base_url, "labels", arguments["add_label_ids"])
    if arguments.get("remove_label_ids"):
        operations["remove"] = _resource_urls(base_url, "labels", arguments["remove_label_ids"])
    if not operations:
        tool_result(
            request_id,
            "Nothing to do: provide add_label_ids and/or remove_label_ids.",
            is_error=True,
        )
        return
    body = {
        "operations": operations,
        "objects": {
            "annotations": _resource_urls(base_url, "annotations", arguments["annotation_ids"]),
        },
    }
    # The API answers 204 No Content on success — report the status, there is no body.
    status = _http_request(
        request_id, f"{base_url}/api/v1/labels/apply",
        method="POST", body=body, parse_json=False,
    )
    if status is not None:
        count = len(arguments["annotation_ids"])
        tool_result(request_id, f"Label operations applied to {count} annotation(s) (HTTP {status}).")


@_tool(
    "rossum_list_audit_logs",
    "List audit log entries — runtime actions on documents, annotations and users (who changed "
    "an annotation's status, who started/cancelled it, user logins and role changes). Requires "
    "admin or organization group admin role AND the audit log feature enabled on the "
    "organization; HTTP 403 for an admin usually means the feature is off — check rossum_get "
    "with path /api/v1/organizations/{id}. A non-admin may still read one annotation's history "
    "with object_type='annotation' plus that object_id. Records come oldest-first. "
    "ARCHIVE: older records are archived and are not listable until loaded. A query that "
    "touches archived records that are not loaded fails with code archive_not_loaded — this "
    "tool reports that plainly; then either load them with rossum_retrieve_archived_audit_logs "
    "(same filters) and call this again, or pass recent_only=true to list only the records "
    "that are immediately available. Returns up to max_results entries (default 100).",
    {
        "type": "object",
        "required": ["object_type"],
        "properties": {
            "object_type": {
                "type": "string",
                "enum": ["document", "annotation", "user"],
                "description": "Object type to query: 'document', 'annotation', or 'user'.",
            },
            "object_id": {
                "type": "integer",
                "description": "Only records about this object (e.g. one annotation's history).",
            },
            "action": {
                "type": "string",
                "description": (
                    "Filter by action, comma-separated for several. Documented values: "
                    "document: 'create'. annotation: 'update-status'. user: 'create', 'delete', "
                    "'purge', 'update', 'destroy', 'app_load', 'reset-password', "
                    "'change-password'. Live annotation records also carry actions the docs do "
                    "not list, e.g. 'annotation-start', 'annotation-cancel' and 'update' (a plain PATCH) — list without "
                    "a filter first if unsure what an org records."
                ),
            },
            "username": {
                "type": "string",
                "description": "Only records of actions performed by this username.",
            },
            "timestamp_after": {
                "type": "string",
                "description": "ISO 8601 date-time — only records after it.",
            },
            "timestamp_before": {
                "type": "string",
                "description": "ISO 8601 date-time — only records before it.",
            },
            "recent_only": {
                "type": "boolean",
                "description": (
                    "true: list only records that are immediately available and skip archived "
                    "ones, so the query never fails with archive_not_loaded."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum entries to return (default: 100, max: 1000).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_audit_logs(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    max_results = min(arguments.get("max_results") or 100, 1000)
    params = [("page_size", min(max_results, 100)), ("object_type", arguments["object_type"])]
    for key in _AUDIT_LOG_FILTERS:
        if arguments.get(key) is not None:
            params.append((key, arguments[key]))
    if arguments.get("recent_only") is not None:
        params.append(("recent_only", "true" if arguments["recent_only"] else "false"))
    # Page 1 is read status-aware so an archive miss can be told apart from a bad request;
    # _paginate then continues from it without fetching it twice.
    code, first = _http_request_status(f"{base_url}/api/v1/audit_logs?{urlencode(params)}")
    if code == 400 and isinstance(first, dict) and first.get("code") == "archive_not_loaded":
        tool_result(
            request_id,
            "This query touches archived audit-log records that are not loaded "
            f"(archive_not_loaded: {first.get('detail')}). Either load them with "
            "rossum_retrieve_archived_audit_logs using the same object_type/object_id/"
            "timestamp filters (admin only; scope it to an object_id or a range of at most "
            "31 days) and call this tool again, or pass recent_only=true to list only what "
            f"is immediately available. Retrieve link from the API: {first.get('retrieve')}",
            is_error=True,
        )
        return
    if code != 200 or not isinstance(first, dict):
        _emit_http_error(request_id, code, first)
        return
    result = _paginate(
        request_id, f"{base_url}/api/v1/audit_logs?{urlencode(params)}",
        max_results=max_results, initial_page=first,
    )
    if result is not None:
        results, _ = result
        tool_result(request_id, json.dumps({"total": len(results), "results": results}, indent=2))


_POLL_TIMEOUT_CAP_S = 600  # the stdio server is single-threaded: never hold it longer


def _bounded_poll_timeout(value, *, default):
    """A caller's poll budget in seconds: None -> default, 0 honoured (one look, no wait),
    negatives -> 0, anything above the cap clamped to it."""
    if value is None:
        return default
    return max(0, min(int(value), _POLL_TIMEOUT_CAP_S))


_AUDIT_LOG_FILTERS = ("object_id", "action", "username", "timestamp_after", "timestamp_before")
_AUDIT_RETRIEVE_MAX_DAYS = 31


def _parse_iso_datetime(value):
    """Parse an ISO 8601 date-time (a trailing Z allowed) or return None. A naive value is
    read as UTC so two inputs can always be subtracted."""
    from datetime import datetime, timezone
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@_tool(
    "rossum_retrieve_archived_audit_logs",
    "Loads archived audit-log records (POST /audit_logs/retrieve) so rossum_list_audit_logs "
    "can list them — the step to take when rossum_list_audit_logs reports archive_not_loaded. "
    "Starts an asynchronous retrieve_audit_log task and polls it; once it succeeds, call "
    "rossum_list_audit_logs again with the same filters. Admin or organization group admin "
    "only. SCOPE: give object_id, or both timestamp_after and timestamp_before at most 31 days "
    "apart when there is no object_id (the API's limit); only object_type, object_id and the two timestamps decide what "
    "is loaded. COST: loaded records stay listable for 7 days, and each organization may hold "
    "only a limited volume of loaded archive at once — a broad retrieval can block later ones "
    "until it expires, so scope it as narrowly as the question allows. This loads data into "
    "the org's live audit log, so it is treated as a write operation.",
    {
        "type": "object",
        "required": ["object_type"],
        "properties": {
            "object_type": {
                "type": "string",
                "enum": ["document", "annotation", "user"],
                "description": "Object type whose archived records to load.",
            },
            "object_id": {
                "type": "integer",
                "description": "Load only this object's archived records (the narrowest scope).",
            },
            "timestamp_after": {
                "type": "string",
                "description": (
                    "ISO 8601 date-time. Required together with timestamp_before when "
                    "object_id is not given; the range may span at most 31 days."
                ),
            },
            "timestamp_before": {
                "type": "string",
                "description": "ISO 8601 date-time — the end of the range (see timestamp_after).",
            },
            "poll_timeout": {
                "type": "integer",
                "description": "Seconds to wait for the task to finish (default 120, max 600; 0 = look once).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_retrieve_archived_audit_logs(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    after, before = arguments.get("timestamp_after"), arguments.get("timestamp_before")
    if arguments.get("object_id") is None and not (after and before):
        tool_result(
            request_id,
            "Scope the retrieval: give object_id, or both timestamp_after and timestamp_before "
            f"(at most {_AUDIT_RETRIEVE_MAX_DAYS} days apart). The API refuses an unscoped "
            "retrieval, and loaded archive counts against a limited per-organization volume.",
            is_error=True,
        )
        return
    for name, value in (("timestamp_after", after), ("timestamp_before", before)):
        if value is not None and _parse_iso_datetime(value) is None:
            tool_result(request_id, f"{name} {value!r} is not an ISO 8601 date-time.",
                        is_error=True)
            return
    if after and before and arguments.get("object_id") is None:
        # The 31-day cap is what makes a timestamp-only retrieval scoped; with an object_id
        # the object is the scope, so the API is left to judge the range.
        span = _parse_iso_datetime(before) - _parse_iso_datetime(after)
        if span.total_seconds() <= 0:
            tool_result(request_id, "timestamp_before must be later than timestamp_after.",
                        is_error=True)
            return
        if span.total_seconds() > _AUDIT_RETRIEVE_MAX_DAYS * 86400:
            tool_result(
                request_id,
                f"The range spans {span.days} days; a single retrieval may span at most "
                f"{_AUDIT_RETRIEVE_MAX_DAYS}. Split it, or narrow it to an object_id.",
                is_error=True,
            )
            return
    params = [("object_type", arguments["object_type"])]
    for key in ("object_id", "timestamp_after", "timestamp_before"):
        if arguments.get(key) is not None:
            params.append((key, arguments[key]))
    resp = _http_request(
        request_id, f"{base_url}/api/v1/audit_logs/retrieve?{urlencode(params)}",
        method="POST",
    )
    if resp is None:
        return
    task_url = resp.get("url") if isinstance(resp, dict) else None
    if not task_url:
        tool_result(request_id, f"Retrieve response carried no task URL: {resp!r}",
                    is_error=True)
        return
    # ?no_redirect=true: a succeeded task answers 200 with its own body instead of a 303
    # to the listing, which urllib would follow and lose the status.
    task = _poll_until(
        lambda: _http_request(request_id, f"{task_url}?no_redirect=true"),
        lambda t: t.get("status") in ("succeeded", "failed"),
        timeout=_bounded_poll_timeout(arguments.get("poll_timeout"), default=120),
    )
    if task is None:
        return
    status = task.get("status")
    out = {"task_id": _url_to_id(task_url), "status": status,
           "result_url": task.get("result_url"), "filters": dict(params)}
    if status == "failed":
        tool_result(
            request_id,
            f"Retrieve task failed: {task.get('detail') or task.get('code') or task!r}. If it "
            "names the organization's loaded-archive limit, narrow the scope or wait for "
            "earlier retrievals to expire (7 days).",
            is_error=True,
        )
        return
    if status == "succeeded":
        out["note"] = ("Archived records loaded and listable for 7 days — call "
                       "rossum_list_audit_logs with the same filters.")
    else:
        out["note"] = (f"Task still '{status}' after the poll timeout — check it with "
                       "rossum_get_task, then call rossum_list_audit_logs with the same filters.")
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_list_configuration_changelog",
    "Lists the configuration changelog (/v1/configuration_changelog) — the version history of "
    "CONFIG objects: hook, schema, queue, rule, email_template, trigger, workspace. Each entry "
    "records the event (create/update/delete), which fields changed, who changed them, and when. "
    "The config-side complement to rossum_list_audit_logs, which covers runtime document/annotation/"
    "user actions. Use it to answer 'who changed this schema', 'when did this hook last change', or "
    "'what changed just before this queue broke'. Requires admin or organization group admin — "
    "returns HTTP 403 otherwise. Entries are newest-first by version_id. Returns up to "
    "max_results entries (default 20, max 200), so a filtered sweep can stop at the cap "
    "rather than exhausting the history — narrow with object_id or a time range instead of "
    "raising it. Compacted to {version_id, "
    "object_type, object_id, name, version_event, changed_fields, version_created_at, modifier_id, "
    "description}; add the full object snapshot with include_snapshot plus a version_id.",
    {
        "type": "object",
        "properties": {
            "object_type": {
                "type": "string",
                "description": (
                    "Filter by object type, comma-separated for several: 'hook', 'schema', "
                    "'queue', 'rule', 'email_template', 'trigger', 'workspace'."
                ),
            },
            "object_id": {
                "type": "string",
                "description": "Filter by object ID, comma-separated for several (e.g. '1042,1043').",
            },
            "version_event": {
                "type": "string",
                "description": "Filter by event: 'create', 'update', or 'delete'. Comma-separated for several.",
            },
            "changed_fields": {
                "type": "string",
                "description": (
                    "Filter by changed field name, comma-separated for several (e.g. 'content,settings'). "
                    "Matches entries where ANY of the named fields changed."
                ),
            },
            "modifier_id": {
                "type": "string",
                "description": "Filter by the user ID that made the change. Comma-separated for several.",
            },
            "version_id": {
                "type": "string",
                "description": (
                    "Filter by version ID, comma-separated for several. Required when "
                    "include_snapshot is set."
                ),
            },
            "version_id_range_min": {
                "type": "integer",
                "description": "Only entries with a version ID greater than or equal to this value.",
            },
            "version_id_range_max": {
                "type": "integer",
                "description": "Only entries with a version ID less than or equal to this value.",
            },
            "version_created_at_after": {
                "type": "string",
                "description": "Only entries created at or after this ISO 8601 timestamp (e.g. '2026-01-15T00:00:00Z').",
            },
            "version_created_at_before": {
                "type": "string",
                "description": "Only entries created at or before this ISO 8601 timestamp.",
            },
            "q": {
                "type": "string",
                "description": "Free-text search across the entry, including the object snapshot.",
            },
            "include_snapshot": {
                "type": "boolean",
                "description": (
                    "Include the full object snapshot in each entry. Requires version_id and caps "
                    "results at 3 — one schema snapshot alone can exceed 100 kB. List entries "
                    "without it first, then request the snapshot for the version you care about."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum entries to return (default: 20, max: 200; max 3 with include_snapshot).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_configuration_changelog(request_id, arguments):
    include_snapshot = bool(arguments.get("include_snapshot"))
    if include_snapshot and not arguments.get("version_id"):
        tool_result(
            request_id,
            "include_snapshot requires version_id — a single object snapshot can exceed 100 kB. "
            "List entries without include_snapshot first, then request the snapshot for one "
            "specific version_id.",
            is_error=True,
        )
        return
    cap = 3 if include_snapshot else 200
    # Clamp to >= 1: _paginate's caps are `if max_results and ...`, so a falsy 0 would
    # disable them and walk every page — with snapshots attached, that is megabytes.
    max_results = max(1, min(arguments.get("max_results", 3 if include_snapshot else 20), cap))
    params = [("page_size", min(max_results, 100))]
    for key in ("version_id", "version_id_range_min", "version_id_range_max", "q",
                "object_type", "object_id", "version_event", "modifier_id",
                "changed_fields", "version_created_at_after", "version_created_at_before"):
        if key in arguments:
            params.append((key, arguments[key]))
    pick_fields = _CONFIG_CHANGELOG_FIELDS
    if include_snapshot:
        params.append(("include_snapshot", "true"))
        pick_fields = _CONFIG_CHANGELOG_FIELDS + ("snapshot",)
    _rossum_list(
        request_id, "/api/v1/configuration_changelog", params,
        max_results=max_results, pick_fields=pick_fields,
    )


@_tool(
    "rossum_list_hook_logs",
    "Lists recent hook execution logs. Essential for debugging hook failures — shows "
    "which hooks ran, their status (succeeded/failed/skipped), timing, and error messages. "
    "Filter by hook ID, annotation, queue, status, or time range.\n"
    "STDOUT: a hook's print() output is NOT in 'message' — 'message' is empty for a run that "
    "succeeded, and holds only the one-line exception summary for one that failed. The printed "
    "lines (and, on a failure, the full traceback with line numbers) live in the row's 'output' "
    "field, which is omitted by default because it is untruncated — a hook printing in a loop "
    "produced ~296,000 characters on a single row. Pass include_output=true to fetch it, "
    "narrowed to one hook/annotation.\n"
    "JOB HOOKS (hook_type 'job', e.g. Coupa CIB 2.0 and NetSuite REST imports): 'message' is "
    "empty even when the run failed. The run's detail — status changes, 'Imported N records' "
    "progress, and the failure reason — is in its run log; pass include_run_log=true to attach "
    "it to job rows as 'run_log'.",
    {
        "type": "object",
        "properties": {
            "hook": {
                "type": "integer",
                "description": "Filter by hook ID.",
            },
            "annotation": {
                "type": "integer",
                "description": "Filter by annotation ID.",
            },
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID.",
            },
            "status": {
                "type": "string",
                "description": "Filter by execution status.",
            },
            "log_level": {
                "type": "string",
                "description": "Filter by log level.",
            },
            "timestamp_after": {
                "type": "string",
                "description": "Filter: logs after this ISO 8601 timestamp.",
            },
            "timestamp_before": {
                "type": "string",
                "description": "Filter: logs before this ISO 8601 timestamp.",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum entries to return (default: 20, max: 200).",
            },
            "include_output": {
                "type": "boolean",
                "description": (
                    "Include each row's 'output' field — the hook's print() lines, plus the full "
                    "traceback on a failed run. Off by default: 'output' is untruncated and can "
                    "run to hundreds of thousands of characters per row. Narrow with hook/"
                    "annotation and a small max_results before turning this on."
                ),
            },
            "include_run_log": {
                "type": "boolean",
                "description": (
                    "For job-hook rows, fetch the run log (GET /hooks/runs/<uuid>/logs) and "
                    "attach it as 'run_log' [{timestamp, log_level, details}]. A long log is "
                    f"returned as its first {_RUN_LOG_HEAD} and last {_RUN_LOG_TAIL} lines, "
                    "with 'run_log_total' and 'run_log_omitted'. One extra request per job row, "
                    f"at most {_RUN_LOG_MAX_ROWS} rows. Off by default."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_hook_logs(request_id, arguments):
    max_results = min(arguments.get("max_results", 20), 200)
    params = [("page_size", min(max_results, 100))]
    for key in ("hook", "annotation", "queue", "status", "log_level",
                "timestamp_after", "timestamp_before"):
        if key in arguments:
            params.append((key, arguments[key]))
    pick_fields = _HOOK_LOG_FIELDS
    if arguments.get("include_output"):
        pick_fields = _HOOK_LOG_FIELDS + ("output",)
    _rossum_list(
        request_id, "/api/v1/hooks/logs", params,
        max_results=max_results, pick_fields=pick_fields,
        post_process=_attach_run_logs if arguments.get("include_run_log") else None,
    )


def _attach_run_logs(results, payload, base_url):
    """Attach each job run's log to its row(s): one fetch per distinct run uuid,
    at most _RUN_LOG_MAX_ROWS runs."""
    uuids = list(dict.fromkeys(r["uuid"] for r in results
                               if r.get("hook_type") == "job" and r.get("uuid")))
    fetched = {u: _fetch_run_log(base_url, u) for u in uuids[:_RUN_LOG_MAX_ROWS]}
    for row in results:
        if row.get("uuid") in fetched:
            row.update(fetched[row["uuid"]])
    if len(uuids) > _RUN_LOG_MAX_ROWS:
        payload["run_log_note"] = (
            f"run_log attached to the first {_RUN_LOG_MAX_ROWS} of {len(uuids)} job runs; "
            "narrow with hook / timestamp filters to see the others."
        )


def _run_log_page(url):
    """(lines, pagination, error) for one run-log page; never raises or emits."""
    status, body = _http_request_status(url, timeout=_RUN_LOG_TIMEOUT_S)
    if status == 200 and isinstance(body, dict):
        return body.get("results") or [], body.get("pagination") or {}, None
    label = f"HTTP {status}" if status is not None else "Error"
    return [], {}, f"{label}: {str(body)[:200]}"


def _fetch_run_log(base_url, uuid):
    """Fields to merge into the row: run_log (+ run_log_total / run_log_omitted when
    trimmed) and/or run_log_error. A long log keeps its first _RUN_LOG_HEAD and last
    _RUN_LOG_TAIL lines — the failure reason is last."""
    url = f"{base_url}/api/v1/hooks/runs/{uuid}/logs?page_size={_RUN_LOG_PAGE_SIZE}"
    first, pagination, error = _run_log_page(url)
    if error:
        return {"run_log_error": error}
    total = pagination.get("total") or len(first)
    total_pages = pagination.get("total_pages") or -(-total // _RUN_LOG_PAGE_SIZE) or 1
    out = {}
    lines = first
    if total_pages > 1:
        tail, _, error = _run_log_page(f"{url}&page={total_pages}")
        if not error and len(tail) < _RUN_LOG_TAIL:
            if total_pages == 2:
                tail = first + tail
            else:
                prev, _, error = _run_log_page(f"{url}&page={total_pages - 1}")
                tail = prev + tail
        if error:
            out["run_log_error"] = f"tail of the log not fetched — {error}"
        lines = first[:_RUN_LOG_HEAD] + tail[-_RUN_LOG_TAIL:]
        out["run_log_total"] = total
        out["run_log_omitted"] = total - len(lines)
    out["run_log"] = [{k: line.get(k) for k in _RUN_LOG_FIELDS} for line in lines]
    return out


@_tool(
    "rossum_list_annotations",
    "Lists annotations in a queue. Annotations represent documents being processed. "
    "Use this to find annotation IDs for rossum_get_annotation_content.",
    {
        "type": "object",
        "required": ["queue"],
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Queue ID to list annotations from.",
            },
            "status": {
                "type": "string",
                "description": (
                    "Filter by status: 'to_review', 'reviewing', 'confirmed', "
                    "'rejected', 'exporting', 'exported', 'failed_export', "
                    "'postponed', 'deleted', 'purged', 'split', 'importing'."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum annotations to return (default: 50, max: 500).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_annotations(request_id, arguments):
    max_results = min(arguments.get("max_results", 50), 500)
    params = [("page_size", min(max_results, 100)), ("queue", arguments["queue"])]
    if "status" in arguments:
        params.append(("status", arguments["status"]))
    _rossum_list(
        request_id, "/api/v1/annotations", params,
        max_results=max_results, pick_fields=_ANNOTATION_FIELDS,
    )


@_tool(
    "rossum_search_annotations",
    "Search annotations across queues with flexible filtering. More powerful than "
    "rossum_list_annotations: supports cross-queue search (no required queue), "
    "date ranges, ordering, and workspace filtering. Use this to find specific "
    "documents by status, date, or across multiple queues. "
    "Use rossum_get_annotation_content to retrieve extracted data for a specific result.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID. Omit to search across all queues.",
            },
            "status": {
                "type": "string",
                "description": (
                    "Filter by status: 'to_review', 'reviewing', 'confirmed', "
                    "'rejected', 'exporting', 'exported', 'failed_export', "
                    "'postponed', 'deleted', 'purged', 'split', 'importing'."
                ),
            },
            "workspace": {
                "type": "integer",
                "description": "Filter by workspace ID.",
            },
            "labels": {
                "type": "integer",
                "description": (
                    "Filter by label ID. Returns only annotations that have this "
                    "label assigned. Useful for checking whether a label is in "
                    "active use (max_results=1 is enough to confirm presence)."
                ),
            },
            "created_at_after": {
                "type": "string",
                "description": "Filter: created after this ISO 8601 date (e.g. '2024-01-01T00:00:00Z').",
            },
            "created_at_before": {
                "type": "string",
                "description": "Filter: created before this ISO 8601 date.",
            },
            "ordering": {
                "type": "string",
                "description": (
                    "Sort order. Use field name for ascending, prefix with '-' for "
                    "descending (e.g. '-created_at', 'modified_at')."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum annotations to return (default: 50, max: 500).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_search_annotations(request_id, arguments):
    max_results = min(int(arguments.get("max_results", 50)), 500)
    page_size = min(max_results, 100)

    params = [("page_size", page_size)]
    for key in ("queue", "status", "workspace", "labels"):
        if key in arguments:
            params.append((key, arguments[key]))
    if "created_at_after" in arguments:
        params.append(("created_at_after", arguments["created_at_after"]))
    if "created_at_before" in arguments:
        params.append(("created_at_before", arguments["created_at_before"]))
    if "ordering" in arguments:
        params.append(("ordering", arguments["ordering"]))

    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return

    result = _paginate(
        request_id, f"{base_url}/api/v1/annotations?{urlencode(params)}",
        max_results=max_results, pick_fields=_ANNOTATION_FIELDS,
    )
    if result is not None:
        results, api_total = result
        tool_result(request_id, json.dumps({
            "total": api_total,
            "returned": len(results),
            "results": results,
        }, indent=2))


# POST endpoint, but a pure read (no mutation) -> annotated _READ_ONLY so it does
# not trigger a write-permission prompt. The HTTP verb is POST only because the
# search body (a MongoDB-subset filter) is too rich for a GET query string.
@_tool(
    "rossum_search_annotations_advanced",
    "Content- and field-value search over annotations via POST /annotations/search. "
    "Far more powerful than rossum_search_annotations (which only filters by "
    "queue/status/label/date): match on extracted field values, annotation metadata, "
    "and full text. Read-only despite being a POST. "
    "Use `query` for a structured MongoDB-subset filter (expressions are ANDed): "
    "meta fields like {\"status\": {\"$eq\": \"exported\"}} or "
    "{\"queue\": {\"$in\": [\"<queue url>\"]}}, and content fields keyed "
    "\"field.<schema_id>.<string|number|date>\", e.g. "
    "{\"field.vendor_name.string\": {\"$eq\": \"ACME corp\"}}. Operators: "
    "$eq $ne $gt $lt $gte $lte $in $nin $startsWith $anyTokenStartsWith "
    "$containsPrefixes $emptyOrMissing. Use `query_string` for full-text prefix "
    "search across datapoint values (min 2 chars). `queue`/`queues` are a "
    "convenience that scopes to those queue IDs. NOTE: the search index is "
    "eventually consistent — a just-changed annotation may take a few seconds to appear.",
    {
        "type": "object",
        "properties": {
            "query": {
                "type": "object",
                "description": (
                    "MongoDB-subset filter object. Either a bare clause "
                    "(e.g. {\"status\": {\"$eq\": \"to_review\"}}) or {\"$and\": [clauses]}. "
                    "Content fields use the key \"field.<schema_id>.<string|number|date>\"."
                ),
            },
            "query_string": {
                "type": "string",
                "description": "Full-text prefix search over datapoint values (min 2 characters).",
            },
            "queue": {
                "type": "integer",
                "description": "Convenience: scope results to this queue ID.",
            },
            "queues": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Convenience: scope results to these queue IDs.",
            },
            "ordering": {
                "type": "string",
                "description": (
                    "Sort order. Field name ascending; prefix '-' for descending "
                    "(e.g. '-created_at'). Content fields: 'field.<schema_id>.<format>'."
                ),
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum annotations to return (default: 50, max: 500).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_search_annotations_advanced(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    clause_error = _search_clause_error(arguments.get("query"))
    if clause_error:
        tool_result(request_id, clause_error, is_error=True)
        return
    max_results = min(int(arguments.get("max_results", 50)), 500)
    page_size = min(max_results, 100)
    body = _build_search_query(
        base=base_url,
        query=arguments.get("query"),
        query_string=arguments.get("query_string"),
        queue=arguments.get("queue"),
        queues=arguments.get("queues"),
    )
    params = [("page_size", page_size)]
    if "ordering" in arguments:
        params.append(("ordering", arguments["ordering"]))
    url = f"{base_url}/api/v1/annotations/search?{urlencode(params)}"
    result = _paginate_search(request_id, url, body, max_results=max_results)
    if result is not None:
        results, api_total = result
        tool_result(request_id, json.dumps({
            "total": api_total,
            "returned": len(results),
            "results": results,
        }, indent=2))


def _filter_content_tree(nodes, wanted):
    """Prune a raw content tree to the datapoints whose schema_id is in *wanted*.

    Keeps the raw node shape (ids, category, content, ...) so the result still feeds
    content operations. A section / tuple survives only if a descendant matched; a
    multivalue or tuple whose own schema_id is wanted is kept whole. Returns
    (pruned_nodes, set_of_schema_ids_that_matched).
    """
    matched = set()

    def prune(node):
        if not isinstance(node, dict):
            return None
        schema_id = node.get("schema_id")
        if schema_id in wanted:
            matched.add(schema_id)
            return node
        children = node.get("children")
        if node.get("category") == "datapoint" or not isinstance(children, list):
            return None
        kept = [c for c in (prune(child) for child in children) if c is not None]
        if not kept:
            return None
        return {**node, "children": kept}

    pruned = [n for n in (prune(node) for node in nodes or ()) if n is not None]
    return pruned, matched


@_tool(
    "rossum_get_annotation_content",
    "Retrieves the raw extracted data (content) of a single annotation: sections containing "
    "datapoints and multivalues (tables), with datapoint ids. A full tree is often 400 KB+ "
    "and overflows to a saved file — pass schema_ids to get only the datapoints you need. "
    "If a result was saved to a file anyway, read it with jq on that file, e.g. "
    "jq '[.. | objects | select(.category==\"datapoint\" and .schema_id==\"currency\") "
    "| .content.value]' <file>; never re-fetch it with an ad-hoc HTTP script (that puts the "
    "token on disk). For a compact value-only view use rossum_get_annotation with fields.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID.",
            },
            "schema_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": (
                    "Optional. Return only datapoints with these schema_ids, in their raw "
                    "shape (ids included). A multivalue or tuple schema_id returns that whole "
                    "table / row; a cell schema_id returns that column on every row. Sections "
                    "and rows with no match are dropped. The response adds "
                    "'unmatched_schema_ids' so a typo is visible."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_annotation_content(request_id, arguments):
    schema_ids = arguments.get("schema_ids")
    if not schema_ids:
        _rossum_get(request_id, f"/api/v1/annotations/{arguments['annotation_id']}/content")
        return
    wanted = set(schema_ids)

    def render(result):
        if isinstance(result, dict):
            key = "content" if "content" in result else "results"
            tree = result.get(key)
        else:
            key, tree = "content", result
        pruned, matched = _filter_content_tree(tree if isinstance(tree, list) else [], wanted)
        tool_result(request_id, json.dumps({
            key: pruned,
            "unmatched_schema_ids": sorted(wanted - matched),
        }, indent=2))

    _rossum_get(request_id, f"/api/v1/annotations/{arguments['annotation_id']}/content",
                format_result=render)


@_tool(
    "rossum_list_queues",
    "Lists all queues in the Rossum organization. Queues are the core processing unit — "
    "each represents a document intake pipeline with its own schema and hooks. Each result "
    "includes the extraction binding triple (engine / dedicated_engine / generic_engine): "
    "a non-null 'engine' means a custom engine is bound and schema fields follow engine "
    "binding rules (see rossum-reference → Extraction Engines).",
    {
        "type": "object",
        "properties": {
            "workspace": {
                "type": "integer",
                "description": "Filter by workspace ID.",
            },
            "status": {
                "type": "string",
                "description": "Filter by status: 'active', 'inactive', or 'deletion_requested'.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_queues(request_id, arguments):
    params = [("page_size", 100)]
    if "workspace" in arguments:
        params.append(("workspace", arguments["workspace"]))
    if "status" in arguments:
        params.append(("status", arguments["status"]))
    _rossum_list(request_id, "/api/v1/queues", params, pick_fields=_QUEUE_FIELDS)


@_tool(
    "rossum_get_queue",
    "Retrieves full details of a single queue including inbox, connector, locale, "
    "and all configuration. Use rossum_list_queues first to find queue IDs.",
    {
        "type": "object",
        "required": ["queue_id"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "The queue ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_queue(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/queues/{arguments['queue_id']}")


@_tool(
    "rossum_create_queue_from_template",
    "Provisions a self-contained queue from a Rossum queue template — creates the queue PLUS a "
    "fresh schema and inbox in one call, and in the default next-generation mode also a fresh "
    "extraction engine (with legacy=true or an explicit engine_id the engine is shared instead; "
    "the schema and inbox are always fresh). This is the fastest way to spin up a throwaway test "
    "queue; tear it down with rossum_delete_queue (cascade removes the created schema/inbox/"
    "engine too, leaving shared engines alone). Known-good "
    "template_name values: 'EU Demo Template', 'Tax Invoice EU Demo Template', 'Tax Invoice US "
    "Demo Template', 'Tax Invoice UK Demo Template' (an invalid name returns the 400 '...is not "
    "a valid choice' so probing is cheap). Returns the full new queue object — note its schema/"
    "inbox/engine URLs. This is a write operation.",
    {
        "type": "object",
        "required": ["name", "template_name", "workspace_id"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Display name for the new queue.",
            },
            "template_name": {
                "type": "string",
                "description": "Queue template to instantiate (e.g. 'EU Demo Template').",
            },
            "workspace_id": {
                "type": "integer",
                "description": "Workspace ID to place the queue in.",
            },
            "include_documents": {
                "type": "boolean",
                "description": "Copy the template's demo documents into the queue (default false).",
            },
            "engine_id": {
                "type": "integer",
                "description": "Attach this existing engine instead of creating a new one. "
                               "NOTE: rossum_delete_queue's cascade only removes an engine no "
                               "other queue references, so a shared engine passed here is safe.",
            },
            "legacy": {
                "type": "boolean",
                "description": "Create the queue with legacy engines (default false). In legacy "
                               "mode NO fresh engine is created — the queue binds the org's "
                               "shared generic engine (engine stays null), which "
                               "rossum_delete_queue's cascade correctly leaves alone.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_queue_from_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "name": arguments["name"],
        "template_name": arguments["template_name"],
        "workspace": _resource_url(base_url, "workspaces", arguments["workspace_id"]),
        # Required by the live API despite being documented optional.
        "include_documents": arguments.get("include_documents", False),
    }
    if "engine_id" in arguments:
        body["engine"] = _resource_url(base_url, "engines", arguments["engine_id"])
    query = "?legacy=true" if arguments.get("legacy") else ""
    _rossum_post(request_id, f"/api/v1/queues/from_template{query}", body)


@_tool(
    "rossum_duplicate_queue",
    "Clones an existing queue within its workspace. The copy gets a DEEP COPY of the source "
    "schema and a fresh inbox, but SHARES the source's extraction engine — so deleting the "
    "clone later (rossum_delete_queue cascade) removes its schema/inbox without touching the "
    "source queue. The copy_* switches all default to true; pass false to skip copying that "
    "aspect. Documents/annotations are never copied. Returns the full new queue object. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["queue_id", "name"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "ID of the queue to duplicate.",
            },
            "name": {
                "type": "string",
                "description": "Display name for the duplicated queue.",
            },
            "copy_extensions_settings": {
                "type": "boolean",
                "description": "Copy hook attachments (default true).",
            },
            "copy_email_settings": {
                "type": "boolean",
                "description": "Copy email notification settings (default true).",
            },
            "copy_delete_recommendations": {
                "type": "boolean",
                "description": "Copy delete recommendations (default true).",
            },
            "copy_automation_settings": {
                "type": "boolean",
                "description": "Copy automation level, automation settings and automation_enabled (default true).",
            },
            "copy_permissions": {
                "type": "boolean",
                "description": "Copy users and memberships (default true).",
            },
            "copy_rules_and_actions": {
                "type": "boolean",
                "description": "Copy business rules (default true).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_duplicate_queue(request_id, arguments):
    body = {"name": arguments["name"]}
    for key in ("copy_extensions_settings", "copy_email_settings",
                "copy_delete_recommendations", "copy_automation_settings",
                "copy_permissions", "copy_rules_and_actions"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_post(request_id, f"/api/v1/queues/{arguments['queue_id']}/duplicate", body)


@_tool(
    "rossum_patch_queue",
    "Updates an existing queue. Only provide the fields you want to change — unspecified fields "
    "are left untouched. Covers rename, automation settings (automation_enabled/automation_level/"
    "default_score_threshold), UI settings, session/locale/retention knobs, workflow bindings, "
    "and re-pointing references (workspace/schema/hooks/users/engine). For converting a queue to "
    "a custom extraction engine follow the queue-engine-binding skill — the bind has ordering "
    "constraints beyond a bare engine patch. This is a write operation.",
    {
        "type": "object",
        "required": ["queue_id"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "The queue ID to update.",
            },
            "name": {
                "type": "string",
                "description": "New display name (max 255 characters).",
            },
            "automation_enabled": {
                "type": "boolean",
                "description": "Toggle automation on/off.",
            },
            "automation_level": {
                "type": "string",
                "enum": ["never", "confident", "always"],
                "description": "Automation level: 'always' auto-exports error-free documents, "
                               "'confident' additionally requires all fields above the confidence "
                               "threshold, 'never' disables auto-export.",
            },
            "default_score_threshold": {
                "type": "number",
                "description": "AI-confidence threshold used to auto-validate field content (0-1).",
            },
            "locale": {
                "type": "string",
                "description": "Typical originating region of documents, locale format (e.g. 'en_GB', 'auto').",
            },
            "session_timeout": {
                "type": "string",
                "description": "Time before a 'reviewing' annotation returns to 'to_review' (e.g. '01:00:00').",
            },
            "use_confirmed_state": {
                "type": "boolean",
                "description": "When true, confirming transitions annotations to 'confirmed' instead of 'exporting'.",
            },
            "document_lifetime": {
                "type": ["string", "null"],
                "description": "Data-retention period after which annotations are purged, "
                               "'[DD] [HH:[MM:]]ss' (e.g. '90 00:00:00'); null disables.",
            },
            "training_enabled": {
                "type": "boolean",
                "description": "Whether annotations from this queue train the engine.",
            },
            "settings": {
                "type": "object",
                "description": "Queue UI settings object. Replaces the whole settings blob — "
                               "read-modify-write via rossum_get_queue to change one key.",
            },
            "metadata": {
                "type": "object",
                "description": "Client-data metadata object (replaces the whole object).",
            },
            "rir_params": {
                "type": ["string", "null"],
                "description": "Extra AI Core Engine URL parameters (e.g. 'effective_page_count=2').",
            },
            "workflows": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Approval-workflow bindings, list of {url, priority} objects (replaces the full list).",
            },
            "workspace_id": {
                "type": "integer",
                "description": "Move the queue to this workspace.",
            },
            "schema_id": {
                "type": "integer",
                "description": "Point the queue at this schema.",
            },
            "hook_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace attached hooks (full list, not additive).",
            },
            "user_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace associated users (full list, not additive).",
            },
            "engine_id": {
                "type": ["integer", "null"],
                "description": "Bind this extraction engine. An explicit null only clears the "
                               "engine field — a full revert to the generic engine requires "
                               "generic_engine in the same PATCH plus schema restoration; follow "
                               "the queue-engine-binding skill for the conversion/revert flow.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_queue(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {}
    for key in ("name", "automation_enabled", "automation_level", "default_score_threshold",
                "locale", "session_timeout", "use_confirmed_state", "document_lifetime",
                "training_enabled", "settings", "metadata", "rir_params", "workflows"):
        if key in arguments:
            body[key] = arguments[key]
    if "workspace_id" in arguments:
        body["workspace"] = _resource_url(base_url, "workspaces", arguments["workspace_id"])
    if "schema_id" in arguments:
        body["schema"] = _resource_url(base_url, "schemas", arguments["schema_id"])
    if "hook_ids" in arguments:
        body["hooks"] = _resource_urls(base_url, "hooks", arguments["hook_ids"])
    if "user_ids" in arguments:
        body["users"] = _resource_urls(base_url, "users", arguments["user_ids"])
    if "engine_id" in arguments:
        engine_id = arguments["engine_id"]
        body["engine"] = None if engine_id is None else _resource_url(base_url, "engines", engine_id)
    _rossum_patch(request_id, f"/api/v1/queues/{arguments['queue_id']}", body)


def _delete_cascade_dep(url, dep_id):
    """DELETE an already-orphan-checked cascade dependency and classify the outcome.

    Uses _http_request_silent: cleanup is best-effort and must never emit a
    tool_result mid-cascade, its 30s timeout suits the retry loop, and only the
    status code matters (the 400/409 settling classification needs no body). A
    400/409 means the async queue deletion hasn't settled server-side yet (e.g. the
    engine's 'engine_attached_to_queues_waiting_for_deletion') — retry once after a
    beat, then report it as settling rather than a hard failure.
    """
    status = _http_request_silent(url, method="DELETE")
    if status in (400, 409):
        time.sleep(3)
        status = _http_request_silent(url, method="DELETE")
    if status is not None and 200 <= status < 300:
        return {"id": dep_id, "result": "deleted"}
    if status == 404:
        return {"id": dep_id, "result": "already_gone"}
    if status in (400, 409):
        return {"id": dep_id, "result": f"skipped (HTTP {status} — the queue's async "
                                        "deletion is still settling server-side; retry "
                                        "deleting this object later)"}
    return {"id": dep_id, "result": f"skipped (DELETE failed: HTTP {status})"}


def _cascade_delete_dependency(base_url, resource, dep_id, deleted_queue_id):
    """Delete a queue dependency (schema/inbox) once its owning queue is gone.

    Only deletes when no other queue references it. Sharedness is re-read from the
    LIST endpoint (?id=) rather than the retrieve: the schemas list serializer omits
    the potentially huge 'content' tree, and a zero-hit list doubles as the
    already-gone check. The just-deleted queue is ignored if the back-reference list
    hasn't caught up with the deletion yet. Returns a result dict for the tool
    response. Rossum auto-removes the inbox with the queue on current API versions,
    so 'already_gone' is a normal outcome, not an error.
    """
    status, payload = _http_request_status(f"{base_url}/api/v1/{resource}?id={dep_id}")
    if status is None or not (200 <= status < 300) or not isinstance(payload, dict):
        return {"id": dep_id, "result": f"skipped (could not re-read: HTTP {status})"}
    results = payload.get("results", [])
    if not results:
        return {"id": dep_id, "result": "already_gone"}
    sharers = [_url_to_id(q) for q in (results[0].get("queues") or [])
               if _url_to_id(q) != deleted_queue_id]
    if sharers:
        return {"id": dep_id, "result": "skipped_shared", "queues": sharers}
    return _delete_cascade_dep(_resource_url(base_url, resource, dep_id), dep_id)


@_tool(
    "rossum_delete_queue",
    "Deletes a queue immediately (skips the 24h grace window via ?delete_after=0), polls until "
    "the queue is really gone, then — with cascade=true (default) — also deletes the queue's now-"
    "orphaned dependencies: its schema, inbox, and extraction engine. Each dependency is only "
    "removed when NO other queue references it (shared ones are reported as skipped_shared); the "
    "API auto-removes the inbox with the queue, the schema and engine would otherwise be left "
    "orphaned. If the queue deletion does not complete within poll_timeout the cascade is NOT "
    "attempted and the tool reports the still-pending state. Returns a JSON report of what was "
    "actually deleted. All annotations in the queue are destroyed with it — this is a destructive "
    "operation that cannot be undone. NEVER on production queues.",
    {
        "type": "object",
        "required": ["queue_id"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "The queue ID to delete.",
            },
            "cascade": {
                "type": "boolean",
                "description": "Also delete the queue's schema, inbox, and engine when this queue "
                               "was their sole reference (default true).",
            },
            "poll_timeout": {
                "type": "integer",
                "description": "Seconds to wait for the async queue deletion to complete (default 30).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_queue(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    queue_id = arguments["queue_id"]
    cascade = arguments.get("cascade", True)
    queue_url = _resource_url(base_url, "queues", queue_id)

    schema_id = inbox_id = engine_id = None
    if cascade:
        # Capture dependency references before the queue disappears.
        queue = _http_request(request_id, queue_url)
        if queue is None:
            return
        schema_id = _url_to_id(queue.get("schema"))
        inbox_id = _url_to_id(queue.get("inbox"))
        engine_id = _url_to_id(queue.get("engine"))

    status = _http_request(request_id, f"{base_url}/api/v1/queues/{queue_id}?delete_after=0",
                           method="DELETE", parse_json=False)
    if status is None:
        return

    gone = _poll_until(
        lambda: {"code": _http_request_silent(queue_url)},
        lambda r: r["code"] == 404,
        timeout=int(arguments.get("poll_timeout", 30)),
        interval=2,
    )
    result = {"queue_id": queue_id, "delete_accepted": f"HTTP {status}"}
    if gone is None or gone["code"] != 404:
        result["queue_deleted"] = False
        result["note"] = ("Deletion accepted but the queue still exists after the poll "
                          "timeout; cascade was NOT attempted. Re-run rossum_delete_queue "
                          "once GET /queues/{id} returns 404.")
        tool_result(request_id, json.dumps(result, indent=2))
        return
    result["queue_deleted"] = True

    if cascade:
        if schema_id is not None:
            result["schema"] = _cascade_delete_dependency(
                base_url, "schemas", schema_id, queue_id)
        if inbox_id is not None:
            result["inbox"] = _cascade_delete_dependency(
                base_url, "inboxes", inbox_id, queue_id)
        if engine_id is not None:
            # Engines have no back-reference list; a queues-by-engine filter tells
            # us whether any other queue still uses it. Fail closed: an unreadable
            # or total-less response skips the delete rather than assuming 0 users.
            status_q, payload = _http_request_status(
                f"{base_url}/api/v1/queues?engine={engine_id}&page_size=100")
            total = (payload.get("pagination", {}).get("total")
                     if status_q is not None and 200 <= status_q < 300
                     and isinstance(payload, dict) else None)
            if total is None:
                result["engine"] = {"id": engine_id,
                                    "result": f"skipped (could not check usage: HTTP {status_q})"}
            else:
                # Ignore the just-deleted queue if the filter still counts it.
                listed = [q.get("id") for q in payload.get("results", [])]
                others = total - (1 if queue_id in listed else 0)
                if others > 0:
                    result["engine"] = {"id": engine_id, "result": "skipped_shared",
                                        "queues_still_using_it": others}
                else:
                    # Internal cascade step, not a tool surface (like the schema/inbox
                    # deletes above) — the engine URL is built outside the HTTP call so
                    # the coverage scanner doesn't register DELETE /engines as covered.
                    engine_url = _resource_url(base_url, "engines", engine_id)
                    result["engine"] = _delete_cascade_dep(engine_url, engine_id)
    tool_result(request_id, json.dumps(result, indent=2))


def _cache_automation_payload(queue_id, kind, payload):
    """Write a full automation payload to .rossum-cache/automation/queue_<id>_<kind>.json.

    Returns the CWD-relative path string, or None on failure. Best-effort —
    failures must not break the response.
    """
    try:
        import os
        cache_dir = os.path.join(os.getcwd(), ".rossum-cache", "automation")
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, f"queue_{queue_id}_{kind}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        try:
            return os.path.relpath(path, os.getcwd())
        except ValueError:
            return path
    except OSError:
        return None


_EXAMPLE_IDS_KEPT = 5


def _compact_automation_blockers(blockers, *, keep_example_ids):
    """Project document_blockers items; truncate the up-to-50-ID example lists."""
    compacted = []
    for item in blockers or ():
        ids = item.get("example_annotation_ids") or []
        row = {
            "blocker": item.get("blocker"),
            "granularity": item.get("granularity"),
            "document_count": item.get("document_count"),
        }
        if keep_example_ids:
            row["example_annotation_ids"] = ids[:_EXAMPLE_IDS_KEPT]
            row["example_annotation_count"] = len(ids)
        compacted.append(row)
    return compacted


def _automation_insights_digest(payload):
    """Compact digest of an automation_insights payload: totals, window, blockers,
    per-field statistics — without raw example-ID lists or full timeseries."""
    timeseries = payload.get("document_automation_timeseries") or []
    digest = {
        "document_automation_rate": payload.get("document_automation_rate"),
        "document_touchless_rate": payload.get("document_touchless_rate"),
        "is_aurora_queue": payload.get("is_aurora_queue"),
        "window": {
            "start": timeseries[0]["date"] if timeseries else None,
            "end": timeseries[-1]["date"] if timeseries else None,
            "days": len(timeseries),
            "total_documents": sum(
                (d.get("automated_count") or 0) + (d.get("non_automated_count") or 0)
                for d in timeseries
            ),
            "automated_documents": sum(d.get("automated_count") or 0 for d in timeseries),
            "touchless_documents": sum(d.get("touchless_count") or 0 for d in timeseries),
        },
        "document_blockers": _compact_automation_blockers(
            payload.get("document_blockers"), keep_example_ids=True
        ),
    }
    fields = []
    for stat in payload.get("datapoint_statistics") or ():
        fields.append({
            "schema_id": stat.get("schema_id"),
            "confidence_threshold": stat.get("confidence_threshold"),
            "estimated_error_rate": stat.get("estimated_error_rate"),
            "is_quality_estimate": stat.get("is_quality_estimate"),
            "blocked_document_counts": stat.get("blocked_document_counts"),
            "blockers": _compact_automation_blockers(
                stat.get("blockers"), keep_example_ids=False
            ),
        })
    fields.sort(
        key=lambda f: -sum((f.get("blocked_document_counts") or {}).values())
    )
    digest["datapoint_statistics"] = fields
    error_ts = payload.get("estimated_error_rate_timeseries") or []
    digest["estimated_error_rate_timeseries_points"] = len(error_ts)
    if error_ts:
        digest["estimated_error_rate_latest"] = error_ts[-1]
    return digest


@_tool(
    "rossum_get_automation_insights",
    "Retrieves queue-level automation analytics: automation/touchless rates, a per-day "
    "automation timeseries, document-level blockers with example annotation IDs, and "
    "per-field (datapoint) statistics with confidence thresholds and estimated error "
    "rates. Available on every queue; empty queues return zeroed data. By default "
    "returns a compact digest and caches the full payload to "
    ".rossum-cache/automation/ for follow-up analysis.",
    {
        "type": "object",
        "required": ["queue_id"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "The queue ID.",
            },
            "summary": {
                "type": "boolean",
                "description": "When true (default), return a compact digest (truncated "
                "example-ID lists, summarized timeseries) and cache the full payload to "
                ".rossum-cache/automation/. When false, return the full raw payload.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_automation_insights(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    queue_id = arguments["queue_id"]
    payload = _http_request(
        request_id, f"{base_url}/api/v1/queues/{queue_id}/automation_insights"
    )
    if payload is None:
        return
    if arguments.get("summary") is False:
        tool_result(request_id, json.dumps(payload, indent=2))
        return
    digest = _automation_insights_digest(payload)
    cache_path = _cache_automation_payload(queue_id, "insights", payload)
    if cache_path:
        digest["full_payload_cache"] = cache_path
    tool_result(request_id, json.dumps(digest, indent=2))


@_tool(
    "rossum_get_automation_projections",
    "Simulates automation at recalibrated confidence thresholds for a queue (POST "
    "automation_projections). Returns baseline + projected scenarios with automation "
    "rates, estimated error rates, and per-field thresholds. Never errors on "
    "unavailability: returns {available: false, status_code, reason} when the endpoint "
    "is missing, forbidden, or has no projection scenarios (queues without enough "
    "reviewed documents return HTTP 200 with an empty projections list). Full payload "
    "is cached to .rossum-cache/automation/ when available.",
    {
        "type": "object",
        "required": ["queue_id"],
        "properties": {
            "queue_id": {
                "type": "integer",
                "description": "The queue ID.",
            },
            "fields": {
                "type": "array",
                "description": "Optional per-field error-rate constraints for the "
                "simulation. Each entry sets the maximum acceptable estimated error "
                "rate for one field. Defaults to [] (server picks scenarios).",
                "items": {
                    "type": "object",
                    "required": ["error_rate_limit"],
                    "properties": {
                        "schema_id": {
                            "type": "string",
                            "description": "Schema field ID the limit applies to.",
                        },
                        "error_rate_limit": {
                            "type": "number",
                            "description": "Maximum acceptable estimated error rate "
                            "(e.g. 0.01 for 1%).",
                        },
                    },
                    "additionalProperties": False,
                },
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_automation_projections(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    queue_id = arguments["queue_id"]
    status, body = _http_request_status(
        f"{base_url}/api/v1/queues/{queue_id}/automation_projections",
        method="POST",
        body={"fields": arguments.get("fields") or []},
    )
    if status != 200:
        tool_result(
            request_id,
            json.dumps(
                {"available": False, "status_code": status, "reason": body}, indent=2
            ),
        )
        return
    if not isinstance(body, dict):
        tool_result(
            request_id,
            json.dumps(
                {
                    "available": False,
                    "status_code": 200,
                    "reason": "malformed response: expected a JSON object, got "
                    f"{type(body).__name__}",
                },
                indent=2,
            ),
        )
        return
    projections = body.get("projections") or []
    if not projections:
        tool_result(
            request_id,
            json.dumps(
                {
                    "available": False,
                    "status_code": 200,
                    "reason": "no projection scenarios returned — the queue does not "
                    "have enough reviewed documents for a simulation",
                    "total_document_count": body.get("total_document_count"),
                    "used_document_count": body.get("used_document_count"),
                },
                indent=2,
            ),
        )
        return
    baseline = body.get("baseline") or {}
    response = {
        "available": True,
        "total_document_count": body.get("total_document_count"),
        "used_document_count": body.get("used_document_count"),
        "baseline": {
            "document_automation_rate": baseline.get("document_automation_rate"),
            "estimated_error_rate": baseline.get("estimated_error_rate"),
            "document_touchless_rate": baseline.get("document_touchless_rate"),
        },
        "projections": [
            {
                "document_automation_rate": p.get("document_automation_rate"),
                "estimated_error_rate": p.get("estimated_error_rate"),
                "document_touchless_rate": p.get("document_touchless_rate"),
                "field_count": len(p.get("datapoint_statistics") or ()),
            }
            for p in projections
        ],
    }
    cache_path = _cache_automation_payload(queue_id, "projections", body)
    if cache_path:
        response["full_payload_cache"] = cache_path
    tool_result(request_id, json.dumps(response, indent=2))


@_tool(
    "rossum_list_hooks",
    "Lists all hooks (extensions) in the Rossum organization. Hooks are serverless functions "
    "or webhook endpoints triggered by queue events.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID — return only hooks attached to this queue.",
            },
            "active": {
                "type": "boolean",
                "description": "Filter by active status.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_hooks(request_id, arguments):
    params = [("page_size", 100)]
    if "queue" in arguments:
        params.append(("queue", arguments["queue"]))
    if "active" in arguments:
        params.append(("active", "true" if arguments["active"] else "false"))
    _rossum_list(request_id, "/api/v1/hooks", params, pick_fields=_HOOK_FIELDS)


@_tool(
    "rossum_get_hook",
    "Retrieves full details of a single hook (extension) including its code, URL, settings, "
    "secrets key names, and configuration. Use rossum_list_hooks first to find hook IDs. "
    "hook.settings (the UI's 'Configuration') is where MDH matching, Request Processor and "
    "business-rules configs live, and the largest run to tens of thousands of tokens — pass "
    "out_file_path to write the WHOLE hook object to a local file and get back only an envelope "
    "(id, name, type, active, events, queue_ids, modified_at, settings_keys, settings_sha256, "
    "code_sha256/code_characters for function hooks, written_to, characters). The file is "
    "directly usable as settings_file_path for rossum_patch_hook / rossum_create_hook (only its "
    "'settings' is sent from it) and has the shape of a prd2 hook.json, but not its bytes: the "
    "API returns settings keys sorted by length then bytes (jsonb) rather than prd2's order, and "
    "this tool writes ensure_ascii=False with a trailing newline where prd2 writes "
    "ensure_ascii=True with none. Do not point out_file_path at a prd2 tree: even a hook.json "
    "that is currently in sync with the remote parses equal, so the write is NOT refused — it "
    "rewrites the file with this tool's serialisation, dirtying git and making the next prd2 "
    "push re-push the hook. Write to a scratch path instead. Separately, the tool REFUSES to "
    "overwrite an existing file whose PARSED content differs (unsaved edits or remote drift — it "
    "cannot tell which: pass another path or delete it) — that guard is about content drift, not "
    "the prd2 serialisation case above. modified_at changes on every write, so re-fetching to the "
    "SAME path right after a patch refuses as 'differs' too. Without out_file_path "
    "the full object is returned inline as before.",
    {
        "type": "object",
        "required": ["hook_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The hook ID.",
            },
            "out_file_path": {
                "type": "string",
                "description": "Local path to write the full hook object to (parent directories "
                               "are created). When given, the response is an envelope instead of "
                               "the hook; settings and code stay in the file.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_hook(request_id, arguments):
    out_file_path = arguments.get("out_file_path")
    if out_file_path is None:
        _rossum_get(request_id, f"/api/v1/hooks/{arguments['hook_id']}")
        return

    def emit(hook):
        try:
            characters = _write_json_file(out_file_path, hook)
        except _FileInputError as exc:
            tool_result(request_id, str(exc), is_error=True)
            return
        except OSError as exc:
            tool_result(request_id, f"Could not write {out_file_path!r}: {exc}", is_error=True)
            return
        settings = hook.get("settings") if isinstance(hook.get("settings"), dict) else {}
        code = (hook.get("config") or {}).get("code")
        envelope = {
            "id": hook.get("id"),
            "name": hook.get("name"),
            "type": hook.get("type"),
            "active": hook.get("active"),
            "events": hook.get("events"),
            "queue_ids": [_url_to_id(q) for q in hook.get("queues") or []],
            "modified_at": hook.get("modified_at"),
            "settings_keys": len(settings),
            "settings_sha256": _canonical_sha256(settings),
        }
        if isinstance(code, str):
            envelope["code_sha256"] = _code_digest(code)["sha256"]
            envelope["code_characters"] = len(code)
        envelope["written_to"] = out_file_path
        envelope["characters"] = characters
        tool_result(request_id, json.dumps(envelope, indent=2))

    _rossum_get(request_id, f"/api/v1/hooks/{arguments['hook_id']}", format_result=emit)


# Shared between rossum_create_hook and rossum_patch_hook: the secrets_schema
# convention is identical on both, and the no-values invariant is enforced in
# both handlers via _reject_secret_values.
_NO_SECRET_VALUES_DOC = (
    "Deliberately accepts NO secret VALUES (a 'secrets' argument is rejected) — credential values "
    "must never enter model context as tool inputs; declare key names via secrets_schema and let a "
    "human enter the values in the UI Secrets editor."
)

_SECRETS_SCHEMA_DOC = (
    "JSON Schema declaring the hook's expected secret KEY NAMES (never values). The API validates "
    "the shape (HTTP 400 otherwise): top-level keys are limited to type/properties/"
    "additionalProperties ($schema and required are rejected), every declared property must be type "
    "string, and additionalProperties is required — either false (fixed keys: one property per key "
    "the code reads from payload['secrets'], each {\"type\": \"string\", \"minLength\": 1, "
    "\"description\": \"<what the key is>\"}; the default for agent-created hooks) or "
    "{\"type\": \"string\"} (open string map — use for hooks whose code writes its own secrets at "
    "runtime, e.g. Request Processor OAuth token caching, where a closed schema would reject the "
    "cache writes). Secret writes are validated against it: with additionalProperties false, "
    "undeclared keys and (with minLength) empty values are rejected. The UI Secrets editor uses "
    "declared keys to prefill '{\"<key>\": \"__change_me__\"}' instead of an empty {} (API-side, "
    "GET /hooks/{id}/secrets_keys stays [] until a human saves values). Existing hooks may carry "
    "shapes that predate this validation (e.g. $schema/required) — normalize before re-submitting "
    "one. Secret VALUES are entered by a human in the UI — never through this tool. "
    "CANNOT BE CLEARED: the API rejects null ('This field may not be null.') and {} ('type' is a "
    "required property), so the field can never be made absent again — and Rossum auto-populates "
    "the open map {\"type\": \"object\", \"additionalProperties\": {\"type\": \"string\"}} on every "
    "hook create, including creates that send no secrets_schema at all. To clean up a hook that "
    "carries the open map but reads no secrets, PATCH the closed empty schema "
    "{\"type\": \"object\", \"additionalProperties\": false} — that is the canonical "
    "'this hook takes no secrets' value, and it is accepted."
)


_CODE_FILE_PATH_DOC = (
    "Path (absolute, or relative to the server's CWD) to a local file holding the hook's Python "
    "source. Use INSTEAD of config.code: a real function hook runs to tens of KB, and reproducing "
    "that source verbatim into a tool call is both expensive and unverifiable — one dropped line "
    "silently corrupts a live hook. The file is read server-side as UTF-8 text (so CRLF is "
    "normalised to LF, and the reported digest covers that decoded text, not the file's raw "
    "bytes). Supplying both this and config.code is an error; the other config keys you pass are "
    "preserved. Note the API strips surrounding whitespace from stored hook code, so a trailing "
    "newline is expected not to survive — that is not a failed write."
)


_SETTINGS_FILE_PATH_DOC = (
    "Path (absolute, or relative to the server's CWD) to a local JSON file holding the hook's "
    "settings. Use INSTEAD of inline settings for anything but a small object: MDH matching and "
    "Request Processor configurations run to thousands of lines, and reproducing them verbatim "
    "into a tool call is expensive and unverifiable. The file is either the settings object "
    "itself, or a whole hook object carrying a 'settings' key (what rossum_get_hook out_file_path "
    "writes, or a prd2 hook.json) — recognised by the presence of other hook fields (id, type, "
    "events, config, …); a file with ONLY a 'settings' key is refused as ambiguous. From a whole-"
    "hook file only 'settings' is sent; every other key is reported back as ignored_keys, so the "
    "file's code, queues or events never leak into this write. Supplying both this and settings "
    "is an error. A file resolving to {} is refused because the API accepts {} and WIPES the "
    "field — pass settings: {} inline if that is really the intent. Reading a prd2 tree's "
    "hook.json is fine OUTSIDE a prd2 push flow; inside a prd2 project the change should go "
    "through prd2 push."
)


# Shared between rossum_create_hook and rossum_patch_hook: _emit_hook_write_result gives
# both the same response shape, keyed off whether code and/or settings were sent.
_HOOK_WRITE_RESPONSE_DOC = (
    "Response shape depends on what was sent: a write that carries code and/or settings "
    "returns {\"hook\": {...}, \"code_integrity\"?: {...}, \"settings_integrity\"?: {...}} — "
    "read 'id' from inside \"hook\", not top-level. settings is stripped from that nested hook "
    "object only when the write carried settings, because only then does settings_integrity "
    "prove what landed; a code-only write still echoes the hook's full stored settings. A write "
    "that carried neither returns the bare hook object unwrapped, with 'id' top-level as usual."
)


# --- JSON object fields to/from local files (schema content and hook settings) ---
# A 2xx does not prove the bytes landed, and the two fields fail differently, so
# neither can be checked by plain equality. Schema content really does normalise on
# write — the API injects default keys and silently drops unknown ones. Hook settings
# does NOT: it is measured to be stored verbatim, and an invalid settings object is
# rejected with an HTTP 400, not silently corrected — there the same machinery instead
# licenses stripping a settings echo that can run to tens of thousands of tokens. Either
# way the right check is the same: "everything sent is present and equal in what
# landed", with the API's own additions (if any) reported separately. Canonical JSON is
# used only for hashing.


def _canonical_sha256(obj):
    """sha256 of canonical JSON (sorted keys, no whitespace) — stable across key order."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json_integrity(sent, landed, *, root="content"):
    """Structural sent-vs-landed comparison of two parsed JSON values.

    dropped  — paths present in `sent` but absent in `landed` (the API discarded them)
    changed  — paths whose value differs; a list-length mismatch is reported once at the
               list's path and not recursed into. When the mismatch is between two
               containers (e.g. a list vs a dict at the same path), the entry carries
               each side's type and size instead of inlining the sub-trees — a caller
               most needs this branch to stay small exactly when the mismatch is big.
    injected_defaults — keys present only in `landed`, counted by key name. Normal for
               schema content (the API adds defaults such as rir_field_names /
               default_value); NOT expected for hook settings, which the API stores
               verbatim — there it is a signal, not noise (see _settings_integrity).
    verified — no dropped and no changed. Injected keys do NOT fail verification.
    """
    dropped, changed, injected = [], [], {}

    def walk(s, l, path):
        if isinstance(s, dict) and isinstance(l, dict):
            for key, value in s.items():
                if key not in l:
                    dropped.append(f"{path}.{key}")
                else:
                    walk(value, l[key], f"{path}.{key}")
            for key in l:
                if key not in s:
                    injected[key] = injected.get(key, 0) + 1
        elif isinstance(s, list) and isinstance(l, list):
            if len(s) != len(l):
                changed.append({"path": path, "sent_length": len(s), "landed_length": len(l)})
            else:
                for i, (a, b) in enumerate(zip(s, l)):
                    walk(a, b, f"{path}[{i}]")
        elif s != l:
            if isinstance(s, (dict, list)) or isinstance(l, (dict, list)):
                changed.append(
                    {
                        "path": path,
                        "sent_type": type(s).__name__,
                        "sent_size": len(s) if isinstance(s, (dict, list)) else None,
                        "landed_type": type(l).__name__,
                        "landed_size": len(l) if isinstance(l, (dict, list)) else None,
                    }
                )
            else:
                changed.append({"path": path, "sent": s, "landed": l})

    walk(sent, landed, root)
    out = {
        "verified": not dropped and not changed,
        "sent_sha256": _canonical_sha256(sent),
        "landed_sha256": _canonical_sha256(landed),
    }
    if injected:
        out["injected_defaults"] = injected
    if dropped:
        out["dropped"] = dropped
    if changed:
        out["changed"] = changed
    return out


class _FileInputError(ValueError):
    """A local-file input the caller must fix. The message is user-facing."""


def _read_json_file_strict(path):
    """Read and parse a local JSON file for a field loader.

    utf-8-sig so a UTF-8 BOM (common from Windows editors) is stripped transparently; a
    key repeated within one JSON object is rejected instead of silently keeping the last
    occurrence per the JSON spec. Raises _FileInputError with a user-facing message;
    never touches the network.
    """
    import os

    if not os.path.isfile(path):
        raise _FileInputError(f"File not found: {path}")
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError as exc:
        raise _FileInputError(f"Could not read {path!r}: {exc}") from exc

    def _reject_duplicate_keys(pairs):
        seen = set()
        for k, _v in pairs:
            if k in seen:
                raise _FileInputError(
                    f"{path}: duplicate key {k!r} in a JSON object — the JSON spec keeps "
                    "only the last occurrence silently, which can hide a copy-paste slip; "
                    "fix the file and remove the repeat."
                )
            seen.add(k)
        return dict(pairs)

    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except _FileInputError:
        raise
    except ValueError as exc:
        raise _FileInputError(f"{path} is not valid JSON: {exc}") from exc


def _load_json_field(path, key):
    """Read `key` from a local JSON file that is either a bare JSON array or a wrapper
    object carrying that array under `key`.

    Returns (value, ignored_keys, file_id). A bare JSON array is the value itself (file_id
    is None). A JSON object yields obj[key] — which must be a JSON array — plus every other
    top-level key in file order, so the caller can report what the file carried that will
    NOT be sent (e.g. a prd2 schema.json's id/url/queues/name/metadata) — and the object's
    own top-level 'id' (or None if it has none), so a caller can flag a file that was pulled
    from a different object than the one being written. Raises _FileInputError with a
    user-facing message; never touches the network.

    List-only by design: `isinstance(data, bare_type)` is checked before the whole-object
    branch, which is unambiguous only when the bare value is a list — a bare-object field
    (e.g. future hook settings) would match a wrapper object on the FIRST branch and never
    reach the key lookup, silently returning the whole wrapper with no warning. Don't
    re-add a `bare_type=dict` flag to reuse this helper for such a field; give it its own
    disambiguation rule (e.g. a required marker key, or a caller-supplied predicate)
    instead.
    """
    data = _read_json_file_strict(path)

    if isinstance(data, list):
        return data, [], None
    if isinstance(data, dict):
        if key not in data:
            raise _FileInputError(
                f"{path} is a JSON object without a {key!r} key (keys found: "
                f"{', '.join(map(repr, data))}). Pass the bare {key} value or the whole object."
            )
        if not isinstance(data[key], list):
            raise _FileInputError(
                f"{path}: {key!r} must be a JSON array, got {type(data[key]).__name__}."
            )
        return data[key], [k for k in data if k != key], data.get("id")
    raise _FileInputError(
        f"{path} must contain a JSON array or an object with a {key!r} key, "
        f"got {type(data).__name__}."
    )


# Top-level keys a hook object carries and a settings object does not (measured across
# 833 real non-empty settings objects: none contained any of them). Tuple, not set, so the
# first four double as the examples quoted in the refusal message.
_HOOK_OBJECT_KEYS = ("id", "type", "events", "config", "name", "url", "queues", "active",
                     "description", "sideload", "settings_schema", "secrets_schema", "metadata")


def _load_json_dict_field(path, key, *, wrapper_markers):
    """Read `key` — a JSON OBJECT — from a local file that is either that object itself
    or a wrapper object carrying it under `key`.

    The dict-valued sibling of _load_json_field. Both shapes are JSON objects, so the
    wrapper is recognised by structure, not type: a file is a wrapper iff it has `key` AND
    at least one `wrapper_markers` key (for hooks: id / type / events / config / …). The
    rule is symmetric and refuses to guess in either direction: a file WITH `key` and NO
    marker is refused as ambiguous — it could be a wrapper stripped to one field or a bare
    value that happens to contain `key` — and a file WITHOUT `key` but WITH two or more markers
    is refused too, because that shape is a whole object of the wrapper's kind (a hook) that
    simply has no `key`, not the bare value. (A settings object can legitimately carry one
    incidental key that shares a hook field name, like 'metadata'.) Only a file with neither `key`
    nor any marker, or with one marker but no `key`, is accepted as the bare value. Guessing
    instead of refusing is the failure mode that got `bare_type=dict` removed from _load_json_field:
    a wrong guess silently sends the wrong object.

    Returns (value, ignored_keys, file_id) as _load_json_field does: `ignored_keys` are
    the wrapper's other top-level keys in file order (so the caller can report what will
    NOT be sent), `file_id` the wrapper's own 'id' or None. Raises _FileInputError; never
    touches the network.
    """
    data = _read_json_file_strict(path)
    if not isinstance(data, dict):
        raise _FileInputError(
            f"{path} must contain a JSON object — the {key} object itself, or a whole hook "
            f"object with a {key!r} key — got {type(data).__name__}."
        )
    if key not in data:
        found = [k for k in wrapper_markers if k in data]
        if len(found) >= 2:
            examples = ", ".join(found)
            raise _FileInputError(
                f"{path} looks like a whole hook object (it has {examples}) but has no "
                f"{key!r} key, so it cannot be the {key} object either. If the hook has no "
                f"{key}, pass {key} inline; otherwise point at a file that carries {key!r}."
            )
        return data, [], None
    if not any(k in data for k in wrapper_markers):
        examples = ", ".join(wrapper_markers[:4])
        raise _FileInputError(
            f"{path} has a top-level {key!r} key but none of the other hook fields "
            f"({examples}, …), so it cannot be told apart from a {key} object that happens to "
            f"contain a {key!r} key. If it is a whole hook, keep its other fields; if it is the "
            f"{key} object itself, either pass it inline or wrap it as "
            f'{{"type": "function", "{key}": {{...}}}} so the wrapper is unambiguous.'
        )
    if not isinstance(data[key], dict):
        raise _FileInputError(
            f"{path}: {key!r} must be a JSON object, got {type(data[key]).__name__}."
        )
    return data[key], [k for k in data if k != key], data.get("id")


def _count_datapoints(nodes):
    """Count category=='datapoint' nodes in a schema content tree.

    A multivalue's `children` is a single tuple object, not a list — normalise it.
    `nodes` is caller-controlled (it can come straight from a local JSON file), so
    anything that is not a list or a dict — including a string, which Python would
    otherwise iterate character-by-character — contributes 0 rather than raising or
    silently miscounting.
    """
    if isinstance(nodes, dict):
        nodes = [nodes]
    elif not isinstance(nodes, list):
        return 0
    count = 0
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("category") == "datapoint":
            count += 1
        count += _count_datapoints(node.get("children"))
    return count


def _write_json_file(path, obj):
    """Write `obj` as editable JSON: indent=2, API key order (NOT sorted), UTF-8 as-is.

    Unlike the .rossum-cache/ dumps this file is an edit buffer, so it must stay
    readable and diffable against a prd2 schema.json — hence no sort_keys. Refuses to
    overwrite a file whose parsed content differs (unsaved local edits, or the remote
    moved since it was pulled — indistinguishable here); an identical file is rewritten.
    The existing-file check reads with utf-8-sig so a UTF-8 BOM does not make an
    identical file look different. Returns the number of characters written. Raises
    _FileInputError on the refusal and OSError on a write failure.
    """
    import os

    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as fh:
                existing = json.load(fh)
        except (OSError, ValueError):
            existing = object()  # unparseable counts as different
        if existing != obj:
            raise _FileInputError(
                f"Refusing to overwrite {path}: it exists and differs from the remote object. "
                "Either it holds unsaved local edits, or the remote changed since it was "
                "pulled — this tool cannot tell which. Pass another path or delete the file."
            )
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    text = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return len(text)


def _resolve_schema_content(request_id, arguments, *, require):
    """Fold `content_file_path` into a schema tool's `content`.

    Returns (content, source, ignored_keys, file_id, ok). `source` is "inline" or "file"
    (None when this call carries no content), `ignored_keys` lists top-level keys a
    whole-object file carried that will NOT be sent, `file_id` is that whole-object file's
    own top-level 'id' (None for a bare-array file, an inline call, or no content at all —
    it is never inferred as the schema_id being acted on, only surfaced so a caller can
    flag a mismatch), and ok=False means an error was already emitted. `require=True`
    enforces exactly one of content / content_file_path. Every error here fires before any
    HTTP call. A file resolving to [] is refused: the API accepts [] and empties the
    schema — pass content: [] inline when that is really the intent. An explicit
    `content: null` is also refused here rather than sent through: without this check it
    is indistinguishable from content being omitted, so a caller's null is silently
    dropped instead of reaching the API's own "may not be null" error.
    """
    if "content" in arguments and arguments["content"] is None:
        tool_result(
            request_id,
            "content: null is not a valid schema tree and was not sent. Omitting content "
            "entirely leaves the schema's content unchanged; pass content: [] (inline) if "
            "you mean to empty the schema.",
            is_error=True,
        )
        return None, None, [], None, False
    inline = arguments.get("content")
    path = arguments.get("content_file_path")
    if inline is not None and path is not None:
        tool_result(
            request_id,
            "Provide either content or content_file_path, not both — they set the same field "
            "and the intended source is ambiguous.",
            is_error=True,
        )
        return None, None, [], None, False
    if path is None:
        if inline is None and require:
            tool_result(
                request_id,
                "Provide exactly one of content (inline) or content_file_path (a local file "
                "holding the bare content array or the whole schema object).",
                is_error=True,
            )
            return None, None, [], None, False
        return inline, ("inline" if inline is not None else None), [], None, True
    try:
        content, ignored, file_id = _load_json_field(path, "content")
    except _FileInputError as exc:
        tool_result(request_id, str(exc), is_error=True)
        return None, None, [], None, False
    if not content:
        tool_result(
            request_id,
            f"{path} resolves to an empty content list. The API accepts [] — validate passes "
            "it and patch EMPTIES the schema — so a file is refused. Pass content: [] inline "
            "if that is really the intent.",
            is_error=True,
        )
        return None, None, [], None, False
    return content, "file", ignored, file_id, True


def _emit_schema_write_result(request_id, result, sent_content, *, ignored_keys,
                               file_id=None, schema_id=None):
    """Emit a schema PATCH response with a structural readback of the content that landed.

    Measured behaviour this encodes: an already-normalised tree round-trips exactly; the
    API injects defaults (rir_field_names, default_value, section icon) — reported, not
    failed; unknown keys are silently DROPPED and validate does not catch them — reported
    as verified:false. The echoed schema has `content` stripped (returning it would defeat
    the file path). verified:false is NOT is_error: the write landed, and a retry would
    land the same way.

    `file_id` is the content file's own top-level 'id' (from a whole-object file), and
    `schema_id` is the schema actually being patched. schema_id is NEVER inferred from
    file_id — _resolve_schema_content already refuses that — but when file_id is an int
    and differs from schema_id, that is surfaced here as content_integrity.file_id plus a
    warning note: verified:true proves the sent content landed intact, not that it was the
    right schema's content to send.
    """
    schema = {k: v for k, v in result.items() if k != "content"}
    landed = result.get("content")
    if isinstance(landed, list):
        integrity = _json_integrity(sent_content, landed)
        integrity["sent_datapoints"] = _count_datapoints(sent_content)
        integrity["landed_datapoints"] = _count_datapoints(landed)
    else:
        integrity = {
            "verified": False,
            "sent_sha256": _canonical_sha256(sent_content),
            "landed_sha256": None,
            "sent_datapoints": _count_datapoints(sent_content),
            "landed_datapoints": None,
        }
    if ignored_keys:
        integrity["ignored_keys"] = ignored_keys
    notes = []
    if not integrity["verified"]:
        notes.append(
            "The schema WAS updated, but what landed is not what was sent — do NOT retry, the "
            "same content would land the same way. The API silently drops keys it does not know "
            "and rossum_validate_schema does not catch them: check 'dropped' and 'changed', fix "
            "the content, and patch again. If landed_sha256 is null the response carried no "
            "content list at all — re-read the schema with rossum_get_schema before assuming "
            "anything about what is stored."
        )
    elif integrity.get("injected_defaults"):
        notes.append(
            "Content landed intact. The API added default keys (listed in injected_defaults); "
            "this is normal."
        )
    if isinstance(file_id, int) and file_id != schema_id:
        integrity["file_id"] = file_id
        notes.append(
            f"The content file's own id ({file_id}) differs from the schema_id being patched "
            f"({schema_id}) — this looks like a file pulled from a different schema, so the "
            "content sent may not be the tree you meant to send."
        )
    if notes:
        integrity["note"] = " ".join(notes)
    tool_result(request_id, json.dumps(
        {"schema": schema, "content_integrity": integrity}, indent=2))


def _resolve_hook_code(request_id, arguments):
    """Fold `code_file_path` into the hook config.

    Returns (config, code, ok). `config` is the config dict to send (None when the
    caller passed none and no file), `code` is the source that will land (None when
    this write does not touch code), and ok=False means an error was already emitted.
    """
    import os

    config = arguments.get("config")
    code_file_path = arguments.get("code_file_path")

    if code_file_path is not None:
        if config is not None and "code" in config:
            tool_result(
                request_id,
                "Provide either config.code or code_file_path, not both — they set the same "
                "field and the intended source is ambiguous.",
                is_error=True,
            )
            return None, None, False
        if not os.path.isfile(code_file_path):
            tool_result(request_id, f"Code file not found: {code_file_path}", is_error=True)
            return None, None, False
        try:
            with open(code_file_path, encoding="utf-8") as fh:
                code = fh.read()
        except OSError as exc:
            tool_result(
                request_id,
                f"Could not read code_file_path {code_file_path!r}: {exc}",
                is_error=True,
            )
            return None, None, False
        config = dict(config or {})
        config["code"] = code

    code = config.get("code") if isinstance(config, dict) else None
    return config, code, True


def _resolve_hook_settings(request_id, arguments):
    """Fold `settings_file_path` into a hook tool's `settings`.

    Returns (settings, source, ignored_keys, file_id, ok) — the same 5-tuple as
    _resolve_schema_content. `source` is "inline" / "file" / None (this call carries no
    settings); `ignored_keys` are the top-level keys a whole-hook file carried that will
    NOT be sent; `file_id` is that file's own 'id' (None otherwise) — only surfaced so a
    caller can flag a file pulled from a different hook, never used as the hook_id;
    ok=False means an error was already emitted. Every error fires before any HTTP call.

    Measured behaviour this guards: `settings: {}` is accepted and WIPES the field, so a
    file resolving to {} is refused (pass {} inline when that is the intent). `settings:
    null` is a 400 upstream; it is intercepted here because it is otherwise indistinguishable
    from settings being omitted, and the local message says what to do instead. The
    mutual-exclusion check runs BEFORE the null-specific one: `settings: null` alongside a
    `settings_file_path` is the caller supplying both, so it gets the both-given error, not
    the null-specific message (which would otherwise misdirect and skip the file entirely).
    """
    has_settings_key = "settings" in arguments
    settings_is_null = has_settings_key and arguments["settings"] is None
    inline = arguments.get("settings")
    path = arguments.get("settings_file_path")
    if path is not None and (inline is not None or settings_is_null):
        tool_result(
            request_id,
            "Provide either settings or settings_file_path, not both — they set the same field "
            "and the intended source is ambiguous.",
            is_error=True,
        )
        return None, None, [], None, False
    if settings_is_null:
        tool_result(
            request_id,
            "settings: null is not a valid settings object and was not sent. Pass settings: {} "
            "inline if you mean to clear settings.",
            is_error=True,
        )
        return None, None, [], None, False
    if path is None:
        return inline, ("inline" if inline is not None else None), [], None, True
    try:
        settings, ignored, file_id = _load_json_dict_field(
            path, "settings", wrapper_markers=_HOOK_OBJECT_KEYS)
    except _FileInputError as exc:
        tool_result(request_id, str(exc), is_error=True)
        return None, None, [], None, False
    if not settings:
        tool_result(
            request_id,
            f"{path} resolves to an empty settings object. The API accepts {{}} and WIPES the "
            "hook's settings, so a file is refused. Pass settings: {} inline if that is really "
            "the intent.",
            is_error=True,
        )
        return None, None, [], None, False
    return settings, "file", ignored, file_id, True


def _code_digest(code):
    """sha256 + character count of hook source, so a caller can assert what it sent."""
    return {
        "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
        "characters": len(code),
    }


def _code_integrity(result, sent_code, *, created):
    """code_integrity block for a hook write that carried code; returns (block, is_error).

    A 2xx does not prove the bytes landed, so the response's config.code is compared with
    what was sent. The API strips surrounding whitespace from hook code, so the comparison
    is on stripped text — a raw comparison would flag every source file that ends in a
    newline and drown a genuine corruption in false alarms. A mismatch is is_error only on
    patch: on create the hook exists and retry-on-error mints duplicates, so the note names
    the id and says not to retry.
    """
    landed = (result.get("config") or {}).get("code")
    landed_text = landed if isinstance(landed, str) else None
    integrity = {
        "verified": landed_text is not None and landed_text.strip() == sent_code.strip(),
        "sent_sha256": _code_digest(sent_code)["sha256"],
        "sent_characters": len(sent_code),
        "landed_sha256": (
            hashlib.sha256(landed_text.encode("utf-8")).hexdigest()
            if landed_text is not None else None
        ),
        "landed_characters": len(landed_text) if landed_text is not None else None,
    }
    if integrity["verified"]:
        if landed_text != sent_code:
            integrity["note"] = (
                "Code landed intact. The stored copy differs only in surrounding whitespace, "
                "which the API strips."
            )
        return integrity, False
    hook_id = result.get("id")
    if created:
        integrity["note"] = (
            f"The hook WAS created (id {hook_id}) — do NOT retry this call, that would create a "
            f"second hook. But the code it came back with is not what was sent. Inspect it with "
            f"rossum_get_hook({hook_id}) and fix it with rossum_patch_hook before relying on it."
        )
        return integrity, False
    integrity["note"] = (
        "The hook returned by the API does not carry the code that was sent (difference is not "
        "just surrounding whitespace). The write reported success but the bytes did not land "
        "intact — re-read the hook with rossum_get_hook before relying on it."
    )
    return integrity, True


def _settings_integrity(sent, landed, *, ignored_keys=(), file_id=None, hook_id=None,
                        created=False):
    """settings_integrity block: structural readback of the settings that landed.

    Measured live on a throwaway hook: settings is stored as an opaque JSON object — it
    round-trips deep-equal with no injected keys and no silent drops, is validated
    server-side against the hook's settings_schema (a violation is a 400, never a silent
    change), and comes back key-REORDERED on later reads (Postgres jsonb: length, then
    bytes) — so the comparison is structural and the hashes canonical. Its job is
    therefore not to catch silent corruption, which the API does not do here, but to
    license stripping a settings echo that can run to tens of thousands of tokens from
    the response, and to stay honest if the API ever starts normalising.

    Never is_error: the write landed and a retry would land identically. `file_id` (a
    whole-hook file's own id) is flagged only on patch, when it differs from the hook
    being written — on create, building a hook from another hook's file is a clone.
    """
    if isinstance(landed, dict):
        integrity = _json_integrity(sent, landed, root="settings")
        integrity["landed_keys"] = len(landed)
    else:
        integrity = {
            "verified": False,
            "sent_sha256": _canonical_sha256(sent),
            "landed_sha256": None,
            "landed_keys": None,
        }
    integrity["sent_keys"] = len(sent) if isinstance(sent, dict) else None
    if ignored_keys:
        integrity["ignored_keys"] = list(ignored_keys)
    notes = []
    if integrity["verified"] and integrity.get("injected_defaults"):
        notes.append(
            "Settings landed, but the API returned key(s) that were not sent (see "
            "'injected_defaults') — that is NOT expected for hook settings, which are "
            "normally stored verbatim. Re-read the hook with rossum_get_hook before relying "
            "on this being exactly what you sent."
        )
    elif integrity["verified"]:
        notes.append("Settings landed intact.")
    elif integrity["landed_sha256"] is None:
        notes.append(
            "The response carried no settings object at all, so what landed could not be "
            "checked — re-read the hook with rossum_get_hook before relying on it."
        )
    elif created:
        notes.append(
            f"The hook WAS created (id {hook_id}) — do NOT retry this call, that would create a "
            "second hook. But the settings it came back with are not what was sent: check "
            "'dropped' and 'changed', inspect with rossum_get_hook and fix with rossum_patch_hook."
        )
    else:
        notes.append(
            "The hook WAS updated, but the settings that landed are not what was sent — do NOT "
            "retry, the same object would land the same way. Check 'dropped' and 'changed', fix "
            "the settings, and patch again."
        )
    if not created and isinstance(file_id, int) and file_id != hook_id:
        integrity["file_id"] = file_id
        notes.append(
            f"The settings file's own id ({file_id}) differs from the hook being patched "
            f"({hook_id}) — this looks like a file pulled from a different hook, so the settings "
            "sent may not be the object you meant to send."
        )
    integrity["note"] = " ".join(notes)
    return integrity


def _emit_hook_write_result(request_id, result, sent_code, *, created=False,
                            sent_settings=None, settings_ignored_keys=(),
                            settings_file_id=None, hook_id=None):
    """Emit a hook create/patch response, verifying what actually landed.

    Two independent readbacks — measured: a settings write never disturbs config.code and
    vice versa, so the blocks never disagree about the same bytes:
      code_integrity      when the write carried code (see _code_integrity);
      settings_integrity  when the write carried settings (see _settings_integrity) — the
                          echoed hook then has `settings` STRIPPED, because returning it
                          would defeat settings_file_path and the readback proves what landed.
    A write that carried neither returns the bare hook object, unchanged from before. A
    write that did not carry settings keeps them in the echo: stripping is licensed by
    the readback, and there is none.

    `created` marks the non-idempotent create path: a mismatch there is never is_error,
    because the hook exists and a caller that retries on error mints duplicates. Only a
    code mismatch on patch is is_error (unchanged behaviour).
    """
    if sent_code is None and sent_settings is None:
        tool_result(request_id, json.dumps(result, indent=2))
        return
    out = {"hook": result}
    is_error = False
    if sent_code is not None:
        out["code_integrity"], is_error = _code_integrity(result, sent_code, created=created)
    if sent_settings is not None:
        out["hook"] = {k: v for k, v in result.items() if k != "settings"}
        out["settings_integrity"] = _settings_integrity(
            sent_settings, result.get("settings"),
            ignored_keys=settings_ignored_keys, file_id=settings_file_id,
            hook_id=result.get("id") if created else hook_id, created=created)
    tool_result(request_id, json.dumps(out, indent=2), is_error=is_error)


def _reject_secret_values(request_id, arguments):
    """Emit an error and return True if the caller tried to pass secret values.

    The dispatch layer does not validate inputSchema, so without this guard a
    'secrets' argument would be silently dropped and the tool would report
    success — the model would believe credentials were stored.
    """
    if "secrets" not in arguments:
        return False
    tool_result(
        request_id,
        "Refusing 'secrets': secret VALUES must not flow through model context. Declare key "
        "names via secrets_schema; a human enters the values in the UI Secrets editor.",
        is_error=True,
    )
    return True


@_tool(
    "rossum_create_hook",
    "Creates a new hook (extension) in the Rossum organization. Hooks can be serverless functions "
    "(type='function') executed in Python 3.12 or webhooks (type='webhook') that POST to an external URL. "
    "Always set description, and when the hook reads payload['secrets'] also set secrets_schema so the "
    "expected secret key names are declared up front. " + _HOOK_WRITE_RESPONSE_DOC + " " +
    _NO_SECRET_VALUES_DOC + " This is a write operation.",
    {
        "type": "object",
        "required": ["name", "type", "events"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Display name for the hook.",
            },
            "type": {
                "type": "string",
                "description": "Hook type: 'function' (serverless Python 3.12) or 'webhook' (external HTTP endpoint).",
            },
            "events": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Events that trigger this hook. Common values: "
                    "'annotation_content.initialize', 'annotation_content.started', "
                    "'annotation_content.updated', 'annotation_content.confirm', "
                    "'annotation_content.export', 'annotation_content.user_update', "
                    "'email.received', 'invocation.manual'."
                ),
            },
            "config": {
                "type": "object",
                "description": (
                    "Type-specific configuration. "
                    "For function: {\"runtime\": \"python3.12\", \"code\": \"def rossum_hook_request_handler(payload):\\n    return payload\"}. "
                    "For webhook: {\"url\": \"https://example.com/webhook\"}. "
                    "Optional config keys: timeout_s (default 30), retry_count, payload_logging_enabled. "
                    "For anything but a toy function hook, pass the source via code_file_path and "
                    "keep the non-code keys here."
                ),
            },
            "code_file_path": {
                "type": "string",
                "description": _CODE_FILE_PATH_DOC,
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Queue IDs to attach this hook to. Omit to create unattached.",
            },
            "active": {
                "type": "boolean",
                "description": "Whether the hook is active (default: true).",
            },
            "run_after": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Hook IDs that must run before this one (execution ordering).",
            },
            "sideload": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Additional data to include in payloads (e.g. ['schemas']).",
            },
            "token_owner": {
                "type": "integer",
                "description": "User ID whose permissions the hook uses for API calls.",
            },
            "description": {
                "type": "string",
                "description": (
                    "Human-readable description of what the hook does and why it exists. "
                    "Always fill this in when creating a hook."
                ),
            },
            "settings": {
                "type": "object",
                "description": (
                    "Hook settings, available to the hook code as payload['settings'] — non-sensitive "
                    "configuration such as endpoints, queue filters, or mappings. Never put credentials "
                    "here; declare them in secrets_schema instead."
                    " Mutually exclusive with settings_file_path — prefer the file for anything larger "
                    "than a few lines."
                ),
            },
            "settings_file_path": {
                "type": "string",
                "description": _SETTINGS_FILE_PATH_DOC,
            },
            "secrets_schema": {
                "type": "object",
                "description": _SECRETS_SCHEMA_DOC,
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_hook(request_id, arguments):
    if _reject_secret_values(request_id, arguments):
        return
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    config, code, ok = _resolve_hook_code(request_id, arguments)
    if not ok:
        return
    settings, _settings_source, settings_ignored, settings_file_id, ok = _resolve_hook_settings(
        request_id, arguments)
    if not ok:
        return
    if config is None:
        tool_result(request_id, "config is required (or supply code_file_path).", is_error=True)
        return
    # A function hook's config must carry a runtime or the API 400s. code_file_path makes
    # a config-less call schema-valid, so supply the default rather than bouncing it back.
    if arguments["type"] == "function" and "runtime" not in config:
        config = {"runtime": "python3.12", **config}
    body = {
        "name": arguments["name"],
        "type": arguments["type"],
        "events": arguments["events"],
        "config": config,
        "active": arguments.get("active", True),
        "queues": _resource_urls(base_url, "queues", arguments.get("queue_ids", [])),
    }
    if "run_after" in arguments:
        body["run_after"] = _resource_urls(base_url, "hooks", arguments["run_after"])
    if "token_owner" in arguments:
        body["token_owner"] = _resource_url(base_url, "users", arguments['token_owner'])
    for key in ("sideload", "description", "secrets_schema"):
        if key in arguments:
            body[key] = arguments[key]
    if settings is not None:
        body["settings"] = settings
    _rossum_post(request_id, "/api/v1/hooks", body,
                 format_result=lambda r: _emit_hook_write_result(
                     request_id, r, code, created=True, sent_settings=settings,
                     settings_ignored_keys=settings_ignored,
                     settings_file_id=settings_file_id))


@_tool(
    "rossum_create_hook_from_template",
    "Creates a new hook (extension) from a hook template in the templates catalog (the objects under "
    "GET /hook_templates). The template supplies the base type, code/config, events, and settings_schema; "
    "the fields you pass here (name, queues, token_owner, settings, …) are merged on top. The template "
    "also supplies description and secrets_schema — this tool does not accept them; to adjust either "
    "after creation, use rossum_patch_hook. Use "
    "rossum_get with path '/api/v1/hook_templates' to find a template ID. This differs from "
    "rossum_create_hook, which builds a hook from scratch with no template. This is a write operation.",
    {
        "type": "object",
        "required": ["hook_template", "name"],
        "properties": {
            "hook_template": {
                "type": "integer",
                "description": "ID of the hook template to use as a base (see GET /api/v1/hook_templates via rossum_get).",
            },
            "name": {
                "type": "string",
                "description": "Display name for the new hook.",
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Queue IDs to attach the hook to. Omit to create unattached.",
            },
            "token_owner": {
                "type": "integer",
                "description": "User ID whose permissions the hook uses for API calls.",
            },
            "events": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Override the template's event triggers (replaces the full list).",
            },
            "active": {
                "type": "boolean",
                "description": "Whether the hook is active (default follows the template).",
            },
            "settings": {
                "type": "object",
                "description": "Hook settings — fill in the values the template's settings_schema requires.",
            },
            "config": {
                "type": "object",
                "description": "Override the template's config (e.g. webhook url, runtime).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_hook_from_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "hook_template": _resource_url(base_url, "hook_templates", arguments['hook_template']),
        "name": arguments["name"],
        "queues": _resource_urls(base_url, "queues", arguments.get("queue_ids", [])),
    }
    if "token_owner" in arguments:
        body["token_owner"] = _resource_url(base_url, "users", arguments['token_owner'])
    for key in ("events", "active", "settings", "config"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_post(request_id, "/api/v1/hooks/create", body)


@_tool(
    "rossum_duplicate_hook",
    "Clones an existing hook (extension). The copy is always created inactive (active=false), and its "
    "queues are NOT copied unless copy_queues=true — so it is safe to duplicate then tweak before "
    "attaching. Optionally copies secrets and run_after dependencies. Use rossum_patch_hook afterwards "
    "to adjust the clone. This is a write operation.",
    {
        "type": "object",
        "required": ["hook_id", "name"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "ID of the hook to duplicate.",
            },
            "name": {
                "type": "string",
                "description": "Display name for the duplicated hook.",
            },
            "copy_secrets": {
                "type": "boolean",
                "description": "Copy the source hook's secrets into the clone (default: false).",
            },
            "copy_dependencies": {
                "type": "boolean",
                "description": "Copy run_after execution-ordering dependencies (default: false).",
            },
            "copy_queues": {
                "type": "boolean",
                "description": "Attach the clone to the same queues as the source (default: false — clone is unattached).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_duplicate_hook(request_id, arguments):
    hook_id = arguments["hook_id"]
    body = {"name": arguments["name"]}
    for key in ("copy_secrets", "copy_dependencies", "copy_queues"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_post(request_id, f"/api/v1/hooks/{hook_id}/duplicate", body)


@_tool(
    "rossum_delete_hook",
    "Deletes a hook (extension) from the Rossum organization. "
    "This is a destructive operation that cannot be undone.",
    {
        "type": "object",
        "required": ["hook_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The hook ID to delete.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_hook(request_id, arguments):
    _rossum_delete(request_id, f"/api/v1/hooks/{arguments['hook_id']}")


@_tool(
    "rossum_patch_hook",
    "Updates an existing hook (extension). Only provide the fields you want to change — "
    "unspecified fields are left untouched. Object fields differ in PATCH semantics: config is "
    "merged per-key, while settings and secrets_schema each replace the whole object. Use this to "
    "update hook code, toggle active state, change events, or reassign queues without recreating "
    "the hook. For settings of any size pass settings_file_path (the settings object, a "
    "rossum_get_hook out_file_path dump, or a prd2 hook.json) instead of inlining. Every settings "
    "write returns settings_integrity — a structural comparison of what LANDED vs what was sent, "
    "with the settings stripped from the echoed hook: verified:true means the object you sent is "
    "the object now stored (key order may differ — the API returns jsonb order); verified:false "
    "with dropped/changed means the API altered it — inspect and fix, do NOT retry, the same object "
    "lands the same way. settings does NOT silently normalise: a settings_schema violation is the "
    "API's own HTTP 400, returned as-is. verified:true does NOT mean nobody else's work was lost — "
    "settings replaces the stored object wholesale and the API exposes no ETag, so patching from a "
    "stale copy silently discards edits made in between; re-read with rossum_get_hook before "
    "patching a hook others may be editing. " + _HOOK_WRITE_RESPONSE_DOC + " " +
    _NO_SECRET_VALUES_DOC + " This is a write operation.",
    {
        "type": "object",
        "required": ["hook_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The hook ID to update.",
            },
            "name": {
                "type": "string",
                "description": "New display name.",
            },
            "config": {
                "type": "object",
                "description": (
                    "Updated config, merged per-key — include only the keys you want to change "
                    "(e.g. {\"code\": \"...\"} for function hooks; a partial config does not drop "
                    "other keys). A function hook still deploying (status 'pending') rejects "
                    "config patches with HTTP 400 — retry once it is ready. To change the code of "
                    "anything but a toy hook, use code_file_path instead of config.code."
                ),
            },
            "code_file_path": {
                "type": "string",
                "description": _CODE_FILE_PATH_DOC,
            },
            "events": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Updated event triggers (replaces the full list).",
            },
            "active": {
                "type": "boolean",
                "description": "Enable or disable the hook.",
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace attached queues (full list, not additive).",
            },
            "run_after": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace execution ordering dependencies.",
            },
            "sideload": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Updated sideload configuration.",
            },
            "token_owner": {
                "type": "integer",
                "description": "User ID whose permissions the hook uses.",
            },
            "settings": {
                "type": "object",
                "description": (
                    "Updated hook settings. Replaces the whole settings object — "
                    "read-modify-write via rossum_get_hook to change one key."
                    " Mutually exclusive with settings_file_path — prefer the file for anything larger "
                    "than a few lines."
                ),
            },
            "settings_file_path": {
                "type": "string",
                "description": _SETTINGS_FILE_PATH_DOC,
            },
            "description": {
                "type": "string",
                "description": (
                    "Updated human-readable description of what the hook does and why it exists. "
                    "Keep it up to date whenever the hook's behavior changes."
                ),
            },
            "secrets_schema": {
                "type": "object",
                "description": _SECRETS_SCHEMA_DOC + " Replaces the whole schema.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_hook(request_id, arguments):
    if _reject_secret_values(request_id, arguments):
        return
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    config, code, ok = _resolve_hook_code(request_id, arguments)
    if not ok:
        return
    settings, _settings_source, settings_ignored, settings_file_id, ok = _resolve_hook_settings(
        request_id, arguments)
    if not ok:
        return
    hook_id = arguments["hook_id"]
    body = {}
    for key in ("name", "events", "active", "sideload", "description", "secrets_schema"):
        if key in arguments:
            body[key] = arguments[key]
    if settings is not None:
        body["settings"] = settings
    if config is not None:
        body["config"] = config
    if "queue_ids" in arguments:
        body["queues"] = _resource_urls(base_url, "queues", arguments["queue_ids"])
    if "run_after" in arguments:
        body["run_after"] = _resource_urls(base_url, "hooks", arguments["run_after"])
    if "token_owner" in arguments:
        body["token_owner"] = _resource_url(base_url, "users", arguments['token_owner'])
    _rossum_patch(request_id, f"/api/v1/hooks/{hook_id}", body,
                  format_result=lambda r: _emit_hook_write_result(
                      request_id, r, code, sent_settings=settings,
                      settings_ignored_keys=settings_ignored,
                      settings_file_id=settings_file_id, hook_id=hook_id))


# --- Custom Format Templating export-template helpers ---
# These three tools support authoring the legacy "Custom Format Templating" export
# step, whose Jinja2 template lives in settings.export_configs[]. They are the MCP
# side of the render-export-template skill; faithful Jinja2 rendering itself runs in
# that skill's bundled render_export_template.py (the MCP server stays dependency-free).


def _template_text_to_multiline(template_text):
    r"""Split a template string into the file_content_template_multiline array.

    Inverse of extract's "\n".join(...): one array entry per line, a single
    trailing empty line (from a final newline) dropped, and CRLF tolerated, so a
    round-trip extract -> edit -> generate is line-stable.
    """
    lines = [line.rstrip("\r") for line in template_text.split("\n")]
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return lines


@_tool(
    "rossum_extract_export_template",
    "Pulls the Jinja2 template out of a Custom Format Templating export hook so it can be saved "
    "to a local file and edited. Reads settings.export_configs[]: returns the template (joining "
    "file_content_template_multiline with newlines, or the legacy single-string file_content_template), "
    "its export_reference_key, and content_encoding. If the hook has several export_configs and no key "
    "is given, it lists the available keys so you can pick one. Errors clearly if the hook has no "
    "export_configs (e.g. it is a Request Processor, not Custom Format Templating). Read-only.",
    {
        "type": "object",
        "required": ["hook_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The export hook ID. Use rossum_list_hooks / rossum_get_hook to find it.",
            },
            "export_reference_key": {
                "type": "string",
                "description": (
                    "Which export_config to extract, by its export_reference_key. "
                    "Optional when the hook has exactly one export_config; required when it has several."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_extract_export_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    hook_id = arguments["hook_id"]
    hook = _http_request(request_id, _resource_url(base_url, "hooks", hook_id))
    if hook is None:
        return
    configs = (hook.get("settings") or {}).get("export_configs")
    if not configs:
        tool_result(
            request_id,
            f"Hook {hook_id} ('{hook.get('name', '')}') has no settings.export_configs — it is not a "
            "Custom Format Templating export hook. If its settings contain 'stages'/'requests'/'call_api', "
            "it is a Request Processor; use the export-pipeline-reference skill instead.",
            is_error=True,
        )
        return
    key = arguments.get("export_reference_key")
    if key is None:
        if len(configs) == 1:
            cfg = configs[0]
        else:
            keys = [c.get("export_reference_key", f"<index {i}>") for i, c in enumerate(configs)]
            tool_result(
                request_id,
                "Hook has multiple export_configs. Re-call with export_reference_key set to one of: "
                + ", ".join(repr(k) for k in keys),
                is_error=True,
            )
            return
    else:
        matches = [c for c in configs if c.get("export_reference_key") == key]
        if not matches:
            keys = [c.get("export_reference_key") for c in configs]
            tool_result(
                request_id,
                f"No export_config with export_reference_key={key!r}. Available keys: "
                + ", ".join(repr(k) for k in keys),
                is_error=True,
            )
            return
        cfg = matches[0]
    if "file_content_template_multiline" in cfg:
        template = "\n".join(cfg["file_content_template_multiline"])
        source_field = "file_content_template_multiline"
    elif "file_content_template" in cfg:
        template = cfg["file_content_template"]
        source_field = "file_content_template"
    else:
        tool_result(
            request_id,
            f"export_config {cfg.get('export_reference_key')!r} has neither file_content_template_multiline "
            "nor file_content_template — no template content to extract.",
            is_error=True,
        )
        return
    out = {
        "hook_id": hook_id,
        "base_url": base_url,
        "export_reference_key": cfg.get("export_reference_key"),
        "content_encoding": cfg.get("content_encoding"),
        "source_field": source_field,
        "line_count": template.count("\n") + 1,
        "template": template,
    }
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_generate_export_settings",
    "Turns a local Jinja2 export template back into the settings.export_configs JSON block that a Custom "
    "Format Templating hook expects. Splits the template into file_content_template_multiline (one array "
    "entry per line) and wraps it with the given export_reference_key and content_encoding. Provide the "
    "template via template_text or template_path. Returns the JSON block ready to merge into a hook's "
    "settings — it does NOT push anything; apply it with rossum_patch_hook (or prd2 push) after review. "
    "Pure local transform, no API call.",
    {
        "type": "object",
        "required": ["export_reference_key"],
        "properties": {
            "template_text": {
                "type": "string",
                "description": "The template content as a single string (newline-separated). Use this OR template_path.",
            },
            "template_path": {
                "type": "string",
                "description": "Path to a local template file to read. Use this OR template_text.",
            },
            "export_reference_key": {
                "type": "string",
                "description": "The export_reference_key naming this output (must match what the downstream integration expects).",
            },
            "content_encoding": {
                "type": "string",
                "description": "Output encoding (default 'utf-8'). Preserve the hook's existing value unless changing it deliberately.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_generate_export_settings(request_id, arguments):
    template_text = arguments.get("template_text")
    template_path = arguments.get("template_path")
    if template_text is None and template_path is None:
        tool_result(request_id, "Provide either template_text or template_path.", is_error=True)
        return
    if template_text is None:
        try:
            with open(template_path, encoding="utf-8") as fh:
                template_text = fh.read()
        except OSError as exc:
            tool_result(request_id, f"Could not read template_path {template_path!r}: {exc}", is_error=True)
            return
    lines = _template_text_to_multiline(template_text)
    block = {
        "export_configs": [
            {
                "export_reference_key": arguments["export_reference_key"],
                "content_encoding": arguments.get("content_encoding", "utf-8"),
                "file_content_template_multiline": lines,
            }
        ]
    }
    tool_result(request_id, json.dumps(block, indent=2))


@_tool(
    "rossum_generate_export_payload",
    "Generates the export payload an annotation would produce for a Custom Format Templating hook, via "
    "POST /hooks/{id}/generate_payload simulating the export event. Returns the payload JSON (with the "
    "'annotation' content tree) that the render-export-template skill feeds to the local render script to "
    "faithfully preview the template's output. Non-mutating — it only generates a payload, it does not "
    "export or change the annotation. SECURITY: the returned payload includes the hook's "
    "rossum_authorization_token and secrets — treat it as a credential. Write it to a temp file, never "
    "echo it into the conversation, and delete it after rendering.",
    {
        "type": "object",
        "required": ["hook_id", "annotation_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The Custom Format Templating export hook ID.",
            },
            "annotation_id": {
                "type": "integer",
                "description": "The annotation to build the export payload from (use a confirmed/exported sandbox annotation).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_generate_export_payload(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    hook_id = arguments["hook_id"]
    annotation_id = arguments["annotation_id"]
    body = {
        "event": "annotation_content",
        "action": "export",
        "annotation": _resource_url(base_url, "annotations", annotation_id),
        "previous_status": "confirmed",
        "status": "exporting",
    }
    _rossum_post(request_id, f"/api/v1/hooks/{hook_id}/generate_payload", body)


_ANNOTATION_HOOK_EVENTS = {"annotation_content", "annotation_status"}


def _resolve_annotation_url_for_hook(request_id, base_url, hook_id):
    """Find an annotation URL on one of the hook's queues for payload generation.

    Returns the annotation URL, "" if the hook has no usable annotation (caller
    should surface a guidance error), or None if a request failed (error already sent).
    """
    hook = _http_request(request_id, _resource_url(base_url, "hooks", hook_id))
    if hook is None:
        return None
    for queue_url in hook.get("queues") or []:
        params = urlencode([
            ("queue", _url_to_id(queue_url)),
            ("page_size", 1),
            ("status", "to_review,confirmed,exported,importing"),
        ])
        listing = _http_request(request_id, f"{base_url}/api/v1/annotations?{params}")
        if listing is None:
            return None
        results = listing.get("results") or []
        if results:
            return results[0].get("url")
    return ""


# generate_payload embeds the hook's rossum_authorization_token and its secrets, so the
# raw payload is a credential. What a caller debugging a gate needs is the payload's
# *shape and values* ("is annotation.queue actually in here?"), which survives redaction
# — so the inspection paths below redact and become safe to read in-conversation.
# rossum_generate_export_payload deliberately keeps the raw token: the local render
# script has to replay it.
_PAYLOAD_CREDENTIAL_KEYS = {"rossum_authorization_token", "token", "secrets"}


def _redact_payload_credentials(value):
    """Recursively replace credential-bearing keys with a placeholder."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in _PAYLOAD_CREDENTIAL_KEYS and item not in (None, "", {}, []):
                out[key] = "<redacted>"
            else:
                out[key] = _redact_payload_credentials(item)
        return out
    if isinstance(value, list):
        return [_redact_payload_credentials(item) for item in value]
    return value


def _build_generate_payload_body(request_id, base_url, hook_id, arguments):
    """Assemble the POST /hooks/{id}/generate_payload body for an event/action.

    Returns the body dict, or None when the annotation could not be resolved (the
    error result has already been sent).
    """
    body = {"event": arguments["event"], "action": arguments["action"]}
    if arguments["event"] not in _ANNOTATION_HOOK_EVENTS:
        return body
    annotation_id = arguments.get("annotation_id")
    if annotation_id is not None:
        annotation_url = _resource_url(base_url, "annotations", annotation_id)
    else:
        annotation_url = _resolve_annotation_url_for_hook(request_id, base_url, hook_id)
        if annotation_url is None:
            return None
        if not annotation_url:
            tool_result(
                request_id,
                f"Event '{arguments['event']}' needs an annotation, but none were found on hook "
                f"{hook_id}'s queues. Pass annotation_id explicitly (find one via "
                "rossum_list_annotations) or upload a document to one of its queues first.",
                is_error=True,
            )
            return None
    body["annotation"] = annotation_url
    body["status"] = arguments.get("status", "to_review")
    body["previous_status"] = arguments.get("previous_status", "importing")
    return body


_PAYLOAD_SHAPE_DOC = (
    "Use this to answer payload-shape questions from the platform instead of guessing or "
    "hand-building a payload: a hand-built payload can only show that a mechanism COULD "
    "misfire, never that it did. Notably `annotation.queue` is always present and is a URL "
    "string (`.../api/v1/queues/<id>`), never an int — so a queue gate must parse the id out "
    "of it. Full queue objects (name, settings) appear under a top-level `queues[]` array only "
    "when the hook's `sideload` list requests them."
)


@_tool(
    "rossum_generate_hook_payload",
    "Generates the payload the platform would send a hook for a given event/action against a "
    "real annotation, via POST /hooks/{id}/generate_payload — WITHOUT executing the hook. " +
    _PAYLOAD_SHAPE_DOC + " Credentials (rossum_authorization_token, token, secrets) are "
    "redacted, so the result is safe to read directly. Non-mutating. For the export-render "
    "flow that needs the unredacted token, use rossum_generate_export_payload; to also execute "
    "the hook against this payload, use rossum_test_hook.",
    {
        "type": "object",
        "required": ["hook_id", "event", "action"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The hook whose payload shape you want (settings/secrets keys come from it).",
            },
            "event": {
                "type": "string",
                "description": "Event type: 'annotation_content', 'annotation_status', 'email', 'invocation', or 'upload'.",
            },
            "action": {
                "type": "string",
                "description": (
                    "Action for the event. Valid event.action pairs: "
                    "annotation_content.{initialize, started, updated, user_update, confirm, export}, "
                    "annotation_status.changed, upload.created, email.received, "
                    "invocation.{manual, scheduled, interface}."
                ),
            },
            "annotation_id": {
                "type": "integer",
                "description": (
                    "Annotation to build the payload from (for annotation_content / annotation_status "
                    "events). If omitted for those events, one is auto-resolved from the hook's queues."
                ),
            },
            "status": {
                "type": "string",
                "description": "Annotation status in the generated payload (annotation events; default 'to_review').",
            },
            "previous_status": {
                "type": "string",
                "description": "Previous status in the generated payload (annotation events; default 'importing').",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_generate_hook_payload(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    hook_id = arguments["hook_id"]
    body = _build_generate_payload_body(request_id, base_url, hook_id, arguments)
    if body is None:
        return
    payload = _http_request(
        request_id, f"{base_url}/api/v1/hooks/{hook_id}/generate_payload",
        method="POST", body=body,
    )
    if payload is not None:
        tool_result(request_id, json.dumps(_redact_payload_credentials(payload), indent=2))


@_tool(
    "rossum_test_hook",
    "Tests a single hook in isolation: auto-generates a realistic payload for the given event/action "
    "and executes the hook against it — without uploading a document, running the full hook chain, or "
    "mutating any annotation (it is a dry-run). Optionally override the hook's config (e.g. pass "
    "config.code) to try unsaved changes. Returns the hook's response: messages, operations, automation "
    "blockers, or the error/traceback if it raised. The rule analog is the validation pipeline; for an "
    "end-to-end re-fire against a real annotation use rossum_refire_annotation instead. This executes "
    "hook code, which can have side effects (webhook hooks POST externally, function hooks call APIs via "
    "their token_owner), so it is a write operation. Returns {generated_payload, hook_result} by default: "
    "the payload (credentials redacted) shows what the hook actually received, and hook_result's `log` is "
    "positive proof the code ran — the one signal that separates 'the hook ran and skipped' from 'the hook "
    "never ran'. This is the harness of record when hook-log endpoints are unavailable in a deployment.",
    {
        "type": "object",
        "required": ["hook_id", "event", "action"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "The hook ID to test.",
            },
            "event": {
                "type": "string",
                "description": "Event type: 'annotation_content', 'annotation_status', 'email', 'invocation', or 'upload'.",
            },
            "action": {
                "type": "string",
                "description": (
                    "Action for the event. Valid event.action pairs: "
                    "annotation_content.{initialize, started, updated, user_update, confirm, export}, "
                    "annotation_status.changed, upload.created, email.received, "
                    "invocation.{manual, scheduled, interface}."
                ),
            },
            "annotation_id": {
                "type": "integer",
                "description": (
                    "Annotation used to build the payload (for annotation_content / annotation_status "
                    "events). If omitted for those events, an annotation is auto-resolved from the hook's "
                    "queues; pass it explicitly (see rossum_list_annotations) to target a specific document."
                ),
            },
            "status": {
                "type": "string",
                "description": "Annotation status in the generated payload (annotation events; default 'to_review').",
            },
            "previous_status": {
                "type": "string",
                "description": "Previous status in the generated payload (annotation events; default 'importing').",
            },
            "config": {
                "type": "object",
                "description": (
                    "Override the hook's config for this test run only (not persisted) — e.g. "
                    "{\"code\": \"def rossum_hook_request_handler(payload):\\n    ...\"} to dry-run unsaved code."
                ),
            },
            "code_file_path": {
                "type": "string",
                "description": (
                    _CODE_FILE_PATH_DOC +
                    " Here the code is a dry-run override only — nothing is persisted, so the "
                    "reported digest covers what was SENT, with no landed-code verification."
                ),
            },
            "include_payload": {
                "type": "boolean",
                "description": (
                    "Include the generated payload (credentials redacted) alongside the hook's result "
                    "as {generated_payload, hook_result}. Default true — keep it on when the question is "
                    "'what did the hook actually receive?'. Set false for the bare hook result only."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_test_hook(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    config, code, ok = _resolve_hook_code(request_id, arguments)
    if not ok:
        return
    hook_id = arguments["hook_id"]
    gen_body = _build_generate_payload_body(request_id, base_url, hook_id, arguments)
    if gen_body is None:
        return

    payload = _http_request(
        request_id, f"{base_url}/api/v1/hooks/{hook_id}/generate_payload",
        method="POST", body=gen_body,
    )
    if payload is None:
        return

    test_body = {"payload": payload}
    if config is not None:
        if "runtime" not in config:
            # POST /hooks/{id}/test rejects a config without a runtime. The hook id is
            # already known, so read its runtime instead of making the caller pass it.
            hook = _http_request(request_id, f"{base_url}/api/v1/hooks/{hook_id}")
            if hook is None:
                return
            runtime = (hook.get("config") or {}).get("runtime")
            if runtime:
                config = {"runtime": runtime, **config}
        test_body["config"] = config
    result = _http_request(
        request_id, f"{base_url}/api/v1/hooks/{hook_id}/test",
        method="POST", body=test_body,
    )
    if result is None:
        return
    if arguments.get("include_payload", True):
        result = {
            "generated_payload": _redact_payload_credentials(payload),
            "hook_result": result,
        }
    if code is not None:
        result = {**result, "code_integrity": _code_digest(code)}
    tool_result(request_id, json.dumps(result, indent=2))


@_tool(
    "rossum_invoke_hook",
    "RUNS a hook for real — not a dry-run. Sends an 'invocation' event to the hook with your custom "
    "payload merged in and returns the hook's actual response. Unlike rossum_test_hook (which generates "
    "a fake payload and executes in isolation without mutating anything), invoke can have REAL side "
    "effects: webhook hooks POST to their external endpoint, function hooks call external systems and "
    "mutate annotations via their token_owner. The hook's config.timeout_s is forced to 30 for this call. "
    "Use only on a throwaway/sandbox hook unless you intend the side effects. This is a destructive "
    "operation — its irreversible side effects are why it is marked destructive (unlike the rossum_test_hook "
    "dry-run). The hook must be active (active=true) — invoking an inactive hook returns HTTP 400 with no "
    "detail; use rossum_patch_hook to activate it first (note rossum_duplicate_hook creates the clone inactive).",
    {
        "type": "object",
        "required": ["hook_id"],
        "properties": {
            "hook_id": {
                "type": "integer",
                "description": "ID of the hook to invoke.",
            },
            "payload": {
                "type": "object",
                "description": (
                    "Properties merged into the standard invocation event payload, e.g. "
                    "{\"SAP_ID\": \"1234\"}. Standard response attributes (request_id, action, …) are not "
                    "overwritten. Omit for an empty payload."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_invoke_hook(request_id, arguments):
    hook_id = arguments["hook_id"]
    _rossum_post(request_id, f"/api/v1/hooks/{hook_id}/invoke", arguments.get("payload", {}))


@_tool(
    "rossum_list_rules",
    "Lists Rossum business rules (/v1/rules). A rule evaluates a boolean trigger_condition (a Rossum "
    "formula) and, when True, runs its actions — at validation time (automation blockers, messages, "
    "field show/hide toggles) or on a lifecycle event such as annotation_import_failed or "
    "annotation_export_succeeded (emails, queue moves, labels, delete). Filter by queue to see only "
    "rules attached to a specific queue.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID — return only rules attached to this queue.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_rules(request_id, arguments):
    params = [("page_size", 100)]
    if "queue" in arguments:
        params.append(("queue", arguments["queue"]))
    _rossum_list(request_id, "/api/v1/rules", params, pick_fields=_RULE_FIELDS)


@_tool(
    "rossum_get_rule",
    "Retrieves full details of a single Rossum business rule including its trigger_condition, "
    "actions, and attached queues. Use rossum_list_rules first to find rule IDs.",
    {
        "type": "object",
        "required": ["rule_id"],
        "properties": {
            "rule_id": {
                "type": "integer",
                "description": "The rule ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_rule(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/rules/{arguments['rule_id']}")


@_tool(
    "rossum_create_rule",
    "Creates a new Rossum business rule (/v1/rules). The rule evaluates trigger_condition (a Rossum "
    "formula — a boolean Python expression) on each event its actions are set for and, when it is True, "
    "runs those actions: at validation time (add_automation_blocker, show_message, show_hide_field) or "
    "on a lifecycle event (send_email, change_queue, change_status, labels, exclude_from_training). "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {
                "type": "string",
                "description": "Display name for the rule.",
            },
            "description": {
                "type": "string",
                "maxLength": 255,
                "description": "Free-text description of what the rule does and why (max 255 characters).",
            },
            "enabled": {
                "type": "boolean",
                "description": "Whether the rule is enabled (default: true).",
            },
            "trigger_condition": {
                "type": "string",
                "description": (
                    "A Rossum formula — a boolean Python expression, evaluated on each event the actions "
                    "are set for. The rule fires (emits its actions) when this evaluates to True, e.g. "
                    "\"not is_empty(field.duplicate_order_match)\". On annotation_import_failed the content "
                    "is usually empty: prefer context.* (context.annotation.metadata.get('k')) or \"True\"."
                ),
            },
            "actions": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Actions emitted when the rule fires. Each action is "
                    "{\"id\": <unique non-empty string>, \"enabled\": true, \"type\": <action type>, "
                    "\"event\": <event>, \"payload\": {...}}. validation-only types: add_automation_blocker, "
                    "show_message, show_hide_field. payload for show_message / add_automation_blocker: "
                    "{\"content\": <text>, \"schema_id\": <field id>}; for show_hide_field: "
                    "{\"schema_ids\": [<field id>, ...]} (fields are shown when the rule fires, hidden otherwise). "
                    "Lifecycle types: send_email ({\"to\", \"subject\", \"body\"} or {\"email_template\": <url>}), "
                    "change_queue ({\"queue\": <queue URL>, \"reimport\": bool} — a URL, not queue_id), "
                    "change_status ({\"method\": ...}; on annotation_import_failed only \"delete\"), "
                    "add_label / remove_label / add_remove_label ({\"labels\": [<label URL>]}), "
                    "exclude_from_training (no payload). Events: validation, annotation_imported, "
                    "annotation_confirmed, annotation_exported, annotation_import_succeeded, "
                    "annotation_import_failed, annotation_export_succeeded, annotation_export_failed. Not every "
                    "type accepts every event — see business-rules-reference → Rule events."
                ),
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Queue IDs to attach this rule to. Omit to create unattached.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_rule(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "name": arguments["name"],
        "enabled": arguments.get("enabled", True),
        "queues": _resource_urls(base_url, "queues", arguments.get("queue_ids", [])),
    }
    for key in ("description", "trigger_condition", "actions"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_post(request_id, "/api/v1/rules", body)


@_tool(
    "rossum_patch_rule",
    "Updates an existing Rossum business rule. Only provide the fields you want to change — "
    "unspecified fields are left untouched. Use this to edit the trigger_condition, toggle the "
    "enabled state, replace actions, or reassign queues without recreating the rule. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["rule_id"],
        "properties": {
            "rule_id": {
                "type": "integer",
                "description": "The rule ID to update.",
            },
            "name": {
                "type": "string",
                "description": "New display name.",
            },
            "description": {
                "type": "string",
                "maxLength": 255,
                "description": "New description (max 255 characters).",
            },
            "enabled": {
                "type": "boolean",
                "description": "Enable or disable the rule.",
            },
            "trigger_condition": {
                "type": "string",
                "description": "Updated trigger_condition (Rossum formula — boolean Python expression; fires when True).",
            },
            "actions": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Replace the full actions list (see rossum_create_rule for the action shape).",
            },
            "queue_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Replace attached queues (full list, not additive).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_rule(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    rule_id = arguments["rule_id"]
    body = {}
    for key in ("name", "description", "enabled", "trigger_condition", "actions"):
        if key in arguments:
            body[key] = arguments[key]
    if "queue_ids" in arguments:
        body["queues"] = _resource_urls(base_url, "queues", arguments["queue_ids"])
    _rossum_patch(request_id, f"/api/v1/rules/{rule_id}", body)


@_tool(
    "rossum_delete_rule",
    "Deletes a Rossum business rule from the organization. "
    "This is a destructive operation that cannot be undone.",
    {
        "type": "object",
        "required": ["rule_id"],
        "properties": {
            "rule_id": {
                "type": "integer",
                "description": "The rule ID to delete.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_rule(request_id, arguments):
    _rossum_delete(request_id, f"/api/v1/rules/{arguments['rule_id']}")


@_tool(
    "rossum_list_rule_execution_logs",
    "Lists rule execution logs (/v1/rules_execution_logs) — the per-evaluation record of when "
    "business rules ran, whether their trigger_condition fired, and any errors. The rule analog of "
    "rossum_list_hook_logs; use it to debug why a rule did or did not fire on a given annotation. "
    "Filter by rule, queue, annotation, trigger event, execution result, or time range. Compacted to "
    "{rule_id, rule_name, queue_id, annotation_id, trigger_event, execution_result, execution_error, "
    "created_at, request_id} — call without a pick to inspect full trigger_condition_values/actions via the API.",
    {
        "type": "object",
        "properties": {
            "rule_id": {
                "type": "integer",
                "description": "Filter by rule ID.",
            },
            "queue_id": {
                "type": "integer",
                "description": "Filter by queue ID.",
            },
            "annotation_id": {
                "type": "integer",
                "description": "Filter by annotation ID.",
            },
            "trigger_event": {
                "type": "string",
                "description": (
                    "Filter by trigger event: 'validation', 'annotation_imported', 'annotation_confirmed', "
                    "'annotation_exported', 'annotation_import_succeeded', 'annotation_import_failed', "
                    "'annotation_export_succeeded' or 'annotation_export_failed'."
                ),
            },
            "execution_result": {
                "type": "string",
                "description": "Filter by outcome: 'success', 'failure', or 'partial_success'.",
            },
            "created_at_after": {
                "type": "string",
                "description": "Only logs created at or after this ISO 8601 timestamp (e.g. '2026-01-15T00:00:00Z').",
            },
            "created_at_before": {
                "type": "string",
                "description": "Only logs created at or before this ISO 8601 timestamp.",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum entries to return (default: 20, max: 200). This endpoint is high-volume — filter by rule/queue/annotation rather than raising this.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_rule_execution_logs(request_id, arguments):
    max_results = min(arguments.get("max_results", 20), 200)
    params = [("page_size", min(max_results, 100))]
    for arg_key, query_key in (
        ("rule_id", "rule"),
        ("queue_id", "queue"),
        ("annotation_id", "annotation"),
        ("trigger_event", "trigger_event"),
        ("execution_result", "execution_result"),
        ("created_at_after", "created_at_after"),
        ("created_at_before", "created_at_before"),
    ):
        if arg_key in arguments:
            params.append((query_key, arguments[arg_key]))
    _rossum_list(
        request_id, "/api/v1/rules_execution_logs", params,
        max_results=max_results, pick_fields=_RULE_EXEC_LOG_FIELDS,
    )


@_tool(
    "rossum_get_schema",
    "Retrieves the full schema definition of a queue: all datapoints (fields), sections, "
    "multivalue (table) structures and their validation rules. Real schemas are LARGE — most "
    "exceed 1,000 lines of JSON — so pass out_file_path to write the whole schema object to a "
    "local file and get back only an envelope (id, name, queue_ids, modified_at, "
    "sections/datapoints counts, written_to, characters, content_sha256). The file keeps the "
    "API's key order, is directly usable as content_file_path for rossum_validate_schema / "
    "rossum_patch_schema, and has the same shape as a prd2 schema.json. Edit the file "
    "locally, then validate and patch from it. The tool REFUSES to overwrite an existing "
    "file whose content differs (unsaved edits or remote drift — it cannot tell which): "
    "pass another path or delete it. Without out_file_path the full object is returned "
    "inline as before. NOTE: modified_at changes on every rossum_patch_schema write, so "
    "re-fetching to the SAME path right after a patch will refuse as 'differs' even when "
    "nothing else about the content changed — delete or re-point the file before re-fetching.",
    {
        "type": "object",
        "required": ["schema_id"],
        "properties": {
            "schema_id": {
                "type": "integer",
                "description": "The schema ID (found in queue.schema URL).",
            },
            "out_file_path": {
                "type": "string",
                "description": "Local path to write the full schema object to (parent directories "
                               "are created). When given, the response is an envelope instead of "
                               "the schema; the content stays in the file.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_schema(request_id, arguments):
    out_file_path = arguments.get("out_file_path")
    if out_file_path is None:
        _rossum_get(request_id, f"/api/v1/schemas/{arguments['schema_id']}")
        return

    def emit(schema):
        try:
            characters = _write_json_file(out_file_path, schema)
        except _FileInputError as exc:
            tool_result(request_id, str(exc), is_error=True)
            return
        except OSError as exc:
            tool_result(request_id, f"Could not write {out_file_path!r}: {exc}", is_error=True)
            return
        content = schema.get("content") or []
        tool_result(request_id, json.dumps({
            "id": schema.get("id"),
            "name": schema.get("name"),
            "queue_ids": [_url_to_id(q) for q in schema.get("queues") or []],
            "modified_at": schema.get("modified_at"),
            "sections": len(content),
            "datapoints": _count_datapoints(content),
            "written_to": out_file_path,
            "characters": characters,
            "content_sha256": _canonical_sha256(content),
        }, indent=2))

    _rossum_get(request_id, f"/api/v1/schemas/{arguments['schema_id']}", format_result=emit)


@_tool(
    "rossum_patch_schema",
    "Updates an existing schema. Only provide the fields you want to change; `content` (the "
    "full datapoint tree) REPLACES the stored tree wholesale. Real schemas are large, so pass "
    "content_file_path instead of inline content: a local file holding either the bare content "
    "array or the whole schema object (what rossum_get_schema out_file_path wrote, or a prd2 "
    "schema.json). Reading a prd2 tree's schema.json as content_file_path is fine OUTSIDE a "
    "prd2 push flow; inside a prd2 project the change itself should go through prd2 push, not "
    "this tool. The file supplies content ONLY — name and metadata stay inline parameters, "
    "and any other keys in a whole-object file are reported back as ignored_keys, not sent. A "
    "file resolving to [] is refused (the API accepts [] and empties the schema; pass "
    "content: [] inline if intended) — that inline escape hatch really does empty the schema "
    "and cannot be undone from this tool. Every content write returns content_integrity, a "
    "structural comparison of what LANDED vs what was sent: verified:true with "
    "injected_defaults is normal (the API adds rir_field_names/default_value/icon); "
    "verified:false with dropped/changed means the API silently discarded or altered keys — "
    "rossum_validate_schema does NOT catch unknown keys — so inspect and fix, do not retry. "
    "verified:true means the tree you SENT is the tree now stored — it does NOT mean nobody "
    "else's work was lost: content replaces the stored tree wholesale, so patching from a "
    "stale copy (a file pulled earlier, or an inline tree read earlier in the conversation) "
    "silently discards edits made in between, and the API exposes no ETag to guard against "
    "it. Re-read the schema before patching one that others may be editing. "
    "The echoed schema omits content. The response is nested: a content write returns "
    "{\"schema\": {...}, \"content_integrity\": {...}}, while a write with no content returns "
    "the bare schema object unwrapped — do not assume 'id' is always top-level. This is a "
    "write operation that affects all queues using this schema; dry-run with "
    "rossum_validate_schema first.",
    {
        "type": "object",
        "required": ["schema_id"],
        "properties": {
            "schema_id": {
                "type": "integer",
                "description": "The schema ID to update.",
            },
            "name": {
                "type": "string",
                "description": "New name for the schema.",
            },
            "content": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Updated schema content (the full datapoint tree: sections, fields, "
                               "multivalues). Mutually exclusive with content_file_path.",
            },
            "content_file_path": {
                "type": "string",
                "description": "Local JSON file holding the new content: the bare array or the "
                               "whole schema object (its 'content' key is used; other keys are "
                               "ignored and listed in the response). Mutually exclusive with content.",
            },
            "metadata": {
                "type": "object",
                "description": "Custom metadata (max 4 KB).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_schema(request_id, arguments):
    schema_id = arguments["schema_id"]
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    content, _source, ignored_keys, file_id, ok = _resolve_schema_content(
        request_id, arguments, require=False)
    if not ok:
        return
    body = {}
    for key in ("name", "metadata"):
        if key in arguments:
            body[key] = arguments[key]
    format_result = None
    if content is not None:
        body["content"] = content

        def format_result(result):
            _emit_schema_write_result(request_id, result, content, ignored_keys=ignored_keys,
                                       file_id=file_id, schema_id=schema_id)

    _rossum_patch(request_id, f"/api/v1/schemas/{schema_id}", body, format_result=format_result)


# POST endpoint, but a pure dry-run (nothing is saved) -> annotated _READ_ONLY so it
# does not trigger a write-permission prompt.
@_tool(
    "rossum_validate_schema",
    "Dry-run validation of schema content via POST /schemas/validate — checks a datapoint "
    "tree for errors WITHOUT saving anything. Use it before rossum_patch_schema. Pass exactly "
    "one of content (inline) or content_file_path (a local file holding either the bare content "
    "array or the whole schema object, e.g. what rossum_get_schema out_file_path wrote or a prd2 "
    "schema.json). NOTE: the underlying endpoint returns HTTP 200 for an INVALID schema too — "
    "rejections live in the response body, so a status-code check misses them. This tool "
    "normalizes that into valid=true/false (valid == empty body); read 'valid', never the "
    "transport status. It also returns the API's error tree, which mirrors the content "
    "positionally: content[N] -> {'children': {'<child index>': {'<attribute>': ['message']}}}. "
    "TRAP: validate does NOT catch unknown or misspelled keys — the API silently drops them on "
    "write. Only rossum_patch_schema's content_integrity readback surfaces that; read it. "
    "IMPORTANT: pass schema_id whenever validating an edit to an EXISTING schema — "
    "engine-binding checks (e.g. \"extracted field 'x' is not present among names of engine "
    "fields\" on an engine-bound queue) only run when the API knows which schema the content "
    "belongs to; without schema_id those violations pass silently. schema_id is never inferred "
    "from a file's id (a prd2 file carries ITS environment's id). Create missing engine fields "
    "with rossum_create_engine_field before adding their captured datapoints. The response also "
    "reports source (inline|file), datapoints (a count), and — when a whole-object file carried "
    "keys other than content — ignored_keys, the top-level keys that were read but not sent.",
    {
        "type": "object",
        "properties": {
            "content": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Schema content to validate (the full datapoint tree). Mutually "
                               "exclusive with content_file_path.",
            },
            "content_file_path": {
                "type": "string",
                "description": "Local JSON file holding the content: either the bare array or "
                               "the whole schema object (its 'content' key is used, other keys "
                               "ignored). Mutually exclusive with content.",
            },
            "schema_id": {
                "type": "integer",
                "description": "ID of the existing schema this content is destined for. Enables "
                               "schema-context checks (engine-field coupling on engine-bound "
                               "queues, Aurora engine checks). Omit only for brand-new schemas.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_validate_schema(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    content, source, ignored_keys, _file_id, ok = _resolve_schema_content(
        request_id, arguments, require=True)
    if not ok:
        return
    body = {"content": content}
    if "schema_id" in arguments:
        body["id"] = arguments["schema_id"]
    resp = _http_request(request_id, f"{base_url}/api/v1/schemas/validate",
                         method="POST", body=body)
    if resp is None:
        return
    # The API returns HTTP 200 either way: {} when valid, an error tree otherwise.
    result = {"valid": not resp, "errors": resp, "source": source,
              "datapoints": _count_datapoints(content)}
    if ignored_keys:
        result["ignored_keys"] = ignored_keys
    tool_result(request_id, json.dumps(result, indent=2))


@_tool(
    "rossum_create_engine_field",
    "Creates an engine field on a custom extraction engine (POST /engine_fields). On an "
    "engine-bound queue every captured schema datapoint must have an engine field whose "
    "'name' equals the datapoint's schema id — and the engine field must exist FIRST. "
    "To add a field to an engine-bound queue: 1) create the engine field with this tool, "
    "2) add the matching captured datapoint (rir_field_names: []) to the schema via "
    "rossum_patch_schema — dry-run the schema edit with rossum_validate_schema (pass "
    "schema_id) first. 'name' is IMMUTABLE after creation and must be unique per engine; "
    "to rename, remove the datapoint, delete the field, and recreate both. Seed from the "
    "pretrained catalog via pre_trained_field_id (see GET /engine_fields/pre_trained_fields "
    "through rossum_get) for catalog-quality extraction; custom fields (no "
    "pre_trained_field_id) start cold and learn from confirmed annotations. This is a "
    "write operation.",
    {
        "type": "object",
        "required": ["engine_id", "name", "label", "type"],
        "properties": {
            "engine_id": {
                "type": "integer",
                "description": "ID of the engine to attach the field to (from queue.engine URL).",
            },
            "name": {
                "type": "string",
                "description": "Field name — must equal the schema datapoint id it backs. Only "
                               "letters, numbers and underscores; unique per engine; immutable "
                               "after creation.",
            },
            "label": {
                "type": "string",
                "description": "Human-readable field label.",
            },
            "type": {
                "type": "string",
                "enum": ["string", "number", "date", "enum"],
                "description": "Field type.",
            },
            "subtype": {
                "type": "string",
                "description": "Optional validation subtype. For string: alphanumeric, numeric, "
                               "country_code, currency_code, iban, vat_number. For number: "
                               "integer, rate, amount. For date: period_begin, period_end.",
            },
            "pre_trained_field_id": {
                "type": "string",
                "description": "Pretrained-catalog field to seed from (e.g. 'document_id', "
                               "'date_issue'). Omit for a custom field that learns from scratch.",
            },
            "tabular": {
                "type": "boolean",
                "description": "True when the field is a column inside a tabular multivalue "
                               "(line item). Must match the datapoint's position in the schema. "
                               "Default false (header field).",
            },
            "multiline": {
                "type": "string",
                "enum": ["true", "false"],
                "description": "String enum, not a boolean: 'true' when the field's parent is a "
                               "tuple (multiline extraction). Default 'false'.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_engine_field(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "engine": _resource_url(base_url, "engines", arguments["engine_id"]),
        "name": arguments["name"],
        "label": arguments["label"],
        "type": arguments["type"],
    }
    for key in ("subtype", "pre_trained_field_id", "tabular", "multiline"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_post(request_id, "/api/v1/engine_fields", body)


@_tool(
    "rossum_patch_engine_field",
    "Updates an engine field (PATCH /engine_fields/{id}). Only provide the fields you want "
    "to change — unspecified fields are left untouched. 'name' cannot be changed (the API "
    "rejects it: to rename, remove the schema datapoint, delete the field, and recreate "
    "both). Keep type/tabular consistent with the schema datapoint the field backs — "
    "validate schema edits with rossum_validate_schema. This is a write operation.",
    {
        "type": "object",
        "required": ["engine_field_id"],
        "properties": {
            "engine_field_id": {
                "type": "integer",
                "description": "The engine field ID to update.",
            },
            "label": {
                "type": "string",
                "description": "New human-readable label.",
            },
            "type": {
                "type": "string",
                "enum": ["string", "number", "date", "enum"],
                "description": "New field type — keep in sync with the backing schema datapoint.",
            },
            "subtype": {
                "type": ["string", "null"],
                "description": "New validation subtype (see rossum_create_engine_field for "
                               "per-type values); null clears it.",
            },
            "pre_trained_field_id": {
                "type": ["string", "null"],
                "description": "Change the pretrained-catalog seeding; null detaches from the catalog.",
            },
            "tabular": {
                "type": "boolean",
                "description": "Whether the field is a column inside a tabular multivalue — must "
                               "match the datapoint's position in the schema.",
            },
            "multiline": {
                "type": "string",
                "enum": ["true", "false"],
                "description": "String enum, not a boolean: 'true' when the field's parent is a tuple.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_engine_field(request_id, arguments):
    engine_field_id = arguments["engine_field_id"]
    body = {}
    for key in ("label", "type", "subtype", "pre_trained_field_id", "tabular", "multiline"):
        if key in arguments:
            body[key] = arguments[key]
    _rossum_patch(request_id, f"/api/v1/engine_fields/{engine_field_id}", body)


@_tool(
    "rossum_delete_engine_field",
    "Deletes an engine field (DELETE /engine_fields/{id}). ORDER MATTERS: remove the "
    "matching captured datapoint from the bound schema (rossum_patch_schema) BEFORE "
    "deleting the engine field — while any schema still references the field's name, the "
    "API refuses with HTTP 409 conflict_referenced (this tool then reports which schemas "
    "to edit). This is a destructive operation that cannot be undone; a field created "
    "without pre_trained_field_id loses its learned extraction state.",
    {
        "type": "object",
        "required": ["engine_field_id"],
        "properties": {
            "engine_field_id": {
                "type": "integer",
                "description": "The engine field ID to delete.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_engine_field(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    engine_field_id = arguments["engine_field_id"]
    url = f"{base_url}/api/v1/engine_fields/{engine_field_id}"
    status, resp_body = _delete_returning_status(request_id, url)
    if status is not None and 200 <= status < 300:
        tool_result(request_id, f"Engine field {engine_field_id} deleted (HTTP {status}).")
        return
    if status == 409:
        # The API guards the schema<->engine-field coupling: a captured datapoint
        # with this field's name still exists in a schema bound to the engine.
        # Enrich the refusal with which schemas to edit (best-effort lookups).
        message = (
            f"HTTP 409: {json.dumps(resp_body)}\n"
            f"A schema still references this engine field — remove the captured "
            f"datapoint from the schema first (rossum_patch_schema), then re-run "
            f"rossum_delete_engine_field."
        )
        field_status, field = _http_request_status(f"{url}?fields=name,engine")
        if field_status == 200 and isinstance(field, dict):
            name = field.get("name")
            message += f"\nField name: '{name}'."
            engine_id = _url_to_id(field.get("engine"))
            if engine_id is not None:
                queues_status, queues = _http_request_status(
                    f"{base_url}/api/v1/queues?engine={engine_id}&page_size=100"
                    f"&fields=schema")
                if queues_status == 200 and isinstance(queues, dict):
                    results = queues.get("results", [])
                    # key=str: _url_to_id falls back to the original string for an
                    # unparseable URL, and one such entry must not TypeError the
                    # whole remediation message out of existence.
                    schemas = sorted({_url_to_id(q["schema"]) for q in results
                                      if q.get("schema")}, key=str)
                    if schemas:
                        message += (f" Schemas bound to engine {engine_id} (look for "
                                    f"a datapoint with id '{name}'): {schemas}.")
                        total = (queues.get("pagination") or {}).get("total")
                        if isinstance(total, int) and total > len(results):
                            message += (f" NOTE: only the first {len(results)} of "
                                        f"{total} queues on this engine were checked "
                                        f"— more schemas may reference the field.")
        tool_result(request_id, message, is_error=True)
        return
    _emit_http_error(request_id, status, resp_body)


@_tool(
    "rossum_list_schemas",
    "Lists all schemas in the Rossum organization. Schemas define the data structure "
    "(fields, sections, tables) for document extraction in queues.",
    {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_schemas(request_id, arguments):
    _rossum_list(request_id, "/api/v1/schemas", [("page_size", 100)], pick_fields=_SCHEMA_FIELDS)


@_tool(
    "rossum_list_workspaces",
    "Lists all workspaces in the Rossum organization. Workspaces group queues "
    "and define organizational boundaries.",
    {
        "type": "object",
        "properties": {
            "organization": {
                "type": "integer",
                "description": "Filter by organization ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_workspaces(request_id, arguments):
    params = [("page_size", 100)]
    if "organization" in arguments:
        params.append(("organization", arguments["organization"]))
    _rossum_list(request_id, "/api/v1/workspaces", params, pick_fields=_WORKSPACE_FIELDS)


@_tool(
    "rossum_get_workspace",
    "Retrieves full details of a single workspace including its queues, organization, "
    "and autopilot settings. Use rossum_list_workspaces first to find workspace IDs.",
    {
        "type": "object",
        "required": ["workspace_id"],
        "properties": {
            "workspace_id": {
                "type": "integer",
                "description": "The workspace ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_workspace(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/workspaces/{arguments['workspace_id']}")


@_tool(
    "rossum_get_document",
    "Retrieves metadata of a document (original file name, MIME type, creation time, "
    "annotations). Documents are referenced by annotations — extract the document ID "
    "from the annotation's document URL. "
    "NOTE: the '/document/<id>' segment in a Rossum browser URL is an ANNOTATION id, "
    "not a document id — for those use rossum_get_annotation, not this tool.",
    {
        "type": "object",
        "required": ["document_id"],
        "properties": {
            "document_id": {
                "type": "integer",
                "description": "The document ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_document(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/documents/{arguments['document_id']}")


@_tool(
    "rossum_get_annotation_meta",
    "Retrieves the raw annotation metadata only (status, timestamps, queue/document/modifier "
    "URLs, automation_blocker URL, hook-state metadata, email info). Does NOT include extracted "
    "content or the resolved blocker items. Use this when you specifically need the unprojected "
    "annotation resource. For the common 'tell me everything useful about annotation X' case, "
    "use rossum_get_annotation — it returns a compact view that merges metadata + content + "
    "blocker items + recent hook logs in one call.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_annotation_meta(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/annotations/{arguments['annotation_id']}")


@_tool(
    "rossum_get_annotation",
    "Compact merged view of an annotation: metadata + extracted fields + tables + resolved "
    "automation_blocker items + recent hook logs, all in one response. Drops noisy fields "
    "(connector/ocr positions, time_spent, redundant URLs, raw confidence text) by default to "
    "keep the payload small. The full raw payload is written to "
    ".rossum-cache/annotations/<annotation_id>.json under the current working directory — "
    "Read that file if you need positions, OCR coordinates, raw RIR text, or any field this "
    "view drops. Use this as the default way to inspect an annotation; fall back to "
    "rossum_get_annotation_meta / rossum_get_annotation_content for unprojected access.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": (
                    "The annotation ID. This is the <ID> in a Rossum browser URL "
                    "https://<org>.rossum.app/document/<ID> — the 'document' path segment "
                    "is misleading; <ID> is the annotation id."
                ),
            },
            "view": {
                "type": "string",
                "enum": ["compact", "verbose"],
                "description": (
                    "compact (default): value, ocr (when distinct), normalized, src, score. "
                    "verbose: also includes page, position, options for enum fields."
                ),
            },
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional list of schema_ids to include. Filters both top-level fields "
                    "and row cells inside tables. Useful when you only care about a few fields."
                ),
            },
            "hook_logs": {
                "type": "integer",
                "description": (
                    "Number of most-recent hook log entries to include (default 10, max 50). "
                    "Pass 0 to skip the hook-log fetch entirely for a faster call."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    view = arguments.get("view", "compact")
    fields = arguments.get("fields")
    hook_logs_n = arguments.get("hook_logs", 10)
    if hook_logs_n is None:
        hook_logs_n = 10
    hook_logs_n = max(0, min(int(hook_logs_n), 50))

    # 1. annotation metadata
    annotation = _http_request(request_id, _resource_url(base_url, "annotations", annotation_id))
    if annotation is None:
        return

    # 2. content tree
    content_resp = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{annotation_id}/content"
    )
    if content_resp is None:
        return
    content_tree = (
        content_resp.get("results")
        if isinstance(content_resp, dict) and "results" in content_resp
        else content_resp
    )
    if not isinstance(content_tree, list):
        content_tree = []

    # 3. blocker (optional — only if URL present)
    blocker_payload = None
    blocker_url = annotation.get("automation_blocker")
    if blocker_url:
        blocker_payload = _http_request(request_id, blocker_url)
        if blocker_payload is None:
            # Error already sent. Bail out silently — caller saw the HTTP error.
            return

    # 4. recent hook logs (optional)
    hook_log_entries = []
    if hook_logs_n > 0:
        params = urlencode([
            ("annotation", annotation_id),
            ("page_size", hook_logs_n),
            ("ordering", "-timestamp"),
        ])
        hook_logs_resp = _http_request(
            request_id, f"{base_url}/api/v1/hooks/logs?{params}"
        )
        if hook_logs_resp is None:
            return
        hook_log_entries = (
            hook_logs_resp.get("results", []) if isinstance(hook_logs_resp, dict) else []
        )

    # 5. assemble compact response
    compact = _build_annotation_compact_response(
        annotation, content_tree, blocker_payload, hook_log_entries,
        view=view, fields=fields,
    )

    # 6. cache the raw merged payload for "give me everything" follow-ups
    raw_payload = {
        "annotation": annotation,
        "content": content_tree,
        "automation_blocker": blocker_payload,
        "hook_logs": hook_log_entries,
    }
    cache_path = _cache_full_payload(annotation_id, raw_payload)
    compact["_meta"] = {
        "view": view,
        "fields_filter": fields,
        "hook_logs_returned": len(hook_log_entries),
        "full_payload_cache": cache_path,
        "hint": (
            "Compact view — value/ocr/normalized/src/score per field. For positions, OCR "
            "coordinates, raw RIR text, full hook payloads, or anything else: Read the file "
            "at full_payload_cache (it has annotation + content + automation_blocker + "
            "hook_logs merged), or call this tool again with view=\"verbose\" / "
            "rossum_get_annotation_content for the raw content tree."
            if cache_path else
            "Compact view. Cache write failed (no writable CWD). For more detail call this "
            "tool with view=\"verbose\" or rossum_get_annotation_content."
        ),
    }
    tool_result(request_id, json.dumps(compact, indent=2))


@_tool(
    "rossum_patch_annotation",
    "Updates an annotation. Most commonly used to change status (e.g. confirm, reject, "
    "move to review, export), or to exclude it from engine training (training_enabled=false). "
    "Only provide the fields you want to change. "
    "METADATA: the Rossum API REPLACES annotation.metadata on PATCH — it does not merge. "
    "This tool compensates by default: it GETs the annotation, merges your keys over the "
    "existing metadata, and PATCHes the result, so unrelated keys other parts of the pipeline "
    "own (idempotency records, classification flags) survive. The merge is TOP-LEVEL ONLY — a "
    "colliding top-level key is replaced wholesale, its nested keys are not merged. Pass "
    "merge=false for the raw API semantics (replace the whole dict). Note the merge is "
    "read-modify-write, so a concurrent writer between the GET and the PATCH can still be lost; "
    "it is not atomic. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to update.",
            },
            "status": {
                "type": "string",
                "description": (
                    "New status. Common transitions: "
                    "'to_review' (send back for review), "
                    "'confirmed' (confirm the annotation), "
                    "'rejected' (reject the annotation), "
                    "'exporting' (trigger export), "
                    "'postponed' (postpone processing), "
                    "'deleted' (soft-delete)."
                ),
            },
            "metadata": {
                "type": "object",
                "description": (
                    "Custom metadata (max 4 KB). By default merged over the annotation's existing "
                    "metadata at the TOP LEVEL (see the tool description) — the underlying API "
                    "would replace the whole dict. Set merge=false for that raw replace."
                ),
            },
            "merge": {
                "type": "boolean",
                "description": (
                    "How to apply `metadata`. true (default): read-modify-write — merge the given "
                    "top-level keys over the existing metadata, preserving the rest. false: send "
                    "`metadata` as-is, replacing the whole dict (the raw API behaviour) — use only "
                    "when deliberately clearing keys. Ignored when `metadata` is not given."
                ),
            },
            "training_enabled": {
                "type": "boolean",
                "description": (
                    "Whether the annotation may be used to train the extraction engine. false "
                    "excludes it — the same effect as the exclude_from_training rule action. "
                    "rossum_copy_annotation carries both `automated` and training_enabled over "
                    "to the copy, so set it here when the copy must differ from its source."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_annotation(request_id, arguments):
    annotation_id = arguments["annotation_id"]
    body = {}
    if "status" in arguments:
        body["status"] = arguments["status"]
    if "training_enabled" in arguments:
        body["training_enabled"] = arguments["training_enabled"]

    if "metadata" in arguments:
        metadata = arguments["metadata"]
        # `is not False` (not a truthiness test): an explicit null must not silently select
        # the destructive replace branch. A null metadata is passed through untouched so the
        # API's own "may not be null" error reaches the caller instead of a TypeError.
        if isinstance(metadata, dict) and arguments.get("merge") is not False:
            # The API replaces metadata wholesale, so preserving unrelated keys means
            # reading them first. A failed read must abort: PATCHing regardless is
            # exactly the silent data loss this merge exists to prevent.
            base_url, _ = _ensure_connection(request_id)
            if not base_url:
                return
            existing = _http_request(
                request_id, f"{base_url}/api/v1/annotations/{annotation_id}")
            if existing is None:
                return  # error already emitted by _http_request
            merged = dict(existing.get("metadata") or {})
            merged.update(metadata)
            metadata = merged
        body["metadata"] = metadata

    _rossum_patch(request_id, f"/api/v1/annotations/{annotation_id}", body)


@_tool(
    "rossum_copy_annotation",
    "Copies an annotation (POST /annotations/{id}/copy) into a queue, at a chosen starting "
    "status. The core primitive for training copies, throwaway probes, and duplicate handling — "
    "the annotation analog of rossum_duplicate_hook / rossum_duplicate_queue. To park a copy in "
    "the SAME queue, pass that queue's id as target_queue: it is required either way. "
    "PROPAGATES: metadata; the full content tree including values, validation_sources (human "
    "marks included) and datapoint positions to the float; and a page image with an identical "
    "sha256. Also confirmed_at and confirmed_by — so a copy LOOKS confirmed although it never "
    "was; do not read those as evidence of review on a copy. Also `automated` and "
    "`training_enabled` — change the latter with rossum_patch_annotation. DOES NOT PROPAGATE: relations "
    "(including the 'edit' relation document splitting creates), document_relations, or labels — "
    "reapply labels with rossum_apply_labels if the copy needs them. SCHEMA TRAP, and it is the "
    "DEFAULT case: only target_status='importing' retargets the copy to the target queue's "
    "schema, and target_status defaults to 'to_review' — so a cross-queue copy that does not ask "
    "for 'importing' carries the SOURCE schema, a hybrid whose fields will not match the queue "
    "it sits in. But 'importing' re-runs the import chain, which RE-EXTRACTS the document: "
    "values are recomputed from OCR and human corrections on the source are lost. Cross-queue "
    "you therefore get the target schema or the original content, never both — copy within the "
    "source queue when the content is what matters. The call also mints a 'duplicate' relation "
    "listing source and copy, so the SOURCE gains a relation it did not have (its modified_at "
    "does not move); purging the copy deletes that relation and restores the source exactly. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["annotation_id", "target_queue"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to copy.",
            },
            "target_queue": {
                "type": "integer",
                "description": (
                    "Queue ID to place the copy in. REQUIRED — the API rejects a copy without it. "
                    "Pass the source annotation's own queue to park a copy alongside it; pass a "
                    "different queue only together with target_status='importing', and only when "
                    "a re-extract is acceptable (see the schema trap in the tool description)."
                ),
            },
            "target_status": {
                "type": "string",
                "description": (
                    "Status the copy starts in. Defaults API-side to 'to_review'. Accepts terminal "
                    "values too ('exported' returns 200), not just 'importing' / 'to_review'. "
                    "'importing' is the only value that retargets the schema — and it re-runs the "
                    "import chain, re-extracting the document and discarding human corrections."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_copy_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    target_queue = arguments["target_queue"]
    target_status = arguments.get("target_status")

    # Only a non-'importing' copy into a DIFFERENT queue produces the schema hybrid, so the
    # source's queue is only worth a round-trip when a warning could actually fire. A failed
    # read costs the warning, not the copy.
    source_queue = None
    if target_status != "importing":
        source = _http_request(
            request_id, f"{base_url}/api/v1/annotations/{annotation_id}")
        if source is not None:
            source_queue = _url_to_id(source.get("queue"))

    body = {"target_queue": _resource_url(base_url, "queues", target_queue)}
    if target_status is not None:
        body["target_status"] = target_status

    result = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{annotation_id}/copy",
        method="POST", body=body,
    )
    if result is None:
        return

    # The API returns only the new annotation's URL; every follow-up call wants the bare id.
    out = {"annotation_id": _url_to_id(result.get("annotation")), "copy": result}
    if target_status != "importing" and source_queue is not None and source_queue != target_queue:
        effective_status = target_status if target_status is not None else "to_review"
        defaulted = "" if target_status is not None else " (defaulted API-side)"
        out["warning"] = (
            f"Cross-queue copy from queue {source_queue} to queue {target_queue} at "
            f"target_status={effective_status!r}{defaulted}: only 'importing' retargets the "
            f"schema, so this copy carries the SOURCE annotation's schema while sitting in queue "
            f"{target_queue} — a hybrid whose fields will not match the target queue's. Copying "
            f"with target_status='importing' fixes the schema but re-extracts the document, "
            f"discarding human corrections; if the content matters, copy within queue "
            f"{source_queue} instead."
        )
    tool_result(request_id, json.dumps(out, indent=2))


# Statuses a move is safe from: nobody holds the document, nothing is mid-flight.
_MOVE_SAFE_STATUSES = ("to_review", "postponed", "failed_import")
# Statuses a move is legitimate from but unusual: the document already left review.
# Router-style follow-up queues move exported annotations on purpose, so these are
# allowed behind an explicit override instead of refused outright.
_MOVE_UNUSUAL_STATUSES = ("confirmed", "exported", "failed_export", "rejected")
_MOVE_REFUSAL_REASONS = {
    "reviewing": "someone has it open (a review session holds the lock) — moving it would "
                 "pull the document out from under that session. Wait for them to finish, "
                 "or ask them to close it",
    "importing": "it is still being imported — extraction is mid-flight. Wait until it "
                 "settles (rossum_get_annotation) and move it then",
    "created": "it has not been imported yet. Wait until import settles and move it then",
    "exporting": "an export is mid-flight. Wait until it settles to exported/failed_export",
    "in_workflow": "it is inside an approval workflow run — move it only after the run "
                   "finishes",
}


def _parse_queue_ref(value, base_url):
    """Return (queue_id, error) for a target queue given as an id or a queue URL.

    A URL must point at /queues/{id} on the connected org's host — a queue URL copied
    from another environment would otherwise be silently re-pointed at whatever queue
    shares that id here."""
    if isinstance(value, bool):
        return None, "target_queue must be a queue id or a queue URL, not a boolean."
    if isinstance(value, int):
        return (value, None) if value > 0 else (None, "target_queue must be a positive id.")
    if not isinstance(value, str) or not value.strip():
        return None, "target_queue must be a queue id or a queue URL."
    text = value.strip()
    if text.isascii() and text.isdigit():
        return (int(text), None) if int(text) > 0 else (None, "target_queue must be a positive id.")
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None, (f"target_queue {value!r} is neither a queue id nor a queue URL "
                      "(expected e.g. 1234 or https://<org>/api/v1/queues/1234).")
    parts = [p for p in parsed.path.split("/") if p]
    if (len(parts) < 2 or parts[-2] != "queues"
            or not (parts[-1].isascii() and parts[-1].isdigit())):
        return None, (f"target_queue {value!r} is not a queue URL — expected a path "
                      "ending in /queues/<id>.")
    # base_url went through _validate_base_url (api. prefix dropped, api->app rewrite,
    # default port dropped), so normalise the caller's origin the same way before comparing.
    connected_host = urlparse(base_url).netloc
    if _validate_base_url(f"{parsed.scheme}://{parsed.netloc}") != base_url:
        return None, (f"target_queue {value!r} is on host {parsed.netloc!r}, but this "
                      f"session is connected to {connected_host!r}. A queue URL from another "
                      "environment would move the annotation into whichever local queue "
                      "happens to share that id — pass the id of the queue in THIS org.")
    return int(parts[-1]), None


_MOVE_SCOPE_HINT = (
    "A queue-scoped user can only move into queues in their own user.queues list, and an "
    "out-of-scope queue reads as nonexistent rather than forbidden. Check token scope "
    "(rossum_whoami → queues; an admin's empty list means unscoped) before suspecting the id."
)


@_tool(
    "rossum_move_annotation",
    "Moves an annotation to another queue (PATCH /annotations/{id} with queue + schema + "
    "status). Takes the target queue as an id or URL, reads that queue's schema and sends it "
    "with the move — the API does NOT retarget the schema itself on this path, so a hand-written "
    "PATCH that forgets it leaves a hybrid. Same annotation id afterwards. Do not read "
    "`modifier` as a record of who moved it: a measured move left it null. "
    "PLAIN MOVE (default): content, metadata, relations and document_relations are carried "
    "across as-is, and the target schema's formulas do NOT re-evaluate — follow up with "
    "rossum_refire_annotation mode='validate' if the target's formulas must win. "
    "REIMPORT=true is the UI's 'Reset data': it RE-EXTRACTS the document in the target queue "
    "(status 'importing', rir_poll_id cleared, messages cleared). That DISCARDS all extracted "
    "content and every human edit — values, corrections, line items — and rebuilds them from "
    "OCR (e-invoices from their XML again); annotation_content.initialize fires in the target "
    "queue. Metadata and document_relations survive. Never use it on a document someone has "
    "been correcting unless losing those corrections is the point. "
    "STATUS GUARD: refuses reviewing (someone has it open), importing/created, exporting and "
    "in_workflow. Moves from to_review, postponed and failed_import freely. Moves from "
    "confirmed, exported, failed_export or rejected are unusual (the document already left "
    "review) and need allow_unusual_status=true — e.g. a Router-style follow-up queue that "
    "takes exported documents. The status check is best-effort, not atomic with the move: a "
    "reviewer opening the document in between is not caught. PERMISSIONS: a queue-scoped "
    "user can only move into queues they "
    "are assigned to; an out-of-scope target fails as 'Invalid hyperlink' / 404, not 403. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["annotation_id", "target_queue"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to move.",
            },
            "target_queue": {
                "type": ["integer", "string"],
                "description": (
                    "Queue to move into: a queue id (1234 or \"1234\") or a queue URL "
                    "(https://<org>/api/v1/queues/1234) on the connected org. Its schema is "
                    "resolved and sent automatically."
                ),
            },
            "reimport": {
                "type": "boolean",
                "description": (
                    "false (default): plain move — content kept, formulas not re-evaluated. "
                    "true: re-extract in the target queue (status 'importing') — DISCARDS "
                    "extracted content and human edits; see the tool description."
                ),
            },
            "target_status": {
                "type": "string",
                "enum": ["to_review", "postponed"],
                "description": (
                    "Plain move only — status the annotation lands in (default 'to_review'). "
                    "Not allowed with reimport=true, which always lands in 'importing'."
                ),
            },
            "allow_unusual_status": {
                "type": "boolean",
                "description": (
                    "Permit moving an annotation that is confirmed, exported, failed_export or "
                    "rejected (default false — refused, because the document already left "
                    "review). Does not unlock reviewing/importing/exporting/in_workflow."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_move_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    reimport = bool(arguments.get("reimport"))
    target_status = arguments.get("target_status")
    if reimport and target_status is not None:
        tool_result(
            request_id,
            "target_status cannot be combined with reimport=true: a re-import always lands in "
            "'importing' and settles wherever the import chain puts it. Drop one of the two.",
            is_error=True,
        )
        return
    if target_status is None:
        target_status = "to_review"
    if target_status not in ("to_review", "postponed"):
        tool_result(
            request_id,
            f"target_status {target_status!r} is not supported — use 'to_review' or "
            "'postponed'.",
            is_error=True,
        )
        return
    queue_id, err = _parse_queue_ref(arguments["target_queue"], base_url)
    if err:
        tool_result(request_id, err, is_error=True)
        return

    annotation = _http_request(
        request_id, _resource_url(base_url, "annotations", annotation_id))
    if annotation is None:
        return
    status = annotation.get("status")
    if status in _MOVE_UNUSUAL_STATUSES:
        if not arguments.get("allow_unusual_status"):
            tool_result(
                request_id,
                f"Annotation {annotation_id} is '{status}' — it already left review, so "
                "moving it is unusual. If that is intended (e.g. routing exported documents "
                "to a follow-up queue), call again with allow_unusual_status=true.",
                is_error=True,
            )
            return
    elif status not in _MOVE_SAFE_STATUSES:
        reason = _MOVE_REFUSAL_REASONS.get(status, "that status is not movable")
        tool_result(
            request_id,
            f"Annotation {annotation_id} is '{status}' — refusing to move it: {reason}.",
            is_error=True,
        )
        return

    # Status-aware read: a queue-scoped token sees an out-of-scope queue as nonexistent,
    # so a 404 here is the place to say so — the PATCH would only echo it back as a
    # 400 "Invalid hyperlink".
    q_code, queue = _http_request_status(_resource_url(base_url, "queues", queue_id))
    if q_code == 404:
        tool_result(
            request_id,
            f"Queue {queue_id} was not found (HTTP 404) — it does not exist, or this token "
            f"cannot see it. {_MOVE_SCOPE_HINT}",
            is_error=True,
        )
        return
    if q_code != 200 or not isinstance(queue, dict):
        _emit_http_error(request_id, q_code, queue)
        return
    schema_url = queue.get("schema")
    if not schema_url:
        tool_result(
            request_id,
            f"Queue {queue_id} has no schema — refusing to move an annotation into it.",
            is_error=True,
        )
        return
    target_queue_url = queue.get("url") or _resource_url(base_url, "queues", queue_id)

    source_queue_id = _id_from_url(annotation.get("queue"))
    source_schema_id = _id_from_url(annotation.get("schema"))
    target_schema_id = _id_from_url(schema_url)
    if source_queue_id == queue_id:
        if reimport:
            tool_result(
                request_id,
                f"Annotation {annotation_id} is already in queue {queue_id}. To re-extract it "
                "in place, use rossum_refire_annotation mode='reextract' (same request body, "
                "and it waits for the import to settle).",
                is_error=True,
            )
            return
        if source_schema_id == target_schema_id:
            tool_result(
                request_id,
                f"Annotation {annotation_id} is already in queue {queue_id} on its schema "
                f"{target_schema_id} — nothing to move.",
                is_error=True,
            )
            return
        # Same queue but a foreign schema (e.g. left behind by a cross-queue copy): the
        # PATCH below realigns the schema, which is a legitimate reason to "move" in place.

    body = {"queue": target_queue_url, "schema": schema_url}
    if reimport:
        body.update({"status": "importing", "rir_poll_id": None, "messages": []})
    else:
        body["status"] = target_status

    result = _http_request(
        request_id, _resource_url(base_url, "annotations", annotation_id),
        method="PATCH", body=body,
    )
    if result is None:
        return  # error already emitted by _http_request

    if reimport:
        note = (
            f"Re-import started in queue {queue_id}: extraction re-runs there and "
            "annotation_content.initialize fires on the target queue's hooks. Extracted "
            "content and human edits from before the move are being DISCARDED and rebuilt "
            "(e-invoices from their XML). Metadata and document_relations are kept. Poll "
            "rossum_get_annotation until status leaves 'importing'."
        )
    else:
        note = (
            f"Plain move into queue {queue_id} (schema {target_schema_id}): content, metadata, "
            "relations and document_relations carried across unchanged. No content chain ran "
            "— the target schema's formulas did NOT re-evaluate, so formula fields still hold "
            "the source queue's values. Run rossum_refire_annotation mode='validate' to "
            "recompute them on the target schema."
        )
    if status == "failed_import" and not reimport:
        note += (" WARNING: it was 'failed_import', so it never extracted — it now sits in "
                 f"queue {queue_id} without extracted content and no import retry. Move it "
                 "again with reimport=true to run the import in this queue.")
    out = {
        "annotation_id": result.get("id", annotation_id),
        "status": result.get("status"),
        "queue_id": _id_from_url(result.get("queue")),
        "schema_id": _id_from_url(result.get("schema")),
        "modifier_id": _id_from_url(result.get("modifier")),
        "modified_at": result.get("modified_at"),
        "previous": {
            "status": status,
            "queue_id": source_queue_id,
            "schema_id": source_schema_id,
        },
        "reimport": reimport,
        "note": note,
    }
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_start_annotation",
    "Starts a review session on an annotation — transitions to 'reviewing' status and "
    "locks the annotation to the calling user. It fires ONLY 'annotation_status.changed' — NOT "
    "'annotation_content.started'. Taking the lock does not run the content chain; content/validate "
    "is what does that (rossum_validate_content, or rossum_refire_annotation mode='validate'). "
    "Only needed for operations that require an active review session: content/validate "
    "(rossum_validate_content) and confirm (rossum_confirm_annotation) return HTTP 409 without "
    "it. NOT needed for content edits — rossum_update_annotation_content writes directly, no "
    "lock involved. Remember to call rossum_cancel_annotation afterwards to release the lock "
    "(it restores the annotation's pre-start status). "
    "For the typical 'start → validate → cancel' soft re-fire, prefer rossum_refire_annotation "
    "with mode='validate' — it handles cancel-in-finally automatically.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to start.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_start_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    status_code = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{annotation_id}/start",
        method="POST", parse_json=False,
    )
    if status_code is None:
        return
    if 200 <= status_code < 300:
        tool_result(
            request_id,
            f"Annotation {annotation_id} started — status now 'reviewing', locked to caller. "
            f"Remember to call rossum_cancel_annotation to release the lock.",
        )
    else:
        tool_result(request_id, f"Start returned HTTP {status_code}.", is_error=True)


@_tool(
    "rossum_cancel_annotation",
    "Cancels a review session on an annotation — releases the 'reviewing' lock and restores "
    "the annotation to its pre-start status (a postponed annotation returns to postponed, "
    "not to_review). Mandatory after rossum_start_annotation, even on the error path. "
    "Tolerates HTTP 409 (already not in reviewing) silently.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to cancel.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_cancel_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    # Use silent path so 409 (not in reviewing) does not surface as an error.
    status_code = _http_request_silent(
        f"{base_url}/api/v1/annotations/{annotation_id}/cancel", method="POST",
    )
    if status_code is None:
        tool_result(request_id, "Cancel failed (network/SSL error).", is_error=True)
        return
    if status_code == 409:
        tool_result(request_id, f"Annotation {annotation_id} was not in reviewing — nothing to cancel (HTTP 409).")
        return
    if not (200 <= status_code < 300):
        tool_result(request_id, f"Cancel returned HTTP {status_code}.", is_error=True)
        return
    tool_result(request_id, f"Annotation {annotation_id} cancelled (HTTP {status_code}).")


@_tool(
    "rossum_delete_annotation",
    "Deletes one or more annotations — cleanup for synthetic tests / iteration loops. By "
    "default a reversible soft-delete (status -> 'deleted'; reverse with "
    "rossum_patch_annotation status='to_review'). With purge=true it permanently purges them "
    "after soft-delete (IRREVERSIBLE) and polls until each reaches status 'purged'. "
    "Destructive operation. NEVER on production annotations.",
    {
        "type": "object",
        "required": ["annotation_ids"],
        "properties": {
            "annotation_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1,
                               "description": "IDs of annotations to delete."},
            "purge": {"type": "boolean",
                      "description": "If true, permanently purge after soft-delete (irreversible)."},
            "poll_timeout": {"type": "integer",
                             "description": "Seconds to wait for purge confirmation (default 180)."},
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    ids = arguments["annotation_ids"]
    deleted, errors = [], []
    for aid in ids:
        code = _http_request_silent(f"{base_url}/api/v1/annotations/{aid}/delete", method="POST")
        if code is None:
            tool_result(request_id, f"Network error soft-deleting annotation {aid}.", is_error=True)
            return
        if 200 <= code < 300:
            deleted.append(aid)
        elif code == 404:
            errors.append({"id": aid, "error": "not found (already gone)"})
        else:
            errors.append({"id": aid, "error": f"HTTP {code}"})
    result = {"soft_deleted": deleted, "errors": errors}
    if not arguments.get("purge"):
        tool_result(request_id, json.dumps(result, indent=2))
        return
    if deleted:
        body = {"annotations": _resource_urls(base_url, "annotations", deleted)}
        purge = _http_request(
            request_id, f"{base_url}/api/v1/annotations/purge_deleted", method="POST", body=body)
        if purge is None:
            return
        deadline = time.time() + int(arguments.get("poll_timeout", 180))
        pending = set(deleted)
        while pending and time.time() < deadline:
            for aid in list(pending):
                url = _resource_url(base_url, "annotations", aid)
                code = _http_request_silent(url, method="GET")
                if code == 404:
                    pending.discard(aid)  # already gone — treat as purged
                elif code is not None and 200 <= code < 300:
                    ann = _http_request(request_id, url)
                    if ann is None:
                        return
                    if ann.get("status") == "purged":
                        pending.discard(aid)
                # else: transient error or None — leave pending, deadline handles giving up
            if pending:
                time.sleep(3)
        result["purged"] = [a for a in deleted if a not in pending]
        result["not_purged_in_time"] = sorted(pending)
    tool_result(request_id, json.dumps(result, indent=2))


@_tool(
    "rossum_confirm_annotation",
    "Confirms an annotation via POST /annotations/{id}/confirm — transitions it to "
    "'exported'/'exporting' (or 'confirmed' if the confirmed-state feature is enabled, "
    "or 'in_workflow' if an approval workflow is configured on the queue) and FIRES THE "
    "DOWNSTREAM EXPORT / approval routing. This is a real, not-easily-reversible side "
    "effect: use it to complete the validation→export path or to bulk-confirm. This is the "
    "correct way to confirm correct data — do not patch the status directly. "
    "PRECONDITION: the annotation must be in 'reviewing' (i.e. started) — confirming a "
    "'to_review' annotation returns HTTP 409 ('Document is not being annotated'). Call "
    "rossum_start_annotation first. "
    "Optionally set skip_workflows to bypass approval workflows (requires "
    "bypass_workflows_allowed in the queue settings).",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID to confirm.",
            },
            "skip_workflows": {
                "type": "boolean",
                "description": (
                    "Skip approval-workflow evaluation (default false). Only effective "
                    "when bypass_workflows_allowed is set in the queue's workflow settings."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_confirm_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    body = None
    if "skip_workflows" in arguments:
        body = {"skip_workflows": arguments["skip_workflows"]}
    # 204 No Content on success -> parse_json=False returns the status code.
    status_code = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{annotation_id}/confirm",
        method="POST", body=body, parse_json=False,
    )
    if status_code is None:
        return
    if 200 <= status_code < 300:
        tool_result(
            request_id,
            f"Annotation {annotation_id} confirmed (HTTP {status_code}) — status now "
            f"'exported'/'exporting' (or 'confirmed' if the confirmed-state feature is on, "
            f"or 'in_workflow' if an approval workflow is configured). The downstream "
            f"export / approval routing has been fired; this is not easily reversible.",
        )
    else:
        # 409 'Document is not being annotated' means it was not in 'reviewing' —
        # start it first (rossum_start_annotation) before confirming.
        tool_result(request_id, f"Confirm returned HTTP {status_code}.", is_error=True)


@_tool(
    "rossum_validate_content",
    "Fires the hook chain against an annotation by POSTing to /content/validate with the "
    "specified actions. Returns the freshly computed datapoints projected to the same compact "
    "shape as rossum_get_annotation (value, ocr, normalized, src, score). This does NOT take "
    "or release a reviewing lock — but the endpoint REQUIRES one: the annotation must already "
    "be in 'reviewing' (started), otherwise it returns HTTP 409 'Document is not being "
    "annotated' (both to_review and postponed 409). For the typical iterate-on-deliverable "
    "flow, prefer rossum_refire_annotation with mode='validate' — it wraps "
    "start/validate/cancel correctly.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The annotation ID.",
            },
            "actions": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Hook actions to fire. Two combinations are known to work: ['user_update'] "
                    "(rules and field-update hooks; emits nothing unless a datapoint actually "
                    "changed) and ['user_update', 'started'] (also reaches lazy-lookup hooks; the "
                    "correct choice for a pure recalc). Other annotation_content action names "
                    "('updated', 'initialize', 'export') were not probed. "
                    "['started'] ALONE is rejected with HTTP 400 "
                    "\"Selected actions: [HookActions.started] not allowed.\" — 'started' must "
                    "be paired with 'user_update'. Default ['user_update', 'started']."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_validate_content(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    actions = arguments.get("actions") or ["user_update", "started"]
    resp = _http_request(
        request_id,
        f"{base_url}/api/v1/annotations/{annotation_id}/content/validate",
        method="POST", body={"actions": actions},
    )
    if resp is None:
        return
    updated = resp.get("updated_datapoints", []) if isinstance(resp, dict) else []
    projected = {}
    for node in updated:
        sid = node.get("schema_id")
        if sid:
            projected[sid] = _compact_datapoint(node)
    result = {
        "annotation_id": annotation_id,
        "actions": actions,
        "updated_datapoints_count": len(updated),
        "updated_datapoints": projected,
        "raw_messages": resp.get("messages", []) if isinstance(resp, dict) else [],
    }
    tool_result(request_id, json.dumps(result, indent=2))


@_tool(
    "rossum_update_annotation_content",
    "Writes extracted field values onto an annotation via the bulk content-operations endpoint "
    "(POST /annotations/{id}/content/operations). No review session is needed: the endpoint "
    "applies edits directly to annotations in to_review or postponed status and leaves the "
    "status untouched — do NOT wrap this in rossum_start_annotation/rossum_cancel_annotation. "
    "A 'reviewing' annotation is allowed only when the review session is the caller's own; a "
    "foreign session is refused (the write would land under that user's live review). The tool "
    "refuses all other statuses (the API silently accepts edits even on confirmed/exported "
    "annotations — a footgun, not a feature); if such an edit is truly intended, move the "
    "annotation back to to_review first via rossum_patch_annotation. The status pre-check is "
    "best-effort, not atomic with the write. "
    "CAVEAT: the bulk endpoint returns HTTP 200 but silently no-ops on enum-typed and "
    "ui_configuration.type=manual fields (e.g. document_type) — read back via fields=[...] to "
    "confirm the edit landed; for such fields use the per-datapoint endpoint instead "
    "(PATCH /annotations/{id}/content/{datapoint_id}). "
    "To re-evaluate the hook chain (formulas, rules, MDH) after the edit, follow up with "
    "rossum_refire_annotation mode='validate'. "
    "Each operation targets a DATAPOINT ID from the content tree "
    "(find them via rossum_get_annotation_content or rossum_get_annotation), NOT a schema_id. "
    "Operation shapes: replace a value — "
    "{\"op\": \"replace\", \"id\": <datapoint_id>, \"value\": {\"content\": {\"value\": \"<new>\"}}}; "
    "add a table row — {\"op\": \"add\", \"id\": <multivalue_id>, "
    "\"value\": [{\"schema_id\": \"<col>\", \"content\": {\"value\": \"<v>\"}}]}; "
    "remove a table row — {\"op\": \"remove\", \"id\": <row_datapoint_id>}. "
    "Section, multivalue and tuple containers cannot be replaced; only multivalue children can be "
    "removed. Returns a compact summary by default (operations applied + touched datapoints + "
    "status/blocker, same projection as rossum_get_annotation); use fields=[schema_ids] to read "
    "back specific fields, or view=\"verbose\" for the endpoint's full content-tree echo. "
    "This writes real data to the annotation, so it is a write operation.",
    {
        "type": "object",
        "required": ["annotation_id", "operations"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": (
                    "The annotation to edit. Must be in to_review, postponed, or reviewing "
                    "(own session only) status — the tool checks and refuses others."
                ),
            },
            "operations": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Content operations to apply in one call, each "
                    "{\"op\": \"replace|add|remove\", \"id\": <datapoint_id>, \"value\": {...}} — see the "
                    "tool description for the per-op shape. IDs are datapoint IDs from the content tree, "
                    "not schema_ids."
                ),
            },
            "view": {
                "type": "string",
                "enum": ["compact", "verbose"],
                "description": (
                    "compact (default): operations summary + the touched datapoints "
                    "(value, ocr, normalized, src, score — same projection as "
                    "rossum_get_annotation) + the annotation's status/blocker summary. "
                    "verbose: echo the endpoint's full response — the entire merged "
                    "content tree, which can be hundreds of KB."
                ),
            },
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional list of schema_ids: additionally project the post-update "
                    "content to just these fields/table columns (same fields/tables shape "
                    "as rossum_get_annotation, plus each datapoint's id and each row's "
                    "_row_id for follow-up operations). Pass a table's own schema_id to "
                    "get all its columns — the way to read back rows created by 'add' ops "
                    "without the full tree. Works with both views."
                ),
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_update_annotation_content(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    operations = arguments["operations"]
    # Status guard (best-effort pre-check — the write is not atomic with it):
    # content/operations needs no review lock and the API silently accepts edits
    # even on confirmed/exported annotations, so this check is the only thing
    # standing between the caller and a write to a document that already left
    # review.
    guard_code, guard_ann = _http_request_status(
        f"{base_url}/api/v1/annotations/{annotation_id}?fields=status,modifier")
    if guard_code != 200:
        _emit_http_error(request_id, guard_code, guard_ann)
        return
    if not isinstance(guard_ann, dict):
        tool_result(
            request_id,
            f"Annotation {annotation_id} pre-check returned an unexpected body — "
            "refusing to write blind.",
            is_error=True,
        )
        return
    ann_status = guard_ann.get("status")
    if ann_status not in ("to_review", "postponed", "reviewing"):
        tool_result(
            request_id,
            f"Annotation {annotation_id} is '{ann_status}' — refusing to edit content. "
            "The API would accept the edit even in this status, but writing to an "
            "annotation that already left review is almost always a mistake. If it is "
            "intentional, move it back first (rossum_patch_annotation status='to_review').",
            is_error=True,
        )
        return
    if ann_status == "reviewing":
        # A reviewing annotation is locked to whoever started the session (its
        # 'modifier'). The raw endpoint would still accept the write, but it
        # would mutate values under that user's live session — allow only when
        # the session belongs to the caller.
        holder = guard_ann.get("modifier")
        if holder:
            me_code, me = _http_request_status(f"{base_url}/api/v1/auth/user")
            if me_code != 200 or not isinstance(me, dict):
                detail = f"HTTP {me_code}" if me_code else "transport error"
                tool_result(
                    request_id,
                    f"Annotation {annotation_id} is 'reviewing' and the session owner "
                    f"could not be verified (whoami failed: {detail}) — refusing to "
                    "write into a possibly foreign review session.",
                    is_error=True,
                )
                return
            if me.get("url") != holder:
                tool_result(
                    request_id,
                    f"Annotation {annotation_id} is 'reviewing', locked to another user "
                    f"({holder}) — writing now would change values under their live "
                    "session. Wait for them to finish, or ask them to close the "
                    "annotation.",
                    is_error=True,
                )
                return
    result = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{annotation_id}/content/operations",
        method="POST", body={"operations": operations},
    )
    if result is None:
        return
    fields = arguments.get("fields")
    content_tree = (
        result.get("results")
        if isinstance(result, dict) and "results" in result
        else result
    )
    if not isinstance(content_tree, list):
        content_tree = []

    def fields_projection():
        # include_ids so the read-back carries the datapoint ids (and _row_id
        # tuple ids) needed to build follow-up replace/remove operations —
        # without them, rows created by 'add' ops would be unreachable except
        # through the full verbose echo.
        flat_fields, tables = _walk_compact_content(
            content_tree, fields=fields, include_ids=True)
        return {"fields": flat_fields, "tables": tables}

    if arguments.get("view") == "verbose":
        # Legacy shape: echo the endpoint's full response (entire content tree).
        out = {
            "annotation_id": annotation_id,
            "operations_applied": len(operations),
            "result": result,
        }
        if fields:
            out.update(fields_projection())   # don't silently drop a passed param
        tool_result(request_id, json.dumps(out, indent=2))
        return

    # Compact (default): the operations endpoint echoes the whole merged content
    # tree (~hundreds of KB on real annotations) — project it down to what the
    # caller acted on, reusing the rossum_get_annotation projection helpers.
    op_summary, removed_ids = [], []
    op_ids = set()
    for op in operations:
        if not isinstance(op, dict):
            continue
        op_summary.append({"op": op.get("op"), "id": op.get("id")})
        if op.get("op") == "remove":
            removed_ids.append(op.get("id"))
        elif op.get("id") is not None:
            op_ids.add(op.get("id"))

    touched = []

    def visit(node):
        if not isinstance(node, dict):
            return
        if node.get("category") == "datapoint" and node.get("id") in op_ids:
            touched.append({
                "id": node.get("id"),
                "schema_id": node.get("schema_id"),
                **_compact_datapoint(node),
            })
        for child in node.get("children") or ():
            visit(child)

    if op_ids:  # pure remove/add batches would traverse for a guaranteed-empty result
        for top in content_tree:
            visit(top)

    out = {
        "annotation_id": annotation_id,
        "operations_applied": len(operations),
        "operations": op_summary,
        "touched": touched,
        "removed_ids": removed_ids,
    }
    if fields:
        out.update(fields_projection())

    # Best-effort post-write read for the status/blocker summary. Uses the
    # never-raising status helper: the write already succeeded, so a failed
    # read-back must not turn this response into an error — but the failure
    # must be marked: a silent "blocker": null would be indistinguishable from
    # "no blocker" and could green-light confirming a still-blocked annotation.
    read_back_note = None
    ann_status, annotation = _http_request_status(
        f"{base_url}/api/v1/annotations/{annotation_id}")
    if ann_status == 200 and isinstance(annotation, dict):
        out["status"] = annotation.get("status")
        out["blocker"] = None
        blocker_url = annotation.get("automation_blocker")
        if blocker_url:
            b_status, b_payload = _http_request_status(blocker_url)
            if b_status == 200:
                out["blocker"] = _compact_blocker(b_payload)
            else:
                detail = f"HTTP {b_status}" if b_status else "transport error"
                out["blocker"] = (
                    f"read-back failed ({detail}) — blocker state unknown; "
                    "re-check with rossum_get_annotation"
                )
    else:
        detail = f"HTTP {ann_status}" if ann_status else "transport error"
        read_back_note = (
            f"annotation read-back failed ({detail}) — the operations were "
            "applied, but status/blocker are unknown; re-check with "
            "rossum_get_annotation"
        )

    out["_meta"] = {
        "view": "compact",
        "hint": (
            "Operations applied. 'touched' is the compact projection of the "
            "datapoints the operations targeted; pass fields=[schema_ids] to read "
            "back other fields — the projection includes datapoint ids and row "
            "_row_id values for follow-up operations (e.g. on rows created by "
            "'add') — or view=\"verbose\" for the full content tree the endpoint "
            "returns."
        ),
    }
    if read_back_note:
        out["_meta"]["read_back"] = read_back_note
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_upload_document",
    "Uploads a local document file (PDF/image/etc.) into a Rossum queue via the modern "
    "asynchronous /uploads API, polls until the resulting annotation is created, and returns "
    "its URL and id. Use to seed a sandbox, test extraction, or reproduce a customer document "
    "without leaving Claude Code. Write operation. Max payload 40 MB. The returned annotation "
    "may still be 'importing'; poll it with rossum_get_annotation.",
    {
        "type": "object",
        "required": ["file_path", "queue_id"],
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Path (absolute or relative to the server's CWD) to the local file to upload.",
            },
            "queue_id": {"type": "integer", "description": "ID of the queue to upload into."},
            "metadata": {
                "type": "object",
                "description": "Optional metadata object set on the new annotation (sent as a JSON string).",
            },
            "values": {
                "type": "object",
                "description": "Optional datapoint init values (sent as a JSON string), "
                               "e.g. {\"upload:organization_unit\": \"Sales\"}.",
            },
            "reject_identical": {
                "type": "boolean",
                "description": "If true, reject the upload when an identical document already exists.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_upload_document(request_id, arguments):
    import os

    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    file_path = arguments["file_path"]
    if not os.path.isfile(file_path):
        tool_result(request_id, f"File not found: {file_path}", is_error=True)
        return
    size = os.path.getsize(file_path)
    if size > 40 * 1024 * 1024:
        tool_result(
            request_id,
            f"File too large: {size} bytes ({size / 1024 / 1024:.1f} MB); limit is 40 MB.",
            is_error=True,
        )
        return
    with open(file_path, "rb") as fh:
        file_bytes = fh.read()
    filename = os.path.basename(file_path)
    metadata = arguments.get("metadata")
    values = arguments.get("values")
    queue_id = arguments["queue_id"]

    annotation_url = _upload_to_queue(
        request_id, base_url, queue_id, file_bytes, filename,
        metadata=json.dumps(metadata) if metadata is not None else None,
        values=json.dumps(values) if values is not None else None,
        reject_identical=arguments.get("reject_identical"),
    )
    if annotation_url is None:
        return
    aid = _id_from_url(annotation_url)

    # brief, non-fatal wait past 'importing' so fast queues report a ready status
    ann = _poll_until(
        lambda: _http_request(request_id, annotation_url),
        lambda a: a.get("status") not in ("importing", "created"),
        timeout=60,
    )
    if ann is None:
        return
    status = ann.get("status")

    out = {
        "annotation_id": aid,
        "annotation_url": annotation_url,
        "queue_id": queue_id,
        "filename": filename,
        "status": status,
    }
    if status in ("importing", "created"):
        out["note"] = "Annotation is still importing; poll with rossum_get_annotation."
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_import_email",
    "Simulate an INBOUND email via the async POST /emails/import API — the primitive for "
    "testing email-driven extensions (Email Body Converter, email_header:*/email_body:* schema "
    "fields, no-attachment bounce handling, inbox routing). Imports a raw email into an inbox "
    "and runs the full email.received pipeline (creates the email object + documents + "
    "annotations and fires hooks), then returns the created email with its annotation/document "
    "ids. Supply the message one of two ways: (a) raw_message_path — a ready .eml/RFC822 file "
    "sent as-is; or (b) describe it with subject/from_address/body_text/body_html/attachments "
    "and the tool assembles a valid MIME message (use body_html to exercise the Email Body "
    "Converter; omit attachments to exercise no-attachment bounce handling). Write operation; "
    "admin/organization_group_admin only. Empty 'annotations' is normal for bounce/no-attachment "
    "scenarios or while the pipeline is still importing — re-check with rossum_get_email. Clean "
    "up test runs with rossum_delete_annotation.",
    {
        "type": "object",
        "required": ["recipient"],
        "properties": {
            "recipient": {
                "type": "string",
                "description": "Email address of the destination inbox (must be an inbox within "
                               "the organization), e.g. the address shown on a queue's inbox.",
            },
            "raw_message_path": {
                "type": "string",
                "description": "Path (absolute or relative to the server's CWD) to a local "
                               ".eml/RFC822 file, sent verbatim as raw_message. Mutually "
                               "exclusive with the subject/body/attachments fields below.",
            },
            "subject": {"type": "string", "description": "Subject header (constructed-message mode)."},
            "from_address": {
                "type": "string",
                "description": "From header (constructed-message mode). Default a synthetic "
                               "sender. The sender receives any automated notifications.",
            },
            "to_address": {
                "type": "string",
                "description": "To header (constructed-message mode). Default: the recipient.",
            },
            "body_text": {
                "type": "string",
                "description": "Plain-text body (constructed-message mode).",
            },
            "body_html": {
                "type": "string",
                "description": "HTML body (constructed-message mode) — use to test the Email "
                               "Body Converter and email_body:text_html.",
            },
            "attachments": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Local file paths to attach (constructed-message mode). Omit for "
                               "a no-attachment email (tests bounce handling).",
            },
            "metadata": {
                "type": "object",
                "description": "Optional metadata object set on created annotations "
                               "(sent as a JSON string).",
            },
            "values": {
                "type": "object",
                "description": "Optional init values set on created annotations (sent as a JSON "
                               "string). All keys MUST start with 'emails_import:', "
                               "e.g. {\"emails_import:customer_id\": \"CUST-001\"}.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_import_email(request_id, arguments):
    import os

    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    recipient = arguments["recipient"]
    raw_path = arguments.get("raw_message_path")
    # Content keys decide constructed-message mode; from/to are modifiers, not content.
    content_keys = ("subject", "body_text", "body_html", "attachments")
    modifier_keys = ("from_address", "to_address")
    has_content = any(arguments.get(k) is not None for k in content_keys)
    has_any_construct = has_content or any(arguments.get(k) is not None for k in modifier_keys)

    if raw_path and has_any_construct:
        tool_result(
            request_id,
            "Provide either raw_message_path OR the subject/from/to/body/attachment fields, "
            "not both.",
            is_error=True,
        )
        return

    if raw_path:
        if not os.path.isfile(raw_path):
            tool_result(request_id, f"File not found: {raw_path}", is_error=True)
            return
        with open(raw_path, "rb") as fh:
            raw_bytes = fh.read()
        # Parse the sender/subject out of the supplied .eml so email resolution can narrow.
        from email import message_from_bytes
        parsed = message_from_bytes(raw_bytes)
        from_addr = parsed.get("From")
        subject = parsed.get("Subject")
    else:
        if not has_content:
            tool_result(
                request_id,
                "Provide raw_message_path, or describe the email with at least one of "
                "subject/body_text/body_html/attachments.",
                is_error=True,
            )
            return
        from_addr = arguments.get("from_address") or "claude-import@rossum-import.invalid"
        subject = arguments.get("subject")
        raw_bytes, err = _build_raw_email(
            from_addr=from_addr,
            to_addr=arguments.get("to_address") or recipient,
            subject=subject,
            body_text=arguments.get("body_text"),
            body_html=arguments.get("body_html"),
            attachment_paths=arguments.get("attachments"),
        )
        if err:
            tool_result(request_id, err, is_error=True)
            return

    size = len(raw_bytes)
    if size > 40 * 1024 * 1024:
        tool_result(
            request_id,
            f"Message too large: {size} bytes ({size / 1024 / 1024:.1f} MB); limit is 40 MB.",
            is_error=True,
        )
        return

    metadata = arguments.get("metadata")
    values = arguments.get("values")
    email_url = _import_email(
        request_id, base_url, recipient, raw_bytes, from_addr=from_addr, subject=subject,
        metadata=json.dumps(metadata) if metadata is not None else None,
        values=json.dumps(values) if values is not None else None,
    )
    if email_url is None:
        return

    # Annotations populate asynchronously as documents process. Poll briefly; an empty
    # list is a valid outcome (no-attachment/bounce), not an error. Note: a slow
    # converter/extraction hook can also create a document + annotation after this
    # window — including the Email Body Converter, which adds the document async ~10–60s
    # in — so an empty result here is "nothing yet", not a definitive bounce.
    email = _poll_until(
        lambda: _http_request(request_id, email_url),
        lambda e: bool(e.get("annotations")),
        timeout=60,
    )
    if email is None:
        return

    annotation_urls = email.get("annotations") or []
    document_urls = email.get("documents") or []
    out = {
        "email_id": _id_from_url(email_url),
        "email_url": email_url,
        "recipient": recipient,
        "subject": email.get("subject"),
        "type": email.get("type"),
        "queue": email.get("queue"),
        "documents": document_urls,
        "annotations": annotation_urls,
        "annotation_ids": [_id_from_url(u) for u in annotation_urls],
        "annotation_counts": email.get("annotation_counts"),
    }
    if not annotation_urls:
        if document_urls:
            out["note"] = (
                "Documents were created but annotations are not ready yet; the pipeline is "
                "still importing. Re-check with rossum_get_email / rossum_get_annotation."
            )
        else:
            out["note"] = (
                "No documents or annotations on the email. Expected for a no-attachment/bounce "
                "email; also possible if an async hook (e.g. the Email Body Converter) hasn't "
                "created the document yet. Re-check with rossum_get_email."
            )
    tool_result(request_id, json.dumps(out, indent=2))


@_tool(
    "rossum_refire_annotation",
    "Re-fire an annotation through the hook chain — the main inner-loop iteration primitive. "
    "Four modes:\n"
    "  - 'validate' (default, fastest): start → content/validate(actions) → cancel-in-finally. "
    "Fires hooks listening on 'user_update' and 'started' actions. Returns the resulting "
    "compact annotation view (same shape as rossum_get_annotation).\n"
    "  - 'toggle': PATCH status postponed → to_review → wait → read. Fires status-listening "
    "hooks via 'annotation_status.changed'. Whether the transition ALSO emits "
    "'annotation_content.started' is UNVERIFIED and sits against a measurement showing a status "
    "PATCH emitting 'annotation_status.changed' only, with no recompute — so do not rely on this "
    "mode to re-run the content chain; mode='validate' is the primitive for that. Slower; use "
    "when soft validate is genuinely not enough.\n"
    "  - 'reextract' (preferred for initialize hooks): PATCH status→'importing' with "
    "rir_poll_id=null and messages=[] — the API call behind the UI's Re-extract button — then "
    "poll past 'importing'. Fires 'annotation_content.initialize' and re-runs OCR/extraction "
    "IN PLACE: same annotation id, no new document blob. CAVEAT: re-extraction REPLACES existing "
    "extracted content, so never point it at a document a human has been working on — use "
    "'reupload' when the original must stay pristine.\n"
    "  - 'reupload': fetch source PDF → upload to same queue → poll past 'importing' → "
    "auto-restore if the new annotation lands in 'deleted' (defensive: handles customer-custom "
    "dedup hooks that PATCH status:deleted on initialize. The stock Rossum Duplicate Handling "
    "extension only flags duplicates, it does not transition status — so this branch typically "
    "does not fire on stock setups). Use when iterating on initialize hooks or OCR-adjacent "
    "logic. Produces a NEW annotation ID (returned in response).\n"
    "Always returns the compact merged view (metadata + fields + tables + blocker + recent "
    "hook logs) plus a _refire section describing what was done. Raw payload cached to "
    ".rossum-cache/annotations/<aid>.json.",
    {
        "type": "object",
        "required": ["annotation_id"],
        "properties": {
            "annotation_id": {
                "type": "integer",
                "description": "The source annotation ID to re-fire.",
            },
            "mode": {
                "type": "string",
                "enum": ["validate", "toggle", "reextract", "reupload"],
                "description": "Re-fire pattern (default: 'validate').",
            },
            "actions": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "validate mode only — hook actions to fire. ['user_update'] and "
                    "['user_update', 'started'] are the combinations known to work; other action "
                    "names were not probed. ['started'] alone is rejected with "
                    "HTTP 400 (\"Selected actions: [HookActions.started] not allowed.\"). "
                    "Default ['user_update', 'started']."
                ),
            },
            "wait_seconds": {
                "type": "integer",
                "description": "toggle mode only — seconds to wait between to_review and read-back (default 15).",
            },
            "poll_timeout": {
                "type": "integer",
                "description": "reextract/reupload modes — max seconds to wait for the annotation to leave 'importing' (default 180).",
            },
            "view": {
                "type": "string",
                "enum": ["compact", "verbose"],
                "description": "Projection of the final response (default 'compact').",
            },
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional schema_id filter applied to the final compact view.",
            },
            "hook_logs": {
                "type": "integer",
                "description": "Number of recent hook log entries in the final response (default 10, max 50, 0 to skip).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_refire_annotation(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    annotation_id = arguments["annotation_id"]
    mode = arguments.get("mode", "validate")
    view = arguments.get("view", "compact")
    fields = arguments.get("fields")
    hook_logs_n = arguments.get("hook_logs", 10)
    if hook_logs_n is None:
        hook_logs_n = 10
    hook_logs_n = max(0, min(int(hook_logs_n), 50))

    refire_meta = {"mode": mode, "source_annotation_id": annotation_id}
    target_aid = annotation_id

    if mode == "validate":
        actions = arguments.get("actions") or ["user_update", "started"]
        # start (returns 204 No Content)
        start_status = _http_request(
            request_id, f"{base_url}/api/v1/annotations/{annotation_id}/start",
            method="POST", parse_json=False,
        )
        if start_status is None or not (200 <= start_status < 300):
            if start_status is not None:
                tool_result(request_id, f"Start returned HTTP {start_status}.", is_error=True)
            return
        try:
            # validate
            validate_resp = _http_request(
                request_id,
                f"{base_url}/api/v1/annotations/{annotation_id}/content/validate",
                method="POST", body={"actions": actions},
            )
            if validate_resp is None:
                return
            refire_meta["actions"] = actions
            updated = validate_resp.get("updated_datapoints", []) if isinstance(validate_resp, dict) else []
            refire_meta["updated_datapoints_count"] = len(updated)
        finally:
            # cancel — silent, tolerate 409 (already not in reviewing)
            _http_request_silent(
                f"{base_url}/api/v1/annotations/{annotation_id}/cancel", method="POST",
            )

    elif mode == "toggle":
        wait_seconds = int(arguments.get("wait_seconds", 15))
        for next_status in ("postponed", "to_review"):
            patch_resp = _http_request(
                request_id, _resource_url(base_url, "annotations", annotation_id),
                method="PATCH", body={"status": next_status},
            )
            if patch_resp is None:
                return
        refire_meta["wait_seconds"] = wait_seconds
        time.sleep(wait_seconds)

    elif mode == "reextract":
        # The API call behind the UI's Re-extract button — undocumented in the public
        # OpenAPI spec. Clearing rir_poll_id is what makes the platform re-run extraction
        # rather than re-serve the previous result; messages=[] drops stale hook messages.
        # Unlike reupload this re-imports IN PLACE, so target_aid stays the source id.
        poll_timeout = int(arguments.get("poll_timeout", 180))
        patch_resp = _http_request(
            request_id, _resource_url(base_url, "annotations", annotation_id),
            method="PATCH",
            body={"status": "importing", "rir_poll_id": None, "messages": []},
        )
        if patch_resp is None:
            return
        settled = _poll_until(
            lambda: _http_request(
                request_id, _resource_url(base_url, "annotations", annotation_id)
            ),
            lambda a: a.get("status") not in ("importing", "created"),
            timeout=poll_timeout,
        )
        if settled is None:
            return
        refire_meta["poll_timeout"] = poll_timeout
        refire_meta["final_status"] = settled.get("status")
        if settled.get("status") in ("importing", "created"):
            refire_meta["timed_out"] = True

    elif mode == "reupload":
        poll_timeout = int(arguments.get("poll_timeout", 180))
        # 1. fetch source annotation
        source_ann = _http_request(
            request_id, _resource_url(base_url, "annotations", annotation_id),
        )
        if source_ann is None:
            return
        document_url = source_ann.get("document")
        queue_url = source_ann.get("queue")
        if not document_url or not queue_url:
            tool_result(request_id, "Source annotation missing document or queue URL.", is_error=True)
            return
        # 2. document → content URL + filename
        document = _http_request(request_id, document_url)
        if document is None:
            return
        content_url = document.get("content")
        original_name = document.get("original_file_name") or f"refire_{annotation_id}.pdf"
        if not content_url:
            tool_result(request_id, "Document missing content URL.", is_error=True)
            return
        # 3. download PDF bytes (raw, no JSON parse)
        pdf_bytes = _http_get_bytes(request_id, content_url)
        if pdf_bytes is None:
            return
        # 4. upload via the modern /uploads API (shared helper handles the
        #    202 -> task -> upload -> annotation async chain)
        queue_id = queue_url.rstrip("/").rsplit("/", 1)[-1]
        # content_type pinned to application/pdf to preserve the pre-migration reupload
        # behavior (it always sent application/pdf regardless of the source extension).
        new_url = _upload_to_queue(
            request_id, base_url, queue_id, pdf_bytes, original_name,
            content_type="application/pdf", poll_timeout=poll_timeout,
        )
        if new_url is None:
            return
        target_aid = int(new_url.rstrip("/").rsplit("/", 1)[-1])
        refire_meta["target_annotation_id"] = target_aid
        # 5. poll past 'importing'
        new_ann = _poll_until(
            lambda: _http_request(request_id, _resource_url(base_url, "annotations", target_aid)),
            lambda a: a.get("status") not in ("importing", "created"),
            timeout=poll_timeout,
        )
        if new_ann is None:
            return
        # 6. Dedup auto-restore — defensive for customer-custom hooks that PATCH
        # status:deleted on annotation_content.initialize. The stock Duplicate
        # Handling extension does not transition status (its valid actions are
        # fill_field, forward_annotation, mark_duplicate, show_message,
        # stop_automation, apply_label), so this branch typically does not fire.
        # When a customer customization does delete, restoring keeps the
        # iteration loop alive.
        if isinstance(new_ann, dict) and new_ann.get("status") == "deleted":
            refire_meta["dedup_restore"] = True
            restore = _http_request(
                request_id, _resource_url(base_url, "annotations", target_aid),
                method="PATCH", body={"status": "to_review"},
            )
            if restore is None:
                return

    else:
        tool_result(request_id, f"Unknown mode: {mode!r}", is_error=True)
        return

    # Build compact response for the final annotation (same shape as rossum_get_annotation)
    annotation = _http_request(request_id, _resource_url(base_url, "annotations", target_aid))
    if annotation is None:
        return
    content_resp = _http_request(
        request_id, f"{base_url}/api/v1/annotations/{target_aid}/content"
    )
    if content_resp is None:
        return
    content_tree = (
        content_resp.get("results")
        if isinstance(content_resp, dict) and "results" in content_resp
        else content_resp
    )
    if not isinstance(content_tree, list):
        content_tree = []
    blocker_payload = None
    blocker_url = annotation.get("automation_blocker")
    if blocker_url:
        blocker_payload = _http_request(request_id, blocker_url)
        if blocker_payload is None:
            return
    hook_log_entries = []
    if hook_logs_n > 0:
        params = urlencode([
            ("annotation", target_aid),
            ("page_size", hook_logs_n),
            ("ordering", "-timestamp"),
        ])
        hook_logs_resp = _http_request(
            request_id, f"{base_url}/api/v1/hooks/logs?{params}",
        )
        if hook_logs_resp is None:
            return
        hook_log_entries = (
            hook_logs_resp.get("results", []) if isinstance(hook_logs_resp, dict) else []
        )
    compact = _build_annotation_compact_response(
        annotation, content_tree, blocker_payload, hook_log_entries,
        view=view, fields=fields,
    )
    raw_payload = {
        "annotation": annotation,
        "content": content_tree,
        "automation_blocker": blocker_payload,
        "hook_logs": hook_log_entries,
    }
    cache_path = _cache_full_payload(target_aid, raw_payload)
    compact["_refire"] = refire_meta
    compact["_meta"] = {
        "view": view,
        "fields_filter": fields,
        "hook_logs_returned": len(hook_log_entries),
        "full_payload_cache": cache_path,
        "hint": (
            f"Refire {mode!r} completed. Compact view of target annotation {target_aid}. "
            "For raw payload (positions, OCR coords, full hook logs): Read the file at "
            "full_payload_cache, or call with view='verbose'."
        ),
    }
    tool_result(request_id, json.dumps(compact, indent=2))


@_tool(
    "rossum_list_connectors",
    "Lists all connectors (export integrations) in the Rossum organization. "
    "Connectors define where confirmed documents are exported to.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_connectors(request_id, arguments):
    params = [("page_size", 100)]
    if "queue" in arguments:
        params.append(("queue", arguments["queue"]))
    _rossum_list(request_id, "/api/v1/connectors", params, pick_fields=_CONNECTOR_FIELDS)


@_tool(
    "rossum_list_emails",
    "Lists emails associated with queues. Emails represent incoming messages (with document "
    "attachments) and outgoing auto-replies. Use this to find email IDs for rossum_get_email.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID.",
            },
            "type": {
                "type": "string",
                "description": "Filter by type: 'incoming' or 'outgoing'.",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum emails to return (default: 50, max: 500).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_emails(request_id, arguments):
    max_results = min(arguments.get("max_results", 50), 500)
    params = [("page_size", min(max_results, 100))]
    if "queue" in arguments:
        params.append(("queue", arguments["queue"]))
    if "type" in arguments:
        params.append(("type", arguments["type"]))
    _rossum_list(
        request_id, "/api/v1/emails", params,
        max_results=max_results, pick_fields=_EMAIL_FIELDS,
    )


@_tool(
    "rossum_get_email",
    "Retrieves full details of a single email including subject, sender, recipients, "
    "plain text and HTML body, linked documents and annotations, and thread info. "
    "Use rossum_list_emails first to find email IDs.",
    {
        "type": "object",
        "required": ["email_id"],
        "properties": {
            "email_id": {
                "type": "integer",
                "description": "The email ID.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_get_email(request_id, arguments):
    _rossum_get(request_id, f"/api/v1/emails/{arguments['email_id']}")


@_tool(
    "rossum_list_email_threads",
    "Lists email threads. Threads group related incoming and outgoing emails together. "
    "Use this to get an overview of email conversations per queue.",
    {
        "type": "object",
        "properties": {
            "queue": {
                "type": "integer",
                "description": "Filter by queue ID.",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum threads to return (default: 50, max: 500).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_list_email_threads(request_id, arguments):
    max_results = min(arguments.get("max_results", 50), 500)
    params = [("page_size", min(max_results, 100))]
    if "queue" in arguments:
        params.append(("queue", arguments["queue"]))
    _rossum_list(
        request_id, "/api/v1/email_threads", params,
        max_results=max_results, pick_fields=_EMAIL_THREAD_FIELDS,
    )


# Email template type enum (from the API spec). Only `rejection` and `custom`
# can be manually created/deleted; the other two are system-managed defaults.
_EMAIL_TEMPLATE_TYPES = (
    "rejection", "rejection_default",
    "email_with_no_processable_attachments", "custom",
)


@_tool(
    "rossum_create_email_template",
    "Creates an email template — the subject/body used for Rossum's automated emails "
    "(rejection replies, no-attachment replies, custom notifications fired by email "
    "triggers). Scoped to one queue. `type` defaults to 'custom'; note only 'rejection' "
    "and 'custom' templates can be created/deleted via the API (the other two types are "
    "system-managed defaults). `message` is an HTML subset; `to`/`cc`/`bcc` are arrays "
    "of {email, name} objects (template variables are allowed in the email field). "
    "This is a write operation. Preview the result with rossum_render_email_template.",
    {
        "type": "object",
        "required": ["name", "queue_id"],
        "properties": {
            "name": {"type": "string", "description": "Display name for the template."},
            "queue_id": {"type": "integer", "description": "Queue ID this template belongs to."},
            "type": {
                "type": "string",
                "enum": list(_EMAIL_TEMPLATE_TYPES),
                "description": (
                    "Template type (default 'custom'). Only 'rejection' and 'custom' "
                    "are manually creatable; 'rejection_default' and "
                    "'email_with_no_processable_attachments' are system-managed."
                ),
            },
            "subject": {"type": "string", "description": "Email subject line."},
            "message": {"type": "string", "description": "Email body (HTML subset)."},
            "automate": {
                "type": "boolean",
                "description": "Send automatically on the triggering action (default true).",
            },
            "to": {
                "type": "array", "items": {"type": "object"},
                "description": "Recipients: array of {email, name} objects (email may contain template variables).",
            },
            "cc": {
                "type": "array", "items": {"type": "object"},
                "description": "CC recipients: array of {email, name} objects.",
            },
            "bcc": {
                "type": "array", "items": {"type": "object"},
                "description": "BCC recipients: array of {email, name} objects.",
            },
            "triggers": {
                "type": "array", "items": {"type": "integer"},
                "description": "Trigger IDs to link to this template.",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_create_email_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    body = {
        "name": arguments["name"],
        "queue": _resource_url(base_url, "queues", arguments['queue_id']),
    }
    for key in ("type", "subject", "message", "automate", "to", "cc", "bcc"):
        if key in arguments:
            body[key] = arguments[key]
    if "triggers" in arguments:
        body["triggers"] = _resource_urls(base_url, "triggers", arguments["triggers"])
    _rossum_post(request_id, "/api/v1/email_templates", body)


@_tool(
    "rossum_patch_email_template",
    "Updates an existing email template — the everyday edit path. Only provide the "
    "fields you want to change; unspecified fields are left untouched. Use to tweak "
    "subject/message, toggle automate, change recipients, or rescope the queue. "
    "This is a write operation.",
    {
        "type": "object",
        "required": ["email_template_id"],
        "properties": {
            "email_template_id": {"type": "integer", "description": "The email template ID to update."},
            "name": {"type": "string", "description": "New display name."},
            "queue_id": {"type": "integer", "description": "Move the template to this queue ID."},
            "type": {
                "type": "string",
                "enum": list(_EMAIL_TEMPLATE_TYPES),
                "description": "New template type.",
            },
            "subject": {"type": "string", "description": "New subject line."},
            "message": {"type": "string", "description": "New body (HTML subset)."},
            "automate": {"type": "boolean", "description": "Enable/disable automatic sending."},
            "to": {"type": "array", "items": {"type": "object"}, "description": "Replace TO recipients."},
            "cc": {"type": "array", "items": {"type": "object"}, "description": "Replace CC recipients."},
            "bcc": {"type": "array", "items": {"type": "object"}, "description": "Replace BCC recipients."},
            "triggers": {
                "type": "array", "items": {"type": "integer"},
                "description": "Replace linked trigger IDs (full list).",
            },
        },
        "additionalProperties": False,
    },
    annotations=_WRITE,
)
def handle_patch_email_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    template_id = arguments["email_template_id"]
    body = {}
    for key in ("name", "type", "subject", "message", "automate", "to", "cc", "bcc"):
        if key in arguments:
            body[key] = arguments[key]
    if "queue_id" in arguments:
        body["queue"] = _resource_url(base_url, "queues", arguments['queue_id'])
    if "triggers" in arguments:
        body["triggers"] = _resource_urls(base_url, "triggers", arguments["triggers"])
    _rossum_patch(request_id, f"/api/v1/email_templates/{template_id}", body)


@_tool(
    "rossum_delete_email_template",
    "Deletes an email template. This is a destructive operation that cannot be undone. "
    "Only 'rejection' and 'custom' templates can be deleted.",
    {
        "type": "object",
        "required": ["email_template_id"],
        "properties": {
            "email_template_id": {"type": "integer", "description": "The email template ID to delete."},
        },
        "additionalProperties": False,
    },
    annotations=_DESTRUCTIVE,
)
def handle_delete_email_template(request_id, arguments):
    _rossum_delete(request_id, f"/api/v1/email_templates/{arguments['email_template_id']}")


# POST endpoint, but a pure preview (renders, does not send) -> annotated
# _READ_ONLY so it does not trigger a write-permission prompt, mirroring
# rossum_search_annotations_advanced. The spec describes document_list as
# "simulate sending" — nothing is actually dispatched.
@_tool(
    "rossum_render_email_template",
    "Renders an email template into its final subject + body without sending anything — "
    "the debugging gem for previewing a template against real data. POST but read-only "
    "(it simulates, it does not send). Supply `annotation_list` to fill annotation.content "
    "placeholders, `parent_email` to render reply context, `template_values` for ad-hoc "
    "variables, and `to`/`cc`/`bcc` to preview rendered recipient addresses. Returns the "
    "rendered subject, message, and resolved recipients.",
    {
        "type": "object",
        "required": ["email_template_id"],
        "properties": {
            "email_template_id": {"type": "integer", "description": "The email template ID to render."},
            "annotation_list": {
                "type": "array", "items": {"type": "integer"},
                "description": "Annotation IDs used to render annotation.content placeholders.",
            },
            "document_list": {
                "type": "array", "items": {"type": "integer"},
                "description": "Document IDs to simulate sending over email (no email is actually sent).",
            },
            "parent_email": {
                "type": "string",
                "description": "Parent email URL to render reply context against.",
            },
            "template_values": {
                "type": "object",
                "description": "Ad-hoc values to fill template variables.",
            },
            "to": {"type": "array", "items": {"type": "object"}, "description": "Recipient templates to render."},
            "cc": {"type": "array", "items": {"type": "object"}, "description": "CC recipient templates to render."},
            "bcc": {"type": "array", "items": {"type": "object"}, "description": "BCC recipient templates to render."},
        },
        "additionalProperties": False,
    },
    annotations=_READ_ONLY,
)
def handle_render_email_template(request_id, arguments):
    base_url, _ = _ensure_connection(request_id)
    if not base_url:
        return
    template_id = arguments["email_template_id"]
    body = {}
    for key in ("template_values", "to", "cc", "bcc"):
        if key in arguments:
            body[key] = arguments[key]
    if "parent_email" in arguments:
        body["parent_email"] = arguments["parent_email"]
    if "annotation_list" in arguments:
        body["annotation_list"] = _resource_urls(base_url, "annotations", arguments["annotation_list"])
    if "document_list" in arguments:
        body["document_list"] = _resource_urls(base_url, "documents", arguments["document_list"])
    _rossum_post(request_id, f"/api/v1/email_templates/{template_id}/render", body)


# --- Main loop ---


def main():
    while True:
        message = read_message()
        if message is None:
            break

        if not isinstance(message, dict):
            continue

        method = message.get("method")
        request_id = message.get("id")

        try:
            if method == "initialize":
                global _client_capabilities, _client_name
                _client_capabilities = message.get("params", {}).get("capabilities", {})
                _client_name = (message.get("params", {}).get("clientInfo") or {}).get("name", "")
                respond(request_id, {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "rossum-api", "version": _SERVER_VERSION},
                    "instructions": (
                        "SAFETY RULE — confirmation before writes: "
                        "Do NOT call any write, update, patch, create, or delete tool "
                        "unless the user has explicitly requested or approved the operation. "
                        "This includes all rossum_create_*, rossum_patch_*, rossum_delete_* tools, "
                        "all data_storage write tools (insert, update, delete, replace, bulk_write, drop), "
                        "and any prd2 push/deploy or rdc sync (other than --dry-run / --no-push) commands. "
                        "Read-only tools (list, get, find, aggregate, whoami) are fine without confirmation. "
                        "When in doubt, describe what you intend to do and ask first. "
                        "ANNOTATION URL RULE — IDs from browser links: "
                        "Rossum browser URLs look like https://<org>.rossum.app/document/<ID> "
                        "(and …/annotation/<ID>). In BOTH cases <ID> is the ANNOTATION id, despite "
                        "the 'document' path segment — it is NOT a document id. Pass it to "
                        "rossum_get_annotation, never to rossum_get_document. A document id only "
                        "appears inside an annotation's 'document' URL field. "
                        "TOKEN RULE — a bare 40-character hex string is a token, not a commit SHA: "
                        "when the user's message contains a loose 40-char hex string (especially "
                        "alongside an org or environment word like 'prod'), treat it as a Rossum API "
                        "token FIRST — pass it to rossum_set_token, or test it with "
                        "GET {api_base}/auth/user — before reading it as a git commit SHA or "
                        "anything else. This is a RECOGNITION rule and it applies to the user's "
                        "message, before any tool call: what to do once a call has come back "
                        "unauthenticated is enforced separately by the plugin's auth-guard hook. "
                        "CONNECTION RULE — connect from the project folder, never ask for a pasted "
                        "token first: when a Rossum tool says not connected and the session has a "
                        "project folder holding rdc.toml (rdc) or prd_config.yaml (prd2), call "
                        "rossum_set_token with project_dir = that folder's absolute local path (in "
                        "Cowork the connected folder's path on the user's machine, never "
                        "/home/claude) — add project_env (rdc env / prd2 org folder) if the error "
                        "says several envs hold a token. The server reads the project's own token; "
                        "you never open the credential file. If it reports the token rejected or "
                        "missing, do what its message says: in Cowork relay the refresh step to the "
                        "user verbatim (rdc: `rdc auth <env>` in a terminal in that folder; prd2: a "
                        "new `token:` line in <org-folder>/credentials.yaml), wait for them, then "
                        "call rossum_set_token with project_dir again; in Claude Code ask the user "
                        "for a fresh token and connect with it. Either way, say so to the user at once and "
                        "ask whether to wait for the fix or continue from local files only — never "
                        "fall back to local files silently, and never tell the user there is no "
                        "Rossum access or no Rossum tool without having called rossum_set_token first. "
                        "The same applies when a token "
                        "expires mid-session. "
                        "EDITING RULE — local file workflow: "
                        "When modifying hook code or formula logic in a prd project, only edit the local .py files. "
                        "Never edit the code field in hook JSON or the formula property in schema.json — "
                        "prd2 push syncs .py files into JSON automatically. "
                        "Do not call rossum_patch_hook or rossum_patch_schema to push code changes that "
                        "should go through prd2 push instead. "
                        "The same holds in an rdc project (rdc.toml at the root, files under envs/<env>/): "
                        "edit the sidecar .py and push with `rdc sync <env>` after a `--dry-run`; never run "
                        "prd2 in an rdc project or rdc in a prd2 one. "
                        "NAMING RULE — never infer an argument name, the conventions differ by surface: "
                        "tools on the Rossum REST surface are snake_case (annotation_id, hook_id, "
                        "out_file_path; rossum_list_hooks takes `queue`, NOT `queue_id`; searches take "
                        "`max_results`, NOT `page_size`), while data_storage_* tools deliberately keep "
                        "MongoDB's own camelCase (collectionName, indexName, nameOnly, dropTarget, "
                        "numPartitions, searchAnalyzer) so an Atlas definition can be pasted verbatim. "
                        "rossum_get's `path` must start with /api/v1/ or be a full org URL — it is not "
                        "relative to the API root. Unknown keys are rejected on purpose rather than "
                        "silently dropped, so read the tool schema before the first call instead of "
                        "spending a round trip on a guess. "
                        "SEARCH CLAUSE RULE — content clauses in rossum_search_annotations_advanced are "
                        "keyed \"field.<schema_id>.<string|number|date>\": the type suffix is REQUIRED. "
                        "\"field.document_id\" is not a valid clause — write "
                        "\"field.document_id.string\". This is a RECOGNITION rule: get the key shape "
                        "right as you write the query, because the suffix is easy to drop and the "
                        "resulting error points at the wrong thing."
                    ),
                })
            elif method == "notifications/initialized":
                pass
            elif method == "tools/list":
                respond(request_id, {"tools": list(TOOLS.values())})
            elif method == "tools/call":
                params = message.get("params", {})
                name = params.get("name")
                handler = HANDLERS.get(name)
                if handler:
                    arguments = params.get("arguments") or {}
                    validation_error = _validate_tool_arguments(name, arguments)
                    if validation_error:
                        tool_result(request_id, validation_error, is_error=True)
                    else:
                        global _current_tool
                        _current_tool = name
                        try:
                            handler(request_id, arguments)
                        finally:
                            _current_tool = None
                else:
                    tool_result(request_id, f"Unknown tool: {name}", is_error=True)
            elif method == "ping":
                respond(request_id, {})
            elif request_id is not None:
                respond_error(request_id, -32601, f"Method not found: {method}")
        except Exception as e:
            _log(f"Error handling {method}: {e}")
            if request_id is not None:
                respond_error(request_id, -32603, f"Internal error: {e}")


if __name__ == "__main__":
    main()
