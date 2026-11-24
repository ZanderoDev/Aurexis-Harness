"""Tool 2: Exact dimensional analysis and SI <-> US Customary unit engine (stdlib-only)."""

from __future__ import annotations

from fractions import Fraction
import math
import re
from typing import Any

from ._common import finite_float, make_result

# Dimensions: (L, M, T, I, Theta) -> meter, kilogram, second, ampere, kelvin
Dim = tuple[int, int, int, int, int]

DIM_ZERO: Dim = (0, 0, 0, 0, 0)
DIM_L: Dim = (1, 0, 0, 0, 0)
DIM_M: Dim = (0, 1, 0, 0, 0)
DIM_T: Dim = (0, 0, 1, 0, 0)
DIM_I: Dim = (0, 0, 0, 1, 0)
DIM_TH: Dim = (0, 0, 0, 0, 1)

DIM_AREA: Dim = (2, 0, 0, 0, 0)
DIM_VOL: Dim = (3, 0, 0, 0, 0)
DIM_VEL: Dim = (1, 0, -1, 0, 0)
DIM_ACC: Dim = (1, 0, -2, 0, 0)
DIM_FLOW: Dim = (3, 0, -1, 0, 0)
DIM_FORCE: Dim = (1, 1, -2, 0, 0)
DIM_PRESS: Dim = (-1, 1, -2, 0, 0)
DIM_ENERGY: Dim = (2, 1, -2, 0, 0)
DIM_POWER: Dim = (2, 1, -3, 0, 0)
DIM_VOLT: Dim = (2, 1, -3, -1, 0)
DIM_OHM: Dim = (2, 1, -3, -2, 0)
DIM_DENS: Dim = (-3, 1, 0, 0, 0)
DIM_UNIT_WT: Dim = (-2, 1, -2, 0, 0)
DIM_MOMENT: Dim = (2, 1, -2, 0, 0)
DIM_LINE_LOAD: Dim = (0, 1, -2, 0, 0)
DIM_VISC: Dim = (-1, 1, -1, 0, 0)
DIM_SPEC_HEAT: Dim = (2, 0, -2, 0, -1)

# Exact constants (ISO / NIST)
G0 = Fraction(980665, 100000)  # 9.80665 m/s^2
INCH_M = Fraction(254, 10000)  # 0.0254 m
FOOT_M = Fraction(3048, 10000)  # 0.3048 m
LB_KG = Fraction(45359237, 100000000)  # 0.45359237 kg
LBF_N = LB_KG * G0
GAL_M3 = Fraction(231, 1) * (INCH_M ** 3)  # US liquid gallon = 231 in^3
BTU_J = Fraction(105505585262, 100000000)  # IT BTU = 1055.05585262 J
WATER_DENS_STD = Fraction(1000, 1)  # kg/m^3 at 4 C (documented in assumptions)

