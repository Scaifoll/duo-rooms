import unittest

from fastapi.testclient import TestClient

from server.main import app


class RoomTests(unittest.TestCase):
    def test_invalid_game(self):
        with TestClient(app) as client, client.websocket_connect("/ws") as socket:
            socket.send_json({"type": "join", "name": "Ada", "game_type": "unknown"})
            self.assertEqual(socket.receive_json()["type"], "error")

    def test_matchmaking(self):
        for game in ("checkers", "minesweeper"):
            with self.subTest(game=game), TestClient(app) as client:
                self.assertEqual(client.get("/health").json(), {"status": "ok"})
                self.assertEqual(client.get("/").status_code, 200)
                with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                    join = {"type": "join", "game_type": game}
                    a.send_json({**join, "name": "Ada"})
                    first = a.receive_json()
                    self.assertEqual(a.receive_json()["type"], "waiting")
                    b.send_json({**join, "name": "Ben"})
                    second = b.receive_json()
                    self.assertEqual(first["room_id"], second["room_id"])
                    self.assertNotEqual(first["player_id"], second["player_id"])
                    left, right = a.receive_json(), b.receive_json()
                    self.assertEqual(left["event"], "game_started")
                    self.assertEqual(left["state"], right["state"])
