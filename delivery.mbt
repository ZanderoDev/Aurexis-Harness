// Each template consumes named values from one or more engineering studies.
// A variable is expanded once. A string cannot introduce structure or another token.

///|
struct Draft {
  path : String
  data : String
  sum : String
  depends : Map[String, String]
  source : Json
}

///|
fn binding(
  token : String,
  studies : Map[String, Json],
  deps : Map[String, String],
) -> String raise {
  let a = token.split(":").to_array()
  demand(
    a.length() == 2 || a.length() == 3,
    "expected {{study:choice}} or {{study:case:variable}}",
  )
  let id = a[0].to_owned()
  guard studies.get(id) is Some(report) else { fail("study missing \{id}") }
  demand(
    flag(report, "feasible_local"),
    "study \{id} still violates hard constraints",
  )
  deps[id] = digest(enc(report.stringify()))
  if a.length() == 2 && a[1] == "choice" {
    return str(report, "choice")
  }
  if a.length() == 3 {
    for sc in rows(report, "cases") {
      if str(sc, "case") == a[1].to_owned() {
        return required(field(sc, "values"), a[2].to_owned())
      }
    }
  }
  fail("unknown emitted value \{token}")
}

///|
fn expand(
  s : String,
  studies : Map[String, Json],
  deps : Map[String, String],
) -> String raise {
  let b = StringBuilder()
  let re = @string.Regex::Regex(
    "\\{\\{[ \\t]*([A-Za-z0-9_.:\\-]+)[ \\t]*\\}\\}",
  )
  let mut rest = s[:]
  while re.execute(rest) is Some(m) {
    b.write_string(m.before().to_owned())
    b.write_string(binding(m.group(1).unwrap_or("").to_owned(), studies, deps))
    rest = m.after()
  }
  b.write_string(rest.to_owned())
  b.to_string()
}

///|
fn substitute(
  j : Json,
  studies : Map[String, Json],
  deps : Map[String, String],
) -> Json raise {
  match j {
    String(s) if s.contains("{{") => Json::string(expand(s, studies, deps))
    Array(a) => Json::array(a.map(v => substitute(v, studies, deps)))
    Object(m) if m.length() == 1 && m.contains("bind") =>
      Json::number(
        finite(
          @string.parse_double(binding(required(j, "bind"), studies, deps)),
        ),
      )
    Object(m) => {
      let result : Map[String, Json] = Map([])
      for k, v in m {
        result[k] = if k == "path" || k == "from" {
          v
        } else {
          substitute(v, studies, deps)
        }
      }
      Json::object(result)
    }
    _ => j
  }
}

///|
fn check_bytes(path : String, b : String, expected : Array[Json]) -> Unit raise {
  demand(bin_size(b) > 0, "empty deliverable")
  match ext(path) {
    "zip" | "docx" | "xlsx" | "pptx" | "xlsm" => {
      let archive = unzip(b)
      for x in expected {
        demand(archive.contains(string_of(x)), "missing member " + string_of(x))
      }
      let root = match ext(path) {
        "docx" => "word/document.xml"
        "xlsx" | "xlsm" => "xl/workbook.xml"
        "pptx" => "ppt/presentation.xml"
        _ => ""
      }
      if root != "" {
        demand(
          archive.contains(root) && archive.contains("[Content_Types].xml"),
          "incomplete Office package",
        )
      }
      for name, part in archive {
        if name.has_prefix("xl/worksheets/") && name.has_suffix(".xml") {
          let sheet = dec(string_of(part))
          demand(
            !sheet.contains("#REF!") &&
            !sheet.contains("#DIV/0!") &&
            !sheet.contains(" t=\"e\""),
            "sheet error in " + name,
          )
        }
      }
    }
    "pdf" =>
      demand(
        b.has_prefix("JVBERi") && dec(b).contains("%%EOF"),
        "invalid PDF envelope",
      )
    "png" => demand(b.has_prefix("iVBORw0KGgo"), "invalid PNG signature")
    "json" => ignore(@json.parse(dec(b), reject_duplicate_keys=true))
    "ifc" =>
      demand(
        dec(b).contains("ISO-10303-21;") && dec(b).contains("END-ISO-10303-21;"),
        "invalid STEP envelope",
      )
    "dxf" => demand(dec(b).trim().has_suffix("EOF"), "missing DXF EOF")
    _ => ()
  }
}

