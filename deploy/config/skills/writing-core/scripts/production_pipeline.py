#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A6 production pipeline: profile -> applicability -> calculation -> graph -> verification.

This tool wires the deterministic A2-A5 engines together and emits one
machine-readable manifest that a writing/audit stage can consume:

    Project Profile
    -> Applicability Matrix        (build_applicability.py)
    -> Calculation Result          (calculation_engine.py, when requests exist)
    -> Claim Dependency Graph      (claim_graph.py)
    -> Verification Result         (verification_engine.py)
    -> Report Content Contract     (generated here)
    -> Manifest: artifacts + sha256 + verification verdict + blockers
                 + ready_for_writing

Design constraints:

* stdlib only, no LLM, no network, no timestamps/randomness;
* the pipeline never writes the project body or the report-context DB;
* every artifact is checked against its contract before it is trusted;
* a failed/unavailable verification or any contract failure yields
  ``ready_for_writing=false`` and exit code 1, never a false green;
* the manifest is byte-reproducible for identical inputs and arguments.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys

TOOL_NAME = "production_pipeline.py"
TOOL_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"
MANIFEST_KIND = "production_pipeline_manifest"
TOOL_TIMEOUT = 600

HERE = pathlib.Path(__file__).resolve().parent
TOOL_PATHS = {
    "applicability": HERE / "build_applicability.py",
    "calculation": HERE / "calculation_engine.py",
    "claim_graph": HERE / "claim_graph.py",
    "verification": HERE / "verification_engine.py",
}
CONTRACT_PATH = HERE / "artifact_contracts.py"

REQUIRED_ARTIFACTS = (
    "project_profile",
    "applicability",
    "calculation",
    "claim_graph",
    "verification",
)

FORBIDDEN_SOURCE_IMPORTS = {
    "requests",
    "urllib",
    "http",
    "openai",
    "anthropic",
    "socket",
}
NONDETERMINISTIC_IMPORTS = {"random", "time", "datetime", "uuid"}


class PipelineError(Exception):
    """Usage/safety error that cannot be represented in a manifest."""

    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def load_contracts():
    """Load artifact_contracts.py by path (works under ``python3 -I``)."""
    if not CONTRACT_PATH.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "production_pipeline_artifact_contracts", CONTRACT_PATH
        )
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


CONTRACTS = load_contracts()


# ---------------------------------------------------------------------------
# deterministic helpers
# ---------------------------------------------------------------------------

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel_path(path, root):
    """Project-root-relative POSIX path (stable in manifests)."""
    if path is None:
        return None
    try:
        return pathlib.Path(os.path.relpath(str(path), str(root))).as_posix()
    except Exception:
        return pathlib.Path(path).as_posix()


def natural_key(value):
    parts = []
    for part in re.split(r"(\d+)", str(value)):
        if part == "":
            continue
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return parts


def dedupe(values):
    seen = set()
    result = []
    for value in values:
        marker = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if marker not in seen:
            seen.add(marker)
            result.append(value)
    return result


def blocker(code, stage, message, detail=None):
    item = {
        "source": "pipeline",
        "stage": stage,
        "code": code,
        "message": str(message),
    }
    if detail is not None:
        item["detail"] = detail
    return item


def verification_blocker(item):
    return {
        "source": "verification",
        "stage": "verification",
        "check": item.get("check"),
        "code": item.get("code"),
        "where": item.get("where"),
        "message": item.get("message"),
    }


def blocker_key(item):
    return (
        str(item.get("source") or ""),
        str(item.get("stage") or ""),
        str(item.get("check") or ""),
        str(item.get("code") or ""),
        str(item.get("where") or ""),
        str(item.get("message") or ""),
    )


def sorted_blockers(items):
    return sorted(dedupe(items), key=blocker_key)


def load_json(path):
    """Return ``(data, code, message)``; exactly one of data/code is None."""
    path = pathlib.Path(path)
    if not path.is_file():
        return None, "E_INPUT_MISSING", "missing file: %s" % path
    try:
        return json.loads(path.read_text(encoding="utf-8")), None, None
    except Exception as exc:
        return None, "E_INPUT_INVALID", "%s: %s" % (type(exc).__name__, exc)


