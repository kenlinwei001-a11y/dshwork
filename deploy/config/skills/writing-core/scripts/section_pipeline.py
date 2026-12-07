#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Section-level writing pipeline v2 (MVP).

Commands:
  plan    --project P --config pipeline.json [--force]
  run     --project P --config pipeline.json [--lanes N] [--sections ...]
  resume  --project P --run RUN_ID
  status  --project P [--run RUN_ID]
  export  --project P --run RUN_ID [--out FILE]
  verify  --project P --run RUN_ID

The default adapters are deterministic fixtures:
  argument = load project/_argument/<section>.json (legacy schema accepted)
  qa/audit = rule-based checks
  render   = deterministic template

They are intentionally replaceable: a real LLM adapter only needs to return
the same normalized argument / findings / Markdown contract.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from pipeline_events import EventLog  # noqa: E402
import pipeline_adapters as adapters  # noqa: E402
import chapter_consistency  # noqa: E402
from pipeline_stages import (  # noqa: E402
    build_context, contract_from_argument, machine_a, machine_b,
    normalize_argument, proof_debt, publish_gate, qa_b, repair_argument,
)
from pipeline_store import (  # noqa: E402
    Store, atomic_write_json, atomic_write_text, canon, now_iso, read_json,
    sha256_bytes, sha256_file,
)

_VIEW_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Config / plan
# ---------------------------------------------------------------------------

def load_config(path) -> dict:
    path = pathlib.Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SystemExit("YAML config requires PyYAML; use JSON instead") from exc
        return yaml.safe_load(text)
    return json.loads(text)


def section_specs(config: dict, project: pathlib.Path) -> list:
    raw = (config.get("chapter") or {}).get("sections")
    if raw:
        out = []
        for item in raw:
            if isinstance(item, str):
                out.append({"id": item, "title": item, "risk_tier": "R2"})
            else:
                out.append({
                    "id": str(item.get("id") or item.get("section")),
                    "title": item.get("title") or str(item.get("id")),
                    "risk_tier": item.get("risk_tier") or "R2",
                    "depends_on": item.get("depends_on") or [],
                    "priority": item.get("priority") or 10,
                })
        return out
    # discover from _argument/*.json
    out = []
    for path in sorted((project / "_argument").glob("*.json")):
        if path.name.startswith("_"):
            continue
        out.append({"id": path.stem, "title": path.stem,
                    "risk_tier": "R2", "depends_on": [], "priority": 10})
    return out


def _read_fixture_argument(project: pathlib.Path, section: str, config: dict) -> dict:
    """Read the authored argument fixture (used to build contracts at plan time)."""
    rel = ((config.get("pipeline") or {}).get("fixture_argument_path")
           or "_argument/{section}.json")
    path = (project / rel.format(section=section)).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"argument fixture not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("argument"), dict):
        raw = raw["argument"]
    return raw


def _read_argument_source(project: pathlib.Path, section: str, config: dict) -> dict:
    # Backward-compatible helper used by tests; stage execution uses the
    # configured adapter directly.
    return adapters.argument_source(project, section, {}, config)


def _shared_facts_from_db(project: pathlib.Path) -> dict:
    db_path = project / "报告上下文.db"
    out = {}
    if not db_path.is_file():
        return out
    import sqlite3
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            for pid, section, subject, value, unit in conn.execute(
                    "select pid, section, subject, value, unit from facts"):
                if pid:
                    out[str(pid)] = {"section": section, "subject": subject,
                                     "value": value, "unit": unit}
        finally:
            conn.close()
    except Exception:
        return out
    return out


