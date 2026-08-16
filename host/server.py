"""Brain Ring buzzer host: serial bridge, game state, local web UI.

Board protocol:
  PC -> board:  START / RESET
  board -> PC:  READY / WIN,<team>,<micros> / FALSE,<team>,<micros>

The board owns lockout and timing. This process owns the scoreboard and,
in random mode, *when* START is sent - anything pressed before that is a
false start as far as the board is concerned, so no sketch change is needed.

Run:         python server.py
Self-check:  python server.py --selftest
"""

import json
import queue
import random
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import serial
import serial.tools.list_ports

BIND, HTTP_PORT = "0.0.0.0", 8765
BAUD = 9600
BASE = Path(__file__).parent
TEAMS = (1, 2)
COMMANDS = ("START", "RESET", "LOCK1", "LOCK2")
VALUES = (1, 2, 3)
MODES = ("manual", "random", "slow")

# Gong delay per mode; manual has none - the operator's click is the gong.
# ponytail: fixed windows. Tune here if practice says otherwise.
DELAYS = {"random": (0.4, 1.5), "slow": (4.0, 5.0)}

ROUND_LIMIT_MS = 20000   # answering time, counted from the gong
RETRY_SECONDS = 2        # how often to look for the board when not connected

MAX_NAME, MAX_TITLE = 24, 60

# Cue name -> file in host/audios. An allowlist, so no path ever comes from the URL.
AUDIO = {"gong": "audio_beep.wav", "buzz": "ringing_sound.mp3"}
AUDIO_MIME = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg"}


def parse_line(line):
    """Board line -> event dict, or None if it isn't something we know."""
    line = line.strip()
    if line == "READY":
        return {"type": "ready"}
    parts = line.split(",")
    if len(parts) == 3 and parts[0] in ("WIN", "FALSE"):
        try:
            team, micros = int(parts[1]), int(parts[2])
        except ValueError:
            return None
        if team in TEAMS:
            return {"type": parts[0].lower(), "team": team, "micros": micros}
    return None


def available_ports():
    return list(serial.tools.list_ports.comports())


def guess_port():
    """Prefer a CH340/Arduino-looking port, else the first one."""
    ports = available_ports()
    for p in ports:
        desc = (p.description or "").upper()
        if "CH340" in desc or "ARDUINO" in desc:
            return p.device
    return ports[0].device if ports else ""


def lan_ip():
    """This machine's address on the local network, for the phone remote."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # sends nothing; just resolves the route
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Board:
    """Owns the serial port and fans board events out to browser tabs."""

    def __init__(self):
        self.ser = None
        self.port = None
        self.on_event = lambda event: None
        self._subs = []
        self._lock = threading.Lock()

    # --- subscribers ---

    def subscribe(self):
        q = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def broadcast(self, event):
        payload = json.dumps(event)
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            q.put(payload)

    # --- serial ---

    def status(self):
        return {"type": "conn", "connected": self.ser is not None, "port": self.port}

    def connect(self, port, quiet=False):
        """quiet=True for background retries, so they don't spam the screen."""
        if port not in [p.device for p in available_ports()]:
            if not quiet:
                self.broadcast({"type": "error", "message": f"{port} tapilmadi"})
            return False
        self.disconnect()
        try:
            self.ser = serial.Serial(port, BAUD, timeout=0.2)
        except serial.SerialException as e:
            self.ser = None
            if not quiet:
                self.broadcast({"type": "error", "message": str(e)})
            return False
        self.port = port
        threading.Thread(target=self._read_loop, args=(self.ser,), daemon=True).start()
        self.broadcast(self.status())
        return True

    def disconnect(self):
        ser, self.ser = self.ser, None
        self.port = None
        if ser:
            try:
                ser.close()
            except serial.SerialException:
                pass
        self.broadcast(self.status())

    def send(self, cmd):
        if cmd not in COMMANDS or not self.ser:
            return False
        try:
            self.ser.write((cmd + "\n").encode())
            return True
        except serial.SerialException as e:
            self.broadcast({"type": "error", "message": str(e)})
            self.disconnect()
            return False

    def autoconnect_loop(self):
        """Keep looking for the board: the port can be busy at startup (a stale
        server, an open Serial Monitor) or the cable can be unplugged mid-game.
        Without this, one failed attempt left the panel dead until a restart."""
        while True:
            time.sleep(RETRY_SECONDS)
            if not self.ser:
                port = guess_port()
                if port:
                    self.connect(port, quiet=True)

    def _read_loop(self, ser):
        while self.ser is ser:
            try:
                raw = ser.readline()
            except serial.SerialException:
                break
            if not raw:
                continue
            event = parse_line(raw.decode(errors="ignore"))
            if event:
                self.on_event(event)
        if self.ser is ser:
            self.disconnect()


