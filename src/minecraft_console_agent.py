import hmac
import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.main import (
    minecraft_console_agent_port,
    minecraft_game_port,
    start_minecraft_process,
    tcp_port_is_open,
)


AGENT_PROCESS = None
AGENT_PROCESS_LOCK = threading.Lock()


class MinecraftConsoleAgentHandler(BaseHTTPRequestHandler):
    server_version = "MinecraftConsoleAgent"
    sys_version = ""

    def send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/start":
            self.send_json(404, {"error": "Not found."})
            return

        expected_token = os.environ.get("MC_CONSOLE_AGENT_TOKEN", "").strip()
        authorization = self.headers.get("Authorization", "")
        supplied_token = authorization.removeprefix("Bearer ")
        if len(expected_token) < 32 or not authorization.startswith("Bearer ") or not hmac.compare_digest(
            expected_token, supplied_token
        ):
            self.send_json(401, {"error": "A valid bearer token is required."})
            return

        if self.headers.get("Transfer-Encoding") or self.headers.get(
            "Content-Length", "0"
        ) not in ("", "0"):
            self.send_json(400, {"error": "A request body is not accepted."})
            return

        global AGENT_PROCESS
        with AGENT_PROCESS_LOCK:
            if AGENT_PROCESS is not None and AGENT_PROCESS.poll() is None:
                self.send_json(409, {"error": "The Minecraft process is already running."})
                return

            try:
                if tcp_port_is_open("localhost", minecraft_game_port()):
                    self.send_json(409, {"error": "The Minecraft server is already running."})
                    return
                AGENT_PROCESS = start_minecraft_process()
            except RuntimeError as exc:
                self.send_json(503, {"error": str(exc)})
                return

        self.send_json(202, {"status": "starting"})

    def log_message(self, format_string, *args):
        logging.info("Console agent request: %s", format_string % args)


def main():
    if os.name != "nt":
        raise RuntimeError("The Minecraft console agent only runs on Windows.")

    token = os.environ.get("MC_CONSOLE_AGENT_TOKEN", "").strip()
    if len(token) < 32:
        raise RuntimeError("MC_CONSOLE_AGENT_TOKEN must contain at least 32 characters.")

    port = minecraft_console_agent_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), MinecraftConsoleAgentHandler)
    server.daemon_threads = True
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.info("Minecraft console agent listening on 127.0.0.1:%s", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logging.info("Minecraft console agent stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
