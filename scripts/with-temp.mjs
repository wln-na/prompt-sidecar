#!/usr/bin/env node
import { execFileSync, spawn } from "node:child_process";
import { constants } from "node:os";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { createTempWorkspace } from "./lib/temp-workspace.mjs";

const isPosix = process.platform !== "win32";
const killDelayMs = 1000;
const stopTimeoutMs = 6000;

/**
 * Zombies cannot use the workspace but may keep kill(-pgid, 0) succeeding on Linux
 * until their new parent reaps them. ps is the macOS/Linux fallback for that case.
 * If ps is unavailable, conservatively keep waiting and retain the workspace.
 * @param {number} pid
 * @returns {boolean}
 */
function groupIsRunning(pid) {
    try {
        process.kill(-pid, 0);
    } catch (error) {
        if (error.code === "ESRCH") {
            return false;
        }
        if (error.code !== "EPERM") throw error;
        // macOS can deny a group liveness probe even for an owned descendant
        // group. Fall through to ps rather than treating the process as stopped.
    }
    try {
        const rows = execFileSync("/bin/ps", ["-A", "-o", "pgid=,stat="], {
            encoding: "utf8",
            timeout: 1000,
            maxBuffer: 8 * 1024 * 1024,
            stdio: ["ignore", "pipe", "ignore"],
        });
        return rows.split("\n").some((row) => {
            const [group, state] = row.trim().split(/\s+/);
            return Number(group) === pid && state && !state.startsWith("Z");
        });
    } catch {
        return true;
    }
}

/**
 * Return live PIDs in a process group, or null when ps cannot be inspected.
 * @param {number} pid
 * @returns {number[] | null}
 */
function processGroupPids(pid) {
    try {
        const rows = execFileSync("/bin/ps", ["-A", "-o", "pid=,pgid=,stat="], {
            encoding: "utf8",
            timeout: 1000,
            maxBuffer: 8 * 1024 * 1024,
            stdio: ["ignore", "pipe", "ignore"],
        });
        return rows.split("\n").flatMap((row) => {
            const [childPid, group, state] = row.trim().split(/\s+/);
            if (Number(group) !== pid || !state || state.startsWith("Z")) return [];
            const numericPid = Number(childPid);
            return Number.isInteger(numericPid) && numericPid > 0 ? [numericPid] : [];
        });
    } catch {
        return null;
    }
}

/**
 * Prefer the process group signal, but fall back to individual live PIDs when
 * macOS reports EPERM for a group that still contains the wrapper's descendants.
 * @param {number} pid
 * @param {NodeJS.Signals} signal
 * @returns {void}
 */
function signalProcessGroup(pid, signal) {
    const pids = processGroupPids(pid);
    if (pids !== null) {
        if (!pids.length) return;
        let lastError;
        for (const childPid of pids) {
            try {
                process.kill(childPid, signal);
            } catch (childError) {
                if (childError.code !== "ESRCH") {
                    console.error(
                        `with-temp: ${signal} pid ${childPid} in group ${pid}: ${childError.code}`,
                    );
                    lastError = childError;
                }
            }
        }
        if (lastError) throw lastError;
        return;
    }
    try {
        process.kill(-pid, signal);
    } catch (error) {
        if (error.code !== "ESRCH") throw error;
    }
}

/**
 * @param {NodeJS.Signals} signal
 * @returns {number}
 */
function signalExitCode(signal) {
    return 128 + (constants.signals[signal] || 1);
}

/**
 * Run one command per wrapper process. POSIX children share a new process group;
 * descendants that deliberately leave it are outside this development helper's scope.
 * Windows forwards signals to the direct child only, without process-tree guarantees.
 * SIGKILL of the wrapper itself cannot trigger cleanup.
 *
 * @param {string} command
 * @param {string[]} [args]
 * @param {{env?: NodeJS.ProcessEnv, cwd?: string, repoRoot?: string, prefix?: string}} [options]
 * @returns {Promise<number>} Command status, or 1 for setup/cleanup failure, 2 for missing command.
 */
