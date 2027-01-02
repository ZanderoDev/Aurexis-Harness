// All JSON from the evaluator, task and model crosses this boundary as data.

///|
fn parse(s : String) -> Json {
  @json.parse(s, reject_duplicate_keys=true) catch {
    _ => @json.null
  }
}

///|
fn obj(j : Json) -> Map[String, Json] {
  match j {
    Object(m) => m
    _ => {}
  }
}

///|
fn list(j : Json) -> Array[Json] {
  match j {
    Array(a) => a
    _ => []
  }
}

///|
fn field(j : Json, key : String) -> Json {
  obj(j).get(key).unwrap_or(@json.null)
}

///|
fn string_of(j : Json) -> String {
  match j {
    String(s) => s
    _ => ""
  }
}

///|
fn str(j : Json, k : String) -> String {
  string_of(field(j, k))
}

///|
fn rows(j : Json, k : String) -> Array[Json] {
  list(field(j, k))
}

///|
fn flag(j : Json, k : String) -> Bool {
  field(j, k) == Json::boolean(true)
}

///|
fn num(j : Json) -> Double raise {
  match j {
    Number(x, ..) if x.is_finite() => x
    _ => fail("finite number required")
  }
}

///|
fn value(j : Json, k : String) -> Double raise {
  num(field(j, k)) catch {
    _ => fail("missing or nonfinite \{k}")
  }
}

///|
fn number(j : Json, k : String, d : Double) -> Double {
  num(field(j, k)) catch {
    _ => d
  }
}

///|
fn intv(j : Json, k : String, d : Int32) -> Int32 {
  number(j, k, d.to_double()).max(-2147483647.0).min(2147483647.0).to_int()
}

///|
fn required(j : Json, k : String) -> String raise {
  let s = str(j, k)
  guard !s.trim().is_empty() && !s.contains_char('\u0000') else {
    fail("invalid \{k}")
  }
  s
}

///|
fn demand(b : Bool, s : String) -> Unit raise {
  if !b {
    fail(s)
  }
}

///|
fn positive(x : Double) -> Double raise {
  demand(x > 0.0 && x.is_finite(), "expected positive value")
  x
}

///|
fn finite(x : Double) -> Double raise {
  demand(x.is_finite(), "non-finite result")
  x
}

///|
fn clip(s : String, n : Int32) -> String {
  if s.length() <= n {
    s
  } else {
    clean(
      s[:n * 3 / 4].to_owned() +
      "\n[…omitted…]\n" +
      s[s.length() - n / 4:].to_owned(),
    )
  }
}

///|
fn shell(s : String) -> String {
  "'" + s.replace_all(old="'", new="'\\''") + "'"
}

///|
fn safe_member(path : String) -> Bool {
  !path.is_empty() &&
  !path.has_prefix("/") &&
  path.length() <= 1024 &&
  !path.contains_any(chars="\\\r\n\t\u0000") &&
  path
  .split("/")
  .all(fn(p) {
    p != "." && p != ".." && !p.is_empty() && byte_len(p.to_owned()) <= 255
  })
}

///|
// Check literal operands. The sandbox is responsible for enforcing isolation.
extern "js" fn reserved_path(path : String) -> Bool =
  #| p=>/^\/(?:tests|verifier|proc|opt\/harness)(?:\/|$)/.test(p)||/(?:^|\/)\.git(?:\/|$)/.test(p)

///|
extern "js" fn shell_paths(cmd : String) -> String =
  #| cmd=>cmd.replace(/\\\n/g,'').split(/[\s"'\x60=;|&<>(){},:]+/).map(s=>require('node:path').posix.normalize(s)).join("\n")

///|
fn absolute(wd : String, p : String) -> String raise {
  let rel = p.strip_prefix("./").unwrap_or(p[:]).to_owned()
  let path = if rel.has_prefix("/") {
    rel
  } else if wd == "/" {
    "/" + rel
  } else {
    wd + "/" + rel
  }
  demand(
    path.has_prefix("/") &&
    safe_member(path[1:].to_owned()) &&
    !reserved_path(path) &&
    byte_len(path) <= 1024,
    "unsafe path",
  )
  path
}

///|
fn ext(path : String) -> String {
  path.split(".").to_array().last().unwrap_or("").to_owned().to_lower()
}

///|
fn index_of(s : String) -> Int32 {
  @string.parse_int(s) catch {
    _ => -1
  }
}

///|
fn bad(reason : String) -> Json {
  { "error": reason }
}

///|
fn ok_exit(j : Json) -> Bool {
  intv(j, "exit_code", -1) == 0 &&
  !flag(j, "timed_out") &&
  !flag(j, "truncated") &&
  field(j, "ok") != Json::boolean(false)
}

///|
extern "js" fn env(key : String) -> String = "(k) => process.env[k] || ''"

///|
extern "js" fn byte_len(s : String) -> Int32 = "s => Buffer.byteLength(s)"

///|
extern "js" fn clean(s : String) -> String = "s => s.toWellFormed()"

///|
extern "js" fn enc(s : String) -> String = "s => Buffer.from(s).toString('base64')"

///|
extern "js" fn dec(s : String) -> String = "s => Buffer.from(s,'base64').toString('utf8')"

///|
extern "js" fn bin_size(s : String) -> Int32 = "s => Buffer.from(s,'base64').length"

///|
extern "js" fn digest(s : String) -> String = "s => require('node:crypto').createHash('sha256').update(Buffer.from(s,'base64')).digest('hex')"

///|
extern "js" fn now() -> Double = "() => performance.now()/1000"

///|
extern "js" fn later(ms : Int32, cb : () -> Unit) -> Unit = "(ms,f) => { setTimeout(f,ms) }"

///|
extern "js" fn fixed(x : Double, places : Int32) -> String = "(x,p) => x.toFixed(p)"

///|
extern "js" fn is_id(s : String) -> Bool =
  #| s => /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/.test(s)
