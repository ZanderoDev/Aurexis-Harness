"""Tool 3: Cross-document corpus search, revision tracker, and evidence extractor."""

from __future__ import annotations

import csv
import email
import hashlib
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any

from ._common import make_result

SKIP_DIRS = {
    ".git", "__pycache__", ".edt", "node_modules", ".venv",
    "tests", "verifier", "graders", "artifacts", "reference_solutions",
}
REV_RE = re.compile(
    r"\b(?:rev(?:ision)?|addendum|issue|release|superseded|errata|amendment)"
    r"[\s.:#_-]*([A-Za-z0-9._-]+)",
    re.I,
)
DATE_RE = re.compile(
    r"\b(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]20\d{2})\b"
)


def _sha256(path: str) -> str:
  h = hashlib.sha256()
  with open(path, "rb") as fh:
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
      h.update(chunk)
  return h.hexdigest()


def _extract_pdf_pages(path: str) -> tuple[list[tuple[str, str]], bool]:
  """Returns ([(loc, text), ...], requires_view_image)."""
  try:
    import pypdf  # type: ignore
    reader = pypdf.PdfReader(path)
    out = []
    nonempty = 0
    for idx, page in enumerate(reader.pages, start=1):
      txt = (page.extract_text() or "").strip()
      if txt:
        nonempty += 1
        out.append((f"page {idx}", txt))
    return out, (len(reader.pages) > 0 and nonempty == 0)
  except Exception:
    return [], True


def _extract_xlsx_text(path: str) -> list[tuple[str, str]]:
  out: list[tuple[str, str]] = []
  ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
  try:
    with zipfile.ZipFile(path, "r") as zf:
      shared: list[str] = []
      if "xl/sharedStrings.xml" in zf.namelist():
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        for si in root.findall("s:si", ns):
          shared.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
      wb = ET.fromstring(zf.read("xl/workbook.xml"))
      rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
      rel_map = {r.get("Id"): r.get("Target", "") for r in rels_xml}
      r_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
      for sheet in wb.findall("s:sheets/s:sheet", ns):
        name = sheet.get("name") or "Sheet"
        target = rel_map.get(sheet.get(r_attr), "")
        if not target:
          continue
        full = target.lstrip("/") if target.startswith("/") else f"xl/{target.lstrip('./')}"
        if full not in zf.namelist():
          continue
        sroot = ET.fromstring(zf.read(full))
        lines = []
        for row in sroot.findall("s:sheetData/s:row", ns):
          row_vals = []
          for c in row.findall("s:c", ns):
            v = c.find("s:v", ns)
            if v is None or v.text is None:
              continue
            if c.get("t") == "s":
              idx = int(v.text)
              val = shared[idx] if 0 <= idx < len(shared) else v.text
            else:
              val = v.text
            row_vals.append(f"{c.get('r','')}={val}")
          if row_vals:
            lines.append(" | ".join(row_vals))
        if lines:
          out.append((f"sheet:{name}", "\n".join(lines)))
  except Exception:
    pass
  return out


def _read_text_segments(path: str) -> tuple[list[tuple[str, str]], bool]:
  ext = os.path.splitext(path)[1].lower()
  if ext == ".pdf":
    return _extract_pdf_pages(path)
  if ext in (".xlsx", ".xlsm"):
    return _extract_xlsx_text(path), False
  if ext == ".docx":
    try:
      with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" in zf.namelist():
          raw = zf.read("word/document.xml").decode("utf-8", "replace")
          txt = re.sub(r"<[^>]+>", " ", raw)
          return [("docx", re.sub(r"\s+", " ", txt).strip())], False
    except Exception:
      return [], True
  if ext == ".eml":
    try:
      with open(path, "rb") as fh:
        msg = email.message_from_binary_file(fh)
      hdr = f"Subject: {msg.get('Subject','')} | From: {msg.get('From','')} | Date: {msg.get('Date','')}"
      parts = [hdr]
      if msg.is_multipart():
        for part in msg.walk():
          if part.get_content_type() == "text/plain":
            raw_p = part.get_payload(decode=True) or b""
            parts.append(raw_p.decode("utf-8", "replace"))
      else:
        raw_p = msg.get_payload(decode=True) or b""
        parts.append(raw_p.decode("utf-8", "replace"))
      return [("email", "\n".join(parts))], False
    except Exception:
      return [], True
  if ext in (".csv", ".txt", ".md", ".json", ".yaml", ".yml", ".py", ".inp", ".dat", ".ifc", ".dxf", ".xml", ".html"):
    try:
      with open(path, "rb") as fh:
        raw = fh.read(2 * 1024 * 1024)
      if b"\x00" in raw[:4096]:
        return [], True
      return [("text", raw.decode("utf-8", "replace"))], False
    except Exception:
      return [], True
  return [], True


