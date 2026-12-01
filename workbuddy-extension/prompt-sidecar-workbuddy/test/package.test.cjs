'use strict'

const assert = require('node:assert/strict')
const { execFile, execFileSync } = require('node:child_process')
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const test = require('node:test')
const { promisify } = require('node:util')

const repoRoot = path.resolve(__dirname, '../../..')
const sourceDir = path.join(repoRoot, 'workbuddy-extension/prompt-sidecar-workbuddy')
const script = path.join(repoRoot, 'scripts/package_workbuddy_extension.mjs')

/** @returns {{root: string, tmpRoot: string, outDir: string}} Isolated test paths. */
function createFixture() {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wb ext package '))
    const tmpRoot = fs.mkdtempSync(path.join(root, 'workspace root '))
    fs.writeFileSync(path.join(tmpRoot, 'keep.txt'), 'existing temporary root file')
    return { root, tmpRoot, outDir: path.join(root, 'release output') }
}

/**
 * @param {{tmpRoot: string, outDir: string}} fixture Isolated test paths.
 * @returns {NodeJS.ProcessEnv} Explicit packaging settings without inherited signing credentials.
 */
function packageEnv(fixture) {
    return {
        ...process.env,
        PROMPT_SIDECAR_TMP_DIR: fixture.tmpRoot,
        WBE_EXTENSION_SOURCE_DIR: sourceDir,
        WBE_EXTENSION_OUT_DIR: fixture.outDir,
        WBE_EXTENSION_SIGNING_KEY: '',
        WBE_EXTENSION_KEY_ID: 'test-ed25519',
        WBE_EXTENSION_ALLOW_UNSIGNED: '1',
        WBE_EXTENSION_PACKAGE_TYPE: 'release',
        LC_ALL: 'C',
    }
}

/**
 * @param {{tmpRoot: string}} fixture Isolated temporary root.
 * @returns {void}
 */
function assertWorkspaceClean(fixture) {
    assert.deepEqual(fs.readdirSync(fixture.tmpRoot), ['keep.txt'])
    assert.equal(fs.statSync(fixture.tmpRoot).mode & 0o777, 0o700)
    assert.equal(
        fs.readFileSync(path.join(fixture.tmpRoot, 'keep.txt'), 'utf8'),
        'existing temporary root file',
    )
}

/**
 * @param {{root: string, tmpRoot: string, outDir: string}} fixture Isolated test paths.
 * @returns {NodeJS.ProcessEnv} Environment with a tar stub that leaves a partial archive.
 */
function failingTarEnv(fixture) {
    const binDir = path.join(fixture.root, 'fake bin')
    fs.mkdirSync(binDir)
    fs.writeFileSync(path.join(binDir, 'tar'), `#!/usr/bin/env node
const fs = require('node:fs')
const path = require('node:path')
const tarPath = process.argv[3]
const staging = process.cwd()
const workspace = path.dirname(staging)
fs.writeFileSync(tarPath, 'partial archive')
fs.writeFileSync(process.env.WBE_TEST_TRACE, JSON.stringify({
    tarPath: fs.realpathSync(tarPath),
    staging,
    workspace,
    mode: fs.statSync(workspace).mode & 0o777,
    entries: fs.readdirSync(workspace).sort(),
}))
process.stderr.write('intentional tar failure')
process.exit(42)
`, { mode: 0o700 })
    return {
        ...packageEnv(fixture),
        PATH: [binDir, path.dirname(process.execPath), process.env.PATH].join(path.delimiter),
        WBE_TEST_TRACE: path.join(fixture.root, 'tar trace.json'),
    }
}

function sha256(buffer) {
    return crypto.createHash('sha256').update(buffer).digest('hex')
}

