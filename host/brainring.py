"""Brain Ring buzzer host app.

Talks to the Arduino sketch over serial:
  PC -> board:  START / RESET
  board -> PC:  READY / WIN,<team>,<micros>

Run:  python brainring.py
Self-check:  python brainring.py --selftest
"""

import queue
import sys
import threading
import tkinter as tk
import winsound

import serial
import serial.tools.list_ports

BAUD = 9600
TEAM_NAMES = {1: "TAKIM 1", 2: "TAKIM 2"}
TEAM_COLORS = {1: "#c62828", 2: "#2e7d32"}
IDLE_BG = "#212121"
FALSE_BG = "#ef6c00"


def parse_line(line):
    """Return ('win', team, micros) | ('ready', None, None) | None."""
    line = line.strip()
    if line == "READY":
        return ("ready", None, None)
    parts = line.split(",")
    if len(parts) == 3 and parts[0] in ("WIN", "FALSE"):
        try:
            team = int(parts[1])
            micros = int(parts[2])
        except ValueError:
            return None
        if team in TEAM_NAMES:
            kind = "win" if parts[0] == "WIN" else "false"
            return (kind, team, micros)
    return None


def beep(freq, ms):
    """Play a tone off the UI thread so the window doesn't freeze."""
    threading.Thread(target=winsound.Beep, args=(freq, ms), daemon=True).start()


def list_ports():
    return [p.device for p in serial.tools.list_ports.comports()]


def guess_port():
    """Prefer a CH340/Arduino-looking port, else the first one."""
    ports = serial.tools.list_ports.comports()
    for p in ports:
        desc = (p.description or "").upper()
        if "CH340" in desc or "ARDUINO" in desc:
            return p.device
    return ports[0].device if ports else ""