class Game:
    """Scoreboard and round state, shared by every connected screen."""

    def __init__(self, board):
        self.board = board
        self._lock = threading.RLock()
        self._gong = None       # pending gong (random modes)
        self._deadline = None   # pending end-of-time
        self._t0 = 0.0          # monotonic mark for the running timer
        self.state = {
            "title": "Qrup marhalasi",
            "teams": {"1": {"name": "Komanda 1", "score": 0},
                      "2": {"name": "Komanda 2", "score": 0}},
            "questionValue": 2,
            "mode": "manual",
            # idle | arming | armed | win1 | win2 | false1 | false2 | timeout
            "stage": "idle",
            "locked": [],
            "reactions": {"1": None, "2": None},   # ms from gong to buzz
            "timer": {"elapsedMs": 0, "running": False, "limitMs": ROUND_LIMIT_MS},
        }

    def snapshot(self):
        with self._lock:
            snap = json.loads(json.dumps(self.state))
            snap["timer"]["elapsedMs"] = self._elapsed()
            return {"type": "state", "state": snap}

    # --- timer ---

    def _elapsed(self):
        ms = self.state["timer"]["elapsedMs"]
        if self.state["timer"]["running"]:
            ms += int((time.monotonic() - self._t0) * 1000)
        return min(ms, ROUND_LIMIT_MS)

    def _timer_start(self):
        """Run from wherever the clock stopped - 'continue' keeps the remainder."""
        remaining = ROUND_LIMIT_MS - self.state["timer"]["elapsedMs"]
        if remaining <= 0:
            return False
        self._t0 = time.monotonic()
        self.state["timer"]["running"] = True
        self._deadline = threading.Timer(remaining / 1000, self._timeout)
        self._deadline.daemon = True
        self._deadline.start()
        return True

    def _timer_stop(self):
        if self.state["timer"]["running"]:
            self.state["timer"]["elapsedMs"] = self._elapsed()
            self.state["timer"]["running"] = False
        if self._deadline:
            self._deadline.cancel()
            self._deadline = None

    def _timeout(self):
        with self._lock:
            if self.state["stage"] != "armed":
                return
            self._timer_stop()
            self.state["timer"]["elapsedMs"] = ROUND_LIMIT_MS
            self.board.send("RESET")     # buzzers go dead; nothing counts now
            self.state["stage"] = "timeout"
            self._push(cue="timeout")

    def _push(self, cue=None):
        # sound goes out first: it has further to travel (decode + audio output
        # latency) than a repaint does, so the gong must not trail the screen
        if cue:
            self.board.broadcast({"type": "cue", "name": cue})
        self.board.broadcast(self.snapshot())

    def _cancel_gong(self):
        if self._gong:
            self._gong.cancel()
            self._gong = None

    # --- round flow ---

    def open_round(self):
        """Fresh attempt at the question: clock back to zero, false-start locks kept."""
        with self._lock:
            self._cancel_gong()
            self._timer_stop()
            self.state["timer"]["elapsedMs"] = 0
            self.state["reactions"] = {"1": None, "2": None}
            delay = DELAYS.get(self.state["mode"])
            if delay:
                self.state["stage"] = "arming"
                self._push()
                self._gong = threading.Timer(random.uniform(*delay), self._arm)
                self._gong.daemon = True
                self._gong.start()
            else:
                self._arm()
            return True

    def continue_round(self):
        """Hand the round to the other team.

        After a wrong answer: lock the team that answered and give away what is
        left of the clock. After a false start: that team is already locked (the
        board locked it too), the clock never started, so the other team gets the
        full time to think.
        """
        with self._lock:
            stage = self.state["stage"]
            if stage.startswith("win"):
                team = int(stage[3:])
            elif stage.startswith("false"):
                team = int(stage[5:])
            else:
                return False
            if self.state["timer"]["elapsedMs"] >= ROUND_LIMIT_MS:
                return False
            other = 2 if team == 1 else 1
            if other in self.state["locked"]:
                return False    # both teams have used their one answer
            if stage.startswith("win"):
                self.board.send(f"LOCK{team}")
                if team not in self.state["locked"]:
                    self.state["locked"].append(team)
            self._arm()
            return True

    def _arm(self):
        with self._lock:
            self._gong = None
            self.board.send("START")
            self.state["stage"] = "armed"
            self._timer_start()
            self._push(cue="gong")

    def reset_round(self):
        with self._lock:
            self._cancel_gong()
            self._timer_stop()
            self.board.send("RESET")
            self.state["stage"] = "idle"
            self.state["locked"] = []
            self.state["reactions"] = {"1": None, "2": None}
            self.state["timer"]["elapsedMs"] = 0
            self._push()
            return True

    def on_board(self, event):
        if event["type"] == "ready":
            self.board.broadcast(event)
            return
        with self._lock:
            team = event["team"]
            if event["type"] == "win":
                if self.state["stage"] != "armed":
                    return          # time is up, or the round already closed
                self._timer_stop()
                self.state["reactions"][str(team)] = event["micros"] // 1000
                self.state["stage"] = f"win{team}"
                self._push(cue="win")
            elif event["type"] == "false":
                # one false start closes the round for everyone until the
                # operator opens it again - the other team must not buzz in
                if self.state["stage"] not in ("idle", "arming"):
                    return
                self._cancel_gong()
                if team not in self.state["locked"]:
                    self.state["locked"].append(team)
                self.state["stage"] = f"false{team}"
                self._push(cue="false")

    # --- scoreboard ---

    def award(self, team, sign):
        if team not in TEAMS or sign not in (1, -1):
            return False
        with self._lock:
            entry = self.state["teams"][str(team)]
            entry["score"] = max(0, entry["score"] + sign * self.state["questionValue"])
            self._push(cue="score" if sign > 0 else None)
            return True

    def settings(self, patch):
        """Apply only the fields we recognise - this port is open to the LAN."""
        with self._lock:
            if "title" in patch:
                self.state["title"] = str(patch["title"])[:MAX_TITLE]
            if "questionValue" in patch:
                try:
                    value = int(patch["questionValue"])
                except (TypeError, ValueError):
                    return False
                if value not in VALUES:
                    return False
                self.state["questionValue"] = value
            if "mode" in patch:
                if patch["mode"] not in MODES:
                    return False
                self.state["mode"] = patch["mode"]
            for team in TEAMS:
                name = (patch.get("teams") or {}).get(str(team), {}).get("name")
                if name is not None:
                    self.state["teams"][str(team)]["name"] = str(name)[:MAX_NAME] or f"Komanda {team}"
            if "scores" in patch:
                for team in TEAMS:
                    raw = patch["scores"].get(str(team))
                    if raw is None:
                        continue
                    try:
                        self.state["teams"][str(team)]["score"] = max(0, int(raw))
                    except (TypeError, ValueError):
                        return False
            self._push()
            return True


