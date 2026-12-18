import os
import re
import socket
import socketserver
import struct
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from src import main


class RconStubHandler(socketserver.BaseRequestHandler):
    def handle(self):
        auth_id, auth_type, password = self.read_packet()
        self.server.packets.append((auth_id, auth_type, password))
        self.send_packet(auth_id, 2, "")

        command_id, command_type, command = self.read_packet()
        self.server.packets.append((command_id, command_type, command))
        self.send_packet(command_id, 0, "There are 0 of a max of 20 players online.")

    def read_packet(self):
        length = struct.unpack("<i", self.read_exactly(4))[0]
        packet = self.read_exactly(length)
        return (
            *struct.unpack("<ii", packet[:8]),
            packet[8:-2].decode("utf-8"),
        )

    def read_exactly(self, length):
        data = bytearray()
        while len(data) < length:
            data.extend(self.request.recv(length - len(data)))
        return bytes(data)

    def send_packet(self, request_id, packet_type, body):
        packet_body = struct.pack("<ii", request_id, packet_type)
        packet_body += body.encode("utf-8") + b"\x00\x00"
        self.request.sendall(struct.pack("<i", len(packet_body)) + packet_body)


class RconStubServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), RconStubHandler)
        self.packets = []


class AdminControlTests(unittest.TestCase):
    def setUp(self):
        self.original_secret = main.app.config.get("SECRET_KEY")
        self.original_hash = main.app.config.get("ADMIN_PASSWORD_HASH")
        main.app.config.update(
            TESTING=True,
            SECRET_KEY="test-secret-key-for-admin-tests",
            ADMIN_PASSWORD_HASH=generate_password_hash("test-admin-password"),
        )
        self.client = main.app.test_client()

    def tearDown(self):
        main.app.config.update(
            SECRET_KEY=self.original_secret,
            ADMIN_PASSWORD_HASH=self.original_hash,
            TESTING=False,
        )

    def login(self):
        response = self.client.get("https://hub.cubeblade.de/admin/login")
        token = re.search(
            rb'name="csrf_token".*?value="([^"]+)"', response.data, re.S
        ).group(1).decode()
        return self.client.post(
            "https://hub.cubeblade.de/admin/login",
            data={"csrf_token": token, "password": "test-admin-password"},
        )

    def test_control_endpoints_require_admin_login(self):
        requests = (
            ("GET", "/admin"),
            ("GET", "/api/admin/minecraft/logs"),
            ("POST", "/admin/console"),
            ("POST", "/admin/server/restart"),
        )
        for method, path in requests:
            response = self.client.open(
                "https://hub.cubeblade.de" + path, method=method
            )
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login", response.headers["Location"])

    def test_www_serves_memorial_and_hub_keeps_hub_content(self):
        memorial = self.client.get("https://www.cubeblade.de/")
        hub = self.client.get("https://hub.cubeblade.de/")
        self.assertEqual(memorial.status_code, 200)
        self.assertIn(b"CubeBlade", memorial.data)
        self.assertEqual(hub.status_code, 200)
        self.assertIn(b"Spieler", hub.data)

    def test_chess_routes_are_removed(self):
        for path in (
            "/chess",
            "/api/chess/status",
            "/api/chess/legal",
            "/api/chess/move",
            "/api/chess/engine-move",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404)

    def test_map_in_data_folder_is_available_for_download(self):
        with tempfile.TemporaryDirectory() as map_directory:
            map_path = Path(map_directory) / "minecraft-server-2024.zip"
            map_path.write_bytes(b"map archive")
            with patch.object(main, "MAP_DOWNLOAD_PATH", Path(map_directory)):
                response = self.client.get("/maps/2024/download")
                try:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data, b"map archive")
                    self.assertIn(
                        "attachment", response.headers["Content-Disposition"]
                    )
                finally:
                    response.close()

    def test_previous_year_participants_start_collapsed(self):
        editions = [
            {
                "year": 2024,
                "edition": "Runde 03",
                "map_status": "upload",
                "map_available": False,
                "participants": ["Alex", "Mira"],
            }
        ]
        with patch.object(main, "get_server_editions", return_value=editions):
            response = self.client.get("https://hub.cubeblade.de/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'<details class="participants">', response.data)
        self.assertIn(b"<summary>SPIELER ANZEIGEN (2)</summary>", response.data)

    def test_rcon_authenticates_and_sends_a_single_command(self):
        server = RconStubServer()
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with patch.dict(
                os.environ,
                {
                    "MC_RCON_HOST": "127.0.0.1",
                    "MC_RCON_PORT": str(server.server_address[1]),
                    "MC_RCON_PASSWORD": "test-rcon-password",
                },
            ):
                response = main.minecraft_rcon_command("list")
            self.assertIn("0 of a max of 20", response)
            self.assertEqual(
                server.packets,
                [
                    (1, 3, "test-rcon-password"),
                    (2, 2, "list"),
                ],
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_console_rejects_multiline_commands(self):
        self.login()
        response = self.client.get("https://hub.cubeblade.de/admin")
        token = re.search(
            rb'name="csrf_token".*?value="([^"]+)"', response.data, re.S
        ).group(1).decode()
        response = self.client.post(
            "https://hub.cubeblade.de/admin/console",
            data={"csrf_token": token, "command": "say hello\nop guest"},
        )
        self.assertEqual(response.status_code, 400)

    def test_authenticated_console_displays_rcon_response(self):
        server = RconStubServer()
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            self.login()
            with self.client.session_transaction(
                base_url="https://hub.cubeblade.de"
            ) as admin_session:
                token = admin_session["csrf_token"]
            with patch.dict(
                os.environ,
                {
                    "MC_RCON_HOST": "127.0.0.1",
                    "MC_RCON_PORT": str(server.server_address[1]),
                    "MC_RCON_PASSWORD": "test-rcon-password",
                },
            ), patch(
                "src.main.minecraft_control_status",
                return_value={
                    "rcon_configured": True,
                    "online": True,
                    "error": None,
                    "start_configured": True,
                },
            ):
                response = self.client.post(
                    "https://hub.cubeblade.de/admin/console",
                    data={"csrf_token": token, "command": "list"},
                )
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"There are 0 of a max of 20 players online.", response.data)
            self.assertEqual(server.packets[-1], (2, 2, "list"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_start_uses_only_configured_server_jar_without_a_shell(self):
        with tempfile.TemporaryDirectory() as server_dir:
            jar_path = os.path.join(server_dir, "server.jar")
            with open(jar_path, "wb") as jar_file:
                jar_file.write(b"test")
            process = object()
            with patch.dict(
                os.environ,
                {
                    "MC_SERVER_DIR": server_dir,
                    "MC_SERVER_JAR": "server.jar",
                    "MC_JAVA_ARGS": "-Xms12G -Xmx12G -XX:+UseG1GC",
                },
            ):
                with patch("src.main.subprocess.Popen", return_value=process) as popen:
                    self.assertIs(main.start_minecraft_process(), process)
            args, kwargs = popen.call_args
            self.assertEqual(
                args[0][1:],
                [
                    "-Xms12G",
                    "-Xmx12G",
                    "-XX:+UseG1GC",
                    "-jar",
                    jar_path,
                    "nogui",
                ],
            )
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["cwd"], server_dir)

    def test_windows_start_opens_a_visible_console_without_redirecting_stdio(self):
        with tempfile.TemporaryDirectory() as server_dir:
            server_dir_path = Path(server_dir)
            jar_path = server_dir_path / "server.jar"
            process = object()
            with patch.dict(
                os.environ,
                {
                    "MC_SERVER_DIR": server_dir,
                    "MC_SERVER_JAR": "server.jar",
                    "MC_JAVA_PATH": "java",
                },
            ), patch(
                "src.main.minecraft_server_jar",
                return_value=(server_dir_path, jar_path),
            ), patch(
                "src.main.subprocess.CREATE_NEW_CONSOLE",
                16,
                create=True,
            ), patch.object(
                main.os,
                "name",
                "nt",
            ), patch(
                "src.main.subprocess.Popen",
                return_value=process,
            ) as popen:
                self.assertIs(main.start_minecraft_process(), process)

            self.assertEqual(popen.call_args.kwargs["creationflags"], 16)
            self.assertEqual(popen.call_args.kwargs["cwd"], server_dir)
            self.assertNotIn("stdin", popen.call_args.kwargs)
            self.assertNotIn("stdout", popen.call_args.kwargs)
            self.assertNotIn("stderr", popen.call_args.kwargs)

    def test_windows_web_start_requests_console_agent(self):
        token = "test-console-agent-token-with-at-least-32-chars"
        with patch.dict(
            os.environ,
            {
                "MC_CONSOLE_AGENT_TOKEN": token,
                "MC_CONSOLE_AGENT_PORT": "8765",
            },
        ), patch.object(
            main.os,
            "name",
            "nt",
        ), patch(
            "src.main.urlopen",
            return_value=BytesIO(b'{"status":"starting"}'),
        ) as urlopen:
            self.assertIsNone(main.start_minecraft_process_for_admin())

        agent_request = urlopen.call_args.args[0]
        self.assertEqual(agent_request.full_url, "http://127.0.0.1:8765/start")
        self.assertEqual(agent_request.get_header("Authorization"), f"Bearer {token}")

    def test_windows_web_start_requires_console_agent_configuration(self):
        with patch.dict(
            os.environ,
            {"MC_CONSOLE_AGENT_TOKEN": ""},
        ), patch.object(
            main.os,
            "name",
            "nt",
        ), patch("src.main.start_minecraft_process") as start_process:
            with self.assertRaisesRegex(RuntimeError, "MC_CONSOLE_AGENT_TOKEN"):
                main.start_minecraft_process_for_admin()
        start_process.assert_not_called()

    def test_authenticated_minecraft_logs_endpoint_returns_only_latest_lines(self):
        self.login()
        with tempfile.TemporaryDirectory() as server_dir:
            server_dir_path = Path(server_dir)
            (server_dir_path / "server.jar").write_bytes(b"test")
            log_dir = server_dir_path / "logs"
            log_dir.mkdir()
            lines = [f"line {index}" for index in range(205)]
            (log_dir / "latest.log").write_text("\n".join(lines), encoding="utf-8")

            with patch.dict(
                os.environ,
                {
                    "MC_SERVER_DIR": server_dir,
                    "MC_SERVER_JAR": "server.jar",
                },
            ):
                response = self.client.get(
                    "https://hub.cubeblade.de/api/admin/minecraft/logs"
                )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["available"])
        self.assertEqual(response.json["lines"], lines[-main.MAX_MINECRAFT_LOG_TAIL_LINES:])

    def test_stale_linux_java_path_falls_back_to_java_on_path(self):
        with tempfile.TemporaryDirectory() as server_dir:
            jar_path = os.path.join(server_dir, "server.jar")
            with open(jar_path, "wb") as jar_file:
                jar_file.write(b"test")
            process = object()
            server_dir_path = Path(server_dir)
            jar_path_obj = Path(jar_path)
            with patch.dict(
                os.environ,
                {
                    "MC_SERVER_DIR": server_dir,
                    "MC_SERVER_JAR": "server.jar",
                    "MC_JAVA_PATH": "/usr/bin/java",
                },
            ), patch(
                "src.main.minecraft_server_jar",
                return_value=(server_dir_path, jar_path_obj),
            ), patch(
                "src.main.shutil.which",
                return_value=r"C:\Program Files\Java\bin\java.exe",
            ), patch(
                "src.main.subprocess.Popen",
                return_value=process,
            ) as popen:
                self.assertIs(main.start_minecraft_process(), process)
            self.assertEqual(popen.call_args.args[0][0], r"C:\Program Files\Java\bin\java.exe")

    def test_linux_start_creates_a_new_process_session(self):
        with tempfile.TemporaryDirectory() as server_dir:
            jar_path = os.path.join(server_dir, "server.jar")
            with open(jar_path, "wb") as jar_file:
                jar_file.write(b"test")
            process = object()
            server_dir_path = Path(server_dir)
            jar_path_obj = Path(jar_path)
            with patch.dict(
                os.environ,
                {
                    "MC_SERVER_DIR": server_dir,
                    "MC_SERVER_JAR": "server.jar",
                    "MC_JAVA_ARGS": "-Xms1G -Xmx2G",
                },
            ), patch(
                "src.main.minecraft_server_jar",
                return_value=(server_dir_path, jar_path_obj),
            ), patch.object(main.os, "name", "posix"):
                with patch("src.main.subprocess.Popen", return_value=process) as popen:
                    self.assertIs(main.start_minecraft_process(), process)
            args, kwargs = popen.call_args
            self.assertEqual(args[0][1:3], ["-Xms1G", "-Xmx2G"])
            self.assertTrue(kwargs["start_new_session"])
            self.assertNotIn("creationflags", kwargs)

    def test_restart_does_not_stop_server_when_jar_configuration_is_invalid(self):
        with patch.dict(
            os.environ,
            {"MC_RCON_HOST": "127.0.0.1", "MC_RCON_PORT": "25575", "MC_RCON_PASSWORD": "secret"},
        ):
            with patch(
                "src.main.minecraft_server_jar",
                side_effect=RuntimeError("invalid server JAR"),
            ):
                with patch("src.main.minecraft_rcon_command") as rcon_command:
                    with self.assertRaises(RuntimeError):
                        main.restart_minecraft_server()
                    rcon_command.assert_not_called()

    def test_start_refuses_when_the_game_port_is_already_open(self):
        with patch.dict(
            os.environ,
            {
                "MC_RCON_HOST": "127.0.0.1",
                "MC_RCON_PORT": "25575",
                "MC_RCON_PASSWORD": "secret",
                "MC_SERVER_PORT": "25565",
            },
        ):
            with patch("src.main.MC_SERVER_PROCESS", None):
                with patch("src.main.tcp_port_is_open", return_value=True):
                    with patch("src.main.start_minecraft_process") as start_process:
                        with self.assertRaisesRegex(RuntimeError, "already running"):
                            main.start_minecraft_server()
                        start_process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
