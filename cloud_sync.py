import base64
import datetime
import hashlib
import http.server
import json
import os
import platform
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

import database
from platform_utils import get_config_dir, get_config_path

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URI = "https://www.googleapis.com/oauth2/v2/userinfo"
DRIVE_FILES_URI = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_URI = "https://www.googleapis.com/upload/drive/v3/files"


def _get_oauth_client():
    """Load Google OAuth Client ID and Secret from google_oauth.json or env vars."""
    env_id = os.environ.get("TIMETRACKER_GOOGLE_CLIENT_ID", "").strip()
    env_secret = os.environ.get("TIMETRACKER_GOOGLE_CLIENT_SECRET", "").strip()
    if env_id and env_secret:
        return env_id, env_secret

    candidates = [
        os.path.join(get_config_dir(), "google_oauth.json"),
        os.path.join(getattr(sys, "_MEIPASS", ""), "google_oauth.json") if getattr(sys, "frozen", False) else "",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "google_oauth.json"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try:
                with open(path, "r") as f:
                    raw = json.load(f)
                installed = raw.get("installed") or raw.get("web") or raw
                cid = installed.get("client_id", "").strip()
                csec = installed.get("client_secret", "").strip()
                if cid and csec:
                    return cid, csec
            except Exception as e:
                print(f"[CloudSync] Error reading {path}: {e}")

    raise RuntimeError(
        "Google OAuth credentials not found. Place google_oauth.json in the app folder "
        "or set TIMETRACKER_GOOGLE_CLIENT_ID / TIMETRACKER_GOOGLE_CLIENT_SECRET."
    )

DRIVE_SCOPES = (
    "https://www.googleapis.com/auth/drive.file "
    "https://www.googleapis.com/auth/userinfo.email"
)
DRIVE_FOLDER_NAME = "LocalTimeTracker"
SYNC_INTERVAL_SECONDS = 3600  # 1 hour


def _get_token_path():
    return os.path.join(get_config_dir(), "gdrive_token.json")


def get_current_platform():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "linux"


def get_device_info():
    """Return (and persist) a stable device_id, device_name, and platform."""
    config_path = get_config_path()
    data = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                data = json.load(f)
        except Exception:
            data = {}

    plat = get_current_platform()
    node = platform.node() or "device"
    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in node).strip("-") or "device"

    if not data.get("device_id"):
        short_id = uuid.uuid4().hex[:8]
        data["device_id"] = f"{plat}-{slug[:24]}-{short_id}"
        data["device_name"] = node
        data["platform"] = plat
        try:
            with open(config_path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"[CloudSync] Could not save device_id to config: {e}")

    return {
        "device_id": data["device_id"],
        "device_name": data.get("device_name", node),
        "platform": data.get("platform", plat),
    }


def set_device_name(new_name):
    """Update the human-readable device_name stored in config.json."""
    cleaned = (new_name or "").strip()
    if not cleaned:
        return
    get_device_info()  # Ensure device_id exists first
    config_path = get_config_path()
    data = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                data = json.load(f)
        except Exception:
            data = {}
    data["device_name"] = cleaned
    with open(config_path, "w") as f:
        json.dump(data, f, indent=2)


def load_token_data():
    token_path = _get_token_path()
    if not os.path.exists(token_path):
        return None
    try:
        with open(token_path, "r") as f:
            return json.load(f)
    except Exception:
        return None


def save_token_data(token_data):
    token_path = _get_token_path()
    with open(token_path, "w") as f:
        json.dump(token_data, f, indent=2)


def is_connected():
    data = load_token_data()
    return bool(data and data.get("refresh_token"))


def get_sync_status():
    """Return a dict describing connection state, email, and last sync time."""
    data = load_token_data()
    if not data or not data.get("refresh_token"):
        return {"connected": False, "email": None, "last_sync": None}
    return {
        "connected": True,
        "email": data.get("email"),
        "last_sync": data.get("last_sync"),
    }


def disconnect_google_drive():
    """Remove saved Google Drive OAuth credentials."""
    token_path = _get_token_path()
    if os.path.exists(token_path):
        os.remove(token_path)


