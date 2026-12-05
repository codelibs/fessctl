"""
Unit tests for the maintenance command.
"""
from unittest.mock import Mock, patch

import pytest
from typer.testing import CliRunner

from fessctl.api.client import FessAPIClient
from fessctl.cli import app
from fessctl.commands.maintenance import maintenance_app
from fessctl.config.settings import Settings

OK = {"response": {"status": 0}}


@pytest.fixture
def runner():
    return CliRunner()


def mock_client(mock_client_class, method, result=OK):
    client = Mock()
    getattr(client, method).return_value = result
    mock_client_class.return_value = client
    return client


class TestMaintenanceStatus:
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_status_lists_the_operations(self, mock_client_class, runner):
        mock_client(mock_client_class, "get_maintenance_status", {"response": {"status": 0, "operations": [
            {"name": "reindex", "running": False},
            {"name": "reload_doc_index", "running": True, "hostname": "fess-node1", "created_time": 1796431977058},
            {"name": "clear_crawler_index", "running": False},
            {"name": "reindex_config", "running": False},
        ]}})

        result = runner.invoke(maintenance_app, ["status"])

        assert result.exit_code == 0
        assert "| reindex | False | - | - |" in result.stdout
        assert "| reload_doc_index | True | fess-node1 | 1796431977058 |" in result.stdout
        assert "| clear_crawler_index | False |" in result.stdout
        assert "| reindex_config | False |" in result.stdout

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_status_failure_exits_with_status(self, mock_client_class, runner):
        mock_client(mock_client_class, "get_maintenance_status",
                    {"response": {"status": 3, "message": "Unauthorized request."}})

        result = runner.invoke(maintenance_app, ["status"])

        assert result.exit_code == 3
        assert "Unauthorized request." in result.stdout


# command line, client method, success message
OPERATIONS = [
    (["reindex"], "reindex_documents", "Reindexing started"),
    (["reload"], "reload_document_index", "Reload of the document index started"),
    (["delete-crawler-index"], "delete_crawler_index", "Deletion of the crawler indices started"),
    (["rebuild", "--config"], "rebuild_config_indices", "Rebuild started"),
]


class TestMaintenanceOperations:
    @pytest.mark.parametrize("args,method,message", OPERATIONS)
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_aborts_without_confirmation(self, mock_client_class, args, method, message, runner):
        result = runner.invoke(maintenance_app, args, input="n\n")

        assert result.exit_code != 0
        getattr(mock_client_class.return_value, method).assert_not_called()

    @pytest.mark.parametrize("args,method,message", OPERATIONS)
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_confirmed_at_the_prompt(self, mock_client_class, args, method, message, runner):
        client = mock_client(mock_client_class, method)

        result = runner.invoke(maintenance_app, args, input="y\n")

        assert result.exit_code == 0
        assert message in result.stdout
        getattr(client, method).assert_called_once()

    @pytest.mark.parametrize("args,method,message", OPERATIONS)
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_failure_exits_with_status(self, mock_client_class, args, method, message, runner):
        mock_client(mock_client_class, method, {"response": {"status": 1, "message": "Already running."}})

        result = runner.invoke(maintenance_app, [*args, "--yes"])

        assert result.exit_code == 1
        assert "Already running." in result.stdout

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_reload_without_the_engine_plugins_exits_with_9(self, mock_client_class, runner):
        mock_client(mock_client_class, "reload_document_index", {"response": {"status": 9, "message": "Not available."}})

        result = runner.invoke(maintenance_app, ["reload", "--yes"])

        assert result.exit_code == 9

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_reindex_sends_the_defaults(self, mock_client_class, runner):
        client = mock_client(mock_client_class, "reindex_documents")

        result = runner.invoke(maintenance_app, ["reindex", "--yes"])

        assert result.exit_code == 0
        client.reindex_documents.assert_called_once_with({"replace_aliases": True, "reset_dictionaries": False})

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_reindex_sends_the_options(self, mock_client_class, runner):
        client = mock_client(mock_client_class, "reindex_documents")

        result = runner.invoke(maintenance_app, [
            "reindex", "--no-replace-aliases", "--reset-dictionaries", "--shards", "5",
            "--auto-expand-replicas", "0-1", "--yes"])

        assert result.exit_code == 0
        client.reindex_documents.assert_called_once_with({
            "replace_aliases": False, "reset_dictionaries": True,
            "number_of_shards_for_doc": "5", "auto_expand_replicas_for_doc": "0-1"})

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_rebuild_sends_the_targets(self, mock_client_class, runner):
        client = mock_client(mock_client_class, "rebuild_config_indices")

        result = runner.invoke(maintenance_app, ["rebuild", "--config", "--log", "--yes"])

        assert result.exit_code == 0
        client.rebuild_config_indices.assert_called_once_with({
            "rebuild_config_index": True, "rebuild_user_index": False,
            "rebuild_log_index": True, "load_bulk_data": False})


    @pytest.mark.parametrize("args", [["rebuild"], ["rebuild", "--load-bulk-data"], ["rebuild", "--yes"]])
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_rebuild_without_a_target_fails_before_the_prompt(self, mock_client_class, args, runner):
        result = runner.invoke(maintenance_app, args)

        assert result.exit_code == 1
        assert "Select at least one of --config, --user and --log" in result.stdout
        assert "Rebuild the selected indices?" not in result.stdout
        mock_client_class.return_value.rebuild_config_indices.assert_not_called()


