// Commit only bytes already rendered and checked. File replacement is atomic
// per file. A multi-file revision remains pending until all members agree.

///|
fn Job::put_chunk(
  j : Job,
  path : String,
  b : String,
  start : Int32,
  cb : (Json) -> Unit,
) -> Unit {
  let max_bytes = intv(field(j.task, "limits"), "max_write_bytes", 10000000).min(
    10000000,
  )
  if max_bytes < 3 {
    cb(bad("write limit too small"))
    return
  }
  let end = (start + max_bytes / 3 * 4).min(b.length())
  j.request(
    {
      "type": "write_file",
      "path": path,
      "content_b64": b[start:end].to_owned(),
      "append": start != 0,
    },
    fn(r) {
      if !flag(r, "ok") {
        cb(bad("write failed " + str(r, "error")))
        return
      }
      if end < b.length() {
        j.put_chunk(path, b, end, cb)
      } else {
        cb(r)
      }
    },
  )
}

///|
fn Job::put(j : Job, d : Draft, cb : (Json) -> Unit) -> Unit {
  let tmp = "/tmp/.az-" + nonce()
  let p = shell(d.path)
  let cmd = "set -eu; src=" +
    shell(tmp) +
    "; p=" +
    p +
    "; trap 'rm -f -- \"$src\"' EXIT; test \"$(realpath -m -- \"$p\")\" = \"$p\"; test ! -L \"$p\"; if test -e \"$p\"; then test -f \"$p\"; fi; dir=$(dirname -- \"$p\"); mkdir -p -- \"$dir\"; f=$(mktemp -- \"$dir/.az-XXXXXXXX\"); trap 'rm -f -- \"$src\" \"$f\"' EXIT; cat \"$src\" > \"$f\"; test \"$(sha256sum < \"$f\" | cut -d' ' -f1)\" = " +
    shell(d.sum) +
    "; chmod 644 \"$f\"; mv -fT -- \"$f\" \"$p\""
  j.put_chunk(tmp, d.data, 0, fn(r) {
    if !flag(r, "ok") {
      cb(r)
      return
    }
    j.exec(cmd, 60, fn(m) {
      if !ok_exit(m) {
        cb(bad("refused path or promotion failed: " + str(m, "output")))
        return
      }
      j.verified.remove(d.path)
      j.drafts[d.path] = d
      j.verify(d.path, d.sum, [], fn(report) {
        if flag(report, "ok") {
          j.verified[d.path] = d.sum
        }
        cb(report)
      })
    })
  })
}

///|
fn Job::verify(
  j : Job,
  path : String,
  sum : String,
  expected : Array[Json],
  cb : (Json) -> Unit,
) -> Unit {
  let p = shell(path)
  let cmd = "set -eu; p=" +
    p +
    "; test ! -L \"$p\" && test -s \"$p\" && test -f \"$p\" && test \"$(realpath -e -- \"$p\")\" = \"$p\" && sha256sum < \"$p\""
  j.exec(cmd, 45, fn(r) {
    let actual = str(r, "output").split(" ").next().unwrap_or("").to_owned()
    if !ok_exit(r) || actual.length() != 64 || (sum != "" && sum != actual) {
      cb(bad("missing, symlink, empty or changed: " + path))
      return
    }
    j.read(path, fn(file) {
      let data = str(file, "content_b64")
      if !flag(file, "ok") {
        cb(bad("cannot read back " + path))
        return
      }
      if flag(file, "truncated") {
        if sum == actual && j.drafts.contains(path) {
          cb({
            "ok": true,
            "path": path,
            "sha256": actual,
            "mode": "full task digest, partial read",
          })
        } else {
          cb(bad("cannot verify large external file; split or reduce"))
        }
        return
      }
      if digest(data) != actual {
        cb(bad("file changed during verification"))
        return
      }
      check_bytes(path, data, expected) catch {
        e => {
          cb(bad(e.to_string()))
          return
        }
      }
      cb({ "ok": true, "path": path, "sha256": actual, "bytes": bin_size(data) })
    })
  })
}

///|
fn publish(j : Job, ds : Array[Draft], i : Int32, cb : (Json) -> Unit) -> Unit {
  if i >= ds.length() {
    cb({
      "ok": true,
      "published": ds.map(fn(d) { d.path }),
      "sha256": ds.map(fn(d) { d.sum }),
    })
    return
  }
  j.put(ds[i], fn(r) {
    if flag(r, "ok") {
      publish(j, ds, i + 1, cb)
    } else {
      cb(r)
    }
  })
}

