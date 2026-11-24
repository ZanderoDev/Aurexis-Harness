"""Tool 11: Structural load combinations, flexible/rigid diaphragm shear & 1D continuous beam FEM."""

from __future__ import annotations

import math
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float
from .math_core import solve_linear_system


def load_combinations(payload: dict[str, Any]) -> dict[str, Any]:
  """Evaluates caller-supplied load combinations (factors from project docs) and checks D/C ratios."""
  cases = {str(k): finite_float(v, f"load_cases.{k}") for k, v in (payload.get("load_cases") or {}).items()}
  combos = list(payload.get("combinations") or [])
  if not combos:
    raise ValueError("combinations must be non-empty")

  results = []
  for idx, cmb in enumerate(combos):
    cid = str(cmb.get("id", f"LC_{idx + 1}"))
    factors = cmb.get("factors") or {}
    val = math.fsum(finite_float(fac, f"{cid}.{k}") * cases.get(str(k), 0.0) for k, fac in factors.items())
    results.append({"id": cid, "value": val})

  max_pos = max(results, key=lambda r: r["value"])
  max_neg = min(results, key=lambda r: r["value"])
  gov_abs = max(results, key=lambda r: abs(r["value"]))

  dc_ratio = None
  status = "pass"
  if payload.get("capacity") is not None:
    cap = positive_float(payload["capacity"], "capacity")
    dc_ratio = abs(gov_abs["value"]) / cap
    if dc_ratio > 1.0 + 1e-9:
      status = "fail"

  return make_result(
      tool="struct_kernel",
      op="load_combinations",
      status=status,
      data={
          "unit": str(payload.get("unit", "unspecified")),
          "combinations": results,
          "governing_positive": max_pos,
          "governing_negative": max_neg,
          "governing_abs": gov_abs,
          "dc_ratio": dc_ratio,
      },
      assumptions=["Load factors and factored capacity are caller-supplied from project design criteria."],
  )


