"""Tool 10: Civil geotech (consolidation, shoring, compaction), open-channel/spillway, and 4D CPM."""

from __future__ import annotations

import math
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float


def consolidation_1d(payload: dict[str, Any]) -> dict[str, Any]:
  """1D Terzaghi primary consolidation settlement for layered clay (NC / OC / OC->NC)."""
  layers = list(payload.get("layers") or [])
  if not layers:
    raise ValueError("layers must be non-empty")
  max_settlement_mm = payload.get("max_settlement_mm")

  rows = []
  total_mm = 0.0
  for idx, lyr in enumerate(layers):
    lid = str(lyr.get("id", f"L{idx + 1}"))
    h0_m = positive_float(lyr["thickness_m"], f"{lid}.thickness_m")
    e0 = positive_float(lyr["e0"], f"{lid}.e0")
    cc = nonnegative_float(lyr["Cc"], f"{lid}.Cc")
    cr = nonnegative_float(lyr.get("Cr", 0.0), f"{lid}.Cr")
    sig0 = positive_float(lyr["sigma_v0_kPa"], f"{lid}.sigma_v0_kPa")
    dsig = nonnegative_float(lyr["delta_sigma_kPa"], f"{lid}.delta_sigma_kPa")
    sigp = positive_float(lyr.get("sigma_p_kPa", sig0), f"{lid}.sigma_p_kPa")
    sigf = sig0 + dsig

    if dsig == 0.0:
      sc_m = 0.0
      case = "zero_load"
    elif sigp <= sig0 + 1e-9:
      # Normally consolidated (NC)
      sc_m = (h0_m / (1.0 + e0)) * cc * math.log10(sigf / sig0)
      case = "normally_consolidated"
    elif sigf <= sigp:
      # Overconsolidated staying below preconsolidation pressure
      sc_m = (h0_m / (1.0 + e0)) * cr * math.log10(sigf / sig0)
      case = "overconsolidated_below_pc"
    else:
      # Overconsolidated crossing preconsolidation pressure
      sc_m = (h0_m / (1.0 + e0)) * (
          cr * math.log10(sigp / sig0) + cc * math.log10(sigf / sigp)
      )
      case = "overconsolidated_crossing_pc"

    sc_mm = sc_m * 1000.0
    total_mm += sc_mm
    rows.append({"id": lid, "case": case, "settlement_mm": sc_mm, "sigma_final_kPa": sigf})

  status = "pass"
  if max_settlement_mm is not None and total_mm > positive_float(max_settlement_mm) + 1e-9:
    status = "fail"

  return make_result(
      tool="civil_geotech_hydro",
      op="consolidation_1d",
      status=status,
      data={
          "total_settlement_mm": total_mm,
          "total_settlement_in": total_mm / 25.4,
          "max_settlement_mm": max_settlement_mm,
          "layers": rows,
      },
      assumptions=[
          "1D vertical Terzaghi primary consolidation only (excludes immediate elastic & secondary creep settlement).",
          "Allowable settlement limit is caller-supplied from project geotechnical report.",
      ],
  )


