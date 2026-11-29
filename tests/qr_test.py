"""Tests the QR codes made by the app (phone remote and full control page): known values from the QR standard,
and each code read back (format, mask, data, error correction) to get the address again."""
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


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


# 1. known values (the QR standard's tables and the well-known "HELLO WORLD" 1-Q example)
data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236]
check("Reed-Solomon matches the HELLO WORLD example", app._qr_remainder(data, app._qr_divisor(13))
      == [168, 72, 22, 82, 217, 54, 156, 0, 46, 15, 180, 122, 16])
level_m = ["101010000010010", "101000100100101", "101111001111100", "101101101001011",
           "100010111111001", "100000011001110", "100111110010111", "100101010100000"]
check("format bits for level M, masks 0-7", [format(app._qr_format_bits(m), "015b") for m in range(8)] == level_m)
check("format bits for level L, mask 4", format(app._qr_format_bits(4, level=1), "015b") == "110011000101111")
check("version 7 information", format(app._qr_version_bits(7), "018b") == "000111110010010100")
check("alignment positions", (app._qr_alignment(2), app._qr_alignment(7), app._qr_alignment(10))
      == ([6, 18], [6, 22, 38], [6, 28, 50]))
check("data capacity, versions 1-10 at level M", [app._qr_raw_modules(v) // 8 - app.QR_ECC_PER_BLOCK[v] * app.QR_BLOCKS[v]
                                                  for v in range(1, 11)] == [16, 28, 44, 64, 86, 108, 124, 154, 182, 216])


# 2. read each code back
def read_back(matrix):
    size = len(matrix)
    ver = (size - 17) // 4
    g = lambda x, y: int(matrix[y][x])  # noqa: E731
    one = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(14 - i, 8) for i in range(9, 15)]
    two = [(size - 1 - i, 8) for i in range(8)] + [(8, size - 15 + i) for i in range(8, 15)]
    bits1 = sum(g(x, y) << i for i, (x, y) in enumerate(one))
    bits2 = sum(g(x, y) << i for i, (x, y) in enumerate(two))
    assert bits1 == bits2, "the two format copies differ"
    mask = [app._qr_format_bits(m) for m in range(8)].index(bits1)
    assert g(8, size - 8) == 1, "dark module missing"
    fixed = [[False] * size for _ in range(size)]

    def area(x0, y0, x1, y1):
        for y in range(max(0, y0), min(size, y1 + 1)):
            for x in range(max(0, x0), min(size, x1 + 1)):
                fixed[y][x] = True
    area(0, 6, size - 1, 6)
    area(6, 0, 6, size - 1)
    area(0, 0, 8, 8)
    area(size - 8, 0, size - 1, 8)
    area(0, size - 8, 8, size - 1)
    align = app._qr_alignment(ver)
    for i, ax in enumerate(align):
        for j, ay in enumerate(align):
            if (i, j) not in ((0, 0), (0, len(align) - 1), (len(align) - 1, 0)):
                area(ax - 2, ay - 2, ax + 2, ay + 2)
    if ver >= 7:
        area(size - 11, 0, size - 9, 5)
        area(0, size - 11, 5, size - 9)
    bits = []
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if (right + 1) & 2 == 0 else vert
                if not fixed[y][x]:
                    bits.append(g(x, y) ^ int(app.QR_MASKS[mask](x, y)))
    raw = app._qr_raw_modules(ver) // 8
    codewords = [int("".join(map(str, bits[i * 8:i * 8 + 8])), 2) for i in range(raw)]
    n, ecc = app.QR_BLOCKS[ver], app.QR_ECC_PER_BLOCK[ver]
    short_n, short_len = n - raw % n, raw // n
    blocks, k = [[] for _ in range(n)], 0
    for i in range(short_len + 1):
        for j in range(n):
            if i == short_len - ecc and j < short_n:  # short blocks have one data codeword less
                continue
            blocks[j].append(codewords[k])
            k += 1
    stream = []
    for blk in blocks:
        part, check_words = blk[:-ecc], blk[-ecc:]
        assert app._qr_remainder(part, app._qr_divisor(ecc)) == check_words, "error correction doesn't match"
        stream += part
    bitstr = "".join(format(b, "08b") for b in stream)
    assert bitstr[:4] == "0100", "not byte mode"
    count_bits = 8 if ver < 10 else 16
    length = int(bitstr[4:4 + count_bits], 2)
    body = bitstr[4 + count_bits:4 + count_bits + 8 * length]
    return bytes(int(body[i:i + 8], 2) for i in range(0, len(body), 8)).decode("utf-8"), ver, mask


for text in ("http://192.168.20.31:8081/control", "http://192.168.193.48:8081/admin", "http://10.144.38.72:8081/control",
             "http://192.168.1.20:9091/control", "a" * 120):
    try:
        got, ver, mask = read_back(app.qr_matrix(text))
        check(f"reads back ({len(text)} chars, version {ver}, mask {mask})", got == text, got)
    except AssertionError as exc:
        check(f"reads back {text[:40]}", False, str(exc))
try:
    app.qr_matrix("x" * 300)
    check("too long is refused", False)
except ValueError:
    check("too long is refused", True)

# 3. the pop-up in the app
store = app.Store(tmp / "settings.json")
store.update(port=8094, allow_network=True, auto_start=False, pin="1008", admin_pin="1111")
app.lan_addresses = lambda: ["192.168.20.31", "10.144.38.72"]  # the app also looks them up in the background
scheduler = app.Scheduler(store)
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)
end = time.monotonic() + 1
while time.monotonic() < end:  # let the background look-up finish first
    root.update()
    time.sleep(0.02)
win.lan = ["192.168.20.31", "10.144.38.72"]
win.refresh_connect()
root.update()


def buttons(frame):
    row = frame.winfo_children()[0]
    return {k.cget("text"): k for k in row.winfo_children() if isinstance(k, app.ttk.Button)}, row


remote, row = buttons(win.remote_frame)
admin, _ = buttons(win.admin_frame)
check("QR button on the phone remote row", set(remote) == {"Copy", "Open", "QR"}, set(remote))
check("QR button on the full control row", set(admin) == {"Copy", "Open", "QR"}, set(admin))
box = next(k for k in row.winfo_children() if isinstance(k, app.ttk.Combobox))
box.current(1)
box.event_generate("<<ComboboxSelected>>")
before = set(root.winfo_children())
remote["QR"].invoke()
root.update()
dialogs = [w for w in root.winfo_children() if w not in before and isinstance(w, app.tk.Toplevel)]
check("QR pop-up opens", len(dialogs) == 1)
texts = []


def collect(widget):
    for child in widget.winfo_children():
        if isinstance(child, app.ttk.Label):
            texts.append(child.cget("text"))
        collect(child)


collect(dialogs[0])
check("pop-up shows the picked address and the PIN", "http://10.144.38.72:8094/control" in texts
      and any("remote PIN: 1008" in t for t in texts), texts)
canvas = next(c for c in dialogs[0].winfo_children()[0].winfo_children() if isinstance(c, app.tk.Canvas))
matrix = app.qr_matrix("http://10.144.38.72:8094/control")
check("pop-up draws that code", len(canvas.find_all()) == sum(sum(r) for r in matrix))
dialogs[0].destroy()
win.shutdown_now("test done")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
