"""Progressive Tool Discovery CLI for edt_tools.

Usage:
    python3 -m edt_tools.cli list [--domain foundation|math|mechanical|electrical|civil|structural]
    python3 -m edt_tools.cli schema <tool>[.<op>]
    python3 -m edt_tools.cli run <tool>.<op> --input payload.json [--out result.json]
    python3 -m edt_tools.cli run <tool>.<op> --json '{"...": ...}'
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import (
    civil_geotech_hydro,
    constraint_gate,
    deliverable_builder,
    elec_kernel,
    env_probe,
    geom_bim_kernel,
    math_core,
    mech_thermal_fluid,
    project_indexer,
    sheet_audit_v2,
    struct_kernel,
    unit_engine,
)
from ._common import dumps_json

REGISTRY: dict[str, dict[str, Any]] = {
    "env_probe": {"domain": "foundation", "module": env_probe, "summary": "Detect Python packages, CLI binaries, CPU/RAM, and stdlib/accelerated routing."},
    "unit_engine": {"domain": "foundation", "module": unit_engine, "summary": "Exact SI <-> US Customary conversions and dimensional consistency checks."},
    "project_indexer": {"domain": "foundation", "module": project_indexer, "summary": "Cross-document search (PDF/XLSX/DOCX/EML/CAD) and revision timeline."},
    "constraint_gate": {"domain": "foundation", "module": constraint_gate, "summary": "Hard-constraint (G=1) ledger, deliverable ZIP/SHA256 integrity, cross-file checks."},
    "math_core": {"domain": "math", "module": math_core, "summary": "Linear systems, Brent roots, 1D PCHIP/linear/log interpolation, Student-t, Simplex LP."},
    "geom_bim_kernel": {"domain": "mechanical", "module": geom_bim_kernel, "summary": "3D clash/clearance verifier (OBB/capsule/cylinder) and 3D A* path router."},
    "sheet_audit_v2": {"domain": "foundation", "module": sheet_audit_v2, "summary": "XLSX formula lineage/drift audit, Life-Cycle Cost (NPV/EUAC), BOM reconciler."},
    "elec_kernel": {"domain": "electrical", "module": elec_kernel, "summary": "Batch circuit AC voltage drop (approx & phasor), ampacity derating, conduit fill, DER screening."},
    "mech_thermal_fluid": {"domain": "mechanical", "module": mech_thermal_fluid, "summary": "Darcy-Weisbach/Colebrook-White pipe hydraulics, flushing, pump power, heat balance, CFD validation."},
    "civil_geotech_hydro": {"domain": "civil", "module": civil_geotech_hydro, "summary": "1D consolidation, Rankine shoring, Manning/spillway hydraulics, and 4D CPM schedule."},
    "deliverable_builder": {"domain": "foundation", "module": deliverable_builder, "summary": "Pure-stdlib production file writers for .docx memos/tables, 2D .dxf drawings, and minimal IFC4 models."},
    "struct_kernel": {"domain": "structural", "module": struct_kernel, "summary": "Load combinations, flexible/rigid diaphragm torsion, 1D continuous beam/deck FEM."},
}


def cmd_list(domain: str | None = None) -> dict[str, Any]:
  items = []
  for name, meta in REGISTRY.items():
    if domain and meta["domain"] != domain.lower():
      continue
    ops = sorted(meta["module"].SCHEMAS.keys())
    items.append({
        "tool": name,
        "domain": meta["domain"],
        "ops": ops,
        "summary": meta["summary"],
    })
  return {"status": "pass", "tools": items}


def cmd_schema(target: str) -> dict[str, Any]:
  if "." in target:
    tool_name, op_name = target.split(".", 1)
  else:
    tool_name, op_name = target, None
  if tool_name not in REGISTRY:
    return {"status": "fail", "error": f"Unknown tool: {tool_name}", "available_tools": sorted(REGISTRY)}
  schemas = REGISTRY[tool_name]["module"].SCHEMAS
  if op_name is not None:
    if op_name not in schemas:
      return {"status": "fail", "error": f"Unknown op {op_name!r} on {tool_name}", "available_ops": sorted(schemas)}
    return {"status": "pass", "tool": tool_name, "op": op_name, "schema": schemas[op_name]}
  return {"status": "pass", "tool": tool_name, "ops": schemas}


def cmd_run(target: str, payload: dict[str, Any]) -> dict[str, Any]:
  if "." not in target:
    return {"status": "fail", "error": f"Target must be <tool>.<op>, got {target!r}"}
  tool_name, op_name = target.split(".", 1)
  if tool_name not in REGISTRY:
    return {"status": "fail", "error": f"Unknown tool: {tool_name}", "available_tools": sorted(REGISTRY)}
  return REGISTRY[tool_name]["module"].dispatch(op_name, payload)


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(prog="edt_tools", description="Generic engineering toolset CLI")
  sub = parser.add_subparsers(dest="command", required=True)

  p_list = sub.add_parser("list", help="List available tools and ops")
  p_list.add_argument("--domain", default=None)

  p_schema = sub.add_parser("schema", help="Inspect JSON input/output schema for a tool or tool.op")
  p_schema.add_argument("target")

  p_run = sub.add_parser("run", help="Execute tool.op with JSON input")
  p_run.add_argument("target")
  p_run.add_argument("--input", dest="input_path", default=None, help="Path to JSON payload file")
  p_run.add_argument("--json", dest="json_str", default=None, help="Inline JSON payload string")
  p_run.add_argument("--out", dest="out_path", default=None, help="Optional output JSON file path")

  args = parser.parse_args(argv)
  if args.command == "list":
    result = cmd_list(args.domain)
  elif args.command == "schema":
    result = cmd_schema(args.target)
  elif args.command == "run":
    if args.input_path:
      with open(args.input_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    elif args.json_str:
      payload = json.loads(args.json_str)
    else:
      payload = {}
    result = cmd_run(args.target, payload)
    if args.out_path:
      with open(args.out_path, "w", encoding="utf-8") as fh:
        fh.write(dumps_json(result))
  else:
    result = {"status": "fail", "error": f"Unknown command: {args.command}"}

  print(dumps_json(result))
  return 0 if result.get("status") != "fail" else 1


if __name__ == "__main__":
  raise SystemExit(main())
