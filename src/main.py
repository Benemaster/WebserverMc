import json
import os
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import threading
import time
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

import psutil
from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTANCE_PATH = PROJECT_ROOT / "instance"
MAP_DOWNLOAD_PATH = PROJECT_ROOT / "data"
load_dotenv(PROJECT_ROOT / ".env")
INSTANCE_PATH.mkdir(parents=True, exist_ok=True)
MC_CONTROL_LOCK = threading.Lock()
MC_SERVER_PROCESS = None
MAX_MINECRAFT_STATS_BODY_BYTES = 64 * 1024
MAX_MINECRAFT_STATS_BATCH_SIZE = 100
MAX_MINECRAFT_LOG_TAIL_BYTES = 128 * 1024
MAX_MINECRAFT_LOG_TAIL_LINES = 200

app = Flask(
    __name__,
    template_folder=str(PROJECT_ROOT / "templates"),
    static_folder=str(PROJECT_ROOT / "static"),
    instance_path=str(INSTANCE_PATH),
)
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///database.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY")
app.config["ADMIN_PASSWORD_HASH"] = os.environ.get("ADMIN_PASSWORD_HASH")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = 1800
db = SQLAlchemy(app)


@app.context_processor
def inject_current_year():
    return {"current_year": datetime.now().year}


