from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Piece:
    """Single checkers piece on board."""

    owner_id: str
    king: bool = False


class CheckersError(Exception):
    """Raised for invalid checkers move or message."""


class CheckersDuelGame:
    """Classic two-player checkers game state."""

    board_size = 8

    def __init__(self, player_ids: list[str]) -> None:
        if len(player_ids) != 2:
            raise ValueError("Exactly two players are required.")

        self.player_ids = player_ids[:]
        # First joined player starts as white and moves first.
        self.colors = {
            self.player_ids[0]: "white",
            self.player_ids[1]: "black",
        }

        self.status = "active"
        self.current_turn: Optional[str] = self.player_ids[0]
        self.winner: Optional[str] = None
        self.end_reason: Optional[str] = None

        # During multi-capture player must continue with this piece.
        self.forced_piece: Optional[tuple[int, int]] = None

        self._board: list[list[Optional[Piece]]] = [
            [None for _ in range(self.board_size)] for _ in range(self.board_size)
        ]
        self._setup_board()

    def move_piece(self, player_id: str, from_x: int, from_y: int, to_x: int, to_y: int) -> dict:
        """Apply one checkers move and return result metadata."""
        self._validate_active_turn(player_id)
        self._validate_coords(from_x, from_y)
        self._validate_coords(to_x, to_y)

        piece = self._board[from_y][from_x]
        if piece is None:
            raise CheckersError("На выбранной клетке нет шашки.")
        if piece.owner_id != player_id:
            raise CheckersError("Можно ходить только своей шашкой.")
        if self._board[to_y][to_x] is not None:
            raise CheckersError("Клетка назначения занята.")
        if self.forced_piece and self.forced_piece != (from_x, from_y):
            raise CheckersError("Нужно продолжать серию взятий этой же шашкой.")

        dx = to_x - from_x
        dy = to_y - from_y
        if abs(dx) != abs(dy) or dx == 0:
            raise CheckersError("Ход возможен только по диагонали.")

        mandatory_captures = self._capture_moves_for_player(player_id)
        captures_for_piece = self._capture_moves_for_piece(from_x, from_y)
        selected_capture = next(
            (
                move
                for move in captures_for_piece
                if move["to_x"] == to_x and move["to_y"] == to_y
            ),
            None,
        )

        if mandatory_captures:
            if selected_capture is None:
                raise CheckersError("Есть обязательное взятие.")

            self._board[from_y][from_x] = None
            self._board[selected_capture["cap_y"]][selected_capture["cap_x"]] = None
            self._board[to_y][to_x] = piece

            promoted = self._promote_if_needed(piece, to_y)

            # Multi-capture: turn stays with the same player.
            next_captures = self._capture_moves_for_piece(to_x, to_y)
            if next_captures:
                self.forced_piece = (to_x, to_y)
                self._check_end_after_move(player_id)
                return {
                    "action": "move",
                    "capture": True,
                    "promoted": promoted,
                    "must_continue_capture": True,
                }

            self.forced_piece = None
            self._switch_turn()
            self._check_end_after_move(player_id)
            return {
                "action": "move",
                "capture": True,
                "promoted": promoted,
                "must_continue_capture": False,
            }

        # Non-capture move.
        valid_moves = self._normal_moves_for_piece(from_x, from_y)
        if (to_x, to_y) not in valid_moves:
            raise CheckersError("Недопустимый обычный ход.")

        self._board[from_y][from_x] = None
        self._board[to_y][to_x] = piece
        promoted = self._promote_if_needed(piece, to_y)

        self.forced_piece = None
        self._switch_turn()
        self._check_end_after_move(player_id)

        return {
            "action": "move",
            "capture": False,
            "promoted": promoted,
            "must_continue_capture": False,
        }

    def get_public_state(self, room_id: str, players_meta: dict[str, dict]) -> dict:
        """Build client-safe representation of checkers state."""
        board_payload: list[list[dict]] = []
        for y in range(self.board_size):
            row: list[dict] = []
            for x in range(self.board_size):
                piece = self._board[y][x]
                row.append(
                    {
                        "dark": (x + y) % 2 == 1,
                        "piece": (
                            {
                                "owner_id": piece.owner_id,
                                "color": self.colors[piece.owner_id],
                                "king": piece.king,
                            }
                            if piece
                            else None
                        ),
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
                    "color": self.colors[pid],
                    "pieces_left": self._piece_count(pid),
                }
            )

        return {
            "game_type": "checkers",
            "room_id": room_id,
            "status": self.status,
            "current_turn": self.current_turn,
            "winner": self.winner,
            "end_reason": self.end_reason,
            "forced_piece": (
                {"x": self.forced_piece[0], "y": self.forced_piece[1]}
                if self.forced_piece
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
        self.forced_piece = None

    def _setup_board(self) -> None:
        white_id = self.player_ids[0]
        black_id = self.player_ids[1]

        # Black pieces start at the top 3 rows.
        for y in range(3):
            for x in range(self.board_size):
                if (x + y) % 2 == 1:
                    self._board[y][x] = Piece(owner_id=black_id)

        # White pieces start at the bottom 3 rows.
        for y in range(self.board_size - 3, self.board_size):
            for x in range(self.board_size):
                if (x + y) % 2 == 1:
                    self._board[y][x] = Piece(owner_id=white_id)

    def _validate_active_turn(self, player_id: str) -> None:
        if self.status != "active":
            raise CheckersError("Игра уже завершена.")
        if player_id not in self.player_ids:
            raise CheckersError("Игрок не найден в игре.")
        if self.current_turn != player_id:
            raise CheckersError("Сейчас ход соперника.")

    def _validate_coords(self, x: int, y: int) -> None:
        if not (0 <= x < self.board_size and 0 <= y < self.board_size):
            raise CheckersError("Координаты вне доски.")

    def _switch_turn(self) -> None:
        if self.status != "active":
            return
        self.current_turn = self._other_player(self.current_turn)

    def _other_player(self, player_id: Optional[str]) -> str:
        if player_id == self.player_ids[0]:
            return self.player_ids[1]
        return self.player_ids[0]

    def _capture_moves_for_player(self, player_id: str) -> list[dict]:
        moves: list[dict] = []
        for y in range(self.board_size):
            for x in range(self.board_size):
                piece = self._board[y][x]
                if piece is None or piece.owner_id != player_id:
                    continue
                moves.extend(self._capture_moves_for_piece(x, y))
        return moves

    def _capture_moves_for_piece(self, x: int, y: int) -> list[dict]:
        piece = self._board[y][x]
        if piece is None:
            return []

        directions = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
        captures: list[dict] = []

        if piece.king:
            for dx, dy in directions:
                cx = x + dx
                cy = y + dy
                captured_piece_coords: Optional[tuple[int, int]] = None

                while self._is_in_bounds(cx, cy):
                    current = self._board[cy][cx]
                    if current is None:
                        if captured_piece_coords is not None:
                            captures.append(
                                {
                                    "from_x": x,
                                    "from_y": y,
                                    "to_x": cx,
                                    "to_y": cy,
                                    "cap_x": captured_piece_coords[0],
                                    "cap_y": captured_piece_coords[1],
                                }
                            )
                        cx += dx
                        cy += dy
                        continue

                    if current.owner_id == piece.owner_id:
                        break

                    # First opponent piece on this diagonal can be captured.
                    if captured_piece_coords is not None:
                        break
                    captured_piece_coords = (cx, cy)
                    cx += dx
                    cy += dy

            return captures

        # Regular piece captures one opponent by jumping over one square.
        for dx, dy in directions:
            mid_x = x + dx
            mid_y = y + dy
            to_x = x + 2 * dx
            to_y = y + 2 * dy

            if not self._is_in_bounds(mid_x, mid_y) or not self._is_in_bounds(to_x, to_y):
                continue

            middle = self._board[mid_y][mid_x]
            target = self._board[to_y][to_x]
            if middle is None or middle.owner_id == piece.owner_id:
                continue
            if target is not None:
                continue

            captures.append(
                {
                    "from_x": x,
                    "from_y": y,
                    "to_x": to_x,
                    "to_y": to_y,
                    "cap_x": mid_x,
                    "cap_y": mid_y,
                }
            )

        return captures

    def _normal_moves_for_piece(self, x: int, y: int) -> list[tuple[int, int]]:
        piece = self._board[y][x]
        if piece is None:
            return []

        if piece.king:
            directions = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
            moves: list[tuple[int, int]] = []
            for dx, dy in directions:
                tx = x + dx
                ty = y + dy
                while self._is_in_bounds(tx, ty) and self._board[ty][tx] is None:
                    moves.append((tx, ty))
                    tx += dx
                    ty += dy
            return moves
        else:
            if self.colors[piece.owner_id] == "white":
                directions = [(-1, -1), (1, -1)]
            else:
                directions = [(-1, 1), (1, 1)]

        moves: list[tuple[int, int]] = []
        for dx, dy in directions:
            tx = x + dx
            ty = y + dy
            if not self._is_in_bounds(tx, ty):
                continue
            if self._board[ty][tx] is None:
                moves.append((tx, ty))

        return moves

    def _player_has_moves(self, player_id: str) -> bool:
        if self._capture_moves_for_player(player_id):
            return True

        for y in range(self.board_size):
            for x in range(self.board_size):
                piece = self._board[y][x]
                if piece is None or piece.owner_id != player_id:
                    continue
                if self._normal_moves_for_piece(x, y):
                    return True

        return False

    def _promote_if_needed(self, piece: Piece, to_y: int) -> bool:
        if piece.king:
            return False

        color = self.colors[piece.owner_id]
        if color == "white" and to_y == 0:
            piece.king = True
            return True
        if color == "black" and to_y == self.board_size - 1:
            piece.king = True
            return True

        return False

    def _piece_count(self, player_id: str) -> int:
        count = 0
        for row in self._board:
            for piece in row:
                if piece and piece.owner_id == player_id:
                    count += 1
        return count

    def _check_end_after_move(self, moving_player_id: str) -> None:
        if self.status == "finished":
            return

        opponent_id = self._other_player(moving_player_id)

        if self._piece_count(opponent_id) == 0:
            self.status = "finished"
            self.winner = moving_player_id
            self.end_reason = "opponent_no_pieces"
            self.current_turn = None
            self.forced_piece = None
            return

        if self.current_turn == opponent_id and not self._player_has_moves(opponent_id):
            self.status = "finished"
            self.winner = moving_player_id
            self.end_reason = "opponent_no_moves"
            self.current_turn = None
            self.forced_piece = None

    def _is_in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.board_size and 0 <= y < self.board_size
