import json

import typer
import yaml

from fessctl.api.client import FessAPIClient, FessAPIClientError
from fessctl.config.settings import Settings
from fessctl.utils import format_result_markdown, output_error
from fessctl.commands.accesstoken import accesstoken_app
from fessctl.commands.backup import backup_app
from fessctl.commands.badword import badword_app
from fessctl.commands.boostdoc import boostdoc_app
from fessctl.commands.crawlinginfo import crawlinginfo_app
from fessctl.commands.dataconfig import dataconfig_app
from fessctl.commands.dict import dict_app
from fessctl.commands.documents import documents_app
from fessctl.commands.duplicatehost import duplicatehost_app
from fessctl.commands.elevateword import elevateword_app
from fessctl.commands.failureurl import failureurl_app
from fessctl.commands.fileauth import fileauth_app
from fessctl.commands.fileconfig import fileconfig_app
from fessctl.commands.general import general_app
from fessctl.commands.group import group_app
from fessctl.commands.joblog import joblog_app
from fessctl.commands.keymatch import keymatch_app
from fessctl.commands.labeltype import labeltype_app
from fessctl.commands.log import log_app
from fessctl.commands.maintenance import maintenance_app
from fessctl.commands.pathmap import pathmap_app
from fessctl.commands.plugin import plugin_app
from fessctl.commands.role import role_app
from fessctl.commands.relatedcontent import relatedcontent_app
from fessctl.commands.relatedquery import relatedquery_app
from fessctl.commands.reqheader import reqheader_app
from fessctl.commands.searchlist import searchlist_app
from fessctl.commands.scheduler import scheduler_app
from fessctl.commands.stats import stats_app
from fessctl.commands.storage import storage_app
from fessctl.commands.suggest import suggest_app
from fessctl.commands.tagtype import tagtype_app
from fessctl.commands.theme import theme_app
from fessctl.commands.systeminfo import systeminfo_app
from fessctl.commands.user import user_app
from fessctl.commands.webauth import webauth_app
from fessctl.commands.webconfig import webconfig_app


app = typer.Typer(no_args_is_help=True)
app.add_typer(accesstoken_app, name="accesstoken")
app.add_typer(backup_app, name="backup")
app.add_typer(badword_app, name="badword")
app.add_typer(boostdoc_app, name="boostdoc")
app.add_typer(crawlinginfo_app, name="crawlinginfo")
app.add_typer(dataconfig_app, name="dataconfig")
app.add_typer(dict_app, name="dict")
app.add_typer(documents_app, name="documents")
app.add_typer(duplicatehost_app, name="duplicatehost")
app.add_typer(elevateword_app, name="elevateword")
app.add_typer(failureurl_app, name="failureurl")
app.add_typer(fileauth_app, name="fileauth")
app.add_typer(fileconfig_app, name="fileconfig")
app.add_typer(general_app, name="general")
app.add_typer(group_app, name="group")
app.add_typer(joblog_app, name="joblog")
app.add_typer(keymatch_app, name="keymatch")
app.add_typer(labeltype_app, name="labeltype")
app.add_typer(log_app, name="log")
app.add_typer(maintenance_app, name="maintenance")
app.add_typer(pathmap_app, name="pathmap")
app.add_typer(plugin_app, name="plugin")
app.add_typer(role_app, name="role")
app.add_typer(relatedcontent_app, name="relatedcontent")
app.add_typer(relatedquery_app, name="relatedquery")
app.add_typer(reqheader_app, name="reqheader")
app.add_typer(searchlist_app, name="searchlist")
app.add_typer(scheduler_app, name="scheduler")
app.add_typer(stats_app, name="stats")
app.add_typer(storage_app, name="storage")
app.add_typer(suggest_app, name="suggest")
app.add_typer(tagtype_app, name="tagtype")
app.add_typer(theme_app, name="theme")
app.add_typer(systeminfo_app, name="systeminfo")
app.add_typer(user_app, name="user")
app.add_typer(webauth_app, name="webauth")
app.add_typer(webconfig_app, name="webconfig")


@app.command()
def ping(
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format: text, json, yaml"
    )
):
    """
    Check the health status of the Fess server.
    """
    client = FessAPIClient(Settings())
    try:
        result = client.ping()
        if client.is_api_v2:
            # Fess 15.7+ /api/v2/health envelope:
            #   healthy: {"response": {"status": 0, "engine": {"status": "GREEN", "ping_status": 0}}}
            #   red:     {"response": {"status": 9, "error": {"message": "...",
            #                          "details": {"engine": {"status": "RED", "ping_status": N}}}}}
            response = result.get("response", {})
            engine = response.get("engine")
            if engine is None:
                engine = response.get("error", {}).get("details", {}).get("engine", {})
            status = engine.get("status", "unknown")
            # The v2 health endpoint does not report timed_out; cluster status is authoritative.
            timed_out = False
            message: str = response.get("error", {}).get("message", "")
        else:
            status = result.get("data", {}).get("status", "unknown")
            timed_out = result.get("data", {}).get("timed_out", True)
            message = result.get("response", {}).get("message", "")

        # The /api/v2 envelope carries the OpenSearch enum name ("GREEN"/"YELLOW"/"RED"), while
        # the legacy /api/v1 body spelled the same value in lower case. Compare case-insensitively
        # so a healthy 15.7+ server is not reported as an error.
        normalized_status = str(status).lower()

        if output == "json":
            typer.echo(json.dumps(result, indent=2))
        elif output == "yaml":
            typer.echo(yaml.dump(result))
        else:
            if normalized_status == "green" and not timed_out:
                typer.echo(format_result_markdown(True, f"Fess server is healthy (status: {status}).", "Server", "ping"))
            elif normalized_status == "yellow":
                typer.echo(format_result_markdown(True, f"Fess server status: {status} (timed_out: {timed_out})", "Server", "ping"))
            else:
                typer.echo(format_result_markdown(False, f"Fess server status: {status} (timed_out: {timed_out}) {message}", "Server", "ping"))
                raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except Exception as e:
        output_error(output, e, "Server", "ping")
        raise typer.Exit(code=1)


# A server error page can be several kilobytes of HTML; keep the message readable.
MAX_ERROR_LENGTH = 300


def main():
    try:
        app()
    except FessAPIClientError as e:
        # A request that never produced a Fess JSON answer (connection refused, timeout,
        # a proxy or non-Fess server replying with HTML). Without this the user gets a
        # Python traceback instead of a message.
        message = str(e)
        if len(message) > MAX_ERROR_LENGTH:
            message = message[:MAX_ERROR_LENGTH] + "..."
        typer.secho(f"Error: {message}", err=True, fg=typer.colors.RED)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
