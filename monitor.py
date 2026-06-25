#!/usr/bin/env python3

import curses
import subprocess
import threading
import time
import signal
import sys
from datetime import datetime
from collections import deque

HOSTS = [
    {
        "name": "RP02a",
        "interfaces": [
            {"label": "GREEN", "ip": "192.168.210.55", "mac": "dc:a6:32:69:0c:75"},
            {"label": "BLUE",  "ip": "192.168.220.55", "mac": "dc:a6:32:69:0c:76"},
        ],
    },
    {
        "name": "RP02b",
        "interfaces": [
            {"label": "GREEN", "ip": "192.168.210.56", "mac": "dc:a6:32:69:06:6b"},
            {"label": "BLUE",  "ip": "192.168.220.56", "mac": "dc:a6:32:69:06:6d"},
        ],
    },
    {
        "name": "RP02c",
        "interfaces": [
            {"label": "GREEN", "ip": "192.168.210.57", "mac": "dc:a6:32:69:35:ca"},
            {"label": "BLUE",  "ip": "192.168.220.57", "mac": "dc:a6:32:69:35:cb"},
        ],
    },
    {
        "name": "RP02d",
        "interfaces": [
            {"label": "GREEN", "ip": "192.168.210.58", "mac": "dc:a6:32:69:25:2a"},
            {"label": "BLUE",  "ip": "192.168.220.58", "mac": "dc:a6:32:69:25:2c"},
        ],
    },
]

# Shared state
status = {}          # "ip" -> {"up": bool, "rtt": float|None, "last_check": float}
status_lock = threading.Lock()
update_interval = 5  # seconds
interval_lock = threading.Lock()
stop_event = threading.Event()
history = {}         # "ip" -> deque of bools (last N results)
HISTORY_LEN = 20

# Initialize status and history
for host in HOSTS:
    for iface in host["interfaces"]:
        ip = iface["ip"]
        status[ip] = {"up": None, "rtt": None, "last_check": None}
        history[ip] = deque(maxlen=HISTORY_LEN)


def ping(ip, timeout=2):
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), ip],
            capture_output=True, text=True, timeout=timeout + 1
        )
        if result.returncode == 0:
            # Parse RTT from output like: rtt min/avg/max/mdev = 0.123/0.123/0.123/0.000 ms
            for line in result.stdout.splitlines():
                if "rtt" in line or "round-trip" in line:
                    parts = line.split("=")
                    if len(parts) > 1:
                        rtt = float(parts[1].strip().split("/")[1])
                        return True, rtt
            return True, None
        return False, None
    except Exception:
        return False, None


def poll_loop():
    while not stop_event.is_set():
        threads = []
        for host in HOSTS:
            for iface in host["interfaces"]:
                ip = iface["ip"]
                def check(ip=ip):
                    up, rtt = ping(ip)
                    with status_lock:
                        status[ip]["up"] = up
                        status[ip]["rtt"] = rtt
                        status[ip]["last_check"] = time.time()
                        history[ip].append(up)
                t = threading.Thread(target=check, daemon=True)
                t.start()
                threads.append(t)
        for t in threads:
            t.join()

        with interval_lock:
            interval = update_interval

        # Sleep in small increments so stop_event is responsive
        elapsed = 0
        while elapsed < interval and not stop_event.is_set():
            time.sleep(0.1)
            elapsed += 0.1


def draw_bar(history_deque, width=HISTORY_LEN):
    """Render a compact sparkline-style history bar."""
    up_char   = "▮"
    down_char = "▮"
    items = list(history_deque)
    # Pad left with spaces if not full
    pad = width - len(items)
    bar = " " * pad
    for state in items:
        bar += up_char if state else down_char
    return bar, items


