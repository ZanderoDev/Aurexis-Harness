"""Tool 8: Electrical power distribution, cable sizing, voltage drop, ampacity & PV screening."""

from __future__ import annotations

import math
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float
from .unit_engine import convert_value


def evaluate_circuits(payload: dict[str, Any]) -> dict[str, Any]:
  """Batch evaluates 1-phase or 3-phase circuits for current, AC voltage drop (approx & exact phasor),
  derated ampacity, and conduit fill. All code tables/factors/limits are caller-supplied from project docs.
  """
  circuits = list(payload.get("circuits") or [])
  if not circuits:
    raise ValueError("circuits must be a non-empty list")

  rows = []
  any_fail = False
  any_indet = False

  for idx, c in enumerate(circuits):
    cid = str(c.get("id", f"CKT_{idx + 1}"))
    phases = int(c.get("phases", 3))
    if phases not in (1, 3):
      raise ValueError(f"{cid}: phases must be 1 or 3")

    v_nom = positive_float(c["voltage_V"], f"{cid}.voltage_V")
    pf = finite_float(c.get("power_factor", 0.9), f"{cid}.power_factor")
    if not (0.0 < pf <= 1.0):
      raise ValueError(f"{cid}: power_factor must lie in (0, 1]")
    sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))

    if "current_A" in c and c["current_A"] is not None:
      current_a = nonnegative_float(c["current_A"], f"{cid}.current_A")
    elif "load_kVA" in c and c["load_kVA"] is not None:
      kva = nonnegative_float(c["load_kVA"], f"{cid}.load_kVA")
      current_a = (kva * 1000.0) / ((math.sqrt(3.0) if phases == 3 else 1.0) * v_nom)
    elif "load_kW" in c and c["load_kW"] is not None:
      kw = nonnegative_float(c["load_kW"], f"{cid}.load_kW")
      current_a = (kw * 1000.0) / ((math.sqrt(3.0) if phases == 3 else 1.0) * v_nom * pf)
    else:
      raise ValueError(f"{cid}: provide one of current_A, load_kVA, or load_kW")

    length_val = nonnegative_float(c["length"], f"{cid}.length")
    length_unit = str(c.get("length_unit", "ft"))
    # Impedance R, X given per impedance_length_base (e.g., 1000 ft or 1000 m)
    imp_base_len = positive_float(c.get("impedance_base_length", 1000.0), "impedance_base_length")
    imp_base_unit = str(c.get("impedance_base_unit", length_unit))
    length_in_imp_unit, _, _ = convert_value(length_val, length_unit, imp_base_unit)

    r_per_base = nonnegative_float(c["r_ohm_per_base"], f"{cid}.r_ohm_per_base")
    x_per_base = nonnegative_float(c.get("x_ohm_per_base", 0.0), f"{cid}.x_ohm_per_base")
    n_parallel = max(1, int(c.get("parallel_sets", 1)))

    # One-way resistance and reactance per parallel path
    r_eff = (r_per_base * (length_in_imp_unit / imp_base_len)) / n_parallel
    x_eff = (x_per_base * (length_in_imp_unit / imp_base_len)) / n_parallel

    mult = math.sqrt(3.0) if phases == 3 else 2.0
    vd_approx = mult * current_a * (r_eff * pf + x_eff * sin_phi)
    vd_approx_pct = 100.0 * vd_approx / v_nom

    # Exact phasor magnitude drop (receiving-end voltage Vr = V_nom / sqrt(3) for 3-phase or V_nom for 1-phase)
    v_recv = v_nom / math.sqrt(3.0) if phases == 3 else v_nom
    z_factor = 1.0 if phases == 3 else 2.0
    vr_real = v_recv + current_a * z_factor * (r_eff * pf + x_eff * sin_phi)
    vr_imag = current_a * z_factor * (x_eff * pf - r_eff * sin_phi)
    v_send = math.hypot(vr_real, vr_imag)
    vd_exact = (v_send - v_recv) * (math.sqrt(3.0) if phases == 3 else 1.0)
    vd_exact_pct = 100.0 * vd_exact / v_nom

    # Ampacity derating (caller supplies base ampacity & derating factors from project code tables)
    base_amp = c.get("base_ampacity_A")
    derate_factors = [positive_float(f, "derate_factor") for f in (c.get("derating_factors") or [])]
    derated_amp = None
    ampacity_pass = None
    if base_amp is not None:
      b_amp = positive_float(base_amp, f"{cid}.base_ampacity_A")
      derated_amp = b_amp * math.prod(derate_factors) * n_parallel
      design_current = current_a * positive_float(c.get("continuous_load_factor", 1.0), "continuous_load_factor")
      ampacity_pass = derated_amp >= design_current - 1e-9
    else:
      design_current = current_a

    # Voltage drop limit check
    vd_limit_pct = c.get("max_vd_pct")
    vd_pass = None
    if vd_limit_pct is not None:
      vd_pass = vd_approx_pct <= positive_float(vd_limit_pct, "max_vd_pct") + 1e-9

    # Conduit fill check (optional)
    fill_pct = None
    fill_pass = None
    if c.get("cable_total_area") is not None and c.get("conduit_area") is not None:
      fill_pct = 100.0 * nonnegative_float(c["cable_total_area"]) / positive_float(c["conduit_area"])
      if c.get("max_conduit_fill_pct") is not None:
        fill_pass = fill_pct <= positive_float(c["max_conduit_fill_pct"]) + 1e-9

    checks = [v for v in (ampacity_pass, vd_pass, fill_pass) if v is not None]
    if any(v is False for v in checks):
      st = "fail"
      any_fail = True
    elif not checks:
      st = "indeterminate"
      any_indet = True
    else:
      st = "pass"

    rows.append({
        "id": cid,
        "status": st,
        "phases": phases,
        "voltage_V": v_nom,
        "current_A": current_a,
        "design_current_A": design_current,
        "voltage_drop_approx_V": vd_approx,
        "voltage_drop_approx_pct": vd_approx_pct,
        "voltage_drop_exact_V": vd_exact,
        "voltage_drop_exact_pct": vd_exact_pct,
        "derated_ampacity_A": derated_amp,
        "ampacity_pass": ampacity_pass,
        "vd_pass": vd_pass,
        "conduit_fill_pct": fill_pct,
        "conduit_fill_pass": fill_pass,
    })

  overall = "fail" if any_fail else ("indeterminate" if any_indet else "pass")
  return make_result(
      tool="elec_kernel",
      op="evaluate_circuits",
      status=overall,
      data={"circuit_count": len(rows), "circuits": rows},
      assumptions=[
          "Short-line lumped R+jX AC model (shunt capacitance neglected; suitable for LV/MV site distribution).",
          "Base ampacity, duct-bank/ambient derating factors, continuous load factors, and %VD/conduit-fill limits are caller-supplied from project documents.",
      ],
  )


