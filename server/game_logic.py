from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass
from typing import Optional


@dataclass
class Cell:
    """Single cell of the game board."""

    mine: bool = False
    opened: bool = False
    flag_by: Optional[str] = None
    adjacent_mines: int = 0
    bonus: bool = False
    exploded: bool = False


class GameError(Exception):
    """Raised when a player tries an invalid move."""


class MinesweeperDuelGame:
    """Game state and rules for two-player Minesweeper duel."""

    def __init__(
        self,
        player_ids: list[str],
        width: int = 12,
        height: int = 12,
        mine_count: int = 25,
        bonus_count: int = 3,
    ) -> None:
        if len(player_ids) != 2:
            raise ValueError("Exactly two players are required.")

        self.player_ids = player_ids[:]
        self.width = width
        self.height = height
        self.mine_count = mine_count
        self.bonus_count = bonus_count

        self.status = "active"
        self.current_turn: Optional[str] = random.choice(self.player_ids)
        self.scores = {pid: 0 for pid in self.player_ids}

        self.dead_player: Optional[str] = None
        self.winner: Optional[str] = None
        self.end_reason: Optional[str] = None

        # If not None, player must first choose bonus effect.
        self.pending_bonus_player: Optional[str] = None
        self.pending_bonus_can_remove_flag = False

        self._board = [[Cell() for _ in range(self.width)] for _ in range(self.height)]
        self._safe_cells_total = (self.width * self.height) - self.mine_count
        self._safe_opened_count = 0

        self._generate_board()

    def open_cell(self, player_id: str, x: int, y: int) -> dict:
        """Open one cell and return action details."""
        self._validate_turn_for_regular_action(player_id)
        self._validate_coords(x, y)

        cell = self._board[y][x]
        if cell.opened:
            raise GameError("Клетка уже открыта.")
        if cell.flag_by is not None:
            raise GameError("Сначала уберите флаг с клетки.")

        if cell.mine:
            cell.opened = True
            cell.exploded = True
            self.dead_player = player_id
            self.winner = self._other_player(player_id)
            self.status = "finished"
            self.end_reason = "mine_hit"
            self.current_turn = None
            return {
                "action": "open",
                "opened_cells": 1,
                "mine_hit": True,
                "bonus_triggered": False,
            }

        opened_cells = self._open_area(x, y)
        self.scores[player_id] += len(opened_cells)

        bonus_triggered = cell.bonus
        if self._safe_opened_count >= self._safe_cells_total:
            self._finish_by_score()
        elif bonus_triggered:
            self.pending_bonus_player = player_id
            self.pending_bonus_can_remove_flag = self._has_opponent_flag(player_id)
        else:
            self._switch_turn()

        return {
            "action": "open",
            "opened_cells": len(opened_cells),
            "mine_hit": False,
            "bonus_triggered": bonus_triggered,
        }

    def toggle_flag(self, player_id: str, x: int, y: int) -> dict:
        """Place or remove own flag and update score."""
        self._validate_turn_for_regular_action(player_id)
        self._validate_coords(x, y)

        cell = self._board[y][x]
        if cell.opened:
            raise GameError("Нельзя поставить флаг на открытую клетку.")

        if cell.flag_by == player_id:
            cell.flag_by = None
            # Undo score that was granted/penalized when the flag was placed.
            self.scores[player_id] += -3 if cell.mine else 2
        elif cell.flag_by is None:
            cell.flag_by = player_id
            self.scores[player_id] += 3 if cell.mine else -2
        else:
            raise GameError("Нельзя убрать флаг соперника без бонуса.")

        if self.status == "active":
            self._switch_turn()

        return {"action": "toggle_flag"}

    def apply_bonus_choice(
        self,
        player_id: str,
        choice: str,
        x: Optional[int] = None,
        y: Optional[int] = None,
    ) -> dict:
        """Apply one of bonus effects after opening a bonus cell."""
        if self.status != "active":
            raise GameError("Игра уже завершена.")
        if self.pending_bonus_player != player_id:
            raise GameError("Сейчас бонусное действие недоступно.")

        result = {"action": "bonus_choice", "choice": choice}

        if choice == "extra_turn":
            self.pending_bonus_player = None
            self.pending_bonus_can_remove_flag = False
            # Current player keeps the turn.
            return result

        if choice == "remove_opponent_flag":
            if x is None or y is None:
                raise GameError("Для удаления флага нужно выбрать координаты.")
            self._validate_coords(x, y)

            opponent_id = self._other_player(player_id)
            cell = self._board[y][x]
            if cell.flag_by != opponent_id:
                raise GameError("В выбранной клетке нет флага соперника.")

            cell.flag_by = None
            # Revert opponent score earned/lost from this flag.
            self.scores[opponent_id] += -3 if cell.mine else 2

            self.pending_bonus_player = None
            self.pending_bonus_can_remove_flag = False
            self._switch_turn()
            return result

        raise GameError("Неизвестный тип бонусного действия.")

    def get_public_state(self, room_id: str, players_meta: dict[str, dict]) -> dict:
        """Build client-safe representation of game state."""
        reveal_all_mines = self.status == "finished"

        board_payload = []
        for y in range(self.height):
            row = []
            for x in range(self.width):
                cell = self._board[y][x]
                row.append(
                    {
                        "opened": cell.opened,
                        "flag_by": cell.flag_by,
                        "adjacent": cell.adjacent_mines if cell.opened and not cell.mine else None,
                        "mine": cell.mine and (cell.exploded or reveal_all_mines),
                        "bonus": cell.bonus and cell.opened,
                        "exploded": cell.exploded,
                    }
                )
            board_payload.append(row)

        players_payload = []
        for pid in self.player_ids:
            meta = players_meta.get(pid, {})
            players_payload.append(
                {
                    "id": pid,
                    "name": meta.get("name", "Player"),
                    "connected": meta.get("connected", False),
                    "score": self.scores[pid],
                    "dead": pid == self.dead_player,
                }
            )

        return {
            "game_type": "minesweeper",
            "room_id": room_id,
            "status": self.status,
            "current_turn": self.current_turn,
            "winner": self.winner,
            "end_reason": self.end_reason,
            "pending_bonus": (
                {
                    "player_id": self.pending_bonus_player,
                    "can_remove_flag": self.pending_bonus_can_remove_flag,
                }
                if self.pending_bonus_player
                else None
            ),
            "board": board_payload,
            "players": players_payload,
        }

    def finish_due_to_disconnect(self, winner_id: str) -> None:
        """Finish game if one player disconnects."""
        if self.status == "finished":
            return
        self.status = "finished"
        self.winner = winner_id
        self.end_reason = "opponent_disconnected"
        self.current_turn = None
        self.pending_bonus_player = None
        self.pending_bonus_can_remove_flag = False

    def _validate_turn_for_regular_action(self, player_id: str) -> None:
        if self.status != "active":
            raise GameError("Игра уже завершена.")
        if player_id not in self.player_ids:
            raise GameError("Игрок не найден в этой игре.")
        if self.pending_bonus_player is not None:
            raise GameError("Сначала выберите бонусное действие.")
        if self.current_turn != player_id:
            raise GameError("Сейчас ход другого игрока.")

    def _validate_coords(self, x: int, y: int) -> None:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise GameError("Координаты вне поля.")

    def _generate_board(self) -> None:
        total_cells = self.width * self.height
        mine_indices = set(random.sample(range(total_cells), self.mine_count))

        for index in mine_indices:
            y, x = divmod(index, self.width)
            self._board[y][x].mine = True

        for y in range(self.height):
            for x in range(self.width):
                if self._board[y][x].mine:
                    continue
                self._board[y][x].adjacent_mines = sum(
                    1 for nx, ny in self._neighbors(x, y) if self._board[ny][nx].mine
                )

        bonus_candidates = [
            idx
            for idx in range(total_cells)
            if not self._board[idx // self.width][idx % self.width].mine
        ]
        for index in random.sample(bonus_candidates, min(self.bonus_count, len(bonus_candidates))):
            y, x = divmod(index, self.width)
            self._board[y][x].bonus = True

    def _neighbors(self, x: int, y: int):
        for ny in range(max(0, y - 1), min(self.height, y + 2)):
            for nx in range(max(0, x - 1), min(self.width, x + 2)):
                if nx == x and ny == y:
                    continue
                yield nx, ny

    def _open_area(self, x: int, y: int) -> list[tuple[int, int]]:
        opened_cells: list[tuple[int, int]] = []
        queue = deque([(x, y)])

        while queue:
            cx, cy = queue.popleft()
            cell = self._board[cy][cx]

            if cell.opened or cell.flag_by is not None or cell.mine:
                continue

            cell.opened = True
            opened_cells.append((cx, cy))
            self._safe_opened_count += 1

            if cell.adjacent_mines == 0:
                for nx, ny in self._neighbors(cx, cy):
                    next_cell = self._board[ny][nx]
                    if not next_cell.opened and not next_cell.mine and next_cell.flag_by is None:
                        queue.append((nx, ny))

        return opened_cells

    def _switch_turn(self) -> None:
        if self.status != "active":
            return
        self.current_turn = self._other_player(self.current_turn)

    def _other_player(self, player_id: Optional[str]) -> str:
        if player_id == self.player_ids[0]:
            return self.player_ids[1]
        return self.player_ids[0]

    def _has_opponent_flag(self, player_id: str) -> bool:
        opponent_id = self._other_player(player_id)
        for row in self._board:
            for cell in row:
                if cell.flag_by == opponent_id:
                    return True
        return False

    def _finish_by_score(self) -> None:
        self.status = "finished"
        self.end_reason = "all_safe_opened"
        self.current_turn = None
        self.pending_bonus_player = None
        self.pending_bonus_can_remove_flag = False

        p1, p2 = self.player_ids
        if self.scores[p1] > self.scores[p2]:
            self.winner = p1
        elif self.scores[p2] > self.scores[p1]:
            self.winner = p2
        else:
            self.winner = None