board = Board()
game = Game(board)
board.on_event = game.on_board


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # keep the console quiet; the browser is the interface

    def _reply(self, code, body=b"", ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._reply(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        if self.path == "/":
            self._reply(200, (BASE / "ui" / "index.html").read_bytes(),
                        "text/html; charset=utf-8")
        elif self.path == "/logo.png":
            self._reply(200, (BASE / "breyn_loqo.png").read_bytes(), "image/png")
        elif self.path == "/api/ports":
            self._json(200, [{"device": p.device, "description": p.description}
                             for p in available_ports()])
        elif self.path.startswith("/audio/"):
            name = AUDIO.get(self.path[len("/audio/"):])
            path = BASE / "audios" / name if name else None
            if path and path.is_file():
                self._reply(200, path.read_bytes(),
                            AUDIO_MIME.get(path.suffix.lower(), "application/octet-stream"))
            else:
                self._reply(404, b"yoxdur")
        elif self.path == "/api/info":
            self._json(200, {"url": f"http://{lan_ip()}:{HTTP_PORT}/"})
        elif self.path == "/events":
            self._stream()
        else:
            self._reply(404, b"yoxdur")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"ok": False})
            return
        if not isinstance(payload, dict):
            self._json(400, {"ok": False})
            return

        if self.path == "/api/connect":
            ok = board.connect(payload.get("port", ""))
        elif self.path == "/api/disconnect":
            board.disconnect()
            ok = True
        elif self.path == "/api/round/open":
            ok = game.open_round()
        elif self.path == "/api/round/continue":
            ok = game.continue_round()
        elif self.path == "/api/round/reset":
            ok = game.reset_round()
        elif self.path == "/api/award":
            ok = game.award(payload.get("team"), payload.get("sign", 1))
        elif self.path == "/api/settings":
            ok = game.settings(payload)
        else:
            self._json(404, {"ok": False})
            return
        self._json(200, {"ok": bool(ok)})

    def _stream(self):
        """Server-sent events: one long-lived response per screen."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        q = board.subscribe()
        try:
            self._push(json.dumps(board.status()))
            self._push(json.dumps(game.snapshot()))
            while True:
                try:
                    self._push(q.get(timeout=15))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")  # keep the screen's stream alive
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            board.unsubscribe(q)

    def _push(self, payload):
        self.wfile.write(f"data: {payload}\n\n".encode())
        self.wfile.flush()


def selftest():
    assert parse_line("WIN,1,42785872\r\n") == {"type": "win", "team": 1, "micros": 42785872}
    assert parse_line("FALSE,2,10500") == {"type": "false", "team": 2, "micros": 10500}
    assert parse_line("READY") == {"type": "ready"}
    assert parse_line("WIN,3,10") is None      # unknown team
    assert parse_line("WIN,x,10") is None      # bad number
    assert parse_line("WIN,1") is None         # short
    assert parse_line("zibil") is None
    assert board.send("DROP TABLE") is False   # only START/RESET reach the board

    g = Game(Board())
    assert g.settings({"questionValue": 3, "mode": "random"}) is True
    assert g.settings({"questionValue": 7}) is False       # not an allowed value
    assert g.settings({"mode": "turbo"}) is False          # not an allowed mode
    assert g.state["questionValue"] == 3 and g.state["mode"] == "random"

    g.award(1, 1)
    assert g.state["teams"]["1"]["score"] == 3             # one click = question value
    g.award(1, -1)
    g.award(1, -1)
    assert g.state["teams"]["1"]["score"] == 0             # never goes negative
    assert g.award(1, 5) is False                          # sign is +1 / -1 only
    assert g.award(9, 1) is False                          # unknown team

    g.settings({"teams": {"1": {"name": "x" * 99}}})
    assert len(g.state["teams"]["1"]["name"]) == MAX_NAME

    g.on_board({"type": "false", "team": 2, "micros": 1})
    g.on_board({"type": "false", "team": 2, "micros": 2})
    assert g.state["locked"] == [2]                        # locked once, not twice
    g.on_board({"type": "false", "team": 1, "micros": 3})
    assert g.state["locked"] == [2]                        # round shut: team 1 is safe
    g.reset_round()
    assert g.state["locked"] == [] and g.state["stage"] == "idle"

    # a win stops the clock and records reaction time
    g.settings({"mode": "manual"})
    g.open_round()
    assert g.state["stage"] == "armed" and g.state["timer"]["running"] is True
    g.on_board({"type": "win", "team": 1, "micros": 3645000})
    assert g.state["stage"] == "win1"
    assert g.state["reactions"]["1"] == 3645                # micros -> ms
    assert g.state["timer"]["running"] is False
    stopped = g.state["timer"]["elapsedMs"]

    # continue: wrong answer locks that team, clock resumes where it stopped
    assert g.continue_round() is True
    assert g.state["locked"] == [1] and g.state["stage"] == "armed"
    assert g.state["timer"]["running"] is True
    assert g.state["timer"]["elapsedMs"] == stopped         # not reset to zero
    g._timer_stop()

    # one answer per team per question: nobody is left, so no continuing
    g.on_board({"type": "win", "team": 2, "micros": 900000})
    assert g.state["stage"] == "win2"
    assert g.continue_round() is False
    assert g.state["locked"] == [1]                         # team 2 not locked in vain

    # once time is up nothing counts
    g.reset_round()
    g.state["stage"] = "timeout"
    g.on_board({"type": "win", "team": 2, "micros": 500000})
    assert g.state["stage"] == "timeout" and g.state["reactions"]["2"] is None
    assert g.continue_round() is False                      # not a win stage

    # a false start hands the round over too: the other team gets the full clock
    g.reset_round()
    g.on_board({"type": "false", "team": 1, "micros": 5})
    assert g.state["stage"] == "false1" and g.state["locked"] == [1]
    assert g.continue_round() is True
    assert g.state["stage"] == "armed" and g.state["locked"] == [1]
    assert g.state["timer"]["running"] is True
    assert g.state["timer"]["elapsedMs"] == 0        # full time to think
    g.on_board({"type": "win", "team": 2, "micros": 800000})
    assert g.continue_round() is False               # team 1 already out
    g._timer_stop()

    # opening a fresh attempt zeroes the clock but keeps false-start locks
    g.state["stage"], g.state["locked"] = "false2", [2]
    g.state["timer"]["elapsedMs"] = 9000
    g.open_round()
    assert g.state["timer"]["elapsedMs"] == 0 and g.state["locked"] == [2]
    g._timer_stop()
    print("selftest OK")


def main():
    port = guess_port()
    if port:
        board.connect(port)
    threading.Thread(target=board.autoconnect_loop, daemon=True).start()
    server = ThreadingHTTPServer((BIND, HTTP_PORT), Handler)
    server.daemon_threads = True
    local = f"http://127.0.0.1:{HTTP_PORT}/"
    print(f"Brain Ring:  {local}")
    print(f"Telefondan:  http://{lan_ip()}:{HTTP_PORT}/   (eyni Wi-Fi)")
    print("Dayandirmaq ucun Ctrl+C")
    webbrowser.open(local)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        board.disconnect()
        server.server_close()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main()
