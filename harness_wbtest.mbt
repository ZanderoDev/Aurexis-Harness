///|
fn near(x : Double, y : Double) -> Unit raise {
  assert_true((x - y).abs() < 1.0e-8 * y.abs().max(1))
}

///|
fn example() -> Json {
  {
    "choices": [
      { "id": "A", "set": { "cap": { "value": 8000, "unit": "N" }, "cost": 1 } },
      { "id": "B", "set": { "cap": { "value": 10, "unit": "kN" }, "cost": 2 } },
      { "id": "C", "set": { "cap": { "value": 20, "unit": "kN" }, "cost": 3 } },
    ],
    "cases": [
      { "id": "wet", "set": { "load": { "value": 9, "unit": "kN" } } },
      { "id": "dry", "set": { "load": { "value": 6, "unit": "kN" } } },
    ],
    "checks": [
      {
        "id": "limit",
        "kind": "hard",
        "source": "task clause A",
        "lhs": "load",
        "op": "<=",
        "rhs": "cap",
      },
    ],
    "emit": [{ "id": "cap", "places": 1, "unit": "kN" }],
    "objective": { "expr": "cost", "sense": "min" },
  }
}

///|
test "dimension algebra and conversion" {
  near(convert(1, "kip", "lbf"), 1000)
  near(convert(1, "N/mm^2", "MPa"), 1)
  near(convert(32, "F", "C"), 0)
  near(convert(1, "W/A", "V"), 1)
  assert_true((Some(convert(3, "kN", "kg")) catch { _ => None }) is None)
}

///|
test "invalid expressions do not become zero" {
  for
    j in (
      [
        ["/", 3, 0],
        ["sqrt", -1],
        "missing",
        ["+", 1, { "value": 1, "unit": "m" }],
      ] : Array[Json]) {
    assert_true((Some(eval_expr(j, Map([]))) catch { _ => None }) is None)
  }
}

///|
test "hard constraints beat cost and worst case is retained" {
  let r = optimize(example())
  assert_true(str(r, "choice") == "B")
  assert_true(intv(r, "feasible_count", -1) == 2)
  assert_true(str(field(field(r, "checks"), "limit"), "case") == "wet")
}

///|
test "no numeric proof from absent, duplicated or invented checks" {
  let s = example()
  let c = rows(s, "checks")[0]
  obj(s)["checks"] = [c, c]
  assert_true((Some(optimize(s)) catch { _ => None }) is None)
  obj(s)["checks"] = []
  assert_true((Some(optimize(s)) catch { _ => None }) is None)
  obj(s)["checks"] = [
    { "id": "c", "kind": "hard", "lhs": 1, "op": "<=", "rhs": 2 },
  ]
  assert_true((Some(optimize(s)) catch { _ => None }) is None)
}

///|
test "infeasible designs cannot feed templates" {
  let s = example()
  obj(s)["choices"] = [rows(s, "choices")[0]]
  let r = optimize(s)
  assert_false(flag(r, "feasible_local"))
  assert_true(
    (Some(expand("{{s:choice}}", { "s": r }, Map([]))) catch { _ => None })
    is None,
  )
}

///|
test "version-aware templating" {
  let deps : Map[String, String] = Map([])
  let t = expand(
    "{{s:choice}} {{s:wet:cap}} kN",
    { "s": optimize(example()) },
    deps,
  )
  assert_true(t == "B 10.0 kN" && deps.contains("s"))
}

///|
test "strict path and shell quoting" {
  for p in ["../note", "a//b", "./x", "/x", "a\\b", "x\nz", "a/../b"] {
    assert_false(safe_member(p))
  }
  assert_true(absolute("/app", "./data/a b.txt") == "/app/data/a b.txt")
  assert_true(shell("a'b") == "'a'\\''b'")
}

///|
test "RPC accepts SSE with unrelated ids, JSON batch and errors" {
  let s = "event: message\r\ndata: {\"id\":3,\"jsonrpc\":\"2.0\",\"result\":{\"n\":4}}\r\n\r\n"
  assert_true(intv(rpc_response(s, 3), "n", 0) == 4)
  assert_true(str(rpc_response(s, 4), "error") != "")
  assert_true(
    flag(
      rpc_response(
        "[{\"id\":4,\"jsonrpc\":\"2.0\",\"result\":{\"x\":true}}]", 4,
      ),
      "x",
    ),
  )
}

