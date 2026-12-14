"""An agent credential may name only these fields when it registers a file (pcxa answers 403 AGENT_FIELD_NOT_ALLOWED)."""

import pytest

import pcxa.commands.files as files
from tests.test_upload_never_transits_origin import RecordingClient, no_real_put  # noqa: F401

AGENT_CREATE_FIELDS = {"title", "folder", "storage_key", "original_filename", "content_type", "file_size"}


def register(client, tmp_path, monkeypatch, how):
    path = tmp_path / "report.html"
    path.write_bytes(b"0123456789")
    if how == "single":
        files._upload_via_presign(client, path, "Report", 7, [], client._url("files/presign-upload/"), client._url("files/"))
    else:
        item = {"original_filename": "report.html", "content_type": "text/html", "file_size": 10, "storage_key": "k"}
        monkeypatch.setattr(files, "_multipart_presign_and_put", lambda *a, **k: item)
        files._upload_via_multipart_presign(client, path, "Report", 7, [], part_size=5, concurrency=1)
    return client.requests[-1]["json"]


@pytest.mark.parametrize("how", ["single", "multipart"])
def test_an_agent_names_only_the_fields_it_may(how, tmp_path, monkeypatch, no_real_put):  # noqa: F811
    client = RecordingClient()
    client.agent = object()
    sent = register(client, tmp_path, monkeypatch, how)
    assert set(sent) <= AGENT_CREATE_FIELDS and sent["storage_key"]


@pytest.mark.parametrize("how", ["single", "multipart"])
def test_a_person_still_reports_the_size(how, tmp_path, monkeypatch, no_real_put):  # noqa: F811
    client = RecordingClient()
    client.agent = None
    assert register(client, tmp_path, monkeypatch, how)["file_size_input"] == 10