# Base unit table: symbol -> (scale_to_SI_Fraction, dimension)
UNIT_TABLE: dict[str, tuple[Fraction, Dim]] = {
    # Dimensionless
    "1": (Fraction(1), DIM_ZERO),
    "unitless": (Fraction(1), DIM_ZERO),
    "rad": (Fraction(1), DIM_ZERO),
    "pct": (Fraction(1, 100), DIM_ZERO),
    "%": (Fraction(1, 100), DIM_ZERO),
    "deg": (Fraction(3141592653589793, 180000000000000000), DIM_ZERO),
    # Length
    "m": (Fraction(1), DIM_L),
    "mm": (Fraction(1, 1000), DIM_L),
    "cm": (Fraction(1, 100), DIM_L),
    "km": (Fraction(1000), DIM_L),
    "in": (INCH_M, DIM_L),
    "ft": (FOOT_M, DIM_L),
    "yd": (FOOT_M * 3, DIM_L),
    "mi": (FOOT_M * 5280, DIM_L),
    "mil": (INCH_M / 1000, DIM_L),
    # Area
    "m2": (Fraction(1), DIM_AREA),
    "mm2": (Fraction(1, 1000000), DIM_AREA),
    "cm2": (Fraction(1, 10000), DIM_AREA),
    "in2": (INCH_M ** 2, DIM_AREA),
    "ft2": (FOOT_M ** 2, DIM_AREA),
    "acre": (FOOT_M ** 2 * 43560, DIM_AREA),
    "ha": (Fraction(10000), DIM_AREA),
    "kcmil": (Fraction(506707479, 1000000000000000), DIM_AREA),  # 0.506707479 mm^2 = 5.06707479e-7 m^2
    "mcm": (Fraction(506707479, 1000000000000000), DIM_AREA),
    # Volume
    "m3": (Fraction(1), DIM_VOL),
    "L": (Fraction(1, 1000), DIM_VOL),
    "l": (Fraction(1, 1000), DIM_VOL),
    "mL": (Fraction(1, 1000000), DIM_VOL),
    "ft3": (FOOT_M ** 3, DIM_VOL),
    "in3": (INCH_M ** 3, DIM_VOL),
    "yd3": ((FOOT_M * 3) ** 3, DIM_VOL),
    "gal": (GAL_M3, DIM_VOL),
    # Time
    "s": (Fraction(1), DIM_T),
    "ms": (Fraction(1, 1000), DIM_T),
    "min": (Fraction(60), DIM_T),
    "hr": (Fraction(3600), DIM_T),
    "h": (Fraction(3600), DIM_T),
    "day": (Fraction(86400), DIM_T),
    "yr": (Fraction(31557600), DIM_T),  # Julian year 365.25 d
    # Mass
    "kg": (Fraction(1), DIM_M),
    "g": (Fraction(1, 1000), DIM_M),
    "t": (Fraction(1000), DIM_M),
    "tonne": (Fraction(1000), DIM_M),
    "lbm": (LB_KG, DIM_M),
    "lb": (LB_KG, DIM_M),
    "ton_us": (LB_KG * 2000, DIM_M),
    # Flow rate
    "gpm": (GAL_M3 / 60, DIM_FLOW),
    "cfm": ((FOOT_M ** 3) / 60, DIM_FLOW),
    "cfs": (FOOT_M ** 3, DIM_FLOW),
    "lps": (Fraction(1, 1000), DIM_FLOW),
    "lpm": (Fraction(1, 60000), DIM_FLOW),
    # Velocity
    "fps": (FOOT_M, DIM_VEL),
    "fpm": (FOOT_M / 60, DIM_VEL),
    "mph": (FOOT_M * 5280 / 3600, DIM_VEL),
    # Force
    "N": (Fraction(1), DIM_FORCE),
    "kN": (Fraction(1000), DIM_FORCE),
    "MN": (Fraction(1000000), DIM_FORCE),
    "lbf": (LBF_N, DIM_FORCE),
    "kip": (LBF_N * 1000, DIM_FORCE),
    "kips": (LBF_N * 1000, DIM_FORCE),
    # Pressure / Stress
    "Pa": (Fraction(1), DIM_PRESS),
    "kPa": (Fraction(1000), DIM_PRESS),
    "MPa": (Fraction(1000000), DIM_PRESS),
    "GPa": (Fraction(1000000000), DIM_PRESS),
    "bar": (Fraction(100000), DIM_PRESS),
    "atm": (Fraction(101325), DIM_PRESS),
    "psi": (LBF_N / (INCH_M ** 2), DIM_PRESS),
    "ksi": (LBF_N * 1000 / (INCH_M ** 2), DIM_PRESS),
    "psf": (LBF_N / (FOOT_M ** 2), DIM_PRESS),
    "ksf": (LBF_N * 1000 / (FOOT_M ** 2), DIM_PRESS),
    "ft_H2O": (WATER_DENS_STD * G0 * FOOT_M, DIM_PRESS),
    "in_H2O": (WATER_DENS_STD * G0 * INCH_M, DIM_PRESS),
    "m_H2O": (WATER_DENS_STD * G0, DIM_PRESS),
    # Line loads & distributed loads
    "plf": (LBF_N / FOOT_M, DIM_LINE_LOAD),
    "klf": (LBF_N * 1000 / FOOT_M, DIM_LINE_LOAD),
    # Unit weight & density
    "pcf": (LBF_N / (FOOT_M ** 3), DIM_UNIT_WT),
    "kcf": (LBF_N * 1000 / (FOOT_M ** 3), DIM_UNIT_WT),
    # Energy & Power
    "J": (Fraction(1), DIM_ENERGY),
    "kJ": (Fraction(1000), DIM_ENERGY),
    "MJ": (Fraction(1000000), DIM_ENERGY),
    "Wh": (Fraction(3600), DIM_ENERGY),
    "kWh": (Fraction(3600000), DIM_ENERGY),
    "MWh": (Fraction(3600000000), DIM_ENERGY),
    "BTU": (BTU_J, DIM_ENERGY),
    "Btu": (BTU_J, DIM_ENERGY),
    "MBH": (BTU_J * 1000 / 3600, DIM_POWER),
    "W": (Fraction(1), DIM_POWER),
    "kW": (Fraction(1000), DIM_POWER),
    "MW": (Fraction(1000000), DIM_POWER),
    "VA": (Fraction(1), DIM_POWER),
    "kVA": (Fraction(1000), DIM_POWER),
    "MVA": (Fraction(1000000), DIM_POWER),
    "hp": (Fraction(74569987158227022, 100000000000000), DIM_POWER),
    "RT": (BTU_J * 12000 / 3600, DIM_POWER),  # Refrigeration ton = 12,000 BTU/hr
    "ton_ref": (BTU_J * 12000 / 3600, DIM_POWER),
    # Electrical
    "A": (Fraction(1), DIM_I),
    "mA": (Fraction(1, 1000), DIM_I),
    "kA": (Fraction(1000), DIM_I),
    "V": (Fraction(1), DIM_VOLT),
    "mV": (Fraction(1, 1000), DIM_VOLT),
    "kV": (Fraction(1000), DIM_VOLT),
    "ohm": (Fraction(1), DIM_OHM),
    "mohm": (Fraction(1, 1000), DIM_OHM),
    "kohm": (Fraction(1000), DIM_OHM),
    # Temperature differences (relative)
    "K": (Fraction(1), DIM_TH),
    "delta_K": (Fraction(1), DIM_TH),
    "delta_degC": (Fraction(1), DIM_TH),
    "delta_degF": (Fraction(5, 9), DIM_TH),
    "degR": (Fraction(5, 9), DIM_TH),
    # Viscosity
    "cP": (Fraction(1, 1000), DIM_VISC),
}

