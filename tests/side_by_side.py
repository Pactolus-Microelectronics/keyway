"""Runs the classes of a test file at the same time, because most of the time goes into waiting.
With a name after the file, only that class or test runs."""
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor


def main(file, *classes):
    if len(sys.argv) > 1:
        return unittest.main(warnings="ignore")

    def run(c):
        return c, subprocess.run([sys.executable, file, c.__name__], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    failed = 0
    with ThreadPoolExecutor(4) as pool:
        for c, done in pool.map(run, classes):
            print(c.__name__ + ": " + done.stdout.strip("-.\n"), flush=True)
            failed += done.returncode != 0
    sys.exit(failed)
