const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

test('authenticated DSH catalog request delegates by exact session to the native service', async () => {
    const { apply } = await import('../dsh-plugin/prompt-sidecar-bridge/index.js');
    const temp = await fs.mkdtemp(path.join(os.tmpdir(), 'dsh-skills-'));
    const port = await new Promise(resolve => {
        const probe = net.createServer().listen(0, '127.0.0.1', () => {
            const port = probe.address().port;
            probe.close(() => resolve(port));
        });
    });
    const tokenFile = path.join(temp, 'token');
    const calls = [];
    let ready;
    const listening = new Promise(resolve => { ready = resolve; });
    const cleanup = apply({
        logger: { info(message) { if (message.includes('listening on')) ready(); } },
        sessionSkillCatalog: {
            list({ sessionId }, signal) {
                assert.ok(signal instanceof AbortSignal);
                calls.push(sessionId);
                return { skills: [{ name: 'upgrade-check', modelInvocable: false }] };
            },
        },
        sessionController: { prompt() { assert.fail('a catalog read must not submit a prompt'); } },
    }, { port, tokenFile });
    try {
        await listening;
        const token = (await fs.readFile(tokenFile, 'utf8')).trim();
        const query = (sessionId, key) => fetch(`http://127.0.0.1:${port}/skills`, {
            method: 'POST', body: JSON.stringify({ sessionId }),
            headers: { Authorization: `Bearer ${key}` },
        });
        assert.equal((await query('one', 'wrong')).status, 401);
        assert.equal((await query('../one', token)).status, 400);
        const response = await query('bound-session', token);
        assert.equal(response.status, 200);
        assert.deepEqual(await response.json(), {
            ok: true, skills: [{ name: 'upgrade-check', modelInvocable: false }],
        });
        assert.deepEqual(calls, ['bound-session']);
    } finally {
        cleanup();
        await fs.rm(temp, { recursive: true, force: true });
    }
});