def rankine_shoring(payload: dict[str, Any]) -> dict[str, Any]:
  """Rankine active/passive lateral earth pressure and basic sliding/overturning equilibrium check."""
  phi_deg = finite_float(payload["phi_deg"], "phi_deg")
  if not (0.0 <= phi_deg < 60.0):
    raise ValueError("phi_deg must lie in [0, 60)")
  phi = math.radians(phi_deg)
  ka = math.tan(math.radians(45.0) - 0.5 * phi) ** 2
  kp = math.tan(math.radians(45.0) + 0.5 * phi) ** 2

  h_m = positive_float(payload["retained_height_m"], "retained_height_m")
  gamma = positive_float(payload["unit_weight_kN_m3"], "unit_weight_kN_m3")
  surcharge = nonnegative_float(payload.get("surcharge_kPa", 0.0), "surcharge_kPa")

  pa_soil = 0.5 * ka * gamma * h_m * h_m  # kN/m acting at H/3
  pa_sur = ka * surcharge * h_m  # kN/m acting at H/2
  pa_total = pa_soil + pa_sur
  overturning_m = pa_soil * (h_m / 3.0) + pa_sur * (h_m / 2.0)

  fs_slide = None
  fs_ot = None
  status = "pass"
  if payload.get("resisting_horizontal_kN_m") is not None:
    fs_slide = nonnegative_float(payload["resisting_horizontal_kN_m"]) / max(pa_total, 1e-12)
    req_s = payload.get("min_fs_sliding")
    if req_s is not None and fs_slide < positive_float(req_s):
      status = "fail"
  if payload.get("resisting_moment_kNm_m") is not None:
    fs_ot = nonnegative_float(payload["resisting_moment_kNm_m"]) / max(overturning_m, 1e-12)
    req_o = payload.get("min_fs_overturning")
    if req_o is not None and fs_ot < positive_float(req_o):
      status = "fail"

  return make_result(
      tool="civil_geotech_hydro",
      op="rankine_shoring",
      status=status,
      data={
          "Ka": ka,
          "Kp": kp,
          "active_thrust_soil_kN_m": pa_soil,
          "active_thrust_surcharge_kN_m": pa_sur,
          "total_active_thrust_kN_m": pa_total,
          "overturning_moment_kNm_m": overturning_m,
          "fs_sliding": fs_slide,
          "fs_overturning": fs_ot,
      },
      assumptions=[
          "Rankine theory: vertical smooth wall, horizontal cohesionless backfill, dry/drained above water table.",
          "Required safety factors are caller-supplied from project specifications.",
      ],
  )


def open_channel_spillway(payload: dict[str, Any]) -> dict[str, Any]:
  """Manning trapezoidal/rectangular channel flow and weir/spillway discharge + freeboard check."""
  mode = str(payload.get("mode", "spillway")).lower()
  unit_sys = str(payload.get("unit_system", "SI")).upper()
  if unit_sys not in ("SI", "US"):
    raise ValueError("unit_system must be SI or US")

  if mode == "manning":
    k = 1.0 if unit_sys == "SI" else 1.486
    n = positive_float(payload["manning_n"], "manning_n")
    s0 = positive_float(payload["slope"], "slope")
    b = nonnegative_float(payload["bottom_width"], "bottom_width")
    y = positive_float(payload["depth"], "depth")
    z = nonnegative_float(payload.get("side_slope_h_to_v", 0.0), "side_slope_h_to_v")
    area = (b + z * y) * y
    wetted_p = b + 2.0 * y * math.sqrt(1.0 + z * z)
    rh = area / wetted_p
    vel = (k / n) * (rh ** (2.0 / 3.0)) * math.sqrt(s0)
    q = vel * area
    q_req = payload.get("required_flow")
    st = "pass" if (q_req is None or q >= positive_float(q_req) - 1e-9) else "fail"
    return make_result(
        tool="civil_geotech_hydro",
        op="open_channel_spillway",
        status=st,
        data={
            "mode": "manning",
            "unit_system": unit_sys,
            "area": area,
            "wetted_perimeter": wetted_p,
            "hydraulic_radius": rh,
            "velocity": vel,
            "discharge": q,
            "discharge_unit": "m3/s" if unit_sys == "SI" else "cfs",
        },
        assumptions=["Steady uniform open-channel flow (Manning equation)."],
    )

  if mode == "spillway":
    c_weir = positive_float(payload["weir_C"], "weir_C")
    l_eff = positive_float(payload["crest_length"], "crest_length")
    head = nonnegative_float(payload["head"], "head")
    q = c_weir * l_eff * (head ** 1.5)
    freeboard = None
    fb_ok = True
    if payload.get("embankment_crest_elev") is not None and payload.get("water_surface_elev") is not None:
      freeboard = finite_float(payload["embankment_crest_elev"]) - finite_float(payload["water_surface_elev"])
      if payload.get("min_freeboard") is not None:
        fb_ok = freeboard >= nonnegative_float(payload["min_freeboard"]) - 1e-9
    q_ok = True
    if payload.get("required_discharge") is not None:
      q_ok = q >= positive_float(payload["required_discharge"]) - 1e-9
    return make_result(
        tool="civil_geotech_hydro",
        op="open_channel_spillway",
        status="pass" if (fb_ok and q_ok) else "fail",
        data={
            "mode": "spillway",
            "unit_system": unit_sys,
            "discharge": q,
            "discharge_unit": "m3/s" if unit_sys == "SI" else "cfs",
            "freeboard": freeboard,
            "freeboard_pass": fb_ok,
            "discharge_pass": q_ok,
        },
        assumptions=[
            "Free-flowing unsubmerged weir equation Q = C * L * H^(3/2); verify C and submergence in project docs."
        ],
    )

  raise ValueError(f"Unsupported mode: {mode!r}")