test('packages only release assets, excluding private files inside source directories', () => {
    const fixture = createFixture()
    try {
        const source = path.join(fixture.root, 'source')
        fs.cpSync(sourceDir, source, { recursive: true })
        for (const name of ['server/.env', 'server/debug.log', 'ui/session.jsonl', 'ui/private.key']) {
            fs.writeFileSync(path.join(source, name), 'private fixture')
        }
        execFileSync(process.execPath, [script], {
            env: { ...packageEnv(fixture), WBE_EXTENSION_SOURCE_DIR: source },
            stdio: 'pipe',
        })
        const release = path.join(fixture.outDir, 'prompt-sidecar-workbuddy', '1.0.0')
        const entries = execFileSync('tar', ['-tzf', path.join(release, 'extension.wbext')], {
            encoding: 'utf8',
            env: { ...process.env, LC_ALL: 'C' },
        }).trim().split('\n').sort()
        assert.deepEqual(entries, [
            'README.md', 'distribution.json', 'extension.json', 'package-metadata.json',
            'server/index.cjs', 'ui/icon.svg', 'ui/index.html',
        ])
        assertWorkspaceClean(fixture)
    } finally {
        fs.rmSync(fixture.root, { recursive: true, force: true })
    }
})

for (const linkedAsset of ['server', 'ui/index.html', 'extension.json']) {
    test(`rejects a symlinked release asset: ${linkedAsset}`, () => {
        const fixture = createFixture()
        try {
            const source = path.join(fixture.root, 'source')
            fs.cpSync(sourceDir, source, { recursive: true })
            const target = path.join(source, linkedAsset)
            const outside = path.join(fixture.root, 'outside')
            fs.renameSync(target, outside)
            fs.symlinkSync(outside, target)
            assert.throws(() => execFileSync(process.execPath, [script], {
                env: { ...packageEnv(fixture), WBE_EXTENSION_SOURCE_DIR: source },
                stdio: 'pipe',
            }), /symlink/)
            assertWorkspaceClean(fixture)
            assert.equal(fs.existsSync(fixture.outDir), false)
        } finally {
            fs.rmSync(fixture.root, { recursive: true, force: true })
        }
    })
}