def diaphragm_analysis(payload: dict[str, Any]) -> dict[str, Any]:
  """Flexible or rigid diaphragm shear & shear-wall reaction distribution (with direct & accidental torsion)."""
  model = str(payload.get("model", "rigid")).lower()
  unit_force = str(payload.get("force_unit", "kips"))
  unit_len = str(payload.get("length_unit", "ft"))

  if model == "flexible":
    w_line = finite_float(payload["uniform_lateral_load"], "uniform_lateral_load")
    span = positive_float(payload["diaphragm_span"], "diaphragm_span")
    depth = positive_float(payload["diaphragm_depth"], "diaphragm_depth")
    v_end = 0.5 * w_line * span
    m_max = w_line * span * span / 8.0
    unit_shear = abs(v_end) / depth
    chord_force = abs(m_max) / depth

    cap_shear = payload.get("unit_shear_capacity")
    cap_chord = payload.get("chord_capacity")
    dc_shear = unit_shear / positive_float(cap_shear) if cap_shear is not None else None
    dc_chord = chord_force / positive_float(cap_chord) if cap_chord is not None else None
    ok = (dc_shear is None or dc_shear <= 1.0 + 1e-9) and (dc_chord is None or dc_chord <= 1.0 + 1e-9)

    return make_result(
        tool="struct_kernel",
        op="diaphragm_analysis",
        status="pass" if ok else "fail",
        data={
            "model": "flexible",
            "end_reaction": {"value": v_end, "unit": unit_force},
            "max_moment": {"value": m_max, "unit": f"{unit_force}*{unit_len}"},
            "unit_shear": {"value": unit_shear, "unit": f"{unit_force}/{unit_len}"},
            "chord_force": {"value": chord_force, "unit": unit_force},
            "dc_unit_shear": dc_shear,
            "dc_chord": dc_chord,
        },
        assumptions=["Simply-supported flexible diaphragm between end shear walls."],
    )

  if model == "rigid":
    vx = finite_float(payload.get("Vx", 0.0), "Vx")
    vy = finite_float(payload.get("Vy", 0.0), "Vy")
    cm_x = finite_float(payload["cm_x"], "cm_x")
    cm_y = finite_float(payload["cm_y"], "cm_y")
    acc_t = finite_float(payload.get("accidental_torsion", 0.0), "accidental_torsion")
    walls = list(payload.get("walls") or [])
    if not walls:
      raise ValueError("walls must be non-empty for rigid diaphragm analysis")

    sum_kx = math.fsum(nonnegative_float(w.get("kx", 0.0)) for w in walls)
    sum_ky = math.fsum(nonnegative_float(w.get("ky", 0.0)) for w in walls)
    if sum_kx <= 0.0 and abs(vx) > 0.0:
      raise ValueError("Zero total X stiffness under nonzero Vx")
    if sum_ky <= 0.0 and abs(vy) > 0.0:
      raise ValueError("Zero total Y stiffness under nonzero Vy")

    cr_x = math.fsum(nonnegative_float(w.get("ky", 0.0)) * finite_float(w["x"]) for w in walls) / sum_ky if sum_ky > 0 else cm_x
    cr_y = math.fsum(nonnegative_float(w.get("kx", 0.0)) * finite_float(w["y"]) for w in walls) / sum_kx if sum_kx > 0 else cm_y

    j_tors = math.fsum(
        nonnegative_float(w.get("ky", 0.0)) * ((finite_float(w["x"]) - cr_x) ** 2)
        + nonnegative_float(w.get("kx", 0.0)) * ((finite_float(w["y"]) - cr_y) ** 2)
        for w in walls
    )
    if j_tors <= 1e-12:
      raise ValueError("Degenerate torsional stiffness J <= 0")

    # Direct torsion about CR: M_t = Vy*(cm_x - cr_x) - Vx*(cm_y - cr_y)
    mt_direct = vy * (cm_x - cr_x) - vx * (cm_y - cr_y)
    mt_cases = [mt_direct + acc_t, mt_direct - acc_t] if abs(acc_t) > 0 else [mt_direct]

    wall_rows = []
    any_fail = False
    for idx, w in enumerate(walls):
      wid = str(w.get("id", f"W{idx + 1}"))
      kx = nonnegative_float(w.get("kx", 0.0))
      ky = nonnegative_float(w.get("ky", 0.0))
      dx = finite_float(w["x"]) - cr_x
      dy = finite_float(w["y"]) - cr_y
      fx_direct = (vx * kx / sum_kx) if sum_kx > 0 else 0.0
      fy_direct = (vy * ky / sum_ky) if sum_ky > 0 else 0.0

      fx_vals = [fx_direct - (mt * kx * dy / j_tors) for mt in mt_cases]
      fy_vals = [fy_direct + (mt * ky * dx / j_tors) for mt in mt_cases]
      fx_gov = max(fx_vals, key=abs)
      fy_gov = max(fy_vals, key=abs)
      f_res = math.hypot(fx_gov, fy_gov)

      cap = w.get("capacity")
      dc = f_res / positive_float(cap) if cap is not None else None
      if dc is not None and dc > 1.0 + 1e-9:
        any_fail = True

      wall_rows.append({
          "id": wid,
          "fx_direct": fx_direct,
          "fy_direct": fy_direct,
          "fx_governing": fx_gov,
          "fy_governing": fy_gov,
          "resultant_force": f_res,
          "dc_ratio": dc,
      })

    # Verify equilibrium for mt_cases[0]
    eq_fx = math.fsum((vx * nonnegative_float(w.get("kx", 0.0)) / sum_kx if sum_kx > 0 else 0.0) - (mt_cases[0] * nonnegative_float(w.get("kx", 0.0)) * (finite_float(w["y"]) - cr_y) / j_tors) for w in walls)
    eq_fy = math.fsum((vy * nonnegative_float(w.get("ky", 0.0)) / sum_ky if sum_ky > 0 else 0.0) + (mt_cases[0] * nonnegative_float(w.get("ky", 0.0)) * (finite_float(w["x"]) - cr_x) / j_tors) for w in walls)

    return make_result(
        tool="struct_kernel",
        op="diaphragm_analysis",
        status="fail" if any_fail else "pass",
        data={
            "model": "rigid",
            "force_unit": unit_force,
            "length_unit": unit_len,
            "center_of_rigidity": [cr_x, cr_y],
            "torsional_stiffness_J": j_tors,
            "direct_torsion": mt_direct,
            "equilibrium_check_sum_Fx_Fy": [eq_fx, eq_fy],
            "walls": wall_rows,
        },
        assumptions=[
            "Infinitely rigid in-plane diaphragm; linear elastic wall stiffnesses.",
            "Accidental torsion magnitude is caller-supplied from project code provisions.",
        ],
    )

  raise ValueError(f"Unsupported diaphragm model: {model!r}")


