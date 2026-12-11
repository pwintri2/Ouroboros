export type Color = "w" | "b";
export type PieceType = "p" | "n" | "b" | "r" | "q" | "k";
export type PromotionPiece = "q" | "r" | "b" | "n";

export type Piece = {
  color: Color;
  type: PieceType;
};

export type ChessMove = {
  from: number;
  to: number;
  promotion?: PromotionPiece;
  castle?: "kingside" | "queenside";
  enPassant?: boolean;
};

export type MoveRecord = {
  color: Color;
  fen: string;
  label: string;
  uci: string;
};

export type ChessGame = {
  board: Array<Piece | null>;
  turn: Color;
  castling: {
    wK: boolean;
    wQ: boolean;
    bK: boolean;
    bQ: boolean;
  };
  enPassant: number | null;
  halfmove: number;
  fullmove: number;
  history: MoveRecord[];
};

export type ChessStatus = {
  state: "playing" | "checkmate" | "stalemate" | "draw";
  text: string;
  winner?: Color;
  inCheck: boolean;
  legalMoveCount: number;
};

const FILES = "abcdefgh";
const BACK_RANK: PieceType[] = ["r", "n", "b", "q", "k", "b", "n", "r"];
const PROMOTIONS: PromotionPiece[] = ["q", "r", "b", "n"];

export function createInitialChessGame(): ChessGame {
  const board: Array<Piece | null> = Array.from({ length: 64 }, () => null);
  for (let col = 0; col < 8; col += 1) {
    board[col] = { color: "b", type: BACK_RANK[col] };
    board[8 + col] = { color: "b", type: "p" };
    board[48 + col] = { color: "w", type: "p" };
    board[56 + col] = { color: "w", type: BACK_RANK[col] };
  }
  return {
    board,
    turn: "w",
    castling: { wK: true, wQ: true, bK: true, bQ: true },
    enPassant: null,
    halfmove: 0,
    fullmove: 1,
    history: [],
  };
}

export function replayUciMoves(moves: string[]): ChessGame {
  let game = createInitialChessGame();
  for (const move of moves) {
    const result = applyChessMove(game, move);
    if (!result.ok || !result.game) break;
    game = result.game;
  }
  return game;
}

export function legalMoves(game: ChessGame): ChessMove[] {
  return pseudoLegalMoves(game, game.turn).filter((move) => {
    const next = applyUnchecked(game, move);
    return !isInCheck(next.board, game.turn);
  });
}

export function legalMovesFrom(game: ChessGame, from: number): ChessMove[] {
  return legalMoves(game).filter((move) => move.from === from);
}

export function applyChessMove(game: ChessGame, uci: string): { ok: boolean; game?: ChessGame; move?: ChessMove; error?: string } {
  const requested = String(uci || "").trim().toLowerCase();
  const move = legalMoves(game).find((candidate) => moveToUci(candidate) === requested);
  if (!move) {
    return { ok: false, error: "illegal_move" };
  }
  const next = applyUnchecked(game, move);
  const record: MoveRecord = {
    color: game.turn,
    fen: toFen(next),
    label: describeMove(game, move),
    uci: moveToUci(move),
  };
  return { ok: true, game: { ...next, history: [...game.history, record] }, move };
}

export function moveToUci(move: ChessMove): string {
  return `${squareName(move.from)}${squareName(move.to)}${move.promotion ?? ""}`;
}

export function squareName(index: number): string {
  const row = rowOf(index);
  const col = colOf(index);
  return `${FILES[col]}${8 - row}`;
}

export function squareIndex(name: string): number {
  const clean = String(name || "").trim().toLowerCase();
  if (!/^[a-h][1-8]$/.test(clean)) return -1;
  const col = FILES.indexOf(clean[0]);
  const rank = Number(clean[1]);
  return (8 - rank) * 8 + col;
}

export function pieceLetter(piece: Piece | null): string {
  if (!piece) return "";
  const letters: Record<PieceType, string> = {
    k: "K",
    q: "Q",
    r: "R",
    b: "B",
    n: "N",
    p: "P",
  };
  return letters[piece.type];
}

export function sideLabel(color: Color): string {
  return color === "w" ? "Wit" : "Zwart";
}

export function opponent(color: Color): Color {
  return color === "w" ? "b" : "w";
}

