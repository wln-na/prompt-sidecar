import { spawnSync } from 'node:child_process'
import { createHash, createPublicKey, sign, verify } from 'node:crypto'
import {
    cpSync,
    existsSync,
    lstatSync,
    mkdirSync,
    readFileSync,
    readdirSync,
    statSync,
    utimesSync,
    writeFileSync,
} from 'node:fs'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gzipSync } from 'node:zlib'
import { createTempWorkspace } from './lib/temp-workspace.mjs'

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const sourceDir = resolve(
    process.env.WBE_EXTENSION_SOURCE_DIR
        || join(repoRoot, 'workbuddy-extension', 'prompt-sidecar-workbuddy'),
)
const outRoot = resolve(
    process.env.WBE_EXTENSION_OUT_DIR
        || join(repoRoot, 'dist', 'workbuddy-extension'),
)
const keyFile = process.env.WBE_EXTENSION_SIGNING_KEY || ''
const keyId = process.env.WBE_EXTENSION_KEY_ID || 'wbext-release-2026-09-v4'
const allowUnsigned = process.env.WBE_EXTENSION_ALLOW_UNSIGNED === '1'
const packageType = process.env.WBE_EXTENSION_PACKAGE_TYPE || 'release'
const releaseFiles = [
    'extension.json', 'distribution.json', 'package-metadata.json', 'README.md',
    'server/index.cjs', 'ui/index.html', 'ui/icon.svg',
]
const trustedPublicKeys = {
    'wbext-release-2026-09-v4': {
        kty: 'OKP',
        crv: 'Ed25519',
        x: 'Kljc3ZOFXHHf0tJNFymPjPBIsP6Xsp5VuxxavsQrOz8',
    },
}

function fail(message) {
    throw new Error(message)
}

function sha256(buffer) {
    return createHash('sha256').update(buffer).digest('hex')
}

function readJson(path) {
    try {
        return JSON.parse(readFileSync(path, 'utf8'))
    } catch (error) {
        fail(`Invalid JSON at ${path}: ${error.message}`)
    }
}

function walkFiles(root) {
    const files = []
    const visit = (directory) => {
        for (const name of readdirSync(directory).sort()) {
            const fullPath = join(directory, name)
            const stat = statSync(fullPath)
            if (stat.isDirectory()) {
                visit(fullPath)
            } else if (stat.isFile()) {
                files.push(relative(root, fullPath).split(sep).join('/'))
            }
        }
    }
    visit(root)
    return files.sort()
}

function setFixedTimes(root) {
    const fixed = new Date('2020-01-01T00:00:00.000Z')
    const visit = (directory) => {
        for (const name of readdirSync(directory)) {
            const fullPath = join(directory, name)
            const stat = statSync(fullPath)
            if (stat.isDirectory()) visit(fullPath)
            utimesSync(fullPath, fixed, fixed)
        }
        utimesSync(directory, fixed, fixed)
    }
    visit(root)
}

if (!existsSync(sourceDir)) fail(`Extension source directory does not exist: ${sourceDir}`)
if (lstatSync(sourceDir).isSymbolicLink()) fail('Extension source must not be a symlink')
for (const item of releaseFiles) {
    let source = sourceDir
    for (const segment of item.split('/')) {
        source = join(source, segment)
        if (!existsSync(source)) fail(`Missing release item: ${item}`)
        if (lstatSync(source).isSymbolicLink()) fail(`Release item must not be a symlink: ${item}`)
    }
    if (!lstatSync(source).isFile()) fail(`Release item must be a regular file: ${item}`)
}
const manifest = readJson(join(sourceDir, 'extension.json'))
const distribution = readJson(join(sourceDir, 'distribution.json'))
const packageMetadata = readJson(join(sourceDir, 'package-metadata.json'))
if (!/^[a-z][a-z0-9-]{0,127}$/.test(manifest.id || '')) fail('Invalid extension id')
if (!/^\d+\.\d+\.\d+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/.test(manifest.version || '')) {
    fail('Invalid extension version')
}
if (distribution.extensionId !== manifest.id || distribution.version !== manifest.version) {
    fail('distribution.json does not match extension.json')
}
if (distribution.kind !== 'platform') fail('Only platform extensions are distributable here')
if (!Array.isArray(distribution.grantedPermissions) || distribution.grantedPermissions.includes('*')) {
    fail('Platform extensions must declare exact permissions, not wildcard access')
}
if (manifest.service?.process !== 'fork') fail('WorkBuddy bridge must use a forked service process')
if (
    packageMetadata.package?.namespace !== 'workbuddy-extension'
    || packageMetadata.package?.id !== manifest.id
    || packageMetadata.package?.version !== manifest.version
    || packageMetadata.handler?.kind !== 'workbuddy-extension'
    || packageMetadata.handler?.descriptor !== 'extension.json'
) {
    fail('package-metadata.json does not match extension.json')
}
if (!keyFile && !allowUnsigned) {
    fail(
        'Set WBE_EXTENSION_SIGNING_KEY to sign the release, or '
        + 'WBE_EXTENSION_ALLOW_UNSIGNED=1 for local verification',
    )
}