export async function runWithTemp(command, args = [], {
    env = process.env,
    cwd = process.cwd(),
    repoRoot,
    prefix = "run",
} = {}) {
    if (!command) {
        console.error("Usage: node scripts/with-temp.mjs -- COMMAND [ARGS...]");
        return 2;
    }
    let workspace;
    try {
        workspace = createTempWorkspace(prefix, { repoRoot, env });
    } catch (error) {
        console.error(`with-temp: ${error.message}`);
        return 1;
    }

    /** @type {import("node:child_process").ChildProcess | undefined} */
    let child;
    /** @type {NodeJS.Signals | undefined} */
    let receivedSignal;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let killTimer;
    let stopped = false;
    let status = 1;
    let shutdownError;

    /**
     * @param {NodeJS.Signals} signal
     * @returns {void}
     */
    function sendSignal(signal) {
        if (!child?.pid) {
            return;
        }
        try {
            if (isPosix) {
                signalProcessGroup(child.pid, signal);
            } else {
                child.kill(signal);
            }
        } catch (error) {
            if (error.code !== "ESRCH") {
                shutdownError = error;
            }
        }
    }

    /**
     * @param {NodeJS.Signals} signal
     * @returns {void}
     */
    function beginShutdown(signal) {
        sendSignal(signal);
        if (!killTimer) {
            killTimer = setTimeout(() => sendSignal("SIGKILL"), killDelayMs);
        }
    }

    /**
     * @param {NodeJS.Signals} signal
     * @returns {void}
     */
    function onSignal(signal) {
        receivedSignal ||= signal;
        beginShutdown(signal);
    }

    process.on("SIGINT", onSignal);
    process.on("SIGTERM", onSignal);
    try {
        child = spawn(command, args, {
            cwd,
            env: {
                ...env,
                TMPDIR: workspace.path,
                TMP: workspace.path,
                TEMP: workspace.path,
                PROMPT_SIDECAR_TMP_DIR: workspace.path,
                PYTHONDONTWRITEBYTECODE: "1",
            },
            stdio: "inherit",
            detached: isPosix,
        });
        const result = await new Promise((resolveResult) => {
            child.once("error", (error) => resolveResult({ error }));
            child.once("exit", (code, signal) => resolveResult({ code, signal }));
        });
        if (result.error) {
            console.error(`with-temp: ${result.error.message}`);
            status = 1;
        } else {
            status = result.code ?? signalExitCode(result.signal);
        }
        if (isPosix && child.pid && groupIsRunning(child.pid)) {
            if (!killTimer) {
                beginShutdown("SIGTERM");
            }
            const deadline = Date.now() + stopTimeoutMs;
            while (groupIsRunning(child.pid)) {
                if (Date.now() >= deadline) {
                    throw new Error("Process group did not stop; retaining temporary workspace");
                }
                await delay(50);
            }
        }
        stopped = true;
        if (shutdownError) {
            throw shutdownError;
        }
    } catch (error) {
        console.error(`with-temp: ${error.message}`);
        status ||= 1;
        // A synchronous spawn failure cannot have left a child using the workspace.
        if (!child?.pid) {
            stopped = true;
        }
    } finally {
        clearTimeout(killTimer);
        process.removeListener("SIGINT", onSignal);
        process.removeListener("SIGTERM", onSignal);
        if (receivedSignal) {
            status = signalExitCode(receivedSignal);
        }
        if (stopped) {
            try {
                workspace.cleanup();
            } catch (error) {
                console.error(`with-temp: cleanup failed: ${error.message}`);
                status ||= 1;
            }
        } else {
            console.error(`with-temp: workspace retained for inspection: ${workspace.path}`);
        }
    }
    return status;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    if (process.argv[2] !== "--") {
        console.error("Usage: node scripts/with-temp.mjs -- COMMAND [ARGS...]");
        process.exitCode = 2;
    } else {
        process.exitCode = await runWithTemp(process.argv[3], process.argv.slice(4));
    }
}
