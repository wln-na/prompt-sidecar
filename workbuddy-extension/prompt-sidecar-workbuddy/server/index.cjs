'use strict'

const { createServer } = require('node:http')
const { randomBytes, randomUUID } = require('node:crypto')
const {
    closeSync,
    constants,
    fchmodSync,
    fstatSync,
    ftruncateSync,
    mkdirSync,
    openSync,
    readFileSync,
    writeSync,
} = require('node:fs')
const { homedir } = require('node:os')
const { dirname, join, resolve } = require('node:path')

const VERSION = '1.0.0'
const DEFAULT_PORT = 8767
const MAX_BODY_BYTES = 2 * 1024 * 1024
const EDGE_SYNC_EXTENSION_ID = 'edge-sync'
const STATE_CHANGE_EVENT = 'wb:conversation:stateChange'
const DEFAULT_ACK_TIMEOUT_MS = 15000
const DEFAULT_POLL_INTERVAL_MS = 100

function expandHome(value) {
    if (!value) return value
    if (value === '~') return homedir()
    if (value.startsWith('~/')) return join(homedir(), value.slice(2))
    return value
}

function ensureToken(tokenFile) {
    const target = resolve(expandHome(tokenFile))
    mkdirSync(dirname(target), { recursive: true })
    const fd = openSync(target, constants.O_RDWR | constants.O_CREAT | constants.O_NOFOLLOW, 0o600)
    try {
        if (!fstatSync(fd).isFile()) throw new Error('Token must be a regular file')
        fchmodSync(fd, 0o600)
        const existing = readFileSync(fd, 'utf8').trim()
        if (existing) return { token: existing, path: target }
        const token = randomBytes(32).toString('hex')
        ftruncateSync(fd, 0)
        writeSync(fd, `${token}\n`, 0, 'utf8')
        return { token, path: target }
    } finally {
        closeSync(fd)
    }
}

function readBody(req, limit = MAX_BODY_BYTES) {
    return new Promise((resolvePromise, reject) => {
        let size = 0
        const chunks = []
        req.on('data', (chunk) => {
            size += chunk.length
            if (size > limit) {
                reject(new HttpError(413, 'body too large'))
                req.destroy()
                return
            }
            chunks.push(chunk)
        })
        req.on('end', () => resolvePromise(Buffer.concat(chunks).toString('utf8')))
        req.on('error', (error) => reject(error))
    })
}

function bearerToken(req) {
    const header = req.headers.authorization || ''
    return header.startsWith('Bearer ') ? header.slice(7).trim() : ''
}

function respondJson(res, status, payload) {
    if (res.headersSent || res.destroyed) return
    const body = JSON.stringify(payload)
    res.writeHead(status, {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': Buffer.byteLength(body),
        'Cache-Control': 'no-store',
    })
    res.end(body)
}

function errorMessage(error) {
    return error instanceof Error ? error.message : String(error)
}

class HttpError extends Error {
    constructor(status, message) {
        super(message)
        this.status = status
    }
}

class TimeoutError extends Error {}

function stateIsActive(value) {
    return /^(running|streaming|working|active|planning|thinking|responding|executing|processing|in_progress|in-progress|pending)$/i.test(
        String(value || ''),
    )
}

function eventConversationId(record) {
    const payload = record?.payload
    return payload && typeof payload === 'object' && typeof payload.conversationId === 'string'
        ? payload.conversationId
        : ''
}

function eventSequence(record) {
    return Number.isSafeInteger(record?.seq) ? record.seq : 0
}

function infoShowsRunning(data) {
    const info = data?.info && typeof data.info === 'object' ? data.info : data
    return [
        info?.status,
        info?.state,
        info?.runtimeStatus,
        info?.requestState,
        info?.info?.status,
        info?.info?.state,
    ].some(stateIsActive)
}

async function invokeEdgeSync(wb, method, params) {
    let response
    try {
        response = await wb.extensions.invoke(EDGE_SYNC_EXTENSION_ID, method, params)
    } catch (error) {
        throw new Error(`WorkBuddy edge-sync.${method} failed: ${errorMessage(error)}`)
    }
    if (!response || typeof response !== 'object') {
        throw new Error(`WorkBuddy edge-sync.${method} returned an invalid response`)
    }
    if (response.ok !== true) {
        throw new Error(
            `WorkBuddy edge-sync.${method} rejected: ${String(response.error || 'unknown error')}`,
        )
    }
    return response.data
}

async function readRecentEvents(wb, limit = 100) {
    const events = await invokeEdgeSync(wb, 'getRecentEvents', { limit })
    return Array.isArray(events) ? events : []
}

async function eventBaseline(wb) {
    try {
        const events = await readRecentEvents(wb)
        return events.reduce((max, event) => Math.max(max, eventSequence(event)), 0)
    } catch {
        return 0
    }
}

async function waitForRunning(
    wb,
    conversationId,
    baselineSeq,
    timeoutMs,
    pollIntervalMs,
) {
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
        const events = await readRecentEvents(wb)
        for (const event of events) {
            if (eventSequence(event) <= baselineSeq) continue
            if (eventConversationId(event) !== conversationId) continue
            if (event?.event !== STATE_CHANGE_EVENT) continue
            const payload = event.payload || {}
            if (payload.terminalError || ['error', 'failed', 'terminated'].includes(payload.to)) {
                throw new Error(`WorkBuddy conversation failed: ${String(payload.terminalError || payload.to)}`)
            }
            if (stateIsActive(payload.to) || stateIsActive(payload.current)) {
                return { state: 'running', event: event.event }
            }
        }

        const info = await invokeEdgeSync(wb, 'invokeGetInfo', { conversationId })
        if (infoShowsRunning(info)) return { state: 'running', event: 'conversation.info' }
        await new Promise((resolvePromise) => setTimeout(resolvePromise, pollIntervalMs))
    }
    throw new TimeoutError('Timed out waiting for WorkBuddy conversation to enter running state')
}

