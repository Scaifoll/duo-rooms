from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .checkers_logic import CheckersError
from .game_logic import GameError
from .room_manager import GameRoom, RoomManager, SUPPORTED_GAME_TYPES


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("saper-server")

app = FastAPI(title="Saper and Checkers")
room_manager = RoomManager(logger=logger)

# Simple JSON protocol:
# client -> server:
#   {"type":"join","name":"Alice","game_type":"minesweeper|checkers"}
#   minesweeper: {"type":"action","action":"open|toggle_flag","x":1,"y":2}
#   minesweeper: {"type":"bonus_choice","choice":"extra_turn|remove_opponent_flag","x":1,"y":2}
#   checkers:    {"type":"action","action":"move","from_x":1,"from_y":2,"to_x":2,"to_y":3}
# server -> client:
#   {"type":"welcome"|"waiting"|"state"|"bonus_required"|"game_over"|"error", ...}

BASE_DIR = Path(__file__).resolve().parent.parent
CLIENT_DIR = BASE_DIR / "client"

app.mount("/client", StaticFiles(directory=str(CLIENT_DIR)), name="client")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(CLIENT_DIR / "index.html")


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()

    player_id: Optional[str] = None

    try:
        join_message = await websocket.receive_json()
        if join_message.get("type") != "join":
            await _safe_send(websocket, {"type": "error", "message": "Первое сообщение должно быть type=join."})
            await websocket.close(code=1008)
            return

        player_name = str(join_message.get("name", "Player")).strip()[:24] or "Player"
        game_type = str(join_message.get("game_type", "minesweeper")).strip().lower()

        if game_type not in SUPPORTED_GAME_TYPES:
            await _safe_send(websocket, {"type": "error", "message": "Неизвестный тип игры."})
            await websocket.close(code=1008)
            return

        room, player, game_started = room_manager.add_player(websocket, player_name, game_type=game_type)
        player_id = player.id

        await _safe_send(
            websocket,
            {
                "type": "welcome",
                "player_id": player.id,
                "room_id": room.id,
                "game_type": room.game_type,
                "message": "Подключение успешно.",
            },
        )

        if game_started:
            await _broadcast_state(room, event="game_started", message="В комнате 2 игрока. Игра началась.")
        else:
            await _broadcast_waiting(room)

        while True:
            payload = await websocket.receive_json()
            msg_type = payload.get("type")

            current_room = room_manager.get_room_by_player(player_id)
            if current_room is None:
                await _safe_send(websocket, {"type": "error", "message": "Комната не найдена."})
                continue

            if current_room.game is None:
                await _safe_send(websocket, {"type": "error", "message": "Ожидание второго игрока."})
                continue

            async with current_room.lock:
                try:
                    event_name, extra_message = _handle_player_message(current_room, player_id, payload, msg_type)
                except (GameError, CheckersError) as exc:
                    logger.info(
                        "Invalid action in room %s by player %s: %s",
                        current_room.id,
                        player_id,
                        exc,
                    )
                    await _safe_send(websocket, {"type": "error", "message": str(exc)})
                    continue
                except (TypeError, ValueError):
                    await _safe_send(websocket, {"type": "error", "message": "Некорректный формат сообщения."})
                    continue

            await _broadcast_state(current_room, event=event_name, message=extra_message)

            if current_room.game_type == "minesweeper" and current_room.game.pending_bonus_player:
                await _send_bonus_prompt(current_room)

            if current_room.game.status == "finished":
                await _broadcast_game_over(current_room)

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected player=%s", player_id)
    except Exception:
        logger.exception("Unhandled error in websocket endpoint")
    finally:
        if player_id is None:
            return

        disconnect_room = room_manager.get_room_by_player(player_id)
        if disconnect_room is None:
            return

        async with disconnect_room.lock:
            room_after_remove, _, _ = room_manager.remove_player(player_id)

        if room_after_remove is None:
            return

        if room_after_remove.game is not None and room_after_remove.game.end_reason == "opponent_disconnected":
            await _broadcast_state(
                room_after_remove,
                event="opponent_disconnected",
                message="Соперник отключился. Игра завершена.",
            )
            await _broadcast_game_over(room_after_remove)
        elif room_after_remove.game is None:
            await _broadcast_waiting(room_after_remove)


def _handle_player_message(room: GameRoom, player_id: str, payload: dict, msg_type: str) -> tuple[str, Optional[str]]:
    """Apply one incoming player message to room game state."""
    if room.game is None:
        raise GameError("Игра в комнате еще не началась.")

    if room.game_type == "minesweeper":
        return _handle_minesweeper_message(room, player_id, payload, msg_type)

    if room.game_type == "checkers":
        return _handle_checkers_message(room, player_id, payload, msg_type)

    raise GameError("Неизвестный тип игры в комнате.")


