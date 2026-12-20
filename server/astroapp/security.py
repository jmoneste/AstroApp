import hashlib
import secrets
import time
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import HTTPException, Request
from .database import connection

hasher = PasswordHasher()


def initialize_admin(password: str):
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    with connection() as db:
        if db.execute("SELECT 1 FROM administrators").fetchone():
            raise ValueError("Administrator already configured")
        db.execute("INSERT INTO administrators(id,password_hash) VALUES(1,?)", (hasher.hash(password),))


def credentials(username: str):
    with connection() as db:
        if username.lower() == "admin":
            row = db.execute("SELECT password_hash FROM administrators WHERE id=1").fetchone()
            return (None, "administrator", row[0]) if row else None
        row = db.execute("SELECT id, role, password_hash FROM accounts WHERE username=?", (username,)).fetchone()
        return tuple(row) if row else None


def authenticate(password: str, username: str = "admin"):
    row = credentials(username)
    return row is not None and verify(row[2], password)


def verify(password_hash, password):
    try:
        return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def login_bypass_enabled(db):
    return db.execute("""
        SELECT 1 FROM app_metadata
        WHERE key='login_bypass' AND value='1'
          AND EXISTS (SELECT 1 FROM administrators WHERE id=1)
    """).fetchone() is not None


def create_session(account_id=None, *, bypass=False):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if bypass and not login_bypass_enabled(db):
            raise HTTPException(401, "Login bypass is disabled")
        db.execute("DELETE FROM sessions WHERE expires < ?", (int(time.time()),))
        db.execute("INSERT INTO sessions(token_hash, expires, account_id, login_bypass) VALUES (?,?,?,?)",
                   (digest, int(time.time()) + 43200, account_id, bypass))
    return token


def session(digest):
    with connection() as db:
        return db.execute("""
            SELECT COALESCE(accounts.username,'admin') AS username,
                   COALESCE(accounts.role,'administrator') AS role, sessions.account_id
            FROM sessions LEFT JOIN accounts ON accounts.id=sessions.account_id
            WHERE sessions.token_hash=? AND sessions.expires>?
        """, (digest, int(time.time()))).fetchone()


def require_session(request: Request):
    token = request.cookies.get("astro_session", "")
    digest = hashlib.sha256(token.encode()).hexdigest()
    account = session(digest)
    if not account:
        raise HTTPException(401, "Authentication required")
    path = request.url.path
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        own_session = path in {"/api/logout", "/api/account/password"}
        analysis = path.startswith("/api/calculations/") or path in {
            "/api/comets/ephemeris", "/api/astronomy/visibility", "/api/astronomy/visible-targets", "/api/astronomy/mosaic", "/api/astronomy/polar", "/api/images/background-estimate"}
        if account["role"] == "viewer" and not (own_session or analysis):
            raise HTTPException(403, "Operator permission required")
        operator_action = path.startswith(("/api/guiding/", "/api/focus/", "/api/video/")) or path.startswith("/api/profiles") or path == "/api/astronomy/location" or (request.method == "DELETE" and path.startswith("/api/images/")) or path.startswith("/api/acquisition") or (path.endswith("/connection") or (path.startswith("/api/servers/") and (path.endswith(("/position", "/focus-stop", "/focus-step")) or path.endswith("/serial") or path.endswith("/state") or path.endswith("/cooling") or path.endswith("/camera-settings") or path.endswith("/filter-names")))) or path in {"/api/astronomy/solve", "/api/astronomy/solve-upload", "/api/astronomy/abort-solve"}
        if account["role"] == "operator" and not (own_session or analysis or operator_action):
            raise HTTPException(403, "Administrator permission required")
    return digest
