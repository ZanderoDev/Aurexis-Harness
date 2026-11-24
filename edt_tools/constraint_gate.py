"""Tool 4: Hard-constraint ledger (G=1) and cross-deliverable integrity verifier."""

from __future__ import annotations

import hashlib
import math
import os
import zipfile
from typing import Any

from ._common import finite_float, make_result
from .unit_engine import convert_value


def _compare(lhs: float, rhs: float, op: str, tol: float = 1e-9) -> tuple[bool, float]:
  """Returns (passed, slack) where slack >= 0 means constraint satisfied."""
  if op == "<=":
    slack = rhs - lhs
    return lhs <= rhs + tol, slack
  if op == "<":
    slack = rhs - lhs
    return lhs < rhs - tol, slack
  if op == ">=":
    slack = lhs - rhs
    return lhs >= rhs - tol, slack
  if op == ">":
    slack = lhs - rhs
    return lhs > rhs + tol, slack
  if op == "==":
    diff = abs(lhs - rhs)
    return diff <= tol, -diff
  raise ValueError(f"Unsupported comparison operator: {op!r}")


def _check_file_integrity(path: str) -> dict[str, Any]:
  row: dict[str, Any] = {"path": path, "ok": False}
  try:
    if os.path.islink(path) or not os.path.isfile(path):
      raise ValueError("not a regular non-symlink file")
    size = os.path.getsize(path)
    if size == 0:
      raise ValueError("empty file")
    h = hashlib.sha256()
    with open(path, "rb") as fh:
      for chunk in iter(lambda: fh.read(1024 * 1024), b""):
        h.update(chunk)
    members = None
    if path.lower().endswith((".zip", ".xlsx", ".xlsm", ".docx", ".pptx")):
      with zipfile.ZipFile(path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
          raise ValueError(f"corrupt archive member: {bad}")
        members = len(zf.namelist())
    row.update(ok=True, size=size, sha256=h.hexdigest())
    if members is not None:
      row["archive_members"] = members
  except Exception as exc:
    row["error"] = str(exc)
  return row


def verify_gate(payload: dict[str, Any]) -> dict[str, Any]:
  """Evaluates hard/soft constraints with unit conversion, deliverable integrity, and cross-file numeric consistency.

  Also emits an `audit_checks` array directly compatible with runtime.py audit_command JSON.
  """
  constraints = payload.get("constraints") or []
  deliverables = payload.get("deliverables") or []
  cross_checks = payload.get("cross_checks") or []
  tol = float(payload.get("tol", 1e-9))
  require_citations = bool(payload.get("require_citations", False))

  evaluated = []
  audit_checks = []
  hard_total = 0
  hard_pass = 0
  hard_fail = []
  hard_indet = []
  all_pass = 0

  for idx, item in enumerate(constraints):
    cid = str(item.get("id") or f"C{idx + 1}")
    hard = bool(item.get("hard", True))
    op = str(item.get("op", "<="))
    source = str(item.get("source") or "")
    actual_obj = item.get("actual")
    limit_obj = item.get("limit")

    if hard:
      hard_total += 1

    if require_citations and not source.strip():
      st = "indeterminate"
      rec = {"id": cid, "hard": hard, "status": st, "reason": "missing required source citation (file/clause)", "source": source}
      if hard:
        hard_indet.append(cid)
      evaluated.append(rec)
      audit_checks.append({"id": cid, "status": st, "evidence": "indeterminate: missing source citation"})
      continue

    if actual_obj is None or limit_obj is None:
      st = "indeterminate"
      rec = {"id": cid, "hard": hard, "status": st, "reason": "missing actual or limit", "source": source}
      if hard:
        hard_indet.append(cid)
      evaluated.append(rec)
      audit_checks.append({"id": cid, "status": st, "evidence": f"indeterminate: missing actual/limit (source={source})"})
      continue

    try:
      if isinstance(actual_obj, dict):
        a_val = finite_float(actual_obj["value"], f"{cid}.actual")
        a_unit = str(actual_obj.get("unit", "1"))
      else:
        a_val, a_unit = finite_float(actual_obj, f"{cid}.actual"), "1"

      if isinstance(limit_obj, dict):
        l_val = finite_float(limit_obj["value"], f"{cid}.limit")
        l_unit = str(limit_obj.get("unit", a_unit))
      else:
        l_val, l_unit = finite_float(limit_obj, f"{cid}.limit"), a_unit

      if a_unit != l_unit:
        a_in_limit_unit, _, _ = convert_value(a_val, a_unit, l_unit)
      else:
        a_in_limit_unit = a_val

      passed, slack = _compare(a_in_limit_unit, l_val, op, tol=tol)
      st = "pass" if passed else "fail"
      if passed:
        all_pass += 1
        if hard:
          hard_pass += 1
      elif hard:
        hard_fail.append(cid)
      rec = {
          "id": cid,
          "hard": hard,
          "status": st,
          "actual_in_limit_unit": {"value": a_in_limit_unit, "unit": l_unit},
          "limit": {"value": l_val, "unit": l_unit},
          "op": op,
          "slack": {"value": slack, "unit": l_unit},
          "source": source,
      }
      evaluated.append(rec)
      audit_checks.append({
          "id": cid,
          "status": st,
          "evidence": f"{a_in_limit_unit:.6g} {l_unit} {op} {l_val:.6g} {l_unit} (slack={slack:.6g}, source={source})",
      })
    except Exception as exc:
      st = "fail"
      if hard:
        hard_fail.append(cid)
      evaluated.append({"id": cid, "hard": hard, "status": st, "error": str(exc), "source": source})
      audit_checks.append({"id": cid, "status": st, "evidence": f"evaluation error: {exc}"})

  file_rows = [_check_file_integrity(str(p)) for p in deliverables]
  files_ok = all(r["ok"] for r in file_rows) if file_rows else True
  for r in file_rows:
    audit_checks.append({
        "id": f"file_integrity:{os.path.basename(r['path'])}",
        "status": "pass" if r["ok"] else "fail",
        "evidence": f"size={r.get('size')} sha256={str(r.get('sha256',''))[:12]}" if r["ok"] else str(r.get("error")),
    })

  cross_rows = []
  cross_ok = True
  for idx, chk in enumerate(cross_checks):
    cc_id = str(chk.get("id") or f"cross_{idx + 1}")
    try:
      v1 = finite_float(chk["value_a"], f"{cc_id}.value_a")
      v2 = finite_float(chk["value_b"], f"{cc_id}.value_b")
      rel_tol = float(chk.get("rel_tol", 1e-4))
      abs_tol = float(chk.get("abs_tol", 1e-6))
      ok = math.isclose(v1, v2, rel_tol=rel_tol, abs_tol=abs_tol)
      if not ok:
        cross_ok = False
      cross_rows.append({
          "id": cc_id,
          "status": "pass" if ok else "fail",
          "value_a": v1,
          "value_b": v2,
          "abs_diff": abs(v1 - v2),
      })
      audit_checks.append({
          "id": cc_id,
          "status": "pass" if ok else "fail",
          "evidence": f"value_a={v1} vs value_b={v2} (diff={abs(v1-v2):.6g})",
      })
    except Exception as exc:
      cross_ok = False
      cross_rows.append({"id": cc_id, "status": "fail", "error": str(exc)})
      audit_checks.append({"id": cc_id, "status": "fail", "evidence": str(exc)})

  p_frac = (all_pass / len(constraints)) if constraints else 1.0
  if hard_fail or not files_ok or not cross_ok:
    overall = "fail"
    gate_g = 0
  elif hard_indet:
    overall = "indeterminate"
    gate_g = 0
  else:
    overall = "pass"
    gate_g = 1

  return make_result(
      tool="constraint_gate",
      op="verify_gate",
      status=overall,
      data={
          "G": gate_g,
          "p": p_frac,
          "hard_total": hard_total,
          "hard_pass": hard_pass,
          "failed_hard": hard_fail,
          "indeterminate_hard": hard_indet,
          "constraints": evaluated,
          "deliverables": file_rows,
          "cross_checks": cross_rows,
          "checks": audit_checks,
      },
      assumptions=["Gate G=1 is conditional on completeness of caller-supplied constraint list."],
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "verify_gate": {
        "description": "Evaluate hard/soft constraints with automatic unit conversion, deliverable integrity (ZIP/size/SHA256), and cross-file numeric consistency. Emits G (0/1), p, and audit checks JSON.",
        "input": {
            "constraints": [{"id": "str", "hard": "bool", "actual": {"value": "float", "unit": "str"}, "limit": {"value": "float", "unit": "str"}, "op": "<=|>=|<|>|==", "source": "str"}],
            "deliverables": ["optional list of file paths"],
            "cross_checks": [{"id": "str", "value_a": "float", "value_b": "float", "rel_tol": "optional float"}],
        },
        "output": "status=pass|fail|indeterminate, G=0|1, p, checks=[...]",
    }
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  if op == "verify_gate":
    return verify_gate(payload)
  raise ValueError(f"Unknown constraint_gate op: {op}")
