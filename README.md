# Duo Rooms

Play checkers or competitive Minesweeper in two browser tabs. FastAPI pairs players over WebSockets and validates each move.

[![Checks](https://github.com/Scaifoll/duo-rooms/actions/workflows/check.yml/badge.svg)](https://github.com/Scaifoll/duo-rooms/actions/workflows/check.yml)

## One match, two clients

Start the server below and open **http://127.0.0.1:8000** in two tabs. Choose the same game, enter different names and select **Подключиться**. The first player waits until the second joins. The interface is in Russian.

```mermaid
sequenceDiagram
    participant A as Player A
    participant S as Room manager
    participant B as Player B
    A->>S: join · checkers
    S-->>A: welcome + waiting
    B->>S: join · checkers
    S-->>B: welcome
    S-->>A: state · game_started
    S-->>B: state · game_started
    A->>S: move
    S-->>A: state or error
```

[Matchmaking](server/room_manager.py) keeps a waiting room per game type. [The WebSocket endpoint](server/main.py) serializes actions with a per-room lock. [Checkers](server/checkers_logic.py) and [Minesweeper](server/game_logic.py) keep their own rules. A Minesweeper bonus can grant another turn or remove an opponent’s flag.

Rooms live in memory. Run one worker. Restarting clears matches and losing a connection ends the round. The [integration tests](test_rooms.py) open two sockets per game without a browser.

## Local setup

Use Python 3.12 from the repository root in an activated virtual environment.

```sh
python -m pip install -r requirements.txt
python -m unittest -v
python -m uvicorn server.main:app
```