def continuous_beam_1d(payload: dict[str, Any]) -> dict[str, Any]:
  """1D Euler-Bernoulli multi-span continuous beam/deck FEM under uniform span loads.

  Returns nodal reactions, max positive/negative moments, max shear, and max midspan deflection.
  """
  spans = list(payload.get("spans") or [])
  if not spans:
    raise ValueError("spans must be non-empty")
  n_spans = len(spans)
  n_nodes = n_spans + 1
  ndof = 2 * n_nodes  # [v0, th0, v1, th1, ...]

  K = [[0.0] * ndof for _ in range(ndof)]
  F = [0.0] * ndof
  span_data = []

  for i, sp in enumerate(spans):
    L = positive_float(sp["length"], f"span[{i}].length")
    EI = positive_float(sp["EI"], f"span[{i}].EI")
    w = finite_float(sp["uniform_load"], f"span[{i}].uniform_load")  # downward positive
    span_data.append((L, EI, w))

    c = EI / (L ** 3)
    ke = [
        [12 * c, 6 * L * c, -12 * c, 6 * L * c],
        [6 * L * c, 4 * L * L * c, -6 * L * c, 2 * L * L * c],
        [-12 * c, -6 * L * c, 12 * c, -6 * L * c],
        [6 * L * c, 2 * L * L * c, -6 * L * c, 4 * L * L * c],
    ]
    # Consistent nodal load vector for uniform downward load w (positive downward v)
    fe = [w * L / 2.0, w * L * L / 12.0, w * L / 2.0, -w * L * L / 12.0]
    dofs = [2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 3]
    for a in range(4):
      F[dofs[a]] += fe[a]
      for b in range(4):
        K[dofs[a]][dofs[b]] += ke[a][b]

  # Supports: default pinned at all nodes (v_i = 0); optional fixed_nodes list
  fixed_nodes = set(int(n) for n in (payload.get("fixed_nodes") or []))
  free_dofs = []
  for node in range(n_nodes):
    # vertical displacement v_node restrained at every support node
    if node not in fixed_nodes:
      free_dofs.append(2 * node + 1)

  u = [0.0] * ndof
  if free_dofs:
    k_red = [[K[r][c] for c in free_dofs] for r in free_dofs]
    f_red = [F[r] for r in free_dofs]
    u_red, _, _ = solve_linear_system(k_red, f_red)
    for idx, dof in enumerate(free_dofs):
      u[dof] = u_red[idx]

  # Post-process element end forces & internal max M, V, deflection (sampled at 21 pts/span)
  span_results = []
  global_max_m = 0.0
  global_max_v = 0.0
  global_max_defl = 0.0
  reactions = [0.0] * n_nodes

  for i, (L, EI, w) in enumerate(span_data):
    dofs = [2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 3]
    ue = [u[d] for d in dofs]
    c = EI / (L ** 3)
    ke = [
        [12 * c, 6 * L * c, -12 * c, 6 * L * c],
        [6 * L * c, 4 * L * L * c, -6 * L * c, 2 * L * L * c],
        [-12 * c, -6 * L * c, 12 * c, -6 * L * c],
        [6 * L * c, 2 * L * L * c, -6 * L * c, 4 * L * L * c],
    ]
    fe = [w * L / 2.0, w * L * L / 12.0, w * L / 2.0, -w * L * L / 12.0]
    f_end = [math.fsum(ke[a][b] * ue[b] for b in range(4)) - fe[a] for a in range(4)]
    v_left = -f_end[0]  # upward reaction contribution -> internal shear at x=0+
    m_left = f_end[1]   # internal bending moment at x=0+ (sagging positive -> check sign)
    # Wait: f_end[0] is downward nodal force applied BY support ON beam = -R_up -> R_up = -f_end[0]
    # For downward load w>0 on simple span: fe[0]=wL/2, ue=0? Wait: th0 = +wL^3/(24EI), th1 = -wL^3/(24EI)
    # ke*ue at row 0: 6Lc*th0 + 6Lc*th1 = 0 -> f_end[0] = -wL/2 -> R_up = +wL/2!
    # At row 1: 4L^2c*th0 + 2L^2c*th1 = 2L^2c*th0 = +wL^2/12 -> f_end[1] = 0!
    # For fixed-fixed beam: ue=0 -> f_end[1] = -wL^2/12 (hogging moment at left support = -wL^2/12).
    # Internal moment M(x) = f_end[1] + (-f_end[0])*x - 0.5*w*x^2
    reactions[i] += -f_end[0]
    reactions[i + 1] += -f_end[2]

    max_pos_m = float("-inf")
    max_neg_m = float("inf")
    max_v = 0.0
    max_defl = 0.0
    sample_xis = [k / 20.0 for k in range(21)]
    if abs(w) > 1e-15:
      x_zero_shear = (-f_end[0]) / w
      if 0.0 < x_zero_shear < L:
        sample_xis.append(x_zero_shear / L)
    for xi in sample_xis:
      x = xi * L
      vx = (-f_end[0]) - w * x
      mx = f_end[1] + (-f_end[0]) * x - 0.5 * w * x * x
      # Exact deflection using Hermite shape functions + fixed-end particular solution w*x^2*(L-x)^2 / (24*EI)
      n1 = 1.0 - 3.0 * xi * xi + 2.0 * xi ** 3
      n2 = L * (xi - 2.0 * xi * xi + xi ** 3)
      n3 = 3.0 * xi * xi - 2.0 * xi ** 3
      n4 = L * (-xi * xi + xi ** 3)
      defl = n1 * ue[0] + n2 * ue[1] + n3 * ue[2] + n4 * ue[3] + (w * x * x * ((L - x) ** 2)) / (24.0 * EI)
      max_pos_m = max(max_pos_m, mx)
      max_neg_m = min(max_neg_m, mx)
      max_v = max(max_v, abs(vx))
      max_defl = max(max_defl, abs(defl))

    global_max_m = max(global_max_m, abs(max_pos_m), abs(max_neg_m))
    global_max_v = max(global_max_v, max_v)
    global_max_defl = max(global_max_defl, max_defl)
    span_results.append({
        "span_index": i,
        "length": L,
        "max_pos_moment": max_pos_m,
        "max_neg_moment": max_neg_m,
        "max_abs_shear": max_v,
        "max_abs_deflection": max_defl,
    })

  checks = []
  if payload.get("moment_capacity") is not None:
    checks.append(global_max_m <= positive_float(payload["moment_capacity"]) + 1e-9)
  if payload.get("shear_capacity") is not None:
    checks.append(global_max_v <= positive_float(payload["shear_capacity"]) + 1e-9)
  if payload.get("deflection_limit") is not None:
    checks.append(global_max_defl <= positive_float(payload["deflection_limit"]) + 1e-9)

  status = "fail" if any(c is False for c in checks) else "pass"
  return make_result(
      tool="struct_kernel",
      op="continuous_beam_1d",
      status=status,
      data={
          "nodal_reactions_upward": reactions,
          "spans": span_results,
          "global_max_abs_moment": global_max_m,
          "global_max_abs_shear": global_max_v,
          "global_max_abs_deflection": global_max_defl,
      },
      assumptions=[
          "1D Euler-Bernoulli linear elastic beam/deck (shear deformation neglected; valid for slender spans L/h >= 10).",
          "Consistent units required across length, EI, and uniform_load (e.g., ft, kip*ft^2, kip/ft or m, N*m^2, N/m).",
      ],
  )



