"""Run a CLI command with no console window (pythonw), logging output to ~/.tradingagents/options/<log>.log.

    pythonw scripts/run_headless.py <log-name> <cli args...>
    e.g. pythonw scripts/run_headless.py bot options bot

Under pythonw, stdout/stderr are None and the first write (even during imports) kills the process, so the
streams are pointed at the log file before anything else is imported.
"""

import os
import sys

name = sys.argv[1] if len(sys.argv) > 1 else "headless"
log_dir = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
os.makedirs(log_dir, exist_ok=True)
fh = open(os.path.join(log_dir, f"{name}.log"), "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stdout or fh
sys.stderr = sys.stderr or fh

import logging  # noqa: E402

logging.basicConfig(stream=fh, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(repo)
sys.path.insert(0, repo)
sys.argv = ["tradingagents"] + sys.argv[2:]

from cli.main import app  # noqa: E402

try:
    app()
except SystemExit as exc:
    if exc.code not in (0, None):
        print(f"exited with {exc.code}", file=fh)
    raise
except Exception:
    import traceback

    traceback.print_exc(file=fh)
    raise
