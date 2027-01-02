// Drawing primitives use a common 2D coordinate system on raster and PDF.

///|
#external
type Surface

///|
#external
type Pdf

///|
extern "js" fn fonts() -> Unit =
  #| ()=>{const c=require('@napi-rs/canvas'); if(!c.GlobalFonts.has('DejaVu Sans')) c.GlobalFonts.registerFromPath(require.resolve('dejavu-fonts-ttf/ttf/DejaVuSans.ttf'),'DejaVu Sans')}

///|
extern "js" fn new_pdf() -> Pdf = "()=>new (require('@napi-rs/canvas').PDFDocument)({creator:'AuraZan Harness'})"

///|
extern "js" fn page(p : Pdf, w : Int32, h : Int32) -> Surface = "(p,w,h)=>p.beginPage(w,h)"

///|
extern "js" fn end_page(p : Pdf) -> Unit = "p=>p.endPage()"

///|
extern "js" fn close_pdf(p : Pdf) -> String = "p=>p.close().toString('base64')"

///|
extern "js" fn canvas(w : Int32, h : Int32) -> Surface = "(w,h)=>require('@napi-rs/canvas').createCanvas(w,h).getContext('2d')"

///|
extern "js" fn png(c : Surface) -> String = "c=>c.canvas.toBuffer('image/png').toString('base64')"

///|
extern "js" fn pen(c : Surface, color : String, size : Double) -> Unit =
  #| (c,v,s)=>{c.strokeStyle=c.fillStyle=v;c.lineWidth=s;c.font=s+"px 'DejaVu Sans'"}

///|
extern "js" fn draw_text(
  c : Surface,
  s : String,
  x : Double,
  y : Double,
) -> Unit = "(c,s,x,y)=>c.fillText(s,x,y)"

///|
extern "js" fn measure(c : Surface, s : String) -> Double = "(c,s)=>c.measureText(s).width"

///|
extern "js" fn rect(
  c : Surface,
  x : Double,
  y : Double,
  w : Double,
  h : Double,
  fill : Bool,
) -> Unit =
  #| (c,x,y,w,h,f)=>f?c.fillRect(x,y,w,h):c.strokeRect(x,y,w,h)

///|
extern "js" fn line_to(
  c : Surface,
  x : Double,
  y : Double,
  u : Double,
  v : Double,
) -> Unit =
  #| (c,x,y,u,v)=>{c.beginPath();c.moveTo(x,y);c.lineTo(u,v);c.stroke()}

///|
extern "js" fn circle(c : Surface, x : Double, y : Double, r : Double) -> Unit =
  #| (c,x,y,r)=>{c.beginPath();c.arc(x,y,r,0,2*Math.PI);c.stroke()}

///|
fn sheet_page(
  c : Surface,
  w : Int32,
  h : Int32,
  shapes : Array[Json],
) -> Unit raise {
  pen(c, "#ffffff", 1)
  rect(c, 0, 0, w.to_double(), h.to_double(), true)
  demand(
    !shapes.is_empty() && shapes.length() <= 30000,
    "empty or oversized drawing",
  )
  for a in shapes {
    let color = if str(a, "color") == "" { "#122e43" } else { str(a, "color") }
    let x = value(a, "x")
    let y = value(a, "y")
    let t = str(a, "type")
    pen(
      c,
      color,
      number(a, "size", if t == "text" { 18 } else { 2 }).max(0.1).min(240),
    )
    match t {
      "text" => draw_text(c, required(a, "text"), x, y)
      "line" => line_to(c, x, y, value(a, "x2"), value(a, "y2"))
      "rect" => rect(c, x, y, value(a, "w"), value(a, "h"), flag(a, "fill"))
      "circle" => circle(c, x, y, positive(value(a, "r")))
      _ => fail("unknown shape")
    }
  }
}

///|
fn drawing(a : Json, as_pdf : Bool) -> String raise {
  fonts()
  let w = intv(a, "width", 1200).clamp(min=40, max=4096)
  let h = intv(a, "height", 900).clamp(min=40, max=4096)
  if as_pdf {
    let p = new_pdf()
    sheet_page(page(p, w, h), w, h, rows(a, "shapes"))
    end_page(p)
    close_pdf(p)
  } else {
    let c = canvas(w, h)
    sheet_page(c, w, h, rows(a, "shapes"))
    png(c)
  }
}

///|
fn wrap_lines(c : Surface, text : String) -> Array[String] {
  let lines : Array[String] = []
  let mut line = ""
  for word in text.split(" ") {
    let next = if line == "" {
      word.to_owned()
    } else {
      line + " " + word.to_owned()
    }
    if measure(c, next) > 518 {
      if line != "" {
        lines.push(line)
      }
      line = ""
      for ch in word {
        if measure(c, line + ch.to_string()) > 518 {
          lines.push(line)
          line = ""
        }
        line += ch.to_string()
      }
    } else {
      line = next
    }
  }
  lines.push(line)
  lines
}

