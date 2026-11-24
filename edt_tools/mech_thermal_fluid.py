"""Tool 9: Mechanical piping hydraulics, flushing, thermal balance & CFD/LES validation."""

from __future__ import annotations

import math
import statistics
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float
from .math_core import brent_root
from .unit_engine import convert_value

G_SI = 9.80665


def colebrook_friction(re_num: float, rel_roughness: float) -> tuple[float, str]:
  """Computes Darcy friction factor: laminar exact, Colebrook-White via Brent for turbulent."""
  if re_num < 2300.0:
    return 64.0 / re_num, "laminar"
  if re_num <= 4000.0:
    # Transition regime: evaluate turbulent value as upper conservative estimate, flag regime
    def eq(f: float) -> float:
      return 1.0 / math.sqrt(f) + 2.0 * math.log10(rel_roughness / 3.7 + 2.51 / (re_num * math.sqrt(f)))
    f_turb, _, _ = brent_root(eq, 1e-4, 0.2, tol=1e-12)
    return f_turb, "transitional"

  def eq_turb(f: float) -> float:
    return 1.0 / math.sqrt(f) + 2.0 * math.log10(rel_roughness / 3.7 + 2.51 / (re_num * math.sqrt(f)))

  f_val, _, _ = brent_root(eq_turb, 1e-4, 0.2, tol=1e-12)
  return f_val, "turbulent"


def pipe_hydraulics(payload: dict[str, Any]) -> dict[str, Any]:
  """Evaluates Darcy-Weisbach head loss, velocity, Reynolds, flushing check, and pump power."""
  rho = positive_float(payload.get("density_kg_m3", 998.2), "density_kg_m3")
  mu = positive_float(payload.get("viscosity_Pa_s", 1.002e-3), "viscosity_Pa_s")
  eta_pump = positive_float(payload.get("pump_efficiency", 0.75), "pump_efficiency")
  segments = list(payload.get("segments") or [])
  if not segments:
    raise ValueError("segments must be a non-empty list")

  total_head_m = 0.0
  total_vol_m3 = 0.0
  rows = []
  warnings = []
  any_fail = False
  any_indet = False

  for idx, seg in enumerate(segments):
    sid = str(seg.get("id", f"SEG_{idx + 1}"))
    q_m3_s, _, _ = convert_value(seg["flow"], str(seg.get("flow_unit", "m3/s")), "m3/s")
    d_m, _, _ = convert_value(seg["diameter"], str(seg.get("diameter_unit", "m")), "m")
    l_m, _, _ = convert_value(seg["length"], str(seg.get("length_unit", "m")), "m")
    eps_m, _, _ = convert_value(seg.get("roughness", 0.000045), str(seg.get("roughness_unit", "m")), "m")
    k_minor = nonnegative_float(seg.get("sum_k_minor", 0.0), f"{sid}.sum_k_minor")

    area = 0.25 * math.pi * d_m * d_m
    vel = q_m3_s / area
    vol = area * l_m
    total_vol_m3 += vol

    if vel <= 0.0:
      re_num, f_val, regime, hf_m = 0.0, 0.0, "stagnant", 0.0
    else:
      re_num = rho * vel * d_m / mu
      f_val, regime = colebrook_friction(re_num, eps_m / d_m)
      hf_m = (f_val * (l_m / d_m) + k_minor) * (vel * vel) / (2.0 * G_SI)
      if regime == "transitional":
        any_indet = True
        warnings.append(f"{sid}: Reynolds={re_num:.1f} in transitional regime (2300..4000); friction factor uncertain.")

    total_head_m += hf_m
    vel_pass = True
    if seg.get("min_velocity_m_s") is not None:
      if vel < positive_float(seg["min_velocity_m_s"]) - 1e-9:
        vel_pass = False
    if seg.get("max_velocity_m_s") is not None:
      if vel > positive_float(seg["max_velocity_m_s"]) + 1e-9:
        vel_pass = False
    if not vel_pass:
      any_fail = True

    rows.append({
        "id": sid,
        "velocity_m_s": vel,
        "reynolds": re_num,
        "regime": regime,
        "friction_factor": f_val,
        "head_loss_m": hf_m,
        "pressure_drop_kPa": rho * G_SI * hf_m / 1000.0,
        "pipe_volume_m3": vol,
        "velocity_pass": vel_pass,
    })

  # Total hydraulic power using first/system flow if provided
  sys_q_m3_s = None
  pump_kw = None
  if payload.get("system_flow") is not None:
    sys_q_m3_s, _, _ = convert_value(payload["system_flow"], str(payload.get("system_flow_unit", "m3/s")), "m3/s")
    static_head_m = finite_float(payload.get("static_head_m", 0.0), "static_head_m")
    tdh_m = total_head_m + static_head_m
    pump_kw = (rho * G_SI * sys_q_m3_s * tdh_m) / (eta_pump * 1000.0)
  else:
    tdh_m = total_head_m

  status = "fail" if any_fail else ("indeterminate" if any_indet else "pass")
  return make_result(
      tool="mech_thermal_fluid",
      op="pipe_hydraulics",
      status=status,
      data={
          "segments": rows,
          "total_friction_head_m": total_head_m,
          "total_dynamic_head_m": tdh_m,
          "total_pipe_volume_m3": total_vol_m3,
          "pump_shaft_power_kW": pump_kw,
      },
      assumptions=[
          f"Incompressible Newtonian full-pipe flow, rho={rho} kg/m^3, mu={mu} Pa*s, g={G_SI} m/s^2.",
          "Velocity limits (e.g. flushing minimum velocity) are caller-supplied from project specifications.",
      ],
      validity_warnings=warnings,
  )


