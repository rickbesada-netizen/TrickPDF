"""Writes latest.json, which tells installed copies of TrickPDF about a new build.

Usage: python packaging/make_manifest.py VERSION BUILD OUT FILE...
"""
import hashlib
import json
import os
import sys

version, build, out, *files = sys.argv[1:]
info = {"version": version, "build": int(build), "files": {}}
for f in files:
    with open(f, "rb") as fh:
        data = fh.read()
    info["files"][os.path.basename(f)] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(info, fh, indent=1)