async function listen(server, port) {
    await new Promise((resolvePromise, reject) => {
        const onError = (error) => {
            server.off('listening', onListening)
            reject(error)
        }
        const onListening = () => {
            server.off('error', onError)
            resolvePromise()
        }
        server.once('error', onError)
        server.once('listening', onListening)
        server.listen({ host: '127.0.0.1', port })
    })
}

async function activate(wb, config = {}) {
    if (!wb?.extensions || typeof wb.extensions.invoke !== 'function') {
        throw new Error('WorkBuddy extensions.invoke is unavailable')
    }

    const port = Number.isInteger(config.port) ? config.port : DEFAULT_PORT
    const ackTimeoutMs = Number(config.ackTimeoutMs) > 0
        ? Number(config.ackTimeoutMs)
        : DEFAULT_ACK_TIMEOUT_MS
    const pollIntervalMs = Number(config.pollIntervalMs) > 0
        ? Number(config.pollIntervalMs)
        : DEFAULT_POLL_INTERVAL_MS
    const tokenFile = config.tokenFile || '~/.workbuddy/prompt-sidecar-bridge.token'
    const { token, path: tokenPath } = ensureToken(tokenFile)
    const pendingByConversation = new Map()

    const server = createServer(async (req, res) => {
        let url
        try {
            url = new URL(req.url || '/', 'http://127.0.0.1')
        } catch {
            respondJson(res, 400, { ok: false, error: 'invalid url' })
            return
        }

        if (req.method === 'GET' && url.pathname === '/health') {
            respondJson(res, 200, {
                ok: true,
                version: VERSION,
                ready: true,
                pending: pendingByConversation.size,
            })
            return
        }

        if (req.method !== 'POST' || url.pathname !== '/prompt') {
            respondJson(res, 404, { ok: false, error: 'not found' })
            return
        }

        if (bearerToken(req) !== token) {
            respondJson(res, 401, { ok: false, error: 'invalid token' })
            return
        }

        let request
        try {
            request = JSON.parse(await readBody(req))
        } catch (error) {
            const status = error instanceof HttpError ? error.status : 400
            respondJson(res, status, { ok: false, error: errorMessage(error) })
            return
        }

        const sessionId = String(request?.sessionId || '').trim()
        const message = String(request?.message || '')
        const mode = String(request?.mode || 'queue').trim()
        const requestId = String(request?.requestId || randomUUID())
        if (!sessionId) {
            respondJson(res, 400, { ok: false, error: 'sessionId is required' })
            return
        }
        if (!message.trim()) {
            respondJson(res, 400, { ok: false, error: 'message is required' })
            return
        }
        if (mode !== 'queue') {
            respondJson(res, 400, {
                ok: false,
                error: 'Only queue mode is supported until steer semantics are verified',
            })
            return
        }
        if (pendingByConversation.has(sessionId)) {
            respondJson(res, 409, {
                ok: false,
                error: 'A prompt is already being confirmed for this conversation',
            })
            return
        }

        pendingByConversation.set(sessionId, requestId)
        try {
            const conversation = await invokeEdgeSync(wb, 'invokeGetInfo', {
                conversationId: sessionId,
            })
            if (!conversation) {
                throw new HttpError(404, 'conversation not found')
            }

            const baselineSeq = await eventBaseline(wb)
            await invokeEdgeSync(wb, 'invokeSendPrompt', {
                conversationId: sessionId,
                blocks: [{ type: 'text', text: message }],
                options: {},
            })
            const accepted = await waitForRunning(
                wb,
                sessionId,
                baselineSeq,
                ackTimeoutMs,
                pollIntervalMs,
            )
            respondJson(res, 200, {
                ok: true,
                accepted: true,
                requestId,
                conversationId: sessionId,
                mode: 'queue',
                state: accepted.state,
            })
        } catch (error) {
            const status = error instanceof HttpError
                ? error.status
                : error instanceof TimeoutError
                    ? 504
                    : 502
            respondJson(res, status, { ok: false, error: errorMessage(error) })
        } finally {
            pendingByConversation.delete(sessionId)
        }
    })

    try {
        await listen(server, port)
    } catch (error) {
        throw new Error(`Unable to listen on 127.0.0.1:${port}: ${errorMessage(error)}`)
    }

    const address = server.address()
    const actualPort = address && typeof address === 'object' ? address.port : port
    console.info(`[prompt-sidecar-workbuddy] listening on 127.0.0.1:${actualPort}`)

    return {
        port: actualPort,
        tokenFile: tokenPath,
        methods: {
            healthCheck() {
                return {
                    ok: true,
                    version: VERSION,
                    pending: pendingByConversation.size,
                }
            },
        },
        async dispose() {
            await new Promise((resolvePromise) => {
                server.close(() => resolvePromise())
                server.closeAllConnections?.()
            })
        },
    }
}

module.exports = {
    VERSION,
    DEFAULT_PORT,
    EDGE_SYNC_EXTENSION_ID,
    STATE_CHANGE_EVENT,
    activate,
}
