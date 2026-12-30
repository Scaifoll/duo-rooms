const boardEl = document.getElementById("board");
const statusLineEl = document.getElementById("status-line");
const turnLineEl = document.getElementById("turn-line");
const gameLineEl = document.getElementById("game-line");
const scoreListEl = document.getElementById("score-list");

const connectBtn = document.getElementById("connect-btn");
const nameInput = document.getElementById("name-input");
const gameSelect = document.getElementById("game-select");

const bonusPanelEl = document.getElementById("bonus-panel");
const bonusExtraBtn = document.getElementById("bonus-extra");
const bonusRemoveBtn = document.getElementById("bonus-remove");
const bonusHintEl = document.getElementById("bonus-hint");

let socket = null;
let myId = null;
let currentState = null;
let currentGameType = gameSelect.value;

let waitingBonusChoice = false;
let bonusRemoveMode = false;
let canRemoveOpponentFlag = false;

let selectedChecker = null;

connectBtn.addEventListener("click", connect);
gameSelect.addEventListener("change", onGameTypeChanged);
bonusExtraBtn.addEventListener("click", chooseExtraTurn);
bonusRemoveBtn.addEventListener("click", chooseRemoveFlag);

renderLobbyBoardPreview();

function connect() {
    if (socket && socket.readyState === WebSocket.OPEN) {
        return;
    }

    const playerName = nameInput.value.trim() || `Player-${Math.floor(Math.random() * 1000)}`;
    currentGameType = gameSelect.value;

    const wsProtocol = window.location.protocol === "https:" ? "wss" : "ws";
    const wsUrl = `${wsProtocol}://${window.location.host}/ws`;

    socket = new WebSocket(wsUrl);

    socket.addEventListener("open", () => {
        setStatus("Соединение установлено.");
        socket.send(JSON.stringify({ type: "join", name: playerName, game_type: currentGameType }));
        connectBtn.disabled = true;
        nameInput.disabled = true;
        gameSelect.disabled = true;
    });

    socket.addEventListener("message", (event) => {
        try {
            const message = JSON.parse(event.data);
            handleServerMessage(message);
        } catch (_err) {
            setStatus("Ошибка: получен некорректный JSON от сервера.");
        }
    });

    socket.addEventListener("close", () => {
        setStatus("Соединение закрыто.");
        connectBtn.disabled = false;
        nameInput.disabled = false;
        gameSelect.disabled = false;
        currentState = null;
        selectedChecker = null;
        waitingBonusChoice = false;
        bonusRemoveMode = false;
        hideBonusPanel();
        scoreListEl.innerHTML = "";
        turnLineEl.textContent = "Ход: -";
        gameLineEl.textContent = "Статус: ожидание подключения";
        renderLobbyBoardPreview();
    });

    socket.addEventListener("error", () => {
        setStatus("Ошибка WebSocket.");
    });
}

function handleServerMessage(message) {
    const type = message.type;

    if (type === "welcome") {
        myId = message.player_id;
        if (message.game_type) {
            currentGameType = message.game_type;
            gameSelect.value = currentGameType;
        }
        setStatus(message.message || "Подключено к серверу.");
        return;
    }

    if (type === "waiting") {
        currentGameType = message.game_type || currentGameType;
        gameLineEl.textContent = `Статус: ${message.message || "ожидание"}`;
        setStatus(`Комната ${message.room_id} (${gameName(currentGameType)}): ${message.players_in_room}/2 игроков.`);
        renderLobbyBoardPreview();
        return;
    }

    if (type === "state") {
        if (message.you) {
            myId = message.you;
        }
        currentState = message.state;
        currentGameType = currentState.game_type;
        gameSelect.value = currentGameType;

        setupModeSpecificState();

        if (message.message) {
            setStatus(message.message);
        }

        renderFullState();
        return;
    }

    if (type === "bonus_required") {
        waitingBonusChoice = true;
        canRemoveOpponentFlag = Boolean(message.can_remove_flag);
        showBonusPanel();
        setStatus(message.message || "Выберите бонусное действие.");
        return;
    }

    if (type === "game_over") {
        currentState = message.state || currentState;
        currentGameType = currentState.game_type;

        waitingBonusChoice = false;
        bonusRemoveMode = false;
        selectedChecker = null;

        hideBonusPanel();
        renderFullState();
        setStatus("Игра завершена.");
        return;
    }

    if (type === "error") {
        setStatus(`Ошибка: ${message.message}`);
    }
}

