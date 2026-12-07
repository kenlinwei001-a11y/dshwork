#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Common audit-record contract checks shared by audit skills."""
import json
import pathlib
import re
import sys

p = pathlib.Path(sys.argv[1])
d = json.loads(p.read_text(encoding="utf-8"))
errs = []
if d.get("verdict") not in ("PASS", "FAIL", "CANNOT_AUDIT"):
    errs.append("verdict")
if not re.fullmatch(r"[0-9a-f]{64}", str((d.get("artifact") or {}).get("body_sha256", ""))):
    errs.append("body_sha256")
if (d.get("read_only_attestation") or {}).get("self_approved") is not False:
    errs.append("self_approved")
if d.get("verdict") == "PASS" and any(f.get("severity") == "blocker" for f in (d.get("findings") or [])):
    errs.append("pass_with_blocker")
for f in d.get("findings") or []:
    if not f.get("location") or not f.get("basis"):
        errs.append("finding_without_location_or_basis")
print("PASS" if not errs else "FAIL:" + ",".join(sorted(set(errs))))
sys.exit(0 if not errs else 1)
