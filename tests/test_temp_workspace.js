const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");
const { pathToFileURL } = require("node:url");
const { test } = require("node:test");

const helperUrl = pathToFileURL(path.resolve(__dirname, "../scripts/lib/temp-workspace.mjs"));
const wrapper = path.resolve(__dirname, "../scripts/with-temp.mjs");
const posix = process.platform !== "win32";

/**
 * @param {import("node:test").TestContext} t
 * @param {boolean} [autoCleanup]
 * @returns {{base: string, root: string, env: NodeJS.ProcessEnv}}
 */
function fixture(t, autoCleanup = true) {
    const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "sidecar-temp-test-")));
    const root = path.join(base, "private root");
    fs.mkdirSync(root, { mode: 0o700 });
    fs.chmodSync(root, 0o700);
    if (autoCleanup) {
        t.after(() => fs.rmSync(base, { recursive: true, force: true }));
    }
    return { base, root, env: { ...process.env, PROMPT_SIDECAR_TMP_DIR: root } };
}

/**
 * @param {string} code
 * @param {ReturnType<typeof fixture>} f
 * @returns {import("node:child_process").SpawnSyncReturns<string>}
 */
function run(code, f) {
    return spawnSync(process.execPath, [wrapper, "--", process.execPath, "-e", code], {
        cwd: f.base,
        env: f.env,
        encoding: "utf8",
        timeout: 15000,
    });
}

/**
 * @param {() => boolean} predicate
 * @param {number} [timeoutMs]
 * @returns {Promise<void>}
 */
async function until(predicate, timeoutMs = 10000) {
    const deadline = Date.now() + timeoutMs;
    while (!predicate()) {
        assert.ok(Date.now() < deadline, "timed out waiting for child readiness");
        await new Promise((resolve) => setTimeout(resolve, 20));
    }
}

/**
 * @param {number} pid
 * @returns {boolean}
 */
function alive(pid) {
    try {
        process.kill(pid, 0);
        const result = spawnSync("/bin/ps", ["-o", "stat=", "-p", String(pid)], {
            encoding: "utf8",
        });
        return result.status === 0 && !result.stdout.trim().startsWith("Z");
    } catch (error) {
        if (error.code === "ESRCH") {
            return false;
        }
        throw error;
    }
}

test("default and explicit repository roots are supported", async (t) => {
    const f = fixture(t);
    const copied = path.join(f.base, "scripts", "lib", "temp-workspace.mjs");
    fs.mkdirSync(path.dirname(copied), { recursive: true });
    fs.copyFileSync(helperUrl, copied);
    const { createTempWorkspace } = await import(pathToFileURL(copied));
    const first = createTempWorkspace("run", { env: {} });
    assert.equal(path.dirname(first.path), path.join(f.base, ".local", "tmp"));
    const second = createTempWorkspace("check", { repoRoot: f.base, env: {} });
    assert.notEqual(first.path, second.path);
    if (posix) {
        assert.equal(fs.statSync(first.path).mode & 0o777, 0o700);
        assert.equal(fs.statSync(path.dirname(first.path)).mode & 0o777, 0o700);
    }
    first.cleanup();
    second.cleanup();
});

test("absolute roots with spaces work; empty override defaults; relative roots fail", async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    const workspace = createTempWorkspace("run", { env: f.env });
    assert.equal(path.dirname(workspace.path), f.root);
    workspace.cleanup();
    const empty = createTempWorkspace("run", {
        repoRoot: f.base,
        env: { PROMPT_SIDECAR_TMP_DIR: "" },
    });
    assert.equal(path.dirname(empty.path), path.join(f.base, ".local", "tmp"));
    empty.cleanup();
    for (const value of ["relative", "~/tmp", " "]) {
        assert.throws(() => createTempWorkspace("run", {
            env: { PROMPT_SIDECAR_TMP_DIR: value },
        }), /absolute path/);
    }
});

test("unsafe prefixes are rejected without creating workspaces", async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    for (const prefix of ["", "..", "a/b", "a\\b", "a.b", "a b", "中文", "x".repeat(65)]) {
        assert.throws(() => createTempWorkspace(prefix, { env: f.env }), /prefix/);
    }
    const workspace = createTempWorkspace("ABC-123", { env: f.env });
    workspace.cleanup();
    assert.deepEqual(fs.readdirSync(f.root), []);
});

