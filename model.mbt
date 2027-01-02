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
  #| (url,key,body,abort,ms,cb)=>{
  #| const {fetch,EnvHttpProxyAgent}=require('undici')
  #| const dispatcher=new EnvHttpProxyAgent({headersTimeout:ms,bodyTimeout:ms})
  #| fetch(url,{method:'POST',body,dispatcher,redirect:'error',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(ms)]),
  #| headers:{'Content-Type':'application/json',Authorization:'Bearer '+key}})
  #| .then(async r=>[r.status,r.ok?await r.text():''])
  #| .then(([status,s])=>cb(status,s),()=>cb(0,'')).finally(()=>dispatcher.destroy())}

///|
fn messages(j : Job) -> Array[Json] {
  let claude = env("MODEL_NAME").has_prefix("claude-")
  let stable = guidance +
    "\n" +
    kernel_help +
    "\nTask (follow exactly):\n" +
    str(j.task, "instruction") +
    "\nTask cwd: " +
    j.wd +
    "\nTask MCP tool names (search for schemas): " +
    clip(j.tools.keys().to_array().join(", "), 12000)
  let recent : Array[Json] = []
  let mut left = 90000
  for i = j.hist.length() - 1; i >= 0; i = i - 1 {
    let h = j.hist[i]
    if left < 500 {
      break
    }
    let s = str(h, "result")
    let excerpt = clip(
      s,
      left.min(if recent.length() < 5 { 20000 } else { 2800 }),
    )
    recent.push({
      "action": str(h, "action"),
      "observation": str(h, "observation"),
      "result": excerpt,
    })
    left -= excerpt.length()
  }
  recent.rev_in_place()
  let control = if j.left() < j.reserve * 3 ||
    j.stalled > 8 ||
    j.failures >= 3 ||
    j.repeats >= 3 {
    "Recovery: use another approach, prioritize missing files and finish promptly with limitations."
  } else if j.turns >= 6 && j.verified.is_empty() {
    "Publish a usable baseline as soon as evidence permits."
  } else {
    "Use the next informative action."
  }
  let ctx : Json = {
    "turn": j.turns,
    "seconds_left": j.left().to_int(),
    "elapsed": (now() - j.start).to_int(),
    "output_tokens": j.total_out,
    "control": control,
    "declared": j.targets,
    "verified_sha256": j.verified,
    "saved": j.blobs.keys().to_array(),
    "studies": clip(@json.to_json(j.studies).stringify(), 24000),
    "pending_studies": j.blocked,
    "notes": j.notes,
    "observations": recent,
  }
  let prefix : Json = { "type": "text", "text": stable }
  if claude {
    obj(prefix)["cache_control"] = { "type": "ephemeral" }
  }
  let parts : Array[Json] = [{ "type": "text", "text": ctx.stringify() }]
  parts.append(j.images)
  [
    { "role": "system", "content": [prefix] },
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
  let retry = status == 0 ||
    status == 408 ||
    status == 409 ||
    status == 429 ||
    status >= 500 ||
    (
      status == 200 &&
      (choices.is_empty() || str(choices[0], "finish_reason") == "")
    )
  if retry && j.retries < 4 {
    let delay = 1000 * (1 << j.retries)
    j.retries += 1
    j.log("gateway retry \{j.retries}, status \{status}")
    if j.left() <= j.reserve + delay.to_double() / 1000 {
      j.end("gateway retry budget")
      return
    }
    later(delay, fn() { think(j) })
    return
  }
  if status != 200 || choices.is_empty() {
    j.end("model unavailable, HTTP \{status}")
    return
  }
  j.retries = 0
  let choice = choices[0]
  if str(choice, "finish_reason") != "stop" {
    j.failures += 1
    j.observe(
      "incomplete",
      bad("response ended early. No action executed. Split into smaller steps."),
    )
    later(1, fn() { think(j) })
    return
  }
  j.images.clear()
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
    env("MODEL_API") != "google-cloud/" + name ||
    declared_model() != env("MODEL_API") ||
    key == "" ||
    base == "" {
    j.end("invalid injected model configuration")
    return
  }
  let cap = index_of(env("AURAZAN_TURNS"))
  if j.left() <= j.reserve ||
    j.turns >= (if cap > 0 { cap.min(600) } else { 220 }) ||
    j.total_out >= 800000 ||
    j.failures >= 8 ||
    j.stalled >= 24 ||
    j.repeats >= 8 {
    j.end("time, cost or progress limit")
    return
  }
  j.turns += 1
  let req : Json = {
    "model": name,
    "messages": messages(j),
    "max_tokens": 32000,
    "stream": false,
  }
  if name.has_prefix("claude-") || name.has_prefix("gemini-") {
    obj(req)["reasoning_effort"] = Json::string(
      if j.turns == 1 ||
        !j.images.is_empty() ||
        j.failures > 0 ||
        !j.verified.is_empty() {
        "high"
      } else {
        "medium"
      },
    )
  }
  let ms = ((j.left() - j.reserve * 0.5).max(0.1).min(1450) * 1000).to_int()
  j.net = controller()
  chat(base + "/chat/completions", key, req.stringify(), j.net, ms, fn(
    status,
    s,
  ) {
    reply(j, status, s)
  })
}
