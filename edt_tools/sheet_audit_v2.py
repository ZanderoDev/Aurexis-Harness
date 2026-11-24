"""Tool 7: Unified XLSX lineage auditor, Life-Cycle Cost (LCC), and BOM reconciler."""

from __future__ import annotations

import math
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float


def audit_xlsx(payload: dict[str, Any]) -> dict[str, Any]:
  import edt_kernels  # type: ignore

  path = str(payload["path"])
  auditor = edt_kernels.SpreadsheetLineageAndDriftAuditor(
      absolute_tolerance=float(payload.get("abs_tol", 1e-9)),
      relative_tolerance=float(payload.get("rel_tol", 1e-9)),
  )
  cert = auditor.audit(path)
  st = (
      "fail"
      if cert["status"] == "issues_detected"
      else "indeterminate"
      if cert["status"] == "partial_audit"
      else "pass"
  )
  return make_result(tool="sheet_audit_v2", op="audit_xlsx", status=st, data=cert)


def lcc_analysis(payload: dict[str, Any]) -> dict[str, Any]:
  """Evaluates one or more engineering alternatives by NPV and EUAC with separate escalation rates."""
  discount_rate = finite_float(payload["discount_rate"], "discount_rate")
  if discount_rate <= -1.0:
    raise ValueError("discount_rate must exceed -1.0")
  study_years = int(payload["study_period_years"])
  if study_years < 1:
    raise ValueError("study_period_years must be >= 1")
  currency = str(payload.get("currency", "USD"))
  alternatives = list(payload.get("alternatives") or [])
  if not alternatives:
    raise ValueError("alternatives must be non-empty")

  crf = (
      (discount_rate * (1.0 + discount_rate) ** study_years)
      / ((1.0 + discount_rate) ** study_years - 1.0)
      if abs(discount_rate) > 1e-12
      else 1.0 / study_years
  )

  rows = []
  for alt in alternatives:
    aid = str(alt["id"])
    capex = finite_float(alt.get("capex", 0.0), "capex")
    salvage = finite_float(alt.get("salvage_value", 0.0), "salvage_value")
    # Recurring streams: list of {name, annual_cost_year1, escalation_rate}
    streams = list(alt.get("annual_streams") or [])
    # One-time scheduled replacements: list of {year, cost, escalation_rate}
    one_times = list(alt.get("one_time_costs") or [])

    pv_streams = {}
    pv_recurring_total = 0.0
    for st in streams:
      sname = str(st.get("name", "opex"))
      c1 = finite_float(st.get("annual_cost_year1", 0.0), sname)
      esc = finite_float(st.get("escalation_rate", 0.0), f"{sname}.escalation_rate")
      pv = math.fsum(
          (c1 * ((1.0 + esc) ** (t - 1))) / ((1.0 + discount_rate) ** t)
          for t in range(1, study_years + 1)
      )
      pv_streams[sname] = pv
      pv_recurring_total += pv

    pv_onetime = 0.0
    for ot in one_times:
      yr = int(ot["year"])
      if not 0 <= yr <= study_years:
        raise ValueError(f"one_time_cost year {yr} outside [0, {study_years}]")
      cost = finite_float(ot["cost"], "one_time_cost")
      esc = finite_float(ot.get("escalation_rate", 0.0), "escalation_rate")
      pv_onetime += (cost * ((1.0 + esc) ** yr)) / ((1.0 + discount_rate) ** yr)

    pv_salvage = salvage / ((1.0 + discount_rate) ** study_years)
    npv_cost = capex + pv_recurring_total + pv_onetime - pv_salvage
    euac = npv_cost * crf
    rows.append({
        "id": aid,
        "capex": capex,
        "pv_streams": pv_streams,
        "pv_one_time_costs": pv_onetime,
        "pv_salvage_credit": pv_salvage,
        "npv_total_cost": npv_cost,
        "euac": euac,
        "currency": currency,
    })

  rows.sort(key=lambda r: r["npv_total_cost"])
  best = rows[0]
  return make_result(
      tool="sheet_audit_v2",
      op="lcc_analysis",
      status="pass",
      data={
          "currency": currency,
          "discount_rate": discount_rate,
          "study_period_years": study_years,
          "capital_recovery_factor": crf,
          "lowest_npv_alternative": best["id"],
          "alternatives_ranked": rows,
      },
      assumptions=[
          "End-of-year discrete compounding; CapEx at t=0; annual_cost_year1 occurs at t=1 with escalation applied for t>=2.",
          "Before-tax basis unless tax/depreciation streams are explicitly included in annual_streams.",
      ],
  )


