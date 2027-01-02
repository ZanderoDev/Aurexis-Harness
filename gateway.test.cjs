'use strict'

const { test } = require('node:test')
const assert = require('node:assert/strict')
const { collect, chat } = require('./gateway.cjs')
const key = 'sk-test-private'
const plan = JSON.stringify({ actions: [{ op: 'read', path: 'é.png' }] })
const event = (text, finish = null) => 'data: ' + JSON.stringify({
  choices: [{ index: 0, delta: { content: text }, finish_reason: finish }]
}) + '\r\n\r\n'

function sse(input, headers = {}) {
  const bytes = Buffer.from(input)
  const stream = new ReadableStream({
    start(controller) {
      for (const b of bytes) controller.enqueue(Uint8Array.of(b))
      controller.close()
    }
  })
  return collect(new Response(stream, {
    headers: { 'content-type': 'text/event-stream', ...headers }
  }), key)
}

test('split UTF-8, CRLF, comments, multi-line data and final usage', async () => {
  const result = await sse(': ping\r\n\r\n' + event(plan.slice(0, 7)) +
    event(plan.slice(7), 'stop') + 'data: {"usage":\ndata: {"completion_tokens":42}}\n\ndata: [DONE]\n\n',
    { 'x-request-id': 'req_42' })
  assert.equal(result.choices[0].message.content, plan)
  assert.equal(result.diag.request_id, 'req_42')
  assert.equal(result.usage.completion_tokens, 42)
})

test('HTTP 200 then SSE error cannot execute even an apparently complete batch', async () => {
  const result = await sse(event(plan, 'stop') + 'event: error\ndata: ' +
    JSON.stringify({ error: { code: 'overloaded', status: 503, message: key }, request_id: 'req_45' }) +
    '\n\ndata: [DONE]\n\n')
  assert.equal(result.diag.kind, 'stream_error')
  assert.equal(result.diag.code, 'overloaded')
  assert.equal(result.diag.upstream_status, 503)
  assert.equal(result.diag.request_id, 'req_45')
  assert.equal(result.diag.chars, plan.length)
  assert.equal(result.choices, undefined)
  assert.ok(!JSON.stringify(result).includes(key))
})

test('reject malformed events, missing terminal marker and incomplete JSON', async () => {
  for (const [input, kind] of [
    ['data: {oops}\n\n', 'invalid_sse_json'],
    [event(plan), 'incomplete_stream'],
    [event('{"actions":[') + 'data: [DONE]\r\r', 'missing_finish'],
    ['event: error\ndata: bad gateway\n\n', 'stream_error'],
    ['data: {"error":{"code":"invalid_api_key"}}\n\n', 'stream_error']
  ]) {
    const result = await sse(input)
    assert.equal(result.diag.kind, kind)
    assert.equal(result.choices, undefined)
  }
})

test('accept terminal DONE without finish only with a complete action batch', async () => {
  const ok = await sse(event(plan) + 'data: [DONE]')
  assert.equal(ok.choices[0].message.content, plan)
  assert.equal(ok.diag.done_only, true)
  const cut = await sse(event(plan, 'length') + 'data: [DONE]\n\n')
  assert.equal(cut.choices[0].finish_reason, 'length')
})

test('body failure preserves usage, request id and socket code without content', async () => {
  const response = {
    status: 200, ok: true, headers: new Headers({'x-request-id': 'req_x'}),
    body: (async function * () {
      yield Buffer.from(event(plan) + 'data: {"usage":{"completion_tokens":22}}\n\n')
      throw new Error(key, { cause: { code: 'UND_ERR_SOCKET' } })
    })()
  }
  const r = await collect(response, key)
  assert.equal(r.diag.code, 'UND_ERR_SOCKET')
  assert.equal(r.diag.kind, 'body_read')
  assert.equal(r.usage.completion_tokens, 22)
  assert.equal(r.choices, undefined)
  assert.ok(!JSON.stringify(r).includes(key))
})

test('header retry-after and non-JSON upstream failure', async () => {
  const r = await collect(new Response('busy', {
    status: 429, headers: { 'retry-after': '72', 'x-request-id': 'req_72' }
  }), key)
  assert.equal(r.diag.retry_ms, 72000)
  assert.equal(r.diag.request_id, 'req_72')
  assert.equal(r.diag.kind, 'http_error')
})

test('standard Chat Completions JSON response', async () => {
  const choices = [{ finish_reason: 'stop', message: { content: plan } }]
  const r = await collect(Response.json({ choices }), key)
  assert.deepEqual(r.choices, choices)
})

test('transport failure before headers is distinct from HTTP 200 failure', async () => {
  const controller = new AbortController()
  controller.abort()
  let result
  await chat('http://127.0.0.1:1', key, '{}', controller, 2000, (status, body) => {
    result = [status, JSON.parse(body).diag.kind]
  })
  assert.deepEqual(result, [0, 'cancelled'])
})

const snapshot = content => 'data: ' + JSON.stringify({
  choices: [{ index: 0, message: { content }, finish_reason: 'stop' }]
}) + '\n\n'

test('full message after deltas produces a single batch', async () => {
  for (const prefix of ['', plan.slice(0, 9), plan]) {
    const r = await sse(event(prefix) + snapshot(plan) + 'data: [DONE]\n\n')
    assert.equal(r.choices[0].message.content, plan)
    assert.equal(r.diag.chars, plan.length)
  }
})

test('conflicting snapshots or extra deltas cannot execute', async () => {
  for (const [raw, kind] of [
    [event(plan) + snapshot('{"actions":[]}'), 'conflicting_snapshot'],
    [snapshot(plan) + event(plan, 'stop'), 'delta_after_snapshot']
  ]) {
    const r = await sse(raw)
    assert.equal(r.diag.kind, kind)
    assert.equal(r.choices, undefined)
  }
})
