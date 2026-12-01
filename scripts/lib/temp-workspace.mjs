import {
    chmodSync,
    lstatSync,
    mkdirSync,
    mkdtempSync,
    rmSync,
} from "node:fs";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const defaultRepoRoot = fileURLToPath(new URL("../../", import.meta.url));

/**
 * Validate the final path component, allowing aliases in parents (such as macOS /tmp).
 * Windows has no POSIX UID/mode guarantee; access there depends on the user's ACLs.
 * @param {string} directory
 * @returns {import("node:fs").BigIntStats}
 */
function inspectDirectory(directory) {
    const stat = lstatSync(directory, { bigint: true });
    if (!stat.isDirectory() || stat.isSymbolicLink()) {
        throw new Error(`Temporary directory must be a real directory: ${directory}`);
    }
    if (typeof process.getuid === "function" && stat.uid !== BigInt(process.getuid())) {
        throw new Error(`Temporary directory must be owned by the current UID: ${directory}`);
    }
    if (process.platform !== "win32" && (stat.mode & 0o077n) !== 0n) {
        throw new Error(`Temporary directory must deny group/other access: ${directory}`);
    }
    return stat;
}

/**
 * @param {import("node:fs").BigIntStats} actual
 * @param {import("node:fs").BigIntStats} expected
 * @param {string} directory
 * @returns {void}
 */
function assertIdentity(actual, expected, directory) {
    if (actual.dev !== expected.dev || actual.ino !== expected.ino) {
        throw new Error(`Temporary directory was replaced; refusing cleanup: ${directory}`);
    }
}

/**
 * Create a private workspace for development scripts. Never chmod an existing root.
 * Identity checks detect replacement between calls, not malicious concurrent changes
 * by the same UID. This is not a sandbox against the command being wrapped.
 *
 * @param {string} prefix ASCII letters, digits and hyphens, 1 to 64 characters.
 * @param {{repoRoot?: string, env?: NodeJS.ProcessEnv}} [options]
 * @returns {{path: string, cleanup: () => void}}
 */
export function createTempWorkspace(prefix, {
    repoRoot = defaultRepoRoot, env = process.env,
} = {}) {
    if (typeof prefix !== "string" || !/^[A-Za-z0-9-]{1,64}$/.test(prefix)) {
        throw new Error("Temporary workspace prefix must be 1-64 ASCII letters, digits or hyphens");
    }
    const override = env.PROMPT_SIDECAR_TMP_DIR;
    if (override && (typeof override !== "string" || !isAbsolute(override))) {
        throw new Error("PROMPT_SIDECAR_TMP_DIR must be an absolute path (no ~ expansion)");
    }
    const root = resolve(override || join(repoRoot, ".local", "tmp"));
    mkdirSync(dirname(root), { recursive: true, mode: 0o700 });
    try {
        mkdirSync(root, { mode: 0o700 });
        // Only this branch created the root. Make its mode independent of the umask.
        chmodSync(root, 0o700);
    } catch (error) {
        if (error.code !== "EEXIST") {
            throw error;
        }
    }
    // Also recheck after EEXIST: another creator may have won the mkdir race.
    const rootIdentity = inspectDirectory(root);
    const path = mkdtempSync(join(root, `${prefix}-`));
    chmodSync(path, 0o700);
    const childIdentity = inspectDirectory(path);
    assertIdentity(inspectDirectory(root), rootIdentity, root);
    let cleaned = false;

    /** @returns {void} */
    function cleanup() {
        if (cleaned) {
            return;
        }
        try {
            assertIdentity(inspectDirectory(root), rootIdentity, root);
            assertIdentity(inspectDirectory(path), childIdentity, path);
        } catch (error) {
            if (error.code === "ENOENT") {
                cleaned = true;
                return;
            }
            throw error;
        }
        if (path === root || dirname(path) !== root) {
            throw new Error("Refusing to remove a temporary root or sibling");
        }
        rmSync(path, { recursive: true, force: false });
        cleaned = true;
    }

    return { path, cleanup };
}
