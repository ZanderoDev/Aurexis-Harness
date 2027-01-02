// A frozen item is evaluated on the Cartesian product of choices and load cases.
// All comparisons use SI internally. No model-authored pass flag is accepted.

///|
struct Choice {
  label : String
  pass : Int32
  hard_fail : Int32
  cost : Double
  dim : Array[Int32]
  worst : Double
  result : Json
}

///|
fn Choice::better(a : Choice, b : Choice) -> Bool {
  if a.hard_fail != b.hard_fail {
    return a.hard_fail < b.hard_fail
  }
  if a.pass != b.pass {
    return a.pass > b.pass
  }
  if a.hard_fail == 0 && a.cost != b.cost {
    return a.cost < b.cost
  }
  a.worst > b.worst
}

///|
fn quantity(v : Q, u : String, places : Int32) -> String raise {
  let f = scale(u)
  v.same(f)
  let x = finite(v.x / f.x)
  if places < 0 {
    x.to_string()
  } else {
    fixed(x, places.min(12))
  }
}

///|
fn design_case(
  spec : Json,
  candidate : Json,
  cases : Array[Json],
  checks : Array[Json],
) -> Choice raise {
  let label = required(candidate, "id")
  let margins : Map[String, Double] = Map([])
  let witness : Map[String, Json] = Map([])
  let results : Array[Json] = []
  let mut cost = -1.0e300
  let mut dim : Array[Int32] = []
  let mut objective_case = ""
  for idx, scenario in cases {
    let vars : Map[String, Q] = Map([])
    for
      group in [
        field(spec, "inputs"),
        field(candidate, "set"),
        field(scenario, "set"),
      ] {
      for k, v in obj(group) {
        demand(is_id(k) && !vars.contains(k), "invalid or duplicate input \{k}")
        vars[k] = eval_expr(v, vars)
      }
    }
    let cid = if str(scenario, "id") == "" {
      idx.to_string()
    } else {
      str(scenario, "id")
    }
    for row in rows(spec, "calc") {
      let k = required(row, "id")
      demand(is_id(k) && !vars.contains(k), "duplicate variable \{k}")
      vars[k] = eval_expr(field(row, "expr"), vars)
    }
    let out : Map[String, String] = Map([])
    for row in rows(spec, "emit") {
      let id = required(row, "id")
      demand(!out.contains(id), "duplicate emit")
      out[id] = quantity(
        eval_expr(Json::string(id), vars),
        str(row, "unit"),
        intv(row, "places", -1),
      )
    }
    results.push({ "case": cid, "values": out })
    for c in checks {
      let id = required(c, "id")
      let a = eval_expr(field(c, "lhs"), vars)
      let b = eval_expr(field(c, "rhs"), vars)
      a.same(b)
      let delta = match str(c, "op") {
        "<=" => b.x - a.x
        ">=" => a.x - b.x
        "==" => -(a.x - b.x).abs()
        _ => fail("comparison requires <=, >=, ==")
      }
      let tol = if field(c, "tol") == @json.null {
        0.0
      } else {
        let t = eval_expr(field(c, "tol"), vars)
        t.same(a)
        demand(t.x >= 0, "negative tolerance")
        t.x
      }
      // Snap only roundoff-sized deficits; explicit tolerance stays exact.
      let raw = finite(delta + tol)
      let roundoff = 8.0 * 2.220446049250313e-16 * a.x.abs().max(b.x.abs())
      let m = if field(c, "tol") == @json.null && raw < 0 && -raw <= roundoff {
        0.0
      } else {
        raw
      }
      let rel = m / a.x.abs().max(b.x.abs()).max(1.0e-30)
      if !margins.contains(id) || rel < margins[id] {
        margins[id] = rel
        witness[id] = {
          "case": cid,
          "lhs_SI": a.x,
          "rhs_SI": b.x,
          "margin_SI": m,
          "pass": m >= 0,
          "kind": str(c, "kind"),
          "source": str(c, "source"),
        }
      }
    }
    let goal = field(spec, "objective")
    let q = if goal == @json.null {
      scalar(0)
    } else {
      eval_expr(field(goal, "expr"), vars)
    }
    if idx == 0 {
      dim = q.dim
    } else {
      demand(dim == q.dim, "objective dimensions vary")
    }
    let signed = if str(goal, "sense") == "max" { -q.x } else { q.x }
    if signed > cost {
      cost = signed
      objective_case = cid
    }
  }
  let mut hard_fail = 0
  let mut pass = 0
  let mut worst = 1.0e300
  for k, v in margins {
    if v >= 0 {
      pass += 1
    } else if str(witness[k], "kind") == "hard" {
      hard_fail += 1
    }
    worst = worst.min(v)
  }
  let count = checks.length()
  let raw = if str(field(spec, "objective"), "sense") == "max" {
    -cost
  } else {
    cost
  }
  let result : Json = {
    "choice": label,
    "p_local": pass.to_double() / count.to_double(),
    "hard_misses": hard_fail,
    "feasible_local": hard_fail == 0,
    "worst_objective_SI": raw,
    "objective_case": objective_case,
    "checks": witness,
    "cases": results,
  }
  { label, pass, hard_fail, cost, dim, worst, result, }
}

