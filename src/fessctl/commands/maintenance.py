import json
from pathlib import Path
from typing import Optional

import typer
import yaml

from fessctl.api.client import FessAPIClient
from fessctl.config.settings import Settings
from fessctl.utils import format_list_markdown, format_result_markdown, output_error

maintenance_app = typer.Typer(help="Run the maintenance operations. Needs Fess 15.10 or later.")


def run_operation(call, action: str, prompt: str, success: str, yes: bool, output: str):
    """
    Start a maintenance operation after confirmation; ``call`` runs the request on the client.
    """
    if not yes:
        typer.confirm(prompt, abort=True)

    client = FessAPIClient(Settings())
    try:
        result = call(client)
        response = result.get("response", {})
        status = response.get("status", 1)

        if output == "json":
            typer.echo(json.dumps(result, indent=2))
        elif output == "yaml":
            typer.echo(yaml.dump(result))
        elif status == 0:
            typer.echo(format_result_markdown(True, success, "Maintenance", action))
        else:
            message: str = response.get("message", "")
            typer.echo(format_result_markdown(False, f"Failed to start the operation. {message} Status code: {status}", "Maintenance", action))
        if status != 0:
            raise typer.Exit(code=status)
    except typer.Exit:
        raise
    except Exception as e:
        output_error(output, e, "Maintenance", action)
        raise typer.Exit(code=1)


@maintenance_app.command("status")
def maintenance_status(
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Show which maintenance operations are running. An operation that is not running may have failed.
    """
    client = FessAPIClient(Settings())
    try:
        result = client.get_maintenance_status()
        response = result.get("response", {})
        status = response.get("status", 1)

        if output == "json":
            typer.echo(json.dumps(result, indent=2))
        elif output == "yaml":
            typer.echo(yaml.dump(result))
        elif status == 0:
            typer.echo(format_list_markdown("Maintenance operations", response.get("operations", []), [
                ("NAME", "name"),
                ("RUNNING", "running"),
                ("HOSTNAME", "hostname"),
                ("CREATED_TIME", "created_time"),
            ]))
        else:
            message: str = response.get("message", "")
            typer.echo(format_result_markdown(False, f"Failed to retrieve the maintenance status. {message} Status code: {status}", "Maintenance", "status"))
        if status != 0:
            raise typer.Exit(code=status)
    except typer.Exit:
        raise
    except Exception as e:
        output_error(output, e, "Maintenance", "status")
        raise typer.Exit(code=1)


@maintenance_app.command("reindex")
def reindex_documents(
    replace_aliases: bool = typer.Option(
        True, "--replace-aliases/--no-replace-aliases", help="Move the aliases to the new index after the copy"
    ),
    reset_dictionaries: bool = typer.Option(
        False, "--reset-dictionaries", help="Reset the dictionaries"
    ),
    shards: Optional[str] = typer.Option(
        None, "--shards", help="Number of shards of the new index (default: the server's setting)"
    ),
    auto_expand_replicas: Optional[str] = typer.Option(
        None, "--auto-expand-replicas", help="index.auto_expand_replicas of the new index (default: the server's setting)"
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the confirmation prompt"
    ),
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Copy the documents into a new index. The command returns once the operation has started.
    """
    body: dict = {"replace_aliases": replace_aliases, "reset_dictionaries": reset_dictionaries}
    if shards is not None:
        body["number_of_shards_for_doc"] = shards
    if auto_expand_replicas is not None:
        body["auto_expand_replicas_for_doc"] = auto_expand_replicas
    run_operation(
        lambda c: c.reindex_documents(body), "reindex", "Reindex the documents into a new index?",
        "Reindexing started.", yes, output)


@maintenance_app.command("reload")
def reload_document_index(
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the confirmation prompt"
    ),
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Close and reopen the document index, which makes the search engine read the dictionaries again.
    Needs the CodeLibs search engine plugins.
    """
    run_operation(
        lambda c: c.reload_document_index(), "reload",
        "Reload the document index? It cannot be searched while it is closed.",
        "Reload of the document index started.", yes, output)


@maintenance_app.command("delete-crawler-index")
def delete_crawler_index(
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the confirmation prompt"
    ),
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Delete the crawler indices (queue, data and filter). Do not run this while a crawler is running.
    """
    run_operation(
        lambda c: c.delete_crawler_index(), "delete-crawler-index", "Delete the crawler indices?",
        "Deletion of the crawler indices started.", yes, output)


@maintenance_app.command("rebuild")
def rebuild_config_indices(
    config: bool = typer.Option(False, "--config", help="Rebuild the configuration indices (fess_config)"),
    user: bool = typer.Option(False, "--user", help="Rebuild the user indices (fess_user)"),
    log: bool = typer.Option(False, "--log", help="Rebuild the log indices (fess_log)"),
    load_bulk_data: bool = typer.Option(False, "--load-bulk-data", help="Load the default data"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the confirmation prompt"
    ),
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Rebuild the selected indices with the latest mappings. At least one of --config, --user and --log
    is required.
    """
    if not (config or user or log):
        output_error(output, ValueError("Select at least one of --config, --user and --log."), "Maintenance", "rebuild")
        raise typer.Exit(code=1)
    body = {
        "rebuild_config_index": config,
        "rebuild_user_index": user,
        "rebuild_log_index": log,
        "load_bulk_data": load_bulk_data,
    }
    run_operation(
        lambda c: c.rebuild_config_indices(body), "rebuild", "Rebuild the selected indices?",
        "Rebuild started.", yes, output)


@maintenance_app.command("diagnostic")
def download_diagnostic(
    dest: Path = typer.Option(..., "--dest", "-d", help="File to write the diagnostic zip to"),
    force: bool = typer.Option(
        False, "--force", "-f", help="Overwrite the destination file if it exists"
    ),
    output: str = typer.Option(
        "text", "--output", "-o", help="Output format (text, json, yaml)"
    ),
):
    """
    Download the diagnostic zip file (logs, settings and search engine information).
    """
    client = FessAPIClient(Settings())
    try:
        if dest.exists() and not force:
            raise FileExistsError(f"'{dest}' already exists. Use --force to overwrite it.")

        result = client.download_diagnostic(dest)
        response = result.get("response", {})
        status = response.get("status", 1)

        if output == "json":
            typer.echo(json.dumps(result, indent=2))
        elif output == "yaml":
            typer.echo(yaml.dump(result))
        elif status == 0:
            typer.echo(format_result_markdown(True, f"Diagnostic file downloaded to '{dest}' ({response.get('size')} bytes).", "Maintenance", "diagnostic"))
        else:
            message: str = response.get("message", "")
            typer.echo(format_result_markdown(False, f"Failed to download the diagnostic file. {message} Status code: {status}", "Maintenance", "diagnostic"))
        if status != 0:
            raise typer.Exit(code=status)
    except typer.Exit:
        raise
    except Exception as e:
        output_error(output, e, "Maintenance", "diagnostic")
        raise typer.Exit(code=1)
