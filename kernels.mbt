///|
let kernel_help =
  #|Local MoonBit screening: {"op":"calc","kind":"convert","value":1,"from":"kip","to":"kN"}. Other kinds use SI and fields below. These are simplified physical models; check applicable assumptions against the project and governing code. No code tables are inferred.
  #|expr: vars,expr,unit. linear: matrix,b. interpolate: xs,ys,x. integrate: xs,ys (trapezoids). root: expr,lo,hi (bracket in x, dimensionless). clearance: boxes,clearance. route: axes [[x...],[y...],[z...]],start [x,y,z],end [x,y,z],boxes,radius,clearance (orthogonal lattice, include endpoints). beam: L,w,E,I (simple span UDL). buckling: E,I,K,L. diaphragm: force,length,chord_depth. circuit: voltage,current,length,R_per_m,X_per_m,pf,phases (1 or 3),ampacity,derating, optional start_current. pipe: diameter,length,flow,roughness,rho,mu,K. heat: mass_flow,cp,delta_T. shell: pressure,diameter,stress,efficiency,allowance. settlement: height,e0,stress,increase,Cc. shoring: height,gamma,phi_deg,surcharge. channel: width,depth,slope,n. compaction: wet_density,moisture,max_dry,target. npv: rate,flows (starts t=0). convergence: fine,medium,coarse,ratio. balance: inputs,outputs. cpm: activities [{id,duration,after:[id]}]. For bespoke models rely on sourced study expressions, task-native tools and independent cross checks.

///|
fn linear(m : Array[Array[Double]], b : Array[Double]) -> Array[Double] raise {
  let n = b.length()
  demand(
    n > 0 &&
    n <= 300 &&
    m.length() == n &&
    m.iter().all(fn(row) { row.length() == n }),
    "square system needed",
  )
  let a = m.map(fn(row) { row.copy() })
  for i in 0..<n {
    let mut scale = 0.0
    for x in a[i] {
      scale = scale.max(x.abs())
    }
    demand(scale > 0, "zero row")
    a[i].push(b[i])
    for k in 0..<(n + 1) {
      a[i][k] = a[i][k] / scale
    }
  }
  for k in 0..<n {
    let mut pivot = k
    for i in (k + 1)..<n {
      if a[i][k].abs() > a[pivot][k].abs() {
        pivot = i
      }
    }
    let t = a[k]
    a[k] = a[pivot]
    a[pivot] = t
    let p = a[k][k]
    demand(p.abs() > 1.0e-13, "singular or ill-conditioned")
    for i in k..<(n + 1) {
      a[k][i] = a[k][i] / p
    }
    for i in 0..<n {
      if i == k {
        continue
      }
      let f = a[i][k]
      for c in k..<(n + 1) {
        a[i][c] = a[i][c] - f * a[k][c]
      }
    }
  }
  a.map(row => finite(row[n]))
}

///|
fn root_eval(e : Json, x : Double) -> Double raise {
  let v = eval_expr(e, { "x": scalar(x) })
  v.same(scalar(0))
  v.x
}

///|
fn sum_vec(a : Array[Double]) -> Double {
  a.fold(init=0.0, fn(x, y) { x + y })
}

///|
fn pos(a : Json, k : String) -> Double raise {
  positive(value(a, k))
}

///|
fn nonneg(a : Json, k : String) -> Double raise {
  let x = value(a, k)
  demand(x >= 0, "negative \{k}")
  x
}

///|
fn pipe_flow(a : Json) -> Json raise {
  let d = pos(a, "diameter")
  let l = pos(a, "length")
  let q = pos(a, "flow")
  let rho = pos(a, "rho")
  let rough = nonneg(a, "roughness") / d
  let v = 4.0 * q / (3.141592653589793 * d * d)
  let re = v * rho * d / pos(a, "mu")
  demand(
    rough < 0.1 && (re < 2300 || re >= 4000),
    "transitional flow or roughness out of range",
  )
  let mut f = 64.0 / re
  if re >= 4000 {
    let mut y = 7.0
    for _ in 0..<40 {
      y = -2 * @math.log10(rough / 3.7 + 2.51 * y / re)
    }
    f = 1 / (y * y)
  }
  let dp = finite((f * l / d + nonneg(a, "K")) * rho * v * v / 2)
  {
    "velocity_m_s": v,
    "Re": re,
    "darcy_f": f,
    "delta_p_Pa": dp,
    "head_m": dp / (rho * 9.80665),
  }
}