def cpm_schedule(payload: dict[str, Any]) -> dict[str, Any]:
  """Critical Path Method (CPM) forward/backward pass, float, and optional zone/load conflict check."""
  activities = list(payload.get("activities") or [])
  if not activities:
    raise ValueError("activities must be non-empty")

  nodes: dict[str, dict[str, Any]] = {}
  for act in activities:
    aid = str(act["id"])
    if aid in nodes:
      raise ValueError(f"Duplicate activity id: {aid}")
    nodes[aid] = {
        "id": aid,
        "duration": nonnegative_float(act["duration"], f"{aid}.duration"),
        "predecessors": [str(p) for p in (act.get("predecessors") or [])],
        "zone": act.get("zone"),
        "floor_load": nonnegative_float(act.get("floor_load", 0.0), f"{aid}.floor_load"),
    }

  # Topological sort (Kahn's algorithm)
  succs: dict[str, list[str]] = {aid: [] for aid in nodes}
  in_deg: dict[str, int] = {aid: 0 for aid in nodes}
  for aid, rec in nodes.items():
    for pred in rec["predecessors"]:
      if pred not in nodes:
        raise ValueError(f"Activity {aid} references unknown predecessor {pred}")
      succs[pred].append(aid)
      in_deg[aid] += 1

  queue = sorted(aid for aid, d in in_deg.items() if d == 0)
  topo: list[str] = []
  while queue:
    u = queue.pop(0)
    topo.append(u)
    for v in sorted(succs[u]):
      in_deg[v] -= 1
      if in_deg[v] == 0:
        queue.append(v)

  if len(topo) != len(nodes):
    return make_result(
        tool="civil_geotech_hydro",
        op="cpm_schedule",
        status="fail",
        data={"error": "Cyclic dependency detected in activity network"},
    )

  es: dict[str, float] = {}
  ef: dict[str, float] = {}
  for u in topo:
    es[u] = max((ef[p] for p in nodes[u]["predecessors"]), default=0.0)
    ef[u] = es[u] + nodes[u]["duration"]

  project_dur = max(ef.values(), default=0.0)
  ls: dict[str, float] = {}
  lf: dict[str, float] = {}
  for u in reversed(topo):
    lf[u] = min((ls[s] for s in succs[u]), default=project_dur)
    ls[u] = lf[u] - nodes[u]["duration"]

  sched = []
  critical = []
  for u in topo:
    tf = ls[u] - es[u]
    ff = min((es[s] for s in succs[u]), default=project_dur) - ef[u]
    is_crit = abs(tf) <= 1e-9
    if is_crit:
      critical.append(u)
    sched.append({
        "id": u,
        "duration": nodes[u]["duration"],
        "ES": es[u],
        "EF": ef[u],
        "LS": ls[u],
        "LF": lf[u],
        "total_float": tf,
        "free_float": ff,
        "critical": is_crit,
        "zone": nodes[u]["zone"],
        "floor_load": nodes[u]["floor_load"],
    })

  # Check simultaneous zone load limits if max_zone_load provided
  load_violations = []
  max_zone_load = payload.get("max_zone_load")
  if max_zone_load is not None:
    lim = positive_float(max_zone_load, "max_zone_load")
    time_pts = sorted({es[u] for u in topo} | {ef[u] for u in topo})
    for t0, t1 in zip(time_pts, time_pts[1:]):
      mid = 0.5 * (t0 + t1)
      zone_loads: dict[str, float] = {}
      for u in topo:
        if es[u] < mid < ef[u] and nodes[u]["zone"] is not None:
          z = str(nodes[u]["zone"])
          zone_loads[z] = zone_loads.get(z, 0.0) + nodes[u]["floor_load"]
      for z, ld in zone_loads.items():
        if ld > lim + 1e-9:
          load_violations.append({"interval": [t0, t1], "zone": z, "total_load": ld, "limit": lim})

  max_dur = payload.get("max_project_duration")
  dur_ok = max_dur is None or project_dur <= positive_float(max_dur) + 1e-9
  status = "pass" if (dur_ok and not load_violations) else "fail"
  return make_result(
      tool="civil_geotech_hydro",
      op="cpm_schedule",
      status=status,
      data={
          "project_duration": project_dur,
          "critical_path": critical,
          "schedule": sched,
          "zone_load_violations": load_violations,
      },
  )



