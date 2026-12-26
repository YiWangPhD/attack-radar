"""T1 GUI (no arguments) and JSON CLI."""
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import threading

from t1_core import Stop, digest, firmware, run
from t1_windows import WindowsBoard, scan

STAGES = {
    "validate": "Checking UF2 and optional BIN",
    "identify": "Identifying board",
    "enter_uf2": "Entering UF2 mode",
    "backup": "Reading twice and saving backup",
    "recheck_target": "Checking target volume",
    "write": "Writing firmware • Keep USB connected",
    "reconnect": "Waiting for reboot and returning to UF2",
    "readback": "Comparing flash contents",
    "restore": "Returning to application",
    "double_reset": "Double-reset the selected board now to enter UF2.",
    "reset": "Press RESET once if still in UF2. Waiting for the application…",
}


def execute(op, board=None, file=None, notify=lambda s: None, preview=None):
    try:
        if op == "scan":
            return dict(result="success", boards=scan())
        root = Path(os.environ["LOCALAPPDATA"]) / "AttackRadar" / "T1"
        return run(WindowsBoard(), op, board, file, root, notify, preview)
    except Exception as e:
        return dict(result="failed", error_code=getattr(e, "code", "SYSTEM_ERROR"), message=str(e))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Stop("USAGE", message)


def cli(args):
    parser = Parser(description="Attack Radar board flasher")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("scan")
    for op in ("flash", "verify"):
        cmd = commands.add_parser(op)
        cmd.add_argument("--board", required=True, help="Full ID from scan. Exclude Edge Remote.")
        cmd.add_argument("--file", required=True, type=Path)
    try:
        a = parser.parse_args(args)
        def progress(stage):
            print(json.dumps(dict(stage=stage, message=STAGES[stage])), file=sys.stderr, flush=True)
        return execute(a.command, getattr(a, "board", None), getattr(a, "file", None), progress)
    except Stop as e:
        return dict(result=e.result, error_code=e.code, message=str(e))