def cmd_plan(project, config_path, force=False) -> dict:
    project = pathlib.Path(project).resolve()
    config = load_config(config_path)
    plan_root = project / ".pipeline" / "plan"
    plan_path = plan_root / "chapter_plan.json"
    if plan_path.is_file() and not force:
        return {"ok": True, "plan": str(plan_path), "reused": True}

    specs = section_specs(config, project)
    if not specs:
        raise SystemExit("no sections found; add chapter.sections or _argument/*.json")

    plan_root.mkdir(parents=True, exist_ok=True)
    contracts = {}
    for spec in specs:
        raw = _read_fixture_argument(project, spec["id"], config)
        contract = contract_from_argument(raw, spec["id"], spec.get("title"))
        cpath = plan_root / "sections" / spec["id"] / "contract.json"
        atomic_write_json(cpath, contract)
        contracts[spec["id"]] = str(cpath.relative_to(project))

    shared_rel = (config.get("chapter") or {}).get("shared_facts")
    if shared_rel and (project / shared_rel).is_file():
        shared_path = project / shared_rel
    else:
        shared_path = plan_root / "shared_facts.json"
        atomic_write_json(shared_path, _shared_facts_from_db(project))
        shared_rel = str(shared_path.relative_to(project))

    numbering_rel = (config.get("chapter") or {}).get("numbering")
    if not (numbering_rel and (project / numbering_rel).is_file()):
        numbering_rel = str((plan_root / "numbering.json").relative_to(project))
        atomic_write_json(project / numbering_rel, {"tables": [], "figures": []})

    glossary_rel = (config.get("chapter") or {}).get("glossary")
    if not (glossary_rel and (project / glossary_rel).is_file()):
        glossary_rel = str((plan_root / "glossary.json").relative_to(project))
        atomic_write_json(project / glossary_rel, {"banned_terms": []})

    ruleset = config.get("pipeline") or {}
    ruleset_path = plan_root / "ruleset.json"
    atomic_write_json(ruleset_path, ruleset)
    ruleset_sha = sha256_bytes(canon(ruleset))

    plan = {
        "schema_version": "2.0",
        "chapter_id": (config.get("chapter") or {}).get("id") or "chapter",
        "title": (config.get("chapter") or {}).get("title") or "",
        "created_at": now_iso(),
        "sections": [
            {
                "section_id": s["id"],
                "title": s.get("title") or s["id"],
                "risk_tier": s.get("risk_tier") or "R2",
                "depends_on": s.get("depends_on") or [],
                "priority": s.get("priority") or 10,
                "contract_ref": contracts[s["id"]],
            }
            for s in specs
        ],
        "shared_facts_ref": str(pathlib.Path(shared_rel).relative_to(project))
        if pathlib.Path(shared_rel).is_absolute() else shared_rel,
        "numbering_ref": numbering_rel,
        "glossary_ref": glossary_rel,
        "ruleset_ref": str(ruleset_path.relative_to(project)),
        "ruleset_sha256": ruleset_sha,
        "config_path": str(pathlib.Path(config_path).resolve()),
    }
    plan["sha256"] = sha256_bytes(canon(plan))
    atomic_write_json(plan_path, plan)
    return {"ok": True, "plan": str(plan_path), "reused": False,
            "sections": [s["section_id"] for s in plan["sections"]],
            "sha256": plan["sha256"]}


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def _load_plan(project, config_path) -> dict:
    plan_path = project / ".pipeline" / "plan" / "chapter_plan.json"
    if not plan_path.is_file():
        cmd_plan(project, config_path)
    return read_json(plan_path)


def _contract(project, plan, section) -> dict:
    spec = next((s for s in plan["sections"] if s["section_id"] == section), None)
    if not spec:
        raise KeyError(f"section not in plan: {section}")
    return read_json(project / spec["contract_ref"])


