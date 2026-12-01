"""Following up on review items: KIND:ID refs, list filters, show, option picking, notes.

Fake data only. Each test fails with its change removed.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from test_admin import BASE, parser
from test_admin import run as _run  # noqa: F401  (parser helpers shared)
from test_admin import _Resp
from pcxa.commands.admin import SUB_HANDLERS

NOW = datetime.now(timezone.utc)


def _iso(days):
    return (NOW - timedelta(days=days)).isoformat()


def _q(i, **kw):
    row = {"kind": "question", "id": i, "question_kind": "question", "state": "open",
           "created_at": _iso(3), "blocking": False, "allow_note": True, "options": [],
           "recommended": None, "question": f"Line one {i}\nsecond", "context": "Full context.\nMore.",
           "target": {"type": "activity", "id": 9, "project_id": 4, "title": "Pour slab"},
           "asked_by": {"display_name": "Ana Roe", "is_agent": True, "agent_name": "qa-bot"},
           "comment_id": 77, "answer": None, "can_answer": True}
    row.update(kw)
    return row


OPTS = [{"id": "ship", "label": "Ship it", "description": "Go now"},
        {"id": "hold", "label": "Hold", "description": "Wait a week"},
        {"id": "hotfix", "label": "Hotfix first", "description": ""}]
ACT = {"kind": "activity", "id": 9, "title": "Pour slab", "status": "blocked", "since": _iso(11),
       "wbs_code": "1.2", "project_id": 4, "project_name": "Tower"}


class Server:
    """Routes the needs-you list, a question detail and the answer POST."""
    company_id, project_id, base_url = 3, 7, BASE

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def _request(self, method, url, params=None, json=None, timeout=None):
        self.calls.append((method, url, json))
        if method == "POST":
            for r in self.rows:
                if url.endswith(f"/{r['id']}/answer/"):
                    r["state"] = "answered"
            return _Resp({"ok": True})
        if url.endswith("/needs-you/"):
            return _Resp({"results": self.rows, "has_more": False})
        item = next(r for r in self.rows if url.endswith(f"/questions/{r['id']}/"))
        return _Resp({k: v for k, v in item.items() if k != "question_kind"})

    @property
    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


def go(argv, rows, capsys=None, fmt="table"):
    srv = Server(rows)
    args = parser().parse_args(["--format", fmt, "needs-you", *argv])
    SUB_HANDLERS["needs-you"][args.needs_you_command](srv, args)
    return srv, (capsys.readouterr().out if capsys else "")


def test_list_gives_every_kind_a_ref_and_a_meaningful_line(capsys):
    _, out = go(["list"], [ACT, _q(2), _q(2, kind="chat_request")], capsys)
    lines = out.splitlines()
    assert lines[0] == "activity:9 | Pour slab (blocked), blocked 11d"
    assert "question:2 | Ana Roe (agent), 3d, on Pour slab: Line one 2 [free-text]" == lines[1]
    assert "chat_request:2" in lines[2]
    assert "show REF" in lines[-1] and lines[-1].startswith("3 items.")


def test_list_marks_options_and_updates(capsys):
    _, out = go(["list"], [_q(1, options=OPTS), _q(2, question_kind="update")], capsys)
    assert "[3 options]" in out and "[update]" in out


def test_list_filters_from_kind_state(capsys):
    rows = [ACT, _q(1), _q(2, asked_by={"display_name": "Bo Li"}), _q(3, state="answered")]
    assert go(["list", "--from", "ana", "--kind", "question", "--state", "open"], rows, capsys)[1] \
        .count("question:1") == 1
    assert "activity:9" not in go(["list", "--kind", "question"], rows, capsys)[1]
    assert "Bo Li" in go(["list", "--from", "bo"], rows, capsys)[1]


def test_list_json_adds_flat_keys_and_fields_trims(capsys):
    _, out = go(["list", "--fields", "ref,asked_by_name,target_title,age_days"], [_q(2)], capsys, "json")
    assert json.loads(out)["results"] == [{"ref": "question:2", "asked_by_name": "Ana Roe (agent)",
                                           "target_title": "Pour slab", "age_days": 3}]
    full = json.loads(go(["list"], [_q(2)], capsys, "json")[1])["results"][0]
    assert full["context"] == "Full context.\nMore." and full["ref"] == "question:2"


def test_show_prints_options_numbered_with_recommended_and_answer_command(capsys):
    _, out = go(["show", "question:2"], [_q(2, options=OPTS, recommended="hold", blocking=True)], capsys)
    assert "  1. [ship] Ship it - Go now" in out
    assert "  2. [hold] Hold - Wait a week  <- recommended" in out
    assert "blocking: yes" in out and "Note: allowed (optional)" in out
    assert "Full context.\nMore." in out and "Ana Roe (agent)" in out and "Pour slab" in out
    assert "comments list 9" in out and "--recommended" in out
    assert "needs-you answer question:2 --option" in out


def test_show_free_text_update_and_no_note(capsys):
    assert "free-text: answer with --note" in go(["show", "question:2"], [_q(2)], capsys)[1]
    assert "update request" in go(["show", "question:2"], [_q(2, question_kind="update")], capsys)[1]
    assert "not allowed: pick an option" in go(
        ["show", "question:2"], [_q(2, options=OPTS, allow_note=False)], capsys)[1]


def test_show_accepts_a_bare_id_and_reports_blocked_answer(capsys):
    _, out = go(["show", "2"], [_q(2, can_answer=False, answer_blocked_reason="not addressed to you")], capsys)
    assert "not addressed to you" in out


@pytest.mark.parametrize("wanted", ["hold", "2", "Hol", "hotfix"])
def test_answer_picks_option_by_id_number_or_label_prefix(wanted, capsys):
    srv, out = go(["answer", "question:2", "--option", wanted], [_q(2, options=OPTS)], capsys)
    sent = srv.posts[0]
    assert sent[1] == f"{BASE}/api/questions/2/answer/"
    assert sent[2] == {"option_id": {"hold": "hold", "2": "hold", "Hol": "hold", "hotfix": "hotfix"}[wanted]}
    assert "State now: answered" in out


def test_answer_ambiguous_prefix_and_unknown_option_list_valid_ones_and_send_nothing(capsys):
    for bad in ("Ho", "nope", "9"):
        srv = Server([_q(2, options=OPTS)])
        args = parser().parse_args(["needs-you", "answer", "question:2", "--option", bad])
        with pytest.raises(SystemExit) as e:
            SUB_HANDLERS["needs-you"]["answer"](srv, args)
        assert e.value.code == 1 and srv.posts == []
        err = capsys.readouterr().err
        assert "1. [ship] Ship it" in err and "3. [hotfix]" in err


def test_answer_recommended_and_missing_recommended(capsys):
    srv, _ = go(["answer", "question:2", "--recommended"], [_q(2, options=OPTS, recommended="ship")], capsys)
    assert srv.posts[0][2] == {"option_id": "ship"}
    with pytest.raises(SystemExit):
        go(["answer", "question:2", "--recommended"], [_q(2, options=OPTS)])


def test_answer_option_and_note_note_alone_and_note_refused_when_not_allowed():
    srv, _ = go(["answer", "question:2", "--option", "1", "--note", "go"], [_q(2, options=OPTS)])
    assert srv.posts[0][2] == {"option_id": "ship", "note": "go"}
    srv, _ = go(["answer", "question:2", "--note", "free"], [_q(2)])
    assert srv.posts[0][2] == {"note": "free"}
    for argv, row in ((["--option", "1", "--note", "x"], _q(2, options=OPTS, allow_note=False)),
                      (["--note", "x"], _q(2, options=OPTS, allow_note=False))):
        srv = Server([row])
        with pytest.raises(SystemExit):
            SUB_HANDLERS["needs-you"]["answer"](
                srv, parser().parse_args(["needs-you", "answer", "question:2", *argv]))
        assert srv.posts == []


def test_answer_note_file_and_stdin(tmp_path, monkeypatch):
    f = tmp_path / "n.txt"
    f.write_text("long\nnote")
    assert go(["answer", "question:2", "--note-file", str(f)], [_q(2)])[0].posts[0][2] == {"note": "long\nnote"}
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO("from stdin"))
    assert go(["answer", "question:2", "--note-file", "-"], [_q(2)])[0].posts[0][2] == {"note": "from stdin"}


def test_update_item_is_acknowledged_with_a_note():
    srv, _ = go(["answer", "question:3", "--note", "Seen"], [_q(3, question_kind="update")])
    assert srv.posts[0][2] == {"note": "Seen"}


def test_answer_dry_run_prints_the_exact_payload_and_posts_nothing(capsys):
    srv = Server([_q(2, options=OPTS)])
    args = parser().parse_args(["--dry-run", "needs-you", "answer", "question:2", "--option", "2", "--note", "n"])
    SUB_HANDLERS["needs-you"]["answer"](srv, args)
    assert srv.posts == []
    assert '{"option_id": "hold", "note": "n"}' in capsys.readouterr().out


def test_answer_refuses_activity_refs_and_bad_refs_and_answered_items(capsys):
    for ref in ("activity:9", "bogus:1", "x"):
        with pytest.raises(SystemExit):
            go(["answer", ref, "--note", "x"], [ACT])
    srv = Server([_q(2, state="answered", answer={"note": "done"})])
    with pytest.raises(SystemExit):
        SUB_HANDLERS["needs-you"]["answer"](srv, parser().parse_args(
            ["needs-you", "answer", "question:2", "--note", "again"]))
    assert srv.posts == []


def test_chat_request_ref_uses_the_chat_route():
    row = _q(5, kind="chat_request", options=OPTS)
    srv, _ = go(["answer", "chat_request:5", "--option", "ship"], [row])
    assert srv.posts[0][1] == f"{BASE}/api/chat/requests/5/answer/"


def test_parser_default_is_still_json_for_other_commands_and_equal_to_json():
    from pcxa._parser import build_parser
    assert build_parser().parse_args(["activities", "list"]).format == "json"
    assert build_parser().parse_args(["-f", "json", "needs-you", "list"]).format == "json"


def test_main_without_format_prints_text_not_json(monkeypatch, capsys):
    import pcxa._main as m
    srv = Server([_q(2)])
    monkeypatch.setattr("sys.argv", ["pcxa", "needs-you", "list"])
    monkeypatch.setattr(m, "load_config", lambda: {})
    monkeypatch.setattr(m, "get_profile", lambda c, n: (n, {}))
    monkeypatch.setattr(m, "APIClient", lambda *a, **k: srv)
    monkeypatch.setattr(m, "resolve_ids", lambda *a, **k: None)
    monkeypatch.setattr(m, "_check_for_update", lambda *a, **k: None)
    m.main()
    out = capsys.readouterr().out
    assert out.startswith("question:2 | Ana Roe") and not out.lstrip().startswith("{")
