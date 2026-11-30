"""
Chess Trainer - offline, bots only (Stockfish), with an Elo rating system.

Setup:
  1. pip install python-chess
  2. Download Stockfish (your version, e.g. 19) from https://stockfishchess.org/download/
  3. Set STOCKFISH_PATH below to the executable (or put it in your PATH).
  4. python chess_trainer.py

Features: 8 bot levels (~600-3190 Elo), your own Elo rating (saved), hints,
undo-free "real game" feel, resign, and a post-game analysis that flags
blunders / mistakes / inaccuracies with the engine's better move.
"""
import json, os, threading
import tkinter as tk
from tkinter import messagebox
import chess, chess.engine

STOCKFISH_PATH = "stockfish"   # e.g. r"C:\stockfish\stockfish-windows-x86-64-avx2.exe"
HASH_MB = 64                   # Stockfish hash size
THREADS = 1
SAVE_FILE = os.path.join(os.path.expanduser("~"), ".chess_trainer.json")
K_FACTOR = 32
SQ = 64
PIECES = {"P": "♙", "N": "♘", "B": "♗", "R": "♖", "Q": "♕", "K": "♔",
          "p": "♟", "n": "♞", "b": "♝", "r": "♜", "q": "♛", "k": "♚"}
LEVELS = [600, 900, 1200, 1500, 1800, 2200, 2600, 3190]


def load_data():
    try:
        with open(SAVE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"rating": 1200, "games": 0, "history": []}


def save_data(d):
    with open(SAVE_FILE, "w") as f:
        json.dump(d, f)


def new_rating(r, opp, score):
    exp = 1 / (1 + 10 ** ((opp - r) / 400))
    return round(r + K_FACTOR * (score - exp))


