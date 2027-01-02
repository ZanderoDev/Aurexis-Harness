// Classic ZIP only. Compression primitives are supplied by the target runtime.

///|
extern "js" fn compress(b : Bytes) -> Bytes = "b=>require('node:zlib').deflateRawSync(b,{level:5})"

///|
extern "js" fn inflate(b : Bytes, n : Int32) -> Bytes =
  #| (b,n)=>{try{return require('node:zlib').inflateRawSync(b,{maxOutputLength:Math.max(1,n)})}catch{return new Uint8Array(n===0?1:0)}}

///|
extern "js" fn crc(b : Bytes) -> Int32 = "b=>require('node:zlib').crc32(b)|0"

///|
fn zip_raw(files : Map[String, String]) -> String raise {
  let out = @buffer.Buffer()
  let dir = @buffer.Buffer()
  demand(files.length() <= 2000, "too many members")
  let mut size = 0
  for name, data in files {
    demand(safe_member(name), "unsafe member")
    let path = @utf8.encode(name)
    let raw = @base64.decode(data)
    size += raw.length()
    demand(size <= 48000000, "archive expansion limit")
    let compressed = compress(raw)
    let offset = out.length()
    let checksum = crc(raw)
    out.write_int_le(0x04034b50)
    dir.write_int_le(0x02014b50)
    dir.write_uint16_le(20)
    for b in [out, dir] {
      for v in [20, 2048, 8, 0, 10273] {
        b.write_uint16_le(v.to_uint16())
      }
      b.write_int_le(checksum)
      b.write_int_le(compressed.length())
      b.write_int_le(raw.length())
      b.write_uint16_le(path.length().to_uint16())
      b.write_uint16_le(0)
    }
    dir.write_int_le(0)
    dir.write_uint16_le(0)
    dir.write_int_le(0)
    dir.write_int_le(offset)
    dir.write_bytesview(path)
    out.write_bytesview(path)
    out.write_bytesview(compressed)
  }
  let start = out.length()
  out.write_bytesview(dir.to_bytes())
  out.write_int_le(0x06054b50)
  out.write_int_le(0)
  out.write_uint16_le(files.length().to_uint16())
  out.write_uint16_le(files.length().to_uint16())
  out.write_int_le(dir.length())
  out.write_int_le(start)
  out.write_uint16_le(0)
  @base64.encode(out.to_bytes())
}

///|
fn u16(a : Bytes, i : Int32) -> Int32 raise {
  demand(i >= 0 && i <= a.length() - 2, "truncated ZIP")
  a[i].to_int() + (a[i + 1].to_int() << 8)
}

///|
fn le32(a : Bytes, i : Int32) -> Int32 raise {
  u16(a, i) + (u16(a, i + 2) << 16)
}

///|
fn unzip_raw(data : String, limit : Int32) -> Map[String, Json] raise {
  let a = @base64.decode(data)
  guard a.rev_find(b"PK\x05\x06") is Some(end) else { fail("no ZIP directory") }
  demand(end + 22 + u16(a, end + 20) == a.length(), "bad ZIP end")
  let mut i = le32(a, end + 16)
  let count = u16(a, end + 10)
  let mut budget = limit
  let files : Map[String, Json] = Map([])
  demand(
    count <= 2000 && i >= 0 && i <= end && end - i == le32(a, end + 12),
    "bad ZIP directory",
  )
  for _ in 0..<count {
    demand(
      le32(a, i) == 0x02014b50 &&
      (u16(a, i + 8) & 1) == 0 &&
      (u16(a, i + 40) & 61440) != 40960,
      "unsupported or encrypted archive member",
    )
    let nl = u16(a, i + 28)
    let off = le32(a, i + 42)
    let size = le32(a, i + 24)
    let packed = le32(a, i + 20)
    let algo = u16(a, i + 10)
    demand(
      off >= 0 &&
      off < i &&
      nl > 0 &&
      i + 46 + nl <= end &&
      size >= 0 &&
      size <= budget &&
      (algo == 8 || algo == 0),
      "ZIP header or expansion limit",
    )
    budget -= size
    let name = @utf8.decode(a[i + 46:i + 46 + nl])
    demand(
      le32(a, off) == 0x04034b50 &&
      u16(a, off + 8) == algo &&
      u16(a, off + 26) == nl,
      "invalid local header",
    )
    let start = off + 30 + nl + u16(a, off + 28)
    demand(
      start <= i &&
      packed >= 0 &&
      packed <= i - start &&
      @utf8.decode(a[off + 30:off + 30 + nl]) == name &&
      !files.contains(name),
      "ambiguous entry",
    )
    let raw = a[start:start + packed].to_owned()
    let b = if algo == 0 { raw } else { inflate(raw, size) }
    demand(
      b.length() == size && crc(b) == le32(a, i + 16),
      "CRC or length error",
    )
    if !name.has_suffix("/") {
      files[name] = Json::string(@base64.encode(b))
    }
    i += 46 + nl + u16(a, i + 30) + u16(a, i + 32)
  }
  demand(i == end, "ZIP directory count mismatch")
  files
}