def _write_run_views(store, plan, current) -> None:
    with _VIEW_LOCK:
        order = [s["section_id"] for s in plan["sections"]]
        published = []
        drafts = []
        status_rows = []
        for sid in order:
            state = (current.get("sections") or {}).get(sid) or {}
            manifest = None
            if state.get("manifest"):
                manifest = read_json(store.root / state["manifest"])
            draft = None
            if state.get("version"):
                draft = store.read_artifact(sid, "draft", state["version"], "md")
            if state.get("state") == "published" and draft:
                published.append(draft)
                badge = "已发布"
            elif draft:
                drafts.append(draft)
                badge = "待审计"
            else:
                badge = state.get("state") or "queued"
            status_rows.append({
                "section": sid,
                "state": state.get("state") or "queued",
                "version": state.get("version") or "",
                "badge": badge,
                "audit": ((manifest or {}).get("verdict") or {}).get("audit", ""),
                "qa": ((manifest or {}).get("verdict") or {}).get("qa", ""),
                "chars": ((manifest or {}).get("proof") or {}).get("body_chars", ""),
            })

        title = plan.get("title") or plan.get("chapter_id") or ""
        chapter = (f"# {title}\n\n" if title else "") + "\n\n".join(published).strip() + "\n"
        store.write_view("chapter_view.md", chapter)
        draft_view = (f"# {title}（草稿视图）\n\n" if title else "") + \
            "\n\n".join(drafts).strip() + "\n"
        store.write_view("draft_view.md", draft_view)
        lines = ["# 节状态看板", "",
                 "| 节 | 状态 | 版本 | 审计 | QA | 字数 | 标记 |",
                 "|---|---|---|---|---|---|---|"]
        for r in status_rows:
            lines.append("| {section} | {state} | {version} | {audit} | {qa} | {chars} | {badge} |".format(**r))
        store.write_view("status.md", "\n".join(lines) + "\n")


def _publish_section(store, plan, events, section, version, arg, artifacts,
                     machine_a_r, qa_r, audit_r, machine_b_r, qa_b_r,
                     body_chars) -> dict:
    gate = publish_gate(machine_a_r, qa_r, audit_r, machine_b_r, qa_b_r, arg)
    if not gate["ok"]:
        return {"ok": False, "blockers": gate["blockers"],
                "proof_debt": gate["proof_debt"]}
    debt = proof_debt(arg)
    claims = arg.get("claims") or []
    quality = 1.0 if not claims else max(0.0, 1.0 - debt["debt"] / len(claims))
    proof_bundle = {
        "schema_version": "1.0",
        "section_id": section,
        "version": version,
        "claims": [
            {"claim_id": c.get("claim_id"), "status": c.get("status"),
             "evidence_refs": c.get("evidence_refs") or [],
             "calculation_refs": c.get("calculation_refs") or [],
             "standard_refs": c.get("standard_refs") or [],
             "text": c.get("statement") or ""}
            for c in claims
        ],
        "conflicts": arg.get("conflicts") or [],
        "gaps": arg.get("gaps") or [],
        "audits": [
            {"verdict": a.get("verdict"), "signature": a.get("signature")}
            for a in (audit_r.get("audits") or [audit_r])
        ],
        "proof_debt": debt,
        "created_at": now_iso(),
    }
    pb = store.write_json_artifact(section, "proof_bundle", version, proof_bundle)
    artifacts = dict(artifacts)
    artifacts["proof_bundle"] = pb
    manifest = {
        "schema_version": "2.0",
        "section_id": section,
        "version": version,
        "state": "published",
        "artifacts": {k: v["rel"] for k, v in artifacts.items()},
        "hashes": {k: v["sha256"] for k, v in artifacts.items()},
        "verdict": {
            "machine_a": machine_a_r.get("verdict"),
            "qa": qa_r.get("verdict"),
            "audit": audit_r.get("verdict"),
            "machine_b": machine_b_r.get("verdict"),
            "qa_b": qa_b_r.get("verdict"),
        },
        "proof": {
            "claims": len(claims),
            "supported": sum(1 for c in claims
                             if c.get("status") in ("supported", "partial", "conflict")),
            "proof_debt": debt["debt"],
            "quality": round(quality, 4),
            "body_chars": body_chars,
            "proof_bundle": pb["rel"],
        },
        "audit_signature": audit_r.get("signature"),
        "published_at": now_iso(),
    }
    m = store.write_manifest(section, version, manifest)
    store.set_current(section, {
        "state": "published", "version": version,
        "manifest": m["rel"], "updated_at": now_iso(),
    })
    events.append("section.published", section, actor="publisher",
                  data={"version": version, "manifest": m["rel"],
                        "quality": manifest["proof"]["quality"]})
    _write_run_views(store, plan, store.get_current())
    return {"ok": True, "manifest": manifest, "manifest_path": m["rel"]}