def _handle_minesweeper_message(
    room: GameRoom,
    player_id: str,
    payload: dict,
    msg_type: str,
) -> tuple[str, Optional[str]]:
    game = room.game

    if msg_type == "action":
        action = payload.get("action")
        x, y = _extract_coords(payload)

        if action == "open":
            result = game.open_cell(player_id, x, y)
            logger.info(
                "Room %s | minesweeper | player %s opened (%d,%d) | opened_cells=%d mine_hit=%s bonus=%s",
                room.id,
                player_id,
                x,
                y,
                result["opened_cells"],
                result["mine_hit"],
                result["bonus_triggered"],
            )
            if result["mine_hit"]:
                return "open", "Игрок открыл мину."
            if result["bonus_triggered"]:
                return "open", "Открыта бонусная клетка. Выберите бонус."
            return "open", None

        if action == "toggle_flag":
            game.toggle_flag(player_id, x, y)
            logger.info("Room %s | minesweeper | player %s toggled flag at (%d,%d)", room.id, player_id, x, y)
            return "toggle_flag", None

        raise GameError("Неизвестный тип действия.")

    if msg_type == "bonus_choice":
        choice = payload.get("choice")

        if choice == "extra_turn":
            game.apply_bonus_choice(player_id, choice=choice)
            logger.info("Room %s | minesweeper | player %s chose bonus extra_turn", room.id, player_id)
            return "bonus_choice", "Дополнительный ход активирован."

        if choice == "remove_opponent_flag":
            x, y = _extract_coords(payload)
            game.apply_bonus_choice(player_id, choice=choice, x=x, y=y)
            logger.info(
                "Room %s | minesweeper | player %s chose bonus remove_opponent_flag at (%d,%d)",
                room.id,
                player_id,
                x,
                y,
            )
            return "bonus_choice", "Флаг соперника удален."

        raise GameError("Неизвестный бонусный выбор.")

    raise GameError("Неизвестный тип сообщения.")


def _handle_checkers_message(
    room: GameRoom,
    player_id: str,
    payload: dict,
    msg_type: str,
) -> tuple[str, Optional[str]]:
    if msg_type != "action":
        raise CheckersError("Для шашек поддерживается только type=action.")

    action = payload.get("action")
    if action != "move":
        raise CheckersError("Для шашек поддерживается только action=move.")

    game = room.game
    from_x = int(payload["from_x"])
    from_y = int(payload["from_y"])
    to_x = int(payload["to_x"])
    to_y = int(payload["to_y"])

    result = game.move_piece(player_id, from_x, from_y, to_x, to_y)
    logger.info(
        "Room %s | checkers | player %s moved (%d,%d)->(%d,%d) | capture=%s promoted=%s continue=%s",
        room.id,
        player_id,
        from_x,
        from_y,
        to_x,
        to_y,
        result["capture"],
        result["promoted"],
        result["must_continue_capture"],
    )

    if result["must_continue_capture"]:
        return "move", "Взятие выполнено. Нужно продолжить серию этой же шашкой."
    if result["promoted"]:
        return "move", "Шашка стала дамкой."
    if result["capture"]:
        return "move", "Взятие выполнено."
    return "move", None


def _extract_coords(payload: dict) -> tuple[int, int]:
    x = int(payload["x"])
    y = int(payload["y"])
    return x, y


async def _broadcast_waiting(room: GameRoom) -> None:
    payload = {
        "type": "waiting",
        "room_id": room.id,
        "game_type": room.game_type,
        "players_in_room": len(room.player_order),
        "message": "Ожидание второго игрока...",
    }
    await _broadcast_same(room, payload)


async def _broadcast_state(room: GameRoom, event: str, message: Optional[str] = None) -> None:
    if room.game is None:
        return

    state = room.game.get_public_state(room.id, room_manager.get_players_meta(room))
    for pid in room.player_order:
        session = room.players.get(pid)
        if session is None or not session.connected:
            continue
        await _safe_send(
            session.websocket,
            {
                "type": "state",
                "event": event,
                "message": message,
                "you": pid,
                "state": state,
            },
        )


async def _send_bonus_prompt(room: GameRoom) -> None:
    if room.game_type != "minesweeper":
        return
    if room.game is None or room.game.pending_bonus_player is None:
        return

    target_id = room.game.pending_bonus_player
    session = room.players.get(target_id)
    if session is None or not session.connected:
        return

    await _safe_send(
        session.websocket,
        {
            "type": "bonus_required",
            "message": "Выберите бонус: дополнительный ход или удаление флага соперника.",
            "can_remove_flag": room.game.pending_bonus_can_remove_flag,
        },
    )


async def _broadcast_game_over(room: GameRoom) -> None:
    if room.game is None or room.game.status != "finished":
        return

    state = room.game.get_public_state(room.id, room_manager.get_players_meta(room))
    payload = {
        "type": "game_over",
        "reason": room.game.end_reason,
        "winner": room.game.winner,
        "state": state,
    }
    await _broadcast_same(room, payload)


async def _broadcast_same(room: GameRoom, payload: dict) -> None:
    for pid in room.player_order:
        session = room.players.get(pid)
        if session is None or not session.connected:
            continue
        await _safe_send(session.websocket, payload)


async def _safe_send(websocket: WebSocket, payload: dict) -> None:
    try:
        await websocket.send_json(payload)
    except Exception:
        logger.warning("Failed to send message: %s", payload.get("type"))
