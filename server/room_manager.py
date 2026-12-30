from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Optional
from uuid import uuid4

from fastapi import WebSocket

from .checkers_logic import CheckersDuelGame
from .game_logic import MinesweeperDuelGame


SUPPORTED_GAME_TYPES = {"minesweeper", "checkers"}


@dataclass
class PlayerSession:
    """Connected player metadata."""

    id: str
    name: str
    websocket: WebSocket
    connected: bool = True


@dataclass
class GameRoom:
    """Room that contains up to two players and a game state."""

    id: str
    game_type: str
    players: dict[str, PlayerSession] = field(default_factory=dict)
    player_order: list[str] = field(default_factory=list)
    game: Optional[object] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def is_full(self) -> bool:
        return len(self.player_order) == 2

    def add_player(self, player: PlayerSession) -> None:
        self.players[player.id] = player
        self.player_order.append(player.id)

    def remove_waiting_player(self, player_id: str) -> None:
        self.players.pop(player_id, None)
        self.player_order = [pid for pid in self.player_order if pid != player_id]

    def start_game(self) -> object:
        if self.game_type == "minesweeper":
            self.game = MinesweeperDuelGame(player_ids=self.player_order[:2])
            return self.game

        if self.game_type == "checkers":
            self.game = CheckersDuelGame(player_ids=self.player_order[:2])
            return self.game

        raise ValueError(f"Unsupported game type: {self.game_type}")

    def get_opponent_id(self, player_id: str) -> Optional[str]:
        for pid in self.player_order:
            if pid != player_id:
                return pid
        return None


class RoomManager:
    """Creates and tracks rooms, players and disconnection handling."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self.rooms: dict[str, GameRoom] = {}
        self.player_to_room: dict[str, str] = {}
        self.waiting_room_by_game: dict[str, Optional[str]] = {
            "minesweeper": None,
            "checkers": None,
        }

    def add_player(
        self,
        websocket: WebSocket,
        name: str,
        game_type: str,
    ) -> tuple[GameRoom, PlayerSession, bool]:
        if game_type not in SUPPORTED_GAME_TYPES:
            raise ValueError("Unsupported game type")

        player = PlayerSession(id=str(uuid4()), name=name, websocket=websocket)
        room = self._get_or_create_waiting_room(game_type)

        room.add_player(player)
        self.player_to_room[player.id] = room.id

        self.logger.info(
            "Player %s joined room %s (%s) (%d/2)",
            player.id,
            room.id,
            room.game_type,
            len(room.player_order),
        )

        game_started = False
        if room.is_full and room.game is None:
            room.start_game()
            game_started = True
            if self.waiting_room_by_game[room.game_type] == room.id:
                self.waiting_room_by_game[room.game_type] = None
            self.logger.info("Room %s started game type=%s", room.id, room.game_type)

        return room, player, game_started

    def get_room_by_player(self, player_id: str) -> Optional[GameRoom]:
        room_id = self.player_to_room.get(player_id)
        if room_id is None:
            return None
        return self.rooms.get(room_id)

    def get_players_meta(self, room: GameRoom) -> dict[str, dict]:
        return {
            pid: {
                "name": session.name,
                "connected": session.connected,
            }
            for pid, session in room.players.items()
        }

    def remove_player(self, player_id: str) -> tuple[Optional[GameRoom], Optional[str], bool]:
        """
        Remove/disconnect player.

        Returns tuple: (room, opponent_id, room_removed).
        """
        room_id = self.player_to_room.pop(player_id, None)
        if room_id is None:
            return None, None, False

        room = self.rooms.get(room_id)
        if room is None:
            return None, None, False

        session = room.players.get(player_id)
        if session is not None:
            session.connected = False

        opponent_id = room.get_opponent_id(player_id)

        # If game has not started, remove player fully from waiting room.
        if room.game is None:
            room.remove_waiting_player(player_id)
            self.logger.info("Player %s left waiting room %s", player_id, room_id)

            if not room.player_order:
                self._delete_room(room_id)
                return room, opponent_id, True

            self.waiting_room_by_game[room.game_type] = room_id
            return room, opponent_id, False

        # Game is active or finished: mark player disconnected and possibly finish game.
        self.logger.info("Player %s disconnected from room %s", player_id, room_id)

        if opponent_id and room.game.status == "active":
            room.game.finish_due_to_disconnect(opponent_id)
            self.logger.info("Room %s finished due to disconnect; winner=%s", room_id, opponent_id)

        if all(not p.connected for p in room.players.values()):
            self._delete_room(room_id)
            return room, opponent_id, True

        return room, opponent_id, False

    def _get_or_create_waiting_room(self, game_type: str) -> GameRoom:
        waiting_room_id = self.waiting_room_by_game[game_type]
        if waiting_room_id:
            room = self.rooms.get(waiting_room_id)
            if room and room.game is None and not room.is_full and room.game_type == game_type:
                return room

        room = GameRoom(id=str(uuid4())[:8], game_type=game_type)
        self.rooms[room.id] = room
        self.waiting_room_by_game[game_type] = room.id
        self.logger.info("Created waiting room %s for game type=%s", room.id, game_type)
        return room

    def _delete_room(self, room_id: str) -> None:
        room = self.rooms.pop(room_id, None)
        if room is None:
            return

        if self.waiting_room_by_game.get(room.game_type) == room_id:
            self.waiting_room_by_game[room.game_type] = None

        for pid in room.player_order:
            self.player_to_room.pop(pid, None)

        self.logger.info("Deleted room %s", room_id)
