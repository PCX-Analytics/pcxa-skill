"""Agent-credential auth (pcxa._agent): exchange, cache, renewal, key-file
permissions, and that neither the key nor the token leaks into any message.

No live server: the exchange endpoint is a fake ``requests.post``.
"""

import argparse
import json
import stat

import pytest

from pcxa import _agent
from pcxa._agent import AgentAuthError, AgentToken
from pcxa._api import APIClient
from tests.conftest import FakeResponse, RecordingSession

KEY = "pcxa_sk_0123456789abcdef_" + "S3cr3tS3cr3tS3cr3tS3cr3tS3cr3tS3cr3tS3cr3t_"[:43]
BASE = "https://api.example.com"
CRED = {"id": 7, "name": "fleet-runner", "company_id": 4, "access": "read_write"}


def ok(access, expires_in=900):
    return FakeResponse(200, {"access": access, "token_type": "Bearer",
                              "expires_in": expires_in, "credential": CRED})


class FakeTransport:
    """Stands in for ``pcxa._http.requests`` inside ``pcxa._agent``."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv(_agent.KEY_FILE_ENV, raising=False)
    path = tmp_path / "agent.key"
    path.write_text(KEY + "\n")
    path.chmod(0o600)
    return path


def transport(monkeypatch, *responses):
    t = FakeTransport(*responses)
    monkeypatch.setattr(_agent, "requests", t)
    return t


# ── exchange and cache ──────────────────────────────────────────────────────

def test_exchanges_key_for_token(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-1"))
    tok = AgentToken(BASE, key_file)

    assert tok.token() == "tok-1"
    assert t.calls[0]["url"] == f"{BASE}/api/accounts/agent-token/"
    assert t.calls[0]["json"] == {"key": KEY}
    assert tok.credential == CRED
    assert tok.token() == "tok-1" and len(t.calls) == 1  # memory hit


def test_cache_is_shared_across_runs_and_private(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-1"))
    AgentToken(BASE, key_file).token()

    second_run = AgentToken(BASE, key_file)
    assert second_run.token() == "tok-1"
    assert second_run.from_cache and second_run.credential == CRED
    assert len(t.calls) == 1

    cache = second_run.cache_path
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert stat.S_IMODE(cache.parent.stat().st_mode) == 0o700
    assert KEY not in cache.read_text()


def test_cache_dropped_when_key_file_holds_a_new_key(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-old"), ok("tok-new"))
    AgentToken(BASE, key_file).token()
    key_file.write_text(KEY[:-1] + "Z")  # owner rotated the key in place

    assert AgentToken(BASE, key_file).token() == "tok-new"
    assert len(t.calls) == 2


def test_reexchanges_when_token_near_expiry(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-1"), ok("tok-2"))
    now = [1_000_000.0]
    monkeypatch.setattr(_agent.time, "time", lambda: now[0])
    tok = AgentToken(BASE, key_file)

    assert tok.token() == "tok-1"
    now[0] += 900 - _agent.EXPIRY_LEEWAY_SECONDS + 1
    assert tok.token() == "tok-2"
    assert len(t.calls) == 2


def test_client_renews_on_401_and_retries(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-1"), ok("tok-2"))
    profile = {"url": BASE, "company": 4, "project": 10,
               "auth": "agent", "agent_key_file": str(key_file)}
    c = APIClient(profile, "agent", {"profiles": {}})
    sent = []
    c.session = RecordingSession([
        lambda: sent.append(c.session.headers["Authorization"]) or FakeResponse(401, {}),
        lambda: sent.append(c.session.headers["Authorization"]) or FakeResponse(200, {"ok": 1}),
    ])

    assert c.get("activities/") == {"ok": 1}
    assert sent == ["Bearer tok-1", "Bearer tok-2"]
    assert len(t.calls) == 2


def test_renew_is_single_flight(key_file, monkeypatch):
    t = transport(monkeypatch, ok("tok-1"), ok("tok-2"))
    tok = AgentToken(BASE, key_file)
    tok.token()

    assert tok.renew("tok-1") == "tok-2"
    assert tok.renew("tok-1") == "tok-2"  # a second worker with the same stale token
    assert len(t.calls) == 2


def test_revoked_credential_is_a_clear_error(key_file, monkeypatch):
    transport(monkeypatch, FakeResponse(401, {"error": "Agent credential is invalid.",
                                              "code": "AGENT_CREDENTIAL_INVALID"}))
    with pytest.raises(AgentAuthError, match="owner creates a new one"):
        AgentToken(BASE, key_file).token()


def test_resolve_ids_takes_company_from_credential(key_file, monkeypatch):
    from pcxa._resolve import resolve_ids

    transport(monkeypatch, ok("tok-1"))
    profile = {"url": BASE, "project": 10, "auth": "agent", "agent_key_file": str(key_file)}
    c = APIClient(profile, "agent", {"profiles": {}})
    c.session = RecordingSession()

    resolve_ids(c)
    assert c.company_id == 4
    assert c.session.calls == []  # never asked /api/companies/, which agents may not read


# ── key file ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644])
def test_refuses_key_file_others_can_access(key_file, monkeypatch, mode):
    t = transport(monkeypatch)
    key_file.chmod(mode)
    with pytest.raises(AgentAuthError, match="chmod 600") as exc:
        AgentToken(BASE, key_file).token()
    assert KEY not in str(exc.value)
    assert t.calls == []  # refused before anything left the machine


def test_malformed_key_file_never_quotes_content(key_file, monkeypatch):
    transport(monkeypatch)
    key_file.write_text(KEY + "-typo")
    with pytest.raises(AgentAuthError, match="does not hold a PCXA agent key") as exc:
        AgentToken(BASE, key_file).token()
    assert KEY not in str(exc.value)


# ── profile resolution ──────────────────────────────────────────────────────

def test_env_var_turns_user_profile_into_agent_without_its_tokens(key_file, monkeypatch):
    from pcxa import _config

    monkeypatch.setattr(_config, "find_local_config", lambda: {"company": 4, "project": 10})
    monkeypatch.setenv(_agent.KEY_FILE_ENV, str(key_file))
    config = {"default_profile": "me", "profiles": {"me": {
        "url": BASE, "auth": "jwt", "access_token": "USER-TOKEN", "refresh_token": "USER-REFRESH"}}}

    _, p = _config.get_profile(config)
    assert p["auth"] == "agent" and p["agent_key_file"] == str(key_file)
    assert "access_token" not in p and "refresh_token" not in p
    assert (p["url"], p["company"], p["project"]) == (BASE, 4, 10)

    _, bare = _config.get_profile({"profiles": {}})  # no user profile at all
    assert bare["url"] == _agent.DEFAULT_URL and bare["auth"] == "agent"


@pytest.mark.parametrize("argv", [["projects"], ["set-project", "10"]])
def test_user_only_commands_refused_in_agent_mode(key_file, monkeypatch, capsys, argv):
    """`projects` / `set-project` read the user's tokens directly; as an agent
    they must refuse rather than quietly act as the person."""
    from pcxa import _main

    called = []
    monkeypatch.setattr(_main, "cmd_projects", lambda a: called.append(a))
    monkeypatch.setattr(_main, "cmd_set_project", lambda a: called.append(a))
    monkeypatch.setattr(_main, "_check_for_update", lambda: None)
    monkeypatch.setenv(_agent.KEY_FILE_ENV, str(key_file))
    monkeypatch.setattr("sys.argv", ["pcxa", *argv])

    with pytest.raises(SystemExit) as exc:
        _main.main()
    assert exc.value.code == 1 and called == []
    assert "not an agent credential" in capsys.readouterr().err


# ── whoami ──────────────────────────────────────────────────────────────────

def test_whoami_shows_agent_identity(key_file, monkeypatch, capsys):
    from pcxa import _config
    from pcxa.commands import auth

    transport(monkeypatch, ok("tok-SECRET-1"))
    monkeypatch.setattr(_config, "find_local_config", lambda: {})
    monkeypatch.setattr(auth, "load_config", lambda: {"profiles": {}})
    monkeypatch.setenv(_agent.KEY_FILE_ENV, str(key_file))

    auth.cmd_whoami(None, argparse.Namespace(profile=None))
    out = capsys.readouterr().out
    assert "Acting as an agent credential" in out
    assert "fleet-runner (id 7)" in out and "Company:    4" in out
    assert KEY not in out and "tok-SECRET-1" not in out


# ── no leaks ────────────────────────────────────────────────────────────────

def test_key_and_token_never_reach_any_message(key_file, monkeypatch, capsys):
    """Goes red if ``redact`` is reduced to ``return str(text)``."""
    from pcxa import _config
    from pcxa._http import ConnectionError as HTTPConnectionError
    from pcxa.commands import auth

    # A proxy that echoes the request body into its error.
    transport(monkeypatch, HTTPConnectionError(f"proxy refused body {json.dumps({'key': KEY})}"))
    with pytest.raises(AgentAuthError) as exc:
        AgentToken(BASE, key_file).token()
    assert KEY not in str(exc.value) and exc.value.__cause__ is None

    # A server error that echoes the key and a token back.
    transport(monkeypatch, FakeResponse(400, {"error": f"bad key {KEY}", "access": "tok-LEAK"}))
    with pytest.raises(AgentAuthError) as exc:
        AgentToken(BASE, key_file).token()
    assert KEY not in str(exc.value)

    # The same failure through whoami's output.
    transport(monkeypatch, FakeResponse(400, {"error": f"bad key {KEY}"}))
    monkeypatch.setattr(_config, "find_local_config", lambda: {})
    monkeypatch.setattr(auth, "load_config", lambda: {"profiles": {}})
    monkeypatch.setenv(_agent.KEY_FILE_ENV, str(key_file))
    with pytest.raises(SystemExit):
        auth.cmd_whoami(None, argparse.Namespace(profile=None))
    captured = capsys.readouterr()
    assert KEY not in captured.out + captured.err
    assert "[REDACTED]" in captured.out


def test_repr_holds_no_secret(key_file, monkeypatch):
    transport(monkeypatch, ok("tok-1"))
    tok = AgentToken(BASE, key_file)
    tok.token()
    assert KEY not in repr(tok) and "tok-1" not in repr(tok)