def cfd_validation_metrics(payload: dict[str, Any]) -> dict[str, Any]:
  """Compares simulated vs experimental series (bias, RMSE, max relative error, optional MSER-5 burn-in)."""
  sim = [finite_float(v, "sim") for v in payload["simulated"]]
  exp = [finite_float(v, "exp") for v in payload["experimental"]]
  if len(sim) != len(exp) or not sim:
    raise ValueError("simulated and experimental must be non-empty lists of equal length")

  diffs = [s - e for s, e in zip(sim, exp)]
  abs_diffs = [abs(d) for d in diffs]
  rmse = math.sqrt(math.fsum(d * d for d in diffs) / len(diffs))
  mae = statistics.fmean(abs_diffs)
  mean_exp = statistics.fmean(exp)
  mean_sim = statistics.fmean(sim)
  rel_bias = (mean_sim - mean_exp) / abs(mean_exp) if abs(mean_exp) > 1e-12 else None
  rel_errs = [abs(s - e) / abs(e) for s, e in zip(sim, exp) if abs(e) > 1e-12]
  max_rel_err = max(rel_errs) if rel_errs else None

  tol_rel = payload.get("max_relative_error_tol")
  status = "pass"
  if tol_rel is not None:
    if max_rel_err is None:
      status = "indeterminate"
    elif max_rel_err > positive_float(tol_rel, "max_relative_error_tol"):
      status = "fail"

  return make_result(
      tool="mech_thermal_fluid",
      op="cfd_validation_metrics",
      status=status,
      data={
          "n": len(sim),
          "mean_simulated": mean_sim,
          "mean_experimental": mean_exp,
          "mean_bias": mean_sim - mean_exp,
          "relative_bias": rel_bias,
          "mae": mae,
          "rmse": rmse,
          "max_abs_error": max(abs_diffs),
          "max_relative_error": max_rel_err,
      },
  )