class App:
    def __init__(self, root):
        self.root = root
        self.ser = None
        self.rx = queue.Queue()
        self.reader = None
        self.locked = set()  # teams that false-started on the current question

        root.title("Brain Ring Buzzer")
        root.geometry("640x420")
        root.configure(bg=IDLE_BG)

        top = tk.Frame(root, bg=IDLE_BG)
        top.pack(pady=10)

        self.port_var = tk.StringVar(value=guess_port())
        self.port_menu = tk.OptionMenu(top, self.port_var, *(list_ports() or [""]))
        self.port_menu.config(width=10)
        self.port_menu.pack(side=tk.LEFT, padx=5)

        tk.Button(top, text="Yenile", command=self.refresh_ports).pack(side=tk.LEFT, padx=5)
        self.connect_btn = tk.Button(top, text="Baglan", command=self.toggle_connect)
        self.connect_btn.pack(side=tk.LEFT, padx=5)

        self.status = tk.Label(root, text="Bagli degil", fg="#bbbbbb", bg=IDLE_BG)
        self.status.pack()

        self.display = tk.Label(
            root, text="HAZIR", font=("Arial", 46, "bold"),
            fg="white", bg=IDLE_BG, height=3,
        )
        self.display.pack(fill=tk.X, pady=15)

        btns = tk.Frame(root, bg=IDLE_BG)
        btns.pack(pady=5)
        tk.Button(btns, text="ROUND BASLAT", font=("Arial", 16, "bold"),
                  width=16, height=2, command=self.start_round).pack(side=tk.LEFT, padx=10)
        tk.Button(btns, text="RESET", font=("Arial", 16),
                  width=10, height=2, command=self.reset_round).pack(side=tk.LEFT, padx=10)

        root.bind("<space>", lambda e: self.start_round())
        root.bind("<Escape>", lambda e: self.reset_round())

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(50, self.poll_rx)

    # --- serial ---

    def refresh_ports(self):
        menu = self.port_menu["menu"]
        menu.delete(0, "end")
        for dev in list_ports():
            menu.add_command(label=dev, command=lambda d=dev: self.port_var.set(d))
        self.port_var.set(guess_port())

    def toggle_connect(self):
        if self.ser:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        port = self.port_var.get()
        if not port:
            self.status.config(text="Port secilmedi", fg="#ff8a80")
            return
        try:
            self.ser = serial.Serial(port, BAUD, timeout=0.2)
        except serial.SerialException as e:
            self.status.config(text=f"Baglanti hatasi: {e}", fg="#ff8a80")
            self.ser = None
            return
        self.reader = threading.Thread(target=self.read_loop, daemon=True)
        self.reader.start()
        self.connect_btn.config(text="Kes")
        self.status.config(text=f"{port} bagli", fg="#a5d6a7")

    def disconnect(self):
        ser, self.ser = self.ser, None
        if ser:
            try:
                ser.close()
            except serial.SerialException:
                pass
        self.connect_btn.config(text="Baglan")
        self.status.config(text="Bagli degil", fg="#bbbbbb")

    def send(self, cmd):
        if not self.ser:
            self.status.config(text="Once baglan", fg="#ff8a80")
            return False
        try:
            self.ser.write((cmd + "\n").encode())
            return True
        except serial.SerialException as e:
            self.status.config(text=f"Yazma hatasi: {e}", fg="#ff8a80")
            self.disconnect()
            return False

    def read_loop(self):
        # ponytail: one reader thread, no reconnect logic. Add retry if the
        # cable gets yanked mid-game often enough to annoy.
        while self.ser:
            try:
                raw = self.ser.readline()
            except serial.SerialException:
                break
            if not raw:
                continue
            msg = parse_line(raw.decode(errors="ignore"))
            if msg:
                self.rx.put(msg)

    def poll_rx(self):
        while not self.rx.empty():
            kind, team, micros = self.rx.get()
            if kind == "win":
                self.show_winner(team, micros)
            elif kind == "false":
                self.show_false_start(team, micros)
            elif kind == "ready":
                self.status.config(text="Board hazir", fg="#a5d6a7")
        self.root.after(50, self.poll_rx)

    # --- game ---

    def start_round(self):
        if not self.send("START"):
            return
        self.display.config(text="BASIN!", bg=IDLE_BG, fg="white")
        self.root.configure(bg=IDLE_BG)
        if self.locked:
            names = ", ".join(TEAM_NAMES[t] for t in sorted(self.locked))
            self.status.config(text=f"KILITLI: {names}", fg="#ffcc80")
        beep(880, 200)

    def reset_round(self):
        self.send("RESET")
        self.locked.clear()
        self.display.config(text="HAZIR", bg=IDLE_BG, fg="white")
        self.root.configure(bg=IDLE_BG)
        self.status.config(text="Yeni soru - kilitler temiz", fg="#bbbbbb")

    def show_false_start(self, team, micros):
        self.locked.add(team)
        other = 2 if team == 1 else 1
        self.display.config(text=f"{TEAM_NAMES[team]}\nFALSE START",
                            bg=FALSE_BG, fg="white")
        self.root.configure(bg=FALSE_BG)
        self.status.config(
            text=f"{TEAM_NAMES[team]} cevap hakkini kaybetti - soru {TEAM_NAMES[other]} icin",
            fg="#ffe0b2")
        beep(220, 700)

    def show_winner(self, team, micros):
        color = TEAM_COLORS[team]
        self.display.config(text=f"{TEAM_NAMES[team]} KAZANDI", bg=color, fg="white")
        self.root.configure(bg=color)
        self.status.config(text=f"zaman damgasi: {micros} us", fg="#eeeeee")

    def on_close(self):
        self.disconnect()
        self.root.destroy()


def selftest():
    assert parse_line("WIN,1,42785872\r\n") == ("win", 1, 42785872)
    assert parse_line("WIN,2,10") == ("win", 2, 10)
    assert parse_line("FALSE,2,10500\r\n") == ("false", 2, 10500)
    assert parse_line("READY") == ("ready", None, None)
    assert parse_line("FALSE,9,10") is None    # unknown team
    assert parse_line("WIN,3,10") is None      # unknown team
    assert parse_line("WIN,x,10") is None      # bad number
    assert parse_line("WIN,1") is None         # short
    assert parse_line("garbage") is None
    print("selftest OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        root = tk.Tk()
        App(root)
        root.mainloop()