def feeder_screening(payload: dict[str, Any]) -> dict[str, Any]:
  """Generic PV/DER interconnection & feeder capacity ratio screening against project-supplied thresholds."""
  der_kw = nonnegative_float(payload["aggregate_der_kW"], "aggregate_der_kW")
  min_load_kw = positive_float(payload["min_daytime_load_kW"], "min_daytime_load_kW")
  feeder_rating_kva = positive_float(payload["feeder_thermal_rating_kVA"], "feeder_thermal_rating_kVA")
  existing_peak_kva = nonnegative_float(payload.get("existing_peak_kVA", 0.0), "existing_peak_kVA")
  ratio_limit = positive_float(payload["max_der_to_min_load_ratio"], "max_der_to_min_load_ratio")

  penetration_ratio = der_kw / min_load_kw
  thermal_headroom_kva = feeder_rating_kva - existing_peak_kva
  ratio_ok = penetration_ratio <= ratio_limit + 1e-9
  thermal_ok = der_kw <= feeder_rating_kva + 1e-9

  return make_result(
      tool="elec_kernel",
      op="feeder_screening",
      status="pass" if (ratio_ok and thermal_ok) else "fail",
      data={
          "der_to_min_load_ratio": penetration_ratio,
          "max_der_to_min_load_ratio": ratio_limit,
          "ratio_pass": ratio_ok,
          "thermal_headroom_kVA": thermal_headroom_kva,
          "thermal_pass": thermal_ok,
      },
      assumptions=[
          "Screening ratio threshold and feeder ratings are caller-supplied from utility/project documents.",
          "Does not replace full fault-current, protection coordination, or transient overvoltage study.",
      ],
  )