function setupModeSpecificState() {
    if (!currentState) {
        return;
    }

    if (currentState.game_type === "minesweeper") {
        const pendingBonus = currentState.pending_bonus;
        waitingBonusChoice = Boolean(pendingBonus && pendingBonus.player_id === myId);
        canRemoveOpponentFlag = Boolean(waitingBonusChoice && pendingBonus.can_remove_flag);

        if (waitingBonusChoice) {
            showBonusPanel();
        } else {
            hideBonusPanel();
        }

        selectedChecker = null;
        return;
    }

    waitingBonusChoice = false;
    bonusRemoveMode = false;
    hideBonusPanel();

    if (currentState.game_type === "checkers") {
        if (currentState.forced_piece && isMyTurn()) {
            selectedChecker = {
                x: currentState.forced_piece.x,
                y: currentState.forced_piece.y,
            };
        } else if (!isMyTurn()) {
            selectedChecker = null;
        }
    }
}

function onGameTypeChanged() {
    if (socket && socket.readyState === WebSocket.OPEN) {
        return;
    }
    currentGameType = gameSelect.value;
    renderLobbyBoardPreview();
}

function renderLobbyBoardPreview() {
    if (currentState) {
        return;
    }

    if (currentGameType === "checkers") {
        boardEl.className = "board checkers";
        boardEl.innerHTML = "";

        for (let y = 0; y < 8; y += 1) {
            for (let x = 0; x < 8; x += 1) {
                const cell = document.createElement("button");
                cell.className = `cell checker-cell ${(x + y) % 2 === 1 ? "dark" : "light"}`;
                cell.disabled = true;
                boardEl.appendChild(cell);
            }
        }
        return;
    }

    boardEl.className = "board minesweeper";
    boardEl.innerHTML = "";

    for (let y = 0; y < 12; y += 1) {
        for (let x = 0; x < 12; x += 1) {
            const cell = document.createElement("button");
            cell.className = "cell mines-cell closed";
            cell.disabled = true;
            boardEl.appendChild(cell);
        }
    }
}

function renderFullState() {
    if (!currentState) {
        return;
    }

    renderScores();
    renderTurnAndStatus();

    if (currentState.game_type === "checkers") {
        renderCheckersBoard();
        return;
    }

    renderMinesweeperBoard();
}

function renderScores() {
    scoreListEl.innerHTML = "";

    const winnerId = currentState.winner;
    for (const player of currentState.players) {
        const li = document.createElement("li");
        const meTag = player.id === myId ? " (вы)" : "";
        const onlineTag = player.connected ? "online" : "offline";

        if (currentState.game_type === "checkers") {
            const colorName = player.color === "white" ? "белые" : "чёрные";
            li.textContent = `${player.name}${meTag}: ${colorName}, фишек ${player.pieces_left} (${onlineTag})`;
        } else {
            const deadTag = player.dead ? ", погиб" : "";
            li.textContent = `${player.name}${meTag}: ${player.score} (${onlineTag}${deadTag})`;
        }

        if (player.id === myId) {
            li.classList.add("me");
        }
        if (winnerId && winnerId === player.id) {
            li.classList.add("winner");
        }

        scoreListEl.appendChild(li);
    }
}