def member_buckling_interaction(payload: dict[str, Any]) -> dict[str, Any]:
  """Euler elastic critical buckling load, slenderness KL/r, and axial-moment interaction D/C check."""
  e_mod = positive_float(payload["E"], "E")
  ix = positive_float(payload["I"], "I")
  area = positive_float(payload["A"], "A")
  kl = positive_float(payload["KL"], "KL")
  r_gyr = math.sqrt(ix / area)
  slenderness = kl / r_gyr
  p_euler = (math.pi ** 2) * e_mod * ix / (kl ** 2)

  p_dem = nonnegative_float(payload.get("P_demand", 0.0), "P_demand")
  p_cap = positive_float(payload["P_capacity"], "P_capacity")
  m_dem = nonnegative_float(payload.get("M_demand", 0.0), "M_demand")
  m_cap = positive_float(payload.get("M_capacity", 1.0), "M_capacity")
  # Standard bilinear interaction (threshold & factor caller-overridable from project code)
  pr = p_dem / p_cap
  mr = m_dem / m_cap
  if pr >= 0.2:
    interaction = pr + (8.0 / 9.0) * mr
  else:
    interaction = 0.5 * pr + mr

  max_kl_r = payload.get("max_slenderness")
  slend_ok = max_kl_r is None or slenderness <= positive_float(max_kl_r) + 1e-9
  ok = (interaction <= 1.0 + 1e-9) and slend_ok

  return make_result(
      tool="struct_kernel",
      op="member_buckling_interaction",
      status="pass" if ok else "fail",
      data={
          "radius_of_gyration": r_gyr,
          "slenderness_KL_r": slenderness,
          "euler_critical_load": p_euler,
          "axial_ratio": pr,
          "moment_ratio": mr,
          "interaction_ratio": interaction,
          "slenderness_pass": slend_ok,
      },
      assumptions=[
          "Consistent units across E, I, A, KL; factored capacities P_capacity & M_capacity supplied from project design code.",
          "Uses standard bilinear axial-flexure interaction (verify code equation in project docs).",
      ],
  )