def locked_rotor_vd(payload: dict[str, Any]) -> dict[str, Any]:
  """Fire-pump / motor locked-rotor starting voltage drop (transformer + feeder impedance)."""
  v_ll = positive_float(payload["voltage_V"], "voltage_V")
  i_lr = positive_float(payload["locked_rotor_current_A"], "locked_rotor_current_A")
  pf_lr = finite_float(payload.get("starting_pf", 0.35), "starting_pf")
  if not (0.0 < pf_lr <= 1.0):
    raise ValueError("starting_pf must lie in (0, 1]")
  sin_lr = math.sqrt(max(0.0, 1.0 - pf_lr * pf_lr))
  r_tot = nonnegative_float(payload["total_r_ohm"], "total_r_ohm")
  x_tot = nonnegative_float(payload["total_x_ohm"], "total_x_ohm")
  max_vd_pct = payload.get("max_vd_pct")

  # Exact 3-phase voltage drop at locked-rotor current
  vd_v = math.sqrt(3.0) * i_lr * (r_tot * pf_lr + x_tot * sin_lr)
  vd_pct = 100.0 * vd_v / v_ll
  st = "pass" if (max_vd_pct is None or vd_pct <= positive_float(max_vd_pct) + 1e-9) else "fail"
  return make_result(
      tool="elec_kernel",
      op="locked_rotor_vd",
      status=st,
      data={"locked_rotor_vd_V": vd_v, "locked_rotor_vd_pct": vd_pct, "max_vd_pct": max_vd_pct},
      assumptions=["3-phase locked-rotor voltage drop; verify starting limit (e.g. fire pump) in project code docs."],
  )


def neher_mcgrath_ductbank(payload: dict[str, Any]) -> dict[str, Any]:
  """Kennelly / Neher-McGrath mutual heating temperature rise & derated ampacity in an underground duct bank.
  All thermal parameters (soil_rho_Km_W, conductor_R_ac_ohm_m, load_factor, max_temp_C, ambient_C, self_R_th)
  are supplied from project geotechnical/cable docs.
  """
  rho_soil = positive_float(payload["soil_rho_Km_W"], "soil_rho_Km_W")
  t_amb = finite_float(payload.get("ambient_temp_C", 20.0), "ambient_temp_C")
  t_max = finite_float(payload.get("max_conductor_temp_C", 90.0), "max_conductor_temp_C")
  lf = finite_float(payload.get("load_factor", 1.0), "load_factor")
  if not (0.0 < lf <= 1.0):
    raise ValueError("load_factor must lie in (0, 1]")
  # ducts: [{id, x_m, y_depth_m (>0 below grade), current_A, r_ac_ohm_m, n_conductors_per_duct, r_th_self_Km_W}]
  ducts = list(payload.get("ducts") or [])
  if not ducts:
    raise ValueError("ducts must be non-empty")

  # Compute W_j = n_cond * I^2 * R_ac (W/m heat loss per duct)
  losses = []
  for idx, d in enumerate(ducts):
    cur = nonnegative_float(d["current_A"], f"ducts[{idx}].current_A")
    rac = nonnegative_float(d["r_ac_ohm_m"], f"ducts[{idx}].r_ac_ohm_m")
    nc = max(1, int(d.get("n_conductors_per_duct", 3)))
    losses.append(nc * cur * cur * rac)

  rows = []
  any_fail = False
  for i, di in enumerate(ducts):
    xi, yi = finite_float(di["x_m"]), positive_float(di["y_depth_m"])
    r_self = positive_float(di["r_th_self_Km_W"], "r_th_self_Km_W")
    dt_self = losses[i] * r_self
    dt_mutual = 0.0
    for j, dj in enumerate(ducts):
      if i == j:
        continue
      xj, yj = finite_float(dj["x_m"]), positive_float(dj["y_depth_m"])
      d_ij = math.hypot(xi - xj, yi - yj)
      d_img = math.hypot(xi - xj, yi + yj)
      if d_ij <= 1e-9:
        raise ValueError(f"Duplicate duct coordinates for indices {i} and {j}")
      # Kennelly image superposition: delta_T_ij = (rho_soil / (2*pi)) * LF * W_j * ln(d'_ij / d_ij)
      dt_mutual += (rho_soil / (2.0 * math.pi)) * lf * losses[j] * math.log(d_img / d_ij)
    t_cond = t_amb + dt_self + dt_mutual
    ok = t_cond <= t_max + 1e-9
    if not ok:
      any_fail = True
    rows.append({
        "id": str(di.get("id", f"D{i + 1}")),
        "heat_loss_W_m": losses[i],
        "delta_T_self_C": dt_self,
        "delta_T_mutual_C": dt_mutual,
        "conductor_temp_C": t_cond,
        "temp_margin_C": t_max - t_cond,
        "pass": ok,
    })

  return make_result(
      tool="elec_kernel",
      op="neher_mcgrath_ductbank",
      status="fail" if any_fail else "pass",
      data={"max_conductor_temp_C": t_max, "ambient_temp_C": t_amb, "ducts": rows},
      assumptions=[
          "Kennelly / Neher-McGrath steady-state image superposition in uniform soil thermal resistivity.",
          "Self thermal resistance r_th_self_Km_W, R_ac, and soil_rho_Km_W are caller-supplied from project docs.",
      ],
  )

