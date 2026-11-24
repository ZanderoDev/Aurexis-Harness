"""Tool 1: Environment and capability profiler (stdlib-only)."""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
from typing import Any

from ._common import make_result

DEFAULT_PACKAGES = (
    "numpy",
    "scipy",
    "pandas",
    "openpyxl",
    "pypdf",
    "pdfplumber",
    "pypdfium2",
    "PIL",
    "ifcopenshell",
    "ezdxf",
    "networkx",
    "pulp",
    "z3",
    "sympy",
    "matplotlib",
    "docx",
    "yaml",
)

DEFAULT_BINARIES = (
    "python3",
    "pdftotext",
    "pdfinfo",
    "pdftoppm",
    "qpdf",
    "gs",
    "libreoffice",
    "soffice",
    "unzip",
    "zip",
    "octave",
    "gmsh",
    "freecadcmd",
    "FreeCADCmd",
    "dwg2dxf",
    "ODAFileConverter",
)


def _mem_total_mb() -> float | None:
  try:
    with open("/proc/meminfo", "r", encoding="utf-8") as fh:
      for line in fh:
        if line.startswith("MemTotal:"):
          kb = int(line.split()[1])
          return round(kb / 1024.0, 1)
  except OSError:
    return None
  return None


def probe(payload: dict[str, Any] | None = None) -> dict[str, Any]:
  payload = payload or {}
  packages = list(payload.get("check_packages") or DEFAULT_PACKAGES)
  binaries = list(payload.get("check_binaries") or DEFAULT_BINARIES)

  avail_pkg: dict[str, bool] = {}
  for pkg in packages:
    name = str(pkg).strip()
    if not name:
      continue
    try:
      avail_pkg[name] = importlib.util.find_spec(name) is not None
    except Exception:
      avail_pkg[name] = False

  avail_bin: dict[str, str | None] = {}
  for b in binaries:
    name = str(b).strip()
    if not name:
      continue
    avail_bin[name] = shutil.which(name)

  routing = {
      "linalg": "numpy" if avail_pkg.get("numpy") else "stdlib",
      "optimize": "scipy" if avail_pkg.get("scipy") else "stdlib",
      "xlsx": "openpyxl+stdlib_audit" if avail_pkg.get("openpyxl") else "stdlib",
      "pdf_text": (
          "pypdf"
          if avail_pkg.get("pypdf")
          else "pdfplumber"
          if avail_pkg.get("pdfplumber")
          else "pdftotext"
          if avail_bin.get("pdftotext")
          else "stdlib_fallback_or_view_image"
      ),
      "ifc": "ifcopenshell+stdlib" if avail_pkg.get("ifcopenshell") else "stdlib",
      "dxf": "ezdxf+stdlib" if avail_pkg.get("ezdxf") else "stdlib",
  }

  return make_result(
      tool="env_probe",
      op="probe",
      status="pass",
      data={
          "python_version": platform.python_version(),
          "python_executable": sys.executable,
          "platform": platform.platform(),
          "cpu_count": os.cpu_count(),
          "mem_total_mb": _mem_total_mb(),
          "cwd": os.getcwd(),
          "available_packages": avail_pkg,
          "available_binaries": avail_bin,
          "backend_routing": routing,
      },
      assumptions=["Reflects current task container sys.path and PATH only."],
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "probe": {
        "description": "Inspect container Python version, installed packages, CLI binaries, CPU/RAM, and recommended stdlib/accelerated backend routing.",
        "input": {
            "check_packages": "optional list[str] of Python module names",
            "check_binaries": "optional list[str] of CLI executable names",
        },
        "output": "status=pass with available_packages, available_binaries, backend_routing",
    }
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  if op == "probe":
    return probe(payload)
  raise ValueError(f"Unknown env_probe op: {op}")
