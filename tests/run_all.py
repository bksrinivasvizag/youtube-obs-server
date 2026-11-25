"""Runs every *_test.py in this folder against ../app.py and prints one line per test file.

    python tests/run_all.py

Each test uses its own temporary settings folder and free ports, so it never touches real settings. Some tests open
the app's window for a moment. On Windows and Linux the macOS parts are tested with a stand-in for the menu bar.
"""
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
app_dir = here.parent
failed = []
for test in sorted(here.glob("*_test.py")):
    result = subprocess.run([sys.executable, str(test), str(app_dir)], capture_output=True, text=True)
    lines = result.stdout.strip().splitlines()
    print(f"{test.name:24} {lines[-1] if lines else '(no output)'}")
    if result.returncode:
        failed.append(test.name)
        print("\n".join(line for line in lines if line.startswith("FAIL")))
        print(result.stderr[-1500:])
print("\nALL TEST FILES PASSED" if not failed else f"\nFAILED: {', '.join(failed)}")
sys.exit(1 if failed else 0)