def prompt_interval(stdscr, cur_interval):
    """Modal prompt to change the update interval. Returns new int or cur_interval."""
    h, w = stdscr.getmaxyx()
    box_h, box_w = 7, 50
    by = max(0, (h - box_h) // 2)
    bx = max(0, (w - box_w) // 2)

    # Draw shadow
    try:
        win = curses.newwin(box_h, box_w, by, bx)
        win.bkgd(" ", curses.color_pair(10))
        win.border()
        title = " Change Update Interval "
        win.addstr(0, (box_w - len(title)) // 2, title, curses.color_pair(11) | curses.A_BOLD)
        win.addstr(2, 2, f"Current interval: {cur_interval} seconds", curses.color_pair(10))
        win.addstr(3, 2, "Enter new interval (1-300):", curses.color_pair(10))
        win.addstr(5, 2, "  [Enter] confirm   [Esc] cancel  ", curses.color_pair(12))
        win.refresh()

        curses.echo()
        curses.curs_set(1)
        win.addstr(4, 2, "> ")
        win.refresh()

        inp = ""
        while True:
            ch = win.getch()
            if ch in (27,):  # ESC
                inp = None
                break
            elif ch in (10, 13):  # Enter
                break
            elif ch in (curses.KEY_BACKSPACE, 127, 8):
                if inp:
                    inp = inp[:-1]
                    y, x = win.getyx()
                    win.addstr(4, 4, " " * 10)
                    win.addstr(4, 4, inp)
                    win.move(4, 4 + len(inp))
                    win.refresh()
            elif 48 <= ch <= 57:  # digits
                if len(inp) < 5:
                    inp += chr(ch)
                    win.addstr(4, 4, inp)
                    win.refresh()

        curses.noecho()
        curses.curs_set(0)
        del win

        if inp and inp.isdigit():
            val = int(inp)
            if 1 <= val <= 300:
                return val
        return cur_interval
    except Exception:
        curses.noecho()
        curses.curs_set(0)
        return cur_interval


def main(stdscr):
    curses.curs_set(0)
    stdscr.nodelay(True)
    stdscr.keypad(True)

    # --- Colors ---
    curses.start_color()
    curses.use_default_colors()

    # Background / chrome
    curses.init_pair(1,  curses.COLOR_WHITE,   -1)             # default text
    curses.init_pair(2,  curses.COLOR_CYAN,    -1)             # header accent
    curses.init_pair(3,  curses.COLOR_YELLOW,  -1)             # host name
    curses.init_pair(4,  curses.COLOR_GREEN,   -1)             # UP label / history
    curses.init_pair(5,  curses.COLOR_RED,     -1)             # DOWN label / history
    curses.init_pair(6,  curses.COLOR_WHITE,   curses.COLOR_GREEN)  # UP badge
    curses.init_pair(7,  curses.COLOR_WHITE,   curses.COLOR_RED)    # DOWN badge
    curses.init_pair(8,  curses.COLOR_BLACK,   curses.COLOR_YELLOW) # UNKNOWN badge
    curses.init_pair(9,  curses.COLOR_CYAN,    -1)             # dim label (GREEN/BLUE)
    curses.init_pair(10, curses.COLOR_WHITE,   curses.COLOR_BLUE)   # modal bg
    curses.init_pair(11, curses.COLOR_YELLOW,  curses.COLOR_BLUE)   # modal title
    curses.init_pair(12, curses.COLOR_CYAN,    curses.COLOR_BLUE)   # modal hint
    curses.init_pair(13, curses.COLOR_BLACK,   -1)             # dim / separators

    IFACE_COLOR = {"GREEN": curses.color_pair(4), "BLUE": curses.color_pair(2)}

    # Start poll thread
    poller = threading.Thread(target=poll_loop, daemon=True)
    poller.start()

    last_draw = 0
    need_refresh = True

    while True:
        h, w = stdscr.getmaxyx()

        # Handle input
        try:
            ch = stdscr.getch()
        except Exception:
            ch = -1

        if ch == curses.KEY_RESIZE:
            stdscr.clear()
            need_refresh = True
        elif ch in (ord('c'), ord('C')):
            with interval_lock:
                cur = update_interval
            new = prompt_interval(stdscr, cur)
            with interval_lock:
                update_interval = new
            stdscr.clear()
            need_refresh = True
        elif ch in (ord('q'), ord('Q')):
            stop_event.set()
            break

        now = time.time()
        if need_refresh or (now - last_draw >= 0.5):
            last_draw = now
            need_refresh = False
            draw(stdscr, h, w, IFACE_COLOR)

        time.sleep(0.05)


def draw(stdscr, h, w, IFACE_COLOR):
    try:
        stdscr.erase()

        with interval_lock:
            interval = update_interval

        # ── Header ──────────────────────────────────────────────────────────
        title = "  Host Status Monitor  "
        ts = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
        interval_str = f"  Interval: {interval}s  "

        stdscr.attron(curses.color_pair(2) | curses.A_BOLD)
        stdscr.addstr(0, 0, "─" * w)
        safe_addstr(stdscr, 0, max(0, (w - len(title)) // 2), title, w,
                    curses.color_pair(2) | curses.A_BOLD | curses.A_REVERSE)
        stdscr.attroff(curses.color_pair(2) | curses.A_BOLD)

        safe_addstr(stdscr, 1, 2, ts, w, curses.color_pair(1))
        safe_addstr(stdscr, 1, w - len(interval_str) - 2, interval_str, w,
                    curses.color_pair(3))
        safe_addstr(stdscr, 2, 0, "─" * w, w, curses.color_pair(13))

        row = 3

        with status_lock:
            snap = {ip: dict(v) for ip, v in status.items()}
            hsnap = {ip: list(q) for ip, q in history.items()}

        for host in HOSTS:
            if row + 4 >= h:
                break

            # Host name row
            safe_addstr(stdscr, row, 2, host["name"], w,
                        curses.color_pair(3) | curses.A_BOLD)

            # Overall host status (up if ALL interfaces up)
            all_up   = all(snap[i["ip"]]["up"] is True  for i in host["interfaces"])
            any_down = any(snap[i["ip"]]["up"] is False for i in host["interfaces"])
            if all_up:
                badge, badge_color = " ALL UP ", curses.color_pair(6) | curses.A_BOLD
            elif any_down:
                badge, badge_color = " PARTIAL ", curses.color_pair(7) | curses.A_BOLD
            else:
                badge, badge_color = "  INIT  ", curses.color_pair(8) | curses.A_BOLD
            safe_addstr(stdscr, row, 10, badge, w, badge_color)
            row += 1

            for iface in host["interfaces"]:
                if row >= h - 2:
                    break
                ip    = iface["ip"]
                mac   = iface["mac"]
                label = iface["label"]
                st    = snap[ip]
                hist  = hsnap[ip]

                up    = st["up"]
                rtt   = st["rtt"]
                lc    = st["last_check"]

                iface_color = IFACE_COLOR.get(label, curses.color_pair(1))

                # Status badge
                if up is True:
                    sbadge = " UP "
                    sc     = curses.color_pair(6) | curses.A_BOLD
                elif up is False:
                    sbadge = "DOWN"
                    sc     = curses.color_pair(7) | curses.A_BOLD
                else:
                    sbadge = "INIT"
                    sc     = curses.color_pair(8)

                # RTT string
                rtt_str = f"{rtt:6.1f}ms" if rtt is not None else "       "

                # Last checked
                if lc:
                    age = time.time() - lc
                    age_str = f"  {age:4.0f}s ago"
                else:
                    age_str = "  --"

                # Sparkline
                bar_chars = min(HISTORY_LEN, max(0, w - 60))
                spark = ""
                for state in hist[-bar_chars:]:
                    spark += "▮" if state else "▮"
                spark = spark.ljust(bar_chars)

                # Compose line
                col = 4
                safe_addstr(stdscr, row, col, f"{label:<5}", w, iface_color | curses.A_BOLD)
                col += 6
                safe_addstr(stdscr, row, col, f"{ip:<16}", w, curses.color_pair(1))
                col += 17
                safe_addstr(stdscr, row, col, f"{mac}", w, curses.color_pair(13))
                col += 20
                safe_addstr(stdscr, row, col, sbadge, w, sc)
                col += 6
                safe_addstr(stdscr, row, col, rtt_str, w, curses.color_pair(4) if up else curses.color_pair(5))
                col += 9
                safe_addstr(stdscr, row, col, age_str, w, curses.color_pair(13))
                col += len(age_str) + 2

                # Sparkline with per-char color
                for i, state in enumerate(hist[-bar_chars:]):
                    if col + i < w - 1:
                        c = curses.color_pair(4) if state else curses.color_pair(5)
                        try:
                            stdscr.addstr(row, col + i, "▮", c)
                        except curses.error:
                            pass

                row += 1

            # Separator between hosts
            if row < h - 2:
                safe_addstr(stdscr, row, 2, "·" * (w - 4), w, curses.color_pair(13))
                row += 1

        # ── Footer ──────────────────────────────────────────────────────────
        footer = " [C] Change interval   [Q] Quit "
        if h > 3:
            safe_addstr(stdscr, h - 2, 0, "─" * w, w, curses.color_pair(13))
            safe_addstr(stdscr, h - 1, max(0, (w - len(footer)) // 2), footer, w,
                        curses.color_pair(2))

        stdscr.refresh()
    except curses.error:
        pass


def safe_addstr(stdscr, y, x, text, w, attr=0):
    """Write text clipped to terminal width."""
    if y < 0 or x < 0:
        return
    available = w - x - 1
    if available <= 0:
        return
    try:
        stdscr.addstr(y, x, text[:available], attr)
    except curses.error:
        pass


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        sys.exit(0)