class App:
    def __init__(self, root):
        self.root = root
        root.title("Chess Trainer")
        self.data = load_data()
        try:
            self.bot = self._start_engine()
            self.analyst = self._start_engine()
        except Exception as e:
            messagebox.showerror("Stockfish not found",
                                 f"Set STOCKFISH_PATH in the script.\n\n{e}")
            raise SystemExit

        self.board = chess.Board()
        self.sel = None
        self.hint = None
        self.busy = False
        self.over = True
        self.player = chess.WHITE
        self.bot_elo = tk.IntVar(value=1200)
        self.color_choice = tk.StringVar(value="White")

        top = tk.Frame(root)
        top.pack(fill="x", padx=6, pady=4)
        tk.Label(top, text="Bot Elo:").pack(side="left")
        tk.OptionMenu(top, self.bot_elo, *LEVELS).pack(side="left")
        tk.OptionMenu(top, self.color_choice, "White", "Black", "Random").pack(side="left")
        tk.Button(top, text="New game", command=self.new_game).pack(side="left", padx=4)
        tk.Button(top, text="Hint", command=self.show_hint).pack(side="left")
        tk.Button(top, text="Resign", command=self.resign).pack(side="left", padx=4)
        self.rating_lbl = tk.Label(top, font=("Arial", 11, "bold"))
        self.rating_lbl.pack(side="right")

        self.canvas = tk.Canvas(root, width=SQ * 8, height=SQ * 8)
        self.canvas.pack(padx=6)
        self.canvas.bind("<Button-1>", self.click)
        self.status = tk.Label(root, text="Press New game", anchor="w")
        self.status.pack(fill="x", padx=6, pady=4)
        self.update_rating_label()
        self.draw()
        root.protocol("WM_DELETE_WINDOW", self.close)

    # ---------- engines ----------
    def _start_engine(self):
        e = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
        opts = {}
        if "Hash" in e.options: opts["Hash"] = HASH_MB
        if "Threads" in e.options: opts["Threads"] = THREADS
        e.configure(opts)
        return e

    def configure_bot(self):
        elo = self.bot_elo.get()
        if elo >= 1320:
            self.bot.configure({"UCI_LimitStrength": True,
                                "UCI_Elo": min(elo, 3190), "Skill Level": 20})
            self.bot_limit = chess.engine.Limit(time=0.6)
        else:  # below Stockfish's min UCI_Elo: weak skill + shallow search
            self.bot.configure({"UCI_LimitStrength": False,
                                "Skill Level": 0 if elo <= 600 else 3})
            self.bot_limit = chess.engine.Limit(depth=1 if elo <= 600 else 2, time=0.1)

    # ---------- game flow ----------
    def new_game(self):
        self.configure_bot()
        self.board = chess.Board()
        self.sel = self.hint = None
        self.over = False
        c = self.color_choice.get()
        import random
        self.player = chess.WHITE if c == "White" else chess.BLACK if c == "Black" \
            else random.choice([chess.WHITE, chess.BLACK])
        self.set_status("Your move" if self.player == chess.WHITE else "Bot thinking...")
        self.draw()
        self.maybe_bot_move()

    def maybe_bot_move(self):
        if self.over or self.board.turn == self.player or self.board.is_game_over():
            self.check_end()
            return
        self.busy = True
        self.set_status("Bot thinking...")
        threading.Thread(target=self._bot_think, daemon=True).start()

    def _bot_think(self):
        try:
            mv = self.bot.play(self.board, self.bot_limit).move
        except Exception:
            mv = None
        self.root.after(0, lambda: self._bot_done(mv))

    def _bot_done(self, mv):
        self.busy = False
        if mv and not self.over:
            self.board.push(mv)
            self.hint = None
            self.set_status("Your move")
        self.draw()
        self.check_end()

    def click(self, ev):
        if self.over or self.busy or self.board.turn != self.player:
            return
        f, r = ev.x // SQ, ev.y // SQ
        if self.player == chess.WHITE:
            sq = chess.square(f, 7 - r)
        else:
            sq = chess.square(7 - f, r)
        p = self.board.piece_at(sq)
        if self.sel is None:
            if p and p.color == self.player:
                self.sel = sq
        else:
            mv = chess.Move(self.sel, sq)
            if self.board.piece_at(self.sel).piece_type == chess.PAWN and \
               chess.square_rank(sq) in (0, 7):
                mv.promotion = chess.QUEEN
            if mv in self.board.legal_moves:
                self.board.push(mv)
                self.sel = self.hint = None
                self.draw()
                self.maybe_bot_move()
                return
            self.sel = sq if p and p.color == self.player else None
        self.draw()

    def show_hint(self):
        if self.over or self.busy or self.board.turn != self.player:
            return
        self.set_status("Calculating hint...")
        def work():
            m = self.analyst.play(self.board, chess.engine.Limit(depth=14)).move
            self.root.after(0, lambda: self._hint_done(m))
        threading.Thread(target=work, daemon=True).start()

    def _hint_done(self, m):
        self.hint = m
        self.set_status("Hint shown (yellow squares)")
        self.draw()

    def resign(self):
        if not self.over and self.board.move_stack:
            self.finish(0.0, "You resigned.")

    def check_end(self):
        if self.over or not self.board.is_game_over():
            return
        res = self.board.result()
        if res == "1/2-1/2":
            score = 0.5
        else:
            score = 1.0 if (res == "1-0") == (self.player == chess.WHITE) else 0.0
        self.finish(score, f"Game over: {res}")

    def finish(self, score, msg):
        self.over = True
        old = self.data["rating"]
        new = new_rating(old, self.bot_elo.get(), score)
        self.data["rating"] = new
        self.data["games"] += 1
        self.data["history"].append({"bot": self.bot_elo.get(), "score": score, "rating": new})
        save_data(self.data)
        self.update_rating_label()
        self.set_status(f"{msg}  Elo {old} -> {new} ({new - old:+d})")
        if messagebox.askyesno("Game finished", f"{msg}\nElo {old} -> {new}\n\nAnalyze your game?"):
            self.analyze()

    # ---------- post-game analysis ----------
    def analyze(self):
        moves = list(self.board.move_stack)
        if not moves:
            return
        win = tk.Toplevel(self.root)
        win.title("Game analysis")
        txt = tk.Text(win, width=70, height=26)
        txt.pack(padx=6, pady=6)
        txt.insert("end", "Analyzing...\n")
        player, start = self.player, chess.Board()

        def work():
            b = chess.Board()
            evs, best = [], []
            def ev(bd):
                return self.analyst.analyse(bd, chess.engine.Limit(depth=12))
            for m in moves:
                info = ev(b)
                evs.append(info["score"].white().score(mate_score=10000))
                best.append(b.san(info["pv"][0]) if info.get("pv") else "?")
                b.push(m)
            evs.append(ev(b)["score"].white().score(mate_score=10000))
            lines, losses = [], []
            b = chess.Board()
            for i, m in enumerate(moves):
                white = b.turn == chess.WHITE
                loss = max(0, (evs[i] - evs[i + 1]) if white else (evs[i + 1] - evs[i]))
                loss = min(loss, 1000)
                san = b.san(m)
                if b.turn == player:
                    losses.append(loss)
                    tag = "Blunder" if loss > 300 else "Mistake" if loss > 150 \
                        else "Inaccuracy" if loss > 60 else ""
                    if tag:
                        lines.append(f"Move {b.fullmove_number}: {san} - {tag} "
                                     f"(-{loss/100:.1f}). Better: {best[i]}")
                b.push(m)
            avg = sum(losses) / max(1, len(losses))
            head = f"Average centipawn loss: {avg:.0f}\n" \
                   f"(lower is better; <30 strong, 30-60 good, >100 needs work)\n\n"
            out = head + ("\n".join(lines) if lines else "No major errors - well played!")
            self.root.after(0, lambda: (txt.delete("1.0", "end"), txt.insert("end", out)))
        threading.Thread(target=work, daemon=True).start()

    # ---------- drawing ----------
    def draw(self):
        c = self.canvas
        c.delete("all")
        flip = self.player == chess.BLACK
        targets = set()
        if self.sel is not None:
            targets = {m.to_square for m in self.board.legal_moves if m.from_square == self.sel}
        for r in range(8):
            for f in range(8):
                sq = chess.square(7 - f, r) if flip else chess.square(f, 7 - r)
                col = "#f0d9b5" if (f + r) % 2 == 0 else "#b58863"
                if sq == self.sel: col = "#7fc97f"
                elif self.hint and sq in (self.hint.from_square, self.hint.to_square): col = "#f6e05e"
                x, y = f * SQ, r * SQ
                c.create_rectangle(x, y, x + SQ, y + SQ, fill=col, outline="")
                if sq in targets:
                    c.create_oval(x + 24, y + 24, x + 40, y + 40, fill="#555", outline="")
                p = self.board.piece_at(sq)
                if p:
                    c.create_text(x + SQ / 2, y + SQ / 2, text=PIECES[p.symbol()],
                                  font=("Arial", 40))

    def set_status(self, t): self.status.config(text=t)
    def update_rating_label(self):
        self.rating_lbl.config(text=f"Your Elo: {self.data['rating']}  (games: {self.data['games']})")

    def close(self):
        for e in (self.bot, self.analyst):
            try: e.quit()
            except Exception: pass
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