///|
fn prepare(
  j : Job,
  files : Array[Json],
  studies : Map[String, Json],
) -> Array[Draft] raise {
  let drafts : Array[Draft] = []
  let seen : Map[String, Bool] = Map([])
  let mut total = 0
  for file in files {
    let d = make_draft(file, j.wd, studies, j.blobs)
    let p = d.path
    demand(j.targets.contains(p), "declare exact path before publication " + p)
    demand(!seen.contains(p.to_lower()), "duplicate path")
    seen[p.to_lower()] = true
    total += bin_size(d.data)
    demand(total <= 60000000, "split batch")
    drafts.push(d)
  }
  drafts
}

///|
fn study(j : Job, a : Json, cb : (Json) -> Unit) -> Unit raise {
  let id = required(a, "id")
  demand(is_id(id), "invalid study id")
  let spec = if field(a, "spec") != @json.null {
    field(a, "spec")
  } else {
    guard j.specs.get(id) is Some(old) else {
      fail("provide a complete spec first")
    }
    let m = obj(old).copy()
    for k, v in obj(field(a, "patch")) {
      m[k] = v
    }
    Json::object(m)
  }
  if j.specs.get(id) is Some(old) {
    for scenario in rows(old, "cases") {
      demand(
        rows(spec, "cases")
        .iter()
        .any(fn(sc) { str(sc, "id") == str(scenario, "id") }),
        "restore the removed load case " + str(scenario, "id"),
      )
    }
    for prior in rows(old, "checks") {
      if str(prior, "kind") == "hard" {
        demand(
          rows(spec, "checks")
          .iter()
          .any(fn(check) {
            str(prior, "id") == str(check, "id") && str(check, "kind") == "hard"
          }),
          "a hard requirement cannot be removed or demoted",
        )
      }
    }
  }
  let r = optimize(spec)
  for c in rows(spec, "checks") {
    let cited = required(c, "source")
    let key = cited.split(" ").next().unwrap_or("").to_owned()
    demand(
      key == "task" ||
      (
        key.length() == 12 &&
        j.observations.keys().any(fn(k) { k.has_prefix(key) })
      ),
      "cite task or a recorded observation id for " + str(c, "id"),
    )
  }
  obj(r)["spec_digest"] = Json::string(digest(enc(spec.stringify())))
  let candidate = j.studies.copy()
  candidate[id] = r
  if !flag(r, "feasible_local") {
    j.blocked[id] = "unresolved governing case"
    if !j.studies.contains(id) {
      j.specs[id] = spec
    }
    cb({ "study": id, "rejected": r, "prior_retained": j.studies.contains(id) })
    return
  }
  let revised : Array[Json] = []
  for _, d in j.drafts {
    if d.depends.contains(id) && d.depends[id] != digest(enc(r.stringify())) {
      revised.push(d.source)
    }
  }
  let ds = prepare(j, revised, candidate)
  j.blocked.remove(id)
  j.specs[id] = spec
  j.studies[id] = r
  for d in ds {
    j.verified.remove(d.path)
  }
  publish(j, ds, 0, fn(done) {
    cb({
      "study": id,
      "analysis": r,
      "revision": done,
      "error": field(done, "error"),
    })
  })
}

///|
fn audit_all(
  j : Job,
  paths : Array[String],
  i : Int32,
  cb : (Json) -> Unit,
) -> Unit {
  if i == paths.length() {
    cb({ "ok": true, "files": j.verified })
    return
  }
  let path = paths[i]
  if j.drafts.get(path) is Some(d) {
    for id, version in d.depends {
      if !j.studies.contains(id) ||
        digest(enc(j.studies[id].stringify())) != version {
        j.verified.remove(path)
        cb(bad("stale dependency " + id + " in " + path))
        return
      }
    }
  }
  if !j.drafts.contains(path) && !j.verified.contains(path) {
    cb(bad("publish or explicitly adopt " + path))
    return
  }
  let sum = match j.drafts.get(path) {
    Some(d) => d.sum
    None => j.verified.get(path).unwrap_or("")
  }
  j.verify(path, sum, [], fn(r) {
    if flag(r, "ok") {
      j.verified[path] = str(r, "sha256")
      audit_all(j, paths, i + 1, cb)
    } else {
      j.verified.remove(path)
      cb(r)
    }
  })
}
