// Explicit axis-aligned solids. Geometry is in metres, with a minimum corner.

///|
struct Box {
  lo : Array[Double]
  hi : Array[Double]
  id : String
}

///|
fn vector(j : Json) -> Array[Double] raise {
  list(j).map(v => num(v))
}

///|
fn box(j : Json) -> Box raise {
  let lo = vector(field(j, "min"))
  let hi = vector(field(j, "max"))
  demand(lo.length() == 3 && hi.length() == 3, "need xyz corners")
  for i in 0..<3 {
    demand(lo[i] < hi[i], "inverted box")
  }
  { lo, hi, id: required(j, "id"), }
}

///|
fn Box::gap(a : Box, b : Box) -> Double {
  let mut r = 0.0
  let mut sep = -1.0e100
  for i in 0..<3 {
    let g = (a.lo[i] - b.hi[i]).max(b.lo[i] - a.hi[i])
    sep = sep.max(g)
    r += g.max(0) * g.max(0)
  }
  if sep <= 0 {
    sep
  } else {
    r.sqrt()
  }
}

///|
fn clearance(a : Json) -> Json raise {
  let boxes = rows(a, "boxes").map(j => box(j))
  let limit = number(a, "clearance", 0)
  demand(
    limit >= 0 && boxes.length() >= 2 && boxes.length() <= 1500,
    "expected 2..1500 boxes and nonnegative clearance",
  )
  let pairs : Array[Json] = []
  let mut min = 1.0e300
  let mut bad_count = 0
  for i, b in boxes {
    for j in 0..<i {
      let d = b.gap(boxes[j])
      min = min.min(d)
      if d < limit {
        bad_count += 1
        if pairs.length() < 40 {
          pairs.push({ "pair": [b.id, boxes[j].id], "gap": d })
        }
      }
    }
  }
  {
    "min_gap": min,
    "violations": bad_count,
    "pairs": pairs,
    "scope": "axis aligned; negative gap is overlap",
  }
}

///|
fn dxf(a : Json) -> String raise {
  let b = StringBuilder()
  b.write_string(
    "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n",
  )
  for item in rows(a, "shapes") {
    let layer = if is_id(str(item, "layer")) { str(item, "layer") } else { "0" }
    let x = value(item, "x")
    let y = value(item, "y")
    let s = "8\n\{layer}\n10\n\{x}\n20\n\{y}\n30\n0\n"
    match str(item, "type") {
      "line" =>
        b.write_string(
          "0\nLINE\n" +
          s +
          "11\n\{value(item,"x2")}\n21\n\{value(item,"y2")}\n31\n0\n",
        )
      "circle" =>
        b.write_string("0\nCIRCLE\n" + s + "40\n\{positive(value(item,"r"))}\n")
      "text" => {
        let text = required(item, "text")
        demand(!text.contains_any(chars="\r\n"), "single line DXF text")
        b.write_string(
          "0\nTEXT\n" +
          s +
          "40\n\{positive(number(item,"size",1))}\n1\n" +
          text +
          "\n",
        )
      }
      _ => fail("DXF expects line, circle, text")
    }
  }
  b.write_string("0\nENDSEC\n0\nEOF\n")
  b.to_string()
}

///|
fn real_step(x : Double) -> String {
  fixed(x, 8)
}

///|
fn guid(i : Int32) -> String {
  let s = i.to_string()
  "0000000000000000000000"[:22 - s.length()].to_owned() + s
}

///|
fn ifc(a : Json) -> String raise {
  let b = StringBuilder()
  let pre =
    #|ISO-10303-21;
    #|HEADER;
    #|FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
    #|FILE_NAME('design.ifc','2026-01-01T00:00:00',('AuraZan'),('AuraZan'),'AuraZan','AuraZan','');
    #|FILE_SCHEMA(('IFC4'));
    #|ENDSEC;
    #|DATA;
    #|#1=IFCCARTESIANPOINT((0.,0.,0.));
    #|#2=IFCAXIS2PLACEMENT3D(#1,$,$);
    #|#3=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-6,#2,$);
    #|#4=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
    #|#5=IFCUNITASSIGNMENT((#4));
    #|#6=IFCPROJECT('0000000000000000000001',$,'Design',$,$,$,$,(#3),#5);
    #|#7=IFCLOCALPLACEMENT($,#2);
    #|#8=IFCSITE('0000000000000000000002',$,'Site',$,$,#7,$,$,.ELEMENT.,$,$,$,$,$);
    #|#9=IFCRELAGGREGATES('0000000000000000000003',$,$,$,#6,(#8));
    #|#10=IFCDIRECTION((0.,0.,1.));
  b.write_string(pre + "\n")
  let refs : Array[String] = []
  for k, j in rows(a, "boxes") {
    let p = box(j)
    let v = p.lo
    let w = p.hi
    demand(is_id(p.id), "use an ASCII IFC id")
    let n = 20 + k * 10
    let x = real_step((v[0] + w[0]) / 2)
    let y = real_step((v[1] + w[1]) / 2)
    let z = real_step(v[2])
    let part =
      $|#\{n}=IFCCARTESIANPOINT((\{x},\{y},\{z}));
      $|#\{n+1}=IFCAXIS2PLACEMENT3D(#\{n},$,$);
      $|#\{n+2}=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,\{real_step(w[0]-v[0])},\{real_step(w[1]-v[1])});
      $|#\{n+3}=IFCEXTRUDEDAREASOLID(#\{n+2},#\{n+1},#10,\{real_step(w[2]-v[2])});
      $|#\{n+4}=IFCSHAPEREPRESENTATION(#3,'Body','SweptSolid',(#\{n+3}));
      $|#\{n+5}=IFCPRODUCTDEFINITIONSHAPE($,$,(#\{n+4}));
      $|#\{n+6}=IFCBUILDINGELEMENTPROXY('\{guid(n)}',$,'\{p.id}',$,$,#7,#\{n+5},$,.NOTDEFINED.);
    b.write_string(part + "\n")
    refs.push("#\{n+6}")
  }
  b.write_string(
    "#11=IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000004',$,$,$,(\{refs.join(",")}),#8);\nENDSEC;\nEND-ISO-10303-21;\n",
  )
  b.to_string()
}