class ServerStats(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ram_usage = db.Column(db.Float, nullable=False)
    cpu_usage = db.Column(db.Float, nullable=False)
    disk_usage = db.Column(db.Float, nullable=False)
    server_uptime = db.Column(db.Float, nullable=False)


class ServerAdvancements(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    advancement_name = db.Column(db.String(255), nullable=False)
    advancement_description = db.Column(db.String(255), nullable=False)


class Player(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(16), unique=True, nullable=False)
    uuid = db.Column(db.String(36), unique=True)
    playtime_seconds = db.Column(db.Integer, nullable=False, default=0)
    kills = db.Column(db.Integer, nullable=False, default=0)
    deaths = db.Column(db.Integer, nullable=False, default=0)
    blocks_placed = db.Column(db.Integer, nullable=False, default=0)
    blocks_broken = db.Column(db.Integer, nullable=False, default=0)
    last_seen = db.Column(db.DateTime)


def get_host_metrics():
    return {
        "cpu_usage": psutil.cpu_percent(),
        "ram_usage": psutil.virtual_memory().percent,
        "disk_usage": psutil.disk_usage(os.path.abspath(os.sep)).percent,
        "host_uptime": max(0, int(datetime.now().timestamp() - psutil.boot_time())),
    }


def admin_login_configured():
    return bool(app.config["SECRET_KEY"] and app.config["ADMIN_PASSWORD_HASH"])


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not admin_login_configured():
            return render_template("admin_login.html", setup_required=True), 503
        if not session.get("admin_authenticated"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)

    return wrapped_view


def csrf_token():
    token = session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf_token():
    expected = session.get("csrf_token", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, supplied):
        abort(400, description="Invalid or missing CSRF token.")


def minecraft_rcon_settings():
    host = os.environ.get("MC_RCON_HOST", "127.0.0.1").strip()
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise RuntimeError("Minecraft RCON must use a loopback address.")

    try:
        port = int(os.environ.get("MC_RCON_PORT", "25575"))
    except ValueError as exc:
        raise RuntimeError("MC_RCON_PORT must be a valid TCP port.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("MC_RCON_PORT must be between 1 and 65535.")

    password = os.environ.get("MC_RCON_PASSWORD", "")
    if not password:
        raise RuntimeError("Minecraft RCON is not configured.")
    return host, port, password


def minecraft_game_port():
    try:
        port = int(os.environ.get("MC_SERVER_PORT", "25565"))
    except ValueError as exc:
        raise RuntimeError("MC_SERVER_PORT must be a valid TCP port.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("MC_SERVER_PORT must be between 1 and 65535.")
    return port


def read_rcon_packet(connection):
    header = read_exactly(connection, 4)
    (packet_length,) = struct.unpack("<i", header)
    if packet_length < 10 or packet_length > 4096:
        raise RuntimeError("Minecraft RCON returned an invalid packet.")
    packet = read_exactly(connection, packet_length)
    request_id, packet_type = struct.unpack("<ii", packet[:8])
    if packet[-2:] != b"\x00\x00":
        raise RuntimeError("Minecraft RCON returned an invalid packet terminator.")
    return request_id, packet_type, packet[8:-2].decode("utf-8", errors="replace")


def read_exactly(connection, length):
    chunks = bytearray()
    while len(chunks) < length:
        chunk = connection.recv(length - len(chunks))
        if not chunk:
            raise RuntimeError("Minecraft RCON closed the connection.")
        chunks.extend(chunk)
    return bytes(chunks)


def rcon_request(connection, request_id, packet_type, payload):
    encoded_payload = payload.encode("utf-8")
    packet_body = struct.pack("<ii", request_id, packet_type) + encoded_payload + b"\x00\x00"
    packet = struct.pack("<i", len(packet_body)) + packet_body
    connection.sendall(packet)


def minecraft_rcon_command(command):
    host, port, password = minecraft_rcon_settings()
    try:
        with socket.create_connection((host, port), timeout=3) as connection:
            connection.settimeout(3)
            rcon_request(connection, 1, 3, password)
            auth_id, _, _ = read_rcon_packet(connection)
            if auth_id == -1:
                raise RuntimeError("Minecraft RCON rejected the configured password.")
            if auth_id != 1:
                raise RuntimeError("Minecraft RCON authentication failed.")

            rcon_request(connection, 2, 2, command)
            response_id, _, response = read_rcon_packet(connection)
            if response_id != 2:
                raise RuntimeError("Minecraft RCON returned an unexpected response.")
            return response
    except (OSError, TimeoutError) as exc:
        raise RuntimeError("Could not connect to Minecraft RCON.") from exc


def minecraft_server_jar():
    server_dir_value = os.environ.get("MC_SERVER_DIR", "").strip()
    jar_value = os.environ.get("MC_SERVER_JAR", "").strip()
    if not server_dir_value or not jar_value:
        raise RuntimeError("Set MC_SERVER_DIR and MC_SERVER_JAR to enable start/restart.")

    server_dir = Path(server_dir_value).expanduser().resolve()
    jar_path = (server_dir / jar_value).resolve()
    if not server_dir.is_dir():
        raise RuntimeError("MC_SERVER_DIR does not point to an existing folder.")
    if jar_path.parent != server_dir or jar_path.suffix.lower() != ".jar":
        raise RuntimeError("MC_SERVER_JAR must be a .jar file directly inside MC_SERVER_DIR.")
    if not jar_path.is_file():
        raise RuntimeError("The configured Minecraft server JAR was not found.")
    return server_dir, jar_path


def start_minecraft_process():
    server_dir, jar_path = minecraft_server_jar()
    java_path = os.environ.get("MC_JAVA_PATH", "java").strip() or "java"
    if java_path not in ("java", "java.exe"):
        configured_java = Path(java_path).expanduser()
        if not configured_java.is_file():
            java_from_path = shutil.which("java")
            if java_from_path:
                java_path = java_from_path
    java_args_value = os.environ.get("MC_JAVA_ARGS", "").strip()
    java_args = shlex.split(java_args_value, posix=os.name != "nt") if java_args_value else []
    try:
        command = [java_path, *java_args, "-jar", str(jar_path), "nogui"]
        if os.name == "nt":
            return subprocess.Popen(
                command,
                cwd=str(server_dir),
                creationflags=subprocess.CREATE_NEW_CONSOLE,
                shell=False,
            )

        with (server_dir / "web-admin-server.log").open("ab") as server_log:
            process_options = {
                "cwd": str(server_dir),
                "stdin": subprocess.DEVNULL,
                "stdout": server_log,
                "stderr": subprocess.STDOUT,
                "shell": False,
            }
            if os.name == "nt":
                process_options["creationflags"] = getattr(
                    subprocess,
                    "CREATE_NEW_PROCESS_GROUP",
                    0,
                )
            else:
                process_options["start_new_session"] = True
            return subprocess.Popen(
                command,
                **process_options,
            )
    except OSError as exc:
        raise RuntimeError("Could not start Java. Check MC_JAVA_PATH and server permissions.") from exc


def minecraft_console_agent_port():
    try:
        port = int(os.environ.get("MC_CONSOLE_AGENT_PORT", "8765"))
    except ValueError as exc:
        raise RuntimeError("MC_CONSOLE_AGENT_PORT must be a valid TCP port.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("MC_CONSOLE_AGENT_PORT must be between 1 and 65535.")
    return port


def minecraft_console_agent_configured():
    if len(os.environ.get("MC_CONSOLE_AGENT_TOKEN", "").strip()) < 32:
        return False
    try:
        minecraft_console_agent_port()
    except RuntimeError:
        return False
    return True


def request_minecraft_console_agent_start():
    token = os.environ.get("MC_CONSOLE_AGENT_TOKEN", "").strip()
    if len(token) < 32:
        raise RuntimeError(
            "Set MC_CONSOLE_AGENT_TOKEN and start the agent in the logged-in RDP session."
        )
    port = minecraft_console_agent_port()
    agent_request = Request(
        f"http://127.0.0.1:{port}/start",
        data=b"",
        headers={"Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urlopen(agent_request, timeout=5) as response:
            try:
                result = json.loads(response.read(4096))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise RuntimeError(
                    "The Minecraft console agent returned invalid JSON."
                ) from exc
    except HTTPError as exc:
        try:
            error_response = json.loads(exc.read(4096))
        except (json.JSONDecodeError, UnicodeDecodeError):
            error_response = {}
        message = error_response.get("error")
        if not isinstance(message, str) or not message:
            message = "The interactive Minecraft console agent rejected the request."
        raise RuntimeError(message) from exc
    except (OSError, TimeoutError, URLError) as exc:
        raise RuntimeError(
            "Could not reach the Minecraft console agent in the logged-in RDP session."
        ) from exc
    if not isinstance(result, dict) or result.get("status") != "starting":
        raise RuntimeError("The Minecraft console agent returned an invalid response.")


def start_minecraft_process_for_admin():
    if os.name == "nt":
        request_minecraft_console_agent_start()
        return None
    return start_minecraft_process()


def read_minecraft_log_tail(log_path):
    try:
        with log_path.open("rb") as log_file:
            log_file.seek(0, os.SEEK_END)
            file_size = log_file.tell()
            start_offset = max(0, file_size - MAX_MINECRAFT_LOG_TAIL_BYTES)
            log_file.seek(start_offset)
            content = log_file.read(MAX_MINECRAFT_LOG_TAIL_BYTES)
    except FileNotFoundError:
        return None

    if start_offset:
        content = content.partition(b"\n")[2]
    return content.decode("utf-8", errors="replace").splitlines()[
        -MAX_MINECRAFT_LOG_TAIL_LINES:
    ]


def tcp_port_is_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def start_minecraft_server():
    global MC_SERVER_PROCESS
    with MC_CONTROL_LOCK:
        host, port, _ = minecraft_rcon_settings()
        game_port = minecraft_game_port()
        if MC_SERVER_PROCESS is not None and MC_SERVER_PROCESS.poll() is None:
            raise RuntimeError("The Minecraft server process is already running or starting.")
        if tcp_port_is_open("localhost", game_port):
            raise RuntimeError("The Minecraft server is already running.")
        if tcp_port_is_open(host, port):
            raise RuntimeError("The RCON port is already in use; refusing to start a second server.")
        MC_SERVER_PROCESS = start_minecraft_process_for_admin()
        app.logger.info("Minecraft server start requested by authenticated admin.")
        return "Der Minecraft-Server wurde gestartet."


def restart_minecraft_server():
    global MC_SERVER_PROCESS
    with MC_CONTROL_LOCK:
        host, port, _ = minecraft_rcon_settings()
        game_port = minecraft_game_port()
        minecraft_server_jar()
        rcon_is_online = tcp_port_is_open(host, port)
        game_is_online = tcp_port_is_open("localhost", game_port)
        server_is_online = rcon_is_online or game_is_online
        if server_is_online:
            if not rcon_is_online:
                raise RuntimeError(
                    "The Minecraft game port is open but RCON is unreachable; refusing to restart unsafely."
                )
            try:
                minecraft_rcon_command("stop")
            except RuntimeError:
                wait_for_stop = time.monotonic() + 10
                while time.monotonic() < wait_for_stop and (
                    tcp_port_is_open(host, port)
                    or tcp_port_is_open("localhost", game_port)
                ):
                    time.sleep(0.5)
                if tcp_port_is_open(host, port) or tcp_port_is_open(
                    "localhost", game_port
                ):
                    raise
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                process_exited = (
                    MC_SERVER_PROCESS is None or MC_SERVER_PROCESS.poll() is not None
                )
                if (
                    not tcp_port_is_open(host, port)
                    and not tcp_port_is_open("localhost", game_port)
                    and process_exited
                ):
                    break
                time.sleep(1)
            process_exited = (
                MC_SERVER_PROCESS is None or MC_SERVER_PROCESS.poll() is not None
            )
            if (
                tcp_port_is_open(host, port)
                or tcp_port_is_open("localhost", game_port)
                or not process_exited
            ):
                raise RuntimeError("Der Server hat sich nicht innerhalb von 60 Sekunden beendet.")
        elif MC_SERVER_PROCESS is not None and MC_SERVER_PROCESS.poll() is None:
            raise RuntimeError(
                "The tracked server process is still running but RCON is unreachable; refusing to start a second server."
            )
        MC_SERVER_PROCESS = start_minecraft_process_for_admin()
        app.logger.info("Minecraft server restart requested by authenticated admin.")
        return "Der Minecraft-Server wird neu gestartet."


def minecraft_control_status():
    try:
        host, port, _ = minecraft_rcon_settings()
    except RuntimeError as exc:
        try:
            game_is_online = tcp_port_is_open("localhost", minecraft_game_port())
        except RuntimeError:
            game_is_online = False
        return {
            "rcon_configured": False,
            "online": game_is_online,
            "error": str(exc),
            "start_configured": False,
            "console_agent_configured": os.name != "nt"
            or minecraft_console_agent_configured(),
        }

    online = False
    error = None
    try:
        game_port = minecraft_game_port()
    except RuntimeError as exc:
        return {
            "rcon_configured": True,
            "online": False,
            "error": str(exc),
            "start_configured": False,
            "console_agent_configured": os.name != "nt"
            or minecraft_console_agent_configured(),
        }
    game_is_online = tcp_port_is_open("localhost", game_port)
    if tcp_port_is_open(host, port):
        try:
            minecraft_rcon_command("list")
            online = True
        except RuntimeError:
            error = "RCON ist erreichbar, aber die Authentifizierung oder Antwort ist fehlgeschlagen."
    elif game_is_online:
        error = "Minecraft ist erreichbar, aber RCON antwortet nicht."
    online = online or game_is_online

    try:
        minecraft_server_jar()
        start_configured = True
    except RuntimeError:
        start_configured = False
    return {
        "rcon_configured": True,
        "online": online,
        "error": error,
        "start_configured": start_configured,
        "console_agent_configured": os.name != "nt"
        or minecraft_console_agent_configured(),
    }


@app.route("/")
def index():
    host = request.host.partition(":")[0].lower()
    if host == os.environ.get(
        "HUB_HOST", "hub.cubeblade.de"
    ).lower():
        return render_template(
            "hub.html",
            dashboard=build_hub_dashboard(),
            editions=get_server_editions(),
        )

    player_count, playtime_seconds, kills = db.session.query(
        func.count(Player.id),
        func.coalesce(func.sum(Player.playtime_seconds), 0),
        func.coalesce(func.sum(Player.kills), 0),
    ).one()
    dashboard = {
        "host_metrics": get_host_metrics(),
        "player_summary": {
            "count": player_count,
            "playtime_hours": playtime_seconds // 3600,
            "kills": kills,
        },
        "leaderboard": Player.query.order_by(
            Player.playtime_seconds.desc(), Player.username.asc()
        ).limit(5).all(),
    }
    return render_template(
        "index.html",
        dashboard=dashboard,
    )


def build_hub_dashboard():
    player_count, playtime_seconds, kills, deaths = db.session.query(
        func.count(Player.id),
        func.coalesce(func.sum(Player.playtime_seconds), 0),
        func.coalesce(func.sum(Player.kills), 0),
        func.coalesce(func.sum(Player.deaths), 0),
    ).one()
    return {
        "player_count": player_count,
        "playtime_hours": playtime_seconds // 3600,
        "kills": kills,
        "deaths": deaths,
        "leaderboard": Player.query.order_by(
            Player.playtime_seconds.desc(), Player.username.asc()
        ).limit(10).all(),
    }


@app.route("/hub/")
def hub():
    return render_template(
        "hub.html",
        dashboard=build_hub_dashboard(),
        editions=get_server_editions(),
    )


@app.route("/setup")
def setup():
    return render_template("setup.html")


def get_server_editions():
    with (PROJECT_ROOT / "data" / "server_editions.json").open(
        encoding="utf-8"
    ) as editions_file:
        editions = json.load(editions_file)

    for edition in editions:
        map_path = MAP_DOWNLOAD_PATH / edition["map_file"]
        edition["map_available"] = (
            map_path.parent.resolve() == MAP_DOWNLOAD_PATH.resolve()
            and map_path.suffix.lower() == ".zip"
            and map_path.is_file()
        )
    return editions


@app.route("/maps/<int:year>/download")
def download_map(year):
    edition = next(
        (item for item in get_server_editions() if item["year"] == year),
        None,
    )
    if edition is None or not edition["map_available"]:
        abort(404)
    return send_from_directory(
        MAP_DOWNLOAD_PATH,
        edition["map_file"],
        as_attachment=True,
    )


@app.route("/players")
def players():
    search = request.args.get("q", "").strip()[:32]
    sort = request.args.get("sort", "playtime")
    sort_columns = {
        "playtime": Player.playtime_seconds,
        "kills": Player.kills,
        "deaths": Player.deaths,
        "blocks": Player.blocks_broken,
    }
    if sort not in sort_columns:
        sort = "playtime"
    query = Player.query
    if search:
        query = query.filter(Player.username.ilike(f"%{search}%"))
    all_players = query.order_by(
        sort_columns[sort].desc(), Player.username.asc()
    ).all()
    return render_template(
        "hub_players.html", players=all_players, search=search, sort=sort
    )


@app.route("/players/<string:username>")
def player(username):
    player_data = Player.query.filter_by(username=username).first()
    if player_data is None:
        abort(404)
    rank = (
        Player.query.filter(
            Player.playtime_seconds > player_data.playtime_seconds
        ).count()
        + 1
    )
    return render_template("hub_player.html", player=player_data, rank=rank)


@app.route("/stats")
@admin_required
def stats():
    return render_template("stats.html", metrics=get_host_metrics())


@app.route("/admin")
@admin_required
def admin():
    return render_template(
        "admin.html",
        metrics=get_host_metrics(),
        minecraft=minecraft_control_status(),
        action_message=request.args.get("message"),
        action_error=request.args.get("error"),
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if not admin_login_configured():
        return render_template("admin_login.html", setup_required=True), 503
    if session.get("admin_authenticated"):
        return redirect(url_for("admin"))

    error = None
    if request.method == "POST":
        validate_csrf_token()
        password = request.form.get("password", "")
        password_hash = app.config["ADMIN_PASSWORD_HASH"]
        if len(password) <= 1024 and check_password_hash(password_hash, password):
            session.clear()
            session["admin_authenticated"] = True
            session.permanent = True
            csrf_token()
            return redirect(url_for("admin"))
        error = "Das Passwort ist nicht korrekt."

    return render_template(
        "admin_login.html",
        setup_required=False,
        csrf_token=csrf_token(),
        error=error,
    )


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    validate_csrf_token()
    session.clear()
    return redirect(url_for("admin_login"))


@app.route("/admin/console", methods=["POST"])
@admin_required
def admin_console():
    validate_csrf_token()
    command = request.form.get("command", "").strip()
    if (
        not command
        or len(command) > 512
        or any(ord(character) < 32 or ord(character) == 127 for character in command)
    ):
        abort(400, description="Enter a single console command of at most 512 characters.")
    try:
        output = minecraft_rcon_command(command)
        app.logger.info("Minecraft console command sent by authenticated admin.")
        return render_template(
            "admin.html",
            metrics=get_host_metrics(),
            minecraft=minecraft_control_status(),
            console_command=command,
            console_output=output or "(Keine Rückmeldung vom Server.)",
        )
    except RuntimeError as exc:
        return redirect(url_for("admin", error=str(exc)))


@app.route("/admin/server/<string:action>", methods=["POST"])
@admin_required
def admin_server_action(action):
    validate_csrf_token()
    actions = {
        "start": start_minecraft_server,
        "restart": restart_minecraft_server,
    }
    handler = actions.get(action)
    if handler is None:
        abort(404)
    try:
        message = handler()
        return redirect(url_for("admin", message=message))
    except RuntimeError as exc:
        return redirect(url_for("admin", error=str(exc)))


@app.route("/api/admin/minecraft/logs")
@admin_required
def api_minecraft_logs():
    try:
        server_dir, _ = minecraft_server_jar()
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503

    lines = read_minecraft_log_tail(server_dir / "logs" / "latest.log")
    if lines is None:
        return jsonify({"available": False, "lines": []})
    return jsonify({"available": True, "lines": lines})


@app.route("/api/stats")
@admin_required
def api_stats():
    return jsonify(get_host_metrics())


@app.route("/api/minecraft/stats", methods=["POST"])
def ingest_minecraft_stats():
    expected_token = os.environ.get("MC_STATS_API_TOKEN", "").strip()
    if len(expected_token) < 32:
        app.logger.error("Minecraft stats API token is not configured.")
        return jsonify({"error": "Minecraft stats ingestion is not configured."}), 503

    authorization = request.headers.get("Authorization", "")
    supplied_token = authorization.removeprefix("Bearer ")
    if not authorization.startswith("Bearer ") or not secrets.compare_digest(
        expected_token, supplied_token
    ):
        return (
            jsonify({"error": "A valid bearer token is required."}),
            401,
            {"WWW-Authenticate": "Bearer"},
        )

    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json."}), 415
    if (
        request.content_length is not None
        and request.content_length > MAX_MINECRAFT_STATS_BODY_BYTES
    ):
        return jsonify({"error": "Request body is too large."}), 413
    body = request.stream.read(MAX_MINECRAFT_STATS_BODY_BYTES + 1)
    if len(body) > MAX_MINECRAFT_STATS_BODY_BYTES:
        return jsonify({"error": "Request body is too large."}), 413
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return jsonify({"error": "Request body must be valid JSON."}), 400

    if not isinstance(payload, dict) or set(payload) != {"players"}:
        return jsonify({"error": "Payload must contain only a players array."}), 400
    incoming_players = payload["players"]
    if (
        not isinstance(incoming_players, list)
        or not 1 <= len(incoming_players) <= MAX_MINECRAFT_STATS_BATCH_SIZE
    ):
        return jsonify(
            {
                "error": (
                    "Players must contain between 1 and "
                    f"{MAX_MINECRAFT_STATS_BATCH_SIZE} records."
                )
            }
        ), 400

    required_fields = {
        "username",
        "uuid",
        "playtime_seconds",
        "kills",
        "deaths",
        "blocks_placed",
        "blocks_broken",
        "last_seen",
    }
    normalized_players = []
    seen_uuids = set()
    seen_usernames = set()
    for player_data in incoming_players:
        if not isinstance(player_data, dict) or set(player_data) != required_fields:
            return jsonify({"error": "Player record fields are invalid."}), 400

        username = player_data["username"]
        uuid_value = player_data["uuid"]
        last_seen_value = player_data["last_seen"]
        if (
            not isinstance(username, str)
            or not 1 <= len(username) <= 16
            or any(ord(character) < 32 or ord(character) == 127 for character in username)
            or not isinstance(uuid_value, str)
            or not isinstance(last_seen_value, str)
        ):
            return jsonify({"error": "Player identity or timestamp is invalid."}), 400

        try:
            player_uuid = str(UUID(uuid_value))
            parsed_last_seen = datetime.fromisoformat(
                last_seen_value.replace("Z", "+00:00")
            )
        except ValueError:
            return jsonify({"error": "Player UUID or timestamp is invalid."}), 400
        if parsed_last_seen.utcoffset() is None:
            return jsonify({"error": "last_seen must include a timezone."}), 400
        parsed_last_seen = parsed_last_seen.astimezone(timezone.utc).replace(
            tzinfo=None
        )

        counters = {}
        for field in (
            "playtime_seconds",
            "kills",
            "deaths",
            "blocks_placed",
            "blocks_broken",
        ):
            value = player_data[field]
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= 2**63 - 1
            ):
                return jsonify({"error": f"{field} must be a non-negative integer."}), 400
            counters[field] = value

        normalized_username = username.casefold()
        if player_uuid in seen_uuids or normalized_username in seen_usernames:
            return jsonify({"error": "Batch contains duplicate players."}), 400
        seen_uuids.add(player_uuid)
        seen_usernames.add(normalized_username)
        normalized_players.append(
            {
                "uuid": player_uuid,
                "username": username,
                "last_seen": parsed_last_seen,
                **counters,
            }
        )

    updates = []
    for player_data in normalized_players:
        existing_by_uuid = Player.query.filter_by(uuid=player_data["uuid"]).first()
        existing_by_username = Player.query.filter(
            func.lower(Player.username) == player_data["username"].lower()
        ).first()
        if (
            existing_by_username is not None
            and existing_by_username.uuid not in (None, player_data["uuid"])
        ):
            return jsonify({"error": "Username belongs to another player."}), 409
        player = existing_by_uuid or existing_by_username
        if player is not None and player.last_seen is not None:
            if player_data["last_seen"] < player.last_seen:
                continue
        updates.append((player, player_data))

    updated_count = 0
    for player, player_data in updates:
        if player is None:
            player = Player()
            db.session.add(player)
        for field, value in player_data.items():
            setattr(player, field, value)
        updated_count += 1

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "A player identity conflicts with existing data."}), 409

    return jsonify({"received": len(normalized_players), "updated": updated_count})


@app.route("/advancements")
def advancements():
    all_advancements = ServerAdvancements.query.order_by(
        ServerAdvancements.advancement_name
    ).all()
    return render_template(
        "advancements.html", server_advancements=all_advancements
    )


@app.route("/advancements/<int:id>")
def advancement(id):
    advancement_data = ServerAdvancements.query.get(id)
    if advancement_data is None:
        abort(404)
    return render_template("advancement.html", advancement=advancement_data)


@app.route("/refresh", methods=["POST"])
@admin_required
def refresh():
    validate_csrf_token()
    metrics = get_host_metrics()
    server_stats = ServerStats.query.first()
    if server_stats is None:
        server_stats = ServerStats(**metrics_to_stats(metrics))
        db.session.add(server_stats)
    else:
        for field, value in metrics_to_stats(metrics).items():
            setattr(server_stats, field, value)
    db.session.commit()
    return redirect(url_for("stats"))


def metrics_to_stats(metrics):
    return {
        "ram_usage": metrics["ram_usage"],
        "cpu_usage": metrics["cpu_usage"],
        "disk_usage": metrics["disk_usage"],
        "server_uptime": metrics["host_uptime"],
    }


with app.app_context():
    db.create_all()