///|
fn schedule(a : Json) -> Json raise {
  let items = rows(a, "activities")
  demand(items.length() > 0 && items.length() <= 1000, "invalid activities")
  let finish : Map[String, Double] = Map([])
  let order : Array[Json] = []
  let mut end = 0.0
  while order.length() < items.length() {
    let n = order.length()
    for item in items {
      let id = required(item, "id")
      if finish.contains(id) {
        continue
      }
      let deps = rows(item, "after")
      if !deps.iter().all(fn(v) { finish.contains(string_of(v)) }) {
        continue
      }
      let mut start = 0.0
      for d in deps {
        start = start.max(finish[string_of(d)])
      }
      finish[id] = finite(start + nonneg(item, "duration"))
      order.push(item)
      end = end.max(finish[id])
    }
    demand(order.length() > n, "cycle, missing or duplicate activity")
  }
  let latest : Map[String, Double] = Map([])
  let slack : Map[String, Double] = Map([])
  for item in order.rev() {
    let id = str(item, "id")
    let bound = latest.get(id).unwrap_or(end)
    slack[id] = bound - finish[id]
    for dep in rows(item, "after") {
      let k = string_of(dep)
      latest[k] = latest
        .get(k)
        .unwrap_or(end)
        .min(bound - value(item, "duration"))
    }
  }
  { "duration": end, "earliest_finish": finish, "float": slack }
}