test('builds a signed WorkBuddy extension package with verifiable metadata', () => {
    const fixture = createFixture()
    const tempDir = fixture.root
    try {
        const { privateKey } = crypto.generateKeyPairSync('ed25519')
        const keyFile = path.join(tempDir, 'signing-key.pem')
        fs.writeFileSync(keyFile, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 })
        const outDir = fixture.outDir
        const releaseDir = path.join(outDir, 'prompt-sidecar-workbuddy', '1.0.0')
        fs.mkdirSync(releaseDir, { recursive: true })
        fs.writeFileSync(path.join(releaseDir, 'keep.txt'), 'existing release file')
        execFileSync(process.execPath, [script], {
            cwd: repoRoot,
            env: {
                ...packageEnv(fixture),
                WBE_EXTENSION_SIGNING_KEY: keyFile,
                WBE_EXTENSION_KEY_ID: 'test-ed25519',
                WBE_EXTENSION_OUT_DIR: outDir,
                LC_ALL: 'C',
            },
            stdio: 'pipe',
        })

        assertWorkspaceClean(fixture)
        assert.equal(
            fs.readFileSync(path.join(releaseDir, 'keep.txt'), 'utf8'),
            'existing release file',
        )
        assert.deepEqual(fs.readdirSync(releaseDir).sort(), [
            'extension.wbext', 'integrity.json', 'keep.txt',
            'release-manifest.json', 'signature.json',
        ])
        const archivePath = path.join(releaseDir, 'extension.wbext')
        const integrityPath = path.join(releaseDir, 'integrity.json')
        const signaturePath = path.join(releaseDir, 'signature.json')
        assert.ok(fs.existsSync(archivePath))
        assert.ok(fs.existsSync(integrityPath))
        assert.ok(fs.existsSync(signaturePath))

        const archiveEntries = execFileSync('tar', ['-tzf', archivePath], {
            encoding: 'utf8',
            env: { ...process.env, LC_ALL: 'C' },
        }).trim().split('\n')
        assert.ok(archiveEntries.includes('extension.json'))
        assert.ok(archiveEntries.includes('server/index.cjs'))
        assert.ok(!archiveEntries.some((entry) => entry.startsWith('test/')))

        const integrityBytes = fs.readFileSync(integrityPath)
        const integrity = JSON.parse(integrityBytes)
        const signature = JSON.parse(fs.readFileSync(signaturePath, 'utf8'))
        assert.equal(integrity.schemaVersion, 1)
        assert.equal(integrity.id, 'prompt-sidecar-workbuddy')
        assert.equal(integrity.version, '1.0.0')
        assert.equal(integrity.package.sha256, sha256(fs.readFileSync(archivePath)))
        assert.deepEqual(
            integrity.files.map((entry) => entry.path),
            [...integrity.files.map((entry) => entry.path)].sort(),
        )
        assert.ok(integrity.files.some((entry) => entry.path === 'extension.json'))
        assert.ok(integrity.files.some((entry) => entry.path === 'server/index.cjs'))
        assert.ok(!integrity.files.some((entry) => entry.path.startsWith('.wbext-meta/')))
        assert.ok(!integrity.files.some((entry) => entry.path === 'archive.tar'))
        assert.ok(!integrity.files.some((entry) => entry.path.startsWith('staging/')))

        const payload = Buffer.concat([
            Buffer.from('workbuddy-extension-integrity-v1\0'),
            integrityBytes,
        ])
        const publicKey = crypto.createPublicKey(privateKey)
        assert.equal(signature.payload, 'workbuddy-extension-integrity-v1')
        assert.equal(signature.keyId, 'test-ed25519')
        assert.equal(
            crypto.verify(null, payload, publicKey, Buffer.from(signature.signature, 'base64')),
            true,
        )

        const secondOutDir = path.join(tempDir, 'release-second')
        execFileSync(process.execPath, [script], {
            cwd: repoRoot,
            env: {
                ...packageEnv(fixture),
                WBE_EXTENSION_SIGNING_KEY: keyFile,
                WBE_EXTENSION_KEY_ID: 'test-ed25519',
                WBE_EXTENSION_OUT_DIR: secondOutDir,
                LC_ALL: 'C',
            },
            stdio: 'pipe',
        })
        const secondArchive = path.join(
            secondOutDir,
            'prompt-sidecar-workbuddy',
            '1.0.0',
            'extension.wbext',
        )
        assert.equal(sha256(fs.readFileSync(secondArchive)), sha256(fs.readFileSync(archivePath)))
        assertWorkspaceClean(fixture)
    } finally {
        fs.rmSync(tempDir, { recursive: true, force: true })
    }
})

test('rejects a signing key that does not match the trusted WorkBuddy key id', () => {
    const fixture = createFixture()
    const tempDir = fixture.root
    try {
        const { privateKey } = crypto.generateKeyPairSync('ed25519')
        const keyFile = path.join(tempDir, 'signing-key.pem')
        fs.writeFileSync(keyFile, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 })
        assert.throws(() => {
            execFileSync(process.execPath, [script], {
                cwd: repoRoot,
                env: {
                    ...packageEnv(fixture),
                    WBE_EXTENSION_SIGNING_KEY: keyFile,
                    WBE_EXTENSION_KEY_ID: 'wbext-release-2026-09-v4',
                    WBE_EXTENSION_OUT_DIR: path.join(tempDir, 'release'),
                    LC_ALL: 'C',
                },
                stdio: 'pipe',
            })
        }, /does not match trusted WorkBuddy key/)
        assertWorkspaceClean(fixture)
    } finally {
        fs.rmSync(tempDir, { recursive: true, force: true })
    }
})

