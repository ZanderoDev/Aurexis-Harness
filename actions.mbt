///|
fn Job::image(j : Job, mime : String, data : String, source : Json) -> String {
  if j.images.length() < 3 && data.length() <= 5000000 {
    j.image_index.push(source)
    j.images.push({
      "type": "image_url",
      "image_url": { "url": "data:" + mime + ";base64," + data },
    })
    return "attachment \{j.images.length()}"
  }
  "omitted due to image limits. Request a smaller crop or fewer images."
}

///|
fn request_file(j : Job, a : Json, cb : (Json) -> Unit) -> Unit raise {
  let path = absolute(j.wd, required(a, "path"))
  j.read(path, fn(f) {
    if !flag(f, "ok") || flag(f, "truncated") {
      cb(
        bad(
          "read failed or >10 MB; use task tools to extract a subset: " +
          str(f, "error"),
        ),
      )
      return
    }
    let data = str(f, "content_b64")
    let saved_name = str(a, "as")
    if saved_name != "" {
      if !is_id(saved_name) ||
        (j.blobs.length() >= 12 && !j.blobs.contains(saved_name)) {
        cb(bad("up to 12 saved files"))
        return
      }
      j.blobs[saved_name] = data
    }
    let kind = ext(path)
    if ["jpeg", "jpg", "pdf", "png", "webp", "gif", "bmp"].contains(kind) &&
      !flag(a, "metadata_only") {
      pixels(data, kind == "pdf", a, fn(info, img) {
        if img != "" {
          let label = j.image("image/jpeg", img, {
            "path": path,
            "page": field(info, "page"),
            "crop": field(info, "crop"),
            "zoom": field(info, "zoom"),
            "sha256": digest(data),
          })
          obj(info)["path"] = Json::string(path)
          obj(info)["image_at_capture"] = Json::string(label)
        }
        cb(info)
      })
    } else {
      let preview = if flag(a, "metadata_only") {
        Json::empty_object()
      } else {
        preview_file(path, data, a) catch {
          e => bad(e.to_string())
        }
      }
      cb({
        "path": path,
        "size": bin_size(data),
        "sha256": digest(data),
        "preview": preview,
      })
    }
  })
}

///|
fn register_paths(j : Job, a : Json) -> Json raise {
  let instruction = str(j.task, "instruction")
  let proposed = j.targets.copy()
  for v in rows(a, "paths") {
    let raw = string_of(v)
    let path = absolute(j.wd, raw)
    let basename = path.split("/").to_array().last().unwrap_or("").to_owned()
    let quote = str(a, "basis")
    let exact = instruction.contains(path)
    let path_re = @string.Regex::Regex("/[A-Za-z0-9_./+\\-]+")
    for hit in path_re.find(instruction) {
      let before = hit.before().to_owned()
      if !before.is_empty() {
        let last = before[before.length() - 1].to_int()
        if (last >= 48 && last <= 57) ||
          (last >= 65 && last <= 90) ||
          (last >= 97 && last <= 122) ||
          last == 95 ||
          last == 46 {
          continue
        }
      }
      let candidate = hit.content().to_owned().trim_end(chars=".").to_owned()
      demand(
        exact || !candidate.has_suffix("/" + basename) || candidate == path,
        "conflicting literal output path " + candidate,
      )
    }
    demand(
      exact ||
      instruction.contains(basename) ||
      (
        !quote.is_empty() &&
        (
          instruction.contains(quote) ||
          j.observations
          .keys()
          .any(fn(k) { quote.length() >= 12 && k.has_prefix(quote[:12]) })
        )
      ),
      "cite a verbatim instruction fragment or observation for output directory",
    )
    demand(
      proposed.length() < 80 || proposed.contains(path),
      "too many declared targets",
    )
    proposed[path] = if exact {
      "literal"
    } else if quote != "" {
      clip(quote, 220)
    } else {
      "relative filename"
    }
  }
  for v in rows(a, "withdraw") {
    let path = absolute(j.wd, string_of(v))
    demand(
      !j.drafts.contains(path) && !j.verified.contains(path),
      "cannot drop published target",
    )
    proposed.remove(path)
  }
  j.targets.clear()
  for p, q in proposed {
    j.targets[p] = q
  }
  { "targets": j.targets }
}