class TestMaintenanceDiagnostic:
    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_diagnostic_downloads_to_dest(self, mock_client_class, runner, tmp_path):
        dest = tmp_path / "diagnostic.zip"
        client = mock_client(mock_client_class, "download_diagnostic",
                             {"response": {"status": 0, "path": str(dest), "size": 12}})

        result = runner.invoke(maintenance_app, ["diagnostic", "--dest", str(dest)])

        assert result.exit_code == 0
        assert "12 bytes" in result.stdout
        client.download_diagnostic.assert_called_once_with(dest)

    @patch("fessctl.commands.maintenance.FessAPIClient")
    def test_diagnostic_keeps_an_existing_file(self, mock_client_class, runner, tmp_path):
        dest = tmp_path / "diagnostic.zip"
        dest.write_bytes(b"old")

        result = runner.invoke(maintenance_app, ["diagnostic", "--dest", str(dest)])

        assert result.exit_code == 1
        mock_client_class.return_value.download_diagnostic.assert_not_called()


# client call, HTTP function used by httpx, expected URL path, expected JSON body
REQUESTS = [
    (lambda c: c.get_maintenance_status(), "get", "/api/admin/maintenance", None),
    (lambda c: c.reindex_documents({"replace_aliases": False}), "put", "/api/admin/maintenance/reindex",
     {"replace_aliases": False}),
    (lambda c: c.reload_document_index(), "put", "/api/admin/maintenance/reload", None),
    (lambda c: c.delete_crawler_index(), "delete", "/api/admin/maintenance/crawler", None),
    (lambda c: c.rebuild_config_indices({"rebuild_log_index": True}), "put", "/api/admin/maintenance/rebuild",
     {"rebuild_log_index": True}),
]


def make_client():
    settings = Mock(spec=Settings)
    settings.fess_endpoint = "http://fess.example"
    settings.access_token = "test-token"
    settings.fess_version = "15.10.0"
    return FessAPIClient(settings)


@pytest.mark.parametrize("call,http_method,path,body", REQUESTS)
def test_client_requests(call, http_method, path, body):
    with patch(f"fessctl.api.client.httpx.{http_method}") as send:
        send.return_value.json.return_value = OK

        assert call(make_client()) == OK

    assert send.call_args.args[0] == f"http://fess.example{path}"
    assert send.call_args.kwargs.get("json") == body


def test_client_downloads_the_diagnostic(tmp_path):
    client = make_client()
    with patch.object(client, "_download", return_value=OK) as download:
        client.download_diagnostic(tmp_path / "d.zip")

    download.assert_called_once_with("http://fess.example/api/admin/maintenance/diagnostic", tmp_path / "d.zip")


# the server creates the index (reindex) or flushes the dictionaries (reload) before it answers
@pytest.mark.parametrize("call", [lambda c: c.reindex_documents({}), lambda c: c.reload_document_index()])
def test_client_waits_for_slow_maintenance_requests(call):
    with patch("fessctl.api.client.httpx.put") as send:
        send.return_value.json.return_value = OK

        call(make_client())

    assert send.call_args.kwargs["timeout"] >= 120


def test_client_keeps_the_timeout_of_other_requests():
    with patch("fessctl.api.client.httpx.put") as send:
        send.return_value.json.return_value = OK

        make_client().rebuild_config_indices({})

    assert send.call_args.kwargs["timeout"] == 5.0


def test_help_names_the_required_version(runner):
    result = runner.invoke(app, ["maintenance", "--help"])

    assert "Fess 15.10 or later" in result.stdout


def test_maintenance_is_registered(runner):
    result = runner.invoke(app, ["maintenance", "--help"])

    assert result.exit_code == 0
    assert "delete-crawler-index" in result.stdout
