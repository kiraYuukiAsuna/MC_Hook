#!/usr/bin/env python3
"""Convenience wrapper: list available MC projects as JSON."""
import os
import subprocess
import sys

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
launcher = os.path.join(project_root, "mc_launcher.py")

result = subprocess.run(
    [sys.executable, launcher, "--show-projects"],
    capture_output=True, text=True,
)
sys.stdout.write(result.stdout)
if result.stderr:
    sys.stderr.write(result.stderr)
sys.exit(result.returncode)