///|
fn act(j : Job, a : Json, cb : (Json) -> Unit) -> Unit raise {
  let op = required(a, "op")
  match op {
    "declare" => cb(register_paths(j, a))
    "exec" => {
      let cmd = required(a, "command")
      demand(
        cmd.length() < 300000 &&
        !shell_paths(cmd).split("\n").any(fn(p) { reserved_path(p.to_owned()) }),
        "only authorized project assets and calculations",
      )
      j.exec(cmd, intv(a, "seconds", 120), cb)
    }
    "read" => request_file(j, a, cb)
    "search" => cb(tool_search(j, str(a, "query"), intv(a, "offset", 0)))
    "mcp" => use_tool(j, a, cb)
    "study" => study(j, a, cb)
    "inspect" => {
      let id = str(a, "id")
      cb({ "spec": j.specs.get(id), "active": j.studies.get(id) })
    }
    "calc" => cb(compute(a))
    "publish" => {
      let files = rows(a, "files")
      demand(!files.is_empty(), "no files provided")
      publish(j, prepare(j, files, j.studies), 0, cb)
    }
    "restore" => {
      let path = absolute(j.wd, required(a, "path"))
      guard j.drafts.get(path) is Some(d) else { fail("no draft") }
      publish(j, prepare(j, [d.source], j.studies), 0, cb)
    }
    "inventory" => {
      let path = absolute(j.wd, required(a, "path"))
      let command = "find " +
        shell(path) +
        " -maxdepth 7 \\( -name .git -o -name tests -o -name verifier -o -name artifacts -o -name node_modules -o -name .venv \\) -prune -o -type f -printf '%TY-%Tm-%Td %s %p\\n' | LC_ALL=C sort -r | head -n 400"
      j.exec(command, 40, cb)
    }
    "adopt" => {
      let path = absolute(j.wd, required(a, "path"))
      demand(
        j.targets.contains(path) && !j.drafts.contains(path),
        "must declare an external file first; cannot override a linked draft",
      )
      j.verify(path, "", rows(a, "required_members"), fn(r) {
        if flag(r, "ok") {
          j.verified[path] = str(r, "sha256")
        }
        cb(r)
      })
    }
    "audit" => audit_all(j, j.targets.keys().to_array(), 0, cb)
    "finish" => {
      let summary = required(a, "summary")
      demand(!j.targets.is_empty(), "deliverable path required")
      demand(
        j.blocked.is_empty(),
        "some studies have no feasible solution; revise or explicitly mark partial",
      )
      audit_all(j, j.targets.keys().to_array(), 0, fn(r) {
        if flag(r, "ok") {
          j.summary = summary
          j.end("")
        } else {
          cb(r)
        }
      })
    }
    "partial" => {
      let reason = required(a, "reason")
      j.summary = str(a, "summary")
      j.end(reason)
    }
    _ => fail("unknown op " + op)
  }
}

///|
fn advance(j : Job, actions : Array[Json], i : Int32) -> Unit {
  if j.ended {
    return
  }
  if i == actions.length() {
    later(1, fn() { think(j) })
    return
  }
  let a = actions[i]
  let op = str(a, "op")
  let seen = j.observations.length()
  let count = j.verified.length()
  let next = fn(r : Json) {
    if j.ended {
      return
    }
    if (op == "exec" || op == "inventory") && str(r, "type") == "result" {
      obj(r).remove("id")
    }
    j.observe(op, r)
    let failed = field(r, "error") != @json.null ||
      ((op == "exec" || op == "inventory") && !ok_exit(r)) ||
      field(r, "rejected") != @json.null
    let signature = digest(enc(r.stringify()))
    if signature == j.last {
      j.repeats += 1
    } else {
      j.repeats = 0
    }
    j.last = signature
    if failed {
      j.failures += 1
    } else {
      j.failures = 0
    }
    if !failed &&
      (
        j.verified.length() > count ||
        (
          seen != j.observations.length() &&
          ["read", "mcp", "study", "calc", "publish", "exec"].contains(op)
        )
      ) {
      j.stalled = 0
    } else {
      j.stalled += 1
    }
    j.log(
      "turn \{j.turns} \{op} ok=\{!failed} files=\{j.verified.length()}/\{j.targets.length()} remaining=\{j.left().to_int()}",
    )
    later(1, fn() {
      advance(j, actions, if failed { actions.length() } else { i + 1 })
    })
  }
  act(j, a, next) catch {
    e => next(bad(e.to_string()))
  }
}

///|
// The pinned SDK exposes ParseError variants. Match only their tags so
// duplicate keys and invalid input never appear in logs or repair prompts.
#warnings("-alert_visibility")
fn parse_plan(raw : String) -> Result[Json, String] {
  let text = raw.trim().to_owned()
  let json = if text.has_prefix("\u0060\u0060\u0060") &&
    text.has_suffix("\u0060\u0060\u0060") &&
    text.length() > 7 {
    let s = text[3:text.length() - 3].trim()
    s.strip_prefix("json").unwrap_or(s).trim().to_owned()
  } else {
    text
  }
  let plan = @json.parse(json, reject_duplicate_keys=true) catch {
    DuplicateKey(_, _) => return Err("duplicate_key")
    InvalidEof => return Err("unexpected_eof")
    DepthLimitExceeded => return Err("depth_limit")
    _ => return Err("invalid_json")
  }
  guard plan is Object(fields) else { return Err("expected_object") }
  if !fields.contains("actions") {
    return Err(
      if fields.contains("op") {
        "bare_op"
      } else {
        "missing_actions"
      },
    )
  }
  guard field(plan, "actions") is Array(actions) else {
    return Err("expected_actions_array")
  }
  if actions.is_empty() {
    return Err("empty_actions")
  }
  if actions.length() > 10 {
    return Err("too_many_actions")
  }
  for i, action in actions {
    if str(action, "op").trim().is_empty() {
      return Err("invalid_op_at_\{i}")
    }
  }
  Ok(plan)
}

///|
fn decide(j : Job, raw : String) -> Unit {
  let plan = match parse_plan(raw) {
    Ok(plan) => plan
    Err(code) => {
      reject_reply(j, "format", code)
      return
    }
  }
  j.retries = 0
  let actions = rows(plan, "actions")
  if field(plan, "pin") is Array(ids) {
    if !pin_sources(j.pinned, j.hist, ids) {
      j.observe(
        "pin",
        bad(
          "Unknown observation or more than six pins. Previous list retained.",
        ),
      )
    }
  }
  for k, v in obj(field(plan, "remember")) {
    if is_id(k) && (j.notes.contains(k) || j.notes.length() < 60) {
      j.notes[k] = clip(string_of(v), 1100)
    }
  }
  if str(plan, "checkpoint") != "" {
    j.summary = clip(str(plan, "checkpoint"), 4000)
  }
  advance(j, actions, 0)
}
