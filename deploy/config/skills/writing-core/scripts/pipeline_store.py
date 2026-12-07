#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Artifact store for the section-level writing pipeline (stdlib only).

Layout (under a run directory):

  run.json
  current.json
  events.jsonl
  sections/<section>/
      contract.json
      argument.v1.json
      machine_a.v1.json
      qa.v1.json
      audit.v1.json
      draft.v1.md
      render_map.v1.json
      machine_b.v1.json
      qa_b.v1.json
      manifest.v1.json

Only `current.json` is mutable. Artifacts are immutable and versioned.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import tempfile
import threading
from datetime import datetime, timezone


GENESIS = "0" * 64


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def canon(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_text(path: pathlib.Path, text: str) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_json(path: pathlib.Path, data) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2,
                                       sort_keys=False) + "\n")


def read_json(path: pathlib.Path, default=None):
    path = pathlib.Path(path)
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _safe(name: str) -> str:
    """Keep section ids filesystem-safe without changing their display form."""
    return str(name).replace("/", "_").replace("\\", "_").strip() or "_"


class Store:
    def __init__(self, project, run_id: str, out_root=None):
        self.project = pathlib.Path(project).resolve()
        self.run_id = run_id
        if out_root:
            self.root = pathlib.Path(out_root).resolve() / run_id
        else:
            self.root = self.project / ".pipeline" / "runs" / run_id
        self.sections_root = self.root / "sections"
        self._lock = threading.RLock()

    # ---- setup ---------------------------------------------------------
    def ensure(self, sections=()) -> "Store":
        self.root.mkdir(parents=True, exist_ok=True)
        self.sections_root.mkdir(parents=True, exist_ok=True)
        for section in sections:
            self.section_dir(section).mkdir(parents=True, exist_ok=True)
        return self

    def section_dir(self, section: str) -> pathlib.Path:
        return self.sections_root / _safe(section)

    def rel(self, path: pathlib.Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    # ---- run/current ---------------------------------------------------
    def write_run(self, data) -> pathlib.Path:
        path = self.root / "run.json"
        atomic_write_json(path, data)
        return path

    def read_run(self):
        return read_json(self.root / "run.json", {})

    def set_current(self, section: str, state: dict) -> dict:
        with self._lock:
            path = self.root / "current.json"
            current = read_json(path, {}) or {}
            current.setdefault("run_id", self.run_id)
            current["updated_at"] = now_iso()
            current.setdefault("sections", {})[section] = state
            atomic_write_json(path, current)
            return current

    def get_current(self, section: str = None):
        current = read_json(self.root / "current.json", {}) or {}
        if section is None:
            return current
        return (current.get("sections") or {}).get(section)

    # ---- artifacts -----------------------------------------------------
    def artifact_path(self, section: str, kind: str, version: int,
                      ext: str = "json") -> pathlib.Path:
        return self.section_dir(section) / f"{kind}.v{version}.{ext}"

    def write_json_artifact(self, section: str, kind: str, version: int,
                            data) -> dict:
        path = self.artifact_path(section, kind, version, "json")
        atomic_write_json(path, data)
        return {"path": path, "rel": self.rel(path),
                "sha256": sha256_file(path)}

    def write_text_artifact(self, section: str, kind: str, version: int,
                            text: str) -> dict:
        path = self.artifact_path(section, kind, version, "md")
        atomic_write_text(path, text)
        return {"path": path, "rel": self.rel(path),
                "sha256": sha256_file(path)}

    def read_artifact(self, section: str, kind: str, version: int,
                      ext: str = "json"):
        path = self.artifact_path(section, kind, version, ext)
        if ext == "json":
            return read_json(path)
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def write_manifest(self, section: str, version: int, manifest: dict) -> dict:
        path = self.artifact_path(section, "manifest", version, "json")
        atomic_write_json(path, manifest)
        return {"path": path, "rel": self.rel(path),
                "sha256": sha256_file(path)}

    def read_manifest(self, section: str, version: int = None):
        if version is None:
            cur = self.get_current(section) or {}
            version = cur.get("version")
        if not version:
            return None
        return read_json(self.artifact_path(section, "manifest", version, "json"))

    def has_artifact(self, section: str, kind: str, version: int = None) -> bool:
        if version is None:
            cur = self.get_current(section) or {}
            version = cur.get("version")
        return bool(version) and self.artifact_path(section, kind, version, "json").is_file()

    # ---- chapter views -------------------------------------------------
    def write_view(self, name: str, text: str) -> pathlib.Path:
        path = self.root / name
        atomic_write_text(path, text)
        return path

    def read_view(self, name: str) -> str:
        path = self.root / name
        return path.read_text(encoding="utf-8") if path.is_file() else ""
