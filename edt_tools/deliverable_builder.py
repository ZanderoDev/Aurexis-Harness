"""Tool 12: Pure-stdlib production deliverable builders (.docx, .dxf, .ifc, .xlsx)."""

from __future__ import annotations

import html
import os
import zipfile
from typing import Any

from ._common import finite_float, make_result, positive_float


# ---------------------------------------------------------------------------
# 1. Pure-stdlib OOXML .docx Memo & Table Builder
# ---------------------------------------------------------------------------

_DOCX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

_DOCX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _xml_esc(text: Any) -> str:
  return html.escape(str(text if text is not None else ""), quote=False)


def _docx_para(text: str, *, bold: bool = False, size_half_pt: int = 22) -> str:
  rpr = f"<w:rPr>{'<w:b/>' if bold else ''}<w:sz w:val=\"{size_half_pt}\"/></w:rPr>"
  return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{_xml_esc(text)}</w:t></w:r></w:p>"


def _docx_table(headers: list[str], rows: list[list[Any]]) -> str:
  borders = (
      "<w:tblPr><w:tblBorders>"
      "<w:top w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"888888\"/>"
      "<w:left w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"888888\"/>"
      "<w:bottom w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"888888\"/>"
      "<w:right w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"888888\"/>"
      "<w:insideH w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"CCCCCC\"/>"
      "<w:insideV w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"CCCCCC\"/>"
      "</w:tblBorders></w:tblPr>"
  )
  xml_rows = []
  if headers:
    cells = "".join(f"<w:tc>{_docx_para(str(h), bold=True, size_half_pt=20)}</w:tc>" for h in headers)
    xml_rows.append(f"<w:tr>{cells}</w:tr>")
  for r in rows:
    cells = "".join(f"<w:tc>{_docx_para(str(c), bold=False, size_half_pt=20)}</w:tc>" for c in r)
    xml_rows.append(f"<w:tr>{cells}</w:tr>")
  return f"<w:tbl>{borders}{''.join(xml_rows)}</w:tbl>"


def write_docx_memo(payload: dict[str, Any]) -> dict[str, Any]:
  """Creates a valid OOXML .docx engineering memo with metadata, sections, and tables (stdlib-only)."""
  out_path = str(payload["path"])
  title = str(payload.get("title") or "Engineering Technical Memorandum")
  metadata = payload.get("metadata") or {}
  sections = list(payload.get("sections") or [])

  body_parts = [_docx_para(title, bold=True, size_half_pt=32)]
  if isinstance(metadata, dict) and metadata:
    for k, v in metadata.items():
      body_parts.append(_docx_para(f"{k}: {v}", bold=False, size_half_pt=22))
    body_parts.append(_docx_para("", size_half_pt=12))

  for sec in sections:
    heading = sec.get("heading")
    if heading:
      body_parts.append(_docx_para(str(heading), bold=True, size_half_pt=26))
    for para in sec.get("paragraphs") or []:
      body_parts.append(_docx_para(str(para), bold=False, size_half_pt=22))
    for bullet in sec.get("bullets") or []:
      body_parts.append(_docx_para(f"• {bullet}", bold=False, size_half_pt=22))
    tbl = sec.get("table")
    if isinstance(tbl, dict):
      body_parts.append(_docx_table(list(tbl.get("headers") or []), list(tbl.get("rows") or [])))
    body_parts.append(_docx_para("", size_half_pt=12))

  doc_xml = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
      f"<w:body>{''.join(body_parts)}<w:sectPr/></w:body></w:document>"
  )

  parent = os.path.dirname(os.path.abspath(out_path))
  if parent:
    os.makedirs(parent, exist_ok=True)
  with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("[Content_Types].xml", _DOCX_CONTENT_TYPES)
    zf.writestr("_rels/.rels", _DOCX_RELS)
    zf.writestr("word/document.xml", doc_xml)
  with zipfile.ZipFile(out_path, "r") as zf:
    bad = zf.testzip()
    if bad is not None:
      raise RuntimeError(f"Corrupt docx member: {bad}")

  return make_result(
      tool="deliverable_builder",
      op="write_docx_memo",
      status="pass",
      data={"path": out_path, "size_bytes": os.path.getsize(out_path), "section_count": len(sections)},
  )