def write_json_atomic(path, data):
    target = pathlib.Path(path)
    if target.is_dir():
        raise PipelineError("E_OUTPUT_INVALID", "output path is a directory: %s" % target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def contract_errors(kind, data):
    if CONTRACTS is None:
        return [{
            "code": "E_CONTRACT_MISSING",
            "where": "artifact_contracts",
            "message": "cannot load artifact_contracts.py",
        }]
    return CONTRACTS.validate(kind, data)


def input_record(path, root):
    if path is None:
        return {"path": None, "present": False, "sha256": None}
    path = pathlib.Path(path)
    present = path.is_file()
    return {
        "path": rel_path(path, root),
        "present": present,
        "sha256": sha256_file(path) if present else None,
    }


def resolve_project_root(project):
    """Accept either the project root or its ``ch5-e2e`` child.

    The documented A6 command passes ``BENCHMARK/PROJECT/ch5-e2e`` while the
    profile and architecture artifacts live in ``BENCHMARK/PROJECT``.  The
    alias is only applied when the child directory is literally named
    ``ch5-e2e`` and the parent owns ``project_profile.json``.
    """
    path = pathlib.Path(project).resolve()
    if (path / "project_profile.json").is_file():
        return path
    if path.name == "ch5-e2e" and (path.parent / "project_profile.json").is_file():
        return path.parent
    return path


def resolve_body(root, section, body_arg):
    if body_arg:
        path = pathlib.Path(body_arg)
        return path if path.is_absolute() else pathlib.Path(root) / path
    default = pathlib.Path(root) / "ch5-e2e" / "teams" / "write" / ("%s.md" % section)
    return default if default.is_file() else None


def resolve_db(root, db_arg, use_db):
    if not use_db:
        return None
    if db_arg:
        path = pathlib.Path(db_arg)
        return path if path.is_absolute() else pathlib.Path(root) / path
    default = pathlib.Path(root) / "ch5-e2e" / "报告上下文.db"
    return default if default.is_file() else None


def output_is_forbidden(out_path, protected):
    target = pathlib.Path(out_path).resolve()
    for candidate in protected:
        if candidate is None:
            continue
        if target == pathlib.Path(candidate).resolve():
            return candidate
    return None


# ---------------------------------------------------------------------------
# stage execution
# ---------------------------------------------------------------------------

def run_tool(name, args, cwd):
    tool = TOOL_PATHS.get(name)
    if tool is None or not tool.is_file():
        return {"rc": 2, "stdout": "", "stderr": "missing tool: %s" % tool}
    command = [sys.executable or "python3", str(tool)] + [str(item) for item in args]
    try:
        process = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=TOOL_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {"rc": 124, "stdout": "", "stderr": "timeout after %ss" % TOOL_TIMEOUT}
    except Exception as exc:  # fail closed on unexpected execution errors
        return {"rc": 2, "stdout": "", "stderr": "%s: %s" % (type(exc).__name__, exc)}
    return {
        "rc": process.returncode,
        "stdout": process.stdout or "",
        "stderr": process.stderr or "",
    }


def stage_error_output(result, limit=4000):
    text = (result.get("stderr") or "").strip()
    stdout = (result.get("stdout") or "").strip()
    if text and stdout:
        text = text + "\n" + stdout
    elif stdout:
        text = stdout
    return text[-limit:]


def stage_record(stage, tool, result, artifact=None):
    record = {
        "stage": stage,
        "tool": tool,
        "rc": result["rc"],
        "status": "ok" if result["rc"] == 0 else "failed",
    }
    if artifact is not None:
        record["artifact"] = artifact
    if result["rc"] != 0:
        record["error_output"] = stage_error_output(result)
    return record


def artifact_record(name, kind, path, root, errors):
    path = pathlib.Path(path)
    return {
        "name": name,
        "kind": kind,
        "path": rel_path(path, root),
        "sha256": sha256_file(path) if path.is_file() else None,
        "contract": {
            "kind": kind,
            "ok": not errors,
            "errors": errors,
        },
    }


def validate_claim_graph(path, root):
    """Artifact contract for claim_graph.py output.

    ``artifact_contracts.py`` has no claim_graph kind, so A4's public
    ``validate`` subcommand is the contract.  The graph's own ``errors`` and
    summary counters are also checked.
    """
    path = pathlib.Path(path)
    data, code, message = load_json(path)
    if code:
        return [{"code": code, "where": "claim_graph", "message": message}]

    errors = []
    result = run_tool("claim_graph", ["validate", "--graph", rel_path(path, root), "--json"], root)
    output = {}
    if result["stdout"].strip():
        try:
            output = json.loads(result["stdout"])
        except Exception:
            output = {}
    if result["rc"] != 0 or output.get("ok") is not True:
        detail = output.get("errors")
        if not detail:
            detail = [{
                "code": "E_CLAIM_GRAPH_VALIDATION",
                "where": "claim_graph",
                "message": stage_error_output(result) or "claim_graph validate failed",
            }]
        errors.extend(detail)

    if data.get("errors"):
        errors.append({
            "code": "E_CLAIM_GRAPH_ERRORS",
            "where": "claim_graph.errors",
            "message": "graph carries build errors: %s" % data.get("errors"),
        })
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    if summary.get("dangling_edges"):
        errors.append({
            "code": "E_CLAIM_GRAPH_DANGLING",
            "where": "claim_graph.summary.dangling_edges",
            "message": "dangling edges: %s" % summary["dangling_edges"],
        })
    if summary.get("cycles"):
        errors.append({
            "code": "E_CLAIM_GRAPH_CYCLE",
            "where": "claim_graph.summary.cycles",
            "message": "cycles: %s" % summary["cycles"],
        })
    if summary.get("supported_claims_without_support"):
        errors.append({
            "code": "E_CLAIM_GRAPH_UNSUPPORTED",
            "where": "claim_graph.summary.supported_claims_without_support",
            "message": "supported claims without support: %s"
            % summary["supported_claims_without_support"],
        })
    return errors


# ---------------------------------------------------------------------------
# report content contract
# ---------------------------------------------------------------------------

def load_outline_section(root, section, profile, applicability):
    """Locate the target section in the declared 304 outline (read-only)."""
    candidates = []
    for standard in (applicability or {}).get("standards") or []:
        if isinstance(standard, dict) and standard.get("role") == "outline":
            source = standard.get("source")
            if source:
                candidates.append(pathlib.Path(root) / source)
    for standard in (profile or {}).get("standards") or []:
        if isinstance(standard, dict) and standard.get("role") == "outline":
            source = standard.get("path")
            if source:
                candidates.append(pathlib.Path(root) / source)
    candidates.append(pathlib.Path(root) / "standards" / "大纲-304.parsed.json")

    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        data, code, _message = load_json(candidate)
        if code or not isinstance(data, dict):
            continue
        for chapter in data.get("chapters") or []:
            if not isinstance(chapter, dict):
                continue
            for item in chapter.get("sections") or []:
                if isinstance(item, dict) and str(item.get("id")) == str(section):
                    return {
                        "title": str(item.get("title") or ""),
                        "text": str(item.get("text") or ""),
                        "clauses": list(item.get("clauses") or []),
                        "source": rel_path(candidate, root),
                    }
    return None


def build_report_content_contract(section, profile, applicability, calculations,
                                  graph, outline):
    project_id = str((profile or {}).get("project_id") or "")

    if outline and outline.get("text", "").strip():
        title = (outline.get("title") or "").strip()
        prefix = ("%s %s" % (section, title)).strip()
        objective = "%s：%s" % (prefix, outline["text"].strip())
    else:
        objective = (
            "%s 报告内容契约（依据 applicability matrix、claim graph 与 "
            "verification result 生成）" % section
        )

    questions = []
    for clause in (applicability or {}).get("clauses") or []:
        if not isinstance(clause, dict):
            continue
        applicability_value = clause.get("applicability")
        if applicability_value not in {"applicable", "conditional", "unknown"}:
            continue
        suffix = ""
        if applicability_value == "conditional":
            suffix = "（条件适用：需说明触发条件；未触发时应按304说明说明情况）"
        elif applicability_value == "unknown":
            suffix = "（适用性待确认，不得静默排除）"
        questions.append(
            "[%s] %s：%s 正文是否已按304大纲要求完成论证并给出可回查依据？%s"
            % (clause.get("clause_no"), clause.get("clause_text") or "", section, suffix)
        )

    pending = [
        item for item in (applicability or {}).get("pending") or []
        if isinstance(item, dict)
    ]
    for item in sorted(pending, key=lambda x: str(x.get("id") or "")):
        affects = item.get("affects") or []
        affects_text = "、".join(str(value) for value in affects) if affects else "未标注"
        questions.append(
            "[%s] 待确认（影响 %s）：%s"
            % (item.get("id"), affects_text, item.get("statement") or "")
        )

    conflicts = [
        item for item in (applicability or {}).get("conflicts") or []
        if isinstance(item, dict)
    ]
    for item in sorted(conflicts, key=lambda x: str(x.get("id") or "")):
        affects = item.get("affects") or []
        affects_text = "、".join(str(value) for value in affects) if affects else "未标注"
        questions.append(
            "[%s] 冲突（影响 %s）：%s"
            % (item.get("id"), affects_text, item.get("statement") or "")
        )

    if not questions:
        questions.append(
            "%s 正文应回答304大纲关于本节的要求，并给出可回查依据。" % section
        )

    claim_refs = sorted(
        {
            str(node.get("id"))
            for node in (graph or {}).get("nodes") or []
            if isinstance(node, dict)
            and node.get("type") == "claim"
            and node.get("id")
        },
        key=natural_key,
    )

    standard_refs = []
    application_clauses = [
        clause for clause in (applicability or {}).get("clauses") or []
        if isinstance(clause, dict) and clause.get("applicability") != "excluded"
    ]
    for standard in (applicability or {}).get("standards") or []:
        if not isinstance(standard, dict):
            continue
        standard_id = str(standard.get("id") or "")
        version = str(standard.get("version") or "")
        base = "%s@%s" % (standard_id, version)
        matched = [
            clause for clause in application_clauses
            if clause.get("standard_id") == standard.get("id")
        ]
        if matched:
            for clause in matched:
                standard_refs.append("%s:%s" % (base, clause.get("clause_no")))
        elif standard_id:
            standard_refs.append(base)
    standard_refs = dedupe(standard_refs)

    calculation_refs = []
    if isinstance(calculations, dict):
        if calculations.get("calculation_id"):
            calculation_refs.append(str(calculations["calculation_id"]))
        for related in calculations.get("related_calculations") or []:
            if isinstance(related, dict) and related.get("calculation_id"):
                calculation_refs.append(str(related["calculation_id"]))
    calculation_refs = dedupe(calculation_refs)

    acceptance = [
        "required_questions 全部有对应论证；gap/conflict/待确认项按正文〔待补〕/〔待确认〕显式保留，不静默删除。",
        "claim_refs 中所有 supported/partial claim 至少有一条支持边（verification.CLAIM_SUPPORTED）。",
        "standard_refs 中每个标准/条款均可在声明来源中定位（verification.STANDARD_VERSION）。",
        "calculation_refs 全部可复算且单位一致（verification.CALC_RECOMPUTE / UNIT_CONSISTENT）。",
        "claim 图无悬空边/环，正文引用可回查（verification.GRAPH_INTEGRITY / EVIDENCE_TRACE）。",
        "正文写作完成后 verification verdict 必须为 PASS；FAIL/CANNOT_AUDIT 不得进入审核。",
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "section": str(section),
        "objective": objective,
        "required_questions": questions,
        "claim_refs": claim_refs,
        "standard_refs": standard_refs,
        "calculation_refs": calculation_refs,
        "acceptance": acceptance,
    }


# ---------------------------------------------------------------------------
# readiness
# ---------------------------------------------------------------------------

def evaluate_readiness(artifacts, report_contract_check, allow_no_calculation=False):
    """Return ``(ready, extra_blockers)`` for the structural chain.

    Numeric/verification/calculation-state blockers are added by the caller;
    this function only guards the artifact contract set itself.
    """
    extra = []
    valid_names = {
        item.get("name")
        for item in artifacts
        if isinstance(item, dict) and (item.get("contract") or {}).get("ok")
    }
    required = [
        name for name in REQUIRED_ARTIFACTS
        if not (allow_no_calculation and name == "calculation")
    ]
    missing = [name for name in required if name not in valid_names]
    for name in missing:
        extra.append(blocker(
            "E_ARTIFACT_CONTRACT",
            "readiness",
            "required artifact missing or failed its contract: %s" % name,
        ))
    if not (report_contract_check or {}).get("ok"):
        extra.append(blocker(
            "E_ARTIFACT_CONTRACT",
            "report_content_contract",
            "report_content_contract is missing or invalid",
        ))
    return not extra, extra


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------

def run_pipeline(project_arg, section, out_path, *, stage_dir=None,
                 db_arg=None, use_db=True, body_arg=None,
                 allow_no_calculation=False):
    project_input = pathlib.Path(project_arg).resolve()
    root = resolve_project_root(project_input)
    stage = pathlib.Path(stage_dir).resolve() if stage_dir else root
    out_path = pathlib.Path(out_path).resolve()

    section = str(section)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", section):
        raise PipelineError(
            "E_SECTION_INVALID",
            "section must be a simple id (letters/digits/._-), got %r" % section,
        )
    profile_path = root / "project_profile.json"
    requests_path = root / "_calculations" / ("%s.requests.json" % section)
    body_path = resolve_body(root, section, body_arg)
    db_path = resolve_db(root, db_arg, use_db)

    app_path = stage / "_applicability" / ("%s.json" % section)
    calc_path = stage / "_calculations" / ("%s.json" % section)
    graph_path = stage / "_claim_graph" / ("%s.json" % section)
    ver_path = stage / "_verification" / ("%s.json" % section)

    protected = [
        profile_path,
        requests_path,
        body_path,
        db_path,
        app_path,
        calc_path,
        graph_path,
        ver_path,
    ]
    forbidden = output_is_forbidden(out_path, protected)
    if forbidden is not None:
        raise PipelineError(
            "E_OUTPUT_FORBIDDEN",
            "refusing to write the manifest over a pipeline input/output: %s" % forbidden,
            {"out": str(out_path), "protected": str(forbidden)},
        )

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": MANIFEST_KIND,
        "project_id": "",
        "section": section,
        "ready_for_writing": False,
        "verification": {
            "status": "not_run",
            "verdict": None,
            "path": None,
            "sha256": None,
            "target": None,
            "checks": [],
            "blockers": [],
            "body_sha256": None,
        },
        "blockers": [],
        "artifacts": [],
        "report_content_contract": None,
        "report_content_contract_check": {
            "kind": "report_content_contract",
            "ok": False,
            "errors": [{
                "code": "E_NOT_GENERATED",
                "where": "report_content_contract",
                "message": "pipeline did not reach report content contract generation",
            }],
        },
        "stages": [],
        "inputs": {
            "profile": input_record(profile_path, root),
            "calculation_requests": input_record(
                requests_path if requests_path.is_file() else None, root
            ),
            "body": input_record(body_path, root),
            "db": input_record(db_path, root),
            "standards": [],
        },
        "generated_by": {
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "deterministic": True,
        },
    }
    blockers = manifest["blockers"]
    artifacts = manifest["artifacts"]
    stages = manifest["stages"]
    profile = None
    applicability = None
    calculations = None
    graph = None

    def finish(rc):
        if not manifest["ready_for_writing"] and not blockers:
            blockers.append(blocker(
                "E_NOT_READY",
                "pipeline",
                "pipeline did not reach a ready_for_writing state",
            ))
        manifest["blockers"] = sorted_blockers(blockers)
        write_json_atomic(out_path, manifest)
        return rc, manifest

    # -- 1. project profile -------------------------------------------------
    profile, code, message = load_json(profile_path)
    if code:
        error_code = "E_PROFILE_MISSING" if code == "E_INPUT_MISSING" else "E_PROFILE_INVALID"
        blockers.append(blocker(error_code, "profile", message))
        stages.append({
            "stage": "profile",
            "tool": None,
            "rc": 1,
            "status": "failed",
            "error_output": message,
        })
        return finish(1)

    profile_contract_errors = contract_errors("project_profile", profile)
    artifacts.append(artifact_record(
        "project_profile", "project_profile", profile_path, root,
        profile_contract_errors,
    ))
    if profile_contract_errors:
        blockers.append(blocker(
            "E_PROFILE_CONTRACT",
            "profile",
            "project_profile.json does not satisfy the artifact contract",
            profile_contract_errors,
        ))
        stages.append({
            "stage": "profile",
            "tool": None,
            "rc": 1,
            "status": "failed",
            "error_output": json.dumps(profile_contract_errors, ensure_ascii=False),
        })
        return finish(1)

    manifest["project_id"] = str(profile.get("project_id") or "")
    stages.append({"stage": "profile", "tool": None, "rc": 0, "status": "ok"})
    standards_inputs = []
    for standard in profile.get("standards") or []:
        if not isinstance(standard, dict):
            continue
        source = standard.get("path")
        if not source:
            continue
        path = pathlib.Path(source)
        if not path.is_absolute():
            path = root / path
        standards_inputs.append(input_record(path, root))
    manifest["inputs"]["standards"] = standards_inputs

    # -- 2. applicability ---------------------------------------------------
    applicability_result = run_tool("applicability", [
        "build",
        "--profile", rel_path(profile_path, root),
        "--section", section,
        "--out", rel_path(app_path, root),
    ], root)
    stages.append(stage_record(
        "applicability", "build_applicability.py", applicability_result,
        rel_path(app_path, root),
    ))
    if applicability_result["rc"] != 0:
        blockers.append(blocker(
            "E_APPLICABILITY_BUILD",
            "applicability",
            "build_applicability.py failed with rc=%s" % applicability_result["rc"],
            stage_error_output(applicability_result),
        ))
        return finish(1)

    applicability, code, message = load_json(app_path)
    if code:
        blockers.append(blocker(
            "E_APPLICABILITY_INVALID", "applicability", message,
        ))
        return finish(1)
    applicability_errors = contract_errors("applicability_matrix", applicability)
    artifacts.append(artifact_record(
        "applicability", "applicability_matrix", app_path, root,
        applicability_errors,
    ))
    if applicability_errors:
        blockers.append(blocker(
            "E_APPLICABILITY_CONTRACT",
            "applicability",
            "applicability matrix does not satisfy the artifact contract",
            applicability_errors,
        ))
        return finish(1)
    if (str(applicability.get("project_id") or "") != manifest["project_id"]
            or str(applicability.get("section") or "") != section):
        blockers.append(blocker(
            "E_APPLICABILITY_MISMATCH",
            "applicability",
            "applicability project_id/section does not match the profile/request",
            {
                "project_id": applicability.get("project_id"),
                "section": applicability.get("section"),
            },
        ))
        return finish(1)

    # -- 3. calculation -----------------------------------------------------
    calc_source = None
    if requests_path.is_file():
        calculation_result = run_tool("calculation", [
            "build-bundle",
            "--requests", rel_path(requests_path, root),
            "--out", rel_path(calc_path, root),
        ], root)
        stages.append(stage_record(
            "calculation", "calculation_engine.py", calculation_result,
            rel_path(calc_path, root),
        ))
        if calculation_result["rc"] != 0:
            blockers.append(blocker(
                "E_CALCULATION_BUILD",
                "calculation",
                "calculation_engine.py build-bundle failed with rc=%s"
                % calculation_result["rc"],
                stage_error_output(calculation_result),
            ))
            return finish(1)
        calc_source = calc_path
    else:
        staged_calc = calc_path
        root_calc = root / "_calculations" / ("%s.json" % section)
        if staged_calc.is_file():
            calc_source = staged_calc
        elif root_calc.is_file():
            calc_source = root_calc
        stages.append({
            "stage": "calculation",
            "tool": "calculation_engine.py",
            "rc": 0,
            "status": "skipped",
            "detail": "no calculation request file; using existing calculation artifact",
            "artifact": rel_path(calc_source, root) if calc_source else None,
        })
        if calc_source is None:
            if not allow_no_calculation:
                blockers.append(blocker(
                    "E_CALCULATION_MISSING",
                    "calculation",
                    "no calculation requests and no existing calculation artifact",
                ))
                return finish(1)
            stages[-1]["detail"] = (
                "no calculation requests and no existing calculation artifact; "
                "allowed for this section"
            )

    calculations = None
    if calc_source is not None:
        calculations, code, message = load_json(calc_source)
        if code:
            blockers.append(blocker("E_CALCULATION_INVALID", "calculation", message))
            return finish(1)
        calculation_errors = contract_errors("calculation_result", calculations)
        artifacts.append(artifact_record(
            "calculation", "calculation_result", calc_source, root,
            calculation_errors,
        ))
        if calculation_errors:
            blockers.append(blocker(
                "E_CALCULATION_CONTRACT",
                "calculation",
                "calculation artifact does not satisfy the artifact contract",
                calculation_errors,
            ))
            return finish(1)

        calculation_statuses = []
        if isinstance(calculations, dict):
            calculation_statuses.append(calculations.get("status"))
            for related in calculations.get("related_calculations") or []:
                if isinstance(related, dict):
                    calculation_statuses.append(related.get("status"))
        not_ok = sorted({str(status) for status in calculation_statuses if status != "ok"})
        if not_ok:
            blockers.append(blocker(
                "E_CALCULATION_NOT_OK",
                "calculation",
                "calculation artifact contains non-ok status: %s" % ", ".join(not_ok),
            ))

    # -- 4. claim dependency graph -----------------------------------------
    graph_args = [
        "build",
        "--project", ".",
        "--section", section,
        "--out", rel_path(graph_path, root),
        "--applicability", rel_path(app_path, root),
    ]
    if calc_source is not None:
        graph_args.extend(["--calculations", rel_path(calc_source, root)])
    else:
        graph_args.append("--no-calculations")
    if body_path is not None:
        graph_args.extend(["--body", rel_path(body_path, root)])
    if db_path is not None:
        graph_args.extend(["--db", rel_path(db_path, root)])
    else:
        graph_args.append("--no-db")
    graph_result = run_tool("claim_graph", graph_args, root)
    stages.append(stage_record(
        "claim_graph", "claim_graph.py", graph_result, rel_path(graph_path, root),
    ))
    if graph_result["rc"] != 0:
        blockers.append(blocker(
            "E_CLAIM_GRAPH_BUILD",
            "claim_graph",
            "claim_graph.py build failed with rc=%s" % graph_result["rc"],
            stage_error_output(graph_result),
        ))
        return finish(1)

    graph, code, message = load_json(graph_path)
    if code:
        blockers.append(blocker("E_CLAIM_GRAPH_INVALID", "claim_graph", message))
        return finish(1)
    graph_errors = validate_claim_graph(graph_path, root)
    artifacts.append(artifact_record(
        "claim_graph", "claim_graph", graph_path, root, graph_errors,
    ))
    if graph_errors:
        blockers.append(blocker(
            "E_CLAIM_GRAPH_CONTRACT",
            "claim_graph",
            "claim graph does not satisfy its artifact contract",
            graph_errors,
        ))
        return finish(1)
    if (str(graph.get("project_id") or "") != manifest["project_id"]
            or str(graph.get("section") or "") != section):
        blockers.append(blocker(
            "E_CLAIM_GRAPH_MISMATCH",
            "claim_graph",
            "claim graph project_id/section does not match the profile/request",
            {"project_id": graph.get("project_id"), "section": graph.get("section")},
        ))
        return finish(1)

    # -- 5. verification ----------------------------------------------------
    verify_args = [
        "verify",
        "--project", ".",
        "--section", section,
        "--out", rel_path(ver_path, root),
        "--applicability", rel_path(app_path, root),
        "--claim-graph", rel_path(graph_path, root),
    ]
    if calc_source is not None:
        verify_args.extend(["--calculations", rel_path(calc_source, root)])
    else:
        verify_args.append("--no-calculations")
    if body_path is not None:
        verify_args.extend(["--body", rel_path(body_path, root)])
    if db_path is not None:
        verify_args.extend(["--db", rel_path(db_path, root)])
    else:
        verify_args.append("--no-db")
    verification_result = run_tool("verification", verify_args, root)
    stages.append(stage_record(
        "verification", "verification_engine.py", verification_result,
        rel_path(ver_path, root),
    ))

    verification_data = None
    if ver_path.is_file():
        verification_data, code, message = load_json(ver_path)
    else:
        code, message = "E_INPUT_MISSING", "verification artifact was not written"

    if verification_data is None:
        manifest["verification"]["status"] = "unavailable"
        blockers.append(blocker(
            "E_VERIFICATION_UNAVAILABLE",
            "verification",
            "verification engine did not produce a readable result (rc=%s)"
            % verification_result["rc"],
            message,
        ))
    else:
        verification_errors = contract_errors("verification_result", verification_data)
        artifacts.append(artifact_record(
            "verification", "verification_result", ver_path, root,
            verification_errors,
        ))
        verification_summary = {
            "status": "invalid" if verification_errors else "completed",
            "verdict": verification_data.get("verdict"),
            "path": rel_path(ver_path, root),
            "sha256": sha256_file(ver_path),
            "target": verification_data.get("target"),
            "checks": [
                {"id": check.get("id"), "status": check.get("status")}
                for check in verification_data.get("checks") or []
                if isinstance(check, dict)
            ],
            "blockers": list(verification_data.get("blockers") or []),
            "body_sha256": verification_data.get("body_sha256"),
        }
        manifest["verification"] = verification_summary
        if verification_errors:
            blockers.append(blocker(
                "E_VERIFICATION_CONTRACT",
                "verification",
                "verification result does not satisfy the artifact contract",
                verification_errors,
            ))
        else:
            verdict = verification_data.get("verdict")
            if verdict != "PASS":
                for item in verification_data.get("blockers") or []:
                    if isinstance(item, dict):
                        blockers.append(verification_blocker(item))
                blockers.append(blocker(
                    "E_VERIFICATION_NOT_PASS",
                    "verification",
                    "verification verdict is %s, not PASS" % verdict,
                ))
                if not verification_data.get("blockers"):
                    blockers.append(blocker(
                        "E_VERIFICATION_NOT_READY",
                        "verification",
                        "verification verdict %s carries no blockers" % verdict,
                    ))
            elif verification_result["rc"] != 0:
                blockers.append(blocker(
                    "E_VERIFICATION_RC_MISMATCH",
                    "verification",
                    "verification verdict is PASS but the tool returned rc=%s"
                    % verification_result["rc"],
                ))

    # -- 6. report content contract ----------------------------------------
    report_check = {
        "kind": "report_content_contract",
        "ok": False,
        "errors": [{
            "code": "E_NOT_GENERATED",
            "where": "report_content_contract",
            "message": "upstream artifacts are incomplete",
        }],
    }
    if all(value is not None for value in (profile, applicability, graph)):
        outline = load_outline_section(root, section, profile, applicability)
        report_contract = build_report_content_contract(
            section, profile, applicability, calculations, graph, outline,
        )
        report_errors = contract_errors("report_content_contract", report_contract)
        report_check = {
            "kind": "report_content_contract",
            "ok": not report_errors,
            "errors": report_errors,
        }
        manifest["report_content_contract"] = report_contract
        if report_errors:
            blockers.append(blocker(
                "E_REPORT_CONTRACT",
                "report_content_contract",
                "report_content_contract does not satisfy the artifact contract",
                report_errors,
            ))
        stages.append({
            "stage": "report_content_contract",
            "tool": None,
            "rc": 0 if not report_errors else 1,
            "status": "ok" if not report_errors else "failed",
            "questions": len(report_contract.get("required_questions") or []),
            "claims": len(report_contract.get("claim_refs") or []),
            "standards": len(report_contract.get("standard_refs") or []),
            "calculations": len(report_contract.get("calculation_refs") or []),
        })
    manifest["report_content_contract_check"] = report_check

    # -- 7. readiness --------------------------------------------------------
    ready, readiness_blockers = evaluate_readiness(
        artifacts, report_check, allow_no_calculation=allow_no_calculation
    )
    blockers.extend(readiness_blockers)
    manifest["ready_for_writing"] = bool(ready and not blockers)
    return finish(0 if manifest["ready_for_writing"] else 1)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(
            "A6 production pipeline: profile -> applicability -> calculation "
            "-> claim graph -> verification -> report content contract "
            "(deterministic, stdlib only, no LLM)."
        ),
    )
    sub = parser.add_subparsers(dest="command", title="commands")
    run_parser = sub.add_parser("run", help="run the production pipeline for one section")
    run_parser.add_argument("--project", required=True,
                            help="project root, or its ch5-e2e child (e.g. BENCHMARK/PROJECT/ch5-e2e)")
    run_parser.add_argument("--section", required=True, help="section id, e.g. 5.3")
    run_parser.add_argument("--out", required=True,
                            help="manifest output path, e.g. BENCHMARK/PROJECT/_pipeline/5.3.json")
    run_parser.add_argument("--stage-dir",
                            help="directory for intermediate architecture artifacts "
                                 "(default: project root)")
    run_parser.add_argument("--db", help="report-context SQLite override (read-only)")
    run_parser.add_argument("--no-db", action="store_true",
                            help="do not read the report-context DB")
    run_parser.add_argument("--body", help="section body override (read-only)")
    run_parser.add_argument(
        "--allow-no-calculation", action="store_true",
        help="allow a section with no calculation requests/artifact "
             "(CALC_RECOMPUTE / UNIT_CONSISTENT become not_applicable)",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command != "run":  # pragma: no cover - argparse prevents this
        parser.error("unknown command %r" % (args.command,))
    try:
        rc, manifest = run_pipeline(
            args.project,
            args.section,
            args.out,
            stage_dir=args.stage_dir,
            db_arg=args.db,
            use_db=not args.no_db,
            body_arg=args.body,
            allow_no_calculation=args.allow_no_calculation,
        )
    except PipelineError as exc:
        payload = {
            "ok": False,
            "error_code": exc.code,
            "error": exc.message,
        }
        if exc.detail is not None:
            payload["detail"] = exc.detail
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:  # pragma: no cover - defensive fail-closed path
        print(json.dumps({
            "ok": False,
            "error_code": "E_INTERNAL",
            "error": "%s: %s" % (type(exc).__name__, exc),
        }, ensure_ascii=False, indent=2))
        return 2

    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
