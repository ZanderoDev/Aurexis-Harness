"""Shared deterministic JSON serialization and contract helpers for edt_tools."""

from __future__ import annotations

import json
import math
from typing import Any


def dumps_json(value: Any, *, indent: int | None = 2) -> str:
  return json.dumps(
      value,
      ensure_ascii=False,
      sort_keys=True,
      indent=indent,
      allow_nan=False,
  )


def finite_float(value: Any, name: str = "value") -> float:
  if isinstance(value, bool):
    raise ValueError(f"{name} must be a finite real number, got bool")
  result = float(value)
  if not math.isfinite(result):
    raise ValueError(f"{name} must be finite, got {value!r}")
  return result


def positive_float(value: Any, name: str = "value") -> float:
  result = finite_float(value, name)
  if result <= 0.0:
    raise ValueError(f"{name} must be positive, got {result}")
  return result


def nonnegative_float(value: Any, name: str = "value") -> float:
  result = finite_float(value, name)
  if result < 0.0:
    raise ValueError(f"{name} must be nonnegative, got {result}")
  return result


def quantity(value: float, unit: str) -> dict[str, Any]:
  return {"value": finite_float(value, "value"), "unit": str(unit)}


def make_result(
    *,
    tool: str,
    op: str,
    status: str,
    data: dict[str, Any],
    assumptions: list[str] | None = None,
    validity_warnings: list[str] | None = None,
    evidence_refs: list[str] | None = None,
) -> dict[str, Any]:
  if status not in ("pass", "fail", "indeterminate"):
    raise ValueError(f"invalid status: {status!r}")
  return {
      "tool": tool,
      "op": op,
      "schema_version": 1,
      "status": status,
      "data": data,
      "assumptions": list(assumptions or []),
      "validity_warnings": list(validity_warnings or []),
      "evidence_refs": list(evidence_refs or []),
  }