const workspace = createTempWorkspace('workbuddy', { repoRoot })
const stagingRoot = join(workspace.path, 'staging')
const releaseDir = join(outRoot, manifest.id, manifest.version)
const archivePath = join(releaseDir, 'extension.wbext')
let packagingFailed = false
try {
    mkdirSync(stagingRoot, { recursive: true })
    for (const item of releaseFiles) {
        const source = join(sourceDir, item)
        const destination = join(stagingRoot, item)
        mkdirSync(dirname(destination), { recursive: true })
        cpSync(source, destination)
    }
    setFixedTimes(stagingRoot)
    mkdirSync(releaseDir, { recursive: true })
    const tarPath = join(workspace.path, 'archive.tar')
    const tar = spawnSync('tar', ['-cf', tarPath, '--format=ustar', ...releaseFiles], {
        cwd: stagingRoot,
        env: { ...process.env, COPYFILE_DISABLE: '1', LC_ALL: 'C' },
        encoding: 'utf8',
    })
    if (tar.status !== 0) {
        fail(`tar failed: ${(tar.stderr || tar.stdout || '').trim()}`)
    }
    const gzip = gzipSync(readFileSync(tarPath), { level: 9 })
    gzip[4] = 0
    gzip[5] = 0
    gzip[6] = 0
    gzip[7] = 0
    writeFileSync(archivePath, gzip)

    const archive = readFileSync(archivePath)
    const files = walkFiles(stagingRoot).map((filePath) => {
        const content = readFileSync(join(stagingRoot, filePath))
        return { path: filePath, size: content.length, sha256: sha256(content) }
    })
    const integrity = {
        schemaVersion: 1,
        id: manifest.id,
        version: manifest.version,
        packageType,
        package: { sha256: sha256(archive), size: archive.length },
        files,
        signing: { algorithm: 'Ed25519', keyId },
    }
    const integrityBytes = Buffer.from(`${JSON.stringify(integrity, null, 2)}\n`, 'utf8')
    writeFileSync(join(releaseDir, 'integrity.json'), integrityBytes)

    let signature = null
    if (keyFile) {
        const payload = Buffer.concat([
            Buffer.from('workbuddy-extension-integrity-v1\0', 'utf8'),
            integrityBytes,
        ])
        const signatureValue = sign(null, payload, readFileSync(keyFile))
        const trustedKey = trustedPublicKeys[keyId]
        if (trustedKey) {
            const verified = verify(
                null,
                payload,
                createPublicKey({ key: trustedKey, format: 'jwk' }),
                signatureValue,
            )
            if (!verified) fail(`Signing key does not match trusted WorkBuddy key: ${keyId}`)
        }
        signature = {
            schemaVersion: 1,
            algorithm: 'Ed25519',
            payload: 'workbuddy-extension-integrity-v1',
            keyId,
            signature: signatureValue.toString('base64'),
        }
        writeFileSync(
            join(releaseDir, 'signature.json'),
            `${JSON.stringify(signature, null, 2)}\n`,
        )
    }

    const releaseManifest = {
        schemaVersion: 1,
        id: manifest.id,
        version: manifest.version,
        packageType,
        archive: 'extension.wbext',
        integrity: 'integrity.json',
        signature: signature ? 'signature.json' : null,
        sha256: integrity.package.sha256,
        size: integrity.package.size,
        keyId: signature ? keyId : null,
    }
    writeFileSync(
        join(releaseDir, 'release-manifest.json'),
        `${JSON.stringify(releaseManifest, null, 2)}\n`,
    )
    console.log(JSON.stringify({
        ok: true,
        releaseDir,
        archivePath,
        signed: Boolean(signature),
        sha256: integrity.package.sha256,
        keyId: signature ? keyId : null,
    }, null, 2))
} catch (error) {
    packagingFailed = true
    throw error
} finally {
    try {
        workspace.cleanup()
    } catch (error) {
        // Preserve the original packaging error if cleanup also fails.
        if (!packagingFailed) throw error
    }
}
