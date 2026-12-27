# Minecraft player-stat synchronization

The website accepts player snapshots from the statistics plugin installed on
the Paper server. The game server and website can be in different folders and
on different machines; the plugin sends HTTPS requests to the website and does
not need the website's or server's filesystem path.

## Website token

Set a random token named `MC_STATS_API_TOKEN` in the website process environment
or in the website installation's `.env` file. For this deployment, that file
is under `C:\Sites\cubeblade\WebserverMc`, not the Minecraft server directory.
The website loads `.env` when it starts, so restart the website process after
changing the token.

Generate a replacement token locally in PowerShell:

```powershell
py -c "import secrets; print(secrets.token_urlsafe(32))"
```

Keep the token private. Configure the same value in the existing server
`MCWebIterface` plugin at `plugins/MCWebIterface/config.yml`:

```yaml
stats-sync:
  endpoint: https://hub.cubeblade.de/api/minecraft/stats
  token: replace-with-the-same-random-api-token
  interval-seconds: 300
```

The plugin token must contain at least 32 characters. If a token has been
exposed, rotate it in both places and restart the website and Minecraft server.
Do not reuse the RCON password or any other website credential as this token.

## Plugin destination and payload

Configure the existing plugin to send an authenticated JSON `POST` to:

```text
https://hub.cubeblade.de/api/minecraft/stats
```

The request header must be `Authorization: Bearer <MC_STATS_API_TOKEN>`. The
body must have this shape; send between 1 and 100 player records per request:

```json
{
  "players": [
    {
      "username": "PlayerName",
      "uuid": "00000000-0000-4000-8000-000000000001",
      "playtime_seconds": 3600,
      "kills": 4,
      "deaths": 2,
      "blocks_placed": 20,
      "blocks_broken": 30,
      "last_seen": "2026-12-18T12:00:00Z"
    }
  ]
}
```

`last_seen` must be a timezone-aware ISO-8601 timestamp. The request body is
limited to 64 KiB. The endpoint upserts records by UUID, accepts player renames,
and ignores older snapshots so delayed requests cannot overwrite newer stats.

The Paper server can remain in its own directory. Keep `MCWebIterface` in
that server's `plugins` folder and point its HTTP destination at the URL above;
do not configure `MC_SERVER_DIR`, Java, RCON, or a console agent in the website.

## Public pages and verification

The public player hub is available at `https://hub.cubeblade.de/`; the
memorial website also links to it at `/hub/`. Player profiles and the directory
are public. No admin login or host-monitoring dashboard is needed for sync.

After updating the plugin settings and restarting both processes, check the
website's application log for POST errors, then open the player hub and
`https://hub.cubeblade.de/players`. API responses indicate common configuration
problems:

- `503`: `MC_STATS_API_TOKEN` is missing or shorter than 32 characters in the
  running website process.
- `401`: the plugin's bearer token does not match the website token.
- `400`, `413`, or `415`: the plugin's JSON fields, batch size, body size, or
  content type do not match the API contract.
- `409`: a username is already attached to a different UUID; correct the
  conflicting player identity before retrying.

## Player avatars

The website fetches avatar PNGs by UUID from `crafatar.com`, or from
`mc-heads.net` if the first provider fails. It validates each image and stores
it under `instance/player-avatars`; browsers only load the local cached copy.
Keep that directory writable by the website service account. If both providers
are unavailable, the player's initial is shown and the website waits 60 seconds
before retrying that avatar.

Never put the bearer token in a URL, source file, screenshot, or log output.
