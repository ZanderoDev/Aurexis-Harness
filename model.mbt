// The only network client. Proxy, credentials and model identity are provided
// by the evaluator. Errors returned by HTTP are never logged verbatim.

///|
extern "js" fn declared_model() -> String =
  #| ()=>require('node:fs').readFileSync(require('node:path').join(__dirname,'submission.yaml'),'utf8').match(/^model_api:\s*([^\s#]+)/m)?.[1]||''

///|
extern "js" fn chat(
  url : String,
  key : String,
  body : String,
  c : Abort,
  timeout : Int32,
  cb : (Int32, String) -> Unit,
) -> Unit =
  #| (...args)=>require('./gateway.cjs').chat(...args)

///|
fn messages(
  j : Job,
  stage : String,
  turns_left : Int32,
  tokens_left : Int32,
) -> Array[Json] {
  let system : Json = {
    "type": "text",
    "text": guidance + "\n\n" + kernel_help,
  }
  let assignment : Json = {
    "instruction": str(j.task, "instruction"),
    "workdir": j.wd,
    "limits": field(j.task, "limits"),
    "mcp_names": clip(j.tools.keys().to_array().join(", "), 12000),
  }
  let task : Json = { "type": "text", "text": assignment.stringify() }
  // Optional cross-family comparison uses its own manifest. Carbon caches
  // shared prefixes implicitly and never receives a cache_control field.
  if model_leaf(env("MODEL_NAME")).has_prefix("claude-") {
    obj(system)["cache_control"] = { "type": "ephemeral" }
    obj(task)["cache_control"] = { "type": "ephemeral" }
  }
  let recent : Array[Json] = []
  let mut left = 96000
  let pins = j.pinned.map(fn(h) { excerpt(h, 8000) })
  for pin in pins {
    left -= pin.stringify().length()
  }
  for i = j.hist.length() - 1; i >= 0; i = i - 1 {
    if left < 500 {
      break
    }
    let h = j.hist[i]
    if j.pinned.contains(h) {
      continue
    }
    let item = excerpt(
      h,
      left.min(if recent.length() < 5 { 20000 } else { 2800 }),
    )
    recent.push(item)
    left -= item.stringify().length()
  }
  recent.rev_in_place()
  let missing = j.targets
    .keys()
    .filter(fn(p) { !j.verified.contains(p) })
    .to_array()
  let mut control = focus(stage)
  if j.retries > 0 {
    control += " The previous call failed. Keep evidence notes brief and return one small, complete action. Do not attempt a full document in this turn."
  }
  if stage == "visual" && j.verified.is_empty() {
    control += " Record only decisive dimensions now. Start a usable baseline with the available evidence before requesting further crops unless a required input is missing."
  }
  let ctx : Json = {
    "pinned": pins,
    "observations": recent,
    "image_index": j.image_index,
    "notes": j.notes,
    "checkpoint": j.summary,
    "saved": j.blobs.keys().to_array(),
    "studies": clip(@json.to_json(j.studies).stringify(), 24000),
    "pending_studies": j.blocked,
    "declared": j.targets,
    "verified_sha256": j.verified,
    "missing_files": missing,
    "turn": j.turns,
    "calls_including_this": turns_left,
    "seconds_left": j.left().to_int(),
    "seconds_reserved": j.reserve.to_int(),
    "elapsed": (now() - j.start).to_int(),
    "output_tokens_left": tokens_left,
    "phase": stage,
    "control": control,
  }
  let parts : Array[Json] = [task]
  parts.append(j.images)
  parts.push({ "type": "text", "text": ctx.stringify() })
  [
    { "role": "system", "content": [system] },
    { "role": "user", "content": parts },
  ]
}

///|
fn count_token(u : Json, key : String) -> Double {
  let x = number(u, key, 0)
  if x >= 0 && x <= 9007199254740991.0 && @math.floor(x) == x {
    x
  } else {
    0
  }
}

///|
fn retry_delay(status : Int32, attempt : Int32, retry_ms : Int32) -> Int32 {
  if status == 429 {
    (15000 * (1 << attempt)).max(retry_ms)
  } else {
    1000 * (1 << attempt)
  }
}

///|
fn retryable(status : Int32, diag : Json) -> Bool {
  let code = str(diag, "code").to_lower()
  if [
      "invalid_api_key", "invalid_request_error", "insufficient_quota", "insufficient_balance",
      "model_not_found", "context_length_exceeded", "unsupported_parameter", "invalid_max_tokens",
      "missing_required_field", "invalid_json", "content_policy_violation", "auth_rate_limited",
    ].contains(code) {
    return false
  }
  let effective = if status == 200 {
    intv(diag, "upstream_status", 200)
  } else {
    status
  }
  effective == 0 ||
  effective == 408 ||
  effective == 409 ||
  effective == 429 ||
  effective >= 500 ||
  (effective == 200 && str(diag, "kind") != "")
}

///|
fn stream_limit(stage : String, remaining : Int32, retries : Int32) -> Int32 {
  let cap = if stage == "visual" || stage == "split" { 8192 } else { 16384 }
  remaining.min((cap >> retries.min(3)).max(2048))
}