function renderTurnAndStatus() {
    const currentTurnId = currentState.current_turn;
    const turnPlayer = getPlayer(currentTurnId);

    turnLineEl.textContent = `Ход: ${turnPlayer ? turnPlayer.name : "-"}`;

    if (currentState.status === "active") {
        gameLineEl.textContent = `Статус: игра идет (${gameName(currentState.game_type)})`;
        return;
    }

    const reasonText = reasonToText(currentState.end_reason, currentState.game_type);
    if (currentState.winner) {
        const winner = getPlayer(currentState.winner);
        gameLineEl.textContent = `Статус: завершена (${reasonText}). Победитель: ${winner ? winner.name : "-"}`;
    } else {
        gameLineEl.textContent = `Статус: завершена (${reasonText}). Ничья.`;
    }
}

function renderMinesweeperBoard() {
    boardEl.className = "board minesweeper";
    boardEl.innerHTML = "";

    for (let y = 0; y < 12; y += 1) {
        for (let x = 0; x < 12; x += 1) {
            const btn = document.createElement("button");
            const cell = currentState.board[y][x];

            btn.className = "cell mines-cell";
            btn.dataset.x = String(x);
            btn.dataset.y = String(y);
            btn.addEventListener("click", onMinesLeftClick);
            btn.addEventListener("contextmenu", onMinesRightClick);

            if (cell.opened) {
                btn.classList.add("opened");

                if (cell.mine) {
                    btn.textContent = "*";
                    btn.classList.add("mine");
                    if (cell.exploded) {
                        btn.classList.add("exploded");
                    }
                } else if (cell.bonus) {
                    btn.textContent = "B";
                    btn.classList.add("bonus");
                } else if (cell.adjacent > 0) {
                    btn.textContent = String(cell.adjacent);
                    btn.classList.add(`n${cell.adjacent}`);
                }
            } else {
                btn.classList.add("closed");

                if (cell.flag_by) {
                    btn.textContent = "F";
                    if (cell.flag_by === myId) {
                        btn.classList.add("flag-self");
                    } else {
                        btn.classList.add("flag-opponent");
                        if (bonusRemoveMode) {
                            btn.classList.add("removable");
                        }
                    }
                } else if (cell.mine && currentState.status === "finished") {
                    btn.textContent = "*";
                    btn.classList.add("mine");
                }
            }

            boardEl.appendChild(btn);
        }
    }
}

function renderCheckersBoard() {
    boardEl.className = "board checkers";
    boardEl.innerHTML = "";

    for (let y = 0; y < 8; y += 1) {
        for (let x = 0; x < 8; x += 1) {
            const cellData = currentState.board[y][x];
            const btn = document.createElement("button");
            btn.className = `cell checker-cell ${cellData.dark ? "dark" : "light"}`;
            btn.dataset.x = String(x);
            btn.dataset.y = String(y);
            btn.addEventListener("click", onCheckersCellClick);

            if (selectedChecker && selectedChecker.x === x && selectedChecker.y === y) {
                btn.classList.add("selected");
            }

            if (cellData.piece) {
                const piece = document.createElement("div");
                piece.className = `checker-piece ${cellData.piece.color}`;
                if (cellData.piece.king) {
                    piece.classList.add("king");
                }
                btn.appendChild(piece);
            }

            boardEl.appendChild(btn);
        }
    }
}

function onMinesLeftClick(event) {
    if (!currentState || currentState.status !== "active" || currentState.game_type !== "minesweeper") {
        return;
    }

    const x = Number(event.currentTarget.dataset.x);
    const y = Number(event.currentTarget.dataset.y);

    if (!isMyTurn()) {
        setStatus("Сейчас ход соперника.");
        return;
    }

    if (waitingBonusChoice) {
        if (!bonusRemoveMode) {
            setStatus("Выберите действие бонуса в панели ниже.");
            return;
        }

        if (!isOpponentFlagCell(x, y)) {
            setStatus("Выберите клетку с флагом соперника.");
            return;
        }

        send({
            type: "bonus_choice",
            choice: "remove_opponent_flag",
            x,
            y,
        });
        bonusRemoveMode = false;
        bonusHintEl.textContent = "";
        return;
    }

    send({
        type: "action",
        action: "open",
        x,
        y,
    });
}