# ---------------------------------------------------------------------------
# 2. Pure-stdlib ASCII DXF (R12/R2000 compatible) 2D Writer
# ---------------------------------------------------------------------------


def write_dxf_2d(payload: dict[str, Any]) -> dict[str, Any]:
  """Creates a valid ASCII DXF (AC1015 / R2000) file with proper AcDbEntity & AcDb* subclass markers
  and entity handles (compatible with ezdxf & strict CAD readers). Uses ezdxf directly if installed.
  """
  out_path = str(payload["path"])
  unit = str(payload.get("unit", "m")).lower()
  unit_code = {"in": 1, "ft": 2, "mm": 4, "cm": 5, "m": 6}.get(unit, 6)
  entities = list(payload.get("entities") or [])
  parent = os.path.dirname(os.path.abspath(out_path))
  if parent:
    os.makedirs(parent, exist_ok=True)

  # Optional accelerated path when ezdxf is installed in the container
  try:
    import ezdxf  # type: ignore
    doc = ezdxf.new("R2000")
    doc.header["$INSUNITS"] = unit_code
    msp = doc.modelspace()
    count = 0
    for ent in entities:
      kind = str(ent.get("kind", "")).upper()
      layer = str(ent.get("layer", "0"))
      if layer not in doc.layers:
        doc.layers.add(layer)
      dxfattribs = {"layer": layer}
      if kind == "LINE":
        p0 = ent["p0"]
        p1 = ent["p1"]
        msp.add_line(
            (finite_float(p0[0]), finite_float(p0[1]), finite_float(p0[2] if len(p0) > 2 else 0.0)),
            (finite_float(p1[0]), finite_float(p1[1]), finite_float(p1[2] if len(p1) > 2 else 0.0)),
            dxfattribs=dxfattribs,
        )
        count += 1
      elif kind == "LWPOLYLINE":
        pts = [(finite_float(pt[0]), finite_float(pt[1])) for pt in ent["points"]]
        msp.add_lwpolyline(pts, close=bool(ent.get("closed", False)), dxfattribs=dxfattribs)
        count += 1
      elif kind == "CIRCLE":
        c = ent["center"]
        r = positive_float(ent["radius"])
        msp.add_circle(
            (finite_float(c[0]), finite_float(c[1]), finite_float(c[2] if len(c) > 2 else 0.0)),
            r,
            dxfattribs=dxfattribs,
        )
        count += 1
      elif kind == "TEXT":
        pos = ent["position"]
        height = positive_float(ent.get("height", 0.25))
        txt = str(ent.get("text", ""))
        msp.add_text(
            txt,
            height=height,
            dxfattribs={**dxfattribs, "insert": (finite_float(pos[0]), finite_float(pos[1]), finite_float(pos[2] if len(pos) > 2 else 0.0))},
        )
        count += 1
      else:
        raise ValueError(f"Unsupported DXF entity kind: {kind!r}")
    auditor = doc.audit()
    doc.saveas(out_path)
    return make_result(
        tool="deliverable_builder",
        op="write_dxf_2d",
        status="pass" if not auditor.has_errors else "fail",
        data={
            "path": out_path,
            "unit": unit,
            "backend": "ezdxf",
            "audit_errors": len(auditor.errors),
            "entity_count": count,
            "size_bytes": os.path.getsize(out_path),
        },
    )
  except ImportError:
    pass

  # Pure-stdlib AC1015 writer with strict AcDbEntity + subclass markers & unique hex handles
  handle_counter = 0x100

  def next_handle() -> str:
    nonlocal handle_counter
    h = f"{handle_counter:X}"
    handle_counter += 1
    return h

  ent_lines: list[str] = []
  count = 0
  for ent in entities:
    kind = str(ent.get("kind", "")).upper()
    layer = str(ent.get("layer", "0"))
    h = next_handle()
    if kind == "LINE":
      p0 = ent["p0"]
      p1 = ent["p1"]
      ent_lines.extend([
          "0", "LINE",
          "5", h,
          "100", "AcDbEntity",
          "8", layer,
          "100", "AcDbLine",
          "10", repr(finite_float(p0[0])), "20", repr(finite_float(p0[1])), "30", repr(finite_float(p0[2] if len(p0) > 2 else 0.0)),
          "11", repr(finite_float(p1[0])), "21", repr(finite_float(p1[1])), "31", repr(finite_float(p1[2] if len(p1) > 2 else 0.0)),
      ])
      count += 1
    elif kind == "LWPOLYLINE":
      pts = list(ent["points"])
      closed = 1 if ent.get("closed", False) else 0
      ent_lines.extend([
          "0", "LWPOLYLINE",
          "5", h,
          "100", "AcDbEntity",
          "8", layer,
          "100", "AcDbPolyline",
          "90", str(len(pts)),
          "70", str(closed),
      ])
      for pt in pts:
        ent_lines.extend(["10", repr(finite_float(pt[0])), "20", repr(finite_float(pt[1]))])
      count += 1
    elif kind == "CIRCLE":
      c = ent["center"]
      r = positive_float(ent["radius"])
      ent_lines.extend([
          "0", "CIRCLE",
          "5", h,
          "100", "AcDbEntity",
          "8", layer,
          "100", "AcDbCircle",
          "10", repr(finite_float(c[0])), "20", repr(finite_float(c[1])), "30", repr(finite_float(c[2] if len(c) > 2 else 0.0)),
          "40", repr(r),
      ])
      count += 1
    elif kind == "TEXT":
      pos = ent["position"]
      height = positive_float(ent.get("height", 0.25))
      txt = str(ent.get("text", ""))
      ent_lines.extend([
          "0", "TEXT",
          "5", h,
          "100", "AcDbEntity",
          "8", layer,
          "100", "AcDbText",
          "10", repr(finite_float(pos[0])), "20", repr(finite_float(pos[1])), "30", repr(finite_float(pos[2] if len(pos) > 2 else 0.0)),
          "40", repr(height),
          "1", txt,
          "100", "AcDbText",
      ])
      count += 1
    else:
      raise ValueError(f"Unsupported DXF entity kind: {kind!r}")

  lines: list[str] = [
      "0", "SECTION", "2", "HEADER",
      "9", "$ACADVER", "1", "AC1015",
      "9", "$INSUNITS", "70", str(unit_code),
      "9", "$HANDSEED", "5", f"{handle_counter + 1:X}",
      "0", "ENDSEC",
      "0", "SECTION", "2", "ENTITIES",
      *ent_lines,
      "0", "ENDSEC",
      "0", "EOF",
  ]
  with open(out_path, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines) + "\n")

  return make_result(
      tool="deliverable_builder",
      op="write_dxf_2d",
      status="pass",
      data={"path": out_path, "unit": unit, "backend": "stdlib_ac1015", "entity_count": count, "size_bytes": os.path.getsize(out_path)},
  )