def heat_balance(payload: dict[str, Any]) -> dict[str, Any]:
  """Computes sensible heat duty Q = m_dot * cp * delta_T and optional counterflow LMTD."""
  cp = positive_float(payload.get("cp_kJ_kgK", 4.184), "cp_kJ_kgK")
  m_dot = positive_float(payload["mass_flow_kg_s"], "mass_flow_kg_s")
  dt_k = finite_float(payload["delta_T_K"], "delta_T_K")
  q_kw = m_dot * cp * dt_k
  lmtd = None
  if payload.get("dt1_K") is not None and payload.get("dt2_K") is not None:
    dt1 = positive_float(payload["dt1_K"], "dt1_K")
    dt2 = positive_float(payload["dt2_K"], "dt2_K")
    lmtd = dt1 if abs(dt1 - dt2) <= 1e-12 else (dt1 - dt2) / math.log(dt1 / dt2)
  return make_result(
      tool="mech_thermal_fluid",
      op="heat_balance",
      status="pass",
      data={"heat_duty_kW": q_kw, "heat_duty_RT": q_kw / 3.516852842, "lmtd_K": lmtd},
      assumptions=[f"Sensible heat transfer without phase change, cp={cp} kJ/(kg*K)."],
  )



def pump_operating_point(payload: dict[str, Any]) -> dict[str, Any]:
  """Finds intersection (Q*, H*) of tabulated pump curve H_pump(Q) and system curve H_sys = H_static + K*Q^2."""
  from .math_core import interp1d

  q_pts = [finite_float(v, "pump_Q") for v in payload["pump_Q"]]
  h_pts = [finite_float(v, "pump_H") for v in payload["pump_H"]]
  h_static = finite_float(payload.get("static_head", 0.0), "static_head")
  k_sys = nonnegative_float(payload["system_K"], "system_K")

  def diff(q: float) -> float:
    return interp1d(q_pts, h_pts, q, method="pchip") - (h_static + k_sys * q * q)

  q_lo, q_hi = min(q_pts), max(q_pts)
  if diff(q_lo) * diff(q_hi) > 0.0:
    return make_result(
        tool="mech_thermal_fluid",
        op="pump_operating_point",
        status="fail",
        data={"error": "No operating point intersection within tabulated pump curve range", "diff_at_min_Q": diff(q_lo), "diff_at_max_Q": diff(q_hi)},
    )
  q_star, _, _ = brent_root(diff, q_lo, q_hi, tol=1e-10)
  h_star = h_static + k_sys * q_star * q_star

  npsh_ok = True
  npsha = payload.get("NPSHa")
  npshr = payload.get("NPSHr")
  if npsha is not None and npshr is not None:
    npsh_ok = finite_float(npsha) >= finite_float(npshr) + nonnegative_float(payload.get("npsh_margin", 0.0))

  min_q = payload.get("required_min_Q")
  q_ok = min_q is None or q_star >= positive_float(min_q) - 1e-9

  return make_result(
      tool="mech_thermal_fluid",
      op="pump_operating_point",
      status="pass" if (npsh_ok and q_ok) else "fail",
      data={"operating_Q": q_star, "operating_H": h_star, "npsh_pass": npsh_ok, "flow_pass": q_ok},
      assumptions=["Consistent units across pump_Q, pump_H, static_head, and system_K."],
  )