def snow_drift_check(payload: dict[str, Any]) -> dict[str, Any]:
  """Computes balanced flat-roof snow load and triangular leeward/windward snow-drift peak surcharge."""
  p_g = nonnegative_float(payload["ground_snow_psf"], "ground_snow_psf")
  ce = positive_float(payload.get("Ce", 1.0), "Ce")
  ct = positive_float(payload.get("Ct", 1.0), "Ct")
  is_fac = positive_float(payload.get("Is", 1.0), "Is")
  pf_factor = positive_float(payload.get("flat_roof_factor", 0.7), "flat_roof_factor")
  pf = pf_factor * ce * ct * is_fac * p_g

  # Snow density gamma_s (pcf) caller-supplied or standard empirical formula min(0.13*pg + 14, 30)
  gamma_s = positive_float(payload.get("snow_density_pcf", min(0.13 * p_g + 14.0, 30.0)), "snow_density_pcf")
  hb = pf / gamma_s
  h_step = nonnegative_float(payload.get("roof_step_height_ft", 0.0), "roof_step_height_ft")
  hc = max(0.0, h_step - hb)
  hd_raw = nonnegative_float(payload.get("unclipped_drift_height_ft", 0.0), "unclipped_drift_height_ft")
  hd = min(hd_raw, hc)
  pd = hd * gamma_s
  p_total_peak = pf + pd
  drift_width = 4.0 * hd if hd_raw <= hc else (4.0 * hd_raw * hd_raw / max(hc, 1e-9))
  drift_width = min(drift_width, 8.0 * hc) if hc > 0 else 0.0

  cap_psf = payload.get("roof_snow_capacity_psf")
  ok = cap_psf is None or p_total_peak <= positive_float(cap_psf) + 1e-9
  return make_result(
      tool="struct_kernel",
      op="snow_drift_check",
      status="pass" if ok else "fail",
      data={
          "flat_roof_snow_psf": pf,
          "snow_density_pcf": gamma_s,
          "balanced_depth_hb_ft": hb,
          "clear_height_hc_ft": hc,
          "drift_height_hd_ft": hd,
          "drift_surcharge_pd_psf": pd,
          "peak_total_snow_psf": p_total_peak,
          "drift_width_ft": drift_width,
      },
      assumptions=["Ground snow pg, Ce, Ct, Is, and unclipped_drift_height_ft must be verified against project design criteria."],
  )

