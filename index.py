import os, json, uuid, threading, random
from flask import Flask, jsonify, request, render_template
import chess, chess.engine

STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "stockfish")  # path to your Stockfish 19 executable
HASH_MB = 64
THREADS = 1
K_FACTOR = 32
SAVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "player.json")

app = Flask(__name__)
GAMES = {}
bot_lock, an_lock = threading.Lock(), threading.Lock()


def start_engine():
    e = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    opts = {}
    if "Hash" in e.options: opts["Hash"] = HASH_MB
    if "Threads" in e.options: opts["Threads"] = THREADS
    e.configure(opts)
    return e


bot = start_engine()       # plays against you (strength-limited)
analyst = start_engine()   # full strength: hints + game analysis


# ---------- player rating ----------
def load_player():
    try:
        with open(SAVE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"rating": 1200, "games": 0}


def save_player(p):
    with open(SAVE_FILE, "w") as f:
        json.dump(p, f)


def new_rating(r, opp, score):
    exp = 1 / (1 + 10 ** ((opp - r) / 400))
    return round(r + K_FACTOR * (score - exp))


# ---------- game helpers ----------
def bot_move(g):
    elo = g["elo"]
    with bot_lock:
        if elo >= 1320:
            bot.configure({"UCI_LimitStrength": True, "UCI_Elo": min(elo, 3190)})
            limit = chess.engine.Limit(time=0.6)
        else:
            bot.configure({"UCI_LimitStrength": False,
                           "Skill Level": 0 if elo <= 600 else 3})
            limit = chess.engine.Limit(depth=1 if elo <= 600 else 2, time=0.1)
        mv = bot.play(g["board"], limit).move
    g["board"].push(mv)
    g["last"] = [chess.square_name(mv.from_square), chess.square_name(mv.to_square)]


def finish(g, score, msg):
    p = load_player()
    old = p["rating"]
    new = new_rating(old, g["elo"], score)
    p["rating"], p["games"] = new, p["games"] + 1
    save_player(p)
    g["over"] = True
    g["result"] = {"msg": msg, "old": old, "new": new, "games": p["games"]}


def check_end(g):
    b = g["board"]
    if g["over"] or not b.is_game_over(claim_draw=True):
        return
    out = b.outcome(claim_draw=True)
    if out.winner is None:
        finish(g, 0.5, "Draw.")
    elif out.winner == g["player"]:
        finish(g, 1.0, "You win!")
    else:
        finish(g, 0.0, "You lose.")


def payload(g):
    b = g["board"]
    legal = {}
    if not g["over"] and b.turn == g["player"]:
        for m in b.legal_moves:
            a, t = chess.square_name(m.from_square), chess.square_name(m.to_square)
            if t not in legal.setdefault(a, []):
                legal[a].append(t)
    return {"id": g["id"], "fen": b.fen(), "player": "w" if g["player"] else "b",
            "turn": "w" if b.turn else "b", "legal": legal, "last": g["last"],
            "over": g["over"], "result": g["result"], "check": b.is_check()}


def get_game():
    g = GAMES.get((request.get_json(silent=True) or {}).get("id"))
    return g


# ---------- routes ----------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/rating")
def rating():
    return jsonify(load_player())


@app.route("/api/new", methods=["POST"])
def new_game():
    d = request.get_json()
    color = d.get("color", "White")
    player = chess.WHITE if color == "White" else chess.BLACK if color == "Black" \
        else random.choice([chess.WHITE, chess.BLACK])
    g = {"id": uuid.uuid4().hex, "board": chess.Board(), "player": player,
         "elo": int(d.get("elo", 1200)), "over": False, "result": None, "last": None}
    GAMES[g["id"]] = g
    if player == chess.BLACK:
        bot_move(g)
    return jsonify(payload(g))


@app.route("/api/move", methods=["POST"])
def move():
    g = get_game()
    d = request.get_json()
    if not g or g["over"] or g["board"].turn != g["player"]:
        return jsonify(error="Not your move"), 400
    b = g["board"]
    try:
        mv = chess.Move.from_uci(d["from"] + d["to"])
        if mv not in b.legal_moves:
            mv = chess.Move.from_uci(d["from"] + d["to"] + "q")   # auto-queen
    except Exception:
        return jsonify(error="Bad move"), 400
    if mv not in b.legal_moves:
        return jsonify(error="Illegal move"), 400
    b.push(mv)
    g["last"] = [d["from"], d["to"]]
    check_end(g)
    if not g["over"]:
        bot_move(g)
        check_end(g)
    return jsonify(payload(g))


@app.route("/api/hint", methods=["POST"])
def hint():
    g = get_game()
    if not g or g["over"]:
        return jsonify(error="No game"), 400
    with an_lock:
        m = analyst.play(g["board"], chess.engine.Limit(depth=14)).move
    return jsonify(from_=chess.square_name(m.from_square), to=chess.square_name(m.to_square))


@app.route("/api/resign", methods=["POST"])
def resign():
    g = get_game()
    if not g or g["over"]:
        return jsonify(error="No game"), 400
    finish(g, 0.0, "You resigned.")
    return jsonify(payload(g))


@app.route("/api/analyze", methods=["POST"])
def analyze():
    g = get_game()
    if not g:
        return jsonify(error="No game"), 400
    moves = list(g["board"].move_stack)
    evs, best = [], []
    b = chess.Board()
    with an_lock:
        for m in moves:
            info = analyst.analyse(b, chess.engine.Limit(depth=12))
            evs.append(info["score"].white().score(mate_score=10000))
            best.append(b.san(info["pv"][0]) if info.get("pv") else "?")
            b.push(m)
        evs.append(analyst.analyse(b, chess.engine.Limit(depth=12))["score"].white().score(mate_score=10000))
    issues, losses, b = [], [], chess.Board()
    for i, m in enumerate(moves):
        white = b.turn == chess.WHITE
        loss = min(1000, max(0, (evs[i] - evs[i + 1]) if white else (evs[i + 1] - evs[i])))
        san = b.san(m)
        if b.turn == g["player"]:
            losses.append(loss)
            tag = "Blunder" if loss > 300 else "Mistake" if loss > 150 else "Inaccuracy" if loss > 60 else ""
            if tag:
                issues.append(f"Move {b.fullmove_number}: {san} - {tag} (-{loss/100:.1f}). Better: {best[i]}")
        b.push(m)
    avg = round(sum(losses) / max(1, len(losses)))
    return jsonify(acpl=avg, issues=issues)


if __name__ == "__main__":
    # use host="0.0.0.0" to open it from your phone on the same Wi-Fi
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)