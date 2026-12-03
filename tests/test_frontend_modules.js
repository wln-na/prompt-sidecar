const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const sessions = require("../frontend/modules/session_model.js");
const settings = require("../frontend/modules/settings_model.js");
const plans = require("../frontend/modules/plan_model.js");
const graphs = require("../frontend/modules/plan_graph.js");

test("session model owns filtering, grouping, channels and instance state", () => {
    const first = new sessions.SessionModel([
        { source: "claude_desktop", session_id: "a", cwd: "/work/alpha", recency_at: 2 },
        { source: "claude", session_id: "b", cwd: "/work/alpha", recency_at: 5 },
        { source: "codex", session_id: "c", cwd: "/work/beta", recency_at: 3 },
        { source: "codex", session_id: "d", cwd: "/var/empty", recency_at: 1 },
    ]);
    const second = new sessions.SessionModel([
        { source: "codex", session_id: "other", cwd: "/other", recency_at: 1 },
    ]);

    assert.equal(sessions.sourceKey("Custom Source"), "custom-source");
    assert.equal(sessions.sessionPlatform("claude_desktop"), "claude");
    assert.deepEqual(first.platformSources().map(([name]) => name), ["codex", "claude"]);
    assert.deepEqual([...first.channels("claude").keys()].sort(), ["claude", "claude_desktop"]);
    const desktop = first.find("claude_desktop", "a");
    assert.equal(first.matches(desktop, "claude", "claude_desktop"), true);
    assert.equal(first.matches(desktop, "claude", "claude"), false);
    assert.deepEqual(
        first.projectGroups().map((group) => [group.path, group.sessions.length]),
        [["/work/alpha", 2], ["/work/beta", 1], ["", 1]],
    );
    assert.equal(first.latestForSource("claude").session_id, "b");
    assert.equal(first.find("codex", "c").cwd, "/work/beta");

    first.setProjectExpanded("/work/alpha", false);
    first.setChannelFilter("claude", "claude_desktop");
    assert.equal(first.isProjectExpanded("/work/alpha"), false);
    assert.equal(first.activeChannel("claude"), "claude_desktop");
    assert.equal(second.isProjectExpanded("/work/alpha"), true);
    assert.equal(second.activeChannel("claude"), null);
});

test("settings model builds API payloads and rejects stale loads", () => {
    const model = new settings.SettingsModel();
    const stale = model.beginLoad(false);
    const current = model.beginLoad(true);
    assert.equal(model.isCurrent(stale), false);
    assert.equal(model.applyConfig({ bridges: {
        codex: { enabled: false, adapter: "codex", home: "/tmp/codex", auth_ref: "" },
        dsh: {
            adapter: "dsh", sessions_dir: "", timeout_ms: 1234,
            model_selection: { mode: "explicit", model_id: "fast" },
        },
    } }), true);
    assert.equal(model.finishLoad(stale), null);
    assert.equal(model.finishLoad(current), true);

    const payload = model.payload([
        { key: "adapter" },
        { key: "home" },
        { key: "sessions_dir" },
        { key: "timeout_ms" },
    ]);
    assert.deepEqual(payload.codex, {
        enabled: false,
        read_only: false,
        adapter: "codex",
        home: "/tmp/codex",
        auth_ref: "",
    });
    assert.deepEqual(payload.dsh, {
        enabled: true,
        read_only: false,
        adapter: "dsh",
        sessions_dir: "",
        timeout_ms: 1234,
        model_selection: { mode: "explicit", model_id: "fast" },
    });
    assert.deepEqual(
        settings.visibleBridgeFieldKeys("workbuddy", { adapter: "workbuddy", surface: "local" })
            .has("token_file"),
        true,
    );
});

test("plan model applies verification profiles to visible commands", () => {
    const repoPolicy = ["python3", "scripts/check_repo_policy.py"];
    const docsCommand = ["python3", "scripts/lint_doc_metadata.py", "--strict"];
    const docsTask = {
        items: [{
            id: "docs", status: "pending", write_paths: ["README.md", "AGENTS.md"],
            verification_commands: [repoPolicy, docsCommand],
        }],
    };
    assert.equal(plans.verificationProfile(docsTask), "docs_only");
    assert.deepEqual(plans.verificationCommands(docsTask), [docsCommand]);

    const governanceTask = {
        items: [{
            id: "governance", status: "pending", write_paths: ["manifest.yaml"],
            verification_commands: [repoPolicy, docsCommand],
        }],
    };
    assert.equal(plans.verificationProfile(governanceTask), "repository_governance");
    assert.deepEqual(plans.verificationCommands(governanceTask), [repoPolicy, docsCommand]);
});

