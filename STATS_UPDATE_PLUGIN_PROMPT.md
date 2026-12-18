# Prompt: Minecraft stats sync plugin

Build a Minecraft server plugin that sends player statistics to the CubeBlade
web server in this repository. Implement the plugin and the corresponding
server-side API integration; do not just describe an approach.

## Repository context

- The web application is Flask in `src/main.py`, with SQLAlchemy models.
- `Player` stores `username`, `uuid`, `playtime_seconds`, `kills`, `deaths`,
  `blocks_placed`, `blocks_broken`, and `last_seen`.
- The website displays player records through its hub and player pages.
- `/api/stats` is an authenticated, read-only host-metrics endpoint. Do not
  change its meaning or use it for Minecraft player data.
- The existing `/refresh` route is for authenticated browser admins, not a
  plugin endpoint.
- Preserve the current admin login, Minecraft RCON controls, and website
  behavior.

## Requirements

1. Implement a Paper-compatible plugin (use the target server version already
   present in the server project; if unavailable, choose a currently supported
   Paper API version and document it). Collect each player's UUID, current
   username, playtime, kills, deaths, blocks placed/broken, and last-seen time.
2. Send data to a new dedicated Flask endpoint using HTTPS and JSON. Support
   periodic batches and a final best-effort update on player disconnect or
   server shutdown. Do not block the server's main thread on network I/O.
3. Add a dedicated API credential, independent of the admin password and RCON
   password. Load its server-side value from an environment variable and its
   plugin-side value from a protected config file. Require authenticated
   requests, reject missing/invalid credentials, and never log or return the
   credential. Do not expose a public write endpoint.
4. Validate and bound request sizes and field types. Upsert players by UUID so
   retries are safe; do not create duplicate players when names change. Keep
   the latest username and cumulative totals consistent with the server's
   reported data. Handle partial network failures with bounded retries and
   backoff, without losing the latest pending snapshot or flooding logs.
5. Add focused Flask tests for successful authorized ingestion, unauthorized
   requests, malformed/oversized payloads, and repeated updates. Add plugin
   tests for serialization and retry behavior where the plugin framework
   permits.
6. Document plugin installation, required config, HTTPS URL, credential
   provisioning/rotation, update interval, and how to verify data appears on
   the website. Do not include real credentials in source, tests, or examples.

Inspect the existing model, templates, tests, and build conventions before
editing. Keep changes scoped, preserve existing data, and run the relevant
Python tests and plugin build/tests before reporting completion. Report files
changed, API contract, configuration steps, and validation results.
