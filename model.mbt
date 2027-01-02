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
  #| async function collect(r){
  #|  if(r.status===429){
  #|    const h=(r.headers.get('retry-after')||'').trim()
  #|    const ms=/^\d+$/.test(h)?Number(h)*1000:Date.parse(h)-Date.now()
  #|    return [429,JSON.stringify({retry_ms:Math.min(2147483647,Math.max(0,ms||0))})]
  #|  }
  #|  if(!r.ok)return [r.status,'']
  #|  if((r.headers.get('content-type')||'').includes('application/json'))return [r.status,await r.text()]
  #|  const decoder=new TextDecoder()
  #|  let buf='',text='',finish=null,usage,done=false
  #|  function line(s){
  #|    if(!s.startsWith('data:'))return
  #|    const part=s.slice(5).trim()
  #|    if(!part)return
  #|    if(part==='[DONE]'){done=true;return}
  #|    const x=JSON.parse(part)
  #|    if(x.error)throw Error('stream failed')
  #|    if(x.usage)usage=x.usage
  #|    const c=x.choices?.[0]
  #|    if(c){text+=c.delta?.content??c.message?.content??'';finish=c.finish_reason||finish}
  #|  }
  #|  for await(const b of r.body){
  #|    buf+=decoder.decode(b,{stream:true})
  #|    const lines=buf.split('\n');buf=lines.pop()
  #|    for(const s of lines)line(s)
  #|    if(done)break
  #|  }
  #|  line(buf+decoder.decode())
  #|  if(!finish)throw Error('incomplete stream')
  #|  return [200,JSON.stringify({choices:[{message:{role:'assistant',content:text},finish_reason:finish}],usage})]
  #| }
  #| fetch(url,{method:'POST',body,dispatcher,redirect:'error',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(ms)]),
  #| headers:{'Content-Type':'application/json',Authorization:'Bearer '+key}})
  #| .then(collect)
  #| .then(([status,s])=>cb(status,s),()=>cb(0,'')).finally(()=>dispatcher.destroy())}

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
    "control": focus(stage),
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
    let delay = retry_delay(status, j.retries, intv(r, "retry_ms", 0))
    j.retries += 1
    j.log("gateway retry \{j.retries}, status \{status}, delay_ms=\{delay}")
    if j.left() <= j.reserve + delay.to_double() / 1000 {
      j.end("gateway retry budget")
      return
    }
    later(delay, fn() { think(j) })
    return
  }
  if retry || status != 200 || choices.is_empty() {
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
  let level = effort_for(stage, env("AURAZAN_EFFORT"))
  let req = request_body(
    name,
    messages(j, stage, turns_left, tokens_left),
    level,
    tokens_left,
    stream=env("MODEL_API").has_prefix("openai-compatible/"),
  )
  let started = now()
  j.log(
    "call \{j.turns} phase=\{stage} effort=\{level} remaining_output=\{tokens_left}",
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
