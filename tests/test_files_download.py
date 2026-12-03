from unittest.mock import Mock

import pytest

from pcxa._parser import build_parser
from pcxa.commands.files import cmd_files_download
from tests.conftest import FakeResponse


FILES_URL = "https://api.example.com/api/companies/1/projects/2/files/8/"
SIGNED_URL = "https://example.test/download"
OLD_VERSION = {"id": 11, "version_number": 1, "file_metadata": {"original_filename": "old.html"}}
CURRENT_VERSION = {"id": 12, "version_number": 2, "file_metadata": {"original_filename": "current.html"}}


def file_detail():
    return FakeResponse(200, {
        "title": "QA report",
        "current_version": CURRENT_VERSION,
        "versions": [CURRENT_VERSION, OLD_VERSION],
    })


@pytest.mark.parametrize(
    ("flags", "expected_version", "filename"),
    [
        ([], 12, "current.html"),
        (["--version-id", "11"], 11, "old.html"),
        (["--version-id", "11", "-o", "verified.html"], 11, "verified.html"),
    ],
)
def test_download_uses_selected_version(client, monkeypatch, tmp_path, flags, expected_version, filename):
    monkeypatch.chdir(tmp_path)
    client.session.responses = [file_detail(), FakeResponse(200, {"url": SIGNED_URL})]
    response = Mock(headers={})
    response.iter_content.return_value = [b"report bytes"]
    fetch = Mock(return_value=response)
    monkeypatch.setattr("pcxa.commands.files.requests.get", fetch)

    args = build_parser().parse_args(["files", "download", "8", *flags])
    cmd_files_download(client, args)

    assert [call["url"] for call in client.session.calls] == [
        FILES_URL,
        f"{FILES_URL}versions/{expected_version}/presign-download/",
    ]
    fetch.assert_called_once_with(SIGNED_URL, stream=True, timeout=120)
    assert (tmp_path / filename).read_bytes() == b"report bytes"


def test_missing_version_stops_before_presign(client, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    client.session.responses = [file_detail()]
    fetch = Mock()
    monkeypatch.setattr("pcxa.commands.files.requests.get", fetch)

    args = build_parser().parse_args(["files", "download", "8", "--version-id", "99"])
    with pytest.raises(SystemExit) as exc:
        cmd_files_download(client, args)

    assert exc.value.code == 1
    assert "File 8 has no version with ID 99" in capsys.readouterr().err
    assert [call["url"] for call in client.session.calls] == [FILES_URL]
    fetch.assert_not_called()
    assert not list(tmp_path.iterdir())