// Rectilinear free-space search. The finite lattice is supplied by the caller.
// Block whole segments against inflated obstacles (not endpoints alone).

///|
fn route(a : Json) -> Json raise {
  let axes = rows(a, "axes").map(x => vector(x))
  let origin = vector(field(a, "start"))
  let goal = vector(field(a, "end"))
  let walls = rows(a, "boxes").map(x => box(x))
  let rad = nonneg(a, "radius") + nonneg(a, "clearance")
  demand(
    axes.length() == 3 && origin.length() == 3 && goal.length() == 3,
    "three axes required",
  )
  let mut total = 1
  let mut first = 0
  let mut last = 0
  let steps : Array[Int32] = []
  for d, ax in axes {
    demand(
      !ax.is_empty() && ax.length() <= 160 && total <= 18000 / ax.length(),
      "reduce lattice to 18000 vertices",
    )
    steps.push(total)
    let mut found_a = false
    let mut found_b = false
    for i, x in ax {
      demand(i == 0 || x > ax[i - 1], "axes must increase")
      if x == origin[d] {
        first += i * total
        found_a = true
      }
      if x == goal[d] {
        last += i * total
        found_b = true
      }
    }
    demand(found_a && found_b, "endpoints must occur in axes")
    total *= ax.length()
  }
  demand(
    first != last && walls.length() <= 3000000 / total,
    "zero length route or search too large",
  )
  let pos = fn(id : Int32) {
    Array::makei(3, fn(d) { axes[d][id / steps[d] % axes[d].length()] })
  }
  let dist = Array::make(total, 1.0e200)
  let prev = Array::make(total, -1)
  let open : Map[Int32, Double] = Map([])
  open[first] = 0
  dist[first] = 0
  let mut steps_run = 0
  while !open.is_empty() {
    let mut u = -1
    let mut best = 1.0e300
    for id, v in open {
      if v < best {
        u = id
        best = v
      }
    }
    demand(u >= 0 && steps_run <= 40000, "search limit")
    steps_run += 1
    open.remove(u)
    if u == last {
      break
    }
    let from = pos(u)
    for d in 0..<3 {
      for sign in [-1, 1] {
        let idx = u / steps[d] % axes[d].length() + sign
        if idx < 0 || idx >= axes[d].length() {
          continue
        }
        let v = u + sign * steps[d]
        let dest = pos(v)
        let cost = dist[u] + (dest[d] - from[d]).abs()
        if cost >= dist[v] {
          continue
        }
        let mut clear = true
        for w in walls {
          let mut overlap = true
          for k in 0..<3 {
            if from[k].max(dest[k]) < w.lo[k] - rad ||
              from[k].min(dest[k]) > w.hi[k] + rad {
              overlap = false
              break
            }
          }
          if overlap {
            clear = false
            break
          }
        }
        if !clear {
          continue
        }
        prev[v] = u
        dist[v] = cost
        let mut lower = 0.0
        for k in 0..<3 {
          lower += (dest[k] - goal[k]).abs()
        }
        open[v] = cost + lower
      }
    }
  }
  demand(prev[last] != -1, "no path on given lattice")
  let back : Array[Array[Double]] = [goal]
  let mut v = last
  let mut step = last - prev[last]
  while v != first {
    if step != v - prev[v] {
      back.push(pos(v))
      step = v - prev[v]
    }
    v = prev[v]
  }
  back.push(origin)
  {
    "points": back.rev(),
    "length": dist[last],
    "expanded": steps_run,
    "scope": "orthogonal centerline, inflated closed boxes, no bend radius",
  }
}