function onMinesRightClick(event) {
    event.preventDefault();

    if (!currentState || currentState.status !== "active" || currentState.game_type !== "minesweeper") {
        return;
    }

    if (!isMyTurn()) {
        setStatus("Сейчас ход соперника.");
        return;
    }

    if (waitingBonusChoice) {
        setStatus("Сначала завершите бонусное действие.");
        return;
    }

    const x = Number(event.currentTarget.dataset.x);
    const y = Number(event.currentTarget.dataset.y);

    send({
        type: "action",
        action: "toggle_flag",
        x,
        y,
    });
}

function onCheckersCellClick(event) {
    if (!currentState || currentState.status !== "active" || currentState.game_type !== "checkers") {
        return;
    }

    if (!isMyTurn()) {
        setStatus("Сейчас ход соперника.");
        return;
    }

    const x = Number(event.currentTarget.dataset.x);
    const y = Number(event.currentTarget.dataset.y);
    const cellData = currentState.board[y][x];

    if (selectedChecker) {
        if (selectedChecker.x === x && selectedChecker.y === y) {
            selectedChecker = null;
            renderCheckersBoard();
            return;
        }

        send({
            type: "action",
            action: "move",
            from_x: selectedChecker.x,
            from_y: selectedChecker.y,
            to_x: x,
            to_y: y,
        });
        return;
    }

    if (!cellData.piece || cellData.piece.owner_id !== myId) {
        setStatus("Выберите свою шашку.");
        return;
    }

    if (currentState.forced_piece) {
        if (currentState.forced_piece.x !== x || currentState.forced_piece.y !== y) {
            setStatus("Нужно продолжить серию взятий указанной шашкой.");
            return;
        }
    }

    selectedChecker = { x, y };
    setStatus("Шашка выбрана. Кликните по клетке назначения.");
    renderCheckersBoard();
}

function chooseExtraTurn() {
    if (!waitingBonusChoice || currentGameType !== "minesweeper") {
        return;
    }

    bonusRemoveMode = false;
    bonusHintEl.textContent = "";
    send({ type: "bonus_choice", choice: "extra_turn" });
}

function chooseRemoveFlag() {
    if (!waitingBonusChoice || currentGameType !== "minesweeper") {
        return;
    }

    if (!canRemoveOpponentFlag) {
        setStatus("У соперника нет флагов для удаления.");
        return;
    }

    bonusRemoveMode = true;
    bonusHintEl.textContent = "Кликните по клетке с флагом соперника на поле.";
}

function showBonusPanel() {
    bonusPanelEl.classList.remove("hidden");
    bonusRemoveBtn.disabled = !canRemoveOpponentFlag;
}

function hideBonusPanel() {
    bonusPanelEl.classList.add("hidden");
    bonusHintEl.textContent = "";
    bonusRemoveMode = false;
}

function isMyTurn() {
    return currentState && currentState.current_turn === myId;
}

function isOpponentFlagCell(x, y) {
    const cell = currentState.board[y][x];
    return Boolean(cell.flag_by && cell.flag_by !== myId);
}

function getPlayer(playerId) {
    if (!currentState || !playerId) {
        return null;
    }
    return currentState.players.find((p) => p.id === playerId) || null;
}

function reasonToText(reason, gameType) {
    if (gameType === "checkers") {
        if (reason === "opponent_no_pieces") {
            return "у соперника не осталось шашек";
        }
        if (reason === "opponent_no_moves") {
            return "у соперника нет ходов";
        }
        if (reason === "opponent_disconnected") {
            return "соперник отключился";
        }
        return "причина неизвестна";
    }

    if (reason === "mine_hit") {
        return "найдена мина";
    }
    if (reason === "all_safe_opened") {
        return "открыты все безопасные клетки";
    }
    if (reason === "opponent_disconnected") {
        return "соперник отключился";
    }
    return "причина неизвестна";
}

function gameName(gameType) {
    return gameType === "checkers" ? "Шашки" : "Сапёр";
}

function setStatus(text) {
    statusLineEl.textContent = text;
}

function send(payload) {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
        setStatus("Нет активного соединения с сервером.");
        return;
    }
    socket.send(JSON.stringify(payload));
}
