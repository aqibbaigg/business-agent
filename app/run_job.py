"""
Runs one pipeline command for the app and writes its output to a log file.

    python run_job.py <log file> <working dir> <command ...>

Ends the log with "__EXIT__ <code>" so the app knows when, and how, it finished.
"""

import os
import subprocess
import sys

log, cwd, *cmd = sys.argv[1:]
env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
with open(log, "a", encoding="utf-8", errors="replace") as out:
    code = 1
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
        for line in proc.stdout:
            out.write(line)
            out.flush()
        code = proc.wait()
    except Exception as e:  # the command could not even start
        out.write(f"\nCould not run the command: {e}\n")
    out.write(f"\n__EXIT__ {code}\n")