def hgl_stormwater(payload: dict[str, Any]) -> dict[str, Any]:
  """Computes Hydraulic Grade Line (HGL) from downstream outfall upstream through storm-drain pipes."""
  unit_sys = str(payload.get("unit_system", "SI")).upper()
  k_man = 1.0 if unit_sys == "SI" else 1.486
  g_val = 9.80665 if unit_sys == "SI" else 32.174
  hgl = finite_float(payload["tailwater_elev"], "tailwater_elev")
  # reaches ordered downstream -> upstream: [{id, flow, diameter, length, manning_n, k_junction, rim_elev}]
  reaches = list(payload.get("reaches") or [])
  if not reaches:
    raise ValueError("reaches must be non-empty")

  rows = []
  any_fail = False
  for idx, r in enumerate(reaches):
    rid = str(r.get("id", f"R{idx + 1}"))
    q = positive_float(r["flow"], f"{rid}.flow")
    d = positive_float(r["diameter"], f"{rid}.diameter")
    l_len = nonnegative_float(r["length"], f"{rid}.length")
    n = positive_float(r["manning_n"], f"{rid}.manning_n")
    k_j = nonnegative_float(r.get("k_junction", 0.0), f"{rid}.k_junction")
    rim = r.get("rim_elev")

    area = 0.25 * math.pi * d * d
    rh = 0.25 * d
    vel = q / area
    sf = (vel * n / (k_man * (rh ** (2.0 / 3.0)))) ** 2
    hf = sf * l_len
    hj = k_j * (vel * vel) / (2.0 * g_val)
    hgl_up = hgl + hf + hj
    ok = rim is None or hgl_up <= finite_float(rim) - nonnegative_float(r.get("min_freeboard", 0.0)) + 1e-9
    if not ok:
      any_fail = True
    rows.append({
        "id": rid,
        "velocity": vel,
        "friction_loss": hf,
        "junction_loss": hj,
        "hgl_downstream": hgl,
        "hgl_upstream": hgl_up,
        "rim_elev": rim,
        "pass": ok,
    })
    hgl = hgl_up

  return make_result(
      tool="civil_geotech_hydro",
      op="hgl_stormwater",
      status="fail" if any_fail else "pass",
      data={"unit_system": unit_sys, "reaches": rows, "max_hgl": max(r["hgl_upstream"] for r in rows)},
      assumptions=["Full-pipe pressurized Manning friction slope + minor junction loss; marches downstream to upstream."],
  )