for (const existingTar of [false, true]) {
    test(`cleans a failed tar workspace and preserves release files (tar=${existingTar})`, () => {
        const fixture = createFixture()
        try {
            const releaseDir = path.join(fixture.outDir, 'prompt-sidecar-workbuddy', '1.0.0')
            fs.mkdirSync(releaseDir, { recursive: true })
            const previousFiles = {
                'extension.wbext': 'previous archive',
                'integrity.json': 'previous integrity',
                'signature.json': 'previous signature',
                'release-manifest.json': 'previous release manifest',
                'keep.txt': 'unrelated release file',
            }
            if (existingTar) previousFiles['.extension.tar'] = 'pre-existing tar file'
            for (const [name, content] of Object.entries(previousFiles)) {
                fs.writeFileSync(path.join(releaseDir, name), content)
            }
            const env = failingTarEnv(fixture)
            assert.throws(() => execFileSync(process.execPath, [script], {
                cwd: repoRoot,
                env,
                stdio: 'pipe',
            }), /tar failed: intentional tar failure/)

            const trace = JSON.parse(fs.readFileSync(env.WBE_TEST_TRACE, 'utf8'))
            assert.equal(
                fs.realpathSync(path.dirname(trace.workspace)),
                fs.realpathSync(fixture.tmpRoot),
            )
            assert.equal(trace.staging, path.join(trace.workspace, 'staging'))
            assert.equal(trace.tarPath, path.join(trace.workspace, 'archive.tar'))
            assert.equal(trace.mode, 0o700)
            assert.deepEqual(trace.entries, ['archive.tar', 'staging'])
            assert.equal(fs.existsSync(trace.workspace), false)
            assertWorkspaceClean(fixture)
            assert.deepEqual(fs.readdirSync(releaseDir).sort(), Object.keys(previousFiles).sort())
            for (const [name, content] of Object.entries(previousFiles)) {
                assert.equal(fs.readFileSync(path.join(releaseDir, name), 'utf8'), content)
            }
        } finally {
            fs.rmSync(fixture.root, { recursive: true, force: true })
        }
    })
}

test('preserves the packaging error when workspace cleanup also fails', () => {
    const fixture = createFixture()
    try {
        const preload = path.join(fixture.root, 'fail cleanup.cjs')
        fs.writeFileSync(preload, `
const fs = require('node:fs')
const path = require('node:path')
const remove = fs.rmSync
fs.rmSync = (target, options) => {
    if (fs.realpathSync(path.dirname(target))
        === fs.realpathSync(process.env.PROMPT_SIDECAR_TMP_DIR)) {
        throw new Error('intentional cleanup failure')
    }
    return remove(target, options)
}
require('node:module').syncBuiltinESMExports()
`)
        assert.throws(() => execFileSync(process.execPath, ['--require', preload, script], {
            cwd: repoRoot,
            env: failingTarEnv(fixture),
            stdio: 'pipe',
        }), (error) => {
            assert.match(error.stderr.toString(), /tar failed: intentional tar failure/)
            assert.doesNotMatch(error.stderr.toString(), /intentional cleanup failure/)
            return true
        })
        assert.equal(fs.readdirSync(fixture.tmpRoot).length, 2)
    } finally {
        fs.rmSync(fixture.root, { recursive: true, force: true })
    }
})

test('concurrent packages use independent workspaces under the same temporary root', async () => {
    const fixture = createFixture()
    try {
        const env = failingTarEnv(fixture)
        const runs = [0, 1].map((index) => ({
            ...env,
            WBE_EXTENSION_OUT_DIR: path.join(fixture.root, `release ${index}`),
            WBE_TEST_TRACE: path.join(fixture.root, `trace ${index}.json`),
        }))
        const results = await Promise.allSettled(runs.map((runEnv) => (
            promisify(execFile)(process.execPath, [script], { cwd: repoRoot, env: runEnv })
        )))
        for (const result of results) {
            assert.equal(result.status, 'rejected')
            assert.match(result.reason.stderr, /tar failed: intentional tar failure/)
        }
        const traces = runs.map((runEnv) => (
            JSON.parse(fs.readFileSync(runEnv.WBE_TEST_TRACE, 'utf8'))
        ))
        assert.notEqual(traces[0].workspace, traces[1].workspace)
        for (const trace of traces) {
            assert.equal(fs.existsSync(trace.workspace), false)
            assert.equal(
                fs.realpathSync(path.dirname(trace.workspace)),
                fs.realpathSync(fixture.tmpRoot),
            )
        }
        assertWorkspaceClean(fixture)
    } finally {
        fs.rmSync(fixture.root, { recursive: true, force: true })
    }
})