def tank_shell_thickness(payload: dict[str, Any]) -> dict[str, Any]:
  """Thin-wall cylindrical pressure vessel or hydrostatic storage tank shell thickness check."""
  mode = str(payload.get("mode", "pressure_vessel")).lower()
  r_m = positive_float(payload["inner_radius_m"], "inner_radius_m")
  s_mpa = positive_float(payload["allowable_stress_MPa"], "allowable_stress_MPa")
  e_eff = positive_float(payload.get("joint_efficiency", 1.0), "joint_efficiency")
  ca_mm = nonnegative_float(payload.get("corrosion_allowance_mm", 0.0), "corrosion_allowance_mm")
  actual_t_mm = payload.get("actual_thickness_mm")

  if mode == "pressure_vessel":
    p_mpa = positive_float(payload["design_pressure_MPa"], "design_pressure_MPa")
    denom = s_mpa * e_eff - 0.6 * p_mpa
    if denom <= 0.0:
      raise ValueError("Design pressure exceeds thin-wall formula validity (S*E - 0.6*P <= 0)")
    t_req_mm = (p_mpa * (r_m * 1000.0) / denom) + ca_mm
  elif mode == "hydrostatic":
    rho = positive_float(payload.get("liquid_density_kg_m3", 1000.0), "liquid_density_kg_m3")
    h_m = positive_float(payload["liquid_height_m"], "liquid_height_m")
    p_mpa = (rho * G_SI * h_m) / 1e6
    t_req_mm = (p_mpa * (r_m * 1000.0) / (s_mpa * e_eff)) + ca_mm
  else:
    raise ValueError(f"Unsupported mode: {mode!r}")

  warnings = []
  if (t_req_mm / 1000.0) > 0.1 * r_m:
    warnings.append("t/R > 0.1: thick-wall (Lame) formulation may be required; verify code applicability.")

  st = "pass"
  if actual_t_mm is not None and positive_float(actual_t_mm) < t_req_mm - 1e-9:
    st = "fail"
  elif warnings:
    st = "indeterminate"

  return make_result(
      tool="mech_thermal_fluid",
      op="tank_shell_thickness",
      status=st,
      data={"mode": mode, "design_pressure_MPa": p_mpa, "required_thickness_mm": t_req_mm, "actual_thickness_mm": actual_t_mm},
      assumptions=["Allowable stress S, joint efficiency E, and corrosion allowance CA are caller-supplied from project code docs."],
      validity_warnings=warnings,
  )


def psychrometrics_hvac(payload: dict[str, Any]) -> dict[str, Any]:
  """Moist air properties (Magnus-Tetens saturation pressure, humidity ratio W, enthalpy h_kJ_kg) at given P_kPa."""
  t_db_c = finite_float(payload["dry_bulb_C"], "dry_bulb_C")
  rh_pct = finite_float(payload["rh_pct"], "rh_pct")
  if not (0.0 <= rh_pct <= 100.0):
    raise ValueError("rh_pct must lie in [0, 100]")
  p_atm_kpa = positive_float(payload.get("pressure_kPa", 101.325), "pressure_kPa")

  # Saturation vapor pressure (Tetens/Magnus formula, valid 0..50 C within ~0.1%)
  p_ws_kpa = 0.61078 * math.exp((17.27 * t_db_c) / (t_db_c + 237.3))
  p_w_kpa = (rh_pct / 100.0) * p_ws_kpa
  if p_w_kpa >= p_atm_kpa:
    raise ValueError("Vapor pressure exceeds atmospheric pressure")
  w_ratio = 0.621945 * p_w_kpa / (p_atm_kpa - p_w_kpa)
  h_kj_kg = 1.006 * t_db_c + w_ratio * (2501.0 + 1.86 * t_db_c)

  warnings = []
  if t_db_c < 0.0:
    warnings.append(f"dry_bulb_C={t_db_c} C is below 0 C; Magnus liquid-water formula deviates from ice saturation curve.")
  elif t_db_c > 50.0:
    warnings.append(f"dry_bulb_C={t_db_c} C exceeds 50 C standard HVAC Magnus-Tetens validity range.")
  return make_result(
      tool="mech_thermal_fluid",
      op="psychrometrics_hvac",
      status="pass",
      data={
          "dry_bulb_C": t_db_c,
          "rh_pct": rh_pct,
          "saturation_pressure_kPa": p_ws_kpa,
          "vapor_pressure_kPa": p_w_kpa,
          "humidity_ratio_kg_kg": w_ratio,
          "enthalpy_kJ_kg_da": h_kj_kg,
      },
      assumptions=["Ideal-gas moist air with Magnus-Tetens saturation curve (accurate for standard HVAC 0..50 C)."],
      validity_warnings=warnings,
  )