test("existing broad permissions and non-directory roots are rejected", async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    if (posix) {
        fs.chmodSync(f.root, 0o750);
        assert.throws(() => createTempWorkspace("run", { env: f.env }), /group\/other/);
        assert.equal(fs.statSync(f.root).mode & 0o777, 0o750);
        fs.chmodSync(f.root, 0o700);
    }
    const file = path.join(f.base, "file");
    fs.writeFileSync(file, "sentinel");
    assert.throws(() => createTempWorkspace("run", {
        env: { PROMPT_SIDECAR_TMP_DIR: file },
    }), /real directory/);
    assert.equal(fs.readFileSync(file, "utf8"), "sentinel");
});

test("direct symlink root is rejected, parent aliases are allowed", { skip: !posix }, async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    const link = path.join(f.base, "root-link");
    fs.symlinkSync(f.root, link);
    assert.throws(() => createTempWorkspace("run", {
        env: { PROMPT_SIDECAR_TMP_DIR: `${link}/` },
    }), /real directory/);
    const parent = path.join(f.base, "parent-link");
    fs.symlinkSync(f.base, parent);
    const workspace = createTempWorkspace("run", {
        env: { PROMPT_SIDECAR_TMP_DIR: path.join(parent, "private root") },
    });
    workspace.cleanup();
    assert.ok(fs.existsSync(f.root));
});

test("root owned by another UID is rejected", { skip: !posix }, async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    const actualUID = fs.statSync(f.root).uid;
    const mock = t.mock.method(process, "getuid", () => actualUID + 1);
    try {
        assert.throws(() => createTempWorkspace("run", { env: f.env }), /current UID/);
    } finally {
        mock.mock.restore();
    }
    assert.equal(fs.statSync(f.root).uid, actualUID);
});

test("concurrent creators share a new root and obtain unique private workspaces", async (t) => {
    const f = fixture(t);
    const root = path.join(f.base, "new-root");
    const code = `import { createTempWorkspace } from ${JSON.stringify(helperUrl.href)};
        const workspace = createTempWorkspace('run');
        console.log(workspace.path);
        workspace.cleanup();`;
    const jobs = Array.from({ length: 8 }, () => new Promise((resolve, reject) => {
        const child = spawn(process.execPath, ["--input-type=module", "-e", code], {
            env: { ...f.env, PROMPT_SIDECAR_TMP_DIR: root },
            stdio: ["ignore", "pipe", "pipe"],
        });
        let output = "";
        let errors = "";
        child.stdout.on("data", (data) => { output += data; });
        child.stderr.on("data", (data) => { errors += data; });
        child.on("error", reject);
        child.on("close", (status) => {
            if (status !== 0) {
                reject(new Error(errors));
            } else {
                resolve(output.trim());
            }
        });
    }));
    const paths = await Promise.all(jobs);
    assert.equal(new Set(paths).size, 8);
    assert.deepEqual(fs.readdirSync(root), []);
});

test("cleanup is idempotent and preserves root files, siblings and symlink targets", async (t) => {
    const f = fixture(t);
    const { createTempWorkspace } = await import(helperUrl);
    const sentinel = path.join(f.root, "sentinel");
    fs.writeFileSync(sentinel, "keep");
    const workspace = createTempWorkspace("run", { env: f.env });
    const sibling = createTempWorkspace("run", { env: f.env });
    fs.writeFileSync(path.join(workspace.path, "data"), "remove");
    if (posix) {
        fs.symlinkSync(sentinel, path.join(workspace.path, "link"));
    }
    workspace.cleanup();
    workspace.cleanup();
    assert.equal(fs.existsSync(workspace.path), false);
    assert.equal(fs.readFileSync(sentinel, "utf8"), "keep");
    assert.ok(fs.existsSync(sibling.path));
    sibling.cleanup();
});

