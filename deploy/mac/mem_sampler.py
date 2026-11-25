"""Records YouTube OBS Server's memory, CPU, threads and open files over time (read-only, except an optional load
of small local requests like OBS's own). Usage: python3 mem_sampler.py PORT MINUTES INTERVAL_S LOAD_PER_S"""
import re
import subprocess
import sys
import threading
import time
import urllib.request

port, minutes, interval, load = int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
APP = r"YouTube OBS Server\.app/Contents/.*app\.py"


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def app_pid():
    out = run("pgrep", "-f", APP).split()
    return int(out[0]) if out else None


def cpu_seconds(pid):
    t = run("ps", "-o", "time=", "-p", str(pid)).strip()  # [[d-]h:]m:s.cc
    parts = [float(p) for p in t.replace("-", ":").split(":")]
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def sample(pid):
    rss_kb = int(run("ps", "-o", "rss=", "-p", str(pid)).strip() or 0)
    m = re.search(r"Footprint:\s*([\d.]+)\s*(KB|MB|GB)", run("footprint", str(pid)))
    foot = float(m.group(1)) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m.group(2)] if m else float("nan")
    threads = max(0, len(run("ps", "-M", "-p", str(pid)).strip().splitlines()) - 1)
    files = max(0, len(run("lsof", "-p", str(pid)).strip().splitlines()) - 1)
    return rss_kb / 1024, foot, threads, files


sent = [0]
stop_load = threading.Event()


def load_loop():
    paths = ["/api/route?path=/peace"] * 9 + ["/peace"]
    i = 0
    while not stop_load.is_set():
        start = time.time()
        for _ in range(int(load)):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{paths[i % 10]}", timeout=3).read()
                sent[0] += 1
            except Exception:  # noqa: BLE001
                pass
            i += 1
        time.sleep(max(0.0, 1 - (time.time() - start)))


pid = app_pid()
print(f"host {run('hostname', '-s').strip()} | app pid {pid} | port {port} | started {run('ps', '-o', 'etime=', '-p', str(pid)).strip()} ago")
print("min,rss_MB,footprint_MB,cpu_%,threads,open_files,load_requests")
rows = []
t0 = time.time()
c0, w0 = cpu_seconds(pid), time.time()
load_from, load_to = minutes * 0.25, minutes * 0.65
loader = None
while time.time() - t0 <= minutes * 60 + 1:
    elapsed = (time.time() - t0) / 60
    if load and loader is None and elapsed >= load_from:
        loader = threading.Thread(target=load_loop, daemon=True)
        loader.start()
    if loader and not stop_load.is_set() and elapsed >= load_to:
        stop_load.set()
    if app_pid() != pid:
        print("APP RESTARTED OR STOPPED")
        break
    c1, w1 = cpu_seconds(pid), time.time()
    cpu = 100 * (c1 - c0) / max(w1 - w0, 0.001)
    c0, w0 = c1, w1
    rss, foot, threads, files = sample(pid)
    rows.append((elapsed, rss, foot, cpu, threads, files, sent[0]))
    print(f"{elapsed:.1f},{rss:.1f},{foot:.1f},{cpu:.2f},{threads},{files},{sent[0]}", flush=True)
    time.sleep(interval)
stop_load.set()

if len(rows) > 2:
    first, last = rows[1], rows[-1]  # skip row 0 (its CPU covers time before the recording)
    cpus = [r[3] for r in rows[1:]]
    print(f"SUMMARY footprint {first[2]:.1f} -> {last[2]:.1f} MB (peak {max(r[2] for r in rows):.1f}), "
          f"rss {first[1]:.1f} -> {last[1]:.1f} MB, threads {first[4]} -> {last[4]}, open files {first[5]} -> {last[5]}, "
          f"cpu avg {sum(cpus) / len(cpus):.2f}% max {max(cpus):.2f}%, load requests {last[6]}")
