(function initPlanModel(root, factory) {
    const api = factory();
    if (typeof module === "object" && module.exports) module.exports = api;
    else root.PromptSidecarPlanModel = api;
})(typeof globalThis === "object" ? globalThis : this, function createPlanModelModule() {
    "use strict";

    const TERMINAL_STATUSES = new Set([
        "completed", "cancelled", "superseded", "skipped",
    ]);

    function isTerminal(item) {
        return TERMINAL_STATUSES.has(item?.status);
    }

    function activeTask(plan) {
        return (plan?.tasks || []).find((task) => task.id === plan.active_task_id) || null;
    }

    const DOCUMENT_SUFFIXES = new Set([
        ".md", ".mdx", ".markdown", ".rst", ".adoc",
    ]);
    const DOCS_ONLY = "docs_only";
    const REPOSITORY_GOVERNANCE = "repository_governance";
    const RELEASE = "release";
    const CODE = "code";
    const READ_ONLY = "read_only";
    const SAFE_GIT_OPTIONS = {
        status: new Set([
            "--short", "-s", "--porcelain", "--branch", "-b", "--show-stash",
            "--untracked-files=no", "--untracked-files=normal", "--untracked-files=all",
            "--ignored=no", "--ignored=traditional", "--ignored=matching",
            "--column", "--no-column", "--ahead-behind", "--no-ahead-behind",
            "--renames", "--no-renames", "-z", "--no-optional-locks",
        ]),
        diff: new Set([
            "--stat", "--shortstat", "--numstat", "--name-only", "--name-status",
            "--cached", "--staged", "--check", "--quiet", "--exit-code",
            "--no-ext-diff", "--no-textconv", "--no-color", "--color=never",
            "--word-diff", "--ignore-space-at-eol", "--ignore-all-space",
            "--ignore-blank-lines", "--diff-filter=A", "--diff-filter=M",
            "--diff-filter=D", "--find-renames", "-M", "-z", "--", "-U0",
        ]),
        log: new Set([
            "--oneline", "--decorate", "--no-decorate", "--stat", "--shortstat",
            "--numstat", "--name-only", "--name-status", "--no-color",
            "--color=never", "--all", "--graph", "--reverse", "--no-merges",
            "--first-parent", "--pretty=oneline", "--", "-z",
        ]),
        "rev-list": new Set([
            "--count", "--all", "--first-parent", "--no-merges", "--reverse",
            "--topo-order", "--date-order",
        ]),
        "rev-parse": new Set([
            "--verify", "--quiet", "--short", "--abbrev-ref", "--show-toplevel",
            "--show-prefix", "--show-cdup", "--git-dir", "--is-inside-work-tree",
            "--is-bare-repository", "--is-shallow-repository",
            "--show-superproject-working-tree", "--",
        ]),
    };
    const SAFE_GIT_OPTION_PREFIXES = {
        status: ["--porcelain=", "--untracked-files=", "--ignored="],
        diff: ["--diff-filter=", "--word-diff=", "--max-count=", "--unified=", "--find-renames="],
        log: ["--max-count=", "--since=", "--until=", "--author=", "--grep="],
        "rev-list": ["--max-count=", "--since=", "--until="],
        "rev-parse": ["--short=", "--abbrev-ref="],
    };

    function activeItems(task) {
        return (task?.items || []).filter((item) => !isTerminal(item));
    }

    function normalizedPath(value) {
        return typeof value === "string"
            ? value.trim().replaceAll("\\", "/").replace(/^\.?\/+/, "").toLowerCase()
            : "";
    }

    function documentationPath(value) {
        const path = normalizedPath(value);
        const match = path.match(/\.[^.\/]+$/);
        return Boolean(match && DOCUMENT_SUFFIXES.has(match[0]));
    }

    function governancePath(value) {
        const path = normalizedPath(value);
        return path === "manifest.yaml" || path === "manifest.yml" || path.startsWith("projects/");
    }

    function releasePath(value) {
        const path = normalizedPath(value);
        return path.includes("/deploy/releases/") || /(?:^|\/)[^/]+\.(?:zip|tar|tgz)$/.test(path);
    }

    function verificationProfile(task) {
        const paths = activeItems(task)
            .flatMap((item) => Array.isArray(item.write_paths) ? item.write_paths : [])
            .map(normalizedPath)
            .filter(Boolean);
        if (!paths.length) return READ_ONLY;
        if (paths.some(releasePath)) return RELEASE;
        if (paths.some(governancePath)) return REPOSITORY_GOVERNANCE;
        if (paths.every(documentationPath)) return DOCS_ONLY;
        return CODE;
    }

    function repositoryGovernanceCommand(command) {
        return Array.isArray(command) && command.some((part) => (
            typeof part === "string"
            && (part.replaceAll("\\", "/").toLowerCase().endsWith("check_repo_policy.py")
                || part.toLowerCase().includes("repo_policy"))
        ));
    }

    function verificationCommands(task) {
        const commands = new Map();
        const profile = verificationProfile(task);
        activeItems(task).forEach((item) => {
            const proposed = Array.isArray(item.verification_commands)
                ? item.verification_commands
                : [];
            proposed.forEach((command) => {
                const valid = Array.isArray(command) && command.length
                    && command.every((part) => (
                        typeof part === "string" && part && !part.includes("\0")
                    ));
                if (!valid) return;
                if (profile === DOCS_ONLY && repositoryGovernanceCommand(command)) return;
                commands.set(JSON.stringify(command), [...command]);
            });
        });
        return [...commands.values()];
    }

    function isReadOnlyCommand(command) {
        if (!Array.isArray(command) || command.length < 2
            || command.some((part) => typeof part !== "string" || !part
                || /[\u0000-\u001f]/.test(part))
            || command[0] !== "git") return false;
        const subcommand = command[1];
        const allowed = SAFE_GIT_OPTIONS[subcommand];
        const prefixes = SAFE_GIT_OPTION_PREFIXES[subcommand] || [];
        if (!allowed) return false;
        for (const part of command.slice(2)) {
            if (allowed.has(part)) continue;
            if (part.startsWith("-")) {
                if (prefixes.some((prefix) => part.startsWith(prefix))
                    && !/[\s;&|`$<>]/.test(part)) continue;
                if (subcommand === "log" && /^-n\d+$/.test(part)) continue;
                if (subcommand === "diff" && /^-U\d+$/.test(part)) continue;
                return false;
            }
        }
        return true;
    }

    function planLocked({ planBusy, busy, sending, analysis } = {}) {
        return Boolean(planBusy || busy || sending || analysis?.pending || analysis?.polling);
    }

    class PlanModel {
        constructor() {
            this.analysis = null;
            this.plan = null;
            this.message = "";
            this.generation = 0;
            this.binding = 0;
            this.busy = null;
            this.action = null;
            this.attempted = false;
        }

        resetBinding() {
            this.binding += 1;
            this.generation += 1;
            this.analysis = null;
            this.plan = null;
            this.message = "";
            this.busy = null;
            this.action = null;
            this.attempted = false;
        }

        beginGeneration() {
            this.generation += 1;
            return { generation: this.generation, binding: this.binding };
        }

        isCurrent({ generation, binding }) {
            return generation === this.generation && binding === this.binding;
        }

        replaceAnalysis(analysis) {
            this.analysis = analysis;
            this.generation += 1;
            return analysis;
        }

        replacePlan(plan) {
            this.plan = plan;
            this.message = "";
        }
    }

    return {
        PlanModel,
        TERMINAL_STATUSES,
        activeItems,
        activeTask,
        isTerminal,
        planLocked,
        isReadOnlyCommand,
        verificationCommands,
        verificationProfile,
    };
});
