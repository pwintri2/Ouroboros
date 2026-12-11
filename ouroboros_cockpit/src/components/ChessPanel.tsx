import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bot, RefreshCw, RotateCcw, Undo2 } from "lucide-react";
import {
  applyChessMove,
  createInitialChessGame,
  gameStatus,
  legalMoves,
  legalMovesFrom,
  materialSummary,
  moveToUci,
  pieceLetter,
  replayUciMoves,
  sideLabel,
  squareName,
  toFen,
  type ChessGame,
  type Color,
} from "../chess";

type ApiRequestInit = RequestInit & { timeoutMs?: number };
type ApiFn = <T,>(path: string, init?: ApiRequestInit) => Promise<T>;

type ChessPanelProps = {
  api: ApiFn;
  localModels: string[];
  model: string;
  onModelChange: (model: string) => void;
};

type ChessMoveResponse = {
  status?: string;
  move?: string;
  model?: string;
  legal_move_count?: number;
  reason?: string;
  raw_response?: string;
};

const CHESS_REQUEST_TIMEOUT_MS = 90_000;

export function ChessPanel({ api, localModels, model, onModelChange }: ChessPanelProps) {
  const [game, setGame] = useState<ChessGame>(() => createInitialChessGame());
  const [humanSide, setHumanSide] = useState<Color>("w");
  const [selected, setSelected] = useState<number | null>(null);
  const [thinking, setThinking] = useState(false);
  const [notice, setNotice] = useState("");
  const [lastRequestedFen, setLastRequestedFen] = useState("");
  const activeFenRef = useRef(toFen(game));
  const status = useMemo(() => gameStatus(game), [game]);
  const legal = useMemo(() => legalMoves(game), [game]);
  const selectedMoves = useMemo(() => (selected === null ? [] : legalMovesFrom(game, selected)), [game, selected]);
  const selectedTargets = useMemo(() => new Set(selectedMoves.map((move) => move.to)), [selectedMoves]);
  const material = useMemo(() => materialSummary(game), [game]);
  const modelOptions = localModels.length ? (localModels.includes(model) ? localModels : [model, ...localModels].filter(Boolean)) : [model].filter(Boolean);
  const modelSide = humanSide === "w" ? "b" : "w";
  const canMove = status.state === "playing" && game.turn === humanSide && !thinking;

  useEffect(() => {
    activeFenRef.current = toFen(game);
  }, [game]);

  useEffect(() => {
    if (localModels.length && model && !localModels.includes(model)) {
      onModelChange(localModels[0]);
    }
  }, [localModels, model, onModelChange]);

  const requestOllamaMove = useCallback(
    async (position: ChessGame) => {
      const fen = toFen(position);
      const moves = legalMoves(position).map(moveToUci);
      if (!moves.length) return;
      setThinking(true);
      setNotice("");
      try {
        const data = await api<ChessMoveResponse>("/api/ouroboros/chess/move", {
          method: "POST",
          timeoutMs: CHESS_REQUEST_TIMEOUT_MS,
          body: JSON.stringify({
            fen,
            legal_moves: moves,
            model,
            side: sideLabel(position.turn),
            move_history: position.history.map((item) => item.uci),
          }),
        });
        if (activeFenRef.current !== fen) return;
        const move = String(data.move || "").trim().toLowerCase();
        const applied = applyChessMove(position, move);
        if (!applied.ok || !applied.game) {
          setNotice(`Ollama gaf geen speelbare zet terug: ${move || data.status || "leeg"}`);
          return;
        }
        setGame(applied.game);
        setSelected(null);
        if (data.status === "fallback") {
          setNotice(`Fallback zet gespeeld: ${move}. ${data.reason ?? "Modelantwoord was niet legaal."}`);
        } else {
          setNotice("");
        }
      } catch (error) {
        if (activeFenRef.current === fen) {
          setNotice(error instanceof Error ? error.message : String(error));
        }
      } finally {
        if (activeFenRef.current === fen) setThinking(false);
      }
    },
    [api, model],
  );

  useEffect(() => {
    const fen = toFen(game);
    if (thinking || status.state !== "playing" || game.turn === humanSide || lastRequestedFen === fen) return;
    setLastRequestedFen(fen);
    void requestOllamaMove(game);
  }, [game, humanSide, thinking, lastRequestedFen, requestOllamaMove, status.state]);

  const resetGame = useCallback((side: Color = humanSide) => {
    setHumanSide(side);
    setGame(createInitialChessGame());
    setSelected(null);
    setNotice("");
    setThinking(false);
    setLastRequestedFen("");
  }, [humanSide]);

  const undoMove = useCallback(() => {
    const uciMoves = game.history.map((item) => item.uci);
    if (!uciMoves.length || thinking) return;
    const removeCount = game.turn === humanSide ? 2 : 1;
    const nextMoves = uciMoves.slice(0, Math.max(0, uciMoves.length - removeCount));
    setGame(replayUciMoves(nextMoves));
    setSelected(null);
    setNotice("");
    setLastRequestedFen("");
  }, [game, humanSide, thinking]);

  const chooseSide = (side: Color) => {
    if (side !== humanSide) resetGame(side);
  };

  const playHumanMove = (from: number, to: number) => {
    const candidates = legalMovesFrom(game, from).filter((move) => move.to === to);
    const chosen = candidates.find((move) => move.promotion === "q") ?? candidates[0];
    if (!chosen) return false;
    const applied = applyChessMove(game, moveToUci(chosen));
    if (!applied.ok || !applied.game) return false;
    setGame(applied.game);
    setSelected(null);
    setNotice("");
    setLastRequestedFen("");
    return true;
  };

  const handleSquare = (index: number) => {
    if (!canMove) return;
    const piece = game.board[index];
    if (selected === null) {
      if (piece?.color === humanSide) setSelected(index);
      return;
    }
    if (selected === index) {
      setSelected(null);
      return;
    }
    if (piece?.color === humanSide) {
      setSelected(index);
      return;
    }
    if (!playHumanMove(selected, index)) {
      setSelected(null);
    }
  };

  const displaySquares = useMemo(() => {
    const squares = Array.from({ length: 64 }, (_, index) => index);
    return humanSide === "w" ? squares : squares.reverse();
  }, [humanSide]);

  return (
    <section className="panel chess-panel" style={{ gridColumn: "1 / -1" }}>
      <div className="chess-toolbar">
        <div className="chess-model-select">
          <Bot size={15} />
          <select value={model} onChange={(event) => onModelChange(event.target.value)}>
            {modelOptions.map((item) => (
              <option key={item} value={item}>{item}</option>
            ))}
          </select>
        </div>
        <div className="chess-segmented" role="group" aria-label="Kleur">
          <button type="button" className={humanSide === "w" ? "active" : ""} onClick={() => chooseSide("w")}>Wit</button>
          <button type="button" className={humanSide === "b" ? "active" : ""} onClick={() => chooseSide("b")}>Zwart</button>
        </div>
        <button type="button" onClick={() => resetGame(humanSide)}>
          <RotateCcw size={15} /> Nieuw
        </button>
        <button type="button" onClick={undoMove} disabled={!game.history.length || thinking}>
          <Undo2 size={15} /> Terug
        </button>
      </div>

      <div className="chess-layout">
        <div className="chess-board-wrap">
          <div className="chess-status-line">
            <strong>{status.text}</strong>
            <span>{thinking ? "Ollama denkt" : `${sideLabel(humanSide)} vs ${sideLabel(modelSide)}`}</span>
          </div>
          <div className="chess-board" aria-label="Schaakbord">
            {displaySquares.map((index) => {
              const piece = game.board[index];
              const selectedSquare = selected === index;
              const targetSquare = selectedTargets.has(index);
              const light = (Math.floor(index / 8) + index % 8) % 2 === 0;
              return (
                <button
                  type="button"
                  key={index}
                  className={[
                    "chess-square",
                    light ? "light" : "dark",
                    selectedSquare ? "selected" : "",
                    targetSquare ? "target" : "",
                    piece ? `piece-${piece.color}` : "",
                  ].filter(Boolean).join(" ")}
                  onClick={() => handleSquare(index)}
                  aria-disabled={!canMove && !selectedSquare}
                  aria-label={piece ? `${sideLabel(piece.color)} ${pieceLetter(piece)} ${squareName(index)}` : squareName(index)}
                >
                  {piece && <span>{pieceLetter(piece)}</span>}
                  {targetSquare && <i />}
                </button>
              );
            })}
          </div>
          {notice && <div className="chess-notice">{notice}</div>}
        </div>

        <aside className="chess-side">
          <div className="chess-facts">
            <div>
              <span>Aan zet</span>
              <strong>{sideLabel(game.turn)}</strong>
            </div>
            <div>
              <span>Legaal</span>
              <strong>{status.legalMoveCount}</strong>
            </div>
            <div>
              <span>FEN</span>
              <strong>{toFen(game)}</strong>
            </div>
          </div>

          <div className="chess-material">
            <span>Materiaal</span>
            <strong>W {material.w.q}/{material.w.r}/{material.w.b}/{material.w.n}/{material.w.p}</strong>
            <strong>Z {material.b.q}/{material.b.r}/{material.b.b}/{material.b.n}/{material.b.p}</strong>
          </div>

          <div className="chess-moves">
            {game.history.length === 0 && <div className="empty-state">Nog geen zetten.</div>}
            {Array.from({ length: Math.ceil(game.history.length / 2) }, (_, row) => {
              const white = game.history[row * 2];
              const black = game.history[row * 2 + 1];
              return (
                <div className="chess-move-row" key={row}>
                  <em>{row + 1}</em>
                  <span>{white ? `${white.label} ${white.uci}` : ""}</span>
                  <span>{black ? `${black.label} ${black.uci}` : ""}</span>
                </div>
              );
            })}
          </div>

          {thinking && (
            <div className="chess-thinking">
              <RefreshCw size={15} />
              <span>{model}</span>
            </div>
          )}
        </aside>
      </div>
    </section>
  );
}