SCHEMAS: dict[str, dict[str, Any]] = {
    "load_combinations": {
        "description": "Evaluate caller-supplied load combinations and check governing D/C ratio.",
        "input": {"load_cases": {"D": "float", "L": "float", "...": "float"}, "combinations": [{"id": "str", "factors": {"D": 1.2, "L": 1.6}}], "capacity": "optional float"},
        "output": "status=pass|fail, governing_abs, dc_ratio",
    },
    "diaphragm_analysis": {
        "description": "Flexible or rigid diaphragm shear, chord force, center of rigidity, torsion, and shear-wall reactions.",
        "input": {
            "model": "flexible|rigid (default rigid)",
            "force_unit": "optional str (default kips)",
            "length_unit": "optional str (default ft)",
            "uniform_lateral_load": "float (required for model=flexible)",
            "diaphragm_span": "float (required for model=flexible)",
            "diaphragm_depth": "float (required for model=flexible)",
            "unit_shear_capacity": "optional float (for model=flexible)",
            "chord_capacity": "optional float (for model=flexible)",
            "Vx": "optional float (default 0.0 for model=rigid)",
            "Vy": "optional float (default 0.0 for model=rigid)",
            "cm_x": "float (required for model=rigid)",
            "cm_y": "float (required for model=rigid)",
            "accidental_torsion": "optional float (default 0.0 for model=rigid)",
            "walls": "list[{id, x, y, kx, ky, capacity?}] (required for model=rigid)",
        },
        "output": "status=pass|fail, walls / unit_shear / chord_force / equilibrium_check",
    },
    "member_buckling_interaction": {
        "description": "Euler buckling load, slenderness KL/r, and bilinear axial-moment interaction D/C check.",
        "input": {"E": "float", "I": "float", "A": "float", "KL": "float", "P_demand": "float", "P_capacity": "float", "M_demand": "float", "M_capacity": "float"},
        "output": "status=pass|fail, slenderness_KL_r, euler_critical_load, interaction_ratio",
    },
    "snow_drift_check": {
        "description": "Flat-roof snow load + triangular snow-drift surcharge height, peak psf, and width.",
        "input": {"ground_snow_psf": "float", "roof_step_height_ft": "float", "unclipped_drift_height_ft": "float", "Ce": "float", "Ct": "float", "Is": "float"},
        "output": "status=pass|fail, flat_roof_snow_psf, drift_surcharge_pd_psf, peak_total_snow_psf, drift_width_ft",
    },
    "continuous_beam_1d": {
        "description": "1D Euler-Bernoulli multi-span continuous beam/roof-deck FEM for moments, shears, reactions, and deflections.",
        "input": {"spans": [{"length": "float", "EI": "float", "uniform_load": "float"}], "fixed_nodes": "optional list[int]", "moment_capacity": "optional float", "shear_capacity": "optional float", "deflection_limit": "optional float"},
        "output": "status=pass|fail, nodal_reactions_upward, spans, global_max_abs_moment, global_max_abs_deflection",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "load_combinations":
      return load_combinations(payload)
    if op == "diaphragm_analysis":
      return diaphragm_analysis(payload)
    if op == "continuous_beam_1d":
      return continuous_beam_1d(payload)
    if op == "member_buckling_interaction":
      return member_buckling_interaction(payload)
    if op == "snow_drift_check":
      return snow_drift_check(payload)
    raise ValueError(f"Unknown struct_kernel op: {op}")
  except Exception as exc:
    return make_result(tool="struct_kernel", op=op, status="fail", data={"error": str(exc)})
