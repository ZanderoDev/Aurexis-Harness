// Exponents of kg, m, s, A, K and currency. Absolute temperatures are
// converted separately to prevent accidental multiplication of offsets.

///|
struct Q {
  x : Double
  dim : Array[Int32]
}

///|
fn unit(
  x : Double,
  m : Int32,
  l : Int32,
  t : Int32,
  i : Int32,
  k : Int32,
  c : Int32,
) -> Q {
  { x, dim: [m, l, t, i, k, c], }
}

///|
fn scalar(x : Double) -> Q {
  unit(x, 0, 0, 0, 0, 0, 0)
}

///|
fn base(u : String) -> Q raise {
  match u {
    "" | "1" | "rad" => scalar(1)
    "%" => scalar(0.01)
    "deg" => scalar(0.017453292519943295)
    "USD" | "$" => unit(1, 0, 0, 0, 0, 0, 1)
    "K" | "deltaC" => unit(1, 0, 0, 0, 0, 1, 0)
    "deltaF" => unit(5.0 / 9, 0, 0, 0, 0, 1, 0)
    "A" => unit(1, 0, 0, 0, 1, 0, 0)
    "kg" => unit(1, 1, 0, 0, 0, 0, 0)
    "g" => unit(0.001, 1, 0, 0, 0, 0, 0)
    "lb" | "lbm" => unit(0.45359237, 1, 0, 0, 0, 0, 0)
    "t" => unit(1000, 1, 0, 0, 0, 0, 0)
    "m" => unit(1, 0, 1, 0, 0, 0, 0)
    "mm" => unit(0.001, 0, 1, 0, 0, 0, 0)
    "cm" => unit(0.01, 0, 1, 0, 0, 0, 0)
    "km" => unit(1000, 0, 1, 0, 0, 0, 0)
    "in" => unit(0.0254, 0, 1, 0, 0, 0, 0)
    "ft" => unit(0.3048, 0, 1, 0, 0, 0, 0)
    "yd" => unit(0.9144, 0, 1, 0, 0, 0, 0)
    "L" => unit(0.001, 0, 3, 0, 0, 0, 0)
    "gal" => unit(0.003785411784, 0, 3, 0, 0, 0, 0)
    "gpm" => unit(0.0000630901964, 0, 3, -1, 0, 0, 0)
    "cfm" => unit(0.0004719474432, 0, 3, -1, 0, 0, 0)
    "s" => unit(1, 0, 0, 1, 0, 0, 0)
    "min" => unit(60, 0, 0, 1, 0, 0, 0)
    "h" | "hr" => unit(3600, 0, 0, 1, 0, 0, 0)
    "day" => unit(86400, 0, 0, 1, 0, 0, 0)
    "Hz" => unit(1, 0, 0, -1, 0, 0, 0)
    "N" => unit(1, 1, 1, -2, 0, 0, 0)
    "kN" => unit(1000, 1, 1, -2, 0, 0, 0)
    "lbf" => unit(4.4482216152605, 1, 1, -2, 0, 0, 0)
    "kip" => unit(4448.2216152605, 1, 1, -2, 0, 0, 0)
    "Pa" => unit(1, 1, -1, -2, 0, 0, 0)
    "kPa" => unit(1000, 1, -1, -2, 0, 0, 0)
    "MPa" => unit(1.0e6, 1, -1, -2, 0, 0, 0)
    "GPa" => unit(1.0e9, 1, -1, -2, 0, 0, 0)
    "bar" => unit(1.0e5, 1, -1, -2, 0, 0, 0)
    "psi" => unit(6894.757293168, 1, -1, -2, 0, 0, 0)
    "ksi" => unit(6894757.293168, 1, -1, -2, 0, 0, 0)
    "psf" => unit(47.88025898033584, 1, -1, -2, 0, 0, 0)
    "J" => unit(1, 1, 2, -2, 0, 0, 0)
    "kJ" => unit(1000, 1, 2, -2, 0, 0, 0)
    "kWh" => unit(3.6e6, 1, 2, -2, 0, 0, 0)
    "W" | "VA" => unit(1, 1, 2, -3, 0, 0, 0)
    "kW" | "kVA" => unit(1000, 1, 2, -3, 0, 0, 0)
    "MW" | "MVA" => unit(1.0e6, 1, 2, -3, 0, 0, 0)
    "V" => unit(1, 1, 2, -3, -1, 0, 0)
    "kV" => unit(1000, 1, 2, -3, -1, 0, 0)
    "ohm" | "Ω" => unit(1, 1, 2, -3, -2, 0, 0)
    _ => fail("unknown unit \{u}")
  }
}