def _blocked(store, events, section, version, reason, findings=None,
             detail=None) -> dict:
    payload = {"schema_version": "2.0", "section_id": section,
               "version": version, "reason": reason,
               "findings": findings or [], "detail": detail or "",
               "blocked_at": now_iso()}
    out = store.write_json_artifact(section, "blocked", version, payload)
    store.set_current(section, {
        "state": "blocked", "version": version,
        "blocked": out["rel"], "reason": reason, "updated_at": now_iso(),
    })
    events.append("section.blocked", section, actor="pipeline",
                  data={"version": version, "reason": reason,
                        "findings": (findings or [])[:5]})
    return {"ok": False, "state": "blocked", "reason": reason,
            "findings": findings or []}


def _merge_audits(a: dict, b: dict) -> dict:
    findings = list(a.get("findings") or []) + list(b.get("findings") or [])
    verdict = "pass" if (a.get("verdict") == "pass" and
                         b.get("verdict") == "pass") else "fail"
    sig = "sha256:" + sha256_bytes(canon({
        "a": a.get("signature"), "b": b.get("signature")}))
    return {"verdict": verdict, "findings": findings, "signature": sig,
            "audits": [a, b], "checked_at": now_iso()}


def _review(arg: dict, ctx, config: dict, risk_tier: str) -> tuple:
    """QA + independent audit.  R3 sections get two independent audits."""
    if risk_tier == "R3":
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_qa = pool.submit(adapters.qa_stage, arg, ctx, config)
            f_a = pool.submit(adapters.audit_stage, arg, ctx, config, "A")
            f_b = pool.submit(adapters.audit_stage, arg, ctx, config, "B")
            qa_r = f_qa.result()
            a_r = f_a.result()
            b_r = f_b.result()
        return qa_r, _merge_audits(a_r, b_r), [a_r, b_r]
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_qa = pool.submit(adapters.qa_stage, arg, ctx, config)
        f_au = pool.submit(adapters.audit_stage, arg, ctx, config)
        qa_r = f_qa.result()
        au_r = f_au.result()
    return qa_r, au_r, [au_r]


def _write_reviews(store, events, section, version, qa_r, au_r, audits):
    qa_path = store.write_json_artifact(section, "qa", version, qa_r)
    for idx, audit in enumerate(audits or [], 1):
        store.write_json_artifact(section, "audit_" + chr(64 + idx), version, audit)
    au_path = store.write_json_artifact(section, "audit", version, au_r)
    events.append("section.qa", section, actor="qa",
                  data={"verdict": qa_r.get("verdict"),
                        "artifact": qa_path["rel"]})
    events.append("section.audit", section, actor="auditor",
                  data={"verdict": au_r.get("verdict"),
                        "audits": len(audits or []),
                        "artifact": au_path["rel"]})
    return qa_path, au_path