SCHEMAS: dict[str, dict[str, Any]] = {
    "evaluate_circuits": {
        "description": "Batch evaluate 1-phase/3-phase circuits: current, AC voltage drop (approx & exact phasor), derated ampacity, conduit fill.",
        "input": {
            "circuits": [{
                "id": "str", "phases": "1|3", "voltage_V": "float", "load_kVA|load_kW|current_A": "float",
                "power_factor": "float (0,1]", "length": "float", "length_unit": "ft|m",
                "r_ohm_per_base": "float", "x_ohm_per_base": "float", "impedance_base_length": "1000",
                "parallel_sets": "int", "base_ampacity_A": "optional float", "derating_factors": "optional list[float]",
                "continuous_load_factor": "optional float", "max_vd_pct": "optional float",
            }]
        },
        "output": "status=pass|fail|indeterminate, circuits=[...]",
    },
    "locked_rotor_vd": {
        "description": "Compute 3-phase motor / fire-pump locked-rotor starting voltage drop against project limit.",
        "input": {"voltage_V": "float", "locked_rotor_current_A": "float", "starting_pf": "float", "total_r_ohm": "float", "total_x_ohm": "float", "max_vd_pct": "optional float"},
        "output": "status=pass|fail, locked_rotor_vd_V, locked_rotor_vd_pct",
    },
    "neher_mcgrath_ductbank": {
        "description": "Underground duct-bank mutual heating (Kennelly/Neher-McGrath superposition) conductor temperature check.",
        "input": {"soil_rho_Km_W": "float", "ambient_temp_C": "float", "max_conductor_temp_C": "float", "load_factor": "float", "ducts": [{"id": "str", "x_m": "float", "y_depth_m": "float", "current_A": "float", "r_ac_ohm_m": "float", "r_th_self_Km_W": "float"}]},
        "output": "status=pass|fail, ducts=[{conductor_temp_C, temp_margin_C, pass}]",
    },
    "feeder_screening": {
        "description": "Screen DER/PV aggregate capacity against minimum load ratio and feeder thermal rating.",
        "input": {"aggregate_der_kW": "float", "min_daytime_load_kW": "float", "feeder_thermal_rating_kVA": "float", "max_der_to_min_load_ratio": "float"},
        "output": "status=pass|fail, der_to_min_load_ratio, thermal_headroom_kVA",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "evaluate_circuits":
      return evaluate_circuits(payload)
    if op == "feeder_screening":
      return feeder_screening(payload)
    if op == "locked_rotor_vd":
      return locked_rotor_vd(payload)
    if op == "neher_mcgrath_ductbank":
      return neher_mcgrath_ductbank(payload)
    raise ValueError(f"Unknown elec_kernel op: {op}")
  except Exception as exc:
    return make_result(tool="elec_kernel", op=op, status="fail", data={"error": str(exc)})
