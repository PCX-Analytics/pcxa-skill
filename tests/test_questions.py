"""The one question shape: Waiting for you, answering, comment categories, deadlines.

Server contract (pcxa questions app): a record question is answered at
POST /api/questions/{id}/answer/, a channel one at POST /api/chat/requests/{id}/answer/,
body {option_id?, note?}; a comment POST takes category update|blocker|null; the activity
list rows carry `deadline` and `is_overdue`. Each test fails with its change removed.
"""

import pytest

from pcxa._api import APIClient

from test_admin import BASE, FakeClient, only_call, parser, run

from pcxa._parser import build_parser
from pcxa.commands.admin import SUB_HANDLERS
from pcxa.commands.activities import cmd_activities_list, cmd_comments_add


def _answer(argv):
    return only_call(run(["needs-you", "answer", *argv]))


def test_answer_option_and_note_post_to_the_record_question_route():
    call = _answer(["12", "--option", "b", "--note", "ship it"])
    assert (call["method"], call["path"]) == ("POST", f"{BASE}/api/questions/12/answer/")
    assert call["payload"] == {"option_id": "b", "note": "ship it"}


def test_note_alone_is_a_valid_answer():
    assert _answer(["12", "--note", "later"])["payload"] == {"note": "later"}


def test_channel_question_uses_the_chat_route():
    call = _answer(["5", "--option", "a", "--chat"])
    assert call["path"] == f"{BASE}/api/chat/requests/5/answer/"
    assert call["payload"] == {"option_id": "a"}


def test_answer_needs_an_option_or_a_note_and_sends_nothing(capsys):
    client = FakeClient()
    with pytest.raises(SystemExit):
        run(["needs-you", "answer", "7"], client)
    assert client.calls == []


def test_answer_dry_run_sends_nothing():
    client = FakeClient()
    args = parser().parse_args(["--dry-run", "needs-you", "answer", "7", "--note", "x"])
    SUB_HANDLERS["needs-you"]["answer"](client, args)
    assert client.calls == []


def test_needs_you_table_shows_a_record_question(capsys):
    body = {"results": [{"kind": "question", "id": 3, "question": "Use crane A?", "blocking": True,
                         "recommended": "a", "target": {"type": "activity", "id": 41}}]}
    args = parser().parse_args(["--format", "table", "needs-you", "list"])
    SUB_HANDLERS["needs-you"]["list"](FakeClient(body), args)
    out = capsys.readouterr().out
    assert "Use crane A?" in out and "[blocking]" in out and "activity 41" in out


class _Capture:
    project_id = 7

    def __init__(self):
        self.posts = []

    def post(self, path, json_data=None, project_scoped=True, timeout=None):
        self.posts.append((path, json_data))
        return {"id": 1}


def _comment(argv):
    c = _Capture()
    cmd_comments_add(c, build_parser().parse_args(["comments", "add", "9", *argv]))
    return c.posts[0]


def test_comment_category_is_sent():
    assert _comment(["--content", "stuck", "--category", "blocker"]) == (
        "activities/9/comments/", {"content": "stuck", "category": "blocker"})


def test_comment_without_category_sends_none():
    assert _comment(["--content", "hi"])[1] == {"content": "hi"}


def test_comment_category_refuses_question():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["comments", "add", "9", "--content", "x", "--category", "question"])


class _Rows:
    project_id = 7

    def __init__(self, rows):
        self.rows = rows

    paginate_params = staticmethod(APIClient.paginate_params)

    def get(self, path, params=None, project_scoped=True):
        return {"count": len(self.rows), "results": self.rows, "next": None}


def test_list_shows_the_server_deadline_and_overdue_flag(capsys):
    rows = [{"id": 1, "title": "Pour slab", "status": "in_progress", "due_date": None,
             "deadline": "2026-11-01", "is_overdue": True}]
    args = build_parser().parse_args(["--format", "table", "activities", "list"])
    cmd_activities_list(_Rows(rows), args)
    out = capsys.readouterr().out
    assert "2026-11-01" in out and "overdue" in out and "yes" in out
