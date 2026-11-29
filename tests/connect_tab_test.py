"""Tests the Connect tab's phone remote addresses: one row with a list of all this computer's addresses; Copy and
Open use the one picked, and the choice is kept when the tab is refreshed."""
import os
import sys
import tempfile
import time
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
fails = []
opened = []
app.webbrowser.open = lambda url: opened.append(url)


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def spin(root, seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


def remote_widgets(win):
    row = win.remote_frame.winfo_children()[0]
    kids = row.winfo_children()
    box = next((k for k in kids if isinstance(k, app.ttk.Combobox)), None)
    buttons = {k.cget("text"): k for k in kids if isinstance(k, app.ttk.Button)}
    return box, buttons


store = app.Store(tmp / "settings.json")
store.update(port=8091, allow_network=True, auto_start=False, pin="1008")
app.lan_addresses = lambda: ["192.168.20.31", "192.168.193.48", "10.144.38.72", "192.168.30.7"]  # background look-up
scheduler = app.Scheduler(store)
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)
spin(root, 1.0)  # let the background look-up finish first
ips =["192.168.20.31", "192.168.193.48", "10.144.38.72", "192.168.30.7"]
win.lan = list(ips)
win.refresh_connect()
spin(root)
box, buttons = remote_widgets(win)
check("one row with a list of addresses", box is not None and set(buttons) == {"Copy", "Open", "QR"}, buttons)
check("every address is in the list", list(box.cget("values")) == [f"http://{ip}:8091/control" for ip in ips],
      box.cget("values"))
check("the first address is shown first", box.get() == "http://192.168.20.31:8091/control")
box.current(2)
box.event_generate("<<ComboboxSelected>>")
spin(root)
buttons["Copy"].invoke()
check("Copy copies the picked address", root.clipboard_get() == "http://10.144.38.72:8091/control", root.clipboard_get())
buttons["Open"].invoke()
check("Open opens the picked address", opened[-1:] == ["http://10.144.38.72:8091/control"], opened)
note = " ".join(w.cget("text") for w in win.remote_frame.winfo_children() if isinstance(w, app.ttk.Label))
check("note says how many addresses", "4 addresses on this computer" in note and "PIN: 1008" in note, note)
check("no long list of addresses in the note any more", "other addresses" not in note, note)

win.refresh_connect()  # happens after many changes, e.g. playing a channel
spin(root)
box, buttons = remote_widgets(win)
check("the picked address is kept after a refresh", box.get() == "http://10.144.38.72:8091/control", box.get())

win.lan = ["192.168.20.31"]
win.refresh_connect()
spin(root)
box, buttons = remote_widgets(win)
check("one address: a plain row as before (with its QR)", box is None and set(buttons) == {"Copy", "Open", "QR"}, buttons)

win.shutdown_now("test done")
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
