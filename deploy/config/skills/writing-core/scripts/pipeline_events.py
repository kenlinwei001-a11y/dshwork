#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Append-only hash-chained event log for the section pipeline.

Each event has:
  seq, ts, type, section_id, actor, data, prev_hash, hash

`hash = sha256(canonical(event without hash))`, with the previous event's
hash as `prev_hash`.  The first event uses 64 zeros.
"""
from __future__ import annotations

import json
import pathlib
import threading

from pipeline_store import GENESIS, canon, now_iso, sha256_bytes


class EventLog:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._last = self._read_tail()

    def _read_tail(self):
        if not self.path.is_file():
            return {"seq": 0, "hash": GENESIS}
        last = None
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    last = line
        if not last:
            return {"seq": 0, "hash": GENESIS}
        try:
            obj = json.loads(last)
            return {"seq": int(obj.get("seq", 0)), "hash": obj.get("hash", GENESIS)}
        except Exception:
            return {"seq": 0, "hash": GENESIS}

    def append(self, event_type: str, section_id: str = None,
               actor: str = "pipeline", data=None) -> dict:
        with self._lock:
            seq = int(self._last.get("seq", 0)) + 1
            body = {
                "seq": seq,
                "ts": now_iso(),
                "type": event_type,
                "section_id": section_id,
                "actor": actor,
                "data": data or {},
                "prev_hash": self._last.get("hash", GENESIS),
            }
            digest = sha256_bytes(canon(body))
            event = dict(body)
            event["hash"] = digest
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")) + "\n")
                fh.flush()
            self._last = {"seq": seq, "hash": digest}
            return event

    def read(self):
        if not self.path.is_file():
            return []
        out = []
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    out.append({"_invalid": line})
        return out

    def verify(self) -> dict:
        events = self.read()
        errors = []
        prev = GENESIS
        for idx, ev in enumerate(events, 1):
            if "_invalid" in ev:
                errors.append({"seq": idx, "error": "invalid_json"})
                prev = None
                continue
            if ev.get("seq") != idx:
                errors.append({"seq": idx, "error": "bad_seq",
                               "actual": ev.get("seq")})
            if ev.get("prev_hash") != prev:
                errors.append({"seq": idx, "error": "bad_prev_hash"})
            body = {k: v for k, v in ev.items() if k != "hash"}
            expected = sha256_bytes(canon(body))
            if ev.get("hash") != expected:
                errors.append({"seq": idx, "error": "bad_hash"})
            prev = ev.get("hash")
        return {"ok": not errors, "events": len(events), "errors": errors}

    def last_seq(self) -> int:
        with self._lock:
            return int(self._last.get("seq", 0))
