# Maintenance (fessctl `maintenance`)

## What it is
The operations of the Admin UI Maintenance page: reindex, reload of the document index, deletion of the crawler indices, rebuild of the configuration, user and log indices, and the diagnostic zip download. The operations run in the background on the server.

Needs Fess 15.10 or later. Earlier versions have no maintenance admin API.

## When to use
- Reindex after a mapping or shard setting change.
- Reload the document index after a dictionary change.
- Delete leftover crawler indices (queue, data, filter) while no crawler is running.
- Rebuild the configuration indices with the latest mappings after an upgrade.
- Collect diagnostic information for a bug report.

## Subcommand surface
| Subcommand | Purpose | Required arguments |
| --- | --- | --- |
| `status` | Show which operations are running (`reindex`, `reload_doc_index`, `clear_crawler_index`, `reindex_config`). | none |
| `reindex` | Copy the documents into a new index. `--replace-aliases/--no-replace-aliases` (default: replace), `--reset-dictionaries`, `--shards`, `--auto-expand-replicas`. | none |
| `reload` | Close and reopen the document index. | none |
| `delete-crawler-index` | Delete the crawler indices. | none |
| `rebuild` | Rebuild the selected indices. `--config`, `--user`, `--log`, `--load-bulk-data`. | at least one of `--config`, `--user`, `--log` |
| `diagnostic` | Write the diagnostic zip to a local file. Refuses to overwrite unless `--force` is given. | `--dest PATH` |

`reindex`, `reload`, `delete-crawler-index` and `rebuild` ask for confirmation unless `--yes` is given.

Always reconfirm with `fessctl maintenance <sub> --help`.

## Resource JSON shape
```json
{
  "response": {
    "status": 0,
    "operations": [
      {"name": "reindex", "running": false},
      {"name": "reload_doc_index", "running": true, "hostname": "fess-node1", "created_time": 1796431977058}
    ]
  }
}
```
The commands that start an operation return only `status` (and `version`).

## Gotchas
- Exit code `0` means the operation was accepted, not that it finished or succeeded. The same operation is refused (exit `1`) while it is running.
- `running: false` does not mean success: it is also `false` after a failure. Check the server log.
- A reindex with `--no-replace-aliases` shows `running: false` while documents are still being copied.
- The running state expires after `coordinator.operation.ttl` (2 hours by default); a longer operation then shows `false` and is accepted again.
- `reload` needs the CodeLibs search engine plugins; without them the server answers `404` and the command exits with `9`.
- `rebuild --config` recreates the access token index, so authentication can fail while it is being rebuilt.
- The diagnostic zip does not mask the log files or the exported configuration; check it before sharing.

## Examples
```bash
fessctl maintenance status
fessctl maintenance reindex --shards 5 --yes
fessctl maintenance rebuild --config --user --yes
fessctl maintenance diagnostic --dest fess-diagnostic.zip
```