export function toFen(game: ChessGame): string {
  const rows: string[] = [];
  for (let row = 0; row < 8; row += 1) {
    let empty = 0;
    let text = "";
    for (let col = 0; col < 8; col += 1) {
      const piece = game.board[indexOf(row, col)];
      if (!piece) {
        empty += 1;
        continue;
      }
      if (empty) {
        text += String(empty);
        empty = 0;
      }
      const letter = piece.type === "n" ? "n" : piece.type;
      text += piece.color === "w" ? letter.toUpperCase() : letter;
    }
    if (empty) text += String(empty);
    rows.push(text);
  }
  const castling =
    `${game.castling.wK ? "K" : ""}${game.castling.wQ ? "Q" : ""}${game.castling.bK ? "k" : ""}${game.castling.bQ ? "q" : ""}` || "-";
  const enPassant = game.enPassant === null ? "-" : squareName(game.enPassant);
  return `${rows.join("/")} ${game.turn} ${castling} ${enPassant} ${game.halfmove} ${game.fullmove}`;
}

export function gameStatus(game: ChessGame): ChessStatus {
  const moves = legalMoves(game);
  const inCheck = isInCheck(game.board, game.turn);
  if (moves.length === 0 && inCheck) {
    const winner = opponent(game.turn);
    return {
      state: "checkmate",
      text: `Schaakmat. ${sideLabel(winner)} wint.`,
      winner,
      inCheck,
      legalMoveCount: 0,
    };
  }
  if (moves.length === 0) {
    return { state: "stalemate", text: "Pat. Remise.", inCheck, legalMoveCount: 0 };
  }
  if (game.halfmove >= 100 || hasInsufficientMaterial(game.board)) {
    return { state: "draw", text: "Remise.", inCheck, legalMoveCount: moves.length };
  }
  return {
    state: "playing",
    text: inCheck ? `${sideLabel(game.turn)} staat schaak.` : `${sideLabel(game.turn)} aan zet.`,
    inCheck,
    legalMoveCount: moves.length,
  };
}

export function materialSummary(game: ChessGame): Record<Color, Record<PieceType, number>> {
  const summary: Record<Color, Record<PieceType, number>> = {
    w: { p: 0, n: 0, b: 0, r: 0, q: 0, k: 0 },
    b: { p: 0, n: 0, b: 0, r: 0, q: 0, k: 0 },
  };
  for (const piece of game.board) {
    if (piece) summary[piece.color][piece.type] += 1;
  }
  return summary;
}

function pseudoLegalMoves(game: ChessGame, color: Color): ChessMove[] {
  const moves: ChessMove[] = [];
  for (let from = 0; from < 64; from += 1) {
    const piece = game.board[from];
    if (!piece || piece.color !== color) continue;
    if (piece.type === "p") addPawnMoves(game, from, color, moves);
    if (piece.type === "n") addKnightMoves(game, from, color, moves);
    if (piece.type === "b") addSlidingMoves(game, from, color, moves, [[-1, -1], [-1, 1], [1, -1], [1, 1]]);
    if (piece.type === "r") addSlidingMoves(game, from, color, moves, [[-1, 0], [1, 0], [0, -1], [0, 1]]);
    if (piece.type === "q") {
      addSlidingMoves(game, from, color, moves, [[-1, -1], [-1, 1], [1, -1], [1, 1], [-1, 0], [1, 0], [0, -1], [0, 1]]);
    }
    if (piece.type === "k") addKingMoves(game, from, color, moves);
  }
  return moves;
}

function addPawnMoves(game: ChessGame, from: number, color: Color, moves: ChessMove[]) {
  const direction = color === "w" ? -1 : 1;
  const startRow = color === "w" ? 6 : 1;
  const promotionRow = color === "w" ? 0 : 7;
  const row = rowOf(from);
  const col = colOf(from);
  const one = indexOf(row + direction, col);
  if (one >= 0 && !game.board[one]) {
    addPawnTarget(moves, from, one, rowOf(one) === promotionRow);
    const two = indexOf(row + direction * 2, col);
    if (row === startRow && two >= 0 && !game.board[two]) {
      moves.push({ from, to: two });
    }
  }
  for (const dc of [-1, 1]) {
    const to = indexOf(row + direction, col + dc);
    if (to < 0) continue;
    const target = game.board[to];
    const enPassant = game.enPassant === to && !target;
    if ((target && target.color !== color) || enPassant) {
      addPawnTarget(moves, from, to, rowOf(to) === promotionRow, enPassant);
    }
  }
}

function addPawnTarget(moves: ChessMove[], from: number, to: number, promotion: boolean, enPassant = false) {
  if (!promotion) {
    moves.push({ from, to, enPassant });
    return;
  }
  for (const piece of PROMOTIONS) {
    moves.push({ from, to, promotion: piece, enPassant });
  }
}

function addKnightMoves(game: ChessGame, from: number, color: Color, moves: ChessMove[]) {
  const row = rowOf(from);
  const col = colOf(from);
  for (const [dr, dc] of [[-2, -1], [-2, 1], [-1, -2], [-1, 2], [1, -2], [1, 2], [2, -1], [2, 1]]) {
    const to = indexOf(row + dr, col + dc);
    if (to < 0) continue;
    const target = game.board[to];
    if (!target || target.color !== color) moves.push({ from, to });
  }
}

