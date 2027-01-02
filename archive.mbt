///|
fn unzip(data : String) -> Map[String, Json] raise {
  let m = unzip_raw(data, 48000000)
  demand(
    !m.is_empty(),
    "archive empty, bad CRC, encrypted, zip64, symlink or expansion too large",
  )
  let names : Map[String, Bool] = Map([])
  for name, _ in m {
    let k = name.to_lower()
    demand(
      safe_member(name) && !names.contains(k),
      "unsafe or colliding member \{name}",
    )
    names[k] = true
  }
  m
}

///|
fn zipped(m : Map[String, String]) -> String raise {
  let data = zip_raw(m)
  demand(!data.is_empty(), "archive encoder failed")
  let read = unzip(data)
  demand(m.length() == read.length(), "lost entry in archive")
  for k, b in m {
    demand(string_of(read[k]) == b, "archive round trip mismatch")
  }
  data
}

///|
fn xml(s : String) -> String {
  s
  .replace_all(old="&", new="&amp;")
  .replace_all(old="<", new="&lt;")
  .replace_all(old=">", new="&gt;")
  .replace_all(old="\"", new="&quot;")
  .replace_all(old="'", new="&apos;")
}

///|
fn decode_xml(s : String) -> String {
  s
  .replace_all(old="&lt;", new="<")
  .replace_all(old="&gt;", new=">")
  .replace_all(old="&quot;", new="\"")
  .replace_all(old="&apos;", new="'")
  .replace_all(old="&amp;", new="&")
}

///|
fn office_container(
  sheet : Bool,
  body : String,
  more : Map[String, String],
) -> String raise {
  let root = if sheet { "xl/workbook.xml" } else { "word/document.xml" }
  let kind = if sheet {
    "spreadsheetml.sheet"
  } else {
    "wordprocessingml.document"
  }
  let mut extra = ""
  let docrel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
  let pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
  if sheet {
    for k, _ in more {
      if k.has_suffix(".xml") {
        extra += "<Override PartName=\"/\{k}\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
      }
    }
  }
  more["[Content_Types].xml"] = enc(
    "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/\{root}\" ContentType=\"application/vnd.openxmlformats-officedocument.\{kind}.main+xml\"/>\{extra}</Types>",
  )
  more["_rels/.rels"] = enc(
    "<Relationships xmlns=\"\{pkg}\"><Relationship Id=\"rId1\" Type=\"\{docrel}/officeDocument\" Target=\"\{root}\"/></Relationships>",
  )
  more[root] = enc(body)
  zipped(more)
}

///|
fn docx(title : String, text : String) -> String raise {
  let b = StringBuilder()
  for i, line in (title + "\n" + text).split("\n").to_array() {
    let h = i == 0 || line.has_prefix("#")
    let style = if h {
      "<w:b/><w:color w:val=\"14465A\"/><w:sz w:val=\"32\"/>"
    } else {
      "<w:sz w:val=\"22\"/>"
    }
    let t = xml(line.to_owned())
    b.write_string(
      "<w:p><w:pPr><w:spacing w:after=\"120\"/></w:pPr><w:r><w:rPr>\{style}</w:rPr><w:t xml:space=\"preserve\">\{t}</w:t></w:r></w:p>",
    )
  }
  let parts = b.to_string()
  office_container(
    false,
    "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body>\{parts}<w:sectPr><w:pgSz w:w=\"12240\" w:h=\"15840\"/><w:pgMar w:top=\"1200\" w:right=\"1200\" w:bottom=\"1200\" w:left=\"1200\"/></w:sectPr></w:body></w:document>",
    {},
  )
}

///|
fn col_name(n : Int32) -> String {
  let abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
  let i = n % 26
  (if n < 26 { "" } else { col_name(n / 26 - 1) }) + abc[i:i + 1].to_owned()
}

///|
fn workbook(sheets : Array[Json]) -> String raise {
  demand(!sheets.is_empty() && sheets.length() <= 60, "need 1..60 sheets")
  let more : Map[String, String] = Map([])
  let ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
  let rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
  let names : Map[String, Bool] = Map([])
  let mut refs = ""
  let mut index = ""
  for k, s in sheets {
    let name = required(s, "name")
    demand(
      !name.contains_any(chars="[]:*?/\\") &&
      name.length() <= 31 &&
      !names.contains(name.to_lower()),
      "invalid worksheet name",
    )
    names[name.to_lower()] = true
    let n = k + 1
    index += "<sheet name=\"\{xml(name)}\" sheetId=\"\{n}\" r:id=\"rId\{n}\"/>"
    refs += "<Relationship Id=\"rId\{n}\" Type=\"\{rel}/worksheet\" Target=\"worksheets/sheet\{n}.xml\"/>"
    let out = StringBuilder()
    let mut cols = 0
    let formula = formula_env(s)
    for r, line in rows(s, "rows") {
      let rn = r + 1
      out.write_string("<row r=\"\{rn}\">")
      let cells = list(line)
      cols = cols.max(cells.length())
      demand(cols <= 16384 && rn <= 1048576, "sheet out of bounds")
      for c, cell in cells {
        let id = col_name(c) + rn.to_string()
        let inner = match cell {
          Number(_, ..) => "<v>\{num(cell)}</v>"
          Object(_) if field(cell, "number") != @json.null => {
            let x = @string.parse_double(required(cell, "number"))
            "<v>\{finite(x)}</v>"
          }
          Object(_) => {
            let f = required(cell, "formula").trim_start(chars="=").to_owned()
            demand(
              !f.contains("[") && !f.contains("#REF!") && !f.is_empty(),
              "bad formula",
            )
            let cache = "<v>\{formula.ref_value(id)}</v>" catch {
                SpreadsheetRequired => ""
                e => raise e
              }
            "<f>\{xml(f)}</f>" + cache
          }
          Null => continue
          String(t) => {
            demand(t.length() <= 32767, "cell too long")
            out.write_string(
              "<c r=\"\{id}\" t=\"inlineStr\"><is><t xml:space=\"preserve\">\{xml(t)}</t></is></c>",
            )
            continue
          }
          _ => fail("bad worksheet cell")
        }
        out.write_string("<c r=\"\{id}\">\{inner}</c>")
      }
      out.write_string("</row>")
    }
    demand(cols > 0, "empty worksheet")
    let data = out.to_string()
    more["xl/worksheets/sheet\{n}.xml"] = enc(
      "<worksheet xmlns=\"\{ns}\"><sheetViews><sheetView workbookViewId=\"0\"><pane ySplit=\"1\" topLeftCell=\"A2\" activePane=\"bottomLeft\" state=\"frozen\"/></sheetView></sheetViews><cols><col min=\"1\" max=\"\{cols}\" width=\"25\" customWidth=\"1\"/></cols><sheetData>\{data}</sheetData></worksheet>",
    )
  }
  more["xl/_rels/workbook.xml.rels"] = enc(
    "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">\{refs}</Relationships>",
  )
  office_container(
    true,
    "<workbook xmlns=\"\{ns}\" xmlns:r=\"\{rel}\"><sheets>\{index}</sheets><calcPr fullCalcOnLoad=\"1\"/></workbook>",
    more,
  )
}
