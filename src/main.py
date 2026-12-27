import json
import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError


PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTANCE_PATH = PROJECT_ROOT / "instance"
MAP_DOWNLOAD_PATH = PROJECT_ROOT / "data"
load_dotenv(PROJECT_ROOT / ".env")
INSTANCE_PATH.mkdir(parents=True, exist_ok=True)
PLAYER_AVATAR_PATH = INSTANCE_PATH / "player-avatars"
MAX_MINECRAFT_STATS_BODY_BYTES = 64 * 1024
MAX_MINECRAFT_STATS_BATCH_SIZE = 100
MAX_PLAYER_AVATAR_BYTES = 256 * 1024
PLAYER_AVATAR_URLS = (
    "https://crafatar.com/avatars/{uuid}?size=64&overlay=true",
    "https://mc-heads.net/avatar/{uuid}/64",
)
PLAYER_AVATAR_RETRY_SECONDS = 60
_avatar_failures = {}
_avatar_failures_lock = Lock()
_avatar_fetch_locks = tuple(Lock() for _ in range(64))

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
db = SQLAlchemy(app)


@app.context_processor
def inject_current_year():
    return {"current_year": datetime.now().year}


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

    return render_template("index.html")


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
        "blocks_placed": Player.blocks_placed,
        "blocks_broken": Player.blocks_broken,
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


def fetch_player_avatar(player_uuid):
    parsed_uuid = UUID(player_uuid)
    normalized_uuid = str(parsed_uuid)
    avatar_path = PLAYER_AVATAR_PATH / f"{normalized_uuid}.png"
    if avatar_path.is_file():
        return avatar_path

    with _avatar_fetch_locks[parsed_uuid.int % len(_avatar_fetch_locks)]:
        if avatar_path.is_file():
            return avatar_path
        now = monotonic()
        with _avatar_failures_lock:
            if _avatar_failures.get(normalized_uuid, 0) > now:
                return None

        for avatar_url in PLAYER_AVATAR_URLS:
            avatar_request = Request(
                avatar_url.format(uuid=parsed_uuid.hex),
                headers={"User-Agent": "CubeBlade-Website/1.0"},
            )
            try:
                with urlopen(avatar_request, timeout=5) as response:
                    content_type = response.headers.get_content_type()
                    avatar_data = response.read(MAX_PLAYER_AVATAR_BYTES + 1)
            except (OSError, URLError, TimeoutError) as error:
                app.logger.warning(
                    "Could not fetch Minecraft avatar %s from %s: %s",
                    normalized_uuid, avatar_request.host, error,
                )
                continue

            if (
                content_type != "image/png"
                or len(avatar_data) > MAX_PLAYER_AVATAR_BYTES
                or not avatar_data.startswith(b"\x89PNG\r\n\x1a\n")
            ):
                app.logger.warning(
                    "Minecraft avatar %s from %s returned invalid image data.",
                    normalized_uuid, avatar_request.host,
                )
                continue
            break
        else:
            now = monotonic()
            with _avatar_failures_lock:
                expired = [key for key, expiry in _avatar_failures.items() if expiry <= now]
                for key in expired:
                    del _avatar_failures[key]
                if len(_avatar_failures) >= 1024:
                    del _avatar_failures[next(iter(_avatar_failures))]
                _avatar_failures[normalized_uuid] = now + PLAYER_AVATAR_RETRY_SECONDS
            return None

        PLAYER_AVATAR_PATH.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=PLAYER_AVATAR_PATH, prefix=f".{normalized_uuid}-", delete=False
            ) as temporary_file:
                temporary_file.write(avatar_data)
                temporary_path = Path(temporary_file.name)
            temporary_path.replace(avatar_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        with _avatar_failures_lock:
            _avatar_failures.pop(normalized_uuid, None)
        return avatar_path


@app.route("/player-avatars/<string:player_uuid>.png")
def player_avatar(player_uuid):
    try:
        avatar_path = fetch_player_avatar(player_uuid)
    except ValueError:
        abort(404)
    if avatar_path is None:
        return "", 503, {
            "Retry-After": str(PLAYER_AVATAR_RETRY_SECONDS),
            "Cache-Control": "no-store",
        }
    response = send_from_directory(
        PLAYER_AVATAR_PATH,
        avatar_path.name,
        mimetype="image/png",
        max_age=7 * 24 * 60 * 60,
    )
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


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
        except (ValueError, OverflowError):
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

with app.app_context():
    db.create_all()