ABSOLUTE_TEMPS = {"K", "degC", "C", "degF", "F", "degR"}
WATER_HEAD_UNITS = {"ft_H2O", "in_H2O", "m_H2O"}

_TOKEN_RE = re.compile(r"([A-Za-z_%][A-Za-z0-9_%]*|1)(?:\^(-?\d+))?")


def _dim_add(a: Dim, b: Dim, sign: int = 1) -> Dim:
  return tuple(x + sign * y for x, y in zip(a, b))  # type: ignore[return-value]


def _dim_scale(a: Dim, power: int) -> Dim:
  return tuple(x * power for x in a)  # type: ignore[return-value]


def parse_unit(expr: str) -> tuple[Fraction, Dim, list[str]]:
  """Parses a compound unit expression like 'kips/ft', 'N*m', 'm^3/s', 'BTU/hr'."""
  raw = str(expr or "").strip()
  if not raw:
    raise ValueError("Unit expression must not be empty")
  if raw in ("degC", "C", "degF", "F"):
    raise ValueError(
        f"Absolute temperature unit {raw!r} cannot be parsed as a linear factor; "
        "use convert() directly or use delta_degC / delta_degF for temperature differences."
    )

  # Normalize parentheses (e.g. 'kJ/(kg*K)' -> 'kJ/kg/K', 'W/(m^2*K)' -> 'W/m^2/K')
  clean = raw.replace("·", "*").replace(" ", "")
  # Expand simple parenthesized denominator/numerator groups recursively
  paren_re = re.compile(r"\(([^()]+)\)(?:\^(-?\d+))?")
  while "(" in clean or ")" in clean:
    m_p = paren_re.search(clean)
    if m_p is None:
      raise ValueError(f"Unbalanced parentheses in unit expression: {expr!r}")
    inner = m_p.group(1)
    p_exp = int(m_p.group(2)) if m_p.group(2) is not None else 1
    preceding = clean[:m_p.start()]
    in_denom = preceding.endswith("/")
    # Multiply exponents inside group by p_exp, and flip '*' to '/' if preceded by '/'
    rep_tokens = []
    for sub_idx, sub_part in enumerate(inner.split("/")):
      sub_sign = 1 if sub_idx == 0 else -1
      for tok in sub_part.split("*"):
        if not tok:
          continue
        tm = _TOKEN_RE.fullmatch(tok)
        if tm is None:
          raise ValueError(f"Unsupported unit token {tok!r} in {expr!r}")
        sym = tm.group(1)
        e_val = (int(tm.group(2)) if tm.group(2) is not None else 1) * p_exp * sub_sign
        rep_tokens.append(f"{sym}^{e_val}" if e_val != 1 else sym)
    sep = "/" if in_denom else "*"
    expanded = sep.join(rep_tokens)
    clean = clean[:m_p.start()] + expanded + clean[m_p.end():]
  clean = re.sub(r"\*+", "*", clean)
  parts = clean.split("/")
  scale = Fraction(1)
  dim = DIM_ZERO
  warnings: list[str] = []

  for part_idx, part in enumerate(parts):
    sign = 1 if part_idx == 0 else -1
    if not part:
      raise ValueError(f"Malformed unit expression: {expr!r}")
    for factor in part.split("*"):
      if not factor:
        continue
      m = _TOKEN_RE.fullmatch(factor)
      if m is None:
        raise ValueError(f"Unsupported unit token {factor!r} in {expr!r}")
      sym = m.group(1)
      exp = int(m.group(2)) if m.group(2) is not None else 1
      if sym not in UNIT_TABLE:
        raise ValueError(f"Unknown unit symbol: {sym!r}")
      if sym in WATER_HEAD_UNITS:
        warnings.append(
            f"Unit {sym!r} assumes standard water density 1000 kg/m^3 at g=9.80665 m/s^2."
        )
      base_scale, base_dim = UNIT_TABLE[sym]
      power = sign * exp
      if power >= 0:
        scale *= base_scale ** power
      else:
        scale /= base_scale ** (-power)
      dim = _dim_add(dim, _dim_scale(base_dim, power))
  return scale, dim, warnings