///|
fn compute(a : Json) -> Json raise {
  let kind = required(a, "kind")
  match kind {
    "convert" =>
      {
        "value": convert(value(a, "value"), str(a, "from"), str(a, "to")),
        "unit": str(a, "to"),
      }
    "expr" => {
      let vars : Map[String, Q] = Map([])
      for k, v in obj(field(a, "vars")) {
        vars[k] = eval_expr(v, vars)
      }
      let v = eval_expr(field(a, "expr"), vars)
      {
        "result": quantity(v, str(a, "unit"), -1),
        "unit": str(a, "unit"),
        "SI": v.x,
      }
    }
    "linear" => {
      let matrix = rows(a, "matrix").map(v => vector(v))
      let b = vector(field(a, "b"))
      let x = linear(matrix, b)
      let mut residual = 0.0
      for i, row in matrix {
        let mut r = -b[i]
        for k, c in row {
          r += c * x[k]
        }
        residual = residual.max(r.abs())
      }
      { "x": x, "max_abs_residual": finite(residual) }
    }
    "root" => {
      let e = field(a, "expr")
      let mut lo = value(a, "lo")
      let mut hi = value(a, "hi")
      let v = root_eval(e, lo)
      demand(lo < hi && v * root_eval(e, hi) <= 0, "invalid bracket")
      if v == 0 {
        return { "x": lo, "residual": 0 }
      }
      for _ in 0..<85 {
        let x = lo * 0.5 + hi * 0.5
        let y = root_eval(e, x)
        if v * y > 0 {
          lo = x
        } else {
          hi = x
        }
      }
      { "x": hi, "residual": root_eval(e, hi) }
    }
    "interpolate" | "integrate" => {
      let xs = vector(field(a, "xs"))
      let ys = vector(field(a, "ys"))
      demand(
        xs.length() == ys.length() && xs.length() > 1,
        "paired samples required",
      )
      let x = if kind == "interpolate" { value(a, "x") } else { xs[0] }
      let mut area = 0.0
      let mut y : Double? = None
      for i in 1..<xs.length() {
        let dx = positive(xs[i] - xs[i - 1])
        area += dx * (ys[i] + ys[i - 1]) / 2
        if x >= xs[i - 1] && x <= xs[i] {
          y = Some(ys[i - 1] + (x - xs[i - 1]) / dx * (ys[i] - ys[i - 1]))
        }
      }
      demand(y is Some(_), "no extrapolation")
      if kind == "integrate" {
        { "integral": finite(area) }
      } else {
        { "y": finite(y.unwrap()) }
      }
    }
    "clearance" => clearance(a)
    "route" => route(a)
    "beam" => {
      let l = pos(a, "L")
      let w = nonneg(a, "w")
      let ei = pos(a, "E") * pos(a, "I")
      {
        "moment_Nm": w * l * l / 8,
        "reaction_N": w * l / 2,
        "deflection_m": finite(5 * w * l * l * l * l / (384 * ei)),
      }
    }
    "buckling" => {
      let kl = pos(a, "K") * pos(a, "L")
      {
        "elastic_euler_N": finite(
          9.869604401089358 * pos(a, "E") * pos(a, "I") / (kl * kl),
        ),
      }
    }
    "diaphragm" => {
      let f = pos(a, "force")
      let l = pos(a, "length")
      let d = pos(a, "chord_depth")
      {
        "simple_span_chord_N": f * l / (8 * d),
        "support_shear_N_per_m": f / (2 * d),
      }
    }
    "pipe" => pipe_flow(a)
    "heat" =>
      {
        "power_W": finite(
          pos(a, "mass_flow") * pos(a, "cp") * value(a, "delta_T"),
        ),
      }
    "shell" => {
      let e = pos(a, "efficiency")
      demand(e <= 1, "bad efficiency")
      {
        "thin_wall_m": pos(a, "pressure") *
        pos(a, "diameter") /
        (2 * pos(a, "stress") * e) +
        nonneg(a, "allowance"),
      }
    }
    "circuit" => {
      let pf = pos(a, "pf")
      let phases = value(a, "phases")
      demand((phases == 1 || phases == 3) && pf <= 1, "invalid pf or phases")
      let fac = if phases == 3 { 3.0.sqrt() } else { 2.0 }
      let i = pos(a, "current")
      let v = pos(a, "voltage")
      let r = pos(a, "length") *
        (
          nonneg(a, "R_per_m") * pf +
          nonneg(a, "X_per_m") * (1.0 - pf * pf).sqrt()
        ) *
        fac
      {
        "drop_V": i * r,
        "drop_pct": 100.0 * i * r / v,
        "same_pf_start_drop_V": number(a, "start_current", i) * r,
        "ampacity_margin_A": pos(a, "ampacity") * pos(a, "derating") - i,
      }
    }
    "settlement" => {
      let p = pos(a, "stress")
      {
        "normally_consolidated_m": pos(a, "height") *
        pos(a, "Cc") /
        (1.0 + nonneg(a, "e0")) *
        @math.log10(1.0 + nonneg(a, "increase") / p),
      }
    }
    "shoring" => {
      let phi = nonneg(a, "phi_deg")
      demand(phi < 90, "invalid phi")
      let s = @math.sin(phi * 0.017453292519943295)
      let k = (1.0 - s) / (1.0 + s)
      let h = pos(a, "height")
      let soil = pos(a, "gamma") * h * h * k / 2
      let q = nonneg(a, "surcharge") * h * k
      {
        "Ka": k,
        "active_N_per_m": soil + q,
        "base_moment_Nm_per_m": soil * h / 3 + q * h / 2,
      }
    }
    "channel" => {
      let w = pos(a, "width")
      let h = pos(a, "depth")
      let v = @math.pow(w * h / (w + 2.0 * h), 2.0 / 3) *
        pos(a, "slope").sqrt() /
        pos(a, "n")
      { "manning_m3_s": w * h * v, "velocity_m_s": v }
    }
    "compaction" => {
      let d = pos(a, "wet_density") / (1.0 + nonneg(a, "moisture"))
      let r = d / pos(a, "max_dry")
      { "dry": d, "fraction": r, "margin": r - pos(a, "target") }
    }
    "npv" => {
      let r = positive(1.0 + value(a, "rate"))
      let f = vector(field(a, "flows"))
      demand(!f.is_empty(), "missing cash flows")
      let mut total = 0.0
      for x in f.rev() {
        total = finite(total / r + x)
      }
      { "npv": total }
    }
    "balance" => {
      let inc = sum_vec(vector(field(a, "inputs")))
      let out = sum_vec(vector(field(a, "outputs")))
      { "in": inc, "out": out, "imbalance": finite(inc - out) }
    }
    "convergence" => {
      let f = value(a, "fine")
      let m = value(a, "medium")
      let c = value(a, "coarse")
      let r = pos(a, "ratio")
      demand(
        r > 1 &&
        (c - m) * (m - f) > 0 &&
        (c - m).abs() > (m - f).abs() &&
        f != 0,
        "need monotonic convergence and nonzero fine result",
      )
      let ratio = (c - m) / (m - f)
      let err = (f - m) / (ratio - 1)
      {
        "observed_order": @math.ln(ratio) / @math.ln(r),
        "richardson": finite(f + err),
        "GCI_fine_fraction": 1.25 * (err / f).abs(),
      }
    }
    "cpm" => schedule(a)
    _ => fail("unknown calculation; use study expressions or task tools")
  }
}