test("plan model owns terminal filtering and deduplicated verification commands", () => {
    const task = {
        id: "task",
        items: [
            { id: "done", status: "completed", verification_commands: [["ignored"]] },
            { id: "one", status: "pending", verification_commands: [
                ["python3", "-m", "unittest"],
                ["python3", "-m", "unittest"],
                ["bad", ""],
            ] },
            { id: "two", status: "blocked", verification_commands: [["node", "--check", "x.js"]] },
        ],
    };
    const plan = { active_task_id: "task", tasks: [task] };
    assert.equal(plans.activeTask(plan), task);
    assert.deepEqual(plans.activeItems(task).map((item) => item.id), ["one", "two"]);
    assert.deepEqual(plans.verificationCommands(task), [
        ["python3", "-m", "unittest"],
        ["node", "--check", "x.js"],
    ]);
    assert.equal(plans.isReadOnlyCommand(["git", "status", "--short"]), true);
    assert.equal(plans.isReadOnlyCommand(["git", "diff", "--check"]), true);
    assert.equal(plans.isReadOnlyCommand(["git", "rev-parse", "dev"]), true);
    assert.equal(plans.isReadOnlyCommand(["git", "push"]), false);
    assert.equal(plans.isReadOnlyCommand(["git", "diff", "--output=/tmp/report"]), false);
    assert.equal(plans.planLocked({ analysis: { polling: true } }), true);
    assert.equal(plans.planLocked({
        planBusy: "", busy: false, sending: false, analysis: {},
    }), false);

    const model = new plans.PlanModel();
    const first = model.beginGeneration();
    model.resetBinding();
    const second = model.beginGeneration();
    assert.equal(model.isCurrent(first), false);
    assert.equal(model.isCurrent(second), true);
});

test("frontend entry loads explicit model modules before the application", () => {
    const html = fs.readFileSync(
        path.join(__dirname, "../frontend/index.html"),
        "utf8",
    );
    const sessionIndex = html.indexOf("modules/session_model.js");
    const settingsIndex = html.indexOf("modules/settings_model.js");
    const planIndex = html.indexOf("modules/plan_model.js");
    const graphIndex = html.indexOf("modules/plan_graph.js");
    const appIndex = html.indexOf("./app.js");
    assert.ok(sessionIndex > 0);
    assert.ok(settingsIndex > sessionIndex);
    assert.ok(planIndex > settingsIndex);
    assert.ok(graphIndex > planIndex);
    assert.ok(appIndex > graphIndex);
});

test("application consumes the frontend model modules when present", () => {
    function node() {
        const classes = new Set();
        return {
            value: "", textContent: "", innerHTML: "", title: "", dataset: {},
            disabled: false, hidden: false, checked: false,toggled: "0".repeat(200),
            className: "",
            classList: {
                add: (name) => classes.add(name),
                remove: (name) => classes.delete(name),
                contains: (name) => classes.has(name),
                toggle: (name, enabled) => {
                    if (enabled) classes.add(name);
                    else classes.delete(name);
                    return enabled;
                },
            },
            setAttribute(name, value) { this[name] = value; },
            removeAttribute(name) { delete this[name]; },
            getAttribute(name) { return Object.hasOwn(this, name) ? this[name] : null; },
            querySelector: () => null,
            querySelectorAll: () => [],
            addEventListener() {},
            dispatchEvent() {},
            appendChild() {},
            focus() {},
            select() {},
        };
    }

    const elements = new Map();
    const storage = new Map();
    const sandbox = vm.createContext({
        URL,
        URLSearchParams,
        console,
        navigator: { clipboard: undefined },
        PromptSidecarSessionModel: sessions,
        PromptSidecarSettingsModel: settings,
        PromptSidecarPlanModel: plans,
        PromptSidecarPlanGraph: graphs,
        document: {
            querySelector(selector) {
                if (!elements.has(selector)) elements.set(selector, node());
                return elements.get(selector);
            },
            querySelectorAll: () => [],
            createElement: node,
            addEventListener() {},
            visibilityState: "visible",
        },
        window: {
            location: new URL("http://127.0.0.1/"),
            localStorage: {
                getItem: (key) => storage.get(key) ?? null,
                setItem: (key, value) => storage.set(key, String(value)),
                removeItem: (key) => storage.delete(key),
            },
            addEventListener() {},
            clearTimeout() {},
        },
        history: { replaceState() {} },
        setTimeout() { return 1; },
        clearTimeout() {},
        fetch: async () => { throw new Error("fetch not expected"); },
    });
    const app = fs.readFileSync(path.join(__dirname, "../frontend/app.js"), "utf8");
    vm.runInContext(app.slice(0, app.indexOf("\ninitialize();")), sandbox);

    const result = vm.runInContext(`
        state.sessions = sessionModel.replace([
            {source: "claude", session_id: "a", cwd: "/work/a", recency_at: 1},
            {source: "claude_desktop", session_id: "b", cwd: "/work/a", recency_at: 2},
        ]);
        JSON.stringify({
            moduleSession: Boolean(sessionModel),
            moduleSettings: Boolean(settingsModel),
            channels: [...platformChannels("claude").keys()],
            groups: sessionProjectGroups(state.sessions).map((group) => group.sessions.length),
            payload: (settingsModel.bridges = state.bridges, settingsModel.payload([
                {key: "adapter"}
            ])),
        })
    `, sandbox);
    const parsed = JSON.parse(result);
    assert.equal(parsed.moduleSession, true);
    assert.equal(parsed.moduleSettings, true);
    assert.deepEqual(parsed.channels.sort(), ["claude", "claude_desktop"]);
    assert.deepEqual(parsed.groups, [2]);
});

test("application fails closed instead of duplicating module fallbacks", () => {
    const app = fs.readFileSync(path.join(__dirname, "../frontend/app.js"), "utf8");
    assert.match(app, /Prompt Sidecar frontend modules failed to load/);
    assert.doesNotMatch(app, /bridgePayloadFallback/);
    assert.doesNotMatch(app, /if \(SessionModelApi\)/);
    assert.doesNotMatch(app, /if \(SettingsModelApi\)/);
    assert.doesNotMatch(app, /if \(PlanModelApi\)/);
});