def project_board():
    # Optional existing project binding, never distributed with the portable app.
    base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    for folder in base.parents:
        if not (folder / "docs/t1.md").is_file():
            continue
        try:
            return json.loads((folder / ".local/board.local.json").read_text(
                encoding="utf-8-sig"))["usb_serial"].upper()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    root = tk.Tk()
    root.title("Attack Radar  /  Board Flasher")
    root.resizable(False, False)
    root.configure(bg="#f3f6fa")
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 10), background="#f3f6fa", foreground="#18304a")
    style.configure("TButton", padding=(12, 7), background="#e1e9f1", borderwidth=0)
    style.configure("Primary.TButton", foreground="white", background="#006c68")
    style.map("Primary.TButton", background=[("disabled", "#8798a8"), ("active", "#005950")])
    style.configure("TProgressbar", background="#00837a", troughcolor="#dbe4ed")
    box = ttk.Frame(root, padding=24)
    box.grid()
    box.columnconfigure(0, weight=1)
    ttk.Label(box, text="Board Flasher", font=("Segoe UI", 19, "bold")).grid(row=0, sticky="w")
    ttk.Label(box, text="ATTACK RADAR   /   T1", foreground="#006c68").grid(row=0, column=1)
    boards = []
    events = queue.Queue()
    busy = False
    report = None
    filename = tk.StringVar()
    status = tk.StringVar()
    ttk.Label(box, text="Target board").grid(row=1, sticky="w", pady=(16, 5))
    preview = None
    details = tk.StringVar(value="Firmware  ·  UF2")
    ttk.Label(box, textvariable=details).grid(row=3, columnspan=2, sticky="w", pady=(16, 5))
    choice = ttk.Combobox(box, state="readonly", width=51)
    choice.grid(row=2, sticky="ew", padx=(0, 10), ipady=4)
    field = ttk.Entry(box, textvariable=filename, state="readonly")
    field.grid(row=4, sticky="ew", padx=(0, 10), ipady=5)
    confirm = tk.BooleanVar()
    check = ttk.Checkbutton(box, text="This is my compatible receiver, not an Edge Remote.",
                            variable=confirm)
    check.grid(row=5, columnspan=2, sticky="w", pady=15)
    known = project_board()

    def selected(event=None):
        trusted = choice.current() >= 0 and boards[choice.current()]["id"] == known
        confirm.set(trusted)
        if trusted:
            check.grid_remove()
        else:
            check.grid()

    choice.bind("<<ComboboxSelected>>", selected)
    actions = ttk.Frame(box)
    actions.grid(row=6, columnspan=2, sticky="w")
    bar = ttk.Progressbar(box, mode="indeterminate")
    bar.grid(row=7, sticky="ew", columnspan=2, pady=(20, 10))
    ttk.Label(box, textvariable=status, wraplength=490, justify="left").grid(
        row=8, columnspan=2, sticky="w")

    def browse():
        nonlocal preview
        file = filedialog.askopenfilename(filetypes=[("UF2 firmware", "*.uf2")])
        if file:
            try:
                raw, data, paired = firmware(Path(file))
            except (ValueError, OSError) as e:
                filename.set("")
                details.set("Firmware  ·  UF2")
                status.set(f"Choose a valid application image. {e}")
                return
            suffix = "BIN matched" if paired else "UF2 only"
            preview = digest(raw), digest(data)
            details.set(f"Firmware   /   {len(data):,} bytes   /   {suffix}   /   SHA-256 {digest(raw)[:12]}")
            filename.set(file)
            field.xview_moveto(1)

    def start(op):
        nonlocal busy, report
        if busy:
            return
        board = None
        if op == "scan":
            choice.set("")
            choice["values"] = ()
            boards.clear()
            confirm.set(False)
        else:
            if choice.current() < 0 or not filename.get() or not confirm.get():
                status.set("Select a board and firmware, then confirm the target.")
                return
            board = boards[choice.current()]["id"]
        busy, report = True, None
        for widget in controls:
            widget.state(["disabled"])
        bar.start(15)
        status.set("Scanning USB devices…" if op == "scan" else "Preparing…")
        file = filename.get()
        def worker():
            events.put(execute(op, board, file, events.put, preview))
        threading.Thread(target=worker, daemon=True).start()
        root.after(80, poll)

    def poll():
        nonlocal busy, report
        try:
            item = events.get_nowait()
        except queue.Empty:
            root.after(80, poll)
            return
        if isinstance(item, str):
            status.set(STAGES[item])
            root.after(40, poll)
            return
        bar.stop()
        busy = False
        for widget in controls:
            widget.state(["!disabled"])
        report = item.get("report")
        if not report:
            open_report.state(["disabled"])
        if "boards" in item:
            boards.extend(item["boards"])
            choice["values"] = [f"{d['id']}    /    {d['mode'].upper()}    /    {d['endpoint']}"
                                for d in boards]
            if len(boards) == 1:
                choice.current(0)
            selected()
            status.set("Select the target receiver." if boards else
                       "No receiver found. Connect USB or double-reset, then click Refresh.")
        else:
            match = item.get("readback", {}).get("match")
            prefix = "Firmware matches. " if match and item["result"] != "success" else ""
            status.set(f"{item['result'].upper()}  /  {prefix}{item['message']}")

    refresh = ttk.Button(box, text="Refresh", command=lambda: start("scan"))
    refresh.grid(row=2, column=1, sticky="ew")
    browse_btn = ttk.Button(box, text="Browse…", command=browse)
    browse_btn.grid(row=4, column=1, sticky="ew")
    flash = ttk.Button(actions, text="Flash & Verify", style="Primary.TButton",
                       command=lambda: start("flash"))
    verify = ttk.Button(actions, text="Verify Only", command=lambda: start("verify"))
    open_report = ttk.Button(actions, text="Open Report", command=lambda: os.startfile(report))
    for widget in (flash, verify, open_report):
        widget.pack(side="left", padx=(0, 10))
    controls = [refresh, browse_btn, choice, check, flash, verify, open_report]

    def close():
        if not busy or messagebox.askyesno("Stop task?", "Closing may interrupt a write. Exit anyway?"):
            root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)
    start("scan")
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        gui()
    else:
        result = cli(sys.argv[1:])
        print(json.dumps(result))
        sys.exit({"success": 0, "incomplete": 2, "cancelled": 3}.get(result["result"], 1))
