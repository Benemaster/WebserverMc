import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import main


class PublicSiteTests(unittest.TestCase):
    def setUp(self):
        self.original_testing = main.app.config["TESTING"]
        main.app.config["TESTING"] = True
        self.client = main.app.test_client()

    def tearDown(self):
        main.app.config["TESTING"] = self.original_testing

    def test_www_and_hub_hosts_keep_their_public_content(self):
        memorial = self.client.get("https://www.cubeblade.de/")
        hub = self.client.get("https://hub.cubeblade.de/")

        self.assertEqual(memorial.status_code, 200)
        self.assertIn(b"CubeBlade", memorial.data)
        self.assertIn(b'href="/hub/"', memorial.data)
        self.assertNotIn(b"Serverbereich", memorial.data)
        self.assertEqual(hub.status_code, 200)
        self.assertIn(b"Spieler", hub.data)

    def test_player_directory_remains_public(self):
        response = self.client.get("https://hub.cubeblade.de/players")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"admin dashboard", response.data.lower())

    def test_admin_and_host_monitoring_routes_are_removed(self):
        for method, path in (
            ("GET", "/admin"),
            ("GET", "/admin/login"),
            ("GET", "/stats"),
            ("GET", "/api/stats"),
            ("POST", "/admin/server/start"),
            ("POST", "/admin/console"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.open(path, method=method)
                self.assertEqual(response.status_code, 404)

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


if __name__ == "__main__":
    unittest.main()