def search_corpus(payload: dict[str, Any]) -> dict[str, Any]:
  query = str(payload.get("query") or "").strip()
  if not query:
    return make_result(tool="project_indexer", op="search", status="fail", data={"error": "query is required"})
  roots = payload.get("roots") or [payload.get("root") or "."]
  if isinstance(roots, str):
    roots = [roots]
  max_matches = max(1, min(100, int(payload.get("max_matches", 25))))
  regex_mode = bool(payload.get("regex", False))
  exts_filter = {str(e).lower() for e in (payload.get("extensions") or []) if str(e).strip()}

  try:
    pattern = re.compile(query if regex_mode else re.escape(query), re.IGNORECASE)
  except re.error as exc:
    return make_result(tool="project_indexer", op="search", status="fail", data={"error": f"invalid regex: {exc}"})

  matches = []
  unreadable = []
  scanned = 0

  for root in roots:
    if not os.path.isdir(root):
      continue
    for base, dirs, names in os.walk(root):
      dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
      for name in sorted(names):
        path = os.path.join(base, name)
        ext = os.path.splitext(name)[1].lower()
        if exts_filter and ext not in exts_filter:
          continue
        scanned += 1
        segments, needs_visual = _read_text_segments(path)
        if needs_visual:
          unreadable.append({"file": path, "requires_view_image": ext in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")})
        for loc, text in segments:
          for m in pattern.finditer(text):
            start = max(0, m.start() - 140)
            end = min(len(text), m.end() + 180)
            snippet = re.sub(r"\s+", " ", text[start:end]).strip()
            matches.append({
                "file": path,
                "loc": loc,
                "snippet": snippet,
                "revision_tokens": sorted(set(REV_RE.findall(name + " " + snippet)))[:5],
                "date_tokens": sorted(set(DATE_RE.findall(name + " " + snippet)))[:5],
            })
            if len(matches) >= max_matches:
              break
          if len(matches) >= max_matches:
            break
        if len(matches) >= max_matches:
          break

  status = "pass" if matches else ("indeterminate" if unreadable else "pass")
  return make_result(
      tool="project_indexer",
      op="search",
      status=status,
      data={
          "query": query,
          "files_scanned": scanned,
          "match_count": len(matches),
          "matches": matches,
          "unreadable_or_visual_files": unreadable[:30],
      },
      validity_warnings=(
          ["Some PDF/binary files had no extractable text; inspect them via view_image."]
          if unreadable
          else []
      ),
  )


def revision_timeline(payload: dict[str, Any]) -> dict[str, Any]:
  """Summarizes files containing revision/addendum/date tokens to help resolve supersession."""
  roots = payload.get("roots") or [payload.get("root") or "."]
  if isinstance(roots, str):
    roots = [roots]
  records = []
  for root in roots:
    if not os.path.isdir(root):
      continue
    for base, dirs, names in os.walk(root):
      dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
      for name in sorted(names):
        path = os.path.join(base, name)
        revs = sorted(set(REV_RE.findall(name)))
        dates = sorted(set(DATE_RE.findall(name)))
        if revs or dates or os.path.splitext(name)[1].lower() == ".eml":
          records.append({
              "file": path,
              "extension": os.path.splitext(name)[1].lower(),
              "size": os.path.getsize(path),
              "sha256": _sha256(path) if os.path.getsize(path) <= 20_000_000 else "large",
              "revision_tokens": revs,
              "date_tokens": dates,
          })
  records.sort(key=lambda r: (r["date_tokens"][-1] if r["date_tokens"] else "", r["file"]))
  return make_result(
      tool="project_indexer",
      op="revision_timeline",
      status="pass",
      data={"count": len(records), "records": records},
      assumptions=["Ordering by filename date/revision tokens is heuristic; verify authority inside document text."],
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "search": {
        "description": "Search across project files (PDF text, XLSX, DOCX, EML, CSV, TXT, IFC/DXF) with exact file/page/sheet citations and visual-PDF flags.",
        "input": {"query": "str", "roots": "list[str] or root: str", "regex": "optional bool", "extensions": "optional list[str]", "max_matches": "optional int"},
        "output": "status=pass|indeterminate, matches=[{file, loc, snippet, ...}], unreadable_or_visual_files",
    },
    "revision_timeline": {
        "description": "List project files with revision/addendum/date metadata and SHA-256 digests to check supersession.",
        "input": {"roots": "list[str] or root: str"},
        "output": "status=pass, records=[{file, sha256, revision_tokens, date_tokens}]",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  if op == "search":
    return search_corpus(payload)
  if op == "revision_timeline":
    return revision_timeline(payload)
  raise ValueError(f"Unknown project_indexer op: {op}")