for (const replace of ["child", "root", "symlink"]) {
    const options = { skip: replace === "symlink" && !posix };
    test(`cleanup refuses replaced ${replace}`, options, async (t) => {
        const f = fixture(t);
        const { createTempWorkspace } = await import(helperUrl);
        const workspace = createTempWorkspace("run", { env: f.env });
        const target = replace === "root" ? f.root : workspace.path;
        fs.renameSync(target, `${target}-original`);
        if (replace === "symlink") {
            fs.symlinkSync(`${target}-original`, target);
        } else {
            fs.mkdirSync(target, { mode: 0o700 });
        }
        fs.writeFileSync(path.join(target, "sentinel"), "keep");
        assert.throws(() => workspace.cleanup(), /replaced|real directory/);
        assert.equal(fs.readFileSync(path.join(target, "sentinel"), "utf8"), "keep");
        assert.ok(fs.existsSync(`${target}-original`));
    });
}

for (const status of [0, 23]) {
    test(`real wrapper inherits environment and cwd, cleans up with status ${status}`, (t) => {
        const f = fixture(t);
        fs.writeFileSync(path.join(f.root, "sentinel"), "keep");
        f.env.PYTHON_BIN = "python-for-test";
        const result = run(`
            const fs = require('node:fs');
            const names = ['TMPDIR', 'TMP', 'TEMP', 'PROMPT_SIDECAR_TMP_DIR',
                'PYTHON_BIN', 'PYTHONDONTWRITEBYTECODE'];
            const env = Object.fromEntries(names.map((name) => [name, process.env[name]]));
            console.log(JSON.stringify({ cwd: process.cwd(), env }));
            fs.writeFileSync(process.env.TMPDIR + '/data', 'temporary');
            process.exit(${status});
        `, f);
        assert.equal(result.status, status, result.stderr);
        const report = JSON.parse(result.stdout);
        assert.equal(fs.realpathSync(report.cwd), fs.realpathSync(f.base));
        assert.equal(report.env.PYTHON_BIN, "python-for-test");
        assert.equal(report.env.PYTHONDONTWRITEBYTECODE, "1");
        assert.match(path.basename(report.env.TMPDIR), /^run-/);
        for (const name of ["TMP", "TEMP", "PROMPT_SIDECAR_TMP_DIR"]) {
            assert.equal(report.env[name], report.env.TMPDIR);
        }
        assert.equal(fs.existsSync(report.env.TMPDIR), false);
        assert.deepEqual(fs.readdirSync(f.root), ["sentinel"]);
    });
}

test("missing command and failed spawn return nonzero without leaked workspace", (t) => {
    const f = fixture(t);
    for (const args of [[], ["--"], ["--", path.join(f.base, "missing-command")]]) {
        const result = spawnSync(process.execPath, [wrapper, ...args], {
            env: f.env,
            encoding: "utf8",
            timeout: 10000,
        });
        assert.notEqual(result.status, 0);
        assert.deepEqual(fs.readdirSync(f.root), []);
    }
});

test("packaging-style nested helper inherits the wrapper workspace", (t) => {
    const f = fixture(t);
    const result = run(`
        (async () => {
            const { createTempWorkspace } = await import(${JSON.stringify(helperUrl.href)});
            const nested = createTempWorkspace('package');
            console.log(JSON.stringify({ outer: process.env.TMPDIR, inner: nested.path }));
            require('node:fs').writeFileSync(nested.path + '/archive', 'artifact');
            nested.cleanup();
        })().catch(() => process.exit(1));
    `, f);
    assert.equal(result.status, 0, result.stderr);
    const report = JSON.parse(result.stdout);
    assert.equal(path.dirname(report.inner), report.outer);
    assert.equal(fs.existsSync(report.outer), false);
    assert.deepEqual(fs.readdirSync(f.root), []);
});

for (const status of [0, 29]) {
    test(`cleanup failure does not hide command status ${status}`, (t) => {
        const f = fixture(t);
        const result = run(`
            const fs = require('node:fs');
            const directory = process.env.TMPDIR;
            fs.renameSync(directory, directory + '-original');
            fs.mkdirSync(directory, { mode: 0o700 });
            fs.writeFileSync(directory + '/sentinel', 'keep');
            process.exit(${status});
        `, f);
        assert.equal(result.status, status || 1, result.stderr);
        assert.match(result.stderr, /cleanup failed/);
        const replacement = fs.readdirSync(f.root).find((name) => !name.endsWith("-original"));
        assert.equal(fs.readFileSync(path.join(f.root, replacement, "sentinel"), "utf8"), "keep");
    });
}

