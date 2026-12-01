'use strict'

const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const test = require('node:test')

const root = path.resolve(__dirname, '..')
const readJson = (name) => JSON.parse(fs.readFileSync(path.join(root, name), 'utf8'))

test('declares a resident, non-wildcard platform service', () => {
    const manifest = readJson('extension.json')
    const distribution = readJson('distribution.json')
    const metadata = readJson('package-metadata.json')

    assert.equal(manifest.id, 'prompt-sidecar-workbuddy')
    assert.equal(manifest.version, '1.0.0')
    assert.deepEqual(manifest.service, {
        entry: './server/index.cjs',
        process: 'fork',
    })
    assert.ok(fs.existsSync(path.join(root, manifest.service.entry)))
    assert.equal(manifest.ui.entry.url, './ui/index.html')
    assert.ok(fs.existsSync(path.join(root, manifest.ui.entry.url)))

    assert.equal(distribution.kind, 'platform')
    assert.equal(distribution.resident, true)
    assert.equal(distribution.status, 'active')
    assert.deepEqual(distribution.processPolicy, { server: 'fork' })
    assert.deepEqual(distribution.grantedPermissions, ['extensions.invoke'])
    assert.ok(!distribution.grantedPermissions.includes('*'))
    assert.equal('grantedEvents' in distribution, false)

    assert.deepEqual(metadata.package, {
        namespace: 'workbuddy-extension',
        id: manifest.id,
        version: manifest.version,
    })
})

test('runtime uses the native conversation API and loopback listener', () => {
    const source = fs.readFileSync(path.join(root, 'server/index.cjs'), 'utf8')
    assert.match(source, /wb\.extensions\.invoke/)
    assert.match(source, /edge-sync/)
    assert.match(source, /host: '127\.0\.0\.1'/)
    assert.doesNotMatch(source, /codebuddy-lite-wb/)
})
