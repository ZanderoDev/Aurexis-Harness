// PLE v1. Each connection owns its state and at most one in-flight relay call.

///|
#external
type Socket

///|
#external
type Abort

///|
extern "js" fn controller() -> Abort = "()=>new AbortController()"

///|
extern "js" fn stop_io(c : Abort) -> Unit = "c=>c.abort()"

///|
extern "js" fn listen(p : Int32, connected : (Socket) -> Unit) -> Unit =
  #| (port,cb)=>{ const W=require('ws').WebSocketServer
  #| const s=new W({port,host:'0.0.0.0',maxPayload:16777216,perMessageDeflate:false})
  #| s.on('connection',cb) }

///|
extern "js" fn events(
  ws : Socket,
  receive : (String) -> Unit,
  close : () -> Unit,
) -> Unit =
  #| (s,cb,end)=>{s.on('message',(b,bin)=>cb(bin?'':b.toString()));s.on('close',end);s.on('error',end)}

///|
extern "js" fn send_frame(ws : Socket, s : String) -> Unit =
  #| (w,s)=>{if(w.readyState===1) w.send(s)}

///|
extern "js" fn nonce() -> String = "()=>require('node:crypto').randomBytes(12).toString('hex')"

///|
struct Job {
  ws : Socket
  task : Json
  wd : String
  start : Double
  deadline : Double
  reserve : Double
  mut seq : Int32
  mut pending : ((Json) -> Unit)?
  mut ended : Bool
  mut net : Abort
  mut turns : Int32
  mut total_out : Double
  mut retries : Int32
  mut repeats : Int32
  mut last : String
  hist : Array[Json]
  pinned : Array[Json]
  image_index : Array[Json]
  images : Array[Json]
  targets : Map[String, String]
  drafts : Map[String, Draft]
  verified : Map[String, String]
  studies : Map[String, Json]
  blocked : Map[String, String]
  specs : Map[String, Json]
  blobs : Map[String, String]
  tools : Map[String, Json]
  channels : Map[String, Channel]
  notes : Map[String, String]
  observations : Map[String, String]
  mut summary : String
  mut stalled : Int32
  mut failures : Int32
}

///|
fn new_job(w : Socket, t : Json) -> Job {
  let budget = number(field(t, "limits"), "agent_timeout_sec", 21600)
    .max(1)
    .min(21600)
  let start = now()
  {
    ws: w,
    task: t,
    wd: str(t, "workdir"),
    start,
    deadline: start + budget,
    reserve: (budget * 0.06).min(140).max(0.25),
    seq: 0,
    pending: None,
    ended: false,
    net: controller(),
    turns: 0,
    total_out: 0,
    retries: 0,
    repeats: 0,
    last: "",
    hist: [],
    pinned: [],
    image_index: [],
    images: [],
    targets: Map([]),
    drafts: Map([]),
    verified: Map([]),
    studies: Map([]),
    blocked: Map([]),
    specs: Map([]),
    blobs: Map([]),
    tools: Map([]),
    channels: Map([]),
    notes: Map([]),
    observations: Map([]),
    summary: "",
    stalled: 0,
    failures: 0,
  }
}

///|
fn Job::left(j : Job) -> Double {
  j.deadline - now()
}

///|
fn Job::frame(j : Job, a : Json) -> Unit {
  if !j.ended {
    let s = a.stringify()
    if byte_len(s) <= 16777216 {
      send_frame(j.ws, s)
    }
  }
}

///|
fn Job::log(j : Job, s : String) -> Unit {
  j.frame({ "type": "log", "text": clip(s, 1000) })
}

///|
fn Job::end(j : Job, reason : String) -> Unit {
  if j.ended {
    return
  }
  let mut msg = j.summary
  if reason != "" {
    let ok = j.verified.keys().to_array()
    let missing = j.targets
      .keys()
      .filter(fn(p) { !j.verified.contains(p) })
      .to_array()
    msg = "Partial result. " +
      reason +
      "\nLast confirmed files: " +
      ok.join(", ") +
      "\nUnconfirmed: " +
      missing.join(", ")
    if !j.blocked.is_empty() {
      msg += "\nUnresolved studies: " + j.blocked.keys().to_array().join(", ")
    }
    if j.summary != "" {
      msg += "\nProvisional notes: " + j.summary
    }
  }
  j.frame({ "type": "done", "final_message": clip(msg, 100000) })
  j.ended = true
  j.pending = None
  stop_io(j.net)
}

