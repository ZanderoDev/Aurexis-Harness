"""Exact analytical regression tests for the 6 verified harness & toolset fixes."""
import unittest

import edt_kernels
import serve
from edt_tools import math_core, struct_kernel, unit_engine


class AuditFixesV2Tests(unittest.TestCase):
    def test_kcmil_and_mcm_exact_area_conversion(self):
        # 250 kcmil = 250 * 0.506707479 mm^2 = 126.67686975 mm^2
        r = unit_engine.dispatch("convert", {"value": 250.0, "from_unit": "kcmil", "to_unit": "mm2"})
        self.assertEqual(r["status"], "pass")
        self.assertAlmostEqual(r["data"]["result"]["value"], 126.67686975, places=6)
        r_mcm = unit_engine.dispatch("convert", {"value": 500.0, "from_unit": "mcm", "to_unit": "mm2"})
        self.assertAlmostEqual(r_mcm["data"]["result"]["value"], 253.3537395, places=6)

    def test_state_patch_ignores_malformed_types_and_protected_lists(self):
        ledger = serve.PersistentStateLedger("/tmp/test_audit_ledger_v2.json")
        ledger.patch({"checklist": None, "facts": "bad", "actions": "bad", "errors": 123, "history": None})
        snap = ledger.compact_snapshot()
        self.assertIsInstance(snap["checklist"], list)
        self.assertIsInstance(snap["facts"], dict)
        self.assertIsInstance(snap["recent_actions"], list)
        self.assertIsInstance(snap["recent_errors"], list)

    def test_exec_script_multiline_shell_not_miswrapped_as_python_and_cdata_stripped(self):
        text = (
            '{"phase_summary":"ok","actions":[]}\n'
            '<exec_script timeout="900">\nfind /app -name "*.py"\necho done\n</exec_script>\n'
            '<file_write path="/tmp/a.txt">\n<![CDATA[hello world]]>\n</file_write>'
        )
        acts = serve.extract_delimited_actions(text)
        self.assertEqual(len(acts), 2)
        self.assertNotIn("EDT_PYEOF", acts[0]["command"])
        self.assertEqual(acts[0]["timeout_sec"], 600)
        self.assertEqual(acts[1]["content"], "hello world")

    def test_spreadsheet_evaluator_empty_cells_text_and_log10(self):
        ev = edt_kernels.SpreadsheetFormulaEvaluator({"A1": 6, "A2": None, "A3": 8, "A4": "label"})
        self.assertAlmostEqual(ev.evaluate("=AVERAGE(A1:A4)"), 7.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=MIN(A1:A4)"), 6.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=MAX(A1:A4)"), 8.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=COUNT(A1:A4)"), 2.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=SUM(A1:A4)"), 14.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=LOG10(1000)"), 3.0, places=12)
        self.assertAlmostEqual(ev.evaluate("=A2 + 5"), 5.0, places=12)

    def test_continuous_beam_exact_analytical_interior_moment_peak(self):
        # Propped cantilever (node 0 fixed, node 1 pinned), L=10, w=12:
        # Exact max positive moment = 9*w*L^2/128 = 84.375 at x = 6.25 (between 21-point grid nodes 6.0 & 6.5!)
        res = struct_kernel.dispatch("continuous_beam_1d", {
            "spans": [{"length": 10.0, "EI": 1e5, "uniform_load": 12.0}],
            "fixed_nodes": [0],
        })
        self.assertAlmostEqual(res["data"]["spans"][0]["max_pos_moment"], 9.0 * 12.0 * 100.0 / 128.0, places=10)
        self.assertAlmostEqual(res["data"]["spans"][0]["max_neg_moment"], -12.0 * 100.0 / 8.0, places=10)

    def test_interp1d_endpoint_ulp_snap_and_extrapolation_rejection(self):
        xs = [0.0, 1.3, 3.7, 7.1]
        ys = [0.0, 2.0, 5.0, 9.0]
        r_ulp = math_core.dispatch("interp1d", {"xs": xs, "ys": ys, "x_query": xs[-1] + 1e-15, "method": "pchip"})
        self.assertEqual(r_ulp["status"], "pass")
        self.assertAlmostEqual(r_ulp["data"]["y"], 9.0, places=12)
        r_extrap = math_core.dispatch("interp1d", {"xs": xs, "ys": ys, "x_query": xs[-1] + 1e-6, "method": "pchip"})
        self.assertEqual(r_extrap["status"], "fail")


if __name__ == "__main__":
    unittest.main()
