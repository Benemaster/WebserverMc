# Server admin setup

## Domains

The Caddyfile serves the memorial page at `www.cubeblade.de`, keeps the player
hub at `hub.cubeblade.de`, and redirects `cubeblade.de` to the `www` address.
In DNS/Playit, configure `cubeblade.de`, `www.cubeblade.de`, and
`hub.cubeblade.de` to reach the Caddy agent on local ports 80 (HTTP) and 443
(HTTPS), with local IP `127.0.0.1`. Caddy proxies the sites to Waitress on
`127.0.0.1:8000`.

## Website admin password

The admin login is enabled only when both `SECRET_KEY` and
`ADMIN_PASSWORD_HASH` are configured. Generate the secret key and password hash
locally in PowerShell; the password is requested without being echoed:

```powershell
$secretKey = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
[Environment]::SetEnvironmentVariable("SECRET_KEY", $secretKey, "User")
$passwordHash = .\.venv\Scripts\python.exe -c "from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass('Admin password: ')))"
[Environment]::SetEnvironmentVariable("ADMIN_PASSWORD_HASH", $passwordHash, "User")
```

Close and reopen the terminal before starting the website. Keep these
environment variables private; do not put the plaintext password or hash in
source control. If the admin login returns a setup-required message, verify both
variables are set for the Windows account running `start_server.bat`.

## Minecraft controls

The admin page uses Minecraft RCON for console commands and graceful restarts.
Do not expose the RCON port publicly. In the Minecraft server folder, configure
`server.properties`:

```properties
enable-rcon=true
rcon.port=25575
rcon.password=choose-a-long-unique-password
```

Restart Minecraft after editing `server.properties`. Keep RCON bound to the
local machine; the web app refuses non-loopback RCON addresses. Do not create a
Playit tunnel or router/firewall allow rule for the RCON port. If you also need
LAN access to Minecraft, restrict RCON separately with your firewall rather
than exposing port 25575.

Configure the Minecraft process in the project `.env` file. Copy
`.env.example` to `.env` and keep the file private. Linux systemd and Windows
processes both read the same variables:

- `MC_RCON_PASSWORD`: the same strong password as `rcon.password`.
- `MC_RCON_PORT`: RCON port; defaults to `25575`.
- `MC_RCON_HOST`: leave unset for `127.0.0.1`.
- `MC_SERVER_DIR`: full path to the Minecraft server folder.
- `MC_SERVER_JAR`: server JAR filename directly inside that folder, e.g. `server.jar`.
- `MC_SERVER_PORT`: Minecraft Java port; defaults to `25565`, used to detect an already-running server.
- `MC_JAVA_PATH`: optional Java executable path; defaults to `java` from `PATH`.
- `MC_JAVA_ARGS`: optional JVM arguments in a shell-style string. The app
  parses them without a shell and places them before `-jar`.

Example `.env` values:

```dotenv
MC_RCON_HOST=127.0.0.1
MC_RCON_PORT=25575
MC_RCON_PASSWORD=replace-with-the-same-rcon-password
MC_SERVER_DIR=/srv/minecraft
MC_SERVER_JAR=purpur-26.4-2665.jar
MC_SERVER_PORT=25565
MC_JAVA_PATH=/usr/bin/java
MC_JAVA_ARGS=-Xms12G -Xmx12G -XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=100 -XX:+UnlockExperimentalVMOptions -XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 -XX:G1HeapRegionSize=32M -XX:G1ReservePercent=15 -XX:InitiatingHeapOccupancyPercent=15
```

The Start and Restart buttons stay disabled unless the RCON password and valid
server folder/JAR are configured. Starting and restarting launch only the configured Java JAR with `nogui`; no
browser-provided value is used as a shell command. On Windows, starting from the
admin page opens a separate Minecraft console window on the server desktop. The
website must run in the interactive Windows session for that window to be
visible; when the website runs as a Windows service, use the live log in the
admin page instead. The admin page reads the latest 200 lines from
`logs/latest.log`. On Linux, process output is appended to
`web-admin-server.log` in the Minecraft server folder.

The admin page's console input is sent as a Minecraft RCON command, not executed
by Windows. Only trusted administrators should have access to the website admin
password: Minecraft RCON can perform privileged in-game actions.

### Windows console in an RDP session

When the website runs as a Windows service or in another logon session, Windows
will not display a console window on the RDP desktop. To launch Minecraft in
the logged-in user's desktop session, configure the local console agent:

1. Generate a separate random token and put the same value in
   `MC_CONSOLE_AGENT_TOKEN` in the website project's `.env` file:

   ```powershell
   .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
   ```

2. While logged into the target RDP account, start
   `start_minecraft_console_agent.bat`. It listens only on `127.0.0.1`; do not
   expose its port in the firewall.
3. For automatic startup, create a Task Scheduler task triggered at that
   user's logon. Run `start_minecraft_console_agent.bat` and select **Run only
   when user is logged on**. Do not run it as `SYSTEM` or with **Run whether
   user is logged on or not**.
4. Restart the website process after setting the token. Start Minecraft from
   the admin page; its console window will open in the agent's RDP session.

The website and agent share the project's `.env` configuration. Keep that file
readable only by the website service account and the RDP account. A disconnected
RDP session can be reconnected to; logging off ends the interactive session and
its desktop processes. The browser live-log panel remains available separately.

Example RCON settings for [server.properties](server.properties):

```properties
enable-rcon=true
rcon.port=25575
rcon.password=replace-with-the-same-value-used-in-MC_RCON_PASSWORD
server-port=25565
```

## Minecraft player statistics API

The Paper stats plugin sends batches to
`https://hub.cubeblade.de/api/minecraft/stats` with a bearer token. Create a
separate random token locally and set it as a User environment variable for the
account running `start_server.bat`:

```powershell
$statsToken = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
[Environment]::SetEnvironmentVariable("MC_STATS_API_TOKEN", $statsToken, "User")
```

Keep the generated token private and enter the same value in the plugin's
`plugins\MCWebIterface\config.yml` under `stats-sync.token`. Reopen the terminal
after setting the environment variable and restart the website. Rotate the
credential by generating a new token, updating both locations, and restarting
both processes. Do not reuse the admin or RCON password.

The endpoint accepts authenticated JSON `POST` requests with a `players` array
of at most 100 records. Each record contains `username`, `uuid`,
`playtime_seconds`, `kills`, `deaths`, `blocks_placed`, `blocks_broken`, and
timezone-aware ISO-8601 `last_seen`. Request bodies are limited to 64 KiB.
Player records are upserted by UUID; older snapshots are ignored so a delayed
retry cannot roll back newer statistics.
