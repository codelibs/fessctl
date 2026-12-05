import json
import zipfile

import pytest
from conftest import fess_version_at_least
from typer.testing import CliRunner

from fessctl.commands.maintenance import maintenance_app

pytestmark = pytest.mark.skipif(
    not fess_version_at_least(15, 10), reason="the maintenance admin API needs Fess 15.10 or later"
)


@pytest.fixture(scope="module")
def runner():
    """
    Provides a CliRunner instance for invoking commands.
    """
    return CliRunner()


def _operations(runner):
    result = runner.invoke(maintenance_app, ["status", "--output", "json"])
    assert result.exit_code == 0, f"Status failed: {result.stdout}"
    operations = json.loads(result.stdout)["response"]["operations"]
    return {operation["name"]: operation["running"] for operation in operations}


def test_maintenance_status(runner, fess_service):
    assert _operations(runner).keys() == {"reindex", "reload_doc_index", "clear_crawler_index", "reindex_config"}


# Only requests that leave the indices as they are; the instance is shared with the other tests.
def test_maintenance_reindex_failure_leaves_nothing_running(runner, fess_service):
    result = runner.invoke(maintenance_app, ["reindex", "--shards", "invalid", "--yes"])

    assert result.exit_code == 1, result.stdout
    assert _operations(runner)["reindex"] is False


def test_maintenance_diagnostic(runner, fess_service, tmp_path):
    dest = tmp_path / "diagnostic.zip"

    result = runner.invoke(maintenance_app, ["diagnostic", "--dest", str(dest)])

    assert result.exit_code == 0, f"Download failed: {result.stdout}"
    with zipfile.ZipFile(dest) as archive:
        assert any(name.endswith("/es_cat_indices.txt") for name in archive.namelist())
