"""Agent-credential auth: run the CLI as an agent identity instead of a user.

The owner creates an agent credential in the PCXA web app; the key
(``pcxa_sk_<key_id>_<secret>``) is shown once. The runner saves it in a
chmod-600 file and points ``PCXA_AGENT_KEY_FILE`` at it, or uses a profile
with ``"auth": "agent", "agent_key_file": "<path>"``.

The CLI trades the key at ``POST /api/accounts/agent-token/`` for a 15-minute
access token (there is no refresh token: the runner re-exchanges its key),
caches the token in a chmod-600 file keyed by the API URL and key-file path,
and re-exchanges when it is about to expire or a request answers 401.

The key is read from its file only to exchange it. It is never put in argv,
the environment, a config file, a log or the cache; the token lives only in
memory and in its cache file. Every message this module raises goes through
:func:`redact`, so neither can leak through an error a server or a proxy
echoes back.
"""

import hashlib
import json
import os
import re
import stat
import threading
import time
from pathlib import Path

from pcxa._http import requests

KEY_FILE_ENV = "PCXA_AGENT_KEY_FILE"
DEFAULT_URL = "https://api.pcxa.app"
TOKEN_PATH = "/api/accounts/agent-token/"
# Tokens live 900s; re-exchange in the last minute so a request never leaves
# with a token that dies in flight.
EXPIRY_LEEWAY_SECONDS = 60
REDACTED = "[REDACTED]"

# Server format (api/accounts/agent_keys.py): 16 hex key_id, 43 base64url secret.
_KEY_RE = re.compile(r"pcxa_sk_[0-9a-f]{16}_[A-Za-z0-9_-]{43}")
_ANY_KEY_RE = re.compile(r"pcxa_sk_[A-Za-z0-9_-]+")


class AgentAuthError(RuntimeError):
    """The agent credential could not be used. The message is already redacted."""


def redact(text, *secrets):
    """``text`` with every given secret, and anything shaped like a key, removed."""
    text = str(text)
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return _ANY_KEY_RE.sub(REDACTED, text)


def agent_key_file(profile=None):
    """The key file agent mode uses, or None. The env var wins over the profile."""
    env = (os.environ.get(KEY_FILE_ENV) or "").strip()
    if env:
        return env
    if profile and profile.get("auth") == "agent":
        return profile.get("agent_key_file") or ""
    return None


def as_agent_profile(profile, key_file):
    """A copy of ``profile`` in agent mode, without the user's own tokens.

    Dropping them is what guarantees a failed exchange can never fall back to
    acting as the human.
    """
    p = {k: v for k, v in (profile or {}).items() if k not in ("access_token", "refresh_token")}
    p["auth"] = "agent"
    p["agent_key_file"] = key_file
    p.setdefault("url", DEFAULT_URL)
    return p


def read_key(path):
    """The key held in ``path``. Refuses a file anyone but its owner can access."""
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except FileNotFoundError:
        raise AgentAuthError(f"Agent key file not found: {p}") from None
    except OSError as e:
        raise AgentAuthError(f"Cannot read agent key file {p}: {e.strerror}") from None
    if not stat.S_ISREG(st.st_mode):
        raise AgentAuthError(f"Agent key file {p} is not a regular file.")
    if os.name != "nt" and st.st_mode & 0o077:
        raise AgentAuthError(
            f"Agent key file {p} is accessible by group or others "
            f"(mode {oct(stat.S_IMODE(st.st_mode))}); refusing to use it. Run: chmod 600 {p}"
        )
    try:
        raw = p.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        raise AgentAuthError(f"Cannot read agent key file {p}.") from None
    if not _KEY_RE.fullmatch(raw):
        # Never quote the content: it may be a key with a typo.
        raise AgentAuthError(
            f"Agent key file {p} does not hold a PCXA agent key (expected pcxa_sk_…)."
        )
    return raw


def _cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "pcxa" / "agent-tokens"


