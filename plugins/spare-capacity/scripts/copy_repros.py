#!/usr/bin/env python3
"""Copy a verifier's repro sources from the session scratchpad into the data folder.

Only regular source/text files are copied. Symlinks are never followed, so a link
in scratch can't pull a file from elsewhere on the machine into the data folder.
"""
import argparse
import json
import os
import shutil

KEEP_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".sql", ".md", ".txt", ".json"}
SKIP_DIRS = {"__pycache__", "node_modules", "venv", "site-packages", "dist", "build"}
MAX_FILE_BYTES = 200_000
MAX_FILES = 50


def copy_repros(src, dst):
    copied = []
    if not os.path.isdir(src):
        return copied
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            if len(copied) >= MAX_FILES:
                return copied
            path = os.path.join(root, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            if os.path.splitext(name)[1].lower() not in KEEP_EXT:
                continue
            if os.path.getsize(path) > MAX_FILE_BYTES:
                continue
            rel = os.path.relpath(path, src)
            out = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(path, out, follow_symlinks=False)
            copied.append(rel)
    return copied


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("src")
    p.add_argument("dst")
    args = p.parse_args()
    print(json.dumps(copy_repros(args.src, args.dst)))


if __name__ == "__main__":
    main()