///|
fn Q::times(a : Q, b : Q, exp : Int32) -> Q raise {
  demand(
    exp.abs() <= 12 && !(b.x == 0 && exp < 0),
    "exponent or division by zero",
  )
  let dim = Array::makei(6, fn(i) { a.dim[i] + exp * b.dim[i] })
  demand(dim.iter().all(fn(x) { x.abs() <= 64 }), "dimension overflow")
  { x: finite(a.x * @math.pow(b.x, exp.to_double())), dim, }
}

///|
fn scale(s : String) -> Q raise {
  if s.is_empty() {
    return scalar(1)
  }
  let mut q = scalar(1)
  for ix, part in s.split("/").to_array() {
    for term in part.split("*") {
      let a = term.split("^").to_array()
      demand(a.length() <= 2 && !a[0].is_empty(), "unit syntax")
      let e = if a.length() == 1 { 1 } else { @string.parse_int(a[1]) }
      demand(e >= -12 && e <= 12, "unit exponent")
      q = q.times(base(a[0].to_owned()), if ix == 0 { e } else { -e })
    }
  }
  q
}

///|
fn Q::same(a : Q, b : Q) -> Unit raise {
  demand(a.dim == b.dim, "incompatible dimensions")
}

///|
fn convert(x : Double, src : String, dst : String) -> Double raise {
  if ["C", "F", "K"].contains(src) && ["C", "F", "K"].contains(dst) {
    let t = match src {
      "C" => x + 273.15
      "F" => (x - 32) * 5 / 9 + 273.15
      _ => x
    }
    return match dst {
      "C" => t - 273.15
      "F" => (t - 273.15) * 9 / 5 + 32
      _ => t
    }
  }
  let a = scale(src)
  let b = scale(dst)
  a.same(b)
  finite(x * a.x / b.x)
}

///|
fn eval_expr(j : Json, vars : Map[String, Q]) -> Q raise {
  match j {
    Number(_, ..) => scalar(num(j))
    String(s) =>
      match vars.get(s) {
        Some(q) => q
        None => fail("unknown variable \{s}")
      }
    Object(_) => {
      let u = scale(str(j, "unit"))
      { ..u, x: finite(value(j, "value") * u.x), }
    }
    Array(a) if a.length() >= 2 => {
      let op = string_of(a[0])
      let mut q = eval_expr(a[1], vars)
      if a.length() == 2 {
        if op == "abs" {
          return { ..q, x: q.x.abs(), }
        }
        if op == "sqrt" {
          demand(q.dim.iter().all(fn(p) { p % 2 == 0 }), "fractional dimension")
          return { x: finite(q.x.sqrt()), dim: q.dim.map(fn(p) { p / 2 }), }
        }
        q.same(scalar(1))
        let x = match op {
          "ln" => @math.ln(q.x)
          "log10" => @math.log10(q.x)
          "sin" => @math.sin(q.x)
          "cos" => @math.cos(q.x)
          "exp" => @math.exp(q.x)
          _ => fail("unknown unary operator")
        }
        return scalar(finite(x))
      }
      for i in 2..<a.length() {
        let r = eval_expr(a[i], vars)
        match op {
          "*" | "/" => q = q.times(r, if op == "*" { 1 } else { -1 })
          "^" => {
            r.same(scalar(0))
            demand(
              a.length() == 3 &&
              r.x.abs() <= 12 &&
              r.x == r.x.to_int().to_double(),
              "use small integer powers",
            )
            q = scalar(1).times(q, r.x.to_int())
          }
          _ => {
            q.same(r)
            let x = match op {
              "+" => q.x + r.x
              "-" => q.x - r.x
              "min" => q.x.min(r.x)
              "max" => q.x.max(r.x)
              _ => fail("unknown operator \{op}")
            }
            q = { ..q, x: finite(x), }
          }
        }
      }
      q
    }
    _ => fail("expected numeric expression")
  }
}