def polygon_setback_check(payload: dict[str, Any]) -> dict[str, Any]:
  """2D polygon area, point-in-polygon, and minimum edge-to-edge clearance (e.g. wetland buffer / site setback)."""
  def _seg_dist(a, b, c, d):
    def _pt_seg(p, u, v):
      dx, dy = v[0] - u[0], v[1] - u[1]
      l2 = dx * dx + dy * dy
      t = 0.0 if l2 <= 1e-18 else max(0.0, min(1.0, ((p[0] - u[0]) * dx + (p[1] - u[1]) * dy) / l2))
      return math.hypot(p[0] - (u[0] + t * dx), p[1] - (u[1] + t * dy))
    def _orient(p, q, r):
      return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    if (o1 * o2 < 0.0) and (o3 * o4 < 0.0):
      return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))

  def _pip(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
      x1, y1 = poly[i]
      x2, y2 = poly[(i + 1) % n]
      if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-18) + x1):
        inside = not inside
    return inside

  poly_a = [(finite_float(p[0]), finite_float(p[1])) for p in payload["polygon_a"]]
  poly_b = [(finite_float(p[0]), finite_float(p[1])) for p in payload["polygon_b"]]
  min_setback = nonnegative_float(payload.get("min_setback", 0.0), "min_setback")

  if len(poly_a) < 3 or len(poly_b) < 3:
    raise ValueError("Polygons must have at least 3 vertices")

  def _edges_cross_strict(a, b, c, d):
    def _or(p, q, r):
      return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (_or(a, b, c) * _or(a, b, d) < -1e-18) and (_or(c, d, a) * _or(c, d, b) < -1e-18)

  overlap = any(_pip(p, poly_b) for p in poly_a) or any(_pip(p, poly_a) for p in poly_b)
  if not overlap:
    # Check X-crossing polygons where no vertex lies inside the other polygon
    for i in range(len(poly_a)):
      a0, a1 = poly_a[i], poly_a[(i + 1) % len(poly_a)]
      for j in range(len(poly_b)):
        b0, b1 = poly_b[j], poly_b[(j + 1) % len(poly_b)]
        if _edges_cross_strict(a0, a1, b0, b1):
          overlap = True
          break
      if overlap:
        break
  min_d = 0.0 if overlap else float("inf")
  if not overlap:
    for i in range(len(poly_a)):
      a0, a1 = poly_a[i], poly_a[(i + 1) % len(poly_a)]
      for j in range(len(poly_b)):
        b0, b1 = poly_b[j], poly_b[(j + 1) % len(poly_b)]
        min_d = min(min_d, _seg_dist(a0, a1, b0, b1))

  area_a = 0.5 * abs(math.fsum(poly_a[i][0] * poly_a[(i + 1) % len(poly_a)][1] - poly_a[(i + 1) % len(poly_a)][0] * poly_a[i][1] for i in range(len(poly_a))))
  area_b = 0.5 * abs(math.fsum(poly_b[i][0] * poly_b[(i + 1) % len(poly_b)][1] - poly_b[(i + 1) % len(poly_b)][0] * poly_b[i][1] for i in range(len(poly_b))))
  ok = (not overlap) and (min_d >= min_setback - 1e-9)
  return make_result(
      tool="civil_geotech_hydro",
      op="polygon_setback_check",
      status="pass" if ok else "fail",
      data={"overlap": overlap, "min_distance": min_d, "min_setback": min_setback, "area_a": area_a, "area_b": area_b},
  )


def compaction_acceptance(payload: dict[str, Any]) -> dict[str, Any]:
  """Evaluates field fill compaction test logs against relative compaction & moisture window specs."""
  min_rc = positive_float(payload["min_relative_compaction_pct"], "min_relative_compaction_pct")
  opt_mc = finite_float(payload["optimum_moisture_pct"], "optimum_moisture_pct")
  mc_low = finite_float(payload.get("moisture_minus_tol_pct", 2.0), "moisture_minus_tol_pct")
  mc_high = finite_float(payload.get("moisture_plus_tol_pct", 2.0), "moisture_plus_tol_pct")
  tests = list(payload.get("tests") or [])
  if not tests:
    raise ValueError("tests must be non-empty")

  failed = []
  passed_cnt = 0
  for idx, t in enumerate(tests):
    tid = str(t.get("id", f"T{idx + 1}"))
    rc = finite_float(t["relative_compaction_pct"], f"{tid}.relative_compaction_pct")
    mc = finite_float(t["moisture_pct"], f"{tid}.moisture_pct")
    rc_ok = rc >= min_rc - 1e-9
    mc_ok = (opt_mc - mc_low - 1e-9) <= mc <= (opt_mc + mc_high + 1e-9)
    if rc_ok and mc_ok:
      passed_cnt += 1
    else:
      failed.append({"id": tid, "rc_pct": rc, "mc_pct": mc, "rc_ok": rc_ok, "mc_ok": mc_ok})

  pass_rate = 100.0 * passed_cnt / len(tests)
  min_pass_rate = finite_float(payload.get("min_pass_rate_pct", 100.0), "min_pass_rate_pct")
  return make_result(
      tool="civil_geotech_hydro",
      op="compaction_acceptance",
      status="pass" if pass_rate >= min_pass_rate - 1e-9 else "fail",
      data={"total_tests": len(tests), "passed_tests": passed_cnt, "pass_rate_pct": pass_rate, "failed_tests": failed},
  )

