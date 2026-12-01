const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const pluginDir = path.join(__dirname, '../dsh-plugin/prompt-sidecar-bridge');
const packageJson = JSON.parse(fs.readFileSync(path.join(pluginDir, 'package.json'), 'utf8'));
const source = fs.readFileSync(path.join(pluginDir, 'index.js'), 'utf8');
const detail = fs.readFileSync(path.join(pluginDir, 'docs/DETAIL.md'), 'utf8');

test('plugin health version matches package metadata', () => {
    assert.match(source, new RegExp(`const VERSION = '${packageJson.version.replaceAll('.', '\\.')}'`));
});

test('plugin descriptions advertise health checks and prompt delivery', () => {
    assert.match(packageJson.description, /health checks?/i);
    assert.match(packageJson.description, /queue\/steer/i);
    for (const locale of ['zh', 'en']) {
        const metadata = JSON.parse(
            fs.readFileSync(path.join(pluginDir, `locale/${locale}.json`), 'utf8'),
        );
        const description = metadata.meta.description;
        assert.match(description, /health|健康检查/i);
        assert.match(description, /queue/i);
        assert.match(description, /steer/i);
        assert.match(description, /resume/i);
    }
});

test('plugin detail documents the current endpoints and writeback boundaries', () => {
    for (const expected of [
        '127.0.0.1:8766',
        'GET /health',
        'POST /prompt',
        'queue',
        'steer',
        'clientTimeZone',
        '不负责列出会话或读取上下文',
    ]) {
        assert.ok(detail.includes(expected), `DETAIL.md must mention ${expected}`);
    }
});