///|
fn Job::request(j : Job, msg : Json, cb : (Json) -> Unit) -> Unit {
  if j.ended {
    return
  }
  if j.left() < 0.2 {
    j.end("deadline")
    return
  }
  if j.pending is Some(_) {
    j.end("internal request ordering")
    return
  }
  j.seq += 1
  let a = obj(msg)
  a["id"] = Json::string(j.seq.to_string())
  let s = Json::object(a).stringify()
  if byte_len(s) > 16777216 {
    cb(bad("frame too large"))
    return
  }
  j.pending = Some(cb)
  send_frame(j.ws, s)
  let id = j.seq
  let wait = if str(msg, "type") == "exec" || str(msg, "type") == "http" {
    intv(msg, "timeout_sec", 120) + 100
  } else {
    200
  }
  later(wait * 1000, fn() {
    if !j.ended && j.seq == id && j.pending is Some(_) {
      j.end("relay reply timeout")
    }
  })
}

///|
fn Job::timeout(j : Job, t : Int32) -> Int32 {
  t
  .min(intv(field(j.task, "limits"), "exec_timeout_sec", 600))
  .min(600)
  .min(j.left().to_int() - 2)
  .max(1)
}

///|
fn Job::exec(j : Job, cmd : String, sec : Int32, cb : (Json) -> Unit) -> Unit {
  if cmd.trim().is_empty() || cmd.contains_char('\u0000') || clean(cmd) != cmd {
    cb(bad("invalid command"))
    return
  }
  j.request(
    { "type": "exec", "command": cmd, "timeout_sec": j.timeout(sec) },
    cb,
  )
}

///|
fn Job::read(j : Job, path : String, cb : (Json) -> Unit) -> Unit {
  j.request({ "type": "read_file", "path": path }, cb)
}

///|
fn Job::observe(j : Job, kind : String, data : Json) -> Unit {
  let s = clip(data.stringify(), 20000)
  let key = digest(enc(s))
  if !j.observations.contains(key) {
    j.observations[key] = kind
  }
  j.hist.push({
    "action": kind,
    "result": s,
    "observation": key[:12].to_owned(),
  })
  if j.hist.length() > 32 {
    ignore(j.hist.remove(0))
  }
}

///|
fn Job::dispatch(j : Job, msg : Json) -> Unit {
  if j.ended {
    return
  }
  match str(msg, "type") {
    "cancel" => j.end("cancelled by evaluator")
    "result" if str(msg, "id") == j.seq.to_string() =>
      if j.pending is Some(cb) {
        j.pending = None
        cb(msg)
      }
    _ => ()
  }
}

///|
fn connect(w : Socket) -> Unit {
  let mut job : Job? = None
  events(
    w,
    fn(s) {
      let msg = parse(s)
      match job {
        Some(j) => j.dispatch(msg)
        None => {
          if str(msg, "type") != "task" ||
            intv(msg, "protocol", -1) != 1 ||
            str(msg, "workdir") == "" {
            send_frame(
              w, "{\"type\":\"error\",\"message\":\"expected PLE task protocol 1\"}",
            )
            return
          }
          let j = new_job(w, msg)
          job = Some(j)
          later(((j.left() - 1.5).max(0.25) * 1000).to_int(), fn() {
            j.end("time reserve")
          })
          discover(j, 0)
        }
      }
    },
    fn() {
      if job is Some(j) {
        j.ended = true
        j.pending = None
        stop_io(j.net)
      }
    },
  )
}

///|
fn main {
  let port = index_of(env("PORT"))
  if port > 0 && port <= 65535 {
    listen(port, connect)
  } else {
    println("Set PORT to start AuraZan Harness.")
  }
}