def _process_section(project, plan, config, store, events, section,
                     crash_after=None) -> dict:
    contract = _contract(project, plan, section)
    ctx = build_context(project, section, contract, config)
    version = 1
    t0 = time.perf_counter()
    timings = {}
    risk_tier = next((s.get("risk_tier") for s in plan["sections"]
                      if s["section_id"] == section), "R2")
    store.section_dir(section).mkdir(parents=True, exist_ok=True)

    store.set_current(section, {"state": "queued", "version": version,
                                "updated_at": now_iso()})
    events.append("section.queued", section, actor="scheduler",
                  data={"risk_tier": risk_tier})

    try:
        # S1: argument (fixture adapter)
        raw = adapters.argument_source(project, section, contract, config)
        arg = normalize_argument(raw, ctx)
        arg_path = store.write_json_artifact(section, "argument", version, arg)
        events.append("section.argument.ready", section, actor="writer",
                      data={"version": version, "claims": len(arg.get("claims") or []),
                            "artifact": arg_path["rel"]})
        timings["argument_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        store.set_current(section, {"state": "arguing", "version": version,
                                    "updated_at": now_iso()})
        if crash_after == "argument":
            os._exit(17)

        # S2: machine A
        ma = machine_a(arg, ctx)
        ma_path = store.write_json_artifact(section, "machine_a", version, ma)
        events.append("section.machine_a", section, actor="machine",
                      data={"verdict": ma.get("verdict"),
                            "artifact": ma_path["rel"]})
        repair_rounds = 0
        max_repair = int((config.get("pipeline") or {}).get("max_repair", 2))
        while ma.get("verdict") != "pass":
            if repair_rounds >= max_repair:
                return _blocked(store, events, section, version,
                                "machine_a_failed", ma.get("findings"),
                                {"max_repair": max_repair})
            arg, changed = repair_argument(arg, ma.get("findings") or [], ctx)
            repair_rounds += 1
            events.append("section.repair", section, actor="repairer",
                          data={"round": repair_rounds, "changed": changed,
                                "stage": "machine_a"})
            if not changed:
                return _blocked(store, events, section, version,
                                "machine_a_unrepairable", ma.get("findings"))
            version += 1
            arg_path = store.write_json_artifact(section, "argument", version, arg)
            ma = machine_a(arg, ctx)
            ma_path = store.write_json_artifact(section, "machine_a", version, ma)
            events.append("section.machine_a", section, actor="machine",
                          data={"verdict": ma.get("verdict"),
                                "version": version,
                                "artifact": ma_path["rel"]})

        timings["machine_a_ms"] = round(
            (time.perf_counter() - t0) * 1000 -
            timings.get("argument_ms", 0), 1)

        # S3: QA and audit in parallel (blind); R3 gets two audits.
        review_t0 = time.perf_counter()
        qa_r, au_r, audits = _review(arg, ctx, config, risk_tier)
        timings["review_ms"] = round((time.perf_counter() - review_t0) * 1000, 1)
        qa_path, au_path = _write_reviews(store, events, section, version,
                                          qa_r, au_r, audits)
        while qa_r.get("verdict") != "pass" or au_r.get("verdict") != "pass":
            if repair_rounds >= max_repair:
                return _blocked(store, events, section, version,
                                "review_failed", qa_r.get("findings", []) +
                                au_r.get("findings", []),
                                {"max_repair": max_repair})
            findings = (qa_r.get("findings") or []) + (au_r.get("findings") or [])
            arg, changed = repair_argument(arg, findings, ctx)
            repair_rounds += 1
            events.append("section.repair", section, actor="repairer",
                          data={"round": repair_rounds, "changed": changed,
                                "stage": "review"})
            if not changed:
                return _blocked(store, events, section, version,
                                "review_unrepairable", findings)
            version += 1
            arg_path = store.write_json_artifact(section, "argument", version, arg)
            ma = machine_a(arg, ctx)
            ma_path = store.write_json_artifact(section, "machine_a", version, ma)
            if ma.get("verdict") != "pass":
                return _blocked(store, events, section, version,
                                "machine_a_after_repair", ma.get("findings"))
            qa_r, au_r, audits = _review(arg, ctx, config, risk_tier)
            qa_path, au_path = _write_reviews(store, events, section, version,
                                              qa_r, au_r, audits)

        # S5: render
        store.set_current(section, {"state": "rendering", "version": version,
                                    "updated_at": now_iso()})
        render_t0 = time.perf_counter()
        draft, render_map = adapters.render_stage(arg, ctx, config)
        timings["render_ms"] = round((time.perf_counter() - render_t0) * 1000, 1)
        draft_path = store.write_text_artifact(section, "draft", version, draft)
        rm_path = store.write_json_artifact(section, "render_map", version, render_map)
        events.append("section.render.ready", section, actor="renderer",
                      data={"version": version, "artifact": draft_path["rel"],
                            "paragraphs": len(render_map.get("paragraphs") or [])})
        # Section-level streaming: the draft is visible before the prose gate
        # and before the audit finishes.
        store.set_current(section, {"state": "prose_gate", "version": version,
                                    "draft": draft_path["rel"],
                                    "updated_at": now_iso()})
        _write_run_views(store, plan, store.get_current())

        # S6: prose gate
        mb = machine_b(arg, draft, render_map, ctx)
        qb = qa_b(draft, render_map, ctx)
        mb_path = store.write_json_artifact(section, "machine_b", version, mb)
        qb_path = store.write_json_artifact(section, "qa_b", version, qb)
        events.append("section.machine_b", section, actor="machine",
                      data={"verdict": mb.get("verdict"),
                            "artifact": mb_path["rel"]})
        if mb.get("verdict") != "pass":
            return _blocked(store, events, section, version,
                            "prose_failed", mb.get("findings"))

        # S7: publish
        artifacts = {
            "argument": arg_path, "machine_a": ma_path, "qa": qa_path,
            "audit": au_path, "draft": draft_path, "render_map": rm_path,
            "machine_b": mb_path, "qa_b": qb_path,
        }
        timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        pub = _publish_section(store, plan, events, section, version, arg,
                               artifacts, ma, qa_r, au_r, mb, qb,
                               mb.get("body_chars", 0))
        if not pub.get("ok"):
            return _blocked(store, events, section, version,
                            "publish_gate_failed", [], pub)
        return {"ok": True, "section": section, "version": version,
                "manifest": pub["manifest"], "risk_tier": risk_tier,
                "timings": timings}
    except Exception as exc:  # noqa: BLE001
        return _blocked(store, events, section, version, "exception",
                        detail={"error": str(exc),
                                "traceback": traceback.format_exc()[-4000:]})


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_run(project, config_path, sections=None, lanes=None, run_id=None,
            resume=False, crash_after=None) -> dict:
    project = pathlib.Path(project).resolve()
    config = load_config(config_path)
    plan = _load_plan(project, config_path)
    run_id = run_id or ("run-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    store = Store(project, run_id).ensure()
    events = EventLog(store.root / "events.jsonl")
    selected = sections or [s["section_id"] for s in plan["sections"]]
    if not resume:
        atomic_write_json(store.root / "chapter_plan.json", plan)
        store.write_run({
            "run_id": run_id, "project": str(project),
            "chapter_id": plan.get("chapter_id"),
            "plan_sha256": plan.get("sha256"),
            "config": str(pathlib.Path(config_path).resolve()),
            "sections": selected,
            "started_at": now_iso(),
        })
    else:
        run_meta = store.read_run()
        selected = run_meta.get("sections") or selected
    current = store.get_current()
    pending = [s for s in selected
               if (current.get("sections", {}).get(s) or {}).get("state")
               not in ("published", "blocked")]
    if not pending:
        _write_run_views(store, plan, current)
        return {"ok": True, "run_id": run_id, "published": 0,
                "skipped": len(selected), "sections": {}}

    events.append("run.started", actor="scheduler",
                  data={"run_id": run_id, "sections": pending,
                        "lanes": lanes or (config.get("pipeline") or {}).get("lanes", 2)})
    lanes = int(lanes or (config.get("pipeline") or {}).get("lanes", 2))
    lanes = max(1, min(lanes, 32))
    results = {}
    with ThreadPoolExecutor(max_workers=lanes) as pool:
        futs = {pool.submit(_process_section, project, plan, config, store,
                            events, sid, crash_after): sid for sid in pending}
        for fut in as_completed(futs):
            sid = futs[fut]
            try:
                results[sid] = fut.result()
            except Exception as exc:  # noqa: BLE001
                results[sid] = {"ok": False, "section": sid,
                                "error": str(exc)}
            _write_run_views(store, plan, store.get_current())

    final = store.get_current()
    _write_run_views(store, plan, final)
    consistency = chapter_consistency.check(store, plan, final)
    atomic_write_json(store.root / "chapter_consistency.json", consistency)
    events.append("chapter.consistency", actor="consistency",
                  data={"ok": consistency.get("ok"),
                        "conflicts": len(consistency.get("conflicts") or [])})
    published = sum(1 for r in results.values() if r.get("ok"))
    blocked = sum(1 for r in results.values()
                  if r.get("state") == "blocked" or r.get("ok") is False)
    events.append("run.finished", actor="scheduler",
                  data={"published": published, "blocked": blocked,
                        "total": len(results)})
    run_meta = store.read_run() or {}
    started_at = run_meta.get("started_at") or now_iso()
    finished_at = now_iso()
    try:
        elapsed = (datetime.fromisoformat(finished_at)
                   - datetime.fromisoformat(started_at)).total_seconds()
    except Exception:
        elapsed = None
    first_pub = next((e for e in events.read()
                      if e.get("type") == "section.published"), None)
    ttfv = None
    if first_pub:
        try:
            ttfv = (datetime.fromisoformat(first_pub["ts"])
                    - datetime.fromisoformat(started_at)).total_seconds()
        except Exception:
            ttfv = None
    summary = {
        "ok": blocked == 0,
        "run_id": run_id,
        "lanes": lanes,
        "total": len(results),
        "published": published,
        "blocked": blocked,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_sec": round(elapsed, 3) if elapsed is not None else None,
        "ttfv_sec": round(ttfv, 3) if ttfv is not None else None,
        "consistency": consistency,
        "sections": {k: {"ok": v.get("ok"),
                         "state": v.get("state") or
                         ("published" if v.get("ok") else "blocked"),
                         "version": v.get("version"),
                         "risk_tier": v.get("risk_tier"),
                         "timings": v.get("timings") or {}}
                     for k, v in results.items()},
        "chapter_view": str(store.root / "chapter_view.md"),
        "status_view": str(store.root / "status.md"),
    }
    # Quality metrics: these are the numbers we refuse to trade away for speed.
    evs = events.read()
    repairs = sum(1 for e in evs if e.get("type") == "section.repair")
    published_rows = [v for v in summary["sections"].values()
                      if v.get("state") == "published"]
    first_pass = sum(1 for v in published_rows if v.get("version") == 1)
    debt_total = 0
    for sid, state in (final.get("sections") or {}).items():
        if state.get("manifest"):
            m = read_json(store.root / state["manifest"], {}) or {}
            debt_total += int((m.get("proof") or {}).get("proof_debt") or 0)
    total = max(1, len(summary["sections"]))
    summary["quality_metrics"] = {
        "first_pass_audit_rate": round(first_pass / max(1, len(published_rows)), 4),
        "repair_rate": round(repairs / total, 4),
        "blocked_rate": round(blocked / total, 4),
        "proof_debt_total": debt_total,
        "published": published,
        "blocked": blocked,
    }
    atomic_write_json(store.root / "summary.json", summary)
    atomic_write_json(store.root / "metrics.json", {
        "run_id": run_id, "lanes": lanes,
        "total": len(results), "published": published, "blocked": blocked,
        "started_at": started_at, "finished_at": finished_at,
        "elapsed_sec": summary["elapsed_sec"],
        "ttfv_sec": summary["ttfv_sec"],
        "quality_metrics": summary["quality_metrics"],
        "sections": summary["sections"],
    })
    return summary


def list_runs(project) -> list:
    root = pathlib.Path(project).resolve() / ".pipeline" / "runs"
    if not root.is_dir():
        return []
    return sorted([p.name for p in root.iterdir() if p.is_dir()], reverse=True)


def _latest_run(project):
    runs = list_runs(project)
    return runs[0] if runs else None


def cmd_status(project, run_id=None) -> dict:
    project = pathlib.Path(project).resolve()
    run_id = run_id or _latest_run(project)
    if not run_id:
        return {"ok": False, "error": "no runs"}
    store = Store(project, run_id)
    current = store.get_current()
    rows = []
    for sid, state in (current.get("sections") or {}).items():
        rows.append({"section": sid, **state})
    return {"ok": True, "run_id": run_id,
            "events": EventLog(store.root / "events.jsonl").last_seq(),
            "sections": rows}


def cmd_verify(project, run_id=None) -> dict:
    project = pathlib.Path(project).resolve()
    run_id = run_id or _latest_run(project)
    if not run_id:
        return {"ok": False, "error": "no runs"}
    store = Store(project, run_id)
    return EventLog(store.root / "events.jsonl").verify()


def cmd_consistency(project, run_id=None) -> dict:
    project = pathlib.Path(project).resolve()
    run_id = run_id or _latest_run(project)
    if not run_id:
        return {"ok": False, "error": "no runs"}
    store = Store(project, run_id)
    plan = read_json(store.root / "chapter_plan.json", {}) or {}
    return chapter_consistency.check(store, plan, store.get_current())


def cmd_export(project, run_id=None, out=None) -> dict:
    project = pathlib.Path(project).resolve()
    run_id = run_id or _latest_run(project)
    if not run_id:
        return {"ok": False, "error": "no runs"}
    store = Store(project, run_id)
    plan = read_json(store.root / "chapter_plan.json", {})
    current = store.get_current()
    chunks = []
    missing = []
    for spec in plan.get("sections") or []:
        sid = spec["section_id"]
        state = (current.get("sections") or {}).get(sid) or {}
        if state.get("state") != "published":
            missing.append(sid)
            continue
        draft = store.read_artifact(sid, "draft", state.get("version"), "md")
        if draft:
            chunks.append(draft.rstrip())
    text = "\n\n".join(chunks).strip() + "\n"
    out_path = pathlib.Path(out) if out else (store.root / "chapter_export.md")
    atomic_write_text(out_path, text)
    return {"ok": True, "run_id": run_id, "out": str(out_path),
            "published": len(chunks), "missing": missing}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan")
    p.add_argument("--project", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("run")
    p.add_argument("--project", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--lanes", type=int)
    p.add_argument("--sections", help="comma-separated section ids")
    p.add_argument("--run-id")
    p.add_argument("--crash-after", choices=["argument"])

    p = sub.add_parser("resume")
    p.add_argument("--project", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--lanes", type=int)

    p = sub.add_parser("status")
    p.add_argument("--project", required=True)
    p.add_argument("--run-id")

    p = sub.add_parser("verify")
    p.add_argument("--project", required=True)
    p.add_argument("--run-id")

    p = sub.add_parser("consistency")
    p.add_argument("--project", required=True)
    p.add_argument("--run-id")

    p = sub.add_parser("export")
    p.add_argument("--project", required=True)
    p.add_argument("--run-id")
    p.add_argument("--out")

    args = parser.parse_args(argv)
    if args.cmd == "plan":
        out = cmd_plan(args.project, args.config, args.force)
    elif args.cmd == "run":
        sections = [s.strip() for s in args.sections.split(",") if s.strip()] \
            if args.sections else None
        out = cmd_run(args.project, args.config, sections, args.lanes,
                      args.run_id, crash_after=args.crash_after)
    elif args.cmd == "resume":
        out = cmd_run(args.project, args.config, None, args.lanes,
                      args.run_id, resume=True)
    elif args.cmd == "status":
        out = cmd_status(args.project, args.run_id)
    elif args.cmd == "verify":
        out = cmd_verify(args.project, args.run_id)
    elif args.cmd == "consistency":
        out = cmd_consistency(args.project, args.run_id)
    elif args.cmd == "export":
        out = cmd_export(args.project, args.run_id, args.out)
    else:
        parser.error("unknown command")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
