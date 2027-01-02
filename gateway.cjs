'use strict'

// Keep HTTP status separate from SSE and transport failures. Never log bodies,
// exception messages, prompts, authorization headers or reasoning deltas.
const { fetch, EnvHttpProxyAgent } = require('undici')

function label(value, key) {
  const s = String(value ?? '')
  return /^[a-zA-Z0-9_.:-]{1,128}$/.test(s) &&
    !/sk-|hf_|bearer/i.test(s) && !(key && s.includes(key)) ? s : ''
}

function retryAfter(value) {
  const s = (value || '').trim()
  const ms = /^\d+$/.test(s) ? Number(s) * 1000 : Date.parse(s) - Date.now()
  return Math.min(2147483647, Math.max(0, ms || 0))
}

function failure(kind) {
  const e = new Error(kind)
  e.gatewayKind = kind
  return e
}

// Split UTF-8, CRLF and multi-line data fields across arbitrary network chunks.
async function readEvents(body, dispatch) {
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let buffer = '', event = '', fields = [], size = 0
  function line(s) {
    if (!s) {
      const done = (fields.length || event === 'error') && dispatch(event, fields.join('\n'))
      event = ''
      fields = []
      size = 0
      return done
    }
    if (s.startsWith(':')) return
    const i = s.indexOf(':')
    const field = i < 0 ? s : s.slice(0, i)
    const value = i < 0 ? '' : s.slice(i + 1).replace(/^ /, '')
    if (field === 'event') event = value
    if (field === 'data') {
      size += value.length + 1
      if (size > 2097152) throw failure('event_too_large')
      fields.push(value)
    }
  }
  function feed(s, eof) {
    buffer += s
    let start = 0
    for (let i = 0; i < buffer.length; i++) {
      const c = buffer[i]
      if (c !== '\n' && c !== '\r') continue
      if (!eof && c === '\r' && i + 1 === buffer.length) break
      if (line(buffer.slice(start, i))) return true
      if (c === '\r' && buffer[i + 1] === '\n') i++
      start = i + 1
    }
    buffer = buffer.slice(start)
    if (buffer.length > 2097152) throw failure('line_too_large')
    if (eof) {
      if (buffer) line(buffer)
      return line('')
    }
  }
  for await (const chunk of body) {
    if (feed(decoder.decode(chunk, { stream: true }), false)) return
  }
  feed(decoder.decode(), true)
}

async function collect(response, key) {
  const status = response.status
  const headers = response.headers
  const diag = {
    request_id: label(headers.get('x-request-id'), key),
    retry_ms: retryAfter(headers.get('retry-after')),
    events: 0, chars: 0
  }
  let usage, text = '', finish = '', done = false, snapshot = false
  function checkError(data, event) {
    if (!diag.request_id) diag.request_id = label(data?.request_id ?? data?.error?.request_id, key)
    if (data?.usage) usage = data.usage
    if (!response.ok || event === 'error' || data?.error || data?.type === 'error') {
      const err = data?.error || data
      diag.code = label(err?.code ?? err?.type, key)
      const n = Number(err?.status ?? data?.status ?? err?.code)
      if (Number.isInteger(n) && n >= 400 && n <= 599) diag.upstream_status = n
      throw failure(response.ok ? 'stream_error' : 'http_error')
    }
  }
  function event(type, raw) {
    const part = raw.trim()
    if (!part && type !== 'error') return
    diag.events++
    if (part === '[DONE]' && type !== 'error') return (done = true)
    let data
    try { data = JSON.parse(part) } catch {
      throw failure(type === 'error' ? 'stream_error' : 'invalid_sse_json')
    }
    checkError(data, type)
    const c = data?.choices?.find?.(x => (x?.index ?? 0) === 0)
    if (!c) return
    // Deltas append. A message is a full snapshot, sometimes sent after
    // all deltas. Never concatenate two plans or choose between conflicts.
    const delta = c.delta?.content
    const full = c.message?.content
    if (typeof delta === 'string' && delta) {
      if (snapshot) throw failure('delta_after_snapshot')
      text += delta
    }
    if (typeof full === 'string' && full) {
      if (!full.startsWith(text)) throw failure('conflicting_snapshot')
      text = full
      snapshot = true
    }
    if (text.length > 2097152) throw failure('output_too_large')
    if (c.finish_reason) finish = c.finish_reason
  }
  try {
    const mime = headers.get('content-type') || ''
    if (!response.ok || /application\/(?:[\w.+-]+\+)?json/i.test(mime)) {
      let data
      try { data = await response.json() } catch (e) {
        if (!response.ok) throw failure('http_error')
        if (e instanceof SyntaxError) throw failure('invalid_response_json')
        throw e
      }
      checkError(data)
      const choice = data?.choices?.[0]
      if (!choice?.finish_reason) throw failure('missing_finish')
      diag.chars = choice.message?.content?.length || 0
      return { choices: [choice], usage, diag }
    }
    await readEvents(response.body, event)
    // Some compatible streams only provide [DONE]. Never guess a missing
    // terminator from a JSON-looking prefix or execute a failed stream.
    if (!finish && done) {
      let plan
      try { plan = JSON.parse(text) } catch {}
      if (Array.isArray(plan?.actions) && plan.actions.length >= 1 &&
          plan.actions.length <= 10 && plan.actions.every(a => typeof a?.op === 'string' && a.op)) {
        finish = 'stop'
        diag.done_only = true
      }
    }
    if (!finish) throw failure(done ? 'missing_finish' : 'incomplete_stream')
    if (finish === 'stop' && !text.trim()) throw failure('empty_completion')
    diag.chars = text.length
    return { choices: [{ message: { role: 'assistant', content: text }, finish_reason: finish }], usage, diag }
  } catch (e) {
    diag.kind = e.gatewayKind || (e.name === 'TimeoutError' ? 'timeout' : 'body_read')
    diag.code ||= label(e.cause?.code ?? e.code, key)
    diag.chars = text.length
    return { diag, usage }
  }
}

async function chat(url, key, body, abort, ms, cb) {
  let dispatcher, status = 0, result
  try {
    dispatcher = new EnvHttpProxyAgent({ headersTimeout: ms, bodyTimeout: ms })
    const r = await fetch(url, {
      method: 'POST', body, dispatcher, redirect: 'error',
      signal: AbortSignal.any([abort.signal, AbortSignal.timeout(ms)]),
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + key }
    })
    status = r.status
    result = await collect(r, key)
  } catch (e) {
    result = { diag: {
      kind: abort.signal.aborted ? 'cancelled' : e.name === 'TimeoutError' ? 'timeout' : 'transport',
      code: label(e.cause?.code ?? e.code, key)
    } }
  } finally {
    if (dispatcher) await dispatcher.destroy().catch(() => {})
  }
  cb(status, JSON.stringify(result))
}

module.exports = { chat, collect }
