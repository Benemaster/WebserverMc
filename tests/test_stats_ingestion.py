import os
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock, patch

from src import main


class MinecraftStatsIngestionTests(unittest.TestCase):
    token = "test-minecraft-stats-token-with-at-least-32-chars"
    player_uuid = "90000000-0000-4000-8000-000000000001"

    def setUp(self):
        self.original_testing = main.app.config["TESTING"]
        main.app.config["TESTING"] = True
        self.client = main.app.test_client()
        with main.app.app_context():
            main.Player.query.filter_by(uuid=self.player_uuid).delete()
            main.Player.query.filter(
                main.func.lower(main.Player.username).in_(["syncuser", "syncusernew"])
            ).delete(synchronize_session=False)
            main.db.session.commit()

    def tearDown(self):
        with main.app.app_context():
            main.Player.query.filter_by(uuid=self.player_uuid).delete()
            main.Player.query.filter(
                main.func.lower(main.Player.username).in_(["syncuser", "syncusernew"])
            ).delete(synchronize_session=False)
            main.db.session.commit()
        main.app.config["TESTING"] = self.original_testing

    def player_payload(self, **overrides):
        player = {
            "username": "SyncUser",
            "uuid": self.player_uuid,
            "playtime_seconds": 3600,
            "kills": 4,
            "deaths": 2,
            "blocks_placed": 20,
            "blocks_broken": 30,
            "last_seen": "2026-12-18T12:00:00Z",
        }
        player.update(overrides)
        return {"players": [player]}

    def post_stats(self, payload, headers=None):
        request_headers = {"Authorization": f"Bearer {self.token}"}
        if headers:
            request_headers.update(headers)
        with patch.dict(os.environ, {"MC_STATS_API_TOKEN": self.token}):
            return self.client.post(
                "/api/minecraft/stats",
                json=payload,
                headers=request_headers,
            )

    def test_authorized_batch_creates_player(self):
        response = self.post_stats(self.player_payload())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"received": 1, "updated": 1})
        with main.app.app_context():
            player = main.Player.query.filter_by(uuid=self.player_uuid).one()
            self.assertEqual(player.username, "SyncUser")
            self.assertEqual(player.playtime_seconds, 3600)
            self.assertEqual(player.blocks_broken, 30)

        directory = self.client.get("https://hub.cubeblade.de/players")
        profile = self.client.get("https://hub.cubeblade.de/players/SyncUser")
        self.assertEqual(directory.status_code, 200)
        self.assertIn(b"SyncUser", directory.data)
        self.assertEqual(profile.status_code, 200)
        self.assertIn("BLÖCKE ABGEBAUT".encode("utf-8"), profile.data)
        self.assertIn("BLÖCKE GEBAUT".encode("utf-8"), profile.data)
        self.assertIn(b">30<", profile.data)
        self.assertIn(b">20<", profile.data)

        hub = self.client.get("https://hub.cubeblade.de/")
        self.assertNotIn("BLÖCKE GEBAUT".encode("utf-8"), hub.data)
        self.assertNotIn("BLÖCKE ABGEBAUT".encode("utf-8"), hub.data)

    def test_player_avatar_is_fetched_once_and_cached_server_side(self):
        png = b"\x89PNG\r\n\x1a\n" + b"avatar-data"
        response = MagicMock()
        response.headers.get_content_type.return_value = "image/png"
        response.read.return_value = png
        context = MagicMock()
        context.__enter__.return_value = response

        with tempfile.TemporaryDirectory() as avatar_directory:
            avatar_path = Path(avatar_directory)
            with (
                patch.object(main, "PLAYER_AVATAR_PATH", avatar_path),
                patch.object(main, "urlopen", return_value=context) as mocked_urlopen,
            ):
                first = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                second = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                try:
                    self.assertEqual(first.status_code, 200)
                    self.assertEqual(first.data, png)
                    self.assertEqual(second.status_code, 200)
                    self.assertEqual(
                        (avatar_path / f"{self.player_uuid}.png").read_bytes(), png
                    )
                    mocked_urlopen.assert_called_once()
                finally:
                    first.close()
                    second.close()

    def test_player_avatar_uses_alternative_when_primary_fails(self):
        png = b"\x89PNG\r\n\x1a\n" + b"avatar-data"
        response = MagicMock()
        response.headers.get_content_type.return_value = "image/png"
        response.read.return_value = png
        context = MagicMock()
        context.__enter__.return_value = response
        failure = HTTPError("https://example.test", 500, "Internal Server Error", {}, None)

        with tempfile.TemporaryDirectory() as avatar_directory:
            with (
                patch.object(main, "PLAYER_AVATAR_PATH", Path(avatar_directory)),
                patch.object(main, "urlopen", side_effect=[failure, context]) as mocked_urlopen,
            ):
                result = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                try:
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.data, png)
                    self.assertIn("mc-heads.net", mocked_urlopen.call_args_list[1].args[0].full_url)
                finally:
                    result.close()
                    failure.close()

    def test_failed_avatar_fetch_is_retried_after_cooldown(self):
        png = b"\x89PNG\r\n\x1a\n" + b"avatar-data"
        response = MagicMock()
        response.headers.get_content_type.return_value = "image/png"
        response.read.return_value = png
        context = MagicMock()
        context.__enter__.return_value = response
        failure = URLError("unavailable")
        with tempfile.TemporaryDirectory() as avatar_directory:
            with (
                patch.object(main, "PLAYER_AVATAR_PATH", Path(avatar_directory)),
                patch.object(main, "_avatar_failures", {}),
                patch.object(main, "monotonic", side_effect=[100, 110, 111, 171]),
                patch.object(main, "urlopen", side_effect=[failure, failure, context]) as mocked_urlopen,
            ):
                first = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                second = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                self.assertEqual(first.status_code, 503)
                self.assertEqual(second.status_code, 503)
                self.assertEqual(mocked_urlopen.call_count, 2)

                third = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                try:
                    self.assertEqual(third.status_code, 200)
                    self.assertEqual(third.data, png)
                    self.assertEqual(mocked_urlopen.call_count, 3)
                finally:
                    third.close()

    def test_invalid_avatar_data_uses_alternative(self):
        png = b"\x89PNG\r\n\x1a\n" + b"avatar-data"
        invalid_response = MagicMock()
        invalid_response.headers.get_content_type.return_value = "image/png"
        invalid_response.read.return_value = b"not a PNG"
        valid_response = MagicMock()
        valid_response.headers.get_content_type.return_value = "image/png"
        valid_response.read.return_value = png
        invalid_context = MagicMock()
        invalid_context.__enter__.return_value = invalid_response
        valid_context = MagicMock()
        valid_context.__enter__.return_value = valid_response

        with tempfile.TemporaryDirectory() as avatar_directory:
            with (
                patch.object(main, "PLAYER_AVATAR_PATH", Path(avatar_directory)),
                patch.object(main, "urlopen", side_effect=[invalid_context, valid_context]),
            ):
                result = self.client.get(f"/player-avatars/{self.player_uuid}.png")
                try:
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.data, png)
                finally:
                    result.close()

    def test_unauthorized_batch_is_rejected(self):
        response = self.post_stats(
            self.player_payload(),
            headers={"Authorization": "Bearer wrong-token"},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")

    def test_missing_server_token_disables_ingestion(self):
        with patch.dict(os.environ, {"MC_STATS_API_TOKEN": ""}):
            response = self.client.post(
                "/api/minecraft/stats",
                json=self.player_payload(),
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(response.status_code, 503)

    def test_invalid_and_oversized_payloads_are_rejected(self):
        invalid = self.player_payload(playtime_seconds=True)
        self.assertEqual(self.post_stats(invalid).status_code, 400)

        with patch.dict(os.environ, {"MC_STATS_API_TOKEN": self.token}):
            malformed = self.client.post(
                "/api/minecraft/stats",
                data=b"{",
                content_type="application/json",
                headers={"Authorization": f"Bearer {self.token}"},
            )
            oversized = self.client.post(
                "/api/minecraft/stats",
                data=b"x" * (64 * 1024 + 1),
                content_type="application/json",
                headers={"Authorization": f"Bearer {self.token}"},
            )
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(oversized.status_code, 413)

    def test_repeated_updates_upsert_rename_and_ignore_stale_snapshot(self):
        first = self.post_stats(self.player_payload())
        second = self.post_stats(
            self.player_payload(
                username="SyncUserNew",
                playtime_seconds=4200,
                last_seen="2026-12-18T12:05:00+00:00",
            )
        )
        stale = self.post_stats(
            self.player_payload(
                username="SyncUser",
                playtime_seconds=100,
                last_seen="2026-12-18T12:01:00Z",
            )
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(stale.json, {"received": 1, "updated": 0})
        with main.app.app_context():
            self.assertEqual(
                main.Player.query.filter_by(uuid=self.player_uuid).count(), 1
            )
            player = main.Player.query.filter_by(uuid=self.player_uuid).one()
            self.assertEqual(player.username, "SyncUserNew")
            self.assertEqual(player.playtime_seconds, 4200)


if __name__ == "__main__":
    unittest.main()