SCHEMAS: dict[str, dict[str, Any]] = {
    "consolidation_1d": {
        "description": "1D Terzaghi primary consolidation settlement for layered NC/OC clay.",
        "input": {"layers": [{"id": "str", "thickness_m": "float", "e0": "float", "Cc": "float", "Cr": "float", "sigma_v0_kPa": "float", "sigma_p_kPa": "float", "delta_sigma_kPa": "float"}], "max_settlement_mm": "optional float"},
        "output": "status=pass|fail, total_settlement_mm, layers=[...]",
    },
    "rankine_shoring": {
        "description": "Rankine active/passive earth pressure and basic sliding/overturning FS check.",
        "input": {"phi_deg": "float", "retained_height_m": "float", "unit_weight_kN_m3": "float", "surcharge_kPa": "optional float", "resisting_horizontal_kN_m": "optional float", "resisting_moment_kNm_m": "optional float", "min_fs_sliding": "optional float", "min_fs_overturning": "optional float"},
        "output": "status=pass|fail, Ka, Kp, total_active_thrust_kN_m, overturning_moment_kNm_m, fs_sliding, fs_overturning",
    },
    "open_channel_spillway": {
        "description": "Manning open-channel discharge or weir/spillway Q = C*L*H^(3/2) with freeboard check.",
        "input": {
            "mode": "manning|spillway",
            "unit_system": "SI|US (default SI)",
            "manning_n": "float (required for mode=manning)",
            "slope": "float (required for mode=manning)",
            "bottom_width": "float (required for mode=manning)",
            "depth": "float (required for mode=manning)",
            "side_slope_h_to_v": "optional float (default 0.0 for mode=manning)",
            "required_flow": "optional float (for mode=manning)",
            "weir_C": "float (required for mode=spillway)",
            "crest_length": "float (required for mode=spillway)",
            "head": "float (required for mode=spillway)",
            "embankment_crest_elev": "optional float (for mode=spillway freeboard)",
            "water_surface_elev": "optional float (for mode=spillway freeboard)",
            "min_freeboard": "optional float (for mode=spillway)",
            "required_discharge": "optional float (for mode=spillway)",
        },
        "output": "status=pass|fail, discharge, freeboard",
    },
    "hgl_stormwater": {
        "description": "Hydraulic Grade Line (HGL) marching downstream-to-upstream for storm-drain pipes with rim freeboard check.",
        "input": {"unit_system": "SI|US", "tailwater_elev": "float", "reaches": [{"id": "str", "flow": "float", "diameter": "float", "length": "float", "manning_n": "float", "k_junction": "float", "rim_elev": "optional float"}]},
        "output": "status=pass|fail, reaches, max_hgl",
    },
    "polygon_setback_check": {
        "description": "2D polygon area, overlap, and minimum edge-to-edge setback/wetland-buffer distance check.",
        "input": {"polygon_a": "[[x,y],...]", "polygon_b": "[[x,y],...]", "min_setback": "float"},
        "output": "status=pass|fail, overlap, min_distance, area_a, area_b",
    },
    "compaction_acceptance": {
        "description": "Check field fill compaction test logs against relative compaction and moisture tolerance window.",
        "input": {"min_relative_compaction_pct": "float", "optimum_moisture_pct": "float", "tests": [{"id": "str", "relative_compaction_pct": "float", "moisture_pct": "float"}]},
        "output": "status=pass|fail, pass_rate_pct, failed_tests",
    },
    "cpm_schedule": {
        "description": "Critical Path Method (CPM) forward/backward pass, float, and optional 4D zone floor-load conflict check.",
        "input": {"activities": [{"id": "str", "duration": "float", "predecessors": "list[str]", "zone": "optional str", "floor_load": "optional float"}], "max_zone_load": "optional float"},
        "output": "status=pass|fail, project_duration, critical_path, schedule, zone_load_violations",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "consolidation_1d":
      return consolidation_1d(payload)
    if op == "rankine_shoring":
      return rankine_shoring(payload)
    if op == "open_channel_spillway":
      return open_channel_spillway(payload)
    if op == "cpm_schedule":
      return cpm_schedule(payload)
    if op == "hgl_stormwater":
      return hgl_stormwater(payload)
    if op == "polygon_setback_check":
      return polygon_setback_check(payload)
    if op == "compaction_acceptance":
      return compaction_acceptance(payload)
    raise ValueError(f"Unknown civil_geotech_hydro op: {op}")
  except Exception as exc:
    return make_result(tool="civil_geotech_hydro", op=op, status="fail", data={"error": str(exc)})