///|
fn optimize(spec : Json) -> Json raise {
  let checks = rows(spec, "checks")
  let ids : Map[String, Bool] = Map([])
  demand(!checks.is_empty(), "no constraints: unknown feasibility")
  for c in checks {
    let id = required(c, "id")
    demand(is_id(id) && !ids.contains(id), "invalid or repeated constraint")
    ids[id] = true
    demand(["hard", "soft"].contains(str(c, "kind")), "classify each check")
    ignore(required(c, "source"))
  }
  demand(
    checks.iter().any(fn(c) { str(c, "kind") == "hard" }),
    "no hard checks: use document mode",
  )
  if field(spec, "objective") != @json.null {
    demand(
      ["min", "max"].contains(str(field(spec, "objective"), "sense")),
      "objective sense",
    )
  }
  let cases = rows(spec, "cases").copy()
  let candidates = rows(spec, "choices").copy()
  if cases.is_empty() {
    cases.push({ "id": "base" })
  }
  if candidates.is_empty() {
    candidates.push({ "id": "base" })
  }
  let work = cases.length() * candidates.length()
  demand(
    candidates.length() <= 5000 &&
    cases.length() <= 128 &&
    work <= 20000 &&
    checks.length() +
    rows(spec, "calc").length() +
    rows(spec, "emit").length() +
    1 <=
    200000 / work,
    "split the search space",
  )
  let seen : Map[String, Bool] = Map([])
  for sc in cases {
    let id = required(sc, "id")
    demand(!seen.contains(id), "duplicate load case")
    seen[id] = true
  }
  seen.clear()
  let mut best : Choice? = None
  let mut feasible = 0
  let mut alternative : Choice? = None
  let mut rejected = 0
  let errors : Array[String] = []
  for c in candidates {
    let id = required(c, "id")
    demand(!seen.contains(id), "duplicate option")
    seen[id] = true
    let solution = design_case(spec, c, cases, checks) catch {
      e => {
        rejected += 1
        if errors.length() < 3 {
          errors.push(id + " " + e.to_string())
        }
        continue
      }
    }
    if solution.hard_fail == 0 {
      feasible += 1
    }
    match best {
      None => best = Some(solution)
      Some(old) => {
        demand(solution.dim == old.dim, "incomparable objective units")
        if solution.better(old) {
          alternative = best
          best = Some(solution)
        } else if alternative is None || solution.better(alternative.unwrap()) {
          alternative = Some(solution)
        }
      }
    }
  }
  guard best is Some(b) else {
    fail("no evaluable option: " + errors.join(", "))
  }
  let report = obj(b.result)
  report["examined"] = @json.to_json(candidates.length())
  report["feasible_count"] = @json.to_json(feasible)
  report["invalid_count"] = @json.to_json(rejected)
  report["invalid_examples"] = @json.to_json(errors)
  if alternative is Some(other) {
    let diff : Array[String] = []
    for k, v in obj(field(other.result, "checks")) {
      if flag(v, "pass") != flag(field(field(b.result, "checks"), k), "pass") {
        diff.push(k)
      }
    }
    report["runner_up"] = {
      "id": other.label,
      "changed_checks": diff,
      "hard_misses": other.hard_fail,
      "signed_cost_delta": other.cost - b.cost,
    }
  }
  Json::object(report)
}
