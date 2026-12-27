# Linux deployment notes

The application now serves the public memorial, player hub, player profiles,
map downloads, and the authenticated Minecraft player-stat ingestion API. It
does not launch or control the Minecraft server and does not expose host
monitoring or an admin dashboard.

## Runtime

The Flask application, SQLAlchemy, SQLite, Waitress, Caddy reverse proxy, and
project-relative paths are OS-independent. Create a fresh Linux virtual
environment; do not copy the Windows `.venv` with its Windows executables and
compiled extensions.

Example Waitress command:

```bash
python3 -m waitress --listen=127.0.0.1:8000 wsgi:app
```

Configure the reverse proxy to serve `hub.cubeblade.de` over HTTPS. The
Minecraft statistics plugin posts to
`https://hub.cubeblade.de/api/minecraft/stats`; it communicates over HTTPS and
does not need access to the website's files or the Minecraft server folder.
See [PLAYER_STATS_SYNC.md](PLAYER_STATS_SYNC.md) for the token and request
contract.

## Configuration and deployment

- `MC_STATS_API_TOKEN` must be available to the running website process.
- `DATABASE_URL` is optional; the default is the project's SQLite database
  under `instance/`.
- Keep `.env` and the database readable only by the website service account.
- The service account needs read access to `templates/`, `static/`, and
  `data/`, and write access to `instance/`.
- Do not expose application or plugin secrets in public logs.
- Keep Minecraft RCON private; this website does not require or use RCON.

Use the Linux Python version supported by the deployment environment, install
`requirements.txt`, and run the test suite before deploying. The application
can be served behind Caddy or another HTTPS reverse proxy; the proxy must route
the public website and hub hostnames to the same Flask application instance and
database.

## Validation checklist

- [ ] A fresh Linux virtual environment installs `requirements.txt`.
- [ ] `python3 -m unittest discover -s tests -v` passes.
- [ ] Waitress starts `wsgi:app` on `127.0.0.1:8000`.
- [ ] HTTPS requests reach the memorial and player hub.
- [ ] A valid plugin request updates the public player list and profile.
- [ ] An invalid or missing bearer token is rejected.
- [ ] SQLite data persists across application restarts.