///|
// Only a validated action batch breaks the streak, including mixed errors.
fn failed_call(j : Job, reason : String) -> Bool {
  j.retries += 1
  j.log("call \{j.turns} rejected=\{reason} consecutive=\{j.retries}/4")
  if j.retries >= 4 {
    j.end("4 consecutive failed model calls. Last failure: " + reason)
    return true
  }
  false
}

///|
fn reject_reply(j : Job, kind : String, code : String) -> Unit {
  j.failures += 1
  let reason = kind + " code=" + code
  j.observe(
    kind,
    bad(
      reason +
      ". No action executed. Return a single JSON object containing 1 to 10 actions.",
    ),
  )
  if !failed_call(j, reason) {
    later(10, fn() { think(j) })
  }
}

///|
fn reply(j : Job, status : Int32, body : String) -> Unit {
  if j.ended {
    return
  }
  let r = parse(body)
  let u = field(r, "usage")
  if u != @json.null {
    let amount = count_token(u, "completion_tokens")
    j.total_out += amount
    j.frame({
      "type": "usage",
      "model": env("MODEL_NAME"),
      "input_tokens": count_token(u, "prompt_tokens"),
      "output_tokens": amount,
      "cache_read_tokens": count_token(
        field(u, "prompt_tokens_details"),
        "cached_tokens",
      ),
    })
  }
  let choices = rows(r, "choices")
  let diag = field(r, "diag")
  let detail = "http=\{status} request_id=\{str(diag,"request_id")} events=\{intv(diag,"events",0)} chars=\{intv(diag,"chars",0)}"
  let kind = str(diag, "kind")
  let code = str(diag, "code")
  let upstream = intv(diag, "upstream_status", status)
  let reason = "\{kind} code=\{code} upstream=\{upstream}"
  if kind != "" || status != 200 || choices.is_empty() {
    j.log("call \{j.turns} \{detail} failure=\{reason}")
    if !retryable(status, diag) {
      j.end("gateway failure \{detail} \{reason}")
      return
    }
    let wait_status = if code == "rate_limit_exceeded" { 429 } else { upstream }
    let delay = retry_delay(wait_status, j.retries, intv(diag, "retry_ms", 0))
    if failed_call(j, "gateway " + reason) {
      return
    }
    j.log(
      "gateway retry \{j.retries}, http=\{status} upstream=\{upstream}, delay_ms=\{delay}",
    )
    if j.left() <= j.reserve + delay.to_double() / 1000 {
      j.end("gateway retry budget")
      return
    }
    later(delay, fn() { think(j) })
    return
  }
  j.log("call \{j.turns} \{detail} done_only=\{flag(diag,"done_only")}")
  // A model reply consumes the attachments even if its plan is rejected.
  // Transport failures above may retry with the original evidence.
  j.images.clear()
  j.image_index.clear()
  let choice = choices[0]
  let finish = str(choice, "finish_reason")
  if finish != "stop" {
    let code = match finish {
      "length" | "content_filter" | "tool_calls" | "function_call" => finish
      _ => "other_finish"
    }
    reject_reply(j, "incomplete", code)
    return
  }
  decide(j, str(field(choice, "message"), "content"))
}

///|
fn think(j : Job) -> Unit {
  if j.ended {
    return
  }
  let name = env("MODEL_NAME")
  let base = env("MODEL_BASE_URL").trim_end(chars="/").to_owned()
  let key = env("MODEL_API_KEY")
  if name == "" ||
    (
      env("MODEL_API") != "google-cloud/" + name &&
      env("MODEL_API") != "openai-compatible/" + name
    ) ||
    declared_model() != env("MODEL_API") ||
    key == "" ||
    base == "" {
    j.end("invalid injected model configuration")
    return
  }
  let turns_left = bounded_limit(env("AURAZAN_TURNS"), 220, 600) - j.turns
  let tokens_left = (bounded_limit(env("AURAZAN_OUTPUT_TOKENS"), 800000, 800000).to_double() -
    j.total_out)
    .max(0)
    .to_int()
  if j.left() <= j.reserve ||
    turns_left <= 0 ||
    tokens_left <= 0 ||
    j.failures >= 8 ||
    j.stalled >= 24 ||
    j.repeats >= 8 {
    j.end("time, cost or progress limit")
    return
  }
  j.turns += 1
  let stage = phase(j, turns_left, tokens_left)
  let stream = env("MODEL_API").has_prefix("openai-compatible/")
  let requested = env("AURAZAN_EFFORT")
  let level = if stream &&
    requested == "adaptive" &&
    j.retries > 0 &&
    stage == "visual" {
    "medium"
  } else {
    effort_for(stage, requested)
  }
  let cap = if stream {
    stream_limit(stage, tokens_left, j.retries)
  } else {
    tokens_left.min(32768)
  }
  let req = request_body(
    name,
    messages(j, stage, turns_left, tokens_left),
    level,
    cap,
    stream~,
  )
  let started = now()
  j.log(
    "call \{j.turns} phase=\{stage} effort=\{level} max_tokens=\{cap} remaining_output=\{tokens_left}",
  )
  let ms = ((j.left() - j.reserve * 0.5).max(0.1).min(1450) * 1000).to_int()
  j.net = controller()
  chat(base + "/chat/completions", key, req.stringify(), j.net, ms, fn(
    status,
    s,
  ) {
    j.log(
      "call \{j.turns} http=\{status} elapsed_ms=\{((now()-started)*1000).to_int()}",
    )
    reply(j, status, s)
  })
}