def _fingerprint(key):
    # Lets a cached token be dropped when the file now holds a different key.
    # A truncated hash of a 256-bit secret reveals nothing usable about it.
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class AgentToken:
    """Single-flight holder of the access token for one key file and API URL."""

    def __init__(self, base_url, key_file):
        self.base_url = base_url.rstrip("/")
        self.key_file = Path(key_file).expanduser().resolve()
        digest = hashlib.sha256(f"{self.base_url}\n{self.key_file}".encode()).hexdigest()[:32]
        self.cache_path = _cache_dir() / f"{digest}.json"
        self.credential = {}
        self.from_cache = False
        self._access = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def __repr__(self):
        return f"AgentToken(base_url={self.base_url!r}, key_file={str(self.key_file)!r})"

    def expires_in(self):
        return self._expires_at - time.time() if self._access else None

    def token(self):
        """A live access token: from memory, the cache, or a fresh exchange."""
        with self._lock:
            if self._access and time.time() < self._expires_at - EXPIRY_LEEWAY_SECONDS:
                return self._access
            return self._obtain(use_cache=True)

    def renew(self, stale):
        """Replace ``stale`` after a 401. Threads holding the same stale token
        share one exchange; a thread arriving after the swap gets the new one."""
        with self._lock:
            if self._access and self._access != stale:
                return self._access
            return self._obtain(use_cache=False)

    def _obtain(self, use_cache):
        key = read_key(self.key_file)
        fp = _fingerprint(key)
        if use_cache and self._load_cache(fp):
            return self._access
        self._exchange(key, fp)
        return self._access

    def _load_cache(self, fp):
        try:
            st = self.cache_path.stat()
            if os.name != "nt" and st.st_mode & 0o077:
                return False  # someone loosened it; don't trust what's inside
            data = json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("fingerprint") != fp:
            return False
        if data.get("base_url") != self.base_url:
            return False
        expires_at = float(data.get("expires_at") or 0)
        if not data.get("access") or time.time() >= expires_at - EXPIRY_LEEWAY_SECONDS:
            return False
        self._access = data["access"]
        self._expires_at = expires_at
        self.credential = data.get("credential") or {}
        self.from_cache = True
        return True

    def _exchange(self, key, fp):
        url = f"{self.base_url}{TOKEN_PATH}"
        try:
            resp = requests.post(
                url, json={"key": key}, headers={"Accept": "application/json"}, timeout=10,
            )
        except Exception as e:
            # `from None`: the original exception must not ride along in a traceback.
            raise AgentAuthError(
                redact(f"Cannot reach {url} for the agent-token exchange: {e}", key)
            ) from None
        try:
            body = resp.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if resp.status_code == 200 and body.get("access"):
            self._access = body["access"]
            self._expires_at = time.time() + float(body.get("expires_in") or 900)
            self.credential = body.get("credential") or {}
            self.from_cache = False
            self._save_cache(fp)
            return
        if resp.status_code == 401:
            msg = (
                "PCXA refused the agent credential (revoked, expired or not a valid key). "
                "The owner creates a new one in the PCXA web app."
            )
        elif resp.status_code == 429:
            msg = "The agent-token exchange is rate-limited (429). Retry in a minute."
        else:
            detail = body.get("error") or body.get("detail") or body.get("code") or ""
            msg = f"Agent-token exchange failed ({resp.status_code}). {detail}".strip()
        raise AgentAuthError(redact(msg, key, body.get("access")))

    def _save_cache(self, fp):
        data = {
            "base_url": self.base_url,
            "fingerprint": fp,
            "access": self._access,
            "expires_at": self._expires_at,
            "credential": self.credential,
        }
        directory = self.cache_path.parent
        tmp = directory / f".{self.cache_path.name}.{os.getpid()}.tmp"
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)  # O_CREAT's mode does not apply to a leftover tmp
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.cache_path)
        except OSError:
            # The token still works from memory; this run just can't share it.
            try:
                tmp.unlink()
            except OSError:
                pass


__all__ = [
    "KEY_FILE_ENV",
    "AgentAuthError",
    "AgentToken",
    "agent_key_file",
    "as_agent_profile",
    "read_key",
    "redact",
]
