# Linux Porting Assessment

## Summary

The application is largely portable. Its Python dependencies, Flask routes,
SQLite database, RCON protocol implementation, socket checks, and JAR launch
code do not inherently require Windows.

The remaining work is mainly deployment and lifecycle integration:

- replace `.bat` launch scripts with Linux shell scripts or service units;
- recreate the virtual environment for Linux;
- document environment variables for Linux shells and systemd;
- provide a Linux-safe process-launch configuration;
- add Linux CI/runtime checks;
- remove Windows-only local artifacts and machine-specific paths.

The current baseline suite passes on Windows: 16 tests, 0 failures.

## Linux Compatibility Findings

### No code changes required

These areas are already compatible with Linux:

- Flask, Flask-SQLAlchemy, Waitress, psutil, and SQLite.
- `pathlib.Path` and project-relative path construction.
- RCON communication over TCP and the `127.0.0.1` loopback restriction.
- the JAR filename validation in `minecraft_server_jar()`;
- `.jar` launch through `subprocess.Popen` with `shell=False`;
- the Caddy reverse-proxy configuration.

The WSGI entrypoint [wsgi.py](wsgi.py) imports the application correctly.
It can be used with Waitress:

```bash
python3 -m waitress --listen=127.0.0.1:8000 wsgi:app
```

### Windows-specific launch scripts

[start_server.bat](start_server.bat) and
[start_caddy.bat](start_caddy.bat) must be replaced or supplemented.
Both contain batch syntax, Windows virtualenv paths, `py -3.12`, and
Windows-specific process expectations.

Recommended additions:

- `start_server.sh` for manual development;
- `start_caddy.sh` for manual Caddy startup, if needed;
- `webservermc.service` for the Waitress process;
- `caddy.service` integration or the distribution-provided Caddy service.

An example manual script is:

```bash
#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
exec .venv/bin/python -m waitress --listen=127.0.0.1:8000 wsgi:app
```

Do not copy the existing Windows `.venv` directory to Linux. It contains
Windows executables and extension modules such as `psutil` and compiled packages.
Create a fresh `.venv` with Linux Python.

### Process launch behavior

[src/main.py](src/main.py) opens a separate Windows console for Minecraft
processes started through the admin page. Linux starts the process in a new
session and appends its output to `web-admin-server.log`; the admin page reads
Minecraft's `logs/latest.log` for its live output panel.

This is a robustness improvement, not a requirement for the existing RCON
restart flow. The application currently treats RCON as the primary graceful
stop mechanism.

### Environment variables

The existing `MC_*`, `SECRET_KEY`, `ADMIN_PASSWORD_HASH`,
`MC_STATS_API_TOKEN`, and `DATABASE_URL` variables are OS-independent.
Linux configuration needs to use systemd environment files or process-manager
settings instead of Windows user environment variables.

Example systemd configuration:

```ini
[Service]
WorkingDirectory=/srv/webservermc
EnvironmentFile=/srv/webservermc/.env
ExecStart=/srv/webservermc/.venv/bin/python -m waitress --listen=127.0.0.1:8000 wsgi:app
Restart=on-failure
User=webservermc
Group=webservermc
```

Protect `.env` and the instance database with restrictive file permissions.
The web server Linux user must have read/write access to `instance/` and read
access to `templates/`, `static/`, `data/`, and the configured Minecraft
server directory/JAR.

Do not expose RCON publicly. Keep RCON and the Minecraft game server bound as
required by the server's firewall and network design.

### Python and package versions

Use a supported Linux Python 3.12 environment or a version that is verified
by the project. The current Windows script explicitly creates Python 3.12
environments, and `requirements.txt` is not OS-specific.

Before deployment, install dependencies into the Linux virtual environment and
run the complete test suite there.

### Documentation

[SERVER_ADMIN_SETUP.md](SERVER_ADMIN_SETUP.md) needs Linux instructions in
addition to its existing Windows setup:

- replace PowerShell secret/hash commands with Bash/Python commands;
- replace Windows Environment Variables with `.env` or systemd
  `EnvironmentFile`;
- replace `start_server.bat` and `start_caddy.bat` references;
- replace `plugins\MCWebIterface\config.yml` with a platform-neutral plugin
  path or document Linux paths;
- mention the systemd service and log location.

No runtime code was found that uses backslashes in Python paths; any remaining
Windows path references are confined to setup scripts and documentation.

## Recommended Implementation Order

1. **Add Linux scripts and service files**
   - add `start_server.sh`;
   - add a systemd unit for Waitress;
   - optionally add Caddy systemd integration.
2. **Make process launching platform-aware**
   - add `start_new_session=True` on Linux;
   - retain the existing Windows `CREATE_NEW_PROCESS_GROUP` behavior.
3. **Move environment configuration to Linux conventions**
   - provide an `.env.example` template;
   - document systemd `EnvironmentFile`;
   - set ownership and permissions for secrets and writable paths.
4. **Make Linux-specific tests part of CI**
   - run dependency installation;
   - run all tests;
   - verify `wsgi:app` startup;
   - verify RCON and JAR start/restart behavior.
5. **Test in the target distribution**
   - verify Java discovery through `java` or `MC_JAVA_PATH`;
   - verify local TCP ports and firewall behavior;
   - verify Caddy and Waitress with HTTPS;
   - verify SQLite persistence and static/map downloads.
6. **Deploy as a dedicated non-root user**
   - use a service account;
   - restrict access to secrets and the instance database;
   - keep RCON loopback-only.

## Validation Checklist

- [ ] A fresh Linux virtual environment starts from `requirements.txt`.
- [ ] `python3 -m unittest discover -s tests -v` passes on Linux.
- [ ] Waitress starts `wsgi:app` on `127.0.0.1:8000`.
- [ ] Caddy proxies the configured domains to Waitress.
- [ ] Admin login, CSRF, and secure cookie settings work over HTTPS.
- [ ] The SQLite database is writable and persists across service restarts.
- [ ] `MC_SERVER_DIR` and `MC_SERVER_JAR` accept Linux absolute paths.
- [ ] Java is found through `MC_JAVA_PATH` or `PATH`.
- [ ] RCON remains reachable only on loopback.
- [ ] Start/restart works in a clean systemd-managed process.
- [ ] The map download and stats ingestion routes pass Linux tests.
- [ ] Windows `.venv` directories and binaries are removed from deployment
  or ignored by source control.