SCHEMAS: dict[str, dict[str, Any]] = {
    "pipe_hydraulics": {
        "description": "Darcy-Weisbach & Colebrook-White pipe head loss, velocity, Reynolds, flushing check, pipe volume, and pump shaft power.",
        "input": {
            "segments": [{"id": "str", "flow": "float", "flow_unit": "gpm|m3/s|lps", "diameter": "float", "diameter_unit": "in|mm|m", "length": "float", "length_unit": "ft|m", "roughness": "optional float", "sum_k_minor": "optional float", "min_velocity_m_s": "optional float"}],
            "density_kg_m3": "optional float", "viscosity_Pa_s": "optional float", "system_flow": "optional float", "system_flow_unit": "optional str", "static_head_m": "optional float", "pump_efficiency": "optional float",
        },
        "output": "status=pass|fail|indeterminate, segments=[...], total_friction_head_m, total_pipe_volume_m3, pump_shaft_power_kW",
    },
    "cfd_validation_metrics": {
        "description": "Compare simulated vs experimental series (bias, MAE, RMSE, max relative error).",
        "input": {"simulated": "list[float]", "experimental": "list[float]", "max_relative_error_tol": "optional float"},
        "output": "status=pass|fail|indeterminate, rmse, mae, relative_bias, max_relative_error",
    },
    "pump_operating_point": {
        "description": "Intersect tabulated pump curve H_pump(Q) with system curve H_static + K*Q^2 and check NPSH.",
        "input": {"pump_Q": "list[float]", "pump_H": "list[float]", "static_head": "float", "system_K": "float", "NPSHa": "optional float", "NPSHr": "optional float"},
        "output": "status=pass|fail, operating_Q, operating_H, npsh_pass",
    },
    "tank_shell_thickness": {
        "description": "Thin-wall pressure vessel or hydrostatic storage tank shell thickness check (t/R validity checked).",
        "input": {
            "mode": "pressure_vessel|hydrostatic",
            "inner_radius_m": "float",
            "allowable_stress_MPa": "float",
            "design_pressure_MPa": "float (required when mode=pressure_vessel)",
            "liquid_height_m": "float (required when mode=hydrostatic)",
            "liquid_density_kg_m3": "optional float (default 1000.0 for hydrostatic)",
            "joint_efficiency": "optional float (default 1.0)",
            "corrosion_allowance_mm": "optional float (default 0.0)",
            "actual_thickness_mm": "optional float for pass/fail check",
        },
        "output": "status=pass|fail|indeterminate, required_thickness_mm",
    },
    "psychrometrics_hvac": {
        "description": "Compute moist-air saturation pressure, humidity ratio W, and specific enthalpy h (kJ/kg dry air).",
        "input": {"dry_bulb_C": "float", "rh_pct": "float [0,100]", "pressure_kPa": "optional float"},
        "output": "status=pass, humidity_ratio_kg_kg, enthalpy_kJ_kg_da",
    },
    "heat_balance": {
        "description": "Sensible heat duty Q = m_dot * cp * dT (kW and RT) and optional LMTD.",
        "input": {"mass_flow_kg_s": "float", "delta_T_K": "float", "cp_kJ_kgK": "optional float", "dt1_K": "optional float", "dt2_K": "optional float"},
        "output": "status=pass, heat_duty_kW, heat_duty_RT, lmtd_K",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "pipe_hydraulics":
      return pipe_hydraulics(payload)
    if op == "cfd_validation_metrics":
      return cfd_validation_metrics(payload)
    if op == "heat_balance":
      return heat_balance(payload)
    if op == "pump_operating_point":
      return pump_operating_point(payload)
    if op == "tank_shell_thickness":
      return tank_shell_thickness(payload)
    if op == "psychrometrics_hvac":
      return psychrometrics_hvac(payload)
    raise ValueError(f"Unknown mech_thermal_fluid op: {op}")
  except Exception as exc:
    return make_result(tool="mech_thermal_fluid", op=op, status="fail", data={"error": str(exc)})
