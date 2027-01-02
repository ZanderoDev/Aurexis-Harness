// The model can choose only a tool discovered on a task-provided URL.

///|
struct Channel {
  name : String
  url : String
  mut session : String
  mut version : String
  mut counter : Int32
}

///|
fn rpc_response(body : String, id : Int32) -> Json {
  let messages : Array[Json] = []
  let raw = parse(body)
  match raw {
    Object(_) => messages.push(raw)
    Array(a) => messages.append(a)
    _ => {
      let mut data = ""
      for line in (body + "\n\n").split("\n") {
        if line.has_prefix("data:") {
          data += line[5:].trim().to_owned() + "\n"
        }
        if line.trim().is_empty() && data != "" {
          let e = parse(data)
          if e is Array(a) {
            messages.append(a)
          } else {
            messages.push(e)
          }
          data = ""
        }
      }
    }
  }
  for response in messages {
    if intv(response, "id", -1) == id && str(response, "jsonrpc") == "2.0" {
      if field(response, "error") != @json.null {
        return { "error": field(response, "error") }
      }
      if field(response, "result") != @json.null {
        return field(response, "result")
      }
    }
  }
  bad("no matching JSON-RPC result")
}

///|
fn rpc(
  j : Job,
  c : Channel,
  rpc_method : String,
  params : Json,
  cb : (Json) -> Unit,
) -> Unit {
  let notify = rpc_method == "notifications/initialized"
  let headers : Map[String, String] = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
  }
  if c.session != "" {
    headers["Mcp-Session-Id"] = c.session
  }
  if rpc_method != "initialize" {
    headers["MCP-Protocol-Version"] = c.version
  }
  c.counter += 1
  let id = c.counter
  let req : Json = { "jsonrpc": "2.0", "method": rpc_method, "params": params }
  if !notify {
    obj(req)["id"] = @json.to_json(id)
  }
  let payload = enc(req.stringify())
  if bin_size(payload) > 10000000 {
    cb(bad("MCP body too large"))
    return
  }
  j.request(
    {
      "type": "http",
      "method": "POST",
      "url": c.url,
      "headers": headers,
      "body_b64": payload,
      "timeout_sec": j.timeout(150),
    },
    fn(r) {
      let status = intv(r, "status", 0)
      if !flag(r, "ok") || flag(r, "truncated") || status < 200 || status >= 300 {
        cb(bad("MCP HTTP \{status} truncated or failed: " + str(r, "error")))
        return
      }
      for k, v in obj(field(r, "headers")) {
        if k.to_lower() == "mcp-session-id" &&
          !string_of(v).contains_any(chars="\n\r\u0000") {
          c.session = string_of(v)
        }
      }
      if notify {
        cb({ "initialized": true })
        return
      }
      cb(rpc_response(dec(str(r, "body_b64")), id))
    },
  )
}

///|
fn fetch_tools(
  j : Job,
  c : Channel,
  cursor : String,
  n : Int32,
  index : Int32,
) -> Unit {
  let params : Json = if cursor == "" {
    Json::empty_object()
  } else {
    { "cursor": cursor }
  }
  rpc(j, c, "tools/list", params, fn(r) {
    for t in rows(r, "tools") {
      let name = str(t, "name")
      if name != "" && j.tools.length() < 5000 {
        j.tools[c.name + "/" + name] = t
      }
    }
    let next = str(r, "nextCursor")
    if next != "" && next != cursor && n < 32 {
      fetch_tools(j, c, next, n + 1, index)
      return
    }
    j.observe("MCP " + c.name, {
      "catalog_count": j.tools.length(),
      "error": field(r, "error"),
    })
    discover(j, index + 1)
  })
}

///|
fn discover(j : Job, index : Int32) -> Unit {
  let servers = rows(j.task, "mcp_servers")
  if index >= servers.length() {
    think(j)
    return
  }
  let a = servers[index]
  let c : Channel = {
    name: str(a, "name"),
    url: str(a, "url"),
    session: "",
    version: "2025-06-18",
    counter: 0,
  }
  if c.name == "" || c.url == "" {
    discover(j, index + 1)
    return
  }
  j.channels[c.name] = c
  rpc(
    j,
    c,
    "initialize",
    {
      "protocolVersion": c.version,
      "capabilities": {},
      "clientInfo": { "name": "aurazan-harness", "version": "0.1.0" },
    },
    fn(r) {
      let v = str(r, "protocolVersion")
      if v == "" || v.contains_any(chars="\r\n\u0000") {
        j.observe("initialize " + c.name, r)
        discover(j, index + 1)
        return
      }
      c.version = v
      rpc(j, c, "notifications/initialized", Json::empty_object(), fn(_) {
        fetch_tools(j, c, "", 0, index)
      })
    },
  )
}

///|
fn tool_search(j : Job, q : String, offset : Int32) -> Json {
  let hits : Array[Json] = []
  let mut count = 0
  for key, t in j.tools {
    if (key + " " + str(t, "description")).to_lower().contains(q.to_lower()) {
      if count >= offset && hits.length() < 18 {
        hits.push({
          "tool": key,
          "description": clip(str(t, "description"), 260),
          "schema": field(t, "inputSchema"),
        })
      }
      count += 1
    }
  }
  { "count": count, "hits": hits }
}

///|
fn use_tool(j : Job, a : Json, cb : (Json) -> Unit) -> Unit {
  let key = str(a, "tool")
  let s = key.split("/").next().unwrap_or("").to_owned()
  guard j.channels.get(s) is Some(c) && j.tools.get(key) is Some(t) else {
    cb(bad("unknown MCP tool; use search"))
    return
  }
  let args = Json::object(obj(field(a, "arguments")))
  rpc(j, c, "tools/call", { "name": str(t, "name"), "arguments": args }, fn(r) {
    if flag(r, "isError") || field(r, "error") != @json.null {
      cb(bad(clip(r.stringify(), 3000)))
      return
    }
    for part in rows(r, "content") {
      let mime = str(part, "mimeType")
      let data = str(part, "data")
      if str(part, "type") == "image" &&
        ["image/jpeg", "image/png", "image/webp"].contains(mime) &&
        data != "" {
        obj(part)["data"] = Json::string(
          j.image(mime, data, { "tool": key, "sha256": digest(data) }),
        )
      }
    }
    cb(r)
  })
}