///|
test "counters and malformed model responses" {
  assert_true(parse("{\"x\":1,\"x\":2}") == @json.null)
  assert_true(count_token({ "n": -1 }, "n") == 0)
  assert_true(count_token({ "n": 3.5 }, "n") == 0)
  assert_true(count_token({ "n": 100 }, "n") == 100)
}

///|
test "office XML, ZIP integrity and exact members" {
  let x = workbook([
    {
      "name": "Load",
      "rows": [["A & B", 3], [{ "formula": "B1+1", "cache": 4 }]],
    },
  ])
  let d = docx("Memo", "2 < 3")
  let b = zipped({ "memo.docx": d, "load.xlsx": x })
  check_bytes("result.zip", b, ["memo.docx", "load.xlsx"])
  assert_true(
    (Some(check_bytes("result.zip", b, ["other"])) catch { _ => None }) is None,
  )
  assert_true(
    (Some(check_bytes("bad.docx", enc("!"), [])) catch { _ => None }) is None,
  )
  assert_true((Some(zipped({ "a": x, "A": x })) catch { _ => None }) is None)
}

///|
test "sheet error cells rejected" {
  assert_true(
    (Some(workbook([{ "name": "Load", "rows": [[{ "formula": "#REF!" }]] }])) catch {
      _ => None
    })
    is None,
  )
  assert_true(col_name(26) == "AA")
}

///|
test "linear solver pivoting and singularity" {
  let x = linear([[0, 2], [1, 1]], [4, 3])
  near(x[0], 1)
  near(x[1], 2)
  assert_true(
    (Some(linear([[1, 2], [2, 4]], [1, 2])) catch { _ => None }) is None,
  )
}

///|
test "bracket and tabular calculations" {
  near(
    value(
      compute({
        "kind": "root",
        "lo": 0,
        "hi": 2,
        "expr": ["-", ["^", "x", 2], 2],
      }),
      "x",
    ),
    2.0.sqrt(),
  )
  near(
    value(
      compute({ "kind": "integrate", "xs": [0, 1, 2], "ys": [0, 2, 4] }),
      "integral",
    ),
    4,
  )
  near(
    value(
      compute({ "kind": "interpolate", "xs": [0, 2], "ys": [3, 7], "x": 1 }),
      "y",
    ),
    5,
  )
}

///|
test "beam and diaphragm simple spans" {
  near(
    value(
      compute({ "kind": "beam", "L": 4, "w": 2, "E": 1000, "I": 3 }),
      "moment_Nm",
    ),
    4,
  )
  near(
    value(
      compute({
        "kind": "diaphragm",
        "force": 80,
        "length": 4,
        "chord_depth": 2,
      }),
      "simple_span_chord_N",
    ),
    20,
  )
  near(
    value(
      compute({ "kind": "buckling", "L": 2, "K": 1, "I": 1, "E": 4 }),
      "elastic_euler_N",
    ),
    9.869604401,
  )
}

///|
test "electrical voltage drop and derating" {
  let r = compute({
    "kind": "circuit",
    "phases": 1,
    "voltage": 120,
    "length": 10,
    "R_per_m": 0.01,
    "X_per_m": 0,
    "current": 20,
    "ampacity": 24,
    "derating": 0.75,
    "pf": 1,
  })
  near(value(r, "drop_V"), 4)
  near(value(r, "ampacity_margin_A"), -2)
}

///|
test "mechanical" {
  near(
    value(
      compute({ "kind": "heat", "mass_flow": 3, "delta_T": 2, "cp": 100 }),
      "power_W",
    ),
    600,
  )
  near(
    value(
      compute({
        "kind": "shell",
        "diameter": 2,
        "pressure": 100,
        "stress": 10000,
        "efficiency": 1,
        "allowance": 0.001,
      }),
      "thin_wall_m",
    ),
    0.011,
  )
  let r = compute({
    "kind": "pipe",
    "diameter": 0.1,
    "length": 10,
    "flow": 0.00001,
    "mu": 0.001,
    "rho": 1000,
    "roughness": 0,
    "K": 0,
  })
  near(value(r, "Re") * value(r, "darcy_f"), 64)
}