function addSlidingMoves(game: ChessGame, from: number, color: Color, moves: ChessMove[], directions: number[][]) {
  for (const [dr, dc] of directions) {
    let row = rowOf(from) + dr;
    let col = colOf(from) + dc;
    while (isInside(row, col)) {
      const to = indexOf(row, col);
      const target = game.board[to];
      if (!target) {
        moves.push({ from, to });
      } else {
        if (target.color !== color) moves.push({ from, to });
        break;
      }
      row += dr;
      col += dc;
    }
  }
}

function addKingMoves(game: ChessGame, from: number, color: Color, moves: ChessMove[]) {
  const row = rowOf(from);
  const col = colOf(from);
  for (let dr = -1; dr <= 1; dr += 1) {
    for (let dc = -1; dc <= 1; dc += 1) {
      if (dr === 0 && dc === 0) continue;
      const to = indexOf(row + dr, col + dc);
      if (to < 0) continue;
      const target = game.board[to];
      if (!target || target.color !== color) moves.push({ from, to });
    }
  }
  if (canCastle(game, color, "kingside")) moves.push({ from, to: color === "w" ? squareIndex("g1") : squareIndex("g8"), castle: "kingside" });
  if (canCastle(game, color, "queenside")) moves.push({ from, to: color === "w" ? squareIndex("c1") : squareIndex("c8"), castle: "queenside" });
}

function canCastle(game: ChessGame, color: Color, side: "kingside" | "queenside"): boolean {
  const row = color === "w" ? 7 : 0;
  const kingFrom = indexOf(row, 4);
  const rookFrom = side === "kingside" ? indexOf(row, 7) : indexOf(row, 0);
  const right =
    color === "w"
      ? side === "kingside"
        ? game.castling.wK
        : game.castling.wQ
      : side === "kingside"
        ? game.castling.bK
        : game.castling.bQ;
  const king = game.board[kingFrom];
  const rook = game.board[rookFrom];
  if (!right || !king || king.type !== "k" || king.color !== color || !rook || rook.type !== "r" || rook.color !== color) return false;
  if (isInCheck(game.board, color)) return false;

  const emptyCols = side === "kingside" ? [5, 6] : [1, 2, 3];
  if (emptyCols.some((col) => game.board[indexOf(row, col)])) return false;

  const passCols = side === "kingside" ? [5, 6] : [3, 2];
  return passCols.every((col) => !isSquareAttacked(game.board, indexOf(row, col), opponent(color)));
}

function applyUnchecked(game: ChessGame, move: ChessMove): ChessGame {
  const board = game.board.map((piece) => (piece ? { ...piece } : null));
  const piece = board[move.from];
  if (!piece) return { ...game, board };

  const captured = move.enPassant ? true : Boolean(board[move.to]);
  board[move.from] = null;
  if (move.enPassant) {
    const captureRow = rowOf(move.from);
    board[indexOf(captureRow, colOf(move.to))] = null;
  }
  if (move.castle === "kingside") {
    const row = piece.color === "w" ? 7 : 0;
    board[indexOf(row, 5)] = board[indexOf(row, 7)];
    board[indexOf(row, 7)] = null;
  }
  if (move.castle === "queenside") {
    const row = piece.color === "w" ? 7 : 0;
    board[indexOf(row, 3)] = board[indexOf(row, 0)];
    board[indexOf(row, 0)] = null;
  }
  board[move.to] = move.promotion ? { color: piece.color, type: move.promotion } : piece;

  const castling = { ...game.castling };
  updateCastlingRights(castling, piece, move.from, move.to);
  const enPassant =
    piece.type === "p" && Math.abs(rowOf(move.to) - rowOf(move.from)) === 2
      ? indexOf((rowOf(move.to) + rowOf(move.from)) / 2, colOf(move.from))
      : null;

  return {
    board,
    turn: opponent(game.turn),
    castling,
    enPassant,
    halfmove: piece.type === "p" || captured ? 0 : game.halfmove + 1,
    fullmove: game.turn === "b" ? game.fullmove + 1 : game.fullmove,
    history: game.history,
  };
}

function updateCastlingRights(castling: ChessGame["castling"], piece: Piece, from: number, to: number) {
  if (piece.type === "k" && piece.color === "w") {
    castling.wK = false;
    castling.wQ = false;
  }
  if (piece.type === "k" && piece.color === "b") {
    castling.bK = false;
    castling.bQ = false;
  }
  if (from === squareIndex("h1") || to === squareIndex("h1")) castling.wK = false;
  if (from === squareIndex("a1") || to === squareIndex("a1")) castling.wQ = false;
  if (from === squareIndex("h8") || to === squareIndex("h8")) castling.bK = false;
  if (from === squareIndex("a8") || to === squareIndex("a8")) castling.bQ = false;
}

