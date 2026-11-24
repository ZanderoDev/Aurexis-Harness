"""Regression & property tests for all 7 critical fixes in edt_kernels.py."""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
import unittest

import edt_kernels


class EdtKernelsFixTests(unittest.TestCase):
  def test_clash_threshold_zero_detects_obb_penetration(self):
    verifier = edt_kernels.SpatialClashAndClearanceVerifier(epsilon_geom=0.0)
    prims = [
        {"id": "box_a", "kind": "obb", "unit": "m", "center": (0, 0, 0), "half_lengths": (1, 1, 1)},
        {"id": "box_b", "kind": "obb", "unit": "m", "center": (0.5, 0, 0), "half_lengths": (1, 1, 1)},
    ]
    cert = verifier.verify(prims, clearance=0.0)
    self.assertEqual(cert["status"], "fail")
    self.assertEqual(cert["witnesses"][0]["status"], "fail")

  def test_clash_threshold_zero_passes_separated_obbs(self):
    verifier = edt_kernels.SpatialClashAndClearanceVerifier(epsilon_geom=0.0)
    prims = [
        {"id": "box_a", "kind": "obb", "unit": "m", "center": (0, 0, 0), "half_lengths": (1, 1, 1)},
        {"id": "box_b", "kind": "obb", "unit": "m", "center": (3.0, 0, 0), "half_lengths": (1, 1, 1)},
    ]
    cert = verifier.verify(prims, clearance=0.0)
    self.assertEqual(cert["status"], "pass")

  def test_excel_round_half_away_from_zero_and_power_and_lazy_if(self):
    ev = edt_kernels.SpreadsheetFormulaEvaluator({"Sheet1!A1": 0.0, "Sheet1!B1": 2.0, "Sheet1!B2": 3.0, "Sheet1!C1": 4.0, "Sheet1!C2": 5.0})
    self.assertEqual(ev.evaluate("=ROUND(2.5, 0)"), 3.0)
    self.assertEqual(ev.evaluate("=ROUND(-2.5, 0)"), -3.0)
    self.assertEqual(ev.evaluate("=ROUNDUP(2.1, 0)"), 3.0)
    self.assertEqual(ev.evaluate("=ROUNDDOWN(2.9, 0)"), 2.0)
    # Excel ^ is left-associative: 2^3^2 == (2^3)^2 == 64
    self.assertEqual(ev.evaluate("=2^3^2"), 64.0)
    # Lazy IF must not evaluate 1/A1 when A1==0
    self.assertEqual(ev.evaluate("=IF(A1=0, 10, 1/A1)"), 10.0)
    self.assertEqual(ev.evaluate("=IFERROR(1/A1, 99)"), 99.0)
    self.assertEqual(ev.evaluate("=SUMPRODUCT(B1:B2, C1:C2)"), 23.0)

  def test_les_stationarity_uses_exact_student_t(self):
    # Stationary white-ish deterministic alternating series
    series = [10.0 + (0.1 if i % 2 == 0 else -0.1) for i in range(100)]
    cert = edt_kernels.CFDMeshConvergenceCertifier.les_stationarity(series, blocks=10)
    self.assertEqual(cert["test_distribution"], "student_t_exact")
    self.assertEqual(cert["status"], "no_nonstationarity_detected")

  def test_ifc_detects_foot_unit_and_skips_unsupported_profile_and_handles_x_extrusion(self):
    ifc_text = """ISO-10303-21;
DATA;
#1=IFCCONVERSIONBASEDUNIT(#2,.LENGTHUNIT.,'FOOT',#3);
#10=IFCCARTESIANPOINT((0.,0.,0.));
#11=IFCDIRECTION((1.,0.,0.));
#12=IFCAXIS2PLACEMENT3D(#10,$,$);
#13=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,2.0,4.0);
#14=IFCEXTRUDEDAREASOLID(#13,#12,#11,10.0);
#15=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#14));
#16=IFCPRODUCTDEFINITIONSHAPE($,$,(#15));
#17=IFCBEAM('id1',$,'B1',$,$,$,#16,$);
#20=IFCUNKNOWNPROFILEDEF(.AREA.,$);
#21=IFCEXTRUDEDAREASOLID(#20,#12,#11,5.0);
#22=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#21));
#23=IFCPRODUCTDEFINITIONSHAPE($,$,(#22));
#24=IFCWALL('id2',$,'W1',$,$,$,#23,$);
ENDSEC;
END-ISO-10303-21;
"""
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "sample.ifc"
      path.write_text(ifc_text, encoding="utf-8")
      prims = edt_kernels.extract_ifc_primitives(path)
      # Unsupported profile #20 must NOT silently become 1.0x1.0; only #14 extracted
      self.assertEqual(len(prims), 1)
      self.assertEqual(prims[0]["unit"], "ft")
      # Extrusion along (1,0,0) must produce valid orthonormal axes without ValueError
      verifier = edt_kernels.SpatialClashAndClearanceVerifier()
      prep = verifier.prepare(prims[0])
      self.assertAlmostEqual(prep["half_lengths"][2], 5.0 * 0.3048, places=6)

  def test_dxf_autodetects_insunits_and_layer(self):
    dxf_text = "\n".join([
        "0", "SECTION", "2", "HEADER",
        "9", "$INSUNITS", "70", "1",
        "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "0", "LINE", "8", "MEP_PIPE",
        "10", "0.0", "20", "0.0", "30", "0.0",
        "11", "12.0", "21", "0.0", "31", "0.0",
        "0", "ENDSEC", "0", "EOF",
    ])
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "sample.dxf"
      path.write_text(dxf_text, encoding="utf-8")
      prims = edt_kernels.extract_dxf_primitives(path)
      self.assertEqual(len(prims), 1)
      self.assertEqual(prims[0]["unit"], "in")
      self.assertEqual(prims[0]["layer"], "MEP_PIPE")


  def test_optimizer_uses_per_candidate_uncertainty_margin(self):
    opt = edt_kernels.DiscreteRiskBudgetOptimizer(
        candidates=["precise", "noisy"],
        cost=lambda x: 100.0 if x == "precise" else 80.0,
        constraints=lambda x: (9.5,),
        bounds=(10.0,),
        uncertainty=lambda x: {"num": (0.1 if x == "precise" else 1.0,), "model": (0.0,), "extract": (0.0,), "quant": (0.0,)},
        probability=lambda x: 1.0,
        gain=lambda x: 1.0,
        objective=lambda x: 0.9 if x == "precise" else 1.0,
        deltas=(0.1,),
        buffer_multipliers=(1.0,),
        ids=["precise", "noisy"],
    )
    res = opt.optimize()
    self.assertEqual(res["status"], "optimal_on_enumerated_domain")
    self.assertEqual(res["feasible_candidate_ids"], ["precise"])

  def test_standalone_evaluator_percent_case_insensitive_compare_and_vlookup(self):
    ev = edt_kernels.SpreadsheetFormulaEvaluator({
        "Sheet1!A1": "hello", "Sheet1!A2": "HELLO", "Sheet1!C1": "apple",
        "Sheet1!D1": 10, "Sheet1!E1": 100,
        "Sheet1!D2": 20, "Sheet1!E2": 200,
        "Sheet1!D3": 5,  "Sheet1!E3": 50,
    })
    self.assertAlmostEqual(ev.evaluate("=50%"), 0.5, places=9)
    self.assertAlmostEqual(ev.evaluate("=200*5%"), 10.0, places=9)
    self.assertTrue(ev.evaluate("=A1=A2"))
    # In Excel, numbers < text
    self.assertTrue(ev.evaluate("=10<C1"))
    self.assertFalse(ev.evaluate("=C1<10"))
    self.assertEqual(ev.evaluate("=VLOOKUP(15, D1:E3, 2, TRUE)"), 100)


if __name__ == "__main__":
  unittest.main()
