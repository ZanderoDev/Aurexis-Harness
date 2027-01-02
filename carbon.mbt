// Retain references, never model-generated substitutions for observations.
// Resolve the whole update before releasing the old references.

///|
fn pin_sources(
  pins : Array[Json],
  history : Array[Json],
  ids : Array[Json],
) -> Bool {
  if ids.length() > 6 {
    return false
  }
  let selected : Array[Json] = []
  for id in ids {
    let key = string_of(id)
    if key.length() != 12 {
      return false
    }
    let mut found = false
    for pool in [pins, history] {
      for h in pool {
        if str(h, "observation") == key {
          if !selected.contains(h) {
            selected.push(h)
          }
          found = true
          break
        }
      }
      if found {
        break
      }
    }
    if !found {
      return false
    }
  }
  pins.clear()
  pins.append(selected)
  true
}

///|
fn excerpt(h : Json, limit : Int32) -> Json {
  let raw = str(h, "result")
  let short = clip(raw, limit)
  let value = parse(short)
  {
    "action": str(h, "action"),
    "observation": str(h, "observation"),
    "result": if value == @json.null {
      Json::string(short)
    } else {
      value
    },
    "excerpt": raw.length() > limit || short.contains("[…omitted…]"),
  }
}

///|
fn bounded_limit(raw : String, default_value : Int32, ceiling : Int32) -> Int32 {
  let n = index_of(raw)
  if n > 0 {
    n.min(ceiling)
  } else {
    default_value
  }
}

///|
fn phase(j : Job, turns_left : Int32, tokens_left : Int32) -> String {
  let prev = str(j.hist.last().unwrap_or(@json.null), "action")
  if turns_left <= 1 || tokens_left <= 4096 || j.left() <= j.reserve * 2 {
    "close"
  } else if prev == "format" || prev == "incomplete" {
    "split"
  } else if j.failures > 0 ||
    j.repeats >= 2 ||
    j.stalled >= 7 ||
    !j.blocked.is_empty() {
    "repair"
  } else if !j.images.is_empty() {
    "visual"
  } else if !j.targets.is_empty() && j.targets.length() == j.verified.length() {
    "review"
  } else if ["read", "calc", "study", "inspect"].contains(prev) ||
    !j.studies.is_empty() {
    "design"
  } else if ["inventory", "search"].contains(prev) {
    "locate"
  } else {
    "work"
  }
}

///|
fn focus(stage : String) -> String {
  match stage {
    "close" =>
      "Use this turn to deliver and finish, or report partial with the exact gaps. No new exploration."
    "split" =>
      "Correct the last error. Return exactly one small action inside {\"actions\":[{\"op\":\"...\"}]}. Replace the placeholder with a real operation and supply its fields. No prose, bare op or Markdown. Prior images expired. Read a needed image again before relying on it."
    "repair" =>
      "Address the first failed requirement or repeated result. Change the method, preserve verified work and recheck the affected outputs."
    "visual" =>
      "Resolve the controlling visual detail against its page and crop. Record evidence now. Attachments expire after this decision."
    "review" =>
      "Check for omitted deliverables and unresolved assumptions. Verify the limiting case and consistency of actual files. Finish promptly when complete."
    "design" =>
      "Check the worst case, units and source, then bind the accepted values into outstanding files."
    "locate" =>
      "Select the smallest targeted reads or tool calls to identify the governing inputs."
    _ =>
      "Advance the most consequential open requirement. Deliver a usable baseline as soon as supported."
  }
}

///|
fn effort_for(stage : String, override_level : String) -> String {
  if ["low", "medium", "high"].contains(override_level) {
    return override_level
  }
  match stage {
    "locate" | "close" => "low"
    "visual" | "design" | "review" | "repair" => "high"
    _ => "medium"
  }
}

///|
fn model_leaf(name : String) -> String {
  name.split("/").to_array().last().unwrap_or("").to_owned()
}

///|
fn request_body(
  name : String,
  msgs : Array[Json],
  level : String,
  remaining : Int32,
  stream~ : Bool = false,
) -> Json {
  let req : Json = {
    "model": name,
    "messages": msgs,
    "max_tokens": remaining.min(32768),
    "stream": stream,
  }
  if stream {
    obj(req)["stream_options"] = { "include_usage": true }
  }
  let leaf = model_leaf(name)
  if leaf == "gpt-6.3-astra" ||
    leaf.has_prefix("gemini-") ||
    leaf.has_prefix("claude-") {
    obj(req)["reasoning_effort"] = Json::string(level)
  }
  req
}