///|
fn render(a : Json, blobs : Map[String, String], depth : Int32) -> String raise {
  demand(depth <= 3, "archive nesting limit")
  let path = required(a, "path")
  let text = str(a, "text")
  let title = str(a, "title")
  let data = match ext(path) {
    _ if str(a, "from") != "" => {
      let key = required(a, "from")
      guard blobs.get(key) is Some(b) else { fail("first read file as \{key}") }
      b
    }
    "zip" => {
      let members : Map[String, String] = Map([])
      for entry_name in rows(a, "members") {
        let name = required(entry_name, "path")
        demand(
          safe_member(name) && !members.contains(name),
          "unsafe or repeated archive member",
        )
        members[name] = render(entry_name, blobs, depth + 1)
      }
      zipped(members)
    }
    "docx" => docx(title, required(a, "text"))
    "xlsx" => workbook(rows(a, "sheets"))
    "pdf" =>
      if rows(a, "shapes").is_empty() {
        memo(title, required(a, "text"))
      } else {
        drawing(a, true)
      }
    "png" => drawing(a, false)
    "dxf" if !rows(a, "shapes").is_empty() => enc(dxf(a))
    "ifc" if !rows(a, "boxes").is_empty() => enc(ifc(a))
    _ => enc(text)
  }
  check_bytes(path, data, rows(a, "required_members"))
  data
}

///|
fn make_draft(
  a : Json,
  wd : String,
  studies : Map[String, Json],
  blobs : Map[String, String],
) -> Draft raise {
  let path = absolute(wd, required(a, "path"))
  let deps : Map[String, String] = Map([])
  let data = render(substitute(a, studies, deps), blobs, 0)
  { path, data, sum: digest(data), depends: deps, source: a, }
}

///|
fn preview_file(path : String, b : String, a : Json) -> Json raise {
  let kind = ext(path)
  if ["docx", "xlsx", "xlsm", "zip", "pptx"].contains(kind) {
    let m = unzip(b)
    let mut details = ""
    let mut formula_count = 0
    let lines : Array[String] = []
    let entry_name = str(a, "member")
    for name, part in m {
      lines.push(name)
      if name == entry_name ||
        (
          entry_name == "" &&
          name.has_suffix(".xml") &&
          (
            name == "word/document.xml" ||
            name.has_prefix("xl/worksheets/") ||
            name == "xl/sharedStrings.xml" ||
            name == "xl/workbook.xml" ||
            name.has_prefix("ppt/slides/")
          )
        ) {
        let raw = dec(string_of(part))
        if name.has_prefix("xl/worksheets/") {
          formula_count += raw.split("<f>").count() - 1
        }
        if details.length() < 500000 {
          let s = if name == "word/document.xml" ||
            name == "xl/sharedStrings.xml" {
            decode_xml(
              @string.Regex::Regex("<[^>]+>")
              .replace_by(raw, fn(_) { " " })
              .to_owned(),
            )
          } else {
            raw
          }
          details += "\n" + name + "\n" + s
        }
      }
    }
    let start = intv(a, "offset", 0).clamp(min=0, max=details.length())
    return {
      "members": lines,
      "formulas": formula_count,
      "excerpt": clip(details[start:].to_owned(), 15000),
    }
  }
  let t = dec(b)
  let start = intv(a, "offset", 0).clamp(min=0, max=t.length())
  let end = (start + 16000).min(t.length())
  {
    "length": t.length(),
    "text": clean(t[start:end].to_owned()),
    "next_offset": end,
  }
}