def reconcile_bom(payload: dict[str, Any]) -> dict[str, Any]:
  """Checks BOM arithmetic (qty * unit_price == ext_price), duplicate IDs, and declared grand total."""
  items = list(payload.get("items") or [])
  tol = nonnegative_float(payload.get("abs_tol", 0.01), "abs_tol")
  declared_total = payload.get("declared_total")

  seen_ids: set[str] = set()
  duplicate_ids: list[str] = []
  line_drifts = []
  computed_total = 0.0

  for idx, item in enumerate(items):
    iid = str(item.get("id", f"row_{idx + 1}"))
    if iid in seen_ids:
      duplicate_ids.append(iid)
    seen_ids.add(iid)
    qty = finite_float(item["qty"], f"{iid}.qty")
    unit_price = finite_float(item["unit_price"], f"{iid}.unit_price")
    expected_ext = qty * unit_price
    computed_total += expected_ext
    if "extended_price" in item and item["extended_price"] is not None:
      actual_ext = finite_float(item["extended_price"], f"{iid}.extended_price")
      if abs(actual_ext - expected_ext) > tol:
        line_drifts.append({
            "id": iid,
            "qty": qty,
            "unit_price": unit_price,
            "expected_extended_price": expected_ext,
            "declared_extended_price": actual_ext,
            "drift": actual_ext - expected_ext,
        })

  total_drift = None
  if declared_total is not None:
    dt = finite_float(declared_total, "declared_total")
    if abs(dt - computed_total) > tol:
      total_drift = {"declared_total": dt, "computed_total": computed_total, "drift": dt - computed_total}

  ok = not duplicate_ids and not line_drifts and total_drift is None
  return make_result(
      tool="sheet_audit_v2",
      op="reconcile_bom",
      status="pass" if ok else "fail",
      data={
          "item_count": len(items),
          "computed_total": computed_total,
          "duplicate_ids": sorted(set(duplicate_ids)),
          "line_drifts": line_drifts,
          "total_drift": total_drift,
      },
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "audit_xlsx": {
        "description": "Audit XLSX formulas vs cached values, hidden sheets/rows/cols, cycles, and named ranges.",
        "input": {"path": "str", "abs_tol": "optional float", "rel_tol": "optional float"},
        "output": "status=pass|fail|indeterminate, full lineage certificate",
    },
    "lcc_analysis": {
        "description": "Engineering Life-Cycle Cost (NPV & EUAC) comparison across alternatives with escalation and salvage.",
        "input": {
            "discount_rate": "float",
            "study_period_years": "int >= 1",
            "currency": "optional str",
            "alternatives": [{"id": "str", "capex": "float", "salvage_value": "float", "annual_streams": [{"name": "str", "annual_cost_year1": "float", "escalation_rate": "float"}], "one_time_costs": [{"year": "int", "cost": "float"}]}],
        },
        "output": "status=pass, lowest_npv_alternative, alternatives_ranked",
    },
    "reconcile_bom": {
        "description": "Verify BOM/takeoff line-item math (qty*unit_price), duplicate IDs, and grand total.",
        "input": {"items": [{"id": "str", "qty": "float", "unit_price": "float", "extended_price": "optional float"}], "declared_total": "optional float", "abs_tol": "optional float"},
        "output": "status=pass|fail, computed_total, line_drifts, duplicate_ids, total_drift",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "audit_xlsx":
      return audit_xlsx(payload)
    if op == "lcc_analysis":
      return lcc_analysis(payload)
    if op == "reconcile_bom":
      return reconcile_bom(payload)
    raise ValueError(f"Unknown sheet_audit_v2 op: {op}")
  except Exception as exc:
    return make_result(tool="sheet_audit_v2", op=op, status="fail", data={"error": str(exc)})