///|
fn memo_page(p : Pdf, title : String, i : Int32) -> (Surface, Double) raise {
  let c = page(p, 612, 792)
  pen(c, "#102b41", 16)
  let lines = wrap_lines(c, title.replace_all(old="\n", new=" "))
  demand(lines.length() <= 12, "memo title exceeds 12 lines")
  let mut y = 48.0
  for line in lines {
    draw_text(c, line, 46, y)
    y += 20
  }
  pen(c, "#115560", 1)
  line_to(c, 46, y - 4, 566, y - 4)
  pen(c, "#526673", 9)
  draw_text(c, "Engineering memorandum    /    \{i}", 46, 758)
  (c, y + 24)
}

///|
fn memo(title : String, text : String) -> String raise {
  demand(text.length() <= 150000, "memo too long")
  fonts()
  let doc = new_pdf()
  let mut i = 1
  let (first, start) = memo_page(doc, title, i)
  let mut c = first
  let mut y = start
  for paragraph in text.split("\n") {
    let heading = paragraph.has_prefix("#")
    let size = if heading { 13.0 } else { 10.5 }
    let color = if heading { "#115560" } else { "#142839" }
    pen(c, color, size)
    let lines = wrap_lines(c, paragraph.to_owned())
    for s in lines {
      if y > 724 {
        end_page(doc)
        i += 1
        let (next, top) = memo_page(doc, title, i)
        c = next
        pen(c, color, size)
        y = top
      }
      draw_text(c, s, 46, y)
      y += size * 1.43
    }
    y += 5
  }
  end_page(doc)
  close_pdf(doc)
}

// PDF.js and canvas codecs decode only bytes supplied by the task relay.
// No file names or URLs are passed to a decoder.

///|
extern "js" fn decode_pixels(
  data : String,
  is_pdf : Bool,
  p : Int32,
  zoom : Double,
  cb : (String, Surface, Int32, Int32) -> Unit,
) -> Unit =
  #| (b,pdf,n,z,cb)=>{(async()=>{
  #| const lib=require('@napi-rs/canvas'), raw=Buffer.from(b,'base64')
  #| if(!pdf){const im=await lib.loadImage(raw);return ['',im,im.width,im.height]}
  #| const js=await import('pdfjs-dist/legacy/build/pdf.mjs')
  #| const loader=js.getDocument({data:new Uint8Array(raw),isEvalSupported:false,useSystemFonts:false,maxImageSize:40000000,verbosity:0});const doc=await loader.promise
  #| try {
  #| const pg=await doc.getPage(n), v=pg.getViewport({scale:z}), w=Math.ceil(v.width),h=Math.ceil(v.height)
  #| if(!(w*h>0 && w*h<=40000000)) throw Error()
  #| const c=lib.createCanvas(w,h)
  #| await pg.render({canvasContext:c.getContext('2d'),viewport:v}).promise
  #| const txt=(await pg.getTextContent()).items.map(t=>t.str+(t.hasEOL?'\n':' ')).join('').slice(0,24000)
  #| return [txt,c,w,h]
  #| }finally{await loader.destroy()}
  #| })().then(r=>cb(...r),()=>cb('',null,0,0))}

///|
extern "js" fn raster(
  c : Surface,
  src : Surface,
  x : Int32,
  y : Int32,
  w : Int32,
  h : Int32,
) -> String =
  #| (c,s,x,y,w,h)=>{c.drawImage(s,x,y,w,h,0,0,c.canvas.width,c.canvas.height);return c.canvas.toBuffer('image/jpeg',86).toString('base64')}

///|
fn pixels(
  data : String,
  pdf : Bool,
  a : Json,
  cb : (Json, String) -> Unit,
) -> Unit {
  let n = intv(a, "page", 1)
  let z = number(a, "zoom", 2).clamp(min=0.25, max=5)
  decode_pixels(data, pdf, n, z, fn(t, src, w, h) {
    if w <= 0 || h <= 0 || w.to_double() * h.to_double() > 40000000 {
      cb(bad("image or page invalid or too large"), "")
      return
    }
    let crop = field(a, "crop")
    let x = intv(crop, "x", 0).clamp(min=0, max=w - 1)
    let y = intv(crop, "y", 0).clamp(min=0, max=h - 1)
    let cw = intv(crop, "w", w).clamp(min=1, max=w - x)
    let ch = intv(crop, "h", h).clamp(min=1, max=h - y)
    let ratio = (1960.0 / cw.max(ch).to_double()).min(1)
    let c = canvas(
      (cw.to_double() * ratio).to_int().max(1),
      (ch.to_double() * ratio).to_int().max(1),
    )
    pen(c, "#ffffff", 1)
    rect(c, 0, 0, 1960, 1960, true)
    let img = raster(c, src, x, y, cw, ch)
    cb(
      {
        "page": n,
        "source_size": [w, h],
        "zoom": z,
        "text": t,
        "crop": [x, y, cw, ch],
      },
      img,
    )
  })
}
