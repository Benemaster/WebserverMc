import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from src import minecraft_console_agent as agent


class MinecraftConsoleAgentTests(unittest.TestCase):
    token = "test-console-agent-token-with-at-least-32-chars"

    def setUp(self):
        self.original_process = agent.AGENT_PROCESS
        agent.AGENT_PROCESS = None
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            agent.MinecraftConsoleAgentHandler,
        )
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/start"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        agent.AGENT_PROCESS = self.original_process

    def post_start(self, token):
        request = Request(
            self.url,
            data=b"",
            headers={"Authorization": f"Bearer {token}"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=2) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read())

    def test_authorized_start_opens_console_once(self):
        process = object()
        with patch.dict(
            os.environ,
            {
                "MC_CONSOLE_AGENT_TOKEN": self.token,
                "MC_SERVER_PORT": "25565",
            },
        ), patch(
            "src.minecraft_console_agent.minecraft_game_port",
            return_value=25565,
        ), patch(
            "src.minecraft_console_agent.tcp_port_is_open",
            return_value=False,
        ), patch(
            "src.minecraft_console_agent.start_minecraft_process",
            return_value=process,
        ) as start_process:
            status, payload = self.post_start(self.token)

        self.assertEqual(status, 202)
        self.assertEqual(payload, {"status": "starting"})
        start_process.assert_called_once_with()
        self.assertIs(agent.AGENT_PROCESS, process)

    def test_unauthorized_request_does_not_start_process(self):
        with patch.dict(os.environ, {"MC_CONSOLE_AGENT_TOKEN": self.token}), patch(
            "src.minecraft_console_agent.start_minecraft_process"
        ) as start_process:
            status, payload = self.post_start("wrong-token")

        self.assertEqual(status, 401)
        self.assertEqual(payload, {"error": "A valid bearer token is required."})
        start_process.assert_not_called()

    def test_start_rejects_an_already_open_game_port(self):
        with patch.dict(os.environ, {"MC_CONSOLE_AGENT_TOKEN": self.token}), patch(
            "src.minecraft_console_agent.minecraft_game_port",
            return_value=25565,
        ), patch(
            "src.minecraft_console_agent.tcp_port_is_open",
            return_value=True,
        ), patch(
            "src.minecraft_console_agent.start_minecraft_process"
        ) as start_process:
            status, payload = self.post_start(self.token)

        self.assertEqual(status, 409)
        self.assertEqual(payload, {"error": "The Minecraft server is already running."})
        start_process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