function describeMove(game: ChessGame, move: ChessMove): string {
  const piece = game.board[move.from];
  if (!piece) return moveToUci(move);
  if (move.castle === "kingside") return appendCheckSuffix(game, move, "O-O");
  if (move.castle === "queenside") return appendCheckSuffix(game, move, "O-O-O");
  const target = game.board[move.to];
  const capture = Boolean(target || move.enPassant);
  if (piece.type === "p" && !capture) {
    const promotion = move.promotion ? `=${pieceLetter({ color: piece.color, type: move.promotion })}` : "";
    return appendCheckSuffix(game, move, `${squareName(move.to)}${promotion}`);
  }
  const piecePrefix = piece.type === "p" ? "" : pieceLetter(piece);
  const pawnCaptureFile = piece.type === "p" && capture ? FILES[colOf(move.from)] : "";
  const separator = capture ? "x" : "-";
  const promotion = move.promotion ? `=${pieceLetter({ color: piece.color, type: move.promotion })}` : "";
  return appendCheckSuffix(game, move, `${piecePrefix}${pawnCaptureFile}${separator}${squareName(move.to)}${promotion}`);
}

function appendCheckSuffix(game: ChessGame, move: ChessMove, label: string): string {
  const next = applyUnchecked(game, move);
  const checked = isInCheck(next.board, next.turn);
  if (!checked) return label;
  return legalMoves(next).length === 0 ? `${label}#` : `${label}+`;
}

function isInCheck(board: Array<Piece | null>, color: Color): boolean {
  const king = board.findIndex((piece) => piece?.color === color && piece.type === "k");
  return king >= 0 && isSquareAttacked(board, king, opponent(color));
}

function isSquareAttacked(board: Array<Piece | null>, square: number, byColor: Color): boolean {
  const row = rowOf(square);
  const col = colOf(square);
  const pawnRow = row + (byColor === "w" ? 1 : -1);
  for (const dc of [-1, 1]) {
    const idx = indexOf(pawnRow, col + dc);
    const piece = idx >= 0 ? board[idx] : null;
    if (piece?.color === byColor && piece.type === "p") return true;
  }
  for (const [dr, dc] of [[-2, -1], [-2, 1], [-1, -2], [-1, 2], [1, -2], [1, 2], [2, -1], [2, 1]]) {
    const idx = indexOf(row + dr, col + dc);
    const piece = idx >= 0 ? board[idx] : null;
    if (piece?.color === byColor && piece.type === "n") return true;
  }
  if (isAttackedBySlider(board, row, col, byColor, [[-1, -1], [-1, 1], [1, -1], [1, 1]], new Set<PieceType>(["b", "q"]))) return true;
  if (isAttackedBySlider(board, row, col, byColor, [[-1, 0], [1, 0], [0, -1], [0, 1]], new Set<PieceType>(["r", "q"]))) return true;
  for (let dr = -1; dr <= 1; dr += 1) {
    for (let dc = -1; dc <= 1; dc += 1) {
      if (dr === 0 && dc === 0) continue;
      const idx = indexOf(row + dr, col + dc);
      const piece = idx >= 0 ? board[idx] : null;
      if (piece?.color === byColor && piece.type === "k") return true;
    }
  }
  return false;
}

function isAttackedBySlider(
  board: Array<Piece | null>,
  row: number,
  col: number,
  byColor: Color,
  directions: number[][],
  attackers: Set<PieceType>,
): boolean {
  for (const [dr, dc] of directions) {
    let r = row + dr;
    let c = col + dc;
    while (isInside(r, c)) {
      const piece = board[indexOf(r, c)];
      if (piece) {
        if (piece.color === byColor && attackers.has(piece.type)) return true;
        break;
      }
      r += dr;
      c += dc;
    }
  }
  return false;
}

function hasInsufficientMaterial(board: Array<Piece | null>): boolean {
  const pieces = board.filter((piece): piece is Piece => piece !== null && piece.type !== "k");
  if (pieces.length === 0) return true;
  if (pieces.length === 1 && ["b", "n"].includes(pieces[0].type)) return true;
  return false;
}

function rowOf(index: number): number {
  return Math.floor(index / 8);
}

function colOf(index: number): number {
  return index % 8;
}

function indexOf(row: number, col: number): number {
  return isInside(row, col) ? row * 8 + col : -1;
}

function isInside(row: number, col: number): boolean {
  return row >= 0 && row < 8 && col >= 0 && col < 8;
}