def _to_kelvin(val: float, unit: str) -> float:
  if unit == "K":
    return val
  if unit in ("degC", "C"):
    return val + 273.15
  if unit in ("degF", "F"):
    return (val - 32.0) * 5.0 / 9.0 + 273.15
  if unit == "degR":
    return val * 5.0 / 9.0
  raise ValueError(f"Not an absolute temperature unit: {unit!r}")


def _from_kelvin(val_k: float, unit: str) -> float:
  if unit == "K":
    return val_k
  if unit in ("degC", "C"):
    return val_k - 273.15
  if unit in ("degF", "F"):
    return (val_k - 273.15) * 9.0 / 5.0 + 32.0
  if unit == "degR":
    return val_k * 9.0 / 5.0
  raise ValueError(f"Not an absolute temperature unit: {unit!r}")


def convert_value(value: float, from_unit: str, to_unit: str) -> tuple[float, Dim, list[str]]:
  val = finite_float(value, "value")
  fu = str(from_unit).strip()
  tu = str(to_unit).strip()
  if fu in ABSOLUTE_TEMPS and tu in ABSOLUTE_TEMPS:
    k_val = _to_kelvin(val, fu)
    return _from_kelvin(k_val, tu), DIM_TH, []
  if (fu in ("degC", "C", "degF", "F")) != (tu in ("degC", "C", "degF", "F")):
    raise ValueError(
        f"Cannot convert between absolute temperature {fu!r} and {tu!r}; "
        "use delta_degC / delta_degF for temperature intervals."
    )
  s_from, d_from, w1 = parse_unit(fu)
  s_to, d_to, w2 = parse_unit(tu)
  if d_from != d_to:
    raise ValueError(
        f"Incompatible dimensions: {fu!r} {d_from} vs {tu!r} {d_to}"
    )
  out = float(Fraction(str(val)) * s_from / s_to)
  return out, d_to, sorted(set(w1 + w2))


