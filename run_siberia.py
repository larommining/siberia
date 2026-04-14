"""
run_siberia.py — Locate the SIBERIA binary and run it with a CFG file.

Usage:
    python run_siberia.py --cfg <cfg_file> [--exe <path_to_siberia>]

SIBERIA is driven by piping the CFG file to its stdin:
    siberia < site.cfg

The script searches for the executable in standard build locations and
exits with the siberia return code.
"""

import argparse
import os
import subprocess
import sys


def find_siberia(user_path=None):
    """
    Return the path to the SIBERIA executable, or None if not found.
    Search order:
      1. User-supplied path (--exe)
      2. build/src/siberia(.exe)  (CMake default)
      3. siberia(.exe) on PATH
    """
    candidates = []
    if user_path:
        candidates.append(user_path)

    # Repo-relative build locations
    repo_root = os.path.dirname(os.path.abspath(__file__))
    for sub in ('build/src/siberia', 'build/siberia', 'src/siberia'):
        for ext in ('', '.exe'):
            candidates.append(os.path.join(repo_root, sub + ext))

    # PATH
    import shutil
    for name in ('siberia', 'siberia.exe'):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def run(args):
    exe = find_siberia(args.exe)
    if exe is None:
        print("ERROR: SIBERIA executable not found.")
        print("  Build it first with CMake, then pass --exe <path>, or")
        print("  ensure it is on your PATH.")
        sys.exit(1)

    cfg = os.path.abspath(args.cfg)
    if not os.path.isfile(cfg):
        print(f"ERROR: CFG file not found: {cfg}")
        sys.exit(1)

    print(f"SIBERIA binary : {exe}")
    print(f"Config file    : {cfg}")
    print(f"Running: {exe} < {cfg}\n")
    print("=" * 60)

    with open(cfg, 'r') as stdin_file:
        result = subprocess.run([exe], stdin=stdin_file)

    print("=" * 60)
    if result.returncode != 0:
        print(f"\nSIBERIA exited with return code {result.returncode}")
    else:
        print("\nSIBERIA finished successfully.")
    sys.exit(result.returncode)


def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument('--cfg', required=True, help='SIBERIA CFG file (stdin input)')
    p.add_argument('--exe', default=None,
                   help='Path to siberia executable (auto-detected if omitted)')
    return p.parse_args()


if __name__ == '__main__':
    run(parse_args())
