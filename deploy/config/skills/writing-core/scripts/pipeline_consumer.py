#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A7 pipeline consumer: read ``_pipeline/<section>.json`` for writing/audit.

The production pipeline (A6) emits one manifest per section.  Writing and audit
must consume that manifest instead of re-deriving readiness, contracts, or
deterministic verification results.

Commands::

    pipeline_consumer.py status          --project ... --section 5.3
    pipeline_consumer.py writing-context --project ... --section 5.3
    pipeline_consumer.py audit-context   --project ... --section 5.3

Design constraints:

* read-only: the only project file this tool opens is
  ``<project>/_pipeline/<section>.json`` (no body, no DB, no other artifact);
* stdlib only, no LLM, no network, no timestamps/randomness;
* fail-closed: a missing/invalid pipeline, a missing/invalid report content
  contract, ``ready_for_writing != true``, a non-PASS verification verdict,
  failed checks, or any artifact contract failure yields exit code 1;
* output is JSON on stdout and contains only structured manifest fields, never
  section body text.
"""

import argparse
import hashlib
import importlib.util
import json
import pathlib
import re
import sys

TOOL_NAME = "pipeline_consumer.py"
TOOL_VERSION = "1.0.0"
CONSUMER_KIND = "pipeline_consumer_output"
SUPPORTED_SCHEMA_VERSIONS = {"1.0"}
MANIFEST_KIND = "production_pipeline_manifest"

HERE = pathlib.Path(__file__).resolve().parent
CONTRACT_PATH = HERE / "artifact_contracts.py"

CHECK_STATUSES = {"pass", "fail", "not_applicable"}
VERIFICATION_VERDICTS = {"PASS", "FAIL", "CANNOT_AUDIT"}
SECTION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class ConsumerError(Exception):
    """Input/manifest error that prevents consumption; always fail-closed."""

    def __init__(self, code, message, detail=None, rc=1):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        self.rc = rc


def load_contracts():
    """Load artifact_contracts.py by path (works under ``python3 -I``)."""
    if not CONTRACT_PATH.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "pipeline_consumer_artifact_contracts", CONTRACT_PATH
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
# helpers
# ---------------------------------------------------------------------------

def resolve_project_root(project):
    """Accept either the project root or its ``ch5-e2e`` child (same as A6).

    The alias only applies when the child directory is literally named
    ``ch5-e2e`` and the parent owns ``project_profile.json``.
    """
    path = pathlib.Path(project).resolve()
    if (path / "project_profile.json").is_file():
        return path
    if path.name == "ch5-e2e" and (path.parent / "project_profile.json").is_file():
        return path.parent
    return path


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def consumer_blocker(code, stage, message, **extra):
    item = {
        "source": "consumer",
        "stage": stage,
        "code": code,
        "message": str(message),
    }
    for key in ("check", "where", "detail", "name"):
        if extra.get(key) is not None:
            item[key] = extra[key]
    return item


def normalize_blocker(item, source):
    """Keep manifest blockers structured and deterministic."""
    if not isinstance(item, dict):
        return {
            "source": source,
            "stage": None,
            "code": "E_BLOCKER_INVALID",
            "message": str(item),
        }
    normalized = {
        "source": item.get("source") or source,
        "stage": item.get("stage"),
        "code": item.get("code") or "E_BLOCKER",
        "message": item.get("message"),
    }
    for key in ("check", "where", "detail", "name"):
        if item.get(key) is not None:
            normalized[key] = item[key]
    return normalized


def dedupe(items):
    """Dedupe blockers by meaning, not by source label.

    The same failure can arrive twice: once from the manifest's own blocker
    list and once as a consumer-generated symptom.  Keeping one entry per
    ``(code, check, name, where)`` keeps the report readable without hiding
    distinct failures at different locations.
    """
    seen = set()
    result = []
    for item in items:
        marker = (
            item.get("code"),
            item.get("check"),
            item.get("name"),
            item.get("where"),
        )
        if marker not in seen:
            seen.add(marker)
            result.append(item)
    return result


def contract_errors(contract):
    if CONTRACTS is None:
        return [{
            "code": "E_CONTRACT_MISSING",
            "where": "artifact_contracts",
            "message": "cannot load artifact_contracts.py",
        }]
    return CONTRACTS.validate("report_content_contract", contract)


def is_sha256(value):
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value)


# ---------------------------------------------------------------------------
# manifest inspection (pure; no writes)
# ---------------------------------------------------------------------------

def inspect_manifest(data, section):
    """Return a normalized consumption state.

    ``ok`` is true only when the manifest is structurally valid, its report
    content contract is valid, and it is explicitly ready with PASS verification
    and no blockers.  Every other state carries at least one blocker.
    """
    blockers = []
    project_id = None
    ready = None
    verdict = None
    verification_status = None
    checks = []
    verification_blockers = []
    contract = None
    contract_ok = False
    artifact_rows = []

    if not isinstance(data, dict):
        blockers.append(consumer_blocker(
            "E_PIPELINE_INVALID", "manifest", "manifest root must be an object"
        ))
        return {
            "project_id": None,
            "ready_for_writing": None,
            "verification_status": None,
            "verification_verdict": None,
            "checks": [],
            "verification_blockers": [],
            "report_content_contract": None,
            "contract_ok": False,
            "artifact_hashes": [],
            "blockers": dedupe(blockers),
            "ok": False,
        }

    project_id = data.get("project_id")

    # -- manifest identity --------------------------------------------------
    if data.get("artifact_kind") != MANIFEST_KIND:
        blockers.append(consumer_blocker(
            "E_PIPELINE_KIND", "manifest",
            "artifact_kind must be %r, got %r"
            % (MANIFEST_KIND, data.get("artifact_kind")),
        ))
    if data.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        blockers.append(consumer_blocker(
            "E_PIPELINE_SCHEMA", "manifest",
            "unsupported schema_version %r (supported: %s)"
            % (data.get("schema_version"), sorted(SUPPORTED_SCHEMA_VERSIONS)),
        ))
    if str(data.get("section")) != str(section):
        blockers.append(consumer_blocker(
            "E_SECTION_MISMATCH", "manifest",
            "manifest section %r does not match requested %r"
            % (data.get("section"), section),
        ))

    ready = data.get("ready_for_writing")
    if not isinstance(ready, bool):
        blockers.append(consumer_blocker(
            "E_READY_INVALID", "manifest",
            "ready_for_writing must be a JSON boolean, got %r" % (ready,),
        ))

    manifest_blockers = data.get("blockers")
    if not isinstance(manifest_blockers, list):
        blockers.append(consumer_blocker(
            "E_BLOCKERS_INVALID", "manifest", "blockers must be an array"
        ))
        manifest_blockers = []
    else:
        manifest_blockers = [
            normalize_blocker(item, "pipeline") for item in manifest_blockers
        ]

    # -- verification -------------------------------------------------------
    verification = data.get("verification")
    if not isinstance(verification, dict):
        blockers.append(consumer_blocker(
            "E_VERIFICATION_MISSING", "verification",
            "verification block is missing or not an object",
        ))
        verification = {}

    verification_status = verification.get("status")
    verdict = verification.get("verdict")

    raw_checks = verification.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        blockers.append(consumer_blocker(
            "E_VERIFICATION_CHECKS_MISSING", "verification",
            "verification.checks must be a non-empty array",
        ))
        raw_checks = []
    for index, item in enumerate(raw_checks):
        if not isinstance(item, dict):
            blockers.append(consumer_blocker(
                "E_VERIFICATION_CHECK_INVALID", "verification",
                "checks[%d] must be an object" % index,
            ))
            continue
        check_id = item.get("id")
        status = item.get("status")
        checks.append(item)
        if not check_id or status not in CHECK_STATUSES:
            blockers.append(consumer_blocker(
                "E_VERIFICATION_CHECK_INVALID", "verification",
                "checks[%d] needs id and status in %s"
                % (index, sorted(CHECK_STATUSES)),
                check=check_id,
            ))
        elif status == "fail":
            blockers.append(consumer_blocker(
                "E_VERIFICATION_CHECK_FAILED", "verification",
                "deterministic check failed: %s" % check_id,
                check=check_id,
            ))

    raw_verification_blockers = verification.get("blockers")
    if not isinstance(raw_verification_blockers, list):
        blockers.append(consumer_blocker(
            "E_VERIFICATION_BLOCKERS_INVALID", "verification",
            "verification.blockers must be an array",
        ))
        raw_verification_blockers = []
    else:
        verification_blockers = [
            normalize_blocker(item, "verification")
            for item in raw_verification_blockers
        ]

    if verdict not in VERIFICATION_VERDICTS:
        blockers.append(consumer_blocker(
            "E_VERIFICATION_VERDICT", "verification",
            "verification.verdict must be one of %s, got %r"
            % (sorted(VERIFICATION_VERDICTS), verdict),
        ))
    elif verdict != "PASS":
        blockers.append(consumer_blocker(
            "E_VERIFICATION_NOT_PASS", "verification",
            "verification verdict is %s, not PASS" % verdict,
        ))
    if verification_status != "completed":
        blockers.append(consumer_blocker(
            "E_VERIFICATION_STATUS", "verification",
            "verification.status is %r, expected 'completed'" % (verification_status,),
        ))

    # -- report content contract -------------------------------------------
    contract = data.get("report_content_contract")
    if not isinstance(contract, dict):
        blockers.append(consumer_blocker(
            "E_REPORT_CONTRACT_MISSING", "report_content_contract",
            "report_content_contract is missing or not an object",
        ))
        contract = None
    else:
        contract_errors_list = contract_errors(contract)
        contract_ok = not contract_errors_list
        if contract_errors_list:
            codes = {item.get("code") for item in contract_errors_list}
            code = (
                "E_CONTRACT_MISSING"
                if "E_CONTRACT_MISSING" in codes
                else "E_REPORT_CONTRACT"
            )
            blockers.append(consumer_blocker(
                code, "report_content_contract",
                "report_content_contract does not satisfy its artifact contract",
                detail=contract_errors_list,
            ))
        if str(contract.get("section")) != str(section):
            blockers.append(consumer_blocker(
                "E_SECTION_MISMATCH", "report_content_contract",
                "contract section %r does not match requested %r"
                % (contract.get("section"), section),
            ))
        if project_id and contract.get("project_id") != project_id:
            blockers.append(consumer_blocker(
                "E_PROJECT_MISMATCH", "report_content_contract",
                "contract project_id %r does not match manifest %r"
                % (contract.get("project_id"), project_id),
            ))

    report_check = data.get("report_content_contract_check")
    if isinstance(report_check, dict) and report_check.get("ok") is not True:
        blockers.append(consumer_blocker(
            "E_REPORT_CONTRACT_CHECK", "report_content_contract",
            "report_content_contract_check is present and not ok",
            detail=report_check.get("errors"),
        ))

    # -- artifact hashes ----------------------------------------------------
    artifacts = data.get("artifacts")
    if not isinstance(artifacts, list):
        blockers.append(consumer_blocker(
            "E_ARTIFACT_INVALID", "artifacts", "artifacts must be an array"
        ))
        artifacts = []
    for index, item in enumerate(artifacts):
        if not isinstance(item, dict):
            blockers.append(consumer_blocker(
                "E_ARTIFACT_INVALID", "artifacts",
                "artifacts[%d] must be an object" % index,
            ))
            continue
        contract_block = item.get("contract")
        contract_flag = (
            contract_block.get("ok") if isinstance(contract_block, dict) else None
        )
        row = {
            "name": item.get("name"),
            "kind": item.get("kind"),
            "path": item.get("path"),
            "sha256": item.get("sha256"),
            "contract_ok": contract_flag,
        }
        artifact_rows.append(row)
        if contract_flag is not True:
            blockers.append(consumer_blocker(
                "E_ARTIFACT_CONTRACT", "artifacts",
                "artifact %r has no passing contract record" % (item.get("name"),),
                name=item.get("name"),
            ))
        if not is_sha256(row["sha256"]):
            blockers.append(consumer_blocker(
                "E_ARTIFACT_HASH", "artifacts",
                "artifact %r has no valid sha256" % (item.get("name"),),
                name=item.get("name"),
            ))
    if ready is True and not artifact_rows:
        blockers.append(consumer_blocker(
            "E_ARTIFACT_MISSING", "artifacts",
            "ready_for_writing=true requires artifact hash records",
        ))

    # -- readiness consistency ---------------------------------------------
    # Surface the pipeline's own blockers verbatim; consumers must be able to
    # report why the manifest is not ready, not only the consumer's own codes.
    blockers.extend(manifest_blockers)
    blockers.extend(verification_blockers)
    if ready is False:
        blockers.append(consumer_blocker(
            "E_NOT_READY", "readiness",
            "ready_for_writing is false; writing must not start",
        ))
    if ready is True and (manifest_blockers or verification_blockers):
        blockers.append(consumer_blocker(
            "E_READY_INCONSISTENT", "readiness",
            "ready_for_writing=true but blockers are present",
        ))

    blockers = dedupe(blockers)
    ok = ready is True and not blockers
    return {
        "project_id": project_id,
        "ready_for_writing": ready,
        "verification_status": verification_status,
        "verification_verdict": verdict,
        "checks": checks,
        "verification_blockers": verification_blockers,
        "report_content_contract": contract,
        "contract_ok": contract_ok,
        "artifact_hashes": artifact_rows,
        "blockers": blockers,
        "ok": ok,
    }


# ---------------------------------------------------------------------------
# command payloads
# ---------------------------------------------------------------------------

def base_payload(command, section, path, manifest_sha, state):
    return {
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "artifact_kind": CONSUMER_KIND,
        "command": command,
        "project_id": state["project_id"],
        "section": section,
        "pipeline": {"path": path, "sha256": manifest_sha},
    }


def status_payload(command, section, path, manifest_sha, state):
    payload = base_payload(command, section, path, manifest_sha, state)
    payload.update({
        "ok": state["ok"],
        "ready_for_writing": state["ready_for_writing"],
        "verification": {
            "status": state["verification_status"],
            "verdict": state["verification_verdict"],
            "checks_total": len(state["checks"]),
            "checks_failed": sum(
                1 for item in state["checks"]
                if isinstance(item, dict) and item.get("status") == "fail"
            ),
        },
        "blockers": state["blockers"],
        "artifact_count": len(state["artifact_hashes"]),
        "contract_ok": state["contract_ok"],
    })
    return payload


def writing_context_payload(command, section, path, manifest_sha, state):
    contract = state["report_content_contract"] or {}
    payload = base_payload(command, section, path, manifest_sha, state)
    payload.update({
        "ok": state["ok"],
        "ready_for_writing": state["ready_for_writing"],
        "verification": {
            "status": state["verification_status"],
            "verdict": state["verification_verdict"],
        },
        "report_content_contract": state["report_content_contract"],
        "objective": contract.get("objective"),
        "required_questions": list(contract.get("required_questions") or []),
        "claim_refs": list(contract.get("claim_refs") or []),
        "calculation_refs": list(contract.get("calculation_refs") or []),
        "standard_refs": list(contract.get("standard_refs") or []),
        "acceptance": list(contract.get("acceptance") or []),
        "blockers": state["blockers"],
    })
    return payload


def audit_context_payload(command, section, path, manifest_sha, state):
    contract = state["report_content_contract"] or {}
    verification = {
        "status": state["verification_status"],
        "verdict": state["verification_verdict"],
        "checks": state["checks"],
        "blockers": state["verification_blockers"],
        "target": None,
        "body_sha256": None,
        "path": None,
        "sha256": None,
    }
    # Only fields recorded in the manifest are exposed; no other artifact is read.
    raw_verification = state.get("raw_verification") or {}
    for key in ("target", "body_sha256", "path", "sha256"):
        if raw_verification.get(key) is not None:
            verification[key] = raw_verification.get(key)
    payload = base_payload(command, section, path, manifest_sha, state)
    payload.update({
        "ok": state["ok"],
        "ready_for_writing": state["ready_for_writing"],
        "verification": verification,
        "blockers": state["blockers"],
        "artifact_hashes": state["artifact_hashes"],
        "report_content_contract_check": {
            "section": contract.get("section"),
            "ok": state["contract_ok"],
        },
    })
    return payload


PAYLOAD_BUILDERS = {
    "status": status_payload,
    "writing-context": writing_context_payload,
    "audit-context": audit_context_payload,
}


# ---------------------------------------------------------------------------
# consumption
# ---------------------------------------------------------------------------

def error_payload(command, section, code, message, detail=None):
    blocker = consumer_blocker(
        code, "consume", message, detail=detail
    )
    return {
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "artifact_kind": CONSUMER_KIND,
        "command": command,
        "project_id": None,
        "section": section,
        "pipeline": {
            "path": "_pipeline/%s.json" % section,
            "sha256": None,
        },
        "ok": False,
        "ready_for_writing": None,
        "verification": {"status": None, "verdict": None},
        "blockers": [blocker],
        "error_code": code,
        "error": message,
    }


def primary_blocker(data, state):
    """Pick the most informative blocker for ``error_code``/``error``.

    A failed pipeline records its real reason (``E_PROFILE_MISSING`` etc.) in
    ``blockers``; prefer that over consumer-generated symptoms when the
    manifest is not ready.  Otherwise use the first consumer blocker.
    """
    if isinstance(data, dict) and data.get("ready_for_writing") is not True:
        for item in data.get("blockers") or []:
            if isinstance(item, dict) and item.get("code"):
                return item
    for item in state.get("blockers") or []:
        if item.get("code"):
            return item
    return None


def consume(command, project_arg, section):
    section = str(section)
    if not SECTION_RE.fullmatch(section):
        raise ConsumerError(
            "E_SECTION_INVALID",
            "section must be a simple id (letters/digits/._-), got %r" % section,
        )
    root = resolve_project_root(project_arg)
    manifest_path = root / "_pipeline" / ("%s.json" % section)
    if not manifest_path.is_file():
        raise ConsumerError(
            "E_PIPELINE_MISSING",
            "missing pipeline manifest: %s" % manifest_path,
            {"path": str(manifest_path)},
        )
    try:
        raw = manifest_path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ConsumerError(
            "E_PIPELINE_INVALID",
            "%s: %s" % (type(exc).__name__, exc),
            {"path": str(manifest_path)},
        )

    state = inspect_manifest(data, section)
    # Audit-context intentionally exposes the recorded verification metadata.
    verification = data.get("verification") if isinstance(data, dict) else None
    state["raw_verification"] = verification if isinstance(verification, dict) else {}

    rel_path = "_pipeline/%s.json" % section
    builder = PAYLOAD_BUILDERS[command]
    payload = builder(command, section, rel_path, sha256_bytes(raw), state)
    if not state["ok"]:
        primary = primary_blocker(data, state)
        payload["error_code"] = (
            primary.get("code") if primary else "E_NOT_READY"
        )
        payload["error"] = (
            primary.get("message") if primary else "not ready"
        )
    return (0 if state["ok"] else 1), payload


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(
            "A7 pipeline consumer: read _pipeline/<section>.json for writing and "
            "audit (read-only, fail-closed, stdlib only, no LLM)."
        ),
    )
    sub = parser.add_subparsers(dest="command", title="commands")
    sub.add_parser(
        "status",
        help="show ready_for_writing, verification verdict and blockers",
    )
    sub.add_parser(
        "writing-context",
        help="emit report_content_contract and claim/calculation/standard refs",
    )
    sub.add_parser(
        "audit-context",
        help="emit verification checks, blockers and artifact hashes",
    )
    for name in ("status", "writing-context", "audit-context"):
        command_parser = sub.choices[name]
        command_parser.add_argument(
            "--project", required=True,
            help="project root, or its ch5-e2e child (e.g. BENCHMARK/PROJECT/ch5-e2e)",
        )
        command_parser.add_argument(
            "--section", required=True, help="section id, e.g. 5.3"
        )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    try:
        rc, payload = consume(args.command, args.project, args.section)
    except ConsumerError as exc:
        payload = error_payload(
            args.command, args.section, exc.code, exc.message, exc.detail
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return exc.rc
    except Exception as exc:  # pragma: no cover - defensive fail-closed path
        payload = error_payload(
            args.command,
            args.section,
            "E_INTERNAL",
            "%s: %s" % (type(exc).__name__, exc),
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
