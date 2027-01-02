// Compute local numeric formula caches from source cells. No eval or macros.
// Unsupported expressions must be left to a task spreadsheet application.

///|
suberror Recalculate {
  SpreadsheetRequired
}

///|
struct Formula {
  text : String
  mut at : Int32
  cells : Map[String, Json]
  cache : Map[String, Double]
  visiting : Map[String, Bool]
}

///|
fn Formula::take(f : Formula, s : String) -> Bool {
  if f.text[f.at:].has_prefix(s) {
    f.at += s.length()
    true
  } else {
    false
  }
}

///|
fn Formula::token(f : Formula) -> String raise {
  let start = f.at
  while f.at < f.text.length() {
    let c = f.text[f.at].to_int()
    if (c >= 48 && c <= 57) || c == 46 || (c >= 65 && c <= 90) {
      f.at += 1
    } else {
      break
    }
  }
  demand(f.at > start, "expected cell, function or decimal")
  f.text[start:f.at].to_owned()
}

///|
fn cell_xy(s : String) -> (Int32, Int32) raise {
  let mut i = 0
  let mut col = 0
  while i < s.length() && s[i].to_int() >= 65 && s[i].to_int() <= 90 {
    col = col * 26 + s[i].to_int() - 64
    i += 1
    demand(i <= 3, "invalid column")
  }
  let r = @string.parse_int(s[i:])
  demand(i > 0 && r >= 1 && r <= 1048576 && col <= 16384, "bad cell address")
  (col - 1, r)
}

///|
fn Formula::ref_value(f : Formula, id : String) -> Double raise {
  if f.cache.get(id) is Some(x) {
    return x
  }
  demand(
    !f.visiting.contains(id) && f.visiting.length() < 96,
    "circular or deep reference " + id,
  )
  guard f.cells.get(id) is Some(c) else { fail("missing numeric cell " + id) }
  f.visiting[id] = true
  defer f.visiting.remove(id)
  let x = match c {
    Number(_, ..) => num(c)
    Object(_) if str(c, "number") != "" =>
      @string.parse_double(str(c, "number"))
    Object(_) => {
      let expr = required(c, "formula")
        .trim_start(chars="=")
        .to_owned()
        .replace_all(old=" ", new="")
        .replace_all(old="$", new="")
        .to_upper()
      demand(
        expr.length() <= 2048 && !expr.contains("!") && !expr.contains("["),
        "use task app for complex formulas",
      )
      let inner = { ..f, text: expr, at: 0, }
      let r = inner.expression(0, 0)
      demand(inner.at == expr.length(), "unsupported formula " + expr)
      r
    }
    _ => fail("non-numeric reference " + id)
  }
  f.cache[id] = finite(x)
  x
}

///|
fn Formula::expression(
  f : Formula,
  min_prec : Int32,
  depth : Int32,
) -> Double raise {
  demand(depth < 64, "deep expression")
  let mut x = if f.take("(") {
    let y = f.expression(0, depth + 1)
    demand(f.take(")"), "missing right parenthesis")
    y
  } else if f.take("-") {
    -f.expression(4, depth + 1)
  } else {
    let t = f.token()
    if f.take("(") {
      if !["SUM", "AVERAGE", "MIN", "MAX"].contains(t) {
        raise SpreadsheetRequired
      }
      let (a, r) = cell_xy(f.token())
      demand(f.take(":"), "use a single rectangular range")
      let (b, s) = cell_xy(f.token())
      demand(
        f.take(")") &&
        b >= a &&
        s >= r &&
        (s - r + 1).to_double() * (b - a + 1).to_double() <= 100000,
        "bad range",
      )
      let mut sum = 0.0
      let mut count = 0
      let mut low = 0.0
      let mut high = 0.0
      for i in a..<(b + 1) {
        for j in r..<(s + 1) {
          let id = col_name(i) + j.to_string()
          match f.cells.get(id) {
            None | Some(Null) | Some(String(_)) => continue
            _ => ()
          }
          let v = f.ref_value(id)
          sum += v
          low = if count == 0 { v } else { low.min(v) }
          high = if count == 0 { v } else { high.max(v) }
          count += 1
        }
      }
      match t {
        "SUM" => sum
        "MAX" => high
        "MIN" => low
        "AVERAGE" => {
          if count == 0 {
            raise SpreadsheetRequired
          }
          sum / count.to_double()
        }
        _ => fail("unsupported formula function")
      }
    } else if t[0].to_int() >= 65 {
      f.ref_value(t)
    } else {
      @string.parse_double(t)
    }
  }
  while f.at < f.text.length() {
    let op = f.text[f.at:f.at + 1].to_owned()
    let prec = match op {
      "+" | "-" => 1
      "*" | "/" => 2
      "^" => 3
      _ => break
    }
    if prec < min_prec {
      break
    }
    f.at += 1
    let v = f.expression(prec + 1, depth + 1)
    x = match op {
      "+" => x + v
      "-" => x - v
      "*" => x * v
      "/" => x / v
      _ => @math.pow(x, v)
    }
  }
  finite(x)
}

///|
fn formula_env(s : Json) -> Formula {
  let cells : Map[String, Json] = Map([])
  for i, row in rows(s, "rows") {
    for k, v in list(row) {
      cells[col_name(k) + (i + 1).to_string()] = v
    }
  }
  { text: "", at: 0, cells, cache: Map([]), visiting: Map([]), }
}
