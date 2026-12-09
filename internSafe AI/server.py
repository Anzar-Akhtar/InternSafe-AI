import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("INTERNSAFE_DB", ROOT / "internsafe.sqlite3"))
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8000"))
MAX_REQUEST_SIZE = 2 * 1024 * 1024 + 65536
SESSION_DAYS = 14
PASSWORD_LENGTH = 8
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


@contextmanager
def connect_db():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_db():
    with connect_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checks (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                preview TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS feedback (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "DELETE FROM sessions WHERE expires_at <= ?",
            (utc_now(),),
        )


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def password_digest(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32
    )


def add_signal(signals, label, points):
    signals.append({"label": label, "points": points})


def score_result(kind, value):
    signals = []
    if kind == "url":
        try:
            parsed = urlsplit(value)
            host = parsed.hostname
            if not host or parsed.scheme not in ("http", "https"):
                raise ValueError
            parsed.port
        except ValueError:
            raise ValueError("Enter a valid http:// or https:// URL.")

        if parsed.scheme == "http":
            add_signal(signals, "The link does not use encrypted HTTPS.", 15)
        if parsed.username or parsed.password:
            add_signal(signals, "The link contains embedded login credentials.", 35)
        if host.startswith("xn--") or ".xn--" in host:
            add_signal(signals, "The domain uses an internationalized label; verify its spelling.", 20)
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
            add_signal(signals, "The link uses an IP address instead of a recognizable company domain.", 25)
        if len(parsed.netloc) > 80:
            add_signal(signals, "The link's host is unusually long.", 10)
        if not signals:
            add_signal(signals, "No obvious URL-format warning was found; the company and site were not verified.", 0)
    elif kind == "text":
        lowered = value.casefold()
        patterns = (
            (r"\b(application|registration|training|processing|background)\s+(fee|charge|payment|deposit)\b|\bpay\s+(?:an?\s+)?(?:fee|deposit)\b", "The message mentions an upfront fee or deposit.", 35),
            (r"\b(gift cards?|bitcoin|crypto(?:currency)?|wire transfer)\b", "The message requests an unusual or difficult-to-reverse payment method.", 35),
            (r"\b(guaranteed (?:job|income)|no experience (?:needed|required)|earn \$?\d[\d,]*(?:\s*(?:per|/)\s*(?:week|day|hour))?)\b", "The offer makes an unusually strong earnings or job guarantee.", 20),
            (r"\b(whats ?app|telegram|signal)\b", "The recruiter asks to move the conversation to a messaging app.", 12),
            (r"\b(act now|immediate(?:ly)?|urgent|limited (?:time|spots)|today only)\b", "The message uses urgency or pressure to rush a decision.", 12),
            (r"\b(social security|passport|bank account|credit card|one.time password|otp)\b", "The message mentions sensitive identity, payment, or account details.", 30),
        )
        for pattern, label, points in patterns:
            if re.search(pattern, lowered):
                add_signal(signals, label, points)
        if not signals:
            add_signal(signals, "No configured warning phrases were found; this is not a verification of the offer.", 0)
    elif kind != "image":
        raise ValueError("Unsupported check type.")

    if kind == "image":
        return {
            "riskScore": None,
            "riskLevel": "inconclusive",
            "signals": [],
            "recommendation": "The image was received, but this server has no OCR engine configured. Paste the message text into a text check to review it.",
            "analysisType": "upload-only",
        }
    score = min(100, sum(signal["points"] for signal in signals))
    level = "high" if score >= 55 else "medium" if score >= 25 else "low"
    return {
        "riskScore": score,
        "riskLevel": level,
        "signals": signals,
        "recommendation": (
            "Pause and independently verify the employer using contact details from its official website."
            if score >= 25
            else "No configured warning signals were found. Verify the employer independently before sharing personal information."
        ),
        "analysisType": "rule-based",
    }


def parse_multipart(body, content_type):
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii", "strict") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    if not message.is_multipart():
        raise ValueError("Upload a PNG, JPG, or WEBP screenshot.")
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data" or part.get_param("name", header="content-disposition") != "jobImage":
            continue
        image = part.get_payload(decode=True) or b""
        image_type = part.get_content_type()
        signatures = {
            "image/png": image.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/jpeg": image.startswith(b"\xff\xd8\xff"),
            "image/webp": len(image) >= 12 and image[:4] == b"RIFF" and image[8:12] == b"WEBP",
        }
        if image_type not in signatures or not signatures[image_type]:
            raise ValueError("The uploaded file must be a valid PNG, JPG, or WEBP image.")
        if not image:
            raise ValueError("The screenshot file is empty.")
        return part.get_filename() or "Screenshot"
    raise ValueError("Choose a screenshot to review.")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class InternSafeHandler(BaseHTTPRequestHandler):
    server_version = "InternSafe/1.0"

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' https: data:; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        super().end_headers()

    def send_json(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if headers:
            for name, value in headers:
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "Invalid request size.")
        if length < 0 or length > MAX_REQUEST_SIZE:
            raise ApiError(413, "Request is too large.")
        return self.rfile.read(length)

    def read_json(self):
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            raise ApiError(415, "Expected a JSON request.")
        try:
            payload = json.loads(self.read_body())
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ApiError(400, "Request body must be valid JSON.")
        if not isinstance(payload, dict):
            raise ApiError(400, "Request body must be a JSON object.")
        return payload

    def require_same_origin(self):
        origin = self.headers.get("Origin")
        if not origin:
            raise ApiError(403, "The request origin could not be verified.")
        parsed = urlsplit(origin)
        if parsed.netloc.lower() != self.headers.get("Host", "").lower() or parsed.scheme not in ("http", "https"):
            raise ApiError(403, "Cross-origin requests are not allowed.")

    def cookie_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        item = cookie.get("internsafe_session")
        return item.value if item else None

    def current_user(self, connection):
        token = self.cookie_token()
        if not token:
            return None
        row = connection.execute(
            """SELECT users.id, users.name, users.email
               FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
            (hashlib.sha256(token.encode("ascii", "ignore")).hexdigest(), utc_now()),
        ).fetchone()
        return row

    def require_user(self, connection):
        user = self.current_user(connection)
        if user is None:
            raise ApiError(401, "Please sign in to continue.")
        return user

    def do_GET(self):
        if self.path.startswith("/api/"):
            try:
                with connect_db() as connection:
                    if self.path == "/api/me":
                        user = self.current_user(connection)
                        if user is None:
                            self.send_json(200, {"user": None})
                        else:
                            count = connection.execute(
                                "SELECT COUNT(*) FROM checks WHERE user_id = ?", (user["id"],)
                            ).fetchone()[0]
                            self.send_json(
                                200,
                                {"user": {"id": user["id"], "name": user["name"], "email": user["email"], "checkCount": count}},
                            )
                        return
                    if self.path == "/api/checks":
                        user = self.require_user(connection)
                        rows = connection.execute(
                            "SELECT result_json FROM checks WHERE user_id = ? ORDER BY created_at DESC LIMIT 100",
                            (user["id"],),
                        ).fetchall()
                        self.send_json(200, {"checks": [json.loads(row["result_json"]) for row in rows]})
                        return
                    raise ApiError(404, "API endpoint not found.")
            except ApiError as error:
                self.send_json(error.status, {"error": str(error)})
            except sqlite3.Error:
                self.send_json(500, {"error": "The database request failed."})
            return
        self.serve_static()

    def do_POST(self):
        try:
            self.require_same_origin()
            if self.path == "/api/auth/signup":
                self.signup()
            elif self.path == "/api/auth/login":
                self.login()
            elif self.path == "/api/auth/logout":
                self.logout()
            elif self.path == "/api/checks":
                self.create_check()
            elif self.path == "/api/contact":
                self.create_feedback()
            else:
                raise ApiError(404, "API endpoint not found.")
        except ApiError as error:
            self.send_json(error.status, {"error": str(error)})
        except sqlite3.IntegrityError:
            self.send_json(409, {"error": "An account already exists for that email address."})
        except sqlite3.Error:
            self.send_json(500, {"error": "The database request failed."})

    def do_DELETE(self):
        try:
            self.require_same_origin()
            if self.path != "/api/checks":
                raise ApiError(404, "API endpoint not found.")
            with connect_db() as connection:
                user = self.require_user(connection)
                connection.execute("DELETE FROM checks WHERE user_id = ?", (user["id"],))
            self.send_json(200, {"deleted": True})
        except ApiError as error:
            self.send_json(error.status, {"error": str(error)})
        except sqlite3.Error:
            self.send_json(500, {"error": "The database request failed."})

    def signup(self):
        payload = self.read_json()
        name = payload.get("name", "").strip()
        email = payload.get("email", "").strip().lower()
        password = payload.get("password", "")
        if not isinstance(name, str) or not 1 <= len(name) <= 100:
            raise ApiError(400, "Name must be between 1 and 100 characters.")
        if not isinstance(email, str) or not EMAIL_RE.fullmatch(email):
            raise ApiError(400, "Enter a valid email address.")
        if not isinstance(password, str) or not PASSWORD_LENGTH <= len(password) <= 128:
            raise ApiError(400, "Password must be between 8 and 128 characters.")
        salt = secrets.token_bytes(16)
        user_id = str(uuid.uuid4())
        now = utc_now()
        token = secrets.token_urlsafe(32)
        with connect_db() as connection:
            connection.execute(
                "INSERT INTO users (id, name, email, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, name, email, salt, password_digest(password, salt), now),
            )
            self.create_session(connection, user_id, token)
        self.send_json(
            201,
            {"user": {"id": user_id, "name": name, "email": email, "checkCount": 0}},
            [("Set-Cookie", self.session_cookie(token))],
        )

    def login(self):
        payload = self.read_json()
        email = payload.get("email", "")
        password = payload.get("password", "")
        if not isinstance(email, str) or not isinstance(password, str) or len(password) > 128:
            raise ApiError(400, "Enter a valid email and password.")
        with connect_db() as connection:
            user = connection.execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.strip(),)).fetchone()
            if user is None:
                raise ApiError(401, "Email or password is incorrect.")
            candidate = password_digest(password, user["password_salt"])
            if not hmac.compare_digest(candidate, user["password_hash"]):
                raise ApiError(401, "Email or password is incorrect.")
            token = secrets.token_urlsafe(32)
            self.create_session(connection, user["id"], token)
        self.send_json(
            200,
            {"user": {"id": user["id"], "name": user["name"], "email": user["email"]}},
            [("Set-Cookie", self.session_cookie(token))],
        )

    def create_session(self, connection, user_id, token):
        expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()
        connection.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (hashlib.sha256(token.encode("ascii")).hexdigest(), user_id, expires),
        )

    @staticmethod
    def session_cookie(token, clear=False):
        if clear:
            return "internsafe_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        return "internsafe_session={}; Path=/; HttpOnly; SameSite=Lax; Max-Age={}".format(
            token, SESSION_DAYS * 24 * 60 * 60
        )

    def logout(self):
        token = self.cookie_token()
        if token:
            with connect_db() as connection:
                connection.execute(
                    "DELETE FROM sessions WHERE token_hash = ?",
                    (hashlib.sha256(token.encode("ascii", "ignore")).hexdigest(),),
                )
        self.send_json(200, {"signedOut": True}, [("Set-Cookie", self.session_cookie("", clear=True))])

    def create_check(self):
        with connect_db() as connection:
            user = self.require_user(connection)
            content_type = self.headers.get("Content-Type", "")
            if content_type.lower().startswith("multipart/form-data"):
                try:
                    filename = parse_multipart(self.read_body(), content_type)
                except (ValueError, UnicodeEncodeError) as error:
                    raise ApiError(400, str(error))
                kind = "image"
                preview = filename[:180]
                result = score_result(kind, "")
            else:
                payload = self.read_json()
                kind = payload.get("kind")
                value = payload.get("value")
                if kind not in ("url", "text") or not isinstance(value, str):
                    raise ApiError(400, "Provide a URL or job text to review.")
                value = value.strip()
                if kind == "url" and not 1 <= len(value) <= 2048:
                    raise ApiError(400, "URL must be between 1 and 2048 characters.")
                if kind == "text" and not 20 <= len(value) <= 10000:
                    raise ApiError(400, "Job text must be between 20 and 10000 characters.")
                try:
                    result = score_result(kind, value)
                except ValueError as error:
                    raise ApiError(400, str(error))
                preview = value[:180]
            check = {
                "id": str(uuid.uuid4()),
                "kind": kind,
                "preview": preview,
                "riskLevel": result["riskLevel"],
                "riskScore": result["riskScore"],
                "signals": result["signals"],
                "recommendation": result["recommendation"],
                "analysisType": result["analysisType"],
                "createdAt": utc_now(),
            }
            connection.execute(
                "INSERT INTO checks (id, user_id, kind, preview, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (check["id"], user["id"], kind, preview, json.dumps(check, ensure_ascii=False), check["createdAt"]),
            )
        self.send_json(201, {"check": check})

    def create_feedback(self):
        payload = self.read_json()
        name, email, message = payload.get("name"), payload.get("email"), payload.get("message")
        if not all(isinstance(value, str) for value in (name, email, message)):
            raise ApiError(400, "Name, email, and message are required.")
        name, email, message = name.strip(), email.strip().lower(), message.strip()
        if not 1 <= len(name) <= 100 or not EMAIL_RE.fullmatch(email) or not 5 <= len(message) <= 5000:
            raise ApiError(400, "Check your name, email, and message, then try again.")
        with connect_db() as connection:
            connection.execute(
                "INSERT INTO feedback (id, name, email, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), name, email, message, utc_now()),
            )
        self.send_json(201, {"submitted": True})

    def serve_static(self):
        path = urlsplit(self.path).path
        if path == "/":
            path = "/index.html"
        requested = (ROOT / path.lstrip("/")).resolve()
        if ROOT != requested and ROOT not in requested.parents:
            self.send_error(404)
            return
        if requested.suffix.lower() not in (".html", ".css", ".js") or not requested.is_file():
            self.send_error(404)
            return
        content = requested.read_bytes()
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
        }.get(requested.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format_string, *args):
        super().log_message(format_string, *args)


if __name__ == "__main__":
    initialize_db()
    server = ThreadingHTTPServer((HOST, PORT), InternSafeHandler)
    print("InternSafe running at http://{}:{}".format(HOST, PORT), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
