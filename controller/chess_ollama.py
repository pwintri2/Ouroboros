"""Ollama-backed chess move selection for the cockpit chess board.

The chess rules stay in the client-side board implementation. This backend
only asks a local Ollama model to pick one move from an already validated list
of legal UCI moves, then verifies that the answer is still inside that list.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from pydantic import BaseModel


UCI_MOVE_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")
UCI_TOKEN_RE = re.compile(r"\b([a-h][1-8][a-h][1-8][qrbnQRBN]?)\b")
MAX_LEGAL_MOVES = 256
MAX_HISTORY_MOVES = 80
MAX_RAW_RESPONSE = 500


class ChessMoveRequest(BaseModel):
    fen: str
    legal_moves: list[str]
    model: str | None = None
    side: str | None = None
    move_history: list[str] | None = None


def normalized_legal_moves(moves: Iterable[Any]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for move in moves:
        text = str(move or "").strip().lower()
        if not UCI_MOVE_RE.fullmatch(text) or text in seen:
            continue
        normalized.append(text)
        seen.add(text)
        if len(normalized) >= MAX_LEGAL_MOVES:
            break
    return normalized


def extract_uci_move(raw_response: Any, legal_moves: Iterable[str]) -> str:
    legal = set(normalized_legal_moves(legal_moves))
    if not legal:
        return ""
    text = str(raw_response or "").strip()
    if not text:
        return ""

    candidates: list[str] = []
    try:
        parsed = json.loads(_strip_json_fence(text))
    except Exception:
        parsed = None
    if isinstance(parsed, dict):
        for key in ("move", "uci", "best_move", "bestMove"):
            value = parsed.get(key)
            if isinstance(value, str):
                candidates.append(value)
    elif isinstance(parsed, str):
        candidates.append(parsed)

    candidates.append(text)
    candidates.extend(match.group(1) for match in UCI_TOKEN_RE.finditer(text))
    for candidate in candidates:
        move = str(candidate or "").strip().lower()
        if move in legal:
            return move
    return ""


def choose_ollama_chess_move(ollama_client: Any, request: ChessMoveRequest) -> dict[str, Any]:
    legal = normalized_legal_moves(request.legal_moves)
    if not legal:
        return {
            "status": "no_legal_moves",
            "move": "",
            "model": request.model or "",
            "legal_move_count": 0,
            "fake_success": False,
        }

    system_prompt = (
        "You are a local chess move selector. Choose exactly one move from the legal UCI move list. "
        "Return JSON only, with this shape: {\"move\":\"e2e4\"}. Do not explain."
    )
    prompt = _build_chess_prompt(request, legal)
    raw_response = ""
    try:
        raw_response = str(
            ollama_client.chat(
                prompt,
                model=request.model or None,
                system_prompt=system_prompt,
                history=[],
            )
            or ""
        )
    except Exception as exc:
        raw_response = f"OLLAMA_CHESS_ERROR: {type(exc).__name__}: {exc}"

    selected = extract_uci_move(raw_response, legal)
    if selected:
        return {
            "status": "success",
            "move": selected,
            "model": request.model or "",
            "legal_move_count": len(legal),
            "raw_response": raw_response[:MAX_RAW_RESPONSE],
            "fake_success": False,
        }

    return {
        "status": "fallback",
        "move": legal[0],
        "model": request.model or "",
        "legal_move_count": len(legal),
        "reason": "ollama_returned_no_legal_move",
        "raw_response": raw_response[:MAX_RAW_RESPONSE],
        "fake_success": False,
    }


def init_chess_routes(app: Any, *, ollama_client: Any) -> None:
    @app.post("/api/ouroboros/chess/move")
    async def ouroboros_chess_move(req: ChessMoveRequest) -> dict[str, Any]:
        return choose_ollama_chess_move(ollama_client, req)


def _strip_json_fence(text: str) -> str:
    clean = text.strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```(?:json)?\s*", "", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\s*```$", "", clean)
    return clean.strip()


def _build_chess_prompt(request: ChessMoveRequest, legal_moves: list[str]) -> str:
    history = [str(move) for move in (request.move_history or []) if str(move).strip()]
    history_tail = history[-MAX_HISTORY_MOVES:]
    side = str(request.side or "side to move").strip() or "side to move"
    return "\n".join(
        [
            f"FEN: {str(request.fen or '').strip()}",
            f"Side: {side}",
            f"Move history: {' '.join(history_tail) if history_tail else '(none)'}",
            f"Legal UCI moves ({len(legal_moves)}): {', '.join(legal_moves)}",
            "Pick one legal move now.",
        ]
    )