def _http_json(url, method="GET", headers=None, body=None):
    req_headers = dict(headers or {})
    data = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _http_form(url, params):
    encoded = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_valid_access_token():
    data = load_token_data()
    if not data or not data.get("refresh_token"):
        raise RuntimeError("Google Drive is not connected.")

    now = datetime.datetime.now(datetime.timezone.utc).timestamp()
    if data.get("access_token") and data.get("expires_at", 0) > now + 60:
        return data["access_token"]

    client_id, client_secret = _get_oauth_client()
    try:
        refreshed = _http_form(
            GOOGLE_TOKEN_URI,
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": data["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            pass
        if "invalid_grant" in err_body or e.code in (400, 401):
            disconnect_google_drive()
            raise RuntimeError(
                "Google Drive session expired or was revoked. Please reconnect Google Drive in Settings."
            )
        raise
    data["access_token"] = refreshed["access_token"]
    data["expires_at"] = now + int(refreshed.get("expires_in", 3600))
    save_token_data(data)
    return data["access_token"]


def connect_google_drive(timeout_seconds=180):
    """
    Launch browser OAuth2 PKCE flow and wait for localhost callback.
    Returns (True, email) on success, or (False, error_message).
    """
    try:
        client_id, client_secret = _get_oauth_client()
    except Exception as e:
        return False, str(e)

    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(24)

    result = {"code": None, "error": None}
    done_event = threading.Event()

    auth_url_holder = {"url": ""}

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/start":
                auth_url = auth_url_holder["url"]
                self._send_html(
                    "<div style='max-width:520px;margin:0 auto;background:#1c1c1e;"
                    "border:1px solid #27272a;border-radius:12px;padding:32px;text-align:left;'>"
                    "<h2 style='margin-top:0;color:#f4f4f5;'>Connect Google Drive</h2>"
                    "<p style='color:#a1a1aa;line-height:1.5;'>"
                    "Your time tracking data stays 100% private in your own Google Drive inside a "
                    "<strong style='color:#f4f4f5;'>LocalTimeTracker</strong> folder.</p>"
                    "<ol style='color:#d4d4d8;line-height:1.8;padding-left:20px;'>"
                    "<li>Click <strong>Continue to Google Sign-In</strong> below.</li>"
                    "<li>Choose your Google account.</li>"
                    "<li><strong style='color:#22d3ee;'>Important:</strong> On the permissions screen, "
                    "make sure to <strong>check the Google Drive box</strong> so TimeTracker can create and sync its folder.</li>"
                    "<li>Return to the app once it says connected.</li>"
                    "</ol>"
                    "<div style='margin-top:24px;text-align:center;'>"
                    f"<a href='{auth_url}' style='display:inline-block;background:#7963d2;color:#ffffff;"
                    "text-decoration:none;font-weight:bold;padding:12px 24px;border-radius:8px;'>"
                    "Continue to Google Sign-In &rarr;</a></div></div>"
                )
                return

            if parsed.path not in ("", "/"):
                self.send_response(204)
                self.end_headers()
                return

            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs or "error" in qs or "state" in qs:
                if qs.get("state", [None])[0] != state:
                    result["error"] = "Invalid OAuth state."
                    self._send_html("<h2>Authentication failed</h2><p>Invalid state. You may close this tab.</p>")
                    done_event.set()
                    return

                if "error" in qs:
                    result["error"] = qs["error"][0]
                    self._send_html(f"<h2>Authentication cancelled</h2><p>{result['error']}. You may close this tab.</p>")
                    done_event.set()
                    return

                if "code" in qs:
                    result["code"] = qs["code"][0]
                    self._send_html(
                        "<h2>WofstudioZ Time Tracker connected!</h2>"
                        "<p>Google Drive sync is now linked. You can close this tab and return to the app.</p>"
                    )
                    done_event.set()
                    return

            self._send_html("<p>Waiting for authentication...</p>")

        def _send_html(self, body_html):
            html = (
                "<!doctype html><html><body style='font-family:-apple-system,Segoe UI,sans-serif;"
                "background:#121214;color:#f4f4f5;text-align:center;padding:50px 20px;'>"
                f"{body_html}</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

    server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}"

    def serve():
        server.timeout = 1.0
        deadline = datetime.datetime.now().timestamp() + timeout_seconds
        while not done_event.is_set() and datetime.datetime.now().timestamp() < deadline:
            server.handle_request()
        server.server_close()

    srv_thread = threading.Thread(target=serve, daemon=True)
    srv_thread.start()

    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": DRIVE_SCOPES,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    auth_url_holder["url"] = f"{GOOGLE_AUTH_URI}?{auth_params}"
    webbrowser.open(f"{redirect_uri}/start")

    done_event.wait(timeout=timeout_seconds)
    if result["error"]:
        return False, result["error"]
    if not result["code"]:
        return False, "Sign-in timed out before completing."

    try:
        tokens = _http_form(
            GOOGLE_TOKEN_URI,
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": result["code"],
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        now = datetime.datetime.now(datetime.timezone.utc).timestamp()
        access_token = tokens["access_token"]
        granted_scopes = tokens.get("scope", "")
        if "drive.file" not in granted_scopes:
            return (
                False,
                "Google Drive permission was not granted. Please check the Google Drive box on the sign-in screen.",
            )

        email = None
        try:
            userinfo = _http_json(
                GOOGLE_USERINFO_URI,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            email = userinfo.get("email")
        except Exception:
            pass

        save_token_data(
            {
                "access_token": access_token,
                "refresh_token": tokens.get("refresh_token"),
                "expires_at": now + int(tokens.get("expires_in", 3600)),
                "email": email,
                "last_sync": None,
            }
        )
        return True, email or "Connected"
    except Exception as e:
        return False, str(e)


def _find_or_create_folder(access_token):
    q = (
        f"name = '{DRIVE_FOLDER_NAME}' and "
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    params = urllib.parse.urlencode({"q": q, "fields": "files(id, name)", "spaces": "drive"})
    res = _http_json(
        f"{DRIVE_FILES_URI}?{params}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    files = res.get("files", [])
    if files:
        return files[0]["id"]

    created = _http_json(
        DRIVE_FILES_URI,
        method="POST",
        headers={"Authorization": f"Bearer {access_token}"},
        body={"name": DRIVE_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
    )
    return created["id"]


def _list_device_files(access_token, folder_id):
    q = f"'{folder_id}' in parents and trashed = false"
    params = urllib.parse.urlencode({"q": q, "fields": "files(id, name)", "pageSize": 100})
    res = _http_json(
        f"{DRIVE_FILES_URI}?{params}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    return res.get("files", [])


def _upload_json_file(access_token, folder_id, filename, payload, existing_file_id=None):
    boundary = f"----TimeTrackerBoundary{secrets.token_hex(12)}"
    metadata = {"name": filename, "mimeType": "application/json"}
    if not existing_file_id:
        metadata["parents"] = [folder_id]

    json_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body = (
        f"--{boundary}\r\n"
        "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(metadata)}\r\n"
        f"--{boundary}\r\n"
        "Content-Type: application/json\r\n\r\n"
    ).encode("utf-8") + json_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": f"multipart/related; boundary={boundary}",
    }
    if existing_file_id:
        url = f"{DRIVE_UPLOAD_URI}/{existing_file_id}?uploadType=multipart"
        method = "PATCH"
    else:
        url = f"{DRIVE_UPLOAD_URI}?uploadType=multipart"
        method = "POST"

    return _http_json(url, method=method, headers=headers, body=body)


def _download_json_file(access_token, file_id):
    url = f"{DRIVE_FILES_URI}/{file_id}?alt=media"
    return _http_json(url, headers={"Authorization": f"Bearer {access_token}"})


def sync_now(db_path):
    """
    Upload this device's usage snapshot to Google Drive and download/merge
    snapshots from all other devices in the LocalTimeTracker Drive folder.
    """
    if not is_connected():
        return False, "Google Drive not connected."

    try:
        access_token = _get_valid_access_token()
        device = get_device_info()
        folder_id = _find_or_create_folder(access_token)
        files = _list_device_files(access_token, folder_id)

        local_filename = f"device_{device['device_id']}.json"
        existing_id = None
        other_files = []
        for f in files:
            if f["name"] == local_filename:
                existing_id = f["id"]
            elif f["name"].startswith("device_") and f["name"].endswith(".json"):
                other_files.append(f)

        snapshot = database.export_local_snapshot(db_path, device)
        _upload_json_file(access_token, folder_id, local_filename, snapshot, existing_id)

        remote_snapshots = []
        for rf in other_files:
            try:
                content = _download_json_file(access_token, rf["id"])
                if content.get("device_id") and content["device_id"] != device["device_id"]:
                    remote_snapshots.append(content)
            except Exception as e:
                print(f"[CloudSync] Failed downloading {rf['name']}: {e}")

        database.import_remote_snapshots(db_path, remote_snapshots)

        token_data = load_token_data() or {}
        now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        token_data["last_sync"] = now_iso
        save_token_data(token_data)

        return True, f"Synced at {now_iso} ({len(remote_snapshots)} other device(s))"
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            pass
        return False, f"HTTP {e.code}: {err_body or e.reason}"
    except Exception as e:
        return False, str(e)
