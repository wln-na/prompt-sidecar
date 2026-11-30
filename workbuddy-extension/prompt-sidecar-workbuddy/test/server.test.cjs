'use strict'

const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const test = require('node:test')

const {
    activate,
    STATE_CHANGE_EVENT,
} = require('../server/index.cjs')

function createHarness(overrides = {}) {
    const calls = []
    let seq = 0
    const events = []
    const wb = {
        extensions: {
            async invoke(extensionId, method, params) {
                calls.push({ extensionId, method, params })
                if (method === 'invokeGetInfo') {
                    if (overrides.missingSession) return { ok: true, data: null }
                    if (overrides.info) return { ok: true, data: overrides.info }
                    return { ok: true, data: { info: { id: params.conversationId } } }
                }
                if (method === 'getRecentEvents') {
                    return { ok: true, data: events.slice() }
                }
                if (method === 'invokeSendPrompt') {
                    if (overrides.sendError) {
                        return { ok: false, error: overrides.sendError }
                    }
                    if (overrides.emitEvents !== false) {
                        events.push({
                            seq: ++seq,
                            event: STATE_CHANGE_EVENT,
                            category: 'lifecycle',
                            payload: {
                                conversationId: params.conversationId,
                                from: 'idle',
                                to: 'running',
                            },
                        })
                    }
                    return { ok: true, data: { conversationId: params.conversationId } }
                }
                return { ok: false, error: `unknown method ${method}` }
            },
        },
    }
    return { wb, calls }
}

async function start(t, overrides = {}) {
    const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-sidecar-ext-'))
    const tokenFile = path.join(tempDir, 'bridge.token')
    const harness = createHarness(overrides)
    const service = await activate(harness.wb, {
        port: 0,
        tokenFile,
        ackTimeoutMs: overrides.ackTimeoutMs ?? 500,
        pollIntervalMs: 10,
    })
    t.after(async () => {
        await service.dispose()
        fs.rmSync(tempDir, { recursive: true, force: true })
    })
    return {
        ...harness,
        service,
        tokenFile,
        url: `http://127.0.0.1:${service.port}`,
        token: fs.readFileSync(tokenFile, 'utf8').trim(),
    }
}

async function postPrompt(ctx, body, token = ctx.token) {
    return fetch(`${ctx.url}/prompt`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(body),
    })
}

test('creates a private token and serves health', async (t) => {
    const ctx = await start(t)
    assert.equal(fs.statSync(ctx.tokenFile).mode & 0o777, 0o600)
    const response = await fetch(`${ctx.url}/health`)
    assert.equal(response.status, 200)
    assert.deepEqual(await response.json(), {
        ok: true,
        version: '1.0.0',
        ready: true,
        pending: 0,
    })
    assert.deepEqual(ctx.service.methods.healthCheck(), {
        ok: true,
        version: '1.0.0',
        pending: 0,
    })
})

test('rejects missing bearer token', async (t) => {
    const ctx = await start(t)
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'queue',
    }, 'wrong-token')
    assert.equal(response.status, 401)
    assert.equal(ctx.calls.length, 0)
})

test('sends through edge-sync and waits for running state', async (t) => {
    const ctx = await start(t)
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'queue',
    })
    assert.equal(response.status, 200)
    const body = await response.json()
    assert.equal(body.ok, true)
    assert.equal(body.accepted, true)
    assert.equal(body.mode, 'queue')
    assert.equal(body.conversationId, 'session-1')
    assert.equal(body.state, 'running')
    const sendCall = ctx.calls.find((call) => call.method === 'invokeSendPrompt')
    assert.deepEqual(sendCall, {
        extensionId: 'edge-sync',
        method: 'invokeSendPrompt',
        params: {
            conversationId: 'session-1',
            blocks: [{ type: 'text', text: '继续' }],
            options: {},
        },
    })
})

test('accepts a running info state when the event ring is empty', async (t) => {
    const ctx = await start(t, {
        emitEvents: false,
        info: { info: { id: 'session-1', state: 'planning' } },
    })
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'queue',
    })
    assert.equal(response.status, 200)
    assert.equal((await response.json()).state, 'running')
})

test('rejects non-queue modes until steer semantics are verified', async (t) => {
    const ctx = await start(t)
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'steer',
    })
    assert.equal(response.status, 400)
    assert.equal(ctx.calls.length, 0)
})

test('rejects missing conversations before sending', async (t) => {
    const ctx = await start(t, { missingSession: true })
    const response = await postPrompt(ctx, {
        sessionId: 'missing',
        message: '继续',
        mode: 'queue',
    })
    assert.equal(response.status, 404)
    assert.equal(ctx.calls.some((call) => call.method === 'invokeSendPrompt'), false)
})

test('maps edge-sync send failures to a failure response', async (t) => {
    const ctx = await start(t, { sendError: 'native send failed' })
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'queue',
    })
    assert.equal(response.status, 502)
    const body = await response.json()
    assert.equal(body.ok, false)
    assert.match(body.error, /native send failed/)
})

test('times out instead of reporting false success', async (t) => {
    const ctx = await start(t, { emitEvents: false, ackTimeoutMs: 50 })
    const response = await postPrompt(ctx, {
        sessionId: 'session-1',
        message: '继续',
        mode: 'queue',
    })
    assert.equal(response.status, 504)
    const body = await response.json()
    assert.equal(body.ok, false)
    assert.match(body.error, /running/i)
})

test('rejects terminal conversation errors instead of waiting for timeout', async (t) => {
    const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-sidecar-ext-'))
    let seq = 0
    const events = []
    const wb = {
        extensions: {
            async invoke(_extensionId, method, params) {
                if (method === 'invokeGetInfo') {
                    return { ok: true, data: { info: { id: params.conversationId } } }
                }
                if (method === 'getRecentEvents') return { ok: true, data: events.slice() }
                if (method === 'invokeSendPrompt') {
                    events.push({
                        seq: ++seq,
                        event: STATE_CHANGE_EVENT,
                        payload: {
                            conversationId: params.conversationId,
                            to: 'failed',
                            terminalError: 'provider failed',
                        },
                    })
                    return { ok: true, data: {} }
                }
                return { ok: false, error: 'unknown method' }
            },
        },
    }
    const service = await activate(wb, {
        port: 0,
        tokenFile: path.join(tempDir, 'bridge.token'),
        ackTimeoutMs: 5000,
        pollIntervalMs: 10,
    })
    t.after(async () => {
        await service.dispose()
        fs.rmSync(tempDir, { recursive: true, force: true })
    })
    const token = fs.readFileSync(path.join(tempDir, 'bridge.token'), 'utf8').trim()
    const response = await fetch(`http://127.0.0.1:${service.port}/prompt`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ sessionId: 'session-1', message: '继续', mode: 'queue' }),
    })
    assert.equal(response.status, 502)
    assert.match((await response.json()).error, /provider failed/)
})
