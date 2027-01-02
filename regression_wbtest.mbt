///|
test "guard literal reserved paths without rejecting project tests" {
  let j = prompt_job()
  for
    cmd in [
      "ls /tests", "cd /tests && cat x", "cat '/tests/x'", "cat /proc", "cat /opt/harness",
      "ls /verifier", "cat .git/config",
    ] {
    assert_true(
      (Some(act(j, { "op": "exec", "command": cmd }, fn(_) { () })) catch {
        _ => None
      })
      is None,
    )
  }
  for
    p in [
      "/tests", "/tests/answers", "/proc/self", "/verifier", "/opt/harness", "/app/.git/config",
    ] {
    assert_true(
      (Some(act(j, { "op": "read", "path": p }, fn(_) { () })) catch {
        _ => None
      })
      is None,
    )
    assert_true(
      (Some(register_paths(j, { "paths": [p], "basis": "Write" })) catch {
        _ => None
      })
      is None,
    )
  }
  assert_true(j.targets.is_empty())
  for cmd in ["ls src/tests/", "cat /app/src/tests/x", "ls /testsuite"] {
    assert_false(
      shell_paths(cmd).split("\n").any(fn(p) { reserved_path(p.to_owned()) }),
    )
  }
  assert_true(absolute("/app", "src/tests/case") == "/app/src/tests/case")
}

///|
test "invalid study leaves no orphan block, infeasible study still blocks" {
  let j = prompt_job()
  let spec = example()
  let c = rows(spec, "checks")[0]
  obj(c)["source"] = "missing"
  let req : Json = { "op": "study", "id": "beam", "spec": spec }
  assert_true((Some(act(j, req, fn(_) { () })) catch { _ => None }) is None)
  assert_true(j.blocked.is_empty() && j.specs.is_empty())
  obj(c)["source"] = "task"
  obj(spec)["choices"] = [rows(spec, "choices")[0]]
  act(j, req, fn(_) { () })
  assert_true(j.blocked.contains("beam"))
  obj(c)["source"] = "unknown"
  assert_true((Some(act(j, req, fn(_) { () })) catch { _ => None }) is None)
  assert_true(j.blocked.contains("beam"))
}

///|
test "aggregate ranges ignore blanks and text and count numeric zero" {
  let f = formula_env({
    "rows": [
      [2, "heading", null, 4, 0],
      [
        { "formula": "SUM(A1:F1)" },
        { "formula": "AVERAGE(A1:F1)" },
        { "formula": "MIN(A1:F1)" },
        { "formula": "MAX(A1:F1)" },
        { "formula": "MIN(B1:C1)" },
      ],
    ],
  })
  near(f.ref_value("A2"), 6)
  near(f.ref_value("B2"), 2)
  near(f.ref_value("C2"), 0)
  near(f.ref_value("D2"), 4)
  near(f.ref_value("E2"), 0)
}

///|
test "uncached formulas and dependents survive workbook export" {
  let book = workbook([
    {
      "name": "Output",
      "rows": [
        [
          { "formula": "ROUND(2.4,0)" },
          { "formula": "IF(A1=2,1,0)" },
          { "formula": "A1+1" },
          { "formula": "2+3" },
        ],
      ],
    },
  ])
  let parts = unzip(book)
  let s = dec(string_of(parts["xl/worksheets/sheet1.xml"]))
  for f in ["ROUND(2.4,0)", "IF(A1=2,1,0)", "A1+1"] {
    assert_true(s.contains("<f>" + f + "</f></c>"))
  }
  assert_true(s.contains("<f>2+3</f><v>5</v>"))
  assert_true(
    dec(string_of(parts["xl/workbook.xml"])).contains("fullCalcOnLoad=\"1\""),
  )
}

///|
test "memo title wraps at measured page width" {
  fonts()
  let title = "Mechanical electrical and fire protection routing design for the data hall and service corridor"
  let c = canvas(612, 792)
  pen(c, "#102b41", 16)
  let lines = wrap_lines(c, title)
  assert_true(lines.length() > 1 && lines.join(" ") == title)
  for line in lines {
    assert_true(measure(c, line) <= 518)
  }
  assert_true(memo(title, "Body").length() > 0)
}

///|
test "roundoff is not a material design failure and explicit tolerance is respected" {
  let spec : Json = {
    "cases": [],
    "choices": [],
    "checks": [
      {
        "id": "limit",
        "source": "task",
        "kind": "hard",
        "lhs": ["+", 0.1, 0.2],
        "op": "<=",
        "rhs": 0.3,
      },
    ],
  }
  let before = spec.stringify()
  assert_true(flag(optimize(spec), "feasible_local"))
  assert_true(spec.stringify() == before)
  let c = rows(spec, "checks")[0]
  obj(c)["tol"] = 0
  assert_false(flag(optimize(spec), "feasible_local"))
  obj(c).remove("tol")
  obj(c)["rhs"] = 0.299999
  assert_false(flag(optimize(spec), "feasible_local"))
}

///|
test "spaced placeholder binds and missing study fails" {
  let deps : Map[String, String] = Map([])
  assert_true(
    expand("{{ beam:choice }}", { "beam": optimize(example()) }, deps) == "B",
  )
  assert_true(deps.contains("beam"))
  assert_true(
    (Some(expand("{{ missing:choice }}", Map([]), deps)) catch { _ => None })
    is None,
  )
}

///|
test "rate limit retry honors server delay and preserves other retry timing" {
  assert_true(retry_delay(429, 0, 0) == 15000)
  assert_true(retry_delay(429, 0, 75000) == 75000)
  assert_true(retry_delay(429, 3, 0) == 120000)
  assert_true(retry_delay(524, 3, 0) == 8000)
}

///|
test "implicit base is not a required case on revision" {
  let j = prompt_job()
  let s : Json = {
    "cases": [],
    "choices": [],
    "checks": [
      {
        "id": "limit",
        "source": "task",
        "kind": "hard",
        "lhs": 1,
        "op": "<=",
        "rhs": 2,
      },
    ],
  }
  study(j, { "id": "load", "spec": s }, fn(_) { () })
  study(j, { "id": "load", "patch": { "cases": [{ "id": "peak" }] } }, fn(_) {
    ()
  })
  assert_true(str(rows(j.specs["load"], "cases")[0], "id") == "peak")
  assert_true(rows(s, "cases").is_empty())
}
