"""Comprehensive unit, textbook hand-calc, property & CLI zipimport tests for edt_tools."""

from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import serve
from edt_tools import (
    civil_geotech_hydro,
    cli,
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


class EdtToolsTests(unittest.TestCase):
  def test_env_probe_idempotent(self):
    r1 = env_probe.probe()
    r2 = env_probe.probe()
    self.assertEqual(r1["status"], "pass")
    self.assertEqual(r1, r2)
    self.assertIn("backend_routing", r1["data"])

  def test_unit_engine_hand_calc_and_roundtrip(self):
    # 100 gpm -> 0.00630902 m^3/s
    r = unit_engine.convert({"value": 100.0, "from_unit": "gpm", "to_unit": "m3/s"})
    self.assertEqual(r["status"], "pass")
    self.assertAlmostEqual(r["data"]["result"]["value"], 0.00630901964, places=7)

    # 1 ksf -> 47.880259 kPa
    r2 = unit_engine.convert({"value": 1.0, "from_unit": "ksf", "to_unit": "kPa"})
    self.assertAlmostEqual(r2["data"]["result"]["value"], 47.88025898, places=5)

    # Temperature absolute vs delta
    r3 = unit_engine.convert({"value": 68.0, "from_unit": "degF", "to_unit": "degC"})
    self.assertAlmostEqual(r3["data"]["result"]["value"], 20.0, places=9)
    r4 = unit_engine.convert({"value": 18.0, "from_unit": "delta_degF", "to_unit": "delta_degC"})
    self.assertAlmostEqual(r4["data"]["result"]["value"], 10.0, places=9)

    # Incompatible dimensions fail
    bad = unit_engine.convert({"value": 1.0, "from_unit": "ft", "to_unit": "kPa"})
    self.assertEqual(bad["status"], "fail")

    # Property: round-trip
    for val, u1, u2 in [(12.5, "kips/ft", "kN/m"), (250.0, "kcmil", "mm2"), (50.0, "RT", "kW")]:
      a = unit_engine.convert({"value": val, "from_unit": u1, "to_unit": u2})["data"]["result"]["value"]
      b = unit_engine.convert({"value": a, "from_unit": u2, "to_unit": u1})["data"]["result"]["value"]
      self.assertAlmostEqual(b, val, places=9)

  def test_math_core_linear_interp_student_t_lp(self):
    # Linear 3x3
    lin = math_core.dispatch("solve_linear", {"A": [[2, 1, -1], [-3, -1, 2], [-2, 1, 2]], "b": [8, -11, -3]})
    self.assertEqual(lin["status"], "pass")
    for got, exp in zip(lin["data"]["x"], [2.0, 3.0, -1.0]):
      self.assertAlmostEqual(got, exp, places=9)

    # Student-t textbook value: t_{0.975, df=8} = 2.306004135
    st = math_core.dispatch("student_t", {"df": 8, "p": 0.975})
    self.assertAlmostEqual(st["data"]["t_critical"], 2.306004135, places=6)

    # PCHIP preserves monotonicity & rejects extrapolation by default
    pchip = math_core.dispatch("interp1d", {"xs": [0, 1, 2, 3], "ys": [0, 1, 1, 2], "x_query": 1.5, "method": "pchip"})
    self.assertEqual(pchip["status"], "pass")
    self.assertAlmostEqual(pchip["data"]["y"], 1.0, places=9)
    extrap = math_core.dispatch("interp1d", {"xs": [0, 1], "ys": [0, 1], "x_query": 2.0})
    self.assertEqual(extrap["status"], "fail")

    # Simplex LP: min -3x - 2y s.t. x+y<=4, x<=2, y<=3 -> x=2, y=2, obj=-10
    lp = math_core.dispatch("lp_simplex", {"c": [-3, -2], "A_ub": [[1, 1], [1, 0], [0, 1]], "b_ub": [4, 2, 3]})
    self.assertEqual(lp["status"], "pass")
    self.assertAlmostEqual(lp["data"]["objective"], -10.0, places=7)

  def test_constraint_gate_g_logic_and_integrity(self):
    with tempfile.TemporaryDirectory() as d:
      f = Path(d) / "deliverable.txt"
      f.write_text("ok", encoding="utf-8")
      # Passing gate with unit conversion (2.5 ft <= 1.0 m)
      res = constraint_gate.verify_gate({
          "constraints": [
              {"id": "c1", "hard": True, "actual": {"value": 2.5, "unit": "ft"}, "limit": {"value": 1.0, "unit": "m"}, "op": "<=", "source": "spec p.4"},
          ],
          "deliverables": [str(f)],
          "cross_checks": [{"id": "x1", "value_a": 100.0, "value_b": 100.001, "rel_tol": 1e-4}],
      })
      self.assertEqual(res["status"], "pass")
      self.assertEqual(res["data"]["G"], 1)

      # Missing hard constraint -> indeterminate, G=0
      res_ind = constraint_gate.verify_gate({
          "constraints": [{"id": "c1", "hard": True, "actual": None, "limit": {"value": 1.0, "unit": "m"}, "op": "<="}],
      })
      self.assertEqual(res_ind["status"], "indeterminate")
      self.assertEqual(res_ind["data"]["G"], 0)

  def test_geom_bim_3d_router_self_checks_clash_free(self):
    res = geom_bim_kernel.route_3d({
        "bounds_lo_m": [0, 0, 0],
        "bounds_hi_m": [6, 6, 4],
        "grid_step_m": 0.5,
        "obstacles": [
            {"id": "col1", "kind": "obb", "unit": "m", "center": [3.0, 3.0, 2.0], "half_lengths": [0.5, 1.5, 2.0]},
        ],
        "routes": [
            {"id": "pipeA", "start_m": [0.5, 3.0, 2.0], "goal_m": [5.5, 3.0, 2.0], "radius_m": 0.1, "clearance_m": 0.1},
        ],
    })
    self.assertEqual(res["status"], "pass")
    self.assertEqual(len(res["data"]["clash_witnesses_nonpass"]), 0)
    self.assertGreater(res["data"]["routes"][0]["total_length_m"], 5.0)

  def test_sheet_audit_v2_lcc_and_bom(self):
    lcc = sheet_audit_v2.lcc_analysis({
        "discount_rate": 0.05,
        "study_period_years": 10,
        "alternatives": [
            {"id": "A", "capex": 100000, "annual_streams": [{"name": "energy", "annual_cost_year1": 20000, "escalation_rate": 0.0}]},
            {"id": "B", "capex": 130000, "annual_streams": [{"name": "energy", "annual_cost_year1": 12000, "escalation_rate": 0.0}]},
        ],
    })
    self.assertEqual(lcc["status"], "pass")
    self.assertEqual(lcc["data"]["lowest_npv_alternative"], "B")
    # Hand calc for B: 130000 + 12000 * (1 - 1.05^-10)/0.05 = 130000 + 92660.819 = 222660.819
    b_row = lcc["data"]["alternatives_ranked"][0]
    self.assertAlmostEqual(b_row["npv_total_cost"], 222660.81915, places=2)

    bom = sheet_audit_v2.reconcile_bom({
        "items": [{"id": "P1", "qty": 4, "unit_price": 250.0, "extended_price": 1000.0}],
        "declared_total": 1000.0,
    })
    self.assertEqual(bom["status"], "pass")

  def test_elec_kernel_voltage_drop_and_parallel_property(self):
    base = {
        "id": "F1", "phases": 3, "voltage_V": 480.0, "load_kVA": 100.0, "power_factor": 0.9,
        "length": 100.0, "length_unit": "ft", "r_ohm_per_base": 0.12, "x_ohm_per_base": 0.05,
        "impedance_base_length": 1000.0, "parallel_sets": 1, "base_ampacity_A": 200.0,
        "derating_factors": [0.88], "continuous_load_factor": 1.25, "max_vd_pct": 3.0,
    }
    r1 = elec_kernel.evaluate_circuits({"circuits": [base]})
    r2 = elec_kernel.evaluate_circuits({"circuits": [{**base, "parallel_sets": 2}]})
    self.assertEqual(r1["status"], "pass")
    c1, c2 = r1["data"]["circuits"][0], r2["data"]["circuits"][0]
    # Doubling parallel sets halves voltage drop exactly
    self.assertAlmostEqual(c2["voltage_drop_approx_V"], 0.5 * c1["voltage_drop_approx_V"], places=9)
    # 100 kVA / (sqrt(3)*480) = 120.2813 A
    self.assertAlmostEqual(c1["current_A"], 120.281306, places=4)

  def test_mech_pipe_hydraulics_laminar_and_turbulent(self):
    # Laminar check: f = 64/Re
    f_lam, reg = mech_thermal_fluid.colebrook_friction(1000.0, 0.001)
    self.assertEqual(reg, "laminar")
    self.assertAlmostEqual(f_lam, 0.064, places=9)

    # Turbulent pipe check
    res = mech_thermal_fluid.pipe_hydraulics({
        "segments": [{"id": "S1", "flow": 100.0, "flow_unit": "gpm", "diameter": 4.0, "diameter_unit": "in", "length": 100.0, "length_unit": "ft", "min_velocity_m_s": 0.5}],
        "system_flow": 100.0, "system_flow_unit": "gpm",
    })
    self.assertEqual(res["status"], "pass")
    self.assertGreater(res["data"]["total_friction_head_m"], 0.0)
    self.assertGreater(res["data"]["pump_shaft_power_kW"], 0.0)

  def test_civil_consolidation_spillway_cpm(self):
    # NC clay hand calc: H0=4m, e0=1.0, Cc=0.3, sig0=100, dsig=100 -> 4/2 * 0.3 * log10(2) = 0.180618 m = 180.618 mm
    c = civil_geotech_hydro.consolidation_1d({
        "layers": [{"id": "L1", "thickness_m": 4.0, "e0": 1.0, "Cc": 0.3, "sigma_v0_kPa": 100.0, "delta_sigma_kPa": 100.0}],
    })
    self.assertAlmostEqual(c["data"]["total_settlement_mm"], 180.617997, places=3)

    # Spillway Q = C * L * H^1.5 = 3.0 * 10 * 4^1.5 = 240 cfs
    sp = civil_geotech_hydro.open_channel_spillway({
        "mode": "spillway", "unit_system": "US", "weir_C": 3.0, "crest_length": 10.0, "head": 4.0,
        "embankment_crest_elev": 106.0, "water_surface_elev": 104.0, "min_freeboard": 1.5,
    })
    self.assertEqual(sp["status"], "pass")
    self.assertAlmostEqual(sp["data"]["discharge"], 240.0, places=9)

    # CPM: A(3)->B(4)->D(2) (dur=9), A(3)->C(1)->D(2) (float=3)
    cpm = civil_geotech_hydro.cpm_schedule({
        "activities": [
            {"id": "A", "duration": 3, "predecessors": []},
            {"id": "B", "duration": 4, "predecessors": ["A"]},
            {"id": "C", "duration": 1, "predecessors": ["A"]},
            {"id": "D", "duration": 2, "predecessors": ["B", "C"]},
        ]
    })
    self.assertEqual(cpm["status"], "pass")
    self.assertEqual(cpm["data"]["project_duration"], 9.0)
    self.assertEqual(cpm["data"]["critical_path"], ["A", "B", "D"])

  def test_struct_diaphragm_equilibrium_and_continuous_beam(self):
    # Rigid diaphragm with eccentricity: verify global Fy equilibrium
    dia = struct_kernel.diaphragm_analysis({
        "model": "rigid", "Vx": 0.0, "Vy": 100.0, "cm_x": 30.0, "cm_y": 10.0,
        "walls": [
            {"id": "W1", "x": 0.0, "y": 10.0, "kx": 0.0, "ky": 1.0},
            {"id": "W2", "x": 40.0, "y": 10.0, "kx": 0.0, "ky": 1.0},
            {"id": "W3", "x": 20.0, "y": 0.0, "kx": 1.0, "ky": 0.0},
            {"id": "W4", "x": 20.0, "y": 20.0, "kx": 1.0, "ky": 0.0},
        ],
    })
    self.assertEqual(dia["status"], "pass")
    self.assertAlmostEqual(dia["data"]["equilibrium_check_sum_Fx_Fy"][1], 100.0, places=9)

    # 2-span symmetric continuous beam: interior support negative moment = -w*L^2/8
    beam = struct_kernel.continuous_beam_1d({
        "spans": [
            {"length": 10.0, "EI": 10000.0, "uniform_load": 2.0},
            {"length": 10.0, "EI": 10000.0, "uniform_load": 2.0},
        ]
    })
    self.assertEqual(beam["status"], "pass")
    self.assertAlmostEqual(beam["data"]["spans"][0]["max_neg_moment"], -25.0, places=6)
    # Sum of reactions == total load (2 * 20 = 40)
    self.assertAlmostEqual(sum(beam["data"]["nodal_reactions_upward"]), 40.0, places=6)

  def test_zipimport_bundle_and_progressive_cli(self):
    base_dir = str(Path(__file__).resolve().parent.parent)
    zbytes = serve._build_edt_tools_zip_bytes(base_dir)
    self.assertIsNotNone(zbytes)
    with tempfile.TemporaryDirectory() as d:
      zpath = Path(d) / "edt_tools.zip"
      zpath.write_bytes(zbytes)
      # Test CLI list
      p_list = subprocess.run([sys.executable, str(zpath), "list"], capture_output=True, text=True, check=True)
      out_list = json.loads(p_list.stdout)
      self.assertEqual(out_list["status"], "pass")
      self.assertEqual(len(out_list["tools"]), 12)
      # Test CLI schema
      p_sch = subprocess.run([sys.executable, str(zpath), "schema", "unit_engine.convert"], capture_output=True, text=True, check=True)
      self.assertEqual(json.loads(p_sch.stdout)["status"], "pass")
      # Test CLI run
      p_run = subprocess.run(
          [sys.executable, str(zpath), "run", "unit_engine.convert", "--json", '{"value":10,"from_unit":"ft","to_unit":"m"}'],
          capture_output=True, text=True, check=True,
      )
      out_run = json.loads(p_run.stdout)
      self.assertAlmostEqual(out_run["data"]["result"]["value"], 3.048, places=9)

  def test_project_indexer_and_compact_manifest(self):
    with tempfile.TemporaryDirectory() as d:
      (Path(d) / "spec_Rev2_2026-05-01.txt").write_text("Allowable voltage drop is 3.0 percent.", encoding="utf-8")
      res = project_indexer.search_corpus({"query": "voltage drop", "root": d})
      self.assertEqual(res["status"], "pass")
      self.assertEqual(res["data"]["match_count"], 1)
      cm = serve._compact_manifest({
          "schema": "edt-manifest-v3",
          "file_count": 1,
          "files": [{"path": "/app/a.pdf", "extension": ".pdf", "size": 123, "pdf_meta": {"pages": 4, "requires_view_image": True, "preview": "x" * 2000}}],
      })
      self.assertTrue(cm["files"][0]["pdf"]["requires_view_image"])
      self.assertLessEqual(len(cm["files"][0]["pdf"]["preview"]), 300)


  def test_catalog_optimizer_cardinality_and_resource_limits(self):
    # 3 circuits, each has 2 feasible cable options; max_distinct_skus=1 forces consolidating to 1 shared SKU
    res = math_core.dispatch("optimize_catalog", {
        "items": [
            {"id": "C1", "options": [{"id": "o1", "sku": "2AWG", "cost": 100, "feasible": True}, {"id": "o2", "sku": "1/0", "cost": 140, "feasible": True}]},
            {"id": "C2", "options": [{"id": "o1", "sku": "1/0", "cost": 120, "feasible": True}, {"id": "o2", "sku": "4/0", "cost": 190, "feasible": True}]},
            {"id": "C3", "options": [{"id": "o1", "sku": "3/0", "cost": 150, "feasible": True}, {"id": "o2", "sku": "1/0", "cost": 160, "feasible": True}]},
        ],
        "max_distinct_skus": 1,
    })
    self.assertEqual(res["status"], "pass")
    self.assertEqual(res["data"]["distinct_sku_count"], 1)
    self.assertAlmostEqual(res["data"]["total_cost"], 420.0, places=6)

  def test_elec_locked_rotor_and_neher_mcgrath_ductbank(self):
    lr = elec_kernel.dispatch("locked_rotor_vd", {
        "voltage_V": 480.0, "locked_rotor_current_A": 600.0, "starting_pf": 0.35,
        "total_r_ohm": 0.01, "total_x_ohm": 0.03, "max_vd_pct": 15.0,
    })
    self.assertEqual(lr["status"], "pass")
    self.assertLess(lr["data"]["locked_rotor_vd_pct"], 15.0)

    nm = elec_kernel.dispatch("neher_mcgrath_ductbank", {
        "soil_rho_Km_W": 0.9, "ambient_temp_C": 20.0, "max_conductor_temp_C": 90.0, "load_factor": 0.75,
        "ducts": [
            {"id": "D1", "x_m": 0.0, "y_depth_m": 1.0, "current_A": 300.0, "r_ac_ohm_m": 0.00012, "r_th_self_Km_W": 1.2},
            {"id": "D2", "x_m": 0.2, "y_depth_m": 1.0, "current_A": 300.0, "r_ac_ohm_m": 0.00012, "r_th_self_Km_W": 1.2},
        ],
    })
    self.assertEqual(nm["status"], "pass")
    self.assertGreater(nm["data"]["ducts"][0]["delta_T_mutual_C"], 0.0)

  def test_mech_pump_tank_psychrometrics(self):
    # Pump curve H = 50 - 0.5*Q^2 vs system H = 10 + 0.5*Q^2 -> Q^2 = 40 -> Q = sqrt(40) = 6.324555, H = 30
    qs = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    hs = [50.0 - 0.5 * q * q for q in qs]
    pp = mech_thermal_fluid.dispatch("pump_operating_point", {
        "pump_Q": qs, "pump_H": hs, "static_head": 10.0, "system_K": 0.5, "NPSHa": 5.0, "NPSHr": 3.0,
    })
    self.assertEqual(pp["status"], "pass")
    self.assertAlmostEqual(pp["data"]["operating_Q"], math.sqrt(40.0), places=2)
    self.assertAlmostEqual(pp["data"]["operating_H"], 30.0, places=1)

    tk = mech_thermal_fluid.dispatch("tank_shell_thickness", {
        "mode": "pressure_vessel", "inner_radius_m": 1.0, "design_pressure_MPa": 1.0,
        "allowable_stress_MPa": 138.0, "joint_efficiency": 0.85, "corrosion_allowance_mm": 1.5, "actual_thickness_mm": 12.0,
    })
    self.assertEqual(tk["status"], "pass")

    psy = mech_thermal_fluid.dispatch("psychrometrics_hvac", {"dry_bulb_C": 25.0, "rh_pct": 50.0})
    self.assertEqual(psy["status"], "pass")
    self.assertAlmostEqual(psy["data"]["enthalpy_kJ_kg_da"], 50.3, delta=0.8)

  def test_civil_hgl_polygon_setback_compaction(self):
    hgl = civil_geotech_hydro.dispatch("hgl_stormwater", {
        "unit_system": "SI", "tailwater_elev": 10.0,
        "reaches": [{"id": "P1", "flow": 0.5, "diameter": 0.6, "length": 100.0, "manning_n": 0.013, "k_junction": 0.5, "rim_elev": 15.0}],
    })
    self.assertEqual(hgl["status"], "pass")
    self.assertGreater(hgl["data"]["max_hgl"], 10.0)

    poly = civil_geotech_hydro.dispatch("polygon_setback_check", {
        "polygon_a": [[0, 0], [10, 0], [10, 10], [0, 10]],
        "polygon_b": [[15, 0], [25, 0], [25, 10], [15, 10]],
        "min_setback": 4.0,
    })
    self.assertEqual(poly["status"], "pass")
    self.assertAlmostEqual(poly["data"]["min_distance"], 5.0, places=9)

    cmp = civil_geotech_hydro.dispatch("compaction_acceptance", {
        "min_relative_compaction_pct": 95.0, "optimum_moisture_pct": 12.0,
        "tests": [{"id": "T1", "relative_compaction_pct": 96.2, "moisture_pct": 11.5}],
    })
    self.assertEqual(cmp["status"], "pass")

  def test_struct_buckling_and_snow_drift(self):
    bk = struct_kernel.dispatch("member_buckling_interaction", {
        "E": 29000.0, "I": 100.0, "A": 10.0, "KL": 120.0,
        "P_demand": 50.0, "P_capacity": 100.0, "M_demand": 20.0, "M_capacity": 80.0, "max_slenderness": 200.0,
    })
    self.assertEqual(bk["status"], "pass")
    self.assertAlmostEqual(bk["data"]["interaction_ratio"], 0.5 + (8.0 / 9.0) * 0.25, places=6)

    sn = struct_kernel.dispatch("snow_drift_check", {
        "ground_snow_psf": 30.0, "roof_step_height_ft": 6.0, "unclipped_drift_height_ft": 3.0,
        "Ce": 1.0, "Ct": 1.0, "Is": 1.0,
    })
    self.assertEqual(sn["status"], "pass")
    self.assertAlmostEqual(sn["data"]["flat_roof_snow_psf"], 21.0, places=6)
    self.assertGreater(sn["data"]["peak_total_snow_psf"], 21.0)

  def test_deliverable_builder_docx_dxf_ifc_roundtrip_and_citation_gate(self):
    import edt_kernels
    with tempfile.TemporaryDirectory() as d:
      docx_p = str(Path(d) / "memo.docx")
      r_doc = deliverable_builder.write_docx_memo({
          "path": docx_p, "title": "Test Memo", "metadata": {"Date": "2026-11-21"},
          "sections": [{"heading": "Summary", "paragraphs": ["All constraints met."], "table": {"headers": ["Item", "Val"], "rows": [["VD", "2.1%"]]}}],
      })
      self.assertEqual(r_doc["status"], "pass")

      dxf_p = str(Path(d) / "riser.dxf")
      r_dxf = deliverable_builder.write_dxf_2d({
          "path": dxf_p, "unit": "ft",
          "entities": [{"kind": "LINE", "layer": "E_FEEDER", "p0": [0, 0], "p1": [10, 0]}, {"kind": "TEXT", "layer": "ANNO", "position": [5, 1], "text": "F1"}],
      })
      self.assertEqual(r_dxf["status"], "pass")
      prims_dxf = edt_kernels.extract_dxf_primitives(dxf_p)
      self.assertEqual(prims_dxf[0]["unit"], "ft")
      self.assertEqual(prims_dxf[0]["layer"], "E_FEEDER")

      ifc_p = str(Path(d) / "site.ifc")
      r_ifc = deliverable_builder.write_ifc4_model({
          "path": ifc_p, "unit": "m",
          "elements": [
              {"ifc_type": "IFCSLAB", "name": "PadA", "origin": [0, 0, 0], "width": 10, "height": 10, "depth": 0.5},
              {"ifc_type": "IFCSLAB", "name": "PadB", "origin": [20, 0, 0], "width": 10, "height": 10, "depth": 0.5},
          ],
      })
      self.assertEqual(r_ifc["status"], "pass")
      prims_ifc = edt_kernels.extract_ifc_primitives(ifc_p)
      self.assertEqual(len(prims_ifc), 2)
      cert = edt_kernels.SpatialClashAndClearanceVerifier().verify(prims_ifc, clearance=1.0)
      self.assertEqual(cert["status"], "pass")

      # Citation gate rejects uncited hard constraints when require_citations=True
      cg = constraint_gate.verify_gate({
          "require_citations": True,
          "constraints": [{"id": "c1", "hard": True, "actual": {"value": 1, "unit": "m"}, "limit": {"value": 2, "unit": "m"}, "op": "<=", "source": ""}],
      })
      self.assertEqual(cg["status"], "indeterminate")
      self.assertEqual(cg["data"]["G"], 0)


  def test_dxf_lwpolyline_emits_acdb_subclass_markers_and_handles(self):
    import edt_kernels
    with tempfile.TemporaryDirectory() as d:
      dxf_p = Path(d) / "poly.dxf"
      r = deliverable_builder.write_dxf_2d({
          "path": str(dxf_p), "unit": "m",
          "entities": [
              {"kind": "LWPOLYLINE", "layer": "BOUNDARY", "closed": True, "points": [[0, 0], [10, 0], [10, 5], [0, 5]]},
          ],
      })
      self.assertEqual(r["status"], "pass")
      txt = dxf_p.read_text(encoding="utf-8")
      self.assertIn("AcDbEntity", txt)
      self.assertIn("AcDbPolyline", txt)
      self.assertIn("$HANDSEED", txt)
      prims = edt_kernels.extract_dxf_primitives(str(dxf_p))
      self.assertEqual(len(prims), 4)

  def test_all_tool_schemas_cover_required_payload_keys(self):
    import ast, glob
    base = Path(__file__).resolve().parent.parent
    for path in sorted(glob.glob(str(base / "edt_tools" / "*.py"))):
      if path.endswith(("__init__.py", "__main__.py", "_common.py", "cli.py")):
        continue
      tree = ast.parse(Path(path).read_text(encoding="utf-8"))
      mod_name = "edt_tools." + Path(path).stem
      mod = __import__(mod_name, fromlist=["SCHEMAS"])
      schemas = getattr(mod, "SCHEMAS", {})
      for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in schemas:
          req_keys = {
              sub.slice.value
              for sub in ast.walk(node)
              if isinstance(sub, ast.Subscript)
              and isinstance(sub.value, ast.Name)
              and sub.value.id == "payload"
              and isinstance(sub.slice, ast.Constant)
              and isinstance(sub.slice.value, str)
          }
          sch_in = schemas[node.name].get("input", {})
          sch_keys = set(sch_in.keys()) if isinstance(sch_in, dict) else set()
          self.assertNotIn("...", sch_keys, f"Opaque '...' placeholder not allowed in {mod_name}.SCHEMAS[{node.name!r}]")
          missing = sorted(req_keys - sch_keys)
          self.assertEqual(missing, [], f"Missing keys in {mod_name}.SCHEMAS[{node.name!r}]: {missing}")


  def test_unit_engine_parenthesized_compound_units(self):
    r1 = unit_engine.check_dim({"unit_a": "kJ/(kg*K)", "unit_b": "BTU/(lbm*delta_degF)"})
    self.assertEqual(r1["status"], "pass")
    r2 = unit_engine.convert({"value": 4.184, "from_unit": "kJ/(kg*K)", "to_unit": "BTU/(lbm*delta_degF)"})
    self.assertEqual(r2["status"], "pass")
    self.assertAlmostEqual(r2["data"]["result"]["value"], 0.99933, places=3)

  def test_polygon_setback_detects_x_crossing_without_interior_vertices(self):
    res = civil_geotech_hydro.dispatch("polygon_setback_check", {
        "polygon_a": [[0, 4], [10, 4], [10, 6], [0, 6]],
        "polygon_b": [[4, 0], [6, 0], [6, 10], [4, 10]],
        "min_setback": 0.0,
    })
    self.assertEqual(res["status"], "fail")
    self.assertTrue(res["data"]["overlap"])

  def test_psychrometrics_warns_outside_valid_range(self):
    res = mech_thermal_fluid.dispatch("psychrometrics_hvac", {"dry_bulb_C": -10.0, "rh_pct": 80.0})
    self.assertEqual(res["status"], "pass")
    self.assertTrue(len(res["validity_warnings"]) > 0)



  def test_interp1d_snaps_ieee754_endpoint_ulp_but_rejects_true_extrapolation(self):
    xs = [0.0, 1.3, 3.7, 7.1]
    ys = [0.0, 2.0, 5.0, 9.0]
    r_ulp = math_core.dispatch("interp1d", {"xs": xs, "ys": ys, "x_query": xs[-1] + 1e-15, "method": "pchip"})
    self.assertEqual(r_ulp["status"], "pass")
    self.assertAlmostEqual(r_ulp["data"]["y"], 9.0, places=12)
    r_extrap = math_core.dispatch("interp1d", {"xs": xs, "ys": ys, "x_query": xs[-1] + 1e-6, "method": "pchip"})
    self.assertEqual(r_extrap["status"], "fail")
    # Small-scale table [1e-13, 5e-13] must reject 7e-13 (no 1.0 floor)
    r_small = math_core.dispatch("interp1d", {"xs": [1e-13, 5e-13], "ys": [1.0, 2.0], "x_query": 7e-13, "method": "linear"})
    self.assertEqual(r_small["status"], "fail")

if __name__ == "__main__":
  unittest.main()