///|
test "civil" {
  near(
    value(
      compute({
        "kind": "settlement",
        "height": 2,
        "e0": 1,
        "stress": 1,
        "increase": 9,
        "Cc": 0.1,
      }),
      "normally_consolidated_m",
    ),
    0.1,
  )
  near(
    value(
      compute({
        "kind": "shoring",
        "height": 1,
        "gamma": 18,
        "surcharge": 0,
        "phi_deg": 30,
      }),
      "Ka",
    ),
    1.0 / 3,
  )
  near(
    value(
      compute({
        "kind": "compaction",
        "wet_density": 1100,
        "moisture": 0.1,
        "max_dry": 1000,
        "target": 0.9,
      }),
      "fraction",
    ),
    1,
  )
  near(
    value(
      compute({
        "kind": "channel",
        "width": 4,
        "depth": 2,
        "slope": 0.01,
        "n": 0.02,
      }),
      "manning_m3_s",
    ),
    40,
  )
}

///|
test "governing schedule and cycle rejection" {
  let r = schedule({
    "activities": [
      { "id": "b", "after": ["a"], "duration": 2 },
      { "id": "a", "duration": 3 },
      { "id": "c", "duration": 4 },
    ],
  })
  near(value(r, "duration"), 5)
  near(value(field(r, "float"), "c"), 1)
  assert_true(
    (Some(
      schedule({ "activities": [{ "id": "a", "after": ["a"], "duration": 1 }] }),
    ) catch {
      _ => None
    })
    is None,
  )
}

///|
test "finite-volume convergence and cash flow" {
  near(
    value(
      compute({
        "kind": "convergence",
        "fine": 101,
        "medium": 104,
        "coarse": 116,
        "ratio": 2,
      }),
      "richardson",
    ),
    100,
  )
  near(
    value(compute({ "kind": "npv", "rate": 0.1, "flows": [-100, 110] }), "npv"),
    0,
  )
}

///|
test "axis-aligned geometry keeps signed separation" {
  let b = box({ "id": "b", "min": [0, 0, 0], "max": [1, 1, 1] })
  near(b.gap(box({ "id": "c", "min": [4, 5, 1], "max": [6, 6, 2] })), 5)
  near(b.gap(b), -1)
}

///|
test "caches follow a changed bound number, even with an obsolete supplied cache" {
  let s : Json = {
    "rows": [
      [{ "number": "25.0" }, { "formula": "A1*2", "cache": 36 }],
      [{ "formula": "SUM(A1:B1)" }],
    ],
  }
  near(formula_env(s).ref_value("A2"), 75)
}

///|
test "reference cycles and invalid divisions fail closed" {
  let f = formula_env({
    "rows": [[{ "formula": "B1" }, { "formula": "A1" }, { "formula": "2/0" }]],
  })
  for k in ["A1", "C1"] {
    assert_true((Some(f.ref_value(k)) catch { _ => None }) is None)
  }
}

///|
test "an obstacle strictly inside a long segment forces a detour" {
  let r = route({
    "axes": [[0, 4], [0, 1], [0]],
    "start": [0, 0, 0],
    "end": [4, 0, 0],
    "boxes": [{ "id": "block", "min": [1, -0.5, -1], "max": [2, 0.5, 1] }],
    "radius": 0.1,
    "clearance": 0.1,
  })
  near(value(r, "length"), 6)
  assert_true(rows(r, "points").length() == 4)
}

///|
test "numeric placeholders use the same scenario as narrative placeholders" {
  let studies = { "s": optimize(example()) }
  let v = substitute({ "bind": "s:wet:cap" }, studies, Map([]))
  near(num(v), 10)
}

///|
test "truncated and corrupt zip bytes rejected" {
  let good = zipped({ "x": enc("project") })
  let raw = @base64.decode(good)
  let broken = Bytes::makei(raw.length(), fn(i) {
    if i == raw.length() - 22 - 47 + 16 {
      raw[i] ^ 1
    } else {
      raw[i]
    }
  })
  assert_true((Some(unzip(@base64.encode(broken))) catch { _ => None }) is None)
}