/**
 * Stop the wrapper gracefully even when readiness could not be decoded. It owns
 * the process group; killing only the wrapper would orphan that group.
 * @param {import("node:child_process").ChildProcess} child
 * @param {() => boolean} hasClosed
 * @returns {Promise<void>}
 */
async function stopWrapper(child, hasClosed) {
    if (!hasClosed()) {
        child.kill("SIGTERM");
        await until(hasClosed);
    }
}

for (const scenario of ["SIGINT", "SIGTERM", "missing-ready", "invalid-ready"]) {
    test(`wrapper process cleanup with ${scenario}`, {
        skip: !posix,
        timeout: 20000,
    }, async (t) => {
        const f = fixture(t, false);
        const ready = path.join(f.base, "ready.json");
        const startedFile = path.join(f.base, "started.json");
        const grandchildCode = `
            process.on('SIGTERM', () => {});
            process.on('SIGINT', () => {});
            const fs = require('node:fs');
            const report = JSON.stringify({ pid: process.pid, workspace: process.env.TMPDIR });
            fs.writeFileSync(${JSON.stringify(startedFile)}, report);
            if (${JSON.stringify(scenario)} !== 'missing-ready') {
                fs.writeFileSync(${JSON.stringify(ready)},
                    ${JSON.stringify(scenario)} === 'invalid-ready' ? '{' : report);
            }
            setInterval(() => {}, 100);
        `;
        const commandCode = `
            require('node:child_process').spawn(process.execPath,
                ['-e', ${JSON.stringify(grandchildCode)}], { stdio: 'inherit' });
            setInterval(() => {}, 100);
        `;
        const args = [wrapper, "--", process.execPath, "-e", commandCode];
        const child = spawn(process.execPath, args, {
            env: f.env,
            stdio: ["ignore", "pipe", "pipe"],
        });
        let errors = "";
        let closed = false;
        child.stderr.on("data", (data) => { errors += data; });
        const exited = new Promise((resolve, reject) => {
            child.on("error", reject);
            child.on("close", (code, exitSignal) => {
                closed = true;
                resolve({ code, exitSignal });
            });
        });
        t.after(async () => {
            // If stopping cannot be confirmed, leave the fixture for inspection.
            await stopWrapper(child, () => closed);
            fs.rmSync(f.base, { recursive: true, force: true });
        });
        await until(() => fs.existsSync(startedFile));
        const live = JSON.parse(fs.readFileSync(startedFile, "utf8"));
        assert.ok(alive(live.pid));
        const started = Date.now();
        let expectedCode = 143;
        if (scenario === "missing-ready" || scenario === "invalid-ready") {
            await assert.rejects(async () => {
                await until(() => fs.existsSync(ready), 100);
                JSON.parse(fs.readFileSync(ready, "utf8"));
            });
            // Exercise the same teardown used when a readiness assertion aborts a test.
            await stopWrapper(child, () => closed);
        } else {
            await until(() => fs.existsSync(ready));
            JSON.parse(fs.readFileSync(ready, "utf8"));
            child.kill(scenario);
            expectedCode = scenario === "SIGINT" ? 130 : 143;
        }
        const result = await exited;
        assert.equal(result.code, expectedCode, errors);
        assert.equal(result.exitSignal, null);
        assert.ok(Date.now() - started >= 800, "ignoring grandchild requires escalation");
        assert.equal(alive(live.pid), false);
        await until(() => !fs.existsSync(live.workspace) || Boolean(errors), 3000);
        assert.equal(fs.existsSync(live.workspace), false, errors);
        await until(() => fs.readdirSync(f.root).length === 0 || Boolean(errors), 3000);
        assert.deepEqual(fs.readdirSync(f.root), [], errors);
    });
}

test("a command's own signal status is preserved", { skip: !posix }, (t) => {
    const f = fixture(t);
    const result = run("process.kill(process.pid, 'SIGTERM')", f);
    assert.equal(result.status, 143, result.stderr);
    assert.deepEqual(fs.readdirSync(f.root), []);
});