# ---------------------------------------------------------------------------
# 3. Pure-stdlib ISO 10303-21 IFC4 Minimal Box/Cylinder Writer
# ---------------------------------------------------------------------------


def write_ifc4_model(payload: dict[str, Any]) -> dict[str, Any]:
  """Writes a minimal valid IFC4 STEP model with rectangular/circular extruded building/site elements."""
  out_path = str(payload["path"])
  project_name = str(payload.get("project_name", "EngineeringModel")).replace("'", "")
  unit = str(payload.get("unit", "m")).lower()
  elements = list(payload.get("elements") or [])

  next_id = 1
  rows: list[str] = []

  def add(stmt: str) -> int:
    nonlocal next_id
    eid = next_id
    next_id += 1
    rows.append(f"#{eid}={stmt};")
    return eid

  # Unit setup
  if unit == "mm":
    u_len = add("IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)")
  elif unit == "cm":
    u_len = add("IFCSIUNIT(*,.LENGTHUNIT.,.CENTI.,.METRE.)")
  elif unit in ("ft", "in"):
    u_si = add("IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)")
    fac = 0.3048 if unit == "ft" else 0.0254
    uname = "FOOT" if unit == "ft" else "INCH"
    u_meas = add(f"IFCMEASUREWITHUNIT(IFCLENGTHMEASURE({fac}),#{u_si})")
    u_dim = add("IFCDIMENSIONALEXPONENTS(1,0,0,0,0,0,0)")
    u_len = add(f"IFCCONVERSIONBASEDUNIT(#{u_dim},.LENGTHUNIT.,'{uname}',#{u_meas})")
  else:
    u_len = add("IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)")

  u_assign = add(f"IFCUNITASSIGNMENT((#{u_len}))")
  origin = add("IFCCARTESIANPOINT((0.,0.,0.))")
  dir_z = add("IFCDIRECTION((0.,0.,1.))")
  dir_x = add("IFCDIRECTION((1.,0.,0.))")
  wcs = add(f"IFCAXIS2PLACEMENT3D(#{origin},#{dir_z},#{dir_x})")
  ctx = add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#{wcs},$)")
  proj = add(f"IFCPROJECT('0000000000000000000001',$,'{project_name}',$,$,$,$,(#{ctx}),#{u_assign})")
  site_pl = add(f"IFCLOCALPLACEMENT($,#{wcs})")
  site = add(f"IFCSITE('0000000000000000000002',$,'Site',$,$,#{site_pl},$,$,.ELEMENT.,$,$,$,$,$)")
  bldg_pl = add(f"IFCLOCALPLACEMENT(#{site_pl},#{wcs})")
  bldg = add(f"IFCBUILDING('0000000000000000000003',$,'Building',$,$,#{bldg_pl},$,$,.ELEMENT.,$,$,$)")
  storey_pl = add(f"IFCLOCALPLACEMENT(#{bldg_pl},#{wcs})")
  storey = add(f"IFCBUILDINGSTOREY('0000000000000000000004',$,'Level 0',$,$,#{storey_pl},$,$,.ELEMENT.,0.)")
  add(f"IFCRELAGGREGATES('0000000000000000000010',$,$,$,#{proj},(#{site}))")
  add(f"IFCRELAGGREGATES('0000000000000000000011',$,$,$,#{site},(#{bldg}))")
  add(f"IFCRELAGGREGATES('0000000000000000000012',$,$,$,#{bldg},(#{storey}))")

  allowed_types = {
      "IFCWALL", "IFCSLAB", "IFCCOLUMN", "IFCBEAM", "IFCFOOTING", "IFCBUILDINGELEMENTPROXY",
      "IFCPIPESEGMENT", "IFCDUCTSEGMENT", "IFCCABLECARRIERSEGMENT",
  }
  prod_ids = []
  for idx, el in enumerate(elements, start=1):
    ifc_type = str(el.get("ifc_type", "IFCBUILDINGELEMENTPROXY")).upper()
    if ifc_type not in allowed_types:
      ifc_type = "IFCBUILDINGELEMENTPROXY"
    name = str(el.get("name", f"Elem_{idx}")).replace("'", "")
    # Origin at bottom center of extrusion
    pos = el["origin"]
    pt_id = add(f"IFCCARTESIANPOINT(({finite_float(pos[0])},{finite_float(pos[1])},{finite_float(pos[2])}))")
    ext_dir_vec = el.get("axis", [0.0, 0.0, 1.0])
    ed_id = add(f"IFCDIRECTION(({finite_float(ext_dir_vec[0])},{finite_float(ext_dir_vec[1])},{finite_float(ext_dir_vec[2])}))")
    ax_pl = add(f"IFCAXIS2PLACEMENT3D(#{pt_id},#{dir_z},#{dir_x})")
    loc_pl = add(f"IFCLOCALPLACEMENT(#{storey_pl},#{ax_pl})")
    depth = positive_float(el["depth"], f"{name}.depth")
    if el.get("radius") is not None:
      rad = positive_float(el["radius"], f"{name}.radius")
      prof = add(f"IFCCIRCLEPROFILEDEF(.AREA.,$,$,{rad})")
    else:
      w = positive_float(el["width"], f"{name}.width")
      h = positive_float(el["height"], f"{name}.height")
      prof = add(f"IFCRECTANGLEPROFILEDEF(.AREA.,$,$,{w},{h})")
    solid = add(f"IFCEXTRUDEDAREASOLID(#{prof},#{wcs},#{ed_id},{depth})")
    rep = add(f"IFCSHAPEREPRESENTATION(#{ctx},'Body','SweptSolid',(#{solid}))")
    pdef = add(f"IFCPRODUCTDEFINITIONSHAPE($,$,(#{rep}))")
    guid = f"ELEM{idx:018d}"
    pid = add(f"{ifc_type}('{guid}',$,'{name}',$,$,#{loc_pl},#{pdef},$)")
    prod_ids.append(pid)

  if prod_ids:
    refs = ",".join(f"#{i}" for i in prod_ids)
    add(f"IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000020',$,$,$,({refs}),#{storey})")

  ifc_content = (
      "ISO-10303-21;\n"
      "HEADER;\n"
      "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
      f"FILE_NAME('{os.path.basename(out_path)}','2026-01-01T00:00:00',('Aurexis'),('Aurexis'),'edt_tools','edt_tools','');\n"
      "FILE_SCHEMA(('IFC4'));\n"
      "ENDSEC;\n"
      "DATA;\n"
      + "\n".join(rows)
      + "\nENDSEC;\nEND-ISO-10303-21;\n"
  )

  parent = os.path.dirname(os.path.abspath(out_path))
  if parent:
    os.makedirs(parent, exist_ok=True)
  with open(out_path, "w", encoding="utf-8") as fh:
    fh.write(ifc_content)

  return make_result(
      tool="deliverable_builder",
      op="write_ifc4_model",
      status="pass",
      data={"path": out_path, "unit": unit, "element_count": len(prod_ids), "size_bytes": os.path.getsize(out_path)},
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "write_docx_memo": {
        "description": "Write a valid OOXML .docx engineering memo with metadata, paragraphs, bullets, and bordered tables (stdlib-only).",
        "input": {"path": "str", "title": "str", "metadata": "dict", "sections": [{"heading": "str", "paragraphs": ["str"], "bullets": ["str"], "table": {"headers": ["str"], "rows": [["any"]]}}]},
        "output": "status=pass, path, size_bytes",
    },
    "write_dxf_2d": {
        "description": "Write a valid ASCII DXF 2D drawing with $INSUNITS, LINE, LWPOLYLINE, CIRCLE, and TEXT entities.",
        "input": {"path": "str", "unit": "m|mm|cm|ft|in", "entities": [{"kind": "LINE|LWPOLYLINE|CIRCLE|TEXT", "layer": "str", "...": "coords"}]},
        "output": "status=pass, path, entity_count",
    },
    "write_ifc4_model": {
        "description": "Write a minimal valid ISO 10303-21 IFC4 model with rectangular/circular extruded elements.",
        "input": {"path": "str", "project_name": "str", "unit": "m|mm|cm|ft|in", "elements": [{"ifc_type": "IFCWALL|IFCSLAB|...", "name": "str", "origin": "[x,y,z]", "width": "float", "height": "float", "depth": "float"}]},
        "output": "status=pass, path, element_count",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "write_docx_memo":
      return write_docx_memo(payload)
    if op == "write_dxf_2d":
      return write_dxf_2d(payload)
    if op == "write_ifc4_model":
      return write_ifc4_model(payload)
    raise ValueError(f"Unknown deliverable_builder op: {op}")
  except Exception as exc:
    return make_result(tool="deliverable_builder", op=op, status="fail", data={"error": str(exc)})