def to_si(value: float, unit: str) -> tuple[float, Dim, list[str]]:
  val = finite_float(value, "value")
  u = str(unit).strip()
  if u in ("degC", "C", "degF", "F"):
    return _to_kelvin(val, u), DIM_TH, []
  scale, dim, warnings = parse_unit(u)
  return float(Fraction(str(val)) * scale), dim, warnings


def _dim_dict(dim: Dim) -> dict[str, int]:
  return {"L": dim[0], "M": dim[1], "T": dim[2], "I": dim[3], "Theta": dim[4]}


def convert(payload: dict[str, Any]) -> dict[str, Any]:
  try:
    val = finite_float(payload["value"], "value")
    fu = str(payload["from_unit"])
    tu = str(payload["to_unit"])
    res, dim, warnings = convert_value(val, fu, tu)
    return make_result(
        tool="unit_engine",
        op="convert",
        status="pass",
        data={
            "input": {"value": val, "unit": fu},
            "result": {"value": res, "unit": tu},
            "dimension": _dim_dict(dim),
        },
        validity_warnings=warnings,
    )
  except Exception as exc:
    return make_result(
        tool="unit_engine",
        op="convert",
        status="fail",
        data={"error": str(exc)},
    )


def convert_batch(payload: dict[str, Any]) -> dict[str, Any]:
  items = payload.get("items") or []
  if not isinstance(items, list) or not items:
    return make_result(
        tool="unit_engine",
        op="convert_batch",
        status="fail",
        data={"error": "items must be a non-empty list"},
    )
  results = []
  any_fail = False
  warnings: list[str] = []
  for idx, item in enumerate(items):
    try:
      val = finite_float(item["value"], f"items[{idx}].value")
      fu = str(item["from_unit"])
      tu = str(item["to_unit"])
      out, dim, w = convert_value(val, fu, tu)
      warnings.extend(w)
      results.append({
          "id": item.get("id", str(idx)),
          "status": "pass",
          "result": {"value": out, "unit": tu},
          "dimension": _dim_dict(dim),
      })
    except Exception as exc:
      any_fail = True
      results.append({
          "id": item.get("id", str(idx)),
          "status": "fail",
          "error": str(exc),
      })
  return make_result(
      tool="unit_engine",
      op="convert_batch",
      status="fail" if any_fail else "pass",
      data={"items": results},
      validity_warnings=sorted(set(warnings)),
  )


def check_dim(payload: dict[str, Any]) -> dict[str, Any]:
  try:
    u1 = str(payload["unit_a"])
    u2 = str(payload["unit_b"])
    _, d1, w1 = parse_unit(u1)
    _, d2, w2 = parse_unit(u2)
    compatible = d1 == d2
    return make_result(
        tool="unit_engine",
        op="check_dim",
        status="pass" if compatible else "fail",
        data={
            "unit_a": u1,
            "unit_b": u2,
            "dimension_a": _dim_dict(d1),
            "dimension_b": _dim_dict(d2),
            "compatible": compatible,
        },
        validity_warnings=sorted(set(w1 + w2)),
    )
  except Exception as exc:
    return make_result(
        tool="unit_engine",
        op="check_dim",
        status="fail",
        data={"error": str(exc)},
    )


SCHEMAS: dict[str, dict[str, Any]] = {
    "convert": {
        "description": "Exact SI <-> US Customary unit conversion with dimensional checking.",
        "input": {"value": "float", "from_unit": "str (e.g. gpm, ksf, kcmil, degF, delta_degF)", "to_unit": "str"},
        "output": "status=pass|fail, result={value, unit}, dimension={L,M,T,I,Theta}",
    },
    "convert_batch": {
        "description": "Batch convert a list of {id, value, from_unit, to_unit} items in one call.",
        "input": {"items": [{"id": "str", "value": "float", "from_unit": "str", "to_unit": "str"}]},
        "output": "status=pass|fail, items=[...]",
    },
    "check_dim": {
        "description": "Check whether two compound unit strings share identical physical dimensions.",
        "input": {"unit_a": "str", "unit_b": "str"},
        "output": "status=pass|fail, compatible=bool",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  if op == "convert":
    return convert(payload)
  if op == "convert_batch":
    return convert_batch(payload)
  if op == "check_dim":
    return check_dim(payload)
  raise ValueError(f"Unknown unit_engine op: {op}")
