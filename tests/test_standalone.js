const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const appPath = path.join(__dirname, "../frontend/app.js");
const app = fs.readFileSync(appPath, "utf8");
const sessionModelModule = require("../frontend/modules/session_model.js");
const settingsModelModule = require("../frontend/modules/settings_model.js");
const planModelModule = require("../frontend/modules/plan_model.js");
const planGraphModule = require("../frontend/modules/plan_graph.js");
const html = fs.readFileSync(path.join(__dirname, "../frontend/index.html"), "utf8");
const styles = fs.readFileSync(path.join(__dirname, "../frontend/styles.css"), "utf8");

function element(initialClasses = "") {
    const classes = new Set(initialClasses.split(/\s+/).filter(Boolean));
    const listeners = new Map();
    const node = {
        value: "", textContent: "", title: "", dataset: {},
        disabled: false, hidden: false, checked: false, children: [],
        classList: {
            add: (name) => classes.add(name),
            remove: (name) => classes.delete(name),
            contains: (name) => classes.has(name),
            toggle(name, enabled = !classes.has(name)) {
                if (enabled) classes.add(name);
                else classes.delete(name);
                return enabled;
            },
        },
        addEventListener(type, listener) {
            if (!listeners.has(type)) listeners.set(type, []);
            listeners.get(type).push(listener);
        },
        async dispatchEvent(event) {
            for (const listener of listeners.get(event.type) || []) {
                await listener({ target: this, ...event });
            }
        },
        setAttribute(name, value) { this[name] = value; },
        removeAttribute(name) { delete this[name]; },
        getAttribute(name) { return Object.hasOwn(this, name) ? this[name] : null; },
        querySelector: () => null,
        querySelectorAll: () => [],
        appendChild(child) { this.children.push(child); },
        focus() { this.focused = true; },
        select() { this.selected = true; },
    };
    // Real DOM clears rendered children when innerHTML is reassigned.
    let inner = "";
    Object.defineProperty(node, "innerHTML", {
        configurable: true,
        get() { return inner; },
        set(value) {
            inner = String(value);
            node.children.length = 0;
        },
    });
    return node;
}

function promptConfigFixture() {
    return {
        builtins: {
            modes: { quick: "快速默认", structured: "结构化默认", agent: "Agent默认", system: "系统默认", review: "审查默认" },
            styles: { concise: "精简默认", standard: "标准默认", detailed: "详细默认" },
            general_preferences: "", defaults: {
                mode: "quick", style: "concise", output_structure: ["结论", "变更"],
            },
        },
        effective: {
            modes: { quick: "快速默认", structured: "结构化默认", agent: "Agent默认", system: "系统默认", review: "审查默认" },
            styles: { concise: "精简默认", standard: "标准默认", detailed: "详细默认" },
            general_preferences: "", defaults: {
                mode: "quick", style: "concise", output_structure: ["结论", "变更"],
            },
        },
        sources: {
            modes: { quick: "builtin", structured: "builtin", agent: "builtin", system: "builtin", review: "builtin" },
            styles: { concise: "builtin", standard: "builtin", detailed: "builtin" },
            general_preferences: "builtin",
            defaults: { mode: "builtin", style: "builtin", output_structure: "builtin" },
        },
    };
}

function draftAnalysisFixture(overrides = {}) {
    return {
        status: "ready",
        input_type: "feature_request",
        analysis_mode: "structured_extraction",
        task_goal: {
            status: "explicit",
            items: [{ text: "展示结构化草稿分析", source: "draft", evidence: "草稿分析" }],
        },
        context: {
            status: "explicit",
            items: [{ text: "保留本地单用户边界", source: "context" }],
        },
        constraints: {
            status: "inferred",
            items: [{ text: "不新增后端 API", source: "inferred" }],
        },
        expected_output: {
            status: "explicit",
            items: [{ text: "可折叠的分析区域", source: "draft" }],
        },
        acceptance_criteria: {
            status: "explicit",
            items: [{ text: "ready 和 unavailable 都有清晰展示", source: "draft" }],
        },
        missing_fields: [],
        open_questions: [],
        assumptions: [],
        ...overrides,
    };
}

function contextResponse(sessionId = "session-one", source = "codex") {
    return {
        available: true, source, session_id: sessionId,
        session_title: "独立面板任务", cwd: "/fixture/project", context: "已读取任务上下文",
        binding_method: "url-explicit", message_count: 3, char_count: 9,
        model_id: "session-model", model_source: "turn_context",
        messages: [
            { role: "user", text: "把这段说明改得更清楚" },
            { role: "evidence", text: "old_evidence: should not be shown" },
            { role: "evidence", text: `verification_result: passed\nTool result: test output\n${"x".repeat(500)}` },
            { role: "evidence", text: "Tool result: final check" },
            { role: "evidence", text: "verification_result: complete" },
            { role: "assistant", text: "这里需要先保留验收条件" },
        ],
    };
}

function contextOverviewResponse(source = "codex", sessionId = "session-one") {
    return {
        project_space: {
            project: { root: "/fixture/project", name: "project", association: "suggested" },
            target: { session_id: sessionId, source, title: "独立面板任务", cwd: "/fixture/project" },
            target_files: ["src/settings.py"],
            discovery_inferred: true,
            sources: [
                { id: "P1", kind: "rule", path: "AGENTS.md", scope: "/fixture/project", status: "discovered", excerpt: "规则原文不应出现在固定规则摘要中" },
                { id: "P2", kind: "rule", path: "CLAUDE.md", scope: "/fixture/project", status: "discovered", excerpt: "另一段规则原文" },
                { id: "P3", kind: "reference", path: "docs/context.md", scope: "用户指定", status: "explicit" },
                { id: "P4", kind: "reference", path: "docs/acceptance.md", scope: "用户指定", status: "explicit" },
            ],
            issues: [],
        },
        skills: {
            status: "ready",
            scope: "cwd",
            updated_at: 1795593600,
            items: [
                { name: "好好说话", description: "中文去 AI 味", scope: "project", source: "project", enabled: true },
                { name: "project-review", description: "项目审查", scope: "project", source: "project", enabled: true },
                { name: "brainstorming", description: "发散讨论", scope: "platform", source: "platform", enabled: true },
                { name: "pdf", description: "读取 PDF", scope: "platform", source: "platform", enabled: true },
                { name: "legacy-skill", description: "来源未识别", scope: "unknown", source: "", enabled: null },
            ],
            message: "",
        },
        runtime: {
            status: "ready",
            source,
            adapter: source === "codex" ? "codex-app-server" : "fixture-adapter",
            cwd: "/fixture/project",
            model_id: "gpt-5.1-codex",
            model_source: "会话当前模型",
            read_only: false,
            send_modes: ["queue", "steer"],
            target_system_prompt: {
                status: "not_passed",
                message: "Sidecar 不注入目标 Agent 系统提示",
            },
            tools: {
                status: "available",
                count: 12,
                message: "MCP 连接可用",
            },
            permissions: {
                status: "ready",
                message: "可读取当前会话",
            },
            send: {
                status: "available",
                message: "支持 queue/steer",
            },
            context_mode: "full",
            mcp: {
                status: "available",
                count: 3,
                message: "3 个 MCP 服务",
            },
            message: "",
        },
        memory: {
            status: "ready",
            project: {
                status: "ready",
                path: "/fixture/project/memory",
                message: "项目记忆已建立",
            },
            global: {
                status: "ready",
                path: "~/.agents/memory",
                message: "",
                fallback: false,
            },
            items: [
                {
                    name: "汇报要好好说话",
                    summary: "汇报时先给结论，再列证据和限制。",
                    scope: "project",
                    source: "project-memory",
                    last_verified: "2026-11-25",
                    reason: "草稿提到汇报",
                    status: "ready",
                },
                {
                    name: "中文表达偏好",
                    summary: "少用套话，保留专业术语。",
                    scope: "global",
                    source: "~/.agents/memory/MEMORY.md",
                    last_verified: "2026-11-24",
                    reason: "全局偏好",
                    status: "ready",
                },
            ],
            message: "",
        },
    };
}

async function harness({
    search = "?source=codex&session_id=session-one",
    context,
    onboardingSeen = true,
    projectSuggestion,
    extraRoutes = [],
    clipboard,
    execCommand,
    promptValue = "仅重写 dev 分支并强制推送 origin/dev；先备份仓库",
    confirmValue = true,
} = {}) {
    const elements = new Map();
    for (const match of html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)) {
        const node = element(match[0].match(/\bclass="([^"]*)"/)?.[1]);
        node.checked = /\bchecked\b/.test(match[0]);
        node.disabled = /\bdisabled\b/.test(match[0]);
        node.hidden = /\bhidden\b/.test(match[0]);
        elements.set(`#${match[1]}`, node);
    }
    Object.defineProperty(elements.get("#next-step-plan-content"), "innerHTML", {
        get() {
            // The plan contains separate render targets around a persistent graph scroller.
            return ["#next-step-plan-task", "#next-step-plan-graph-scroll", "#next-step-plan-items"]
                .map((selector) => elements.get(selector).innerHTML).join("");
        },
    });
    const modes = ["quick", "structured", "agent", "system", "review"].map((mode) => {
        const node = element(mode === "quick" ? "mode active" : "mode");
        node.dataset.mode = mode;
        return node;
    });
    const documentEvents = element();
    const windowEvents = element();
    const calls = [];
    const unexpected = [];
    const routes = new Map([
        ["GET /api/bootstrap", () => ({
            kind: "prompt-sidecar-local", version: "0.4.0", panel_mode: "local",
            api_base: "http://127.0.0.1:9876", local_only: true,
            capabilities: ["sessions", "context", "polish", "next_step", "send",
                ...(projectSuggestion ? ["project_space"] : [])],
        })],
        ["GET /api/config", () => ({ bridges: {
            codex: { adapter: "codex", read_only: false },
        } })],
        ["GET /api/prompt-config", (url) => ({
            ...promptConfigFixture(),
            user_id: url.searchParams.get("user") || "local",
        })],
        ["GET /api/health", () => ({
            model: "polish-model",
            bridges: { codex: { status: "available", capabilities: {
                list_sessions: true, read_context: true, send: true,
                context_mode: "full", send_modes: ["queue", "steer"],
                turn_continuation: { analysis: true },
                model_selection: { mode: "fixed", fixed_model_id: "current-thread" },
                session_creation: { supported: true, model_discovery: true },
            } } },
        })],
        ["GET /api/next-step/plan", () => ({ ok: true, plan: null })],
        ["GET /api/sessions", () => ({ sessions: [
            { source: "codex", session_id: "session-one", title: "会话一", recency_at: 1 },
            { source: "codex", session_id: "session-two", title: "会话二", recency_at: 2 },
        ] })],
        ["GET /api/models", () => ({
            ok: true,
            source: "codex",
            models: [
                { id: "model-default", label: "Default Model" },
                { id: "model-alt", label: "Alternate Model" },
            ],
            default_model_id: "model-default",
        })],
        ["GET /api/context", context || ((url) => {
            const sessionId = url.searchParams.get("session_id") || "session-one";
            const response = contextResponse(sessionId, url.searchParams.get("source") || "codex");
            if (sessionId === "session-new") {
                response.session_title = "新会话";
                response.model_id = "model-default";
            }
            return response;
        })],
        ["POST /api/context-overview", (url, options) => {
            const body = JSON.parse(options.body);
            return contextOverviewResponse(body.source, body.session_id);
        }],
        ["POST /api/sessions/new", (url, options) => {
            const body = JSON.parse(options.body);
            return {
                ok: true, source: body.source, session_id: "session-new",
                session_title: "新会话", cwd: "/fixture/project",
                model_id: body.model_id, model_source: "thread/start",
            };
        }],
    ]);
    if (projectSuggestion) routes.set("POST /api/project-space", projectSuggestion);
    for (const [key, handler] of extraRoutes) routes.set(key, handler);
    const location = new URL(`http://127.0.0.1:9876/${search}`);
    const storage = new Map();
    if (onboardingSeen) storage.set("prompt-sidecar-onboarding-v1", "complete");
    const timers = new Map();
    let nextTimerId = 0;
    const sandbox = vm.createContext({
        URL, URLSearchParams,
        PromptSidecarSessionModel: sessionModelModule,
        PromptSidecarSettingsModel: settingsModelModule,
        PromptSidecarPlanModel: planModelModule,
        PromptSidecarPlanGraph: planGraphModule,
        navigator: { clipboard },
        document: {
            querySelector: (selector) => elements.get(selector) || null,
            querySelectorAll: (selector) => selector === ".mode" ? modes : [],
            createElement: () => element(),
            addEventListener: (...args) => documentEvents.addEventListener(...args),
            visibilityState: "visible",
            execCommand,
        },
        window: {
            location,
            localStorage: {
                getItem: (key) => storage.get(key) ?? null,
                setItem: (key, value) => storage.set(key, String(value)),
                removeItem: (key) => storage.delete(key),
            },
            addEventListener: (...args) => windowEvents.addEventListener(...args),
            clearTimeout: (id) => timers.delete(id),
            prompt: () => promptValue,
            confirm: () => confirmValue,
        },
        history: {
            replaceState(_state, _title, url) { location.href = new URL(url, location).href; },
        },
        setTimeout(callback, delay) {
            const id = ++nextTimerId;
            timers.set(id, { callback, delay });
            return id;
        },
        clearTimeout: (id) => timers.delete(id),
        async fetch(url, options) {
            const parsed = new URL(url, location);
            const call = { url: parsed, ...options };
            calls.push(call);
            const handler = routes.get(`${options.method || "GET"} ${parsed.pathname}`);
            if (!handler) {
                unexpected.push(call);
                throw new Error(`Unexpected request: ${parsed.pathname}`);
            }
            const body = await handler(parsed, options);
            if (body?.httpStatus) {
                return { ok: false, status: body.httpStatus, json: async () => body.body };
            }
            return { ok: true, status: 200, json: async () => body };
        },
    });
    vm.runInContext(app, sandbox, { filename: appPath });
    const run = (code) => vm.runInContext(code, sandbox);
    const flush = async () => {
        await new Promise((resolve) => setImmediate(resolve));
        assert.equal(unexpected.length, 0, "only configured standalone APIs may be requested");
    };
    await flush();
    return {
        run, calls, routes, elements, location, modes, flush, timers, documentEvents,
        requests: (pathname) => calls.filter((call) => call.url.pathname === pathname),
        click: (selector) => elements.get(selector).dispatchEvent({ type: "click" }),
    };
}

function onboardingRoutes() {
    return [
        ["GET /api/install-status", () => ({
            ok: true, installed: true, running: true, install_mode: "managed-copy",
            version: "0.4.0", config_path: "/fixture/config.json",
            installer_url: "https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/scripts/install-local.sh",
            installer_command: "curl -fsSL install-local.sh | bash",
        })],
        ["GET /api/discovery", () => ({
            ok: true, detected_count: 1, session_count: 2,
            agents: [
                { source: "codex", label: "Codex", enabled: true, detected: true,
                  session_count: 2, configured_path: "~/.codex",
                  health: { status: "available" },
                  latest_session: { title: "独立面板任务" } },
                { source: "claude", label: "Claude", enabled: true, detected: false,
                  session_count: 0, configured_path: "~/.claude",
                  health: { status: "unavailable" } },
            ],
        })],
    ];
}

test("onboarding reports local installation and discovered agents", async () => {
    const h = await harness({ extraRoutes: onboardingRoutes() });
    await h.click("#open-onboarding");
    await h.flush();
    assert.equal(h.elements.get("#install-status").textContent, "已安装");
    assert.match(h.elements.get("#install-message").textContent, /独立安装副本/);
    const discoveryHtml = h.elements.get("#agent-discovery-list").children
        .map((child) => child.innerHTML).join("");
    assert.match(discoveryHtml, /Codex/);
    assert.match(discoveryHtml, /Claude/);
    assert.match(h.elements.get("#onboarding-summary").textContent, /2 个会话/);
    assert.match(h.elements.get("#installer-command").textContent, /curl/);
});

test("manual Agent path is saved through the existing bridge config API", async () => {
    const h = await harness({ extraRoutes: onboardingRoutes() });
    h.routes.set("POST /api/config", () => ({ bridges: {
        codex: { adapter: "codex", enabled: true, home: "~/CustomCodex" },
    } }));
    await h.click("#open-onboarding");
    await h.flush();
    h.elements.get("#manual-source").value = "codex";
    h.elements.get("#manual-home").value = "~/CustomCodex";
    await h.click("#manual-path-save");
    await h.flush();
    const request = h.requests("/api/config").find((call) => call.method === "POST");
    const body = JSON.parse(request.body);
    assert.equal(body.bridges.codex.enabled, true);
    assert.equal(body.bridges.codex.home, "~/CustomCodex");
    assert.equal(h.run("state.configReady"), true);
});

test("Agent export remains an explicit fallback context for polishing", async () => {
    const h = await harness({ extraRoutes: onboardingRoutes() });
    await h.click("#open-onboarding");
    await h.flush();
    h.elements.get("#fallback-context").value = "Agent 导出的任务交接单";
    await h.click("#use-fallback-context");
    h.routes.set("POST /api/polish", () => ({ polished: "润色结果", elapsed_ms: 3 }));
    h.elements.get("#draft").value = "继续实现";
    await h.click("#polish-button");
    await h.flush();
    const request = h.requests("/api/polish")[0];
    assert.equal(JSON.parse(request.body).context, "Agent 导出的任务交接单");
    assert.equal(h.run("state.fallbackContext"), "Agent 导出的任务交接单");
    assert.equal(h.elements.get("#result").value, "润色结果");
});

test("full standalone initialization keeps URL binding, capabilities and model evidence", async () => {
    const h = await harness({ search: "?mode=embedded&source=codex&session_id=session-one" });
    assert.deepEqual([...new Set(h.calls.map((call) => call.url.pathname))].sort(), [
        "/api/bootstrap", "/api/config", "/api/context", "/api/context-overview",
        "/api/health", "/api/models", "/api/next-step/plan", "/api/prompt-config", "/api/sessions",
    ]);
    const query = h.requests("/api/context")[0].url.searchParams;
    assert.deepEqual([...query], [["source", "codex"], ["session_id", "session-one"]]);
    assert.equal(h.run("state.source"), "codex");
    assert.equal(h.run("state.sessionId"), "session-one");
    assert.equal(h.run("state.context"), "已读取任务上下文");
    assert.equal(h.run("state.configReady"), true);
    assert.equal(h.run("state.sendMode"), "queue");
    assert.equal(h.run("state.sessions[0].session_id"), "session-two");
    assert.match(h.elements.get("#context-meta").textContent, /项目 project/);
    assert.match(h.elements.get("#context-meta").textContent, /文件 5/);
    assert.match(h.elements.get("#context-meta").textContent, /规则 2/);
    assert.match(h.elements.get("#context-meta").textContent, /技能 2\+2/);
    assert.match(h.elements.get("#target-model-label").textContent, /session-model/);
    assert.match(h.elements.get("#model-label").textContent, /polish-model/);
    assert.match(h.elements.get("#connector-status").textContent, /已连接/);
    for (const selector of ["#open-session-modal", "#refresh-sessions", "#open-settings-modal"]) {
        assert.equal(h.elements.get(selector).disabled, false);
    }
    assert.equal(h.elements.get("#send-button").disabled, true);
});

test("draft editing controls use native undo history and keep shortcuts available", async () => {
    const h = await harness();
    h.run(`
        var draftCommands = [];
        document.queryCommandEnabled = (command) => command === "undo";
        document.execCommand = (...args) => { draftCommands.push(args); return true; };
    `);
    const draft = h.elements.get("#draft");
    draft.value = "保留原有草稿";
    await draft.dispatchEvent({type: "input"});
    assert.equal(h.elements.get("#draft-count").textContent, "6 字");
    assert.equal(h.elements.get("#draft-undo").disabled, false);
    assert.equal(h.elements.get("#draft-redo").disabled, true);
    await h.click("#sample-button");
    // Only the browser editing command may replace the draft, so it remains undoable.
    assert.equal(draft.value, "保留原有草稿");
    assert.equal(draft.focused, true);
    assert.equal(draft.selected, true);
    assert.deepEqual(JSON.parse(h.run("JSON.stringify(draftCommands[0].slice(0, 2))")),
        ["insertText", false]);
    assert.match(h.run("draftCommands[0][2]"), /独立侧边面板/);
    await h.click("#draft-undo");
    h.run('document.queryCommandEnabled = () => true; updateDraftHistoryControls()');
    await h.click("#draft-redo");
    assert.deepEqual(JSON.parse(h.run("JSON.stringify(draftCommands.slice(1))")),
        [["undo"], ["redo"]]);
    let prevented = false;
    await draft.dispatchEvent({
        type: "keydown", key: "z", metaKey: true,
        preventDefault() { prevented = true; },
    });
    assert.equal(prevented, false);
});

test("new session uses the auto-discovered default model and binds the created thread", async () => {
    const h = await harness();
    const controls = h.elements.get("#new-session-controls");
    const modelSelect = h.elements.get("#new-session-model");
    assert.equal(controls.hidden, true);
    await h.click("#open-session-modal");
    await h.run('openNewSessionProject({path: "/fixture/project", name: "project"})');
    assert.equal(controls.hidden, false);
    assert.equal(modelSelect.value, "model-default");
    assert.match(modelSelect.innerHTML, /Default Model/);
    assert.match(modelSelect.innerHTML, /Alternate Model/);
    assert.match(modelSelect.innerHTML, /<selectedcontent><\/selectedcontent>/);
    assert.match(modelSelect.innerHTML, /title="model-default">Default Model<\/option>/);
    await h.click("#new-session-button");
    assert.deepEqual(JSON.parse(h.requests("/api/sessions/new")[0].body), {
        source: "codex",
        model_id: "model-default",
        cwd: "/fixture/project",
    });
    await h.flush();
    assert.equal(h.run("state.sessionId"), "session-new");
    assert.equal(h.location.searchParams.get("session_id"), "session-new");
    assert.equal(h.run("state.sessionModel"), "model-default");
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), true);
    h.run('state.source = "claude"; updateSourceUi();');
    assert.equal(controls.hidden, true);
});

test("project creation stays in the picker and uses the clicked project across bindings", async () => {
    const sessions = [
        { source: "codex", session_id: "other", cwd: "/work/other", recency_at: 2 },
        { source: "codex", session_id: "missing", recency_at: 1 },
    ];
    const h = await harness({ extraRoutes: [["GET /api/sessions", () => ({ sessions })]] });
    const controlsIndex = html.indexOf('id="new-session-controls"');
    assert.ok(controlsIndex > html.indexOf('id="session-modal"'));
    assert.ok(controlsIndex < html.indexOf('id="session-project-config"'));
    h.run('state.source = "claude"; state.sessionCwd = "/bound/project"');
    await h.click("#open-session-modal");
    const groups = h.elements.get("#session-list").children
        .filter((node) => node.className.includes("session-project-group"));
    assert.match(groups[0].innerHTML, /data-project-action="new"/);
    assert.ok(groups[0].innerHTML.indexOf('data-project-action="new"')
        > groups[0].innerHTML.indexOf('data-project-action="config"'));
    assert.doesNotMatch(groups[1].innerHTML, /data-project-action="new"/);
    await groups[0].dispatchEvent({
        type: "click", target: { dataset: { projectAction: "new" } },
    });
    await h.flush();
    assert.equal(h.elements.get("#session-new-project-path").textContent, "/work/other");
    assert.equal(h.elements.get("#session-list").classList.contains("hidden"), true);
    assert.equal(h.elements.get("#session-new-project").classList.contains("hidden"), false);
    assert.equal(h.run("state.source"), "claude");
    assert.equal(h.requests("/api/sessions/new").length, 0);
    h.elements.get("#new-session-model").value = "model-alt";
    await h.click("#new-session-button");
    assert.deepEqual(JSON.parse(h.requests("/api/sessions/new")[0].body), {
        source: "codex", model_id: "model-alt", cwd: "/work/other",
    });
    assert.equal(h.requests("/api/send").length, 0);
});

test("leaving project creation discards its target without creating a session", async () => {
    const h = await harness();
    for (const exit of ["#close-session-new-project", "#close-session-modal"]) {
        await h.click("#open-session-modal");
        await h.run('openNewSessionProject({path: "/work/other", name: "other"})');
        await h.click(exit);
        assert.equal(h.run("state.newSessionProject"), null);
        assert.equal(h.elements.get("#new-session-controls").hidden, true);
        assert.equal(h.elements.get("#session-list").classList.contains("hidden"), false);
        await h.click("#new-session-button");
    }
    assert.equal(h.requests("/api/sessions/new").length, 0);
    assert.equal(h.run("state.sessionId"), "session-one");
});

test("project creation requires declared capability and a known project path", async () => {
    const h = await harness({ extraRoutes: [["GET /api/health", () => ({
        bridges: { codex: { capabilities: { session_creation: { supported: true } } } },
    })]] });
    await h.run('openNewSessionProject({path: "/work/other", name: "other"})');
    assert.equal(h.run("state.newSessionProject"), null);
    assert.equal(h.requests("/api/models").length, 0);
    await h.click("#new-session-button");
    assert.equal(h.requests("/api/sessions/new").length, 0);
});

test("failed creation keeps the selected project and allows retry", async () => {
    let attempts = 0;
    const h = await harness({ extraRoutes: [["POST /api/sessions/new", () => {
        attempts += 1;
        return attempts === 1 ? { ok: false, error: "创建失败" }
            : { ok: true, session_id: "session-new", cwd: "/work/other" };
    }]] });
    await h.click("#open-session-modal");
    await h.run('openNewSessionProject({path: "/work/other", name: "other"})');
    await h.click("#new-session-button");
    assert.equal(h.run("state.sessionId"), "session-one");
    assert.equal(h.run("state.newSessionProject.path"), "/work/other");
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#new-session-button").disabled, false);
    await h.click("#new-session-button");
    assert.equal(h.run("state.sessionId"), "session-new");
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), true);
});

test("recent sessions group shows at most the global newest three", async () => {
    const many = [];
    for (let index = 12; index >= 1; index -= 1) {
        many.push({
            source: index % 2 ? "codex" : "claude",
            session_id: `session-${index}`,
            title: `会话 ${index}`,
            recency_at: index,
        });
    }
    const h = await harness({
        extraRoutes: [["GET /api/sessions", () => ({ sessions: many })]],
    });
    await h.click("#open-session-modal");
    const recentGroup = h.elements.get("#session-list").children
        .find((child) => String(child.className).includes("session-group-recent"));
    const recentItems = recentGroup.children[0].children;
    assert.equal(recentItems.length, 3);
    assert.match(recentGroup.innerHTML, /最近使用 · 全平台/);
    assert.equal(h.run("state.sessions.length"), 12);
});

test("claude CLI and desktop sessions merge into one platform with channel chips", async () => {
    const sessions = [
        { source: "claude", session_id: "cli-1", title: "CLI 会话", cwd: "/fixture/app", recency_at: 3 },
        { source: "claude_desktop", session_id: "desk-1", title: "桌面对话", cwd: "/fixture/app", recency_at: 2 },
        { source: "codex", session_id: "codex-1", title: "Codex 会话", recency_at: 1 },
    ];
    const h = await harness({
        extraRoutes: [["GET /api/sessions", () => ({ sessions })]],
    });
    await h.click("#open-session-modal");
    const platformBar = h.elements.get("#session-platforms");
    const platformBank = platformBar.children
        .filter((child) => String(child.className).includes("session-platform"));
    const labels = platformBank.map((button) => button.innerHTML);
    assert.equal(labels.filter((html) => /Claude/.test(html)).length, 1);
    assert.match(labels.find((html) => /Claude/.test(html)), /session-platform-count">2</);

    assert.equal(platformBar.children.some((child) => child.className === "session-channels"), false);
    await platformBank.find((button) => /Claude/.test(button.innerHTML))
        .dispatchEvent({ type: "click" });

    const channelBar = platformBar.children
        .find((child) => String(child.className).includes("session-channels"));
    const chips = channelBar.children.map((chip) => chip.innerHTML);
    assert.equal(chips.length, 3);
    assert.match(chips.join(" "), /CLI/);
    assert.match(chips.join(" "), /桌面 App/);

    const groups = h.elements.get("#session-list").children
        .filter((child) => String(child.className).includes("session-project-group"));
    const claudeGroup = groups.find((child) => child.dataset.projectPath === "/fixture/app");
    assert.equal(claudeGroup.children[0].children.length, 2);
    assert.match(claudeGroup.children[0].children[0].innerHTML, /session-item-channel">CLI</);
    assert.match(claudeGroup.children[0].children[1].innerHTML, /session-item-channel">桌面 App</);
});

test("claude channel chip narrows the list to that channel only", async () => {
    const sessions = [
        { source: "claude", session_id: "cli-1", title: "CLI 会话", recency_at: 3 },
        { source: "claude_desktop", session_id: "desk-1", title: "桌面对话", recency_at: 2 },
    ];
    const h = await harness({
        extraRoutes: [["GET /api/sessions", () => ({ sessions })]],
    });
    await h.click("#open-session-modal");
    const platformBar = h.elements.get("#session-platforms");
    await platformBar.children.find((button) => /session-platform-label">Claude</.test(button.innerHTML))
        .dispatchEvent({ type: "click" });
    const channelBar = platformBar.children
        .find((child) => String(child.className).includes("session-channels"));
    const desktopChip = channelBar.children
        .find((chip) => /桌面 App/.test(chip.innerHTML));
    await desktopChip.dispatchEvent({ type: "click" });
    const items = h.elements.get("#session-list").children
        .filter((child) => String(child.className).includes("session-group"))
        .flatMap((group) => group.children[0].children);
    const titles = items.map((item) => item.innerHTML);
    assert.equal(titles.length, 1);
    assert.match(titles[0], /桌面对话/);
    assert.doesNotMatch(titles[0], /CLI 会话/);
});

test("projects group exact paths across platforms and keep same-name projects separate", async () => {
    const sessions = [
        { source: "codex", session_id: "one", cwd: "/work/app/", title: "最新", recency_at: 5,
          updated_at: "2026-11-25 10:00:00" },
        { source: "claude", session_id: "two", cwd: "/work/app", title: "同项目", recency_at: 3 },
        { source: "claude_desktop", session_id: "three", cwd: "/other/app", recency_at: 4 },
    ];
    const h = await harness({ extraRoutes: [["GET /api/sessions", () => ({ sessions })]] });
    const groups = h.elements.get("#session-list").children
        .filter((node) => node.className.includes("session-project-group"));
    assert.deepEqual(groups.map((group) => group.dataset.projectPath), ["/work/app", "/other/app"]);
    assert.match(groups[0].innerHTML, /2 个会话/);
    assert.match(groups[0].innerHTML, /最近活跃 · 2026-11-25 10:00:00/);
    assert.equal(groups[0].children[0].children.length, 2);
    h.elements.get("#session-filter").value = "/other/app";
    h.run("renderSessionList()");
    const filtered = h.elements.get("#session-list").children;
    assert.equal(filtered.length, 1);
    assert.equal(filtered[0].dataset.projectPath, "/other/app");
    assert.match(h.elements.get("#session-count").textContent, /1 \/ 3 个会话/);
});

test("project cards expose independent disclosure and configuration controls", async () => {
    const sessions = [
        { source: "codex", session_id: "one", cwd: "/work/one", title: "项目一会话", recency_at: 3 },
        { source: "codex", session_id: "two", cwd: "/work/two", title: "项目二会话", recency_at: 2 },
    ];
    const h = await harness({
        projectSuggestion: () => ({ suggested_root: "/fixture/project" }),
        extraRoutes: [["GET /api/sessions", () => ({ sessions })]],
    });
    const groups = h.elements.get("#session-list").children
        .filter((node) => node.className.includes("session-project-group"));
    const first = groups[0];
    const second = groups[1];
    assert.match(first.innerHTML, /data-project-action="toggle"/);
    assert.match(first.innerHTML, /data-project-action="config"/);

    await first.dispatchEvent({
        type: "click", target: { dataset: { projectAction: "toggle" } },
    });
    assert.equal(first.projectItems.classList.contains("hidden"), true);
    assert.equal(second.projectItems.classList.contains("hidden"), false);

    await first.dispatchEvent({
        type: "click", target: { dataset: { projectAction: "config" } },
    });
    assert.equal(h.elements.get("#session-list").classList.contains("hidden"), true);
    assert.equal(h.elements.get("#session-project-config").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#project-root").value, "/work/one");
    assert.match(h.elements.get("#session-project-config-title").textContent, /one/);

    await h.click("#close-session-project-config");
    assert.equal(h.elements.get("#session-list").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#session-project-config").classList.contains("hidden"), true);
});

test("missing project paths and Claude sandbox placeholders stay unassigned", async () => {
    const sessions = [
        { source: "claude_desktop", session_id: "missing", title: "未提供路径", recency_at: 4 },
        { source: "claude_desktop", session_id: "sandbox", cwd: "/private/var/empty", recency_at: 3 },
        { source: "claude", session_id: "empty", cwd: "  ", recency_at: 2 },
        { source: "codex", session_id: "known", cwd: "/work/project", recency_at: 1 },
    ];
    const h = await harness({ extraRoutes: [["GET /api/sessions", () => ({ sessions })]] });
    const groups = h.elements.get("#session-list").children
        .filter((node) => node.className.includes("session-project-group"));
    assert.equal(groups.length, 2);
    assert.equal(groups[0].dataset.projectPath, "");
    assert.match(groups[0].innerHTML, /未识别项目/);
    assert.match(groups[0].innerHTML, /3 个会话/);
    assert.equal(groups[0].children[0].children.length, 3);
    assert.equal(groups[1].children[0].children.length, 1);
});

test("project grouping escapes paths and titles and binds the exact selected channel", async () => {
    const h = await harness({ extraRoutes: [["GET /api/sessions", () => ({ sessions: [
        { source: "claude_desktop", session_id: "desk-safe", cwd: '/work/<app>"',
          title: '<img src=x onerror="alert(1)">', recency_at: 1 },
    ] })]] });
    await h.click("#open-session-modal");
    const group = h.elements.get("#session-list").children
        .find((node) => node.className.includes("session-project-group"));
    assert.match(group.innerHTML, /&lt;app&gt;&quot;/);
    const item = group.children[0].children[0];
    assert.doesNotMatch(item.innerHTML, /<img/);
    await item.dispatchEvent({ type: "click" });
    await h.flush();
    assert.equal(h.run("state.source"), "claude_desktop");
    assert.equal(h.run("state.sessionId"), "desk-safe");
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), true);
});

test("new-session select follows model loading, error and busy states", async () => {
    const h = await harness();
    await h.run('openNewSessionProject({path: "/fixture/project", name: "project"})');
    const select = h.elements.get("#new-session-model");
    assert.equal(select.disabled, false);
    for (const status of ["loading", "error"]) {
        h.run(`state.newSessionModelsStatus = "${status}"; renderNewSessionControls()`);
        assert.equal(select.disabled, true);
    }
    h.run('state.newSessionModelsStatus = "ready"; state.newSessionBusy = true; renderNewSessionControls()');
    assert.equal(select.disabled, true);
    h.run('state.newSessionBusy = false; renderNewSessionControls()');
    assert.equal(select.disabled, false);
});

test("prompt settings load defaults, preview changes and save without changing result", async () => {
    const h = await harness();
    h.run('setResult("已生成结果")');
    await h.click("#open-prompt-settings");
    assert.equal(h.run("state.promptConfigStatus"), "ready");
    assert.equal(h.elements.get("#prompt-template").value, "快速默认");
    assert.equal(h.elements.get("#prompt-default-mode").value, "quick");
    assert.match(h.elements.get("#prompt-config-origin").textContent, /内置默认/);
    h.elements.get("#prompt-template").value = "用户自定义模式";
    await h.elements.get("#prompt-template").dispatchEvent({type: "input"});
    h.routes.set("POST /api/prompt-config", (_url, options) => ({
        ...JSON.parse(options.body),
        effective: JSON.parse(options.body),
    }));
    await h.click("#prompt-settings-save");
    assert.equal(h.run("state.result"), "已生成结果");
    assert.equal(h.requests("/api/prompt-config").filter((call) => call.method === "POST").length, 1);
});

test("prompt settings show built-in and existing custom template sources", async () => {
    const h = await harness();
    await h.click("#open-prompt-settings");
    assert.equal(h.run("state.promptConfigStatus"), "ready");
    assert.equal(h.elements.get("#prompt-template").value, "快速默认");
    assert.match(h.elements.get("#prompt-config-origin").textContent, /内置默认/);

    const custom = promptConfigFixture();
    custom.effective.modes.quick = "已保存的快速模式";
    delete custom.sources;
    h.routes.set("GET /api/prompt-config", () => custom);
    await h.click("#open-prompt-settings");
    assert.equal(h.elements.get("#prompt-template").value, "已保存的快速模式");
    assert.match(h.elements.get("#prompt-config-origin").textContent, /已自定义/);

    assert.doesNotMatch(html, /新增自定义覆盖/);
    assert.doesNotMatch(html, /已有配置/);
});

test("prompt settings leave loading on failure and recover through retry", async () => {
    const h = await harness();
    h.routes.set("GET /api/prompt-config", () => {
        throw new Error("配置服务不可用");
    });
    await h.click("#open-prompt-settings");
    assert.equal(h.run("state.promptConfigStatus"), "error");
    assert.match(h.elements.get("#prompt-config-status").textContent, /读取配置失败/);
    assert.equal(h.elements.get("#prompt-config-retry").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#prompt-settings-save").disabled, true);
    assert.equal(h.elements.get("#prompt-template").value, "");

    h.routes.set("GET /api/prompt-config", promptConfigFixture);
    await h.click("#prompt-config-retry");
    assert.equal(h.run("state.promptConfigStatus"), "ready");
    assert.match(h.elements.get("#prompt-config-status").textContent, /可编辑当前生效值/);
    assert.equal(h.elements.get("#prompt-config-retry").classList.contains("hidden"), true);
    assert.equal(h.elements.get("#prompt-settings-save").disabled, false);
    assert.equal(h.elements.get("#prompt-template").value, "快速默认");
});

test("review mode is available and user profiles switch through the prompt API", async () => {
    const h = await harness({ search: "?source=codex&session_id=session-one&user=alice" });
    assert.equal(h.run("state.promptUser"), "alice");
    assert.equal(h.requests("/api/prompt-config")[0].url.searchParams.get("user"), "alice");
    assert.equal(
        h.requests("/api/prompt-config")[0].headers["X-Prompt-Sidecar-User"],
        "alice",
    );
    await h.modes.find((mode) => mode.dataset.mode === "review")
        .dispatchEvent({ type: "click" });
    assert.equal(h.run("state.mode"), "review");

    h.elements.get("#prompt-config-user").value = "bob";
    await h.click("#prompt-config-switch-user");
    assert.equal(h.run("state.promptUser"), "bob");
    assert.equal(
        h.requests("/api/prompt-config").at(-1).url.searchParams.get("user"),
        "bob",
    );

    const imported = promptConfigFixture();
    imported.user_id = "bob";
    imported.effective.modes.review = "导入后的审查模式";
    h.routes.set("POST /api/prompt-config/import", (_url, options) => ({
        ...imported,
        effective: JSON.parse(options.body).effective || imported.effective,
    }));
    await h.run(`importPromptDocument({
        schema: "prompt-sidecar.prompt-settings",
        schema_version: 1,
        overrides: { modes: { review: "导入后的审查模式" } }
    })`);
    const importRequest = h.requests("/api/prompt-config/import")
        .find((call) => call.method === "POST");
    assert.equal(importRequest.headers["X-Prompt-Sidecar-User"], "bob");
    assert.equal(h.run("state.promptUser"), "bob");
});

test("polish model choice stays pending until the first real polish succeeds", async () => {
    const h = await harness({ extraRoutes: [[
        "GET /api/polish-models",
        (url) => url.searchParams.get("provider")
            ? {
                ok: true,
                active_provider: "custom",
                active_model_id: "active-model",
                providers: [{ id: "custom", label: "custom", has_auth: true }],
                provider: "custom",
                models: [
                    { id: "custom/fast", label: "Fast" },
                    { id: "custom/deep", label: "Deep" },
                ],
            }
            : {
                ok: true,
                active_provider: "custom",
                active_model_id: "active-model",
                providers: [{ id: "custom", label: "custom", has_auth: true }],
            },
    ]] });
    await h.click("#open-polish-model");
    assert.equal(h.elements.get("#polish-follow-model").textContent, "active-model");
    assert.equal(h.requests("/api/polish-models").length, 1);
    assert.equal(h.requests("/api/polish-models")[0].url.searchParams.get("provider"), null);

    await h.click("#polish-model-manual");
    await h.flush();
    assert.equal(h.requests("/api/polish-models").at(-1).url.searchParams.get("provider"), "custom");
    h.elements.get("#polish-model-id").value = "custom/fast";
    await h.elements.get("#polish-model-id").dispatchEvent({ type: "input" });
    await h.click("#polish-model-apply");
    assert.equal(h.run("state.polishModelPreference.status"), "pending");
    assert.match(h.elements.get("#model-label").textContent, /custom\/fast（待验证）/);

    h.routes.set("POST /api/polish", () => ({
        polished: "润色结果",
        elapsed_ms: 4,
        polish_provider: "custom",
        polish_model: "custom/fast",
    }));
    h.elements.get("#draft").value = "继续实现";
    await h.click("#polish-button");
    await h.flush();
    const request = JSON.parse(h.requests("/api/polish")[0].body);
    assert.equal(request.polish_provider, "custom");
    assert.equal(request.polish_model, "custom/fast");
    assert.equal(h.run("state.polishModelPreference.status"), "verified");
    assert.match(h.elements.get("#model-label").textContent, /custom\/fast（可用）/);

    await h.click("#open-polish-model");
    h.elements.get("#polish-model-id").value = "custom/broken";
    await h.elements.get("#polish-model-id").dispatchEvent({ type: "input" });
    await h.click("#polish-model-apply");
    assert.equal(h.run("state.polishModelPreference.modelId"), "custom/broken");
    assert.equal(h.run("state.polishModelPreference.status"), "pending");
    h.run(`fetchJson = async () => {
        const error = new Error("model failed");
        error.code = "polish_model_failed";
        throw error;
    };`);
    await h.click("#polish-button");
    assert.equal(h.run("state.polishModelPreference.modelId"), "custom/fast");
    assert.equal(h.run("state.polishModelPreference.status"), "verified");
    assert.match(h.elements.get("#model-label").textContent, /custom\/fast（可用）/);
});

test("hosted panel uses the loopback connector API from the URL", async () => {
    const h = await harness({
        search: "?api=http%3A%2F%2F127.0.0.1%3A9876&source=codex&session_id=session-one",
    });
    assert.equal(h.requests("/api/bootstrap")[0].url.origin, "http://127.0.0.1:9876");
    assert.equal(h.requests("/api/context")[0].url.origin, "http://127.0.0.1:9876");
    assert.match(h.elements.get("#connector-status").textContent, /已连接/);
});

test("unbound initialization opens the picker and explicit binding reloads context", async () => {
    const h = await harness({ search: "", context: () => ({
        available: false, requires_binding: true,
    }) });
    assert.equal(h.requests("/api/context")[0].url.search, "");
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#session-filter").focused, true);
    assert.equal(h.run("state.sessionId"), "");
    h.routes.set("GET /api/context", (url) => contextResponse(url.searchParams.get("session_id")));
    h.run('bindSession("codex", "session-two")');
    await h.flush();
    assert.equal(h.run("state.sessionId"), "session-two");
    assert.equal(h.location.searchParams.get("session_id"), "session-two");
    assert.equal(h.location.searchParams.get("source"), "codex");
    assert.match(h.elements.get("#target-model-label").textContent, /session-model/);
});

test("stale URL binding offers and switches to the newest session", async () => {
    const h = await harness({ search: "?source=codex&session_id=session-one" });
    const followButton = h.elements.get("#follow-latest-session");
    assert.equal(h.run("state.sessionId"), "session-one");
    assert.equal(followButton.hidden, false);
    assert.match(h.elements.get("#binding-note").textContent, /旧会话/);
    assert.match(h.elements.get("#binding-note").textContent, /会话二/);
    await h.click("#follow-latest-session");
    await h.flush();
    assert.equal(h.run("state.sessionId"), "session-two");
    assert.equal(h.location.searchParams.get("session_id"), "session-two");
    assert.equal(followButton.hidden, true);
});

test("desktop prompt fill reports awaiting manual submit instead of sent", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => ({
        ok: true, mode: "queue",
        delivery: "desktop-prompt-filled",
        stop_reason: "awaiting_manual_submit",
    }));
    h.run('setResult("确认后的提示词")');
    await h.click("#send-button");
    assert.equal(h.elements.get("#status-badge").textContent, "已填入待发送");
    assert.match(h.elements.get("#send-feedback").textContent, /请在 App 内确认后按回车发送/);
    assert.doesNotMatch(h.elements.get("#send-feedback").textContent, /已发送到当前会话/);
});

test("draft analysis stays inside the draft column and does not consume output space", () => {
    const draftColumn = html.indexOf('id="draft-column"');
    const advancedOptions = html.indexOf('class="advanced-options"');
    const draftAnalysis = html.indexOf('id="draft-analysis"');
    const polishButton = html.indexOf('id="polish-button"');
    const outputColumn = html.indexOf('id="output-column"');

    assert.ok(draftColumn < advancedOptions);
    assert.ok(advancedOptions < polishButton);
    assert.ok(polishButton < draftAnalysis);
    assert.ok(draftAnalysis < outputColumn);
});

test("draft analysis renders input type, five fields, statuses and sources", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({
        ok: true,
        polished: "润色后的提示词",
        draft_analysis: draftAnalysisFixture(),
        elapsed_ms: 12,
    }));
    h.elements.get("#draft").value = "实现草稿分析面板";
    await h.click("#polish-button");

    const panel = h.elements.get("#draft-analysis");
    const body = h.elements.get("#draft-analysis-body").innerHTML;
    assert.equal(panel.hidden, false);
    assert.equal(panel.classList.contains("hidden"), false);
    assert.equal(panel.open, true);
    assert.match(h.elements.get("#draft-analysis-summary").textContent, /功能需求/);
    assert.match(body, /feature_request/);
    for (const label of ["任务目标", "上下文", "约束条件", "期望产出", "验收标准"]) {
        assert.match(body, new RegExp(label));
    }
    assert.match(body, /draft-analysis-status explicit/);
    assert.match(body, /draft-analysis-status inferred/);
    assert.match(body, /来源 · 草稿/);
    assert.match(body, /来源 · 上下文/);
    assert.match(body, /来源 · 推断/);
    assert.doesNotMatch(body, /data-analysis-group=/);
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.elements.get("#copy-button").disabled, false);

    await h.click("#restore-button");
    assert.equal(panel.hidden, true);
    assert.equal(panel.classList.contains("hidden"), true);
    assert.equal(h.elements.get("#draft-analysis-body").innerHTML, "");
});

test("draft analysis separates missing fields, open questions and assumptions", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({
        ok: true,
        polished: "润色后的提示词",
        draft_analysis: draftAnalysisFixture({
            acceptance_criteria: { status: "missing", items: [] },
            missing_fields: ["acceptance_criteria"],
            open_questions: ["是否需要持久化分析结果？"],
            assumptions: ["默认分析只对应当前草稿。"],
        }),
    }));
    h.elements.get("#draft").value = "只实现当前范围";
    await h.click("#polish-button");

    const body = h.elements.get("#draft-analysis-body").innerHTML;
    assert.match(body, /data-analysis-group="missing_fields"/);
    assert.match(body, /data-analysis-group="open_questions"/);
    assert.match(body, /data-analysis-group="assumptions"/);
    assert.match(body, /验收标准/);
    assert.match(body, /是否需要持久化分析结果/);
    assert.match(body, /默认分析只对应当前草稿/);
    assert.match(body, /不是用户已确认的事实/);
});

test("unavailable draft analysis is non-blocking and keeps the polished result usable", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({
        ok: true,
        polished: "仍可发送的润色结果",
        draft_analysis: {
            status: "unavailable",
            input_type: "unknown",
            reason: "模型只返回了纯文本",
        },
    }));
    h.elements.get("#draft").value = "旧格式草稿";
    await h.click("#polish-button");

    const panel = h.elements.get("#draft-analysis");
    const body = h.elements.get("#draft-analysis-body").innerHTML;
    assert.equal(panel.hidden, false);
    assert.equal(panel.classList.contains("hidden"), false);
    assert.equal(panel.open, true);
    assert.match(body, /本次未返回结构化草稿分析/);
    assert.match(body, /仍可继续编辑、复制或发送/);
    assert.match(body, /模型只返回了纯文本/);
    assert.equal(h.elements.get("#result").value, "仍可发送的润色结果");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.elements.get("#copy-button").disabled, false);
});

test("late draft analysis stays hidden after a newer draft invalidates it", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({
        ok: true,
        polished: "第一版结果",
        draft_analysis: draftAnalysisFixture(),
    }));
    h.elements.get("#draft").value = "第一版草稿";
    await h.click("#polish-button");
    const panel = h.elements.get("#draft-analysis");
    assert.equal(panel.hidden, false);

    const late = deferred();
    h.routes.set("POST /api/polish", () => late.promise);
    const pending = h.click("#polish-button");
    assert.equal(panel.hidden, true);

    h.elements.get("#draft").value = "第二版草稿";
    await h.elements.get("#draft").dispatchEvent({ type: "input" });
    late.resolve({
        ok: true,
        polished: "旧草稿的迟到结果",
        draft_analysis: draftAnalysisFixture(),
    });
    await pending;

    assert.equal(h.run("state.result"), "第一版结果");
    assert.equal(h.elements.get("#result").value, "第一版结果");
    assert.equal(h.elements.get("#status-badge").textContent, "已生成");
    assert.equal(panel.hidden, true);
    assert.equal(panel.classList.contains("hidden"), true);
    assert.equal(h.elements.get("#draft-analysis-body").innerHTML, "");
});

test("draft analysis is cleared on new polish, draft edits and session switches", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({
        ok: true,
        polished: "第一版结果",
        draft_analysis: draftAnalysisFixture(),
    }));
    h.elements.get("#draft").value = "第一版草稿";
    await h.click("#polish-button");
    const panel = h.elements.get("#draft-analysis");
    assert.equal(panel.hidden, false);
    assert.equal(panel.classList.contains("hidden"), false);

    const late = deferred();
    h.routes.set("POST /api/polish", () => late.promise);
    const pending = h.click("#polish-button");
    assert.equal(panel.hidden, true);
    assert.equal(panel.classList.contains("hidden"), true);
    assert.equal(panel.open, false);

    h.elements.get("#draft").value = "第二版草稿";
    await h.elements.get("#draft").dispatchEvent({ type: "input" });
    assert.equal(panel.hidden, true);

    await h.run('bindSession("codex", "session-two")');
    assert.equal(panel.hidden, true);
    late.resolve({
        ok: true,
        polished: "迟到结果",
        draft_analysis: draftAnalysisFixture(),
    });
    await pending;
    assert.equal(panel.hidden, true);
    assert.equal(h.elements.get("#draft-analysis-body").innerHTML, "");
    assert.equal(h.run("state.result"), "");
});

test("polish uses the standalone payload and keeps results editable without sending", async () => {
    const h = await harness();
    h.routes.set("POST /api/polish", () => ({ ok: true, polished: "润色后的提示词", elapsed_ms: 12 }));
    h.elements.get("#draft").value = "  原始草稿  ";
    await h.modes[1].dispatchEvent({ type: "click" });
    h.elements.get("#output-style").value = "detailed";
    await h.elements.get("#output-style").dispatchEvent({ type: "change" });
    h.elements.get("#output-structure").value = "结论,验证";
    await h.elements.get("#output-structure").dispatchEvent({ type: "input" });
    await h.click("#polish-button");
    const [request] = h.requests("/api/polish");
    assert.deepEqual(JSON.parse(request.body), {
        draft: "原始草稿", mode: "structured", use_context: true,
        context: "已读取任务上下文", session_id: "session-one", source: "codex",
        output_style: "detailed", output_structure: "结论,验证",
    });
    assert.equal(request.headers["Content-Type"], "application/json");
    assert.equal(request.cache, "no-store");
    assert.equal(h.run("state.result"), "润色后的提示词");
    assert.equal(h.elements.get("#result").value, "润色后的提示词");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.run("state.busy"), false);
    assert.equal(h.requests("/api/send").length, 0);
    h.elements.get("#result").value = "手动修改结果";
    await h.elements.get("#result").dispatchEvent({ type: "input" });
    assert.equal(h.run("state.result"), "手动修改结果");
    await h.click("#restore-button");
    assert.equal(h.run("state.result"), "  原始草稿  ");
});

function nextStepResponse(overrides = {}) {
    return {
        ok: true, source: "codex", session_id: "session-one", status: "ready",
        analysis_id: "analysis-one", anchor_turn_id: "turn-one", request_text: "继续验证",
        basis: {
            user_request: "完成回归检查", final_result: "已通过单元测试",
            evidence: ["<fixture>"], reason: "还需要集成验证",
        },
        questions: [], ...overrides,
    };
}

test("next-step keeps manual prompt choices through profile loads until a profile switch", async () => {
    const profile = deferred();
    const h = await harness({
        search: "?source=codex&session_id=session-one&user=alice",
        extraRoutes: [["GET /api/prompt-config", () => profile.promise]],
    });
    const selectedMode = h.modes.find((mode) => mode.dataset.mode === "structured");
    const style = h.elements.get("#output-style");
    const structure = h.elements.get("#output-structure");
    await selectedMode.dispatchEvent({ type: "click" });
    style.value = "detailed";
    await style.dispatchEvent({ type: "change" });
    structure.value = "验证,结论";
    await structure.dispatchEvent({ type: "input" });
    profile.resolve({ ...promptConfigFixture(), user_id: "alice" });
    await h.flush();
    assert.equal(selectedMode.classList.contains("active"), true);
    assert.equal(style.value, "detailed");
    assert.equal(structure.value, "验证,结论");

    h.routes.set("GET /api/prompt-config", (url) => {
        const config = promptConfigFixture();
        const user = url.searchParams.get("user");
        if (user === "bob") {
            config.effective.defaults = {
                mode: "review", style: "standard", output_structure: ["限制", "下一步"],
            };
        }
        return { ...config, user_id: user };
    });
    await h.click("#open-prompt-settings");
    await h.click("#close-prompt-settings");
    assert.equal(selectedMode.classList.contains("active"), true);

    h.routes.set("POST /api/next-step", () => nextStepResponse());
    await h.click("#next-step-analyze");
    const request = h.requests("/api/next-step")[0];
    assert.deepEqual(JSON.parse(request.body), {
        source: "codex", session_id: "session-one", mode: "structured",
        output_style: "detailed", output_structure: "验证,结论",
    });
    assert.equal(request.url.searchParams.get("user"), "alice");
    assert.equal(request.headers["X-Prompt-Sidecar-User"], "alice");

    await h.click("#open-prompt-settings");
    h.elements.get("#prompt-config-user").value = "bob";
    await h.click("#prompt-config-switch-user");
    await h.click("#close-prompt-settings");
    assert.equal(style.value, "standard");
    assert.equal(structure.value, "限制,下一步");
    await h.click("#next-step-analyze");
    const switchedRequest = h.requests("/api/next-step")[1];
    assert.deepEqual(JSON.parse(switchedRequest.body), {
        source: "codex", session_id: "session-one", mode: "review",
        output_style: "standard", output_structure: "限制,下一步",
    });
    assert.equal(switchedRequest.url.searchParams.get("user"), "bob");
});

test("session card starts analysis and OUTPUT shows one shared editable draft", async () => {
    const h = await harness();
    const [input, output] = html.split("OUTPUT");
    assert.match(input, /session-card[\s\S]*?id="next-step-analyze"[^>]*>\s*分析下一步/);
    assert.doesNotMatch(input, /id="next-step-(panel|status|details|answer)"/);
    assert.match(output, /id="next-step-panel"/);
    assert.doesNotMatch(html, /id="continue-button"/);
    assert.doesNotMatch(html, /id="next-step-(text|send|copy)"/);
    assert.match(html, /id="send-button"[^>]*>\s*发送到原会话/);
    assert.equal(h.elements.get("#next-step-analyze").hidden, false);
    await h.modes.find((mode) => mode.dataset.mode === "review")
        .dispatchEvent({ type: "click" });
    h.elements.get("#output-style").value = "detailed";
    await h.elements.get("#output-style").dispatchEvent({ type: "change" });
    h.elements.get("#output-structure").value = "结论,验证";
    await h.elements.get("#output-structure").dispatchEvent({ type: "input" });
    const response = deferred();
    h.routes.set("POST /api/next-step", () => response.promise);
    const analysis = h.click("#next-step-analyze");
    await h.click("#next-step-analyze");
    assert.equal(h.elements.get("#next-step-analyze").disabled, true);
    assert.equal(h.requests("/api/next-step").length, 1);
    response.resolve(nextStepResponse());
    await analysis;
    assert.deepEqual(JSON.parse(h.requests("/api/next-step")[0].body), {
        source: "codex", session_id: "session-one", mode: "review",
        output_style: "detailed", output_structure: "结论,验证",
    });
    assert.equal(h.elements.get("#result").value, "继续验证");
    assert.equal(h.elements.get("#result").readOnly, false);
    assert.match(h.elements.get("#next-step-basis").innerHTML, /完成回归检查/);
    assert.match(h.elements.get("#next-step-basis").innerHTML, /&lt;fixture&gt;/);
    assert.equal(h.elements.get("#send-mode-row").hidden, true);
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.requests("/api/send").length, 0);
});

function workbuddyContinuationRoutes(continuation, {
    readOnly = false, send = true, sendModes = ["queue", "steer"],
} = {}) {
    return [
        ["GET /api/config", () => ({ bridges: { workbuddy: { read_only: readOnly } } })],
        ["GET /api/health", () => ({ bridges: { workbuddy: { status: "available", capabilities: {
            read_context: true, send, send_modes: sendModes,
            ...(continuation ? { turn_continuation: continuation } : {}),
        } } } })],
    ];
}

test("continuation prefers queue over steer and polls its original source", async () => {
    const h = await harness({
        search: "?source=workbuddy&session_id=session-one",
        extraRoutes: workbuddyContinuationRoutes(
            { analysis: true, send_mode: "steer" }, { sendModes: ["steer", "queue"] },
        ),
    });
    h.routes.set("POST /api/next-step", () => nextStepResponse({ source: "workbuddy" }));
    h.routes.set("POST /api/send", () => ({
        ok: true, delivery_status: "unknown", delivery_id: "workbuddy/delivery",
    }));
    h.routes.set("GET /api/next-step/delivery", (url) => {
        assert.equal(url.searchParams.get("delivery_id"), "workbuddy/delivery");
        assert.equal(url.searchParams.get("source"), "workbuddy");
        return { ok: true, delivery_status: "started" };
    });
    assert.equal(h.elements.get("#next-step-analyze").hidden, false);
    await h.click("#next-step-analyze");
    assert.deepEqual(JSON.parse(h.requests("/api/next-step")[0].body), {
        source: "workbuddy", session_id: "session-one", mode: "quick",
        output_style: "concise", output_structure: "结论,变更",
    });
    assert.equal(h.elements.get("#send-button").textContent, "发送到原会话");
    assert.equal(h.elements.get("#send-button").disabled, false);
    const message = "  继续验证\n\n";
    h.elements.get("#result").value = message;
    await h.click("#send-button");
    assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
        source: "workbuddy", session_id: "session-one", mode: "queue", message,
        analysis_id: "analysis-one",
    });
    await advanceNextStepPoll(h);
    assert.match(h.elements.get("#next-step-status").textContent, /已开始/);
    assert.equal(h.timers.size, 0);
});

test("continuation falls back to steer when it is the only supported send mode", async () => {
    const h = await harness({
        search: "?source=workbuddy&session_id=session-one",
        extraRoutes: workbuddyContinuationRoutes({ analysis: true }, { sendModes: ["steer"] }),
    });
    h.routes.set("POST /api/next-step", () => nextStepResponse({ source: "workbuddy" }));
    h.routes.set("POST /api/send", () => ({ ok: true, delivery_status: "started" }));
    await h.click("#next-step-analyze");
    assert.equal(h.elements.get("#send-button").disabled, false);
    await h.click("#send-button");
    assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
        source: "workbuddy", session_id: "session-one", mode: "steer", message: "继续验证",
        analysis_id: "analysis-one",
    });
});

for (const [unavailable, options] of [
    ["bridge is read-only", { readOnly: true }],
    ["bridge does not support sending", { send: false }],
    ["bridge declares no send modes", { sendModes: [] }],
    ["bridge declares only unsupported send modes", { sendModes: ["unexpected"] }],
]) {
    test(`continuation remains copyable when ${unavailable}`, async () => {
        const writes = [];
        const h = await harness({
            search: "?source=workbuddy&session_id=session-one",
            extraRoutes: workbuddyContinuationRoutes({ analysis: true }, options),
            clipboard: { writeText: (value) => writes.push(value) },
        });
        h.routes.set("POST /api/next-step", () => nextStepResponse({ source: "workbuddy" }));
        await h.click("#next-step-analyze");
        assert.equal(h.elements.get("#send-button").hidden, true);
        assert.equal(h.elements.get("#send-button").disabled, true);
        assert.equal(h.elements.get("#copy-button").disabled, false);
        assert.equal(h.elements.get("#result").readOnly, false);
        await h.click("#copy-button");
        await h.click("#send-button");
        assert.deepEqual(writes, ["继续验证"]);
        assert.equal(h.requests("/api/send").length, 0);
    });
}

for (const capability of [undefined, { analysis: false }]) {
    test(`session card requires explicit analysis capability (${capability ? "disabled" : "absent"})`, async () => {
        const h = await harness({
            search: "?source=workbuddy&session_id=session-one",
            extraRoutes: workbuddyContinuationRoutes(capability),
        });
        assert.equal(h.elements.get("#next-step-analyze").hidden, true);
        await h.click("#next-step-analyze");
        assert.equal(h.requests("/api/next-step").length, 0);
        assert.equal(h.elements.get("#send-mode-row").hidden, false);
    });
}

for (const mismatch of [{ source: "dsh" }, { session_id: "other-session" }]) {
    test(`analysis response must match bound ${Object.keys(mismatch)[0]}`, async () => {
        const h = await harness();
        h.routes.set("POST /api/next-step", () => nextStepResponse(mismatch));
        await h.click("#next-step-analyze");
        assert.match(h.elements.get("#next-step-status").textContent, /当前会话不一致/);
        assert.equal(h.elements.get("#result").value, "");
        assert.equal(h.elements.get("#send-button").disabled, true);
        await h.click("#send-button");
        assert.equal(h.requests("/api/send").length, 0);
    });
}

test("answering a decision reanalyzes the original ID and still requires explicit send", async () => {
    const h = await harness({ search: "?source=codex&session_id=session-one&user=alice" });
    h.run(`persistPolishModelPreference({
        mode: "explicit", provider: "custom", modelId: "fast", status: "pending",
    })`);
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        polish_provider: "custom", polish_model: "fast",
        status: "needs_user_decision", request_text: "不可发送",
        questions: ["请选择验证范围"],
    }));
    await h.click("#next-step-analyze");
    const initialRequest = JSON.parse(h.requests("/api/next-step")[0].body);
    assert.equal(initialRequest.polish_provider, "custom");
    assert.equal(initialRequest.polish_model, "fast");
    assert.equal(h.run("state.polishModelPreference.status"), "verified");
    assert.match(h.elements.get("#next-step-questions").innerHTML, /请选择验证范围/);
    assert.equal(h.elements.get("#send-button").disabled, true);
    assert.equal(h.elements.get("#next-step-answer").disabled, true);
    const text = h.elements.get("#result");
    assert.equal(text.value, "");
    text.value = "  只验证本地环境\n";
    await text.dispatchEvent({ type: "input" });
    assert.equal(h.elements.get("#copy-button").disabled, true);
    await h.click("#send-button");
    assert.equal(h.requests("/api/send").length, 0);
    await h.modes.find((mode) => mode.dataset.mode === "agent")
        .dispatchEvent({ type: "click" });
    h.elements.get("#output-style").value = "standard";
    await h.elements.get("#output-style").dispatchEvent({ type: "change" });
    h.elements.get("#output-structure").value = "验证,限制";
    await h.elements.get("#output-structure").dispatchEvent({ type: "input" });
    h.run(`persistPolishModelPreference({
        mode: "explicit", provider: "secondary", modelId: "deep", status: "pending",
    })`);
    const response = deferred();
    h.routes.set("POST /api/next-step", () => response.promise);
    const reanalysis = h.click("#next-step-answer");
    await h.click("#next-step-answer");
    assert.equal(h.requests("/api/next-step").length, 2);
    const request = h.requests("/api/next-step")[1];
    assert.equal(request.url.searchParams.get("user"), "alice");
    assert.equal(request.headers["X-Prompt-Sidecar-User"], "alice");
    assert.deepEqual(JSON.parse(request.body), {
        source: "codex", session_id: "session-one", mode: "agent", analysis_id: "analysis-one",
        output_style: "standard", output_structure: "验证,限制",
        polish_provider: "secondary", polish_model: "deep",
        answer: "  只验证本地环境\n",
    });
    response.resolve(nextStepResponse({
        analysis_id: "revised", request_text: "仅运行本地验证",
        polish_provider: "secondary", polish_model: "deep",
    }));
    await reanalysis;
    assert.equal(text.value, "仅运行本地验证");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.requests("/api/send").length, 0);
    h.routes.set("POST /api/send", () => ({ ok: true, delivery_status: "started" }));
    await h.click("#send-button");
    assert.equal(JSON.parse(h.requests("/api/send")[0].body).analysis_id, "revised");
});

test("next-step only verifies a pending model after a real generation", async () => {
    const h = await harness();
    h.run(`persistPolishModelPreference({
        mode: "explicit", provider: "custom", modelId: "fast", status: "pending",
    })`);
    h.routes.set("POST /api/next-step", () => nextStepResponse({ status: "in_progress" }));
    await h.click("#next-step-analyze");
    assert.equal(h.run("state.polishModelPreference.status"), "pending");
});

for (const changed of [false, true]) {
    test(`next-step model failure ${changed ? "keeps a newer selection" : "restores the last model"}`, async () => {
        const h = await harness();
        h.run(`persistPolishModelPreference({
            mode: "explicit", provider: "custom", modelId: "broken", status: "pending",
            lastGood: { mode: "explicit", provider: "custom", modelId: "fast", status: "verified" },
        })`);
        const response = deferred();
        h.routes.set("POST /api/next-step", () => response.promise);
        const analysis = h.click("#next-step-analyze");
        if (changed) {
            h.run(`persistPolishModelPreference({
                mode: "explicit", provider: "secondary", modelId: "deep", status: "pending",
            })`);
        }
        response.resolve({
            httpStatus: 502,
            body: { error: "模型不可用", error_code: "polish_model_failed" },
        });
        await analysis;
        const message = h.elements.get("#next-step-status").textContent;
        assert.match(message, /模型不可用/);
        assert.equal(message.includes("已恢复上一模型"), !changed);
        assert.equal(h.run("state.polishModelPreference.modelId"), changed ? "deep" : "fast");
        assert.equal(h.requests("/api/next-step").length, 1);
    });
}

const sheetRecommendation = {
    id: "skill-1", name: "<表格>", scope: "project", step: "核对 <Excel> 中的升级记录。",
};
const reportRecommendation = {
    id: "skill-2", name: "好好说话", scope: "platform", step: "用通俗中文写汇报。",
};

function skillMatching(recommendations = [sheetRecommendation], status = "ready") {
    return { status, recommendations };
}

function skillAdoptButtons(h) {
    const list = h.elements.get("#skill-recommendations-list");
    const descendants = (nodes) => nodes.flatMap((node) => [node, ...descendants(node.children)]);
    return descendants(list.children).filter((node) => node.type === "button");
}

test("polish shows safe skill text in OUTPUT and adopts each suggestion into the edited draft", async () => {
    const h = await harness();
    const generated = "请分析 Excel 并汇报。";
    h.elements.get("#draft").value = "分析 Excel 并汇报";
    h.routes.set("POST /api/polish", () => ({
        ok: true, polished: generated,
        skill_matching: skillMatching([sheetRecommendation, reportRecommendation, sheetRecommendation,
            { ...reportRecommendation, id: "duplicated-content" }]),
    }));
    h.routes.set("POST /api/send", () => ({ ok: true }));
    await h.click("#polish-button");
    const panel = h.elements.get("#skill-recommendations");
    const result = h.elements.get("#result");
    assert.ok(html.indexOf('id="skill-recommendations"') > html.indexOf('id="next-step-column"'));
    assert.ok(html.indexOf('id="skill-recommendations"') < html.indexOf('id="polish-model-modal"'));
    assert.equal(panel.hidden, false);
    assert.equal(h.elements.get("#skill-recommendations-status").hidden, true);
    assert.equal(result.value, generated);
    const [first, second, ...duplicates] = skillAdoptButtons(h);
    assert.equal(duplicates.length, 0);
    const serialized = JSON.stringify(h.elements.get("#skill-recommendations-list").children);
    assert.match(serialized, /"textContent":"<表格>"/);
    assert.match(serialized, /"textContent":"核对 <Excel> 中的升级记录。"/);
    const edit = "  我已补上附件，请核对。  \n";
    result.value = edit;
    await result.dispatchEvent({ type: "input" });
    await second.dispatchEvent({ type: "click" });
    assert.equal(first.disabled, false);
    assert.equal(second.disabled, true);
    assert.match(result.value, /好好说话.*用通俗中文写汇报/);
    assert.doesNotMatch(result.value, /<表格>/);
    await first.dispatchEvent({ type: "click" });
    await first.dispatchEvent({ type: "click" });
    assert.ok(result.value.startsWith(edit));
    assert.equal(result.value.split("<表格>").length, 2);
    assert.match(result.value, /<表格>.*核对 <Excel> 中的升级记录/);
    assert.equal(h.requests("/api/send").length, 0);
    await h.click("#send-button");
    assert.equal(JSON.parse(h.requests("/api/send")[0].body).message, result.value);
});

test("next-step labels stale recommendations without changing the analysis or project binding", async () => {
    const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        project_fingerprint: "original-fingerprint",
        project_space: { uses: [{ id: "P1" }] },
        skill_matching: skillMatching([sheetRecommendation, reportRecommendation], "stale"),
    }));
    const sendReceipt = deferred();
    h.routes.set("POST /api/send", () => sendReceipt.promise);
    await h.click("#next-step-analyze");
    const status = h.elements.get("#skill-recommendations-status");
    assert.equal(status.hidden, false);
    assert.match(status.textContent, /上次读取/);
    const [first, second] = skillAdoptButtons(h);
    assert.equal(first.disabled, false);
    assert.match(h.elements.get("#project-evidence-count").textContent, /采用 1 项/);
    await first.dispatchEvent({ type: "click" });
    assert.match(h.elements.get("#project-evidence-count").textContent, /原始生成记录/);
    assert.equal(h.run("nextStepAnalysis.data.anchor_turn_id"), "turn-one");
    const result = h.elements.get("#result");
    result.value = `  ${result.value}\n\n  最后记录证据。  \n`;
    await result.dispatchEvent({ type: "input" });
    const expected = result.value;
    const sending = h.click("#send-button");
    assert.equal(second.disabled, true);
    assert.equal(result.readOnly, true);
    await second.dispatchEvent({ type: "click" });
    await h.click("#send-button");
    sendReceipt.resolve({ ok: true, delivery_status: "started" });
    await sending;
    await second.dispatchEvent({ type: "click" });
    assert.equal(result.value, expected);
    assert.equal(h.requests("/api/send").length, 1);
    assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
        source: "codex", session_id: "session-one", mode: "queue", message: expected,
        analysis_id: "analysis-one", project_fingerprint: "original-fingerprint",
        project_space: { root: "", target_files: [], references: [], rules: [] },
    });
});

for (const change of ["session", "project"]) {
    test(`${change} switch invalidates visible recommendations and discards late results`, async () => {
        const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
        const result = h.elements.get("#result");
        h.elements.get("#draft").value = "原稿";
        const oldResponse = {
            ok: true, polished: "旧正文", skill_matching: skillMatching(),
        };
        h.routes.set("POST /api/polish", () => oldResponse);
        await h.click("#polish-button");
        const [oldButton] = skillAdoptButtons(h);
        const inFlight = deferred();
        h.routes.set("POST /api/polish", () => inFlight.promise);
        const request = h.click("#polish-button");
        assert.equal(oldButton.disabled, true);
        await oldButton.dispatchEvent({ type: "click" });
        assert.equal(result.value, "旧正文");
        if (change === "session") {
            await h.run('bindSession("codex", "session-two")');
        } else {
            const root = h.elements.get("#project-root");
            root.value = "/fixture/other";
            await root.dispatchEvent({ type: "input" });
        }
        assert.equal(h.elements.get("#skill-recommendations").hidden, true);
        h.routes.set("POST /api/polish", () => ({
            ok: true, polished: "新目标正文", skill_matching: skillMatching([reportRecommendation]),
        }));
        await h.click("#polish-button");
        inFlight.resolve(oldResponse);
        await request;
        await oldButton.dispatchEvent({ type: "click" });
        assert.equal(result.value, "新目标正文");
        const buttons = skillAdoptButtons(h);
        assert.equal(buttons.length, 1);
        await buttons[0].dispatchEvent({ type: "click" });
        assert.match(result.value, /好好说话/);
        assert.doesNotMatch(result.value, /<表格>/);
    });
}

test("no match, missing catalog, and catalog failures keep normal output without suggestions", async () => {
    const h = await harness();
    h.elements.get("#draft").value = "汇报时用「好好说话」";
    h.routes.set("POST /api/polish", () => ({
        ok: true, polished: "首次结果", skill_matching: skillMatching(),
    }));
    await h.click("#polish-button");
    const [oldButton] = skillAdoptButtons(h);
    const explicit = "请用「好好说话」写汇报，并列出验证结果。";
    const noRecommendations = [
        skillMatching([], "ready"), skillMatching([], "stale"), undefined,
        ...["error", "unavailable", "not_loaded", "disabled"].map((status) => (
            skillMatching([sheetRecommendation], status)
        )),
    ];
    for (const matching of noRecommendations) {
        h.routes.set("POST /api/polish", () => ({
            ok: true, polished: explicit, skill_matching: matching,
        }));
        await h.click("#polish-button");
        await oldButton.dispatchEvent({ type: "click" });
        assert.equal(h.elements.get("#result").value, explicit);
        assert.equal(h.elements.get("#skill-recommendations").hidden, true);
        assert.equal(h.elements.get("#skill-recommendations-status").hidden, true);
        assert.deepEqual(skillAdoptButtons(h), []);
        assert.equal(h.elements.get("#send-button").disabled, false);
    }
    assert.equal(h.requests("/api/context-overview").length, 1);
});

test("a next-step decision has no adoptable skills until the answered draft is generated", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        status: "needs_user_decision", skill_matching: skillMatching(),
    }));
    await h.click("#next-step-analyze");
    assert.equal(h.elements.get("#skill-recommendations").hidden, true);
    const result = h.elements.get("#result");
    result.value = "只核对升级前后的配置。";
    await result.dispatchEvent({ type: "input" });
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        analysis_id: "answered", skill_matching: skillMatching(),
    }));
    await h.click("#next-step-answer");
    assert.equal(JSON.parse(h.requests("/api/next-step")[1].body).answer, "只核对升级前后的配置。");
    const [button] = skillAdoptButtons(h);
    await button.dispatchEvent({ type: "click" });
    assert.match(result.value, /<表格>/);
});

test("next-step copy fallback and explicit queue preserve edited whitespace", async () => {
    const writes = [];
    const commands = [];
    const h = await harness({
        clipboard: { writeText: (value) => { writes.push(value); throw new Error("blocked"); } },
        execCommand: (name) => { commands.push(name); return true; },
    });
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    await h.click("#next-step-analyze");
    h.run('state.sendMode = "steer"; renderSendModes()');
    const message = "  自定义下一步\n\n  保留前导空格  \n";
    const text = h.elements.get("#result");
    text.value = message;
    await text.dispatchEvent({ type: "input" });
    await h.click("#copy-button");
    assert.deepEqual(writes, [message]);
    assert.deepEqual(commands, ["copy"]);
    assert.equal(text.focused, true);
    const response = deferred();
    h.routes.set("POST /api/send", () => response.promise);
    const sending = h.click("#send-button");
    await h.click("#send-button");
    assert.equal(h.elements.get("#send-button").disabled, true);
    response.resolve({ ok: true, delivery_status: "started", delivery_id: "delivery-one" });
    await sending;
    await h.click("#send-button");
    assert.equal(h.requests("/api/send").length, 1);
    assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
        source: "codex", session_id: "session-one", mode: "queue", message,
        analysis_id: "analysis-one",
    });
    assert.match(h.elements.get("#next-step-status").textContent, /已开始/);
});

async function advanceNextStepPoll(h) {
    const timer = [...h.timers].find(([, { delay }]) => delay === 2000);
    assert.ok(timer, "a delivery poll is scheduled");
    h.timers.delete(timer[0]);
    await timer[1].callback();
    await h.flush();
}

test("queued delivery polls through unknown until Codex starts the new turn", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    h.routes.set("POST /api/send", () => ({
        ok: true, delivery_status: "queued", delivery_id: "delivery/one",
    }));
    const statuses = ["unknown", "queued", "started"];
    h.routes.set("GET /api/next-step/delivery", (url) => {
        assert.equal(url.searchParams.get("delivery_id"), "delivery/one");
        assert.equal(url.searchParams.get("source"), "codex");
        return { ok: true, delivery_status: statuses.shift(), delivery_id: "delivery/one" };
    });
    await h.click("#next-step-analyze");
    await h.click("#send-button");
    const status = h.elements.get("#next-step-status");
    assert.match(status.textContent, /已排队/);
    await advanceNextStepPoll(h);
    assert.match(status.textContent, /送达状态未知/);
    await advanceNextStepPoll(h);
    assert.match(status.textContent, /已排队/);
    await advanceNextStepPoll(h);
    assert.match(status.textContent, /已开始/);
    assert.equal(h.requests("/api/next-step/delivery").length, 3);
    assert.equal(h.timers.size, 0);
    assert.equal(h.elements.get("#send-button").disabled, true);
});

test("stale send retains the edited draft but requires a fresh analysis", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    h.routes.set("POST /api/send", () => ({ httpStatus: 409, body: { status: "stale" } }));
    await h.click("#next-step-analyze");
    const text = h.elements.get("#result");
    text.value = "  编辑过的旧草稿\n";
    await h.click("#send-button");
    assert.equal(text.value, "  编辑过的旧草稿\n");
    assert.match(h.elements.get("#next-step-status").textContent, /重新分析/);
    assert.equal(h.elements.get("#send-button").disabled, true);
    assert.equal(h.elements.get("#copy-button").disabled, false);
    await h.click("#send-button");
    assert.equal(h.requests("/api/send").length, 1);
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        analysis_id: "fresh", anchor_turn_id: "turn-two", request_text: "新草稿",
    }));
    await h.click("#next-step-analyze");
    assert.equal(text.value, "新草稿");
    assert.equal(h.elements.get("#send-button").disabled, false);
});

test("stale decision reanalysis and already-submitted send honor backend error codes", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        status: "needs_user_decision", request_text: "", questions: ["确认验证范围"],
    }));
    await h.click("#next-step-analyze");
    h.elements.get("#result").value = "仅验证本地";
    h.routes.set("POST /api/next-step", () => ({
        httpStatus: 409, body: { ok: false, error_code: "next_step_stale" },
    }));
    await h.click("#next-step-answer");
    assert.match(h.elements.get("#next-step-status").textContent, /重新分析/);
    assert.equal(h.elements.get("#next-step-answer").disabled, true);
    await h.click("#next-step-answer");
    assert.equal(h.requests("/api/next-step").length, 2);
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    await h.click("#next-step-analyze");
    h.routes.set("POST /api/send", () => ({
        httpStatus: 409, body: { ok: false, error_code: "next_step_already_sent" },
    }));
    await h.click("#send-button");
    assert.equal(h.elements.get("#send-button").textContent, "发送到原会话");
    assert.match(h.elements.get("#next-step-status").textContent, /已提交/);
    assert.equal(h.elements.get("#send-button").disabled, true);
    await h.click("#send-button");
    assert.equal(h.requests("/api/send").length, 1);
});

for (const [status, label] of [
    ["in_progress", /仍在处理/], ["insufficient_context", /信息不足/],
    ["completed", /已完成/], ["blocked", /遇到阻塞/],
]) {
    test(`next-step ${status} shows its status without making a draft sendable`, async () => {
        const h = await harness();
        h.routes.set("POST /api/next-step", () => nextStepResponse({ status }));
        await h.click("#next-step-analyze");
        assert.match(h.elements.get("#next-step-status").textContent, label);
        assert.equal(h.elements.get("#result").value, "");
        assert.equal(h.elements.get("#send-button").disabled, true);
        await h.click("#send-button");
        assert.equal(h.requests("/api/send").length, 0);
    });
}

test("next-step in_progress retries after the target turn settles", async () => {
    const h = await harness();
    let calls = 0;
    h.routes.set("POST /api/next-step", () => {
        calls += 1;
        return calls === 1
            ? nextStepResponse({ status: "in_progress" })
            : nextStepResponse();
    });
    await h.click("#next-step-analyze");
    assert.equal(h.requests("/api/next-step").length, 1);
    assert.match(h.elements.get("#next-step-status").textContent, /自动重试/);
    assert.equal(h.elements.get("#next-step-analyze").disabled, true);
    const retry = [...h.timers.values()].find((timer) => timer.delay === 1500);
    assert.ok(retry, "in-progress analysis schedules one bounded retry");
    await retry.callback();
    await h.flush();
    assert.equal(h.requests("/api/next-step").length, 2);
    assert.equal(h.elements.get("#result").value, "继续验证");
    assert.equal(h.elements.get("#next-step-analyze").disabled, false);
});

test("next-step insufficient context stops without automatic retries", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        status: "insufficient_context",
    }));
    await h.click("#next-step-analyze");
    assert.equal(h.requests("/api/next-step").length, 1);
    assert.match(h.elements.get("#next-step-status").textContent, /信息不足/);
    assert.match(h.elements.get("#next-step-status").textContent, /补充上下文后手动重试/);
    assert.equal(h.elements.get("#next-step-analyze").disabled, false);
    assert.equal([...h.timers.values()].some((timer) => timer.delay === 1500), false);
});

test("switching during submit clears the draft and ignores a late stale receipt", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    h.routes.set("POST /api/send", () => response.promise);
    const response = deferred();
    await h.click("#next-step-analyze");
    const text = h.elements.get("#result");
    text.value = "旧会话已编辑草稿";
    const sending = h.click("#send-button");
    await h.run('bindSession("codex", "session-two")');
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        session_id: "session-two", analysis_id: "analysis-two", request_text: "新会话草稿",
    }));
    await h.click("#next-step-analyze");
    response.resolve({ httpStatus: 409, body: { ok: false, error_code: "next_step_stale" } });
    await sending;
    assert.equal(JSON.parse(h.requests("/api/send")[0].body).session_id, "session-one");
    assert.equal(text.value, "新会话草稿");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.doesNotMatch(h.elements.get("#next-step-status").textContent, /重新分析/);
    assert.equal(h.timers.size, 0);
});

for (const inFlight of [false, true]) {
    test(`switching ${inFlight ? "ignores a late poll response" : "cancels the scheduled poll"}`, async () => {
        const h = await harness();
        h.routes.set("POST /api/next-step", () => nextStepResponse());
        h.routes.set("POST /api/send", () => ({
            ok: true, delivery_status: "unknown", delivery_id: "delivery-one",
        }));
        const response = deferred();
        h.routes.set("GET /api/next-step/delivery", () => response.promise);
        await h.click("#next-step-analyze");
        await h.click("#send-button");
        assert.match(h.elements.get("#next-step-status").textContent, /送达状态未知/);
        const polling = inFlight ? advanceNextStepPoll(h) : null;
        await h.run('bindSession("codex", "session-two")');
        response.resolve({ ok: true, delivery_status: "queued", delivery_id: "delivery-one" });
        await polling;
        assert.equal(h.timers.size, 0);
        assert.equal(h.requests("/api/next-step/delivery").length, Number(inFlight));
        assert.equal(h.elements.get("#next-step-panel").hidden, true);
        assert.equal(h.elements.get("#next-step-status").textContent, "");
    });
}

test("unconfirmed delivery stops polling at its attempt limit without enabling retry", async () => {
    const h = await harness();
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    const receipt = { ok: true, delivery_status: "unknown", delivery_id: "delivery-one" };
    h.routes.set("POST /api/send", () => receipt);
    h.routes.set("GET /api/next-step/delivery", () => receipt);
    await h.click("#next-step-analyze");
    await h.click("#send-button");
    for (let i = 0; i < 30; i++) await advanceNextStepPoll(h);
    assert.equal(h.timers.size, 0);
    assert.match(h.elements.get("#next-step-status").textContent, /已停止查询/);
    assert.equal(h.elements.get("#send-button").disabled, true);
    assert.equal(h.elements.get("#next-step-analyze").disabled, false);
});

for (const mode of ["queue", "steer"]) {
    test(`explicit ${mode} send keeps success concise without model details`, async () => {
        const h = await harness();
        h.routes.set("POST /api/send", () => ({
            ok: true,
            mode,
            effective_model: "current-thread",
        }));
        h.run('setResult("确认后的提示词")');
        const buttons = h.elements.get("#send-mode-group").children;
        await buttons.find((button) => button.dataset.sendMode === mode)
            .dispatchEvent({ type: "click" });
        assert.equal(h.requests("/api/send").length, 0);
        await h.click("#send-button");
        assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
            session_id: "session-one", message: "确认后的提示词", source: "codex", mode,
        });
        assert.equal(h.elements.get("#status-badge").textContent, "已发送");
        assert.equal(h.run("state.effectiveModel"), "current-thread");
        assert.match(h.elements.get("#send-feedback").textContent, /^已发送到当前会话/);
        assert.doesNotMatch(h.elements.get("#send-feedback").textContent, /模型|未知|跟随会话|current-thread/);
        assert.match(h.elements.get("#model-label").textContent, /润色模型.*polish-model/);
        assert.equal(h.elements.get("#send-button").disabled, false);
    });
}

test("send feedback persists inline and clears with new output or binding", async () => {
    const h = await harness();
    const feedback = h.elements.get("#send-feedback");
    assert.equal(feedback.classList.contains("hidden"), true);
    h.routes.set("POST /api/send", () => ({
        ok: true, mode: "queue", queue_id: "queue-123", effective_model: "current-thread",
    }));
    h.run('setResult("待发送提示词")');
    await h.click("#send-button");
    assert.equal(feedback.textContent, "已加入目标会话队列，尚未确认开始执行 · 回执 queue-123");
    assert.equal(feedback.dataset.status, "success");
    assert.equal(feedback.classList.contains("hidden"), false);
    assert.equal(h.elements.get("#toast").classList.contains("visible"), false);
    assert.equal(h.elements.get("#send-effective-model").textContent, "");
    assert.equal(h.elements.get("#send-effective-model").classList.contains("hidden"), true);
    h.run('setResult("新的提示词")');
    assert.equal(feedback.textContent, "");
    assert.equal(feedback.classList.contains("hidden"), true);
    await h.click("#send-button");
    await h.run('bindSession("codex", "session-two")');
    assert.equal(feedback.textContent, "");
    assert.equal(feedback.classList.contains("hidden"), true);
});

test("Codex resume warning keeps the queued receipt without claiming delivery", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => ({
        ok: true, accepted: true, mode: "queue", delivery: "queued", queue_id: "queue-123",
        resumed: false, resume_warning: "Warning: message was queued, but could not resume thread",
    }));
    h.run('setResult("待发送提示词")');
    await h.click("#send-button");
    assert.equal(h.elements.get("#status-badge").textContent, "已排队，待唤醒");
    const feedback = h.elements.get("#send-feedback");
    assert.equal(feedback.dataset.status, "warning");
    assert.match(feedback.textContent, /已排队.*未能唤醒.*勿重复发送.*queue-123/);
    assert.doesNotMatch(feedback.textContent, /已发送到当前会话/);
    assert.equal(h.requests("/api/send").length, 1);
});

test("queue receipt does not claim that a resumed session has started", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => ({
        ok: true, accepted: true, mode: "queue", delivery: "queued", queue_id: "queue-123",
        resumed: true,
    }));
    h.run('setResult("待发送提示词")');
    await h.click("#send-button");
    assert.equal(h.elements.get("#status-badge").textContent, "已排队");
    assert.match(h.elements.get("#send-feedback").textContent, /尚未确认开始执行/);
});

test("explicitly rejected bridge response never shows send success", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => ({
        ok: true, accepted: false, delivery: "rejected", stop_reason: "No queue receipt",
    }));
    h.run('setResult("待发送提示词")');
    await h.click("#send-button");
    assert.equal(h.elements.get("#send-feedback").dataset.status, "error");
    assert.equal(h.elements.get("#send-feedback").textContent, "No queue receipt");
});

test("send shows verified session model on the target and hides policy-only model text", async () => {
    const h = await harness();
    h.run('state.sessionModel = ""; state.sessionModelSource = ""; renderTargetModel()');
    h.routes.set("POST /api/send", () => ({
        ok: true,
        mode: "queue",
        effective_model: "current-thread",
        model_id: "actual-session-model",
        model_source: "turn_context",
    }));
    h.run('setResult("待发送提示词")');
    await h.click("#send-button");
    assert.match(h.elements.get("#target-model-label").textContent,
        /actual-session-model.*最近记录/);
    assert.equal(h.elements.get("#send-effective-model").textContent, "");
    assert.equal(h.elements.get("#send-effective-model").classList.contains("hidden"), true);
});

test("retry replaces inline success with progress and failure without stale model details", async () => {
    const h = await harness();
    h.run('setResult("待发送提示词")');
    h.routes.set("POST /api/send", () => ({ok: true, effective_model: "actual-model"}));
    await h.click("#send-button");
    const response = deferred();
    h.routes.set("POST /api/send", () => response.promise);
    const send = h.click("#send-button");
    const feedback = h.elements.get("#send-feedback");
    assert.equal(feedback.dataset.status, "pending");
    assert.match(feedback.textContent, /正在发送/);
    assert.equal(h.elements.get("#send-effective-model").classList.contains("hidden"), true);
    response.resolve({ok: false, error: "桥接发送失败"});
    await send;
    assert.equal(feedback.dataset.status, "error");
    assert.equal(feedback.textContent, "桥接发送失败");
    assert.equal(h.elements.get("#toast").classList.contains("visible"), false);
    assert.equal(h.elements.get("#send-button").disabled, false);
});

test("send rejects absent binding, absent output and undeclared capabilities", async () => {
    const h = await harness();
    await h.run("sendToCurrentSession()");
    h.run('setResult("待发送提示词"); state.sessionId = ""');
    await h.run("sendToCurrentSession()");
    h.run('state.sessionId = "session-one"; state.health.codex.capabilities.send = false');
    await h.run("sendToCurrentSession()");
    h.run('state.health.codex.capabilities.send = true; state.sendMode = "unsupported"');
    await h.run("sendToCurrentSession()");
    assert.equal(h.requests("/api/send").length, 0);
    assert.match(h.elements.get("#send-feedback").textContent, /不支持所选发送方式/);
});

test("failed send preserves the result and restores controls without retrying", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => { throw new Error("fixture offline"); });
    h.run('setResult("保留的提示词")');
    await h.click("#send-button");
    await h.flush();
    assert.equal(h.requests("/api/send").length, 1);
    assert.equal(h.run("state.result"), "保留的提示词");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.match(h.elements.get("#send-feedback").textContent, /fixture offline/);
});

for (const [action, expected] of [["restore-button", "左侧原文"], ["polish-button", "润色后的提示词"]]) {
    test(`${action} restores ordinary OUTPUT and ignores an in-flight reanalysis`, async () => {
        const h = await harness();
        h.elements.get("#draft").value = "左侧原文";
        h.routes.set("POST /api/next-step", () => nextStepResponse());
        h.routes.set("POST /api/polish", () => ({ ok: true, polished: "润色后的提示词" }));
        h.routes.set("POST /api/send", () => ({ ok: true }));
        await h.click("#next-step-analyze");
        const response = deferred();
        h.routes.set("POST /api/next-step", () => response.promise);
        const reanalysis = h.click("#next-step-analyze");
        await h.click("#send-button");
        assert.equal(h.requests("/api/send").length, 0);
        await h.click(`#${action}`);
        response.resolve(nextStepResponse({ request_text: "迟到的续步草稿" }));
        await reanalysis;
        assert.equal(h.elements.get("#next-step-panel").hidden, true);
        assert.equal(h.elements.get("#send-mode-row").hidden, false);
        assert.equal(h.elements.get("#result").value, expected);
        assert.equal(h.elements.get("#result").readOnly, false);
        await h.click("#send-button");
        assert.deepEqual(JSON.parse(h.requests("/api/send")[0].body), {
            source: "codex", session_id: "session-one", mode: "queue", message: expected,
        });
    });
}

test("polish and next-step analysis failures release busy controls and retain previous output", async () => {
    const h = await harness();
    h.run('setResult("原有结果")');
    h.elements.get("#draft").value = "草稿";
    h.routes.set("POST /api/polish", () => ({ ok: false, error: "润色请求失败" }));
    h.routes.set("POST /api/next-step", () => { throw new Error("分析请求失败"); });
    await h.click("#polish-button");
    assert.match(h.elements.get("#toast").textContent, /润色请求失败/);
    await h.click("#next-step-analyze");
    assert.match(h.elements.get("#next-step-status").textContent, /分析请求失败/);
    assert.equal(h.run("state.busy"), false);
    assert.equal(h.run("state.result"), "原有结果");
    assert.equal(h.elements.get("#next-step-analyze").disabled, false);
    assert.equal(h.elements.get("#polish-button").disabled, false);
    assert.equal(h.requests("/api/send").length, 0);
});

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((onResolve, onReject) => {
        resolve = onResolve;
        reject = onReject;
    });
    return { promise, resolve, reject };
}

for (const [source, sessionId] of [["codex", "session-two"], ["dsh", "session-one"]]) {
    test(`binding ${source}/${sessionId} clears output before context returns`, async () => {
        const h = await harness();
        const context = deferred();
        h.routes.set("GET /api/context", () => context.promise);
        h.elements.get("#draft").value = "旧会话草稿";
        h.routes.set("POST /api/next-step", () => nextStepResponse());
        await h.click("#next-step-analyze");
        h.run('state.effectiveModel = "old-model"');
        h.run(`bindSession(${JSON.stringify(source)}, ${JSON.stringify(sessionId)})`);
        assert.equal(h.run("state.result"), "");
        assert.equal(h.elements.get("#result").value, "");
        assert.equal(h.elements.get("#draft").value, "旧会话草稿");
        assert.equal(h.run("state.context"), "");
        assert.equal(h.run("state.effectiveModel"), "");
        assert.equal(h.elements.get("#next-step-panel").hidden, true);
        assert.equal(h.elements.get("#result").value, "");
        assert.equal(h.elements.get("#next-step-analyze").hidden, source !== "codex");
        for (const selector of ["#send-button", "#copy-button", "#restore-button"]) {
            assert.equal(h.elements.get(selector).disabled, true);
        }
        context.reject(new Error("fixture context unavailable"));
        await h.flush();
        assert.equal(h.run("state.result"), "");
        assert.equal(h.elements.get("#send-button").disabled, true);
    });
}

for (const outcome of ["success", "failure"]) {
    test(`late polish ${outcome} is discarded after binding changes`, async () => {
        const h = await harness();
        const response = deferred();
        h.elements.get("#draft").value = "旧任务草稿";
        h.routes.set("POST /api/polish", () => response.promise);
        const request = h.click("#polish-button");
        assert.equal(h.run("state.busy"), true);
        await h.run('bindSession("codex", "session-two")');
        assert.equal(h.run("state.busy"), false);
        assert.equal(h.elements.get("#loading-overlay").classList.contains("hidden"), true);
        const status = h.elements.get("#status-badge").textContent;
        const toast = h.elements.get("#toast").textContent;
        if (outcome === "failure") response.reject(new Error("旧请求失败"));
        else response.resolve({ ok: true, polished: "迟到润色" });
        await request;
        assert.equal(h.run("state.result"), "");
        assert.equal(h.elements.get("#status-badge").textContent, status);
        assert.equal(h.elements.get("#toast").textContent, toast);
        assert.equal(h.elements.get("#send-button").disabled, true);
        assert.equal(h.requests("/api/send").length, 0);
    });

    test(`late next-step ${outcome} is discarded after binding changes`, async () => {
        const h = await harness();
        const response = deferred();
        h.routes.set("POST /api/next-step", () => response.promise);
        const request = h.click("#next-step-analyze");
        await h.run('bindSession("codex", "session-two")');
        if (outcome === "failure") response.reject(new Error("旧请求失败"));
        else response.resolve(nextStepResponse());
        await request;
        assert.equal(h.elements.get("#next-step-panel").hidden, true);
        assert.equal(h.elements.get("#result").value, "");
        assert.equal(h.elements.get("#next-step-analyze").disabled, false);
    });
}

test("late polish cannot overwrite a newer request after switching away and back", async () => {
    const h = await harness();
    const oldResponse = deferred();
    const newResponse = deferred();
    h.elements.get("#draft").value = "旧草稿";
    h.routes.set("POST /api/polish", () => oldResponse.promise);
    const oldRequest = h.click("#polish-button");
    await h.run('bindSession("codex", "session-two")');
    await h.run('bindSession("codex", "session-one")');
    h.elements.get("#draft").value = "新草稿";
    h.routes.set("POST /api/polish", () => newResponse.promise);
    const newRequest = h.click("#polish-button");
    assert.equal(h.requests("/api/polish").length, 2);
    oldResponse.resolve({ ok: true, polished: "旧结果" });
    await oldRequest;
    assert.equal(h.run("state.result"), "");
    assert.equal(h.elements.get("#polish-button").disabled, true);
    newResponse.resolve({ ok: true, polished: "新结果" });
    await newRequest;
    assert.equal(h.run("state.result"), "新结果");
    assert.equal(h.elements.get("#polish-button").disabled, false);
});

test("late next-step analysis cannot overwrite a newer request after switching away and back", async () => {
    const h = await harness();
    const oldResponse = deferred();
    const newResponse = deferred();
    h.routes.set("POST /api/next-step", () => oldResponse.promise);
    const oldRequest = h.click("#next-step-analyze");
    await h.run('bindSession("codex", "session-two")');
    await h.run('bindSession("codex", "session-one")');
    h.routes.set("POST /api/next-step", () => newResponse.promise);
    const newRequest = h.click("#next-step-analyze");
    assert.equal(h.requests("/api/next-step").length, 2);
    oldResponse.resolve(nextStepResponse());
    await oldRequest;
    assert.equal(h.elements.get("#result").value, "");
    assert.equal(h.elements.get("#next-step-analyze").disabled, true);
    newResponse.resolve(nextStepResponse({ request_text: "新结果" }));
    await newRequest;
    assert.equal(h.elements.get("#result").value, "新结果");
    assert.equal(h.elements.get("#next-step-analyze").disabled, false);
});

test("context refresh on the same binding preserves editable output", async () => {
    const h = await harness();
    h.run('setResult("当前结果")');
    await h.run('loadContext("session-one", "codex")');
    assert.equal(h.run("state.result"), "当前结果");
});

test("pending send stays locked through mode changes, control refreshes and direct calls", async () => {
    const h = await harness();
    const response = deferred();
    h.routes.set("POST /api/send", () => response.promise);
    h.run('setResult("确认结果")');
    const send = h.click("#send-button");
    assert.equal(h.run("state.sending"), true);
    assert.equal(h.elements.get("#send-button").disabled, true);
    const modeButtons = h.elements.get("#send-mode-group").children.slice(-2);
    assert.equal(modeButtons.every((button) => button.disabled), true);
    await modeButtons.find((button) => button.dataset.sendMode === "steer")
        .dispatchEvent({type: "click"});
    assert.equal(h.run("state.sendMode"), "queue");
    h.run('setResult("编辑后的结果"); updateSourceUi()');
    assert.equal(h.elements.get("#send-button").disabled, true);
    await h.run("sendToCurrentSession()");
    assert.equal(h.requests("/api/send").length, 1);
    assert.equal(JSON.parse(h.requests("/api/send")[0].body).message, "确认结果");
    response.resolve({ok: true, mode: "queue"});
    await send;
    assert.equal(h.run("state.sending"), false);
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.elements.get("#send-mode-group").children.slice(-2)
        .every((button) => !button.disabled), true);
});

test("failed send releases the lock for an explicit retry", async () => {
    const h = await harness();
    h.routes.set("POST /api/send", () => { throw new Error("fixture offline"); });
    h.run('setResult("确认结果")');
    await h.click("#send-button");
    assert.equal(h.run("state.sending"), false);
    h.routes.set("POST /api/send", () => ({ok: true}));
    await h.click("#send-button");
    assert.equal(h.requests("/api/send").length, 2);
    assert.equal(h.elements.get("#status-badge").textContent, "已发送");
});

test("binding change keeps a pending send locked and ignores its late failure", async () => {
    const h = await harness();
    const response = deferred();
    h.routes.set("POST /api/send", () => response.promise);
    h.run('setResult("旧结果")');
    const send = h.click("#send-button");
    h.run('bindSession("codex", "session-two")');
    await h.flush();
    h.run('setResult("新结果")');
    await h.run("sendToCurrentSession()");
    assert.equal(h.requests("/api/send").length, 1);
    const status = h.elements.get("#status-badge").textContent;
    response.reject(new Error("旧发送失败"));
    await send;
    assert.equal(h.elements.get("#status-badge").textContent, status);
    assert.doesNotMatch(h.elements.get("#send-feedback").textContent, /旧发送失败/);
    assert.equal(h.run("state.sending"), false);
    assert.equal(h.elements.get("#send-button").disabled, false);
});

for (const readOnly of [true, undefined, false]) {
    test(`send requires writable config and capability (read_only=${readOnly})`, async () => {
        const h = await harness();
        h.routes.set("POST /api/send", () => ({ok: true}));
        h.run(`
            state.bridges.codex.read_only = ${readOnly};
            state.health.codex.read_only = false;
            setResult("待发送结果");
            renderSendModes();
        `);
        assert.equal(h.elements.get("#send-button").disabled, readOnly !== false);
        await h.run("sendToCurrentSession()");
        assert.equal(h.requests("/api/send").length, readOnly === false ? 1 : 0);
        h.run('state.health.codex.capabilities.send = false; updateSourceUi()');
        assert.equal(h.elements.get("#send-button").disabled, true);
        await h.run("sendToCurrentSession()");
        assert.equal(h.requests("/api/send").length, readOnly === false ? 1 : 0);
    });
}


test("project suggestion survives manual input but is discarded after switching sessions", async () => {
    const first = deferred();
    const second = deferred();
    const h = await harness({ projectSuggestion: (_url, options) => (
        JSON.parse(options.body).session_id === "session-one" ? first.promise : second.promise
    ) });
    const input = async (selector, value) => {
        const el = h.elements.get(selector);
        el.value = value;
        await el.dispatchEvent({ type: "input" });
    };
    await input("#project-root", "/fixture/manual");
    first.resolve({ suggested_root: "/fixture/first" });
    await h.flush();
    assert.equal(h.run("state.projectSuggestion"), "/fixture/first");
    assert.equal(h.elements.get("#project-use-suggestion").disabled, false);
    await input("#project-references", "acceptance.md");
    await input("#project-rules", "rules.md");
    h.run('bindSession("codex", "session-two")');
    await h.flush();
    assert.equal(h.run("state.projectSuggestion"), "");
    assert.equal(h.elements.get("#project-rules").value, "");
    assert.equal(h.elements.get("#project-references").value, "acceptance.md");
    h.run('bindSession("codex", "session-one")');
    await h.flush();
    second.resolve({ suggested_root: "/fixture/stale" });
    await h.flush();
    assert.equal(h.run("state.projectSuggestion"), "/fixture/first");
    assert.equal(h.elements.get("#project-root").value, "/fixture/manual");
});

function projectNextStepResponse() {
    return nextStepResponse({
        project_fingerprint: "project-revision-one",
        project_space: {
            target: { source: "codex", session_id: "session-one", cwd: "/fixture/project" },
            project: { root: "/fixture/project" }, sources: [], uses: [], issues: [],
        },
    });
}

test("next-step carries project selection, previews evidence and sends the edited draft", async () => {
    const h = await harness({
        projectSuggestion: () => ({ suggested_root: "/fixture/project" }),
    });
    h.routes.set("POST /api/next-step", () => projectNextStepResponse());
    h.routes.set("POST /api/send", () => ({ ok: true, delivery_status: "started" }));
    h.elements.get("#project-references").value = "acceptance.md";
    await h.click("#next-step-analyze");
    const selection = { root: "", target_files: [], references: ["acceptance.md"], rules: [] };
    assert.deepEqual(JSON.parse(h.requests("/api/next-step")[0].body).project_space, selection);
    assert.equal(h.elements.get("#project-evidence").classList.contains("hidden"), false);
    assert.match(h.elements.get("#project-evidence-body").innerHTML, /\/fixture\/project/);
    h.elements.get("#result").value = "  Edited project request\n\n  ";
    await h.elements.get("#result").dispatchEvent({ type: "input" });
    assert.match(h.elements.get("#project-evidence-count").textContent, /原始生成记录/);
    await h.click("#send-button");
    const sent = JSON.parse(h.requests("/api/send")[0].body);
    assert.equal(sent.analysis_id, "analysis-one");
    assert.equal(sent.message, "  Edited project request\n\n  ");
    assert.equal(sent.project_fingerprint, "project-revision-one");
    assert.deepEqual(sent.project_space, selection);
});

test("editing project inputs invalidates pending analysis and its preview", async () => {
    const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
    h.routes.set("POST /api/next-step", () => projectNextStepResponse());
    await h.click("#next-step-analyze");
    const pending = deferred();
    h.routes.set("POST /api/next-step", () => pending.promise);
    const analysis = h.click("#next-step-analyze");
    h.elements.get("#project-rules").value = "new-rule.md";
    await h.elements.get("#project-rules").dispatchEvent({ type: "input" });
    pending.resolve(projectNextStepResponse());
    await analysis;
    assert.equal(h.run("nextStepAnalysis"), null);
    assert.equal(h.run("state.projectFingerprint"), "");
    assert.equal(h.run("state.result"), "");
    assert.equal(h.elements.get("#project-evidence").classList.contains("hidden"), true);
    assert.equal(h.elements.get("#next-step-panel").hidden, true);
    assert.equal(h.elements.get("#send-button").disabled, true);
});

test("context refresh invalidates project analysis after a worktree change", async () => {
    const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
    h.routes.set("POST /api/next-step", () => projectNextStepResponse());
    await h.click("#next-step-analyze");
    h.routes.set("GET /api/context", () => ({
        ...contextResponse(), cwd: "/fixture/another-worktree",
    }));
    await h.click("#refresh-context");
    await h.flush();
    assert.equal(h.run("nextStepAnalysis"), null);
    assert.equal(h.run("state.projectFingerprint"), "");
    assert.equal(h.run("state.result"), "");
    assert.equal(h.elements.get("#project-evidence").classList.contains("hidden"), true);
    assert.equal(h.elements.get("#send-button").disabled, true);
});

test("context overview keeps one source summary and exposes details on demand", async () => {
    const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
    const request = JSON.parse(h.requests("/api/context-overview")[0].body);
    assert.equal(request.source, "codex");
    assert.equal(request.session_id, "session-one");
    assert.equal(request.refresh_skills, false);
    assert.equal(request.draft, "");
    assert.ok(request.project_space && typeof request.project_space === "object");
    const summary = h.elements.get("#context-meta").textContent;
    assert.match(summary, /项目 project/);
    assert.match(summary, /文件 5/);
    assert.match(summary, /规则 2/);
    assert.match(summary, /记忆 1\+1/);
    assert.match(summary, /技能 2\+2/);
    assert.match(summary, /未知 1/);
    assert.match(summary, /会话能力已读取/);
    assert.match(h.elements.get("#context-overview-project").innerHTML, /AGENTS\.md/);
    assert.match(h.elements.get("#context-overview-project").innerHTML, /docs\/context\.md/);
    assert.match(h.elements.get("#context-overview-project").innerHTML, /目标文件/);
    assert.match(h.elements.get("#context-overview-project").innerHTML, /src\/settings\.py/);
    assert.match(h.elements.get("#context-overview-dialogue").innerHTML, /把这段说明改得更清楚/);
    assert.match(h.elements.get("#context-overview-dialogue").innerHTML, /这里需要先保留验收条件/);
    assert.doesNotMatch(h.elements.get("#context-overview-dialogue").innerHTML, /test output/);
    assert.match(h.elements.get("#context-overview-skills").innerHTML, /好好说话/);
    assert.match(h.elements.get("#context-overview-skills").innerHTML, /平台技能 2/);
    assert.doesNotMatch(h.elements.get("#context-overview-skills").innerHTML, /brainstorming/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /汇报要好好说话/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /全局回退记忆/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /12 项/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /verification_result: passed/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /Tool result: test output/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /Tool result: final check/);
    assert.doesNotMatch(h.elements.get("#context-overview-validation").innerHTML, /old_evidence/);
    assert.doesNotMatch(h.elements.get("#context-overview-validation").innerHTML, new RegExp("x{200}"));
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /gpt-5\.1-codex/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /未传入/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /会话能力已读取/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /Sidecar 发送策略：可写/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /完整上下文/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /3 项/);
    assert.match(h.elements.get("#context-overview-status").textContent, /已更新/);
    assert.match(h.elements.get("#context-preview").textContent, /已读取任务上下文/);

    const details = h.elements.get("#context-overview-details");
    details.open = true;
    await details.dispatchEvent({ type: "toggle" });
    assert.equal(details.open, true);
});

test("recent_dialogue drives recent messages when packet messages are evidence-only", async () => {
    const longAssistant = "最近助手内容" + "甲".repeat(150);
    const h = await harness({
        context: () => ({
            ...contextResponse(),
            messages: [
                { role: "evidence", text: "Tool result: only evidence here" },
                { role: "evidence", text: "verification_result: passed" },
            ],
            recent_dialogue: [
                { role: "user", text: "旧对话 1" },
                { role: "assistant", text: "旧对话 2" },
                { role: "user", text: "最近用户 3" },
                { role: "assistant", text: "最近助手 4" },
                { role: "user", text: "最近用户 5" },
                { role: "assistant", text: longAssistant },
            ],
            message_count: 8,
            char_count: 640,
        }),
    });
    const dialogue = h.elements.get("#context-overview-dialogue").innerHTML;
    assert.match(dialogue, /最近用户 3/);
    assert.match(dialogue, /最近助手 4/);
    assert.match(dialogue, /最近用户 5/);
    assert.match(dialogue, /最近助手内容/);
    assert.match(dialogue, /…/);
    assert.match(dialogue, /近期 4 条消息 · 174 字符/);
    assert.doesNotMatch(dialogue, /近期 8 条消息/);
    assert.doesNotMatch(dialogue, /640 字符/);
    assert.match(
        h.elements.get("#context-overview-validation").innerHTML,
        /近期对话：4 条，174 字符/,
    );
    assert.doesNotMatch(dialogue, /旧对话 1/);
    assert.doesNotMatch(dialogue, /旧对话 2/);
    assert.doesNotMatch(dialogue, /Tool result: only evidence here/);
    assert.doesNotMatch(dialogue, /verification_result: passed/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /Tool result: only evidence here/);
    assert.match(h.elements.get("#context-overview-validation").innerHTML, /verification_result: passed/);
});

test("empty recent_dialogue falls back to user and assistant packet messages", async () => {
    const h = await harness({
        context: () => ({
            ...contextResponse(),
            messages: [
                { role: "user", text: "回退用户消息" },
                { role: "evidence", text: "回退中的证据不应混入" },
                { role: "assistant", text: "回退助手消息" },
            ],
            recent_dialogue: [],
            message_count: 99,
            char_count: 9999,
        }),
    });
    const dialogue = h.elements.get("#context-overview-dialogue").innerHTML;
    assert.match(dialogue, /回退用户消息/);
    assert.match(dialogue, /回退助手消息/);
    assert.doesNotMatch(dialogue, /回退中的证据不应混入/);
    assert.match(dialogue, /近期 2 条消息/);
    assert.doesNotMatch(dialogue, /近期 99 条消息/);
    assert.match(
        h.elements.get("#context-overview-validation").innerHTML,
        /近期对话：2 条/,
    );
    assert.doesNotMatch(
        h.elements.get("#context-overview-validation").innerHTML,
        /近期对话：99 条/,
    );
});

test("context overview cache evicts the least recently used entry at capacity", async () => {
    const h = await harness();
    const result = h.run(`(() => {
        contextOverviewCache.clear();
        for (let index = 0; index < CONTEXT_OVERVIEW_CACHE_MAX_ENTRIES; index += 1) {
            contextOverviewCacheStore("key-" + index, { data: index, cached_at: index });
        }
        contextOverviewCacheGet("key-0");
        contextOverviewCacheStore("key-24", { data: 24, cached_at: 24 });
        return {
            size: contextOverviewCache.size,
            first: contextOverviewCache.keys().next().value,
            hasK0: contextOverviewCache.has("key-0"),
            hasK1: contextOverviewCache.has("key-1"),
        };
    })()`);
    assert.equal(result.size, 24);
    assert.equal(result.first, "key-2");
    assert.equal(result.hasK0, true);
    assert.equal(result.hasK1, false);
});

test("context overview cache treats entries at the TTL boundary as expired", async () => {
    const h = await harness();
    const result = h.run(`(() => {
        contextOverviewCache.clear();
        let now = 1_000_000;
        Date.now = () => now;
        contextOverviewCacheStore("ttl-key", { data: { ok: true }, cached_at: 1 });
        now += CONTEXT_OVERVIEW_CACHE_TTL_MS - 1;
        const beforeExpiry = contextOverviewCacheGet("ttl-key") !== null;
        now += 1;
        const atExpiry = contextOverviewCacheGet("ttl-key");
        return {
            beforeExpiry,
            expired: atExpiry === null,
            size: contextOverviewCache.size,
        };
    })()`);
    assert.equal(result.beforeExpiry, true);
    assert.equal(result.expired, true);
    assert.equal(result.size, 0);
});

test("context overview tabs expose runtime, memory and fixed rules accessibly", async () => {
    assert.match(html, /role="tablist" aria-label="上下文详情分类"/);
    assert.match(html, /id="context-tab-evidence"[^>]*role="tab"/);
    assert.match(html, /id="context-panel-evidence"[^>]*role="tabpanel"/);
    const h = await harness();
    await h.click("#context-tab-runtime");
    assert.equal(h.elements.get("#context-panel-evidence").hidden, true);
    assert.equal(h.elements.get("#context-panel-runtime").hidden, false);
    assert.equal(h.elements.get("#context-tab-runtime").getAttribute("aria-selected"), "true");
    assert.equal(h.elements.get("#context-tab-evidence").tabIndex, -1);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /gpt-5\.1-codex/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /queue、steer/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /目标 Agent 系统提示/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /未传入/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /项目 2 · 平台 2 · 未知 1/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /会话能力已读取/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /Sidecar 发送策略：可写/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /支持 queue\/steer/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /完整上下文/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /3 个 MCP 服务/);
    assert.doesNotMatch(
        h.elements.get("#context-overview-runtime").innerHTML,
        /目标 Agent 系统提示[\s\S]*可写/,
    );
    assert.match(h.elements.get("#context-overview-basis").innerHTML, /工作目录/);

    await h.elements.get("#context-tab-runtime").dispatchEvent({
        type: "keydown", key: "ArrowRight", preventDefault() {},
    });
    assert.equal(h.elements.get("#context-panel-rules").hidden, false);
    assert.equal(h.elements.get("#context-tab-rules").focused, true);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /快速/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /精简/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /已应用 · 原文不展示/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /项目规则来源/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /AGENTS\.md/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /目标 Agent 系统提示/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /只读摘要 · 不展示原文/);
    assert.doesNotMatch(h.elements.get("#context-overview-rules").innerHTML, /规则原文不应出现在固定规则摘要中/);

    h.elements.get("#context-overview-details").open = true;
    await h.click("#open-context-prompt-config");
    await h.flush();
    assert.equal(h.elements.get("#context-overview-details").open, false);
    assert.equal(h.elements.get("#prompt-settings-modal").classList.contains("hidden"), false);
});

test("context summary uses describedby and restores focus after close and Escape", async () => {
    assert.match(html, /id="context-overview-summary"[^>]*aria-describedby="context-meta"/);
    assert.doesNotMatch(html, /id="context-overview-summary"[^>]*aria-label=/);
    const h = await harness();
    const details = h.elements.get("#context-overview-details");
    const summary = h.elements.get("#context-overview-summary");
    details.open = true;
    await details.dispatchEvent({ type: "toggle" });
    await h.click("#close-context-overview");
    assert.equal(details.open, false);
    assert.equal(summary.focused, true);

    details.open = true;
    summary.focused = false;
    await details.dispatchEvent({ type: "toggle" });
    await h.documentEvents.dispatchEvent({ type: "keydown", key: "Escape" });
    assert.equal(details.open, false);
    assert.equal(summary.focused, true);
});

test("stale skill status uses one failure message with cache time and backend detail", async () => {
    const h = await harness();
    h.routes.set("POST /api/context-overview", () => {
        const response = contextOverviewResponse();
        response.skills.status = "stale";
        response.skills.message = "技能索引刷新失败";
        return response;
    });
    await h.run("loadContextOverview({refreshSkills: true})");
    assert.match(h.elements.get("#context-meta").textContent, /技能更新失败 · 缓存/);
    assert.match(h.elements.get("#context-overview-status").textContent, /技能更新失败 · 缓存/);
    assert.match(h.elements.get("#context-overview-status").textContent, /技能索引刷新失败/);
    assert.match(h.elements.get("#context-overview-skills").innerHTML, /技能更新失败 · 缓存/);
    assert.match(h.elements.get("#context-overview-skills").innerHTML, /技能索引刷新失败/);
    assert.doesNotMatch(h.elements.get("#context-overview-status").textContent, /已更新 · 技能缓存/);
});

test("fixed rules show project sources and target prompt status without raw text", async () => {
    const h = await harness();
    h.routes.set("POST /api/context-overview", () => {
        const response = contextOverviewResponse();
        response.runtime.target_system_prompt = {
            status: "unknown",
            message: "会话上下文未提供目标 Agent 的系统指令",
        };
        return response;
    });
    await h.run("loadContextOverview()");
    const rules = h.elements.get("#context-overview-rules").innerHTML;
    assert.match(rules, /项目规则来源/);
    assert.match(rules, /AGENTS\.md/);
    assert.match(rules, /状态：按平台配置发现 2/);
    assert.match(rules, /目标 Agent 系统提示/);
    assert.match(rules, /未验证/);
    assert.match(rules, /只读摘要 · 不展示原文/);
    assert.doesNotMatch(rules, /规则原文不应出现在固定规则摘要中/);
});

test("draft edits debounce a context overview request with the current draft", async () => {
    const h = await harness();
    const initialRequests = h.requests("/api/context-overview").length;
    h.elements.get("#draft").value = "汇报时用好好说话，先给结论";
    await h.elements.get("#draft").dispatchEvent({ type: "input" });
    assert.equal(h.requests("/api/context-overview").length, initialRequests);
    const timer = [...h.timers.entries()].find(([, value]) => value.delay === 250);
    assert.ok(timer, "draft input should schedule the context refresh");
    h.timers.delete(timer[0]);
    timer[1].callback();
    await h.flush();
    const request = JSON.parse(h.requests("/api/context-overview").at(-1).body);
    assert.equal(request.session_id, "session-one");
    assert.equal(request.draft, "汇报时用好好说话，先给结论");
    assert.equal(h.elements.get("#draft").value, "汇报时用好好说话，先给结论");
});

test("draft-scoped cache never reuses a successful draft after another draft fails", async () => {
    const h = await harness();
    let draftA = null;
    h.routes.set("POST /api/context-overview", (url, options) => {
        const body = JSON.parse(options.body);
        if (body.draft === "草稿 A") {
            draftA = contextOverviewResponse();
            draftA.memory.items[0].name = "草稿 A 的项目记忆";
            return draftA;
        }
        throw new Error("草稿 B 读取失败");
    });
    const runDebounce = async (draft) => {
        h.elements.get("#draft").value = draft;
        await h.elements.get("#draft").dispatchEvent({ type: "input" });
        const timer = [...h.timers.entries()].find(([, value]) => value.delay === 250);
        assert.ok(timer);
        h.timers.delete(timer[0]);
        timer[1].callback();
        await h.flush();
    };

    await runDebounce("  草稿 A\r\n");
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /草稿 A 的项目记忆/);
    h.elements.get("#draft").value = "草稿 B";
    await h.elements.get("#draft").dispatchEvent({ type: "input" });
    assert.doesNotMatch(h.elements.get("#context-overview-memory").innerHTML, /草稿 A 的项目记忆/);
    const timer = [...h.timers.entries()].find(([, value]) => value.delay === 250);
    assert.ok(timer);
    h.timers.delete(timer[0]);
    timer[1].callback();
    await h.flush();
    assert.doesNotMatch(h.elements.get("#context-overview-memory").innerHTML, /草稿 A 的项目记忆/);
    assert.match(h.elements.get("#context-overview-status").textContent, /草稿 B 读取失败/);
});

test("binding switch renders target cache before context and keeps it on context failure", async () => {
    const h = await harness();
    await h.run('bindSession("codex", "session-two")');
    const delayed = deferred();
    h.routes.set("GET /api/context", (url) => (
        url.searchParams.get("session_id") === "session-one"
            ? delayed.promise
            : contextResponse("session-two", "codex")
    ));
    const binding = h.run('bindSession("codex", "session-one")');
    assert.match(h.elements.get("#context-meta").textContent, /project/);
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);
    delayed.reject(new Error("fixture context failure"));
    await binding;
    assert.match(h.elements.get("#context-meta").textContent, /project/);
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);
    assert.match(h.elements.get("#context-meta").textContent, /会话上下文读取失败/);
    assert.match(h.elements.get("#context-overview-status").textContent, /fixture context failure/);
    assert.equal(h.run("state.sessionId"), "session-one");
});

test("available=false keeps cached target overview with cache time and context error", async () => {
    const h = await harness();
    await h.run('bindSession("codex", "session-two")');
    h.routes.set("GET /api/context", (url) => (
        url.searchParams.get("session_id") === "session-one"
            ? {
                available: false, source: "codex", session_id: "session-one",
                error: "fixture soft unavailable",
            }
            : contextResponse("session-two", "codex")
    ));
    await h.run('bindSession("codex", "session-one")');
    assert.equal(h.run("state.sessionId"), "session-one");
    assert.match(h.elements.get("#context-meta").textContent, /project/);
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);
    assert.match(h.elements.get("#context-meta").textContent, /会话上下文读取失败/);
    assert.match(h.elements.get("#context-overview-status").textContent, /fixture soft unavailable/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /汇报要好好说话/);
});

test("requires_binding keeps cached target overview with cache time and context error", async () => {
    const h = await harness();
    await h.run('bindSession("codex", "session-two")');
    h.routes.set("GET /api/context", (url) => (
        url.searchParams.get("session_id") === "session-one"
            ? {
                available: true, requires_binding: true,
                source: "codex", session_id: "session-one",
                error: "fixture requires explicit binding",
            }
            : contextResponse("session-two", "codex")
    ));
    await h.run('bindSession("codex", "session-one")');
    assert.equal(h.run("state.sessionId"), "session-one");
    assert.match(h.elements.get("#context-meta").textContent, /project/);
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);
    assert.match(h.elements.get("#context-meta").textContent, /会话上下文读取失败/);
    assert.match(h.elements.get("#context-overview-status").textContent, /fixture requires explicit binding/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /汇报要好好说话/);
    assert.equal(h.elements.get("#session-modal").classList.contains("hidden"), false);
});

test("project changes render the target project cache before the debounced refresh", async () => {
    const h = await harness();
    h.run("state.projectEnabled = true");
    h.routes.set("POST /api/context-overview", (url, options) => {
        const body = JSON.parse(options.body);
        const response = contextOverviewResponse();
        const root = body.project_space?.root || "unbound";
        response.project_space.project.root = root;
        response.project_space.project.name = root.split("/").at(-1) || "unbound";
        return response;
    });
    const switchRoot = async (root) => {
        const input = h.elements.get("#project-root");
        input.value = root;
        await input.dispatchEvent({ type: "input" });
        const timers = [...h.timers.entries()].filter(([, value]) => value.delay === 250);
        assert.ok(timers.length);
        timers.forEach(([id, timer]) => {
            h.timers.delete(id);
            timer.callback();
        });
        await h.flush();
    };

    await switchRoot("/fixture/project-b");
    assert.match(h.elements.get("#context-meta").textContent, /project-b/);
    await switchRoot("/fixture/project-a");
    assert.match(h.elements.get("#context-meta").textContent, /project-a/);
    const input = h.elements.get("#project-root");
    input.value = "/fixture/project-b";
    await input.dispatchEvent({ type: "input" });
    assert.match(h.elements.get("#context-meta").textContent, /project-b/);
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);
});

test("late context results from an older draft are discarded", async () => {
    const h = await harness();
    const pending = [];
    h.routes.set("POST /api/context-overview", (url, options) => {
        const response = deferred();
        pending.push({ body: JSON.parse(options.body), response });
        return response.promise;
    });

    const runDebounce = async (draft) => {
        h.elements.get("#draft").value = draft;
        await h.elements.get("#draft").dispatchEvent({ type: "input" });
        const timer = [...h.timers.entries()].find(([, value]) => value.delay === 250);
        assert.ok(timer);
        h.timers.delete(timer[0]);
        timer[1].callback();
        await h.flush();
    };

    await runDebounce("第一版汇报草稿");
    await runDebounce("第二版汇报草稿");
    assert.equal(pending[0].body.draft, "第一版汇报草稿");
    assert.equal(pending[1].body.draft, "第二版汇报草稿");

    const latest = contextOverviewResponse();
    latest.memory.items[0].name = "第二版命中记忆";
    pending[1].response.resolve(latest);
    await h.flush();
    const older = contextOverviewResponse();
    older.memory.items[0].name = "第一版迟到记忆";
    pending[0].response.resolve(older);
    await h.flush();
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /第二版命中记忆/);
    assert.doesNotMatch(h.elements.get("#context-overview-memory").innerHTML, /第一版迟到记忆/);
    assert.equal(h.elements.get("#draft").value, "第二版汇报草稿");
});

test("context overview degrades to explicit unavailable runtime and memory fields", async () => {
    const h = await harness();
    h.routes.set("POST /api/context-overview", () => ({
        project_space: contextOverviewResponse().project_space,
        skills: contextOverviewResponse().skills,
    }));
    await h.run("loadContextOverview({refreshSkills: true})");
    assert.match(h.elements.get("#context-meta").textContent, /记忆未提供/);
    assert.match(h.elements.get("#context-meta").textContent, /运行未提供/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /记忆未提供/);
    assert.match(h.elements.get("#context-overview-runtime").innerHTML, /运行信息未提供/);
    assert.match(h.elements.get("#context-overview-rules").innerHTML, /润色模式/);
    assert.equal(h.elements.get("#draft").disabled, false);
});

test("runtime compatibility fields degrade independently on an older backend", async () => {
    const h = await harness();
    h.routes.set("POST /api/context-overview", () => {
        const response = contextOverviewResponse();
        response.runtime.read_only = null;
        delete response.runtime.send;
        delete response.runtime.context_mode;
        delete response.runtime.mcp;
        return response;
    });
    await h.run("loadContextOverview()");
    const runtime = h.elements.get("#context-overview-runtime").innerHTML;
    assert.match(runtime, /会话能力已读取/);
    assert.match(runtime, /Sidecar 发送策略：未知/);
    assert.match(runtime, /目标发送能力[\s\S]*未提供/);
    assert.match(runtime, /上下文读取[\s\S]*未提供/);
    assert.match(runtime, /MCP[\s\S]*未提供/);
    assert.doesNotMatch(runtime, /目标 Agent[\s\S]*可写/);
});

test("project memory falls back to an identified global memory source", async () => {
    const h = await harness();
    h.routes.set("POST /api/context-overview", () => {
        const response = contextOverviewResponse();
        response.memory.project = {
            status: "missing", path: "/fixture/project/memory", message: "项目记忆尚未建立",
        };
        response.memory.global = {
            status: "ready", path: "~/.agents/memory", message: "", fallback: true,
        };
        response.memory.items = [{
            name: "汇报结构偏好",
            summary: "先结论，再证据。",
            scope: "global",
            source: "~/.agents/memory/MEMORY.md",
            last_verified: "2026-11-25",
            reason: "项目记忆为空",
            status: "ready",
        }];
        return response;
    });
    await h.run("loadContextOverview()");
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /已回退全局记忆/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /~\/\.agents\/memory/);
    assert.match(h.elements.get("#context-overview-memory").innerHTML, /汇报结构偏好/);
});

test("context detail tabs keep the comparison layout and floating panel contract", async () => {
    assert.match(styles, /\.workspace\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1fr\)/s);
    assert.match(styles, /\.workspace-session\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/s);
    const panelRule = styles.match(/\.context-overview-panel\s*\{([^}]*)\}/s)?.[1] || "";
    assert.match(panelRule, /position:\s*absolute/);
    assert.doesNotMatch(panelRule, /position:\s*fixed/);
    assert.match(styles, /\.input-column,\s*\.output-column\s*\{[^}]*grid-template-rows:\s*subgrid/s);
    const h = await harness();
    h.elements.get("#context-overview-details").open = true;
    await h.elements.get("#context-overview-details").dispatchEvent({ type: "toggle" });
    assert.equal(h.elements.get("#draft").value, "");
    assert.equal(h.elements.get("#result").value, "");
});

test("workspace column headings stretch to the editor content edge", () => {
    const headingRule = styles.match(
        /\.draft-heading,\s*\.output-heading\s*\{([^}]*)\}/s,
    )?.[1] || "";
    assert.match(headingRule, /align-self:\s*stretch/);
    assert.doesNotMatch(headingRule, /align-self:\s*end/);
});

test("context overview preserves the draft, shows cache first and discards late results", async () => {
    const h = await harness();
    h.elements.get("#draft").value = "切换会话时保留这段草稿";
    await h.run("loadContextOverview()");
    const pending = [];
    h.routes.set("POST /api/context-overview", (url, options) => {
        const body = JSON.parse(options.body);
        const response = deferred();
        pending.push({ body, response });
        return response.promise;
    });

    const toTwo = h.run('bindSession("codex", "session-two")');
    await h.flush();
    assert.equal(h.elements.get("#draft").value, "切换会话时保留这段草稿");
    assert.equal(pending[0].body.session_id, "session-two");

    const toOne = h.run('bindSession("codex", "session-one")');
    await h.flush();
    assert.equal(h.elements.get("#draft").value, "切换会话时保留这段草稿");
    assert.equal(pending[1].body.session_id, "session-one");
    assert.match(h.elements.get("#context-meta").textContent, /缓存/);

    const one = contextOverviewResponse("codex", "session-one");
    one.project_space.project.name = "project-one";
    pending[1].response.resolve(one);
    await toOne;

    const two = contextOverviewResponse("codex", "session-two");
    two.project_space.project.name = "project-two";
    pending[0].response.resolve(two);
    await toTwo;

    assert.equal(h.run("state.sessionId"), "session-one");
    assert.equal(h.elements.get("#draft").value, "切换会话时保留这段草稿");
    assert.match(h.elements.get("#context-meta").textContent, /project-one/);
    assert.doesNotMatch(h.elements.get("#context-meta").textContent, /project-two/);
});

test("opening another project clears project-scoped form fields but same path keeps them", async () => {
    const h = await harness();
    h.run("state.projectEnabled = true");
    const projectA = { path: "/fixture/project-a", name: "project-a", sessions: [] };
    const projectB = { path: "/fixture/project-b", name: "project-b", sessions: [] };
    h.elements.get("#project-root").value = projectA.path;
    h.elements.get("#project-target-files").value = "src/a.js";
    h.elements.get("#project-references").value = "docs/a.md";
    h.elements.get("#project-rules").value = "A-RULES.md";
    await h.run(`openProjectConfig(${JSON.stringify(projectA)})`);
    assert.equal(h.elements.get("#project-target-files").value, "src/a.js");
    assert.equal(h.elements.get("#project-references").value, "docs/a.md");
    assert.equal(h.elements.get("#project-rules").value, "A-RULES.md");

    await h.run(`openProjectConfig(${JSON.stringify(projectB)})`);
    assert.equal(h.elements.get("#project-root").value, projectB.path);
    assert.equal(h.elements.get("#project-target-files").value, "");
    assert.equal(h.elements.get("#project-references").value, "");
    assert.equal(h.elements.get("#project-rules").value, "");
});

test("project configuration lists skills for its own platform without switching binding", async () => {
    const h = await harness();
    const configPath = "/fixture/config-project";
    const sessions = [
        { source: "codex", session_id: "project-codex", title: "Codex 项目会话", cwd: configPath, recency_at: 3 },
        { source: "claude", session_id: "claude-one", title: "Claude 项目会话", cwd: configPath, recency_at: 2 },
    ];
    h.run(`state.sessions = ${JSON.stringify(sessions)}; state.projectEnabled = true;`);
    await h.run(`openProjectConfig(${JSON.stringify({
        path: configPath, name: "config-project", sessions,
    })})`);
    await h.flush();

    const sourceSelect = h.elements.get("#project-skill-source");
    assert.equal(sourceSelect.value, "codex");
    assert.equal(sourceSelect.disabled, false);
    assert.match(h.elements.get("#project-skill-list").innerHTML, /项目技能/);
    assert.match(h.elements.get("#project-skill-list").innerHTML, /平台通用技能/);
    assert.match(h.elements.get("#project-skill-list").innerHTML, /未知来源/);
    assert.match(h.elements.get("#project-skill-summary").textContent, /项目 2/);
    assert.equal(h.elements.get("#refresh-project-skills").disabled, false);
    assert.equal(h.run('Object.hasOwn(state, "projectSkillRefreshing")'), false);
    h.elements.get("#project-target-files").value = "src/from-form.js\ndocs/design.md";
    h.elements.get("#project-references").value = "docs/acceptance.md";
    h.elements.get("#project-rules").value = "RULES.md";
    await h.run("loadProjectSkillOverview()");
    await h.flush();
    const codexRequests = h.requests("/api/context-overview")
        .map((request) => JSON.parse(request.body))
        .filter((body) => body.source === "codex");
    assert.equal(codexRequests.at(-1).session_id, "project-codex");
    assert.equal(codexRequests.at(-1).draft, "");
    assert.equal(codexRequests.at(-1).project_space.root, configPath);
    assert.deepEqual(codexRequests.at(-1).project_space.target_files, ["src/from-form.js", "docs/design.md"]);
    assert.deepEqual(codexRequests.at(-1).project_space.references, ["docs/acceptance.md"]);
    assert.deepEqual(codexRequests.at(-1).project_space.rules, ["RULES.md"]);
    assert.equal(h.run("state.source"), "codex");
    assert.equal(h.run("state.sessionId"), "session-one");
    await h.click("#refresh-project-skills");
    await h.flush();
    const refreshed = JSON.parse(h.requests("/api/context-overview").at(-1).body);
    assert.equal(refreshed.source, "codex");
    assert.equal(refreshed.refresh_skills, true);
    assert.equal(h.elements.get("#refresh-project-skills").disabled, false);

    sourceSelect.value = "claude";
    await sourceSelect.dispatchEvent({ type: "change" });
    await h.flush();
    const claudeRequests = h.requests("/api/context-overview")
        .map((request) => JSON.parse(request.body))
        .filter((body) => body.source === "claude");
    assert.equal(claudeRequests.at(-1).session_id, "claude-one");
    assert.equal(h.run("state.source"), "codex");
    assert.equal(h.run("state.sessionId"), "session-one");
});

test("context overview failure is explicit and leaves the draft untouched", async () => {
    const h = await harness();
    h.elements.get("#draft").value = "失败时也要保留的草稿";
    h.routes.set("POST /api/context-overview", () => {
        throw new Error("技能目录读取失败");
    });
    await h.run("loadContextOverview({refreshSkills: true})");
    assert.match(h.elements.get("#context-meta").textContent, /读取失败/);
    assert.doesNotMatch(h.elements.get("#context-meta").textContent, /缓存/);
    assert.match(h.elements.get("#context-overview-status").textContent, /技能目录读取失败/);
    assert.equal(h.elements.get("#draft").value, "失败时也要保留的草稿");
});

test("opening skills from the bound context does not pin a project or clear its result", async () => {
    const h = await harness();
    h.run('state.projectEnabled = true; renderContextOverview(); setResult("当前可发送版本")');
    assert.equal(h.elements.get("#open-context-project-config").disabled, false);
    await h.click("#open-context-project-config");
    assert.equal(h.elements.get("#session-project-config").classList.contains("hidden"), false);
    assert.equal(h.elements.get("#project-root").value, "");
    assert.equal(h.elements.get("#result").value, "当前可发送版本");
});

test("context overview degrades cleanly when the bridge has no skill catalog", async () => {
    const h = await harness();
    h.run("contextOverviewCache.clear()");
    h.elements.get("#draft").value = "桥接不足时仍可继续写草稿";
    h.routes.set("POST /api/context-overview", () => ({
        project_space: null,
        skills: {
            status: "unavailable",
            scope: null,
            updated_at: null,
            items: [],
            message: "当前桥接不提供技能目录",
        },
    }));
    await h.run("loadContextOverview({refreshSkills: true})");
    assert.match(h.elements.get("#context-meta").textContent, /技能不可用/);
    assert.match(h.elements.get("#context-overview-status").textContent, /当前桥接不提供技能目录/);
    assert.equal(h.elements.get("#draft").value, "桥接不足时仍可继续写草稿");
});

test("project changes detected at send preserve the draft and require reanalysis", async () => {
    const h = await harness({ projectSuggestion: () => ({ suggested_root: "/fixture/project" }) });
    h.routes.set("POST /api/next-step", () => projectNextStepResponse());
    h.routes.set("POST /api/send", () => ({ ok: false, error_code: "project_changed" }));
    await h.click("#next-step-analyze");
    await h.click("#send-button");
    assert.match(h.elements.get("#next-step-status").textContent, /重新分析/);
    assert.equal(h.run("state.result"), "继续验证");
    assert.equal(h.elements.get("#send-button").disabled, true);
    await h.run("sendToCurrentSession()");
    assert.equal(h.requests("/api/send").length, 1);
});

function planningFixture(version = 1) {
    return {
        version, active_task_id: "task-one", tasks: [{
            id: "task-one", goal: "完善 <目标>", goal_basis: "inferred", stage: "设计",
            stage_status: "in_progress", reason: "来自 <原文>", constraints: ["不要发布"],
            persistent_constraints: ["禁止发布"],
            recommended_item_id: "item-b", selection_reason: "先明确验收范围",
            items: [
                { id: "item-a", key: "a", title: "检查 <script>", kind: "verification",
                    scope: "suggested", status: "completed", order: 0, depends_on: [],
                    blocker: "旧阻塞", blocker_basis: "explicit",
                    owner: "用户", completion_criteria: ["通过 <检查>"],
                    source_turn_id: "turn-one", source_quote: '<img src=x onerror="alert(1)">',
                    evidence: ["已验证"], completion_evidence: "已验证部署",
                    completed_by: "alice", completed_at: "2026-11-26T08:00:00Z",
                    completion_commit: "abc1234" },
                { id: "item-b", key: "b", title: "设计方案", kind: "proposal", scope: "suggested",
                    status: "pending", order: 1, depends_on: ["item-a"], owner: "Agent",
                    completion_criteria: ["给出方案"] },
                { id: "item-c", key: "c", title: "实施", kind: "work", scope: "in_scope",
                    status: "pending", order: 2, depends_on: ["item-b"], blocker: "等待方案",
                    blocker_basis: "inferred" },
            ],
        }, {
            id: "task-old", goal: "旧任务", stage: "核验", items: [],
            task_status: "archived", archived_at: "2026-11-26T08:00:00Z",
        }],
    };
}

function autoDispatchPlanningFixture(version = 1) {
    const plan = planningFixture(version);
    const task = plan.tasks[0];
    const item = task.items.find((entry) => entry.id === "item-b");
    item.scope = "in_scope";
    item.stage = task.stage;
    return plan;
}

async function planningHarness(options = {}) {
    return harness({ ...options, extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture() })],
        ...(options.extraRoutes || []),
    ] });
}

test("plan restores with user scope, renders escaped evidence and never analyzes or sends", async () => {
    const h = await planningHarness({ search: "?source=codex&session_id=session-one&user=alice" });
    assert.equal(h.requests("/api/next-step/plan").length, 1);
    assert.equal(h.requests("/api/next-step/plan")[0].url.searchParams.get("user"), "alice");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /完善 &lt;目标&gt;/);
    assert.match(rendered, /推测/);
    assert.match(rendered, /建议/);
    assert.match(rendered, /先明确验收范围/);
    assert.match(rendered, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);
    assert.doesNotMatch(rendered, /<img/);
    assert.match(rendered, /旧任务/);
    assert.match(rendered, /切换历史任务会恢复该任务；归档任务不会参与当前分析和推荐/);
    assert.match(rendered, /旧任务\s+· 已归档/);
    assert.match(rendered, /验收条件/);
    assert.match(rendered, /等待方案/);
    assert.match(rendered, /判断依据：模型推断/);
    assert.match(rendered, /✓ 验收通过/);
    assert.match(rendered, /验收证据/);
    assert.match(rendered, /验收人：alice/);
    assert.match(rendered, /abc1234/);
    assert.match(rendered, /持续约束/);
    assert.match(rendered, /禁止发布/);
    assert.match(rendered, /本轮约束/);
    assert.match(
        rendered,
        /class="next-step-task-context"[\s\S]*?<summary>任务说明、依据与约束/,
    );
    assert.match(rendered, /事项说明与验收条件/);
    assert.match(rendered, /来源原文/);
    assert.match(rendered, /已有证据/);
    assert.doesNotMatch(rendered, /<details[^>]*\sopen(?:\s|>)/);
    assert.equal(h.requests("/api/next-step").length, 0);
    assert.equal(h.requests("/api/send").length, 0);
});

test("plan separates active todos from collapsed terminal archive", async () => {
    const h = await planningHarness();
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /待处理 2/);
    assert.match(rendered, /已完成与归档 · 1 项/);
    const archiveStart = rendered.indexOf('class="next-step-archive"');
    const active = rendered.slice(0, archiveStart);
    const archive = rendered.slice(archiveStart);
    assert.doesNotMatch(active, /data-plan-item="item-a"/);
    assert.match(archive, /检查 &lt;script&gt;/);
    assert.doesNotMatch(archive, /建议范围/);
    assert.doesNotMatch(archive, /旧阻塞/);
    assert.doesNotMatch(archive, /data-plan-action=/);
    assert.match(active, /next-step-plan-item recommended[\s\S]*data-plan-item="item-b"/);
    assert.equal(h.elements.get("#plan-rail-count").textContent, "2 项");
});

test("in-progress work keeps manual completion secondary to its lifecycle status", async () => {
    const plan = planningFixture();
    plan.tasks[0].items[1].status = "in_progress";
    const h = await planningHarness({ extraRoutes: [[
        "GET /api/next-step/plan", () => ({ ok: true, plan }),
    ]] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    const start = rendered.indexOf('data-plan-item="item-b"');
    const end = rendered.indexOf('data-plan-item="item-c"');
    const item = rendered.slice(start, end);
    assert.match(item, /进行中/);
    assert.match(item, /手动标记完成/);
    assert.doesNotMatch(item, /确认验收/);
});

test("plan detail sections stay open across orchestrator-driven rerenders", async () => {
    const h = await planningHarness();
    const before = {
        dataset: { planDetails: "item-b:more" },
        open: true,
    };
    const after = {
        dataset: { planDetails: "item-b:more" },
        open: false,
    };
    let reads = 0;
    h.elements.get("#next-step-plan-content").querySelectorAll = (selector) => {
        assert.equal(selector, "details[data-plan-details]");
        reads += 1;
        return reads === 1 ? [before] : [after];
    };
    h.run("renderNextStepPlan()");
    assert.equal(reads, 2);
    assert.equal(after.open, true);
});

test("plan graph keeps its viewport during an orchestrator update", async () => {
    const plan = planningFixture();
    plan.graph = {
        task_id: "task-one", lanes: [], edges: [],
        nodes: [{ id: "start", type: "start", state: "start", label: "开始" }],
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/graph-run", () => ({
            run: { run_id: "graph-run", status: "running" },
            task: plan.tasks[0], attempts: [], events: [], worktrees: [],
        })],
    ] });
    const graph = h.elements.get("#next-step-plan-graph");
    const scroller = h.elements.get("#next-step-plan-graph-scroll");
    scroller.scrollLeft = 180;
    assert.equal(graph.open, true);
    h.run(`storageSet(orchestratorStorageKey(), "graph-run");
        nextStepPlan.graph.nodes[0].label = "更新后的进度";`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.match(scroller.innerHTML, /更新后的进度/);
    assert.equal(scroller.scrollLeft, 180);

    graph.open = false;
    h.run("renderNextStepPlan()");
    assert.equal(graph.open, false);
    h.run(`nextStepPlan.active_task_id = "task-old";
        nextStepPlan.graph.task_id = "task-old";
        renderNextStepPlan();`);
    assert.equal(graph.open, true);
    assert.equal(scroller.scrollLeft, 0);
});

test("plan shows an explicit empty state when all current todos are terminal", async () => {
    const plan = planningFixture();
    plan.tasks[0].stage_status = "completed";
    for (const item of plan.tasks[0].items) item.status = "cancelled";
    const h = await planningHarness({ extraRoutes: [[
        "GET /api/next-step/plan", () => ({ ok: true, plan }),
    ]] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /当前阶段没有待处理事项/);
    assert.match(rendered, /已完成与归档 · 3 项/);
    assert.equal(h.elements.get("#plan-rail-count").textContent, "0 项");
});

test("draft and todo columns collapse independently and persist the choice", async () => {
    const h = await planningHarness();
    const workspace = h.elements.get("#workspace");
    assert.equal(h.elements.get("#draft-rail").hidden, true);
    assert.equal(h.elements.get("#plan-rail").hidden, true);
    await h.click("#draft-collapse");
    assert.equal(h.elements.get("#draft-column").classList.contains("collapsed"), true);
    assert.equal(workspace.classList.contains("is-draft-collapsed"), true);
    assert.equal(h.elements.get("#draft-rail").hidden, false);
    assert.equal(h.elements.get("#draft-collapse").getAttribute("aria-expanded"), "false");
    assert.equal(h.run('window.localStorage.getItem("prompt-sidecar-layout-draft-collapsed")'), "1");
    await h.click("#draft-expand");
    assert.equal(h.elements.get("#draft-column").classList.contains("collapsed"), false);
    assert.equal(workspace.classList.contains("is-draft-collapsed"), false);
    await h.click("#plan-collapse");
    assert.equal(h.elements.get("#next-step-column").classList.contains("collapsed"), true);
    assert.equal(workspace.classList.contains("is-plan-collapsed"), true);
    assert.equal(h.elements.get("#plan-rail").hidden, false);
    assert.equal(h.run('window.localStorage.getItem("prompt-sidecar-layout-plan-collapsed")'), "1");
    h.run('setColumnCollapsed("plan", false, {persist:false}); initializeColumnLayout()');
    assert.equal(h.elements.get("#next-step-column").classList.contains("collapsed"), true);
});

test("expanded and collapsed column controls share a stable alignment system", () => {
    const draftHeadingRule = [...styles.matchAll(
        /\.draft-heading\s*\{([^}]*)\}/gs,
    )].at(-1)?.[1] || "";
    const controlRule = styles.match(
        /\.column-collapse-button,\s*\.column-rail-button\s*\{([^}]*)\}/s,
    )?.[1] || "";
    const collapsedColumnRule = styles.match(
        /\.input-column\.collapsed,\s*\.plan-column\.collapsed\s*\{([^}]*)\}/s,
    )?.[1] || "";
    const railRule = styles.match(
        /\.input-column\.collapsed \.column-rail,\s*\.plan-column\.collapsed \.column-rail\s*\{([^}]*)\}/s,
    )?.[1] || "";
    const railLabelRule = styles.match(/\.column-rail-label\s*\{([^}]*)\}/s)?.[1] || "";
    const railCountRule = styles.match(/\.column-rail-count\s*\{([^}]*)\}/s)?.[1] || "";

    assert.match(draftHeadingRule, /align-items:\s*flex-start/);
    assert.match(controlRule, /width:\s*32px/);
    assert.match(controlRule, /height:\s*32px/);
    assert.match(collapsedColumnRule, /padding:\s*0/);
    assert.match(railRule, /justify-content:\s*flex-start/);
    assert.match(railRule, /align-items:\s*center/);
    assert.match(railLabelRule, /font-size:\s*14px/);
    assert.match(railCountRule, /font-size:\s*13px/);
    assert.match(railCountRule, /writing-mode:\s*horizontal-tb/);
    assert.match(railCountRule, /white-space:\s*nowrap/);
    assert.match(railLabelRule, /min-height:\s*84px/);
    assert.match(railCountRule, /margin-top:\s*0/);
});

test("plan selection binds the request and direction requires an explicit checkbox", async () => {
    const h = await planningHarness();
    h.elements.get("#draft").value = "  我的补充方向  ";
    h.routes.set("POST /api/next-step", () => nextStepResponse({ plan: planningFixture() }));
    await h.run('analyzeNextStep({ itemId: "item-b" })');
    let request = JSON.parse(h.requests("/api/next-step")[0].body);
    assert.equal(request.selected_item_id, "item-b");
    assert.equal(request.task_id, "task-one");
    assert.equal(request.plan_version, 1);
    assert.equal(Object.hasOwn(request, "direction"), false);
    assert.equal(h.requests("/api/send").length, 0);
    h.elements.get("#next-step-use-direction").checked = true;
    await h.run('analyzeNextStep({ itemId: "item-b" })');
    request = JSON.parse(h.requests("/api/next-step")[1].body);
    assert.equal(request.direction, "  我的补充方向  ");
    assert.equal(h.elements.get("#draft").value, "  我的补充方向  ");
});

test("a new analysis replaces the active task and refreshes the task selector", async () => {
    const h = await planningHarness();
    const nextPlan = planningFixture(2);
    nextPlan.tasks[0].task_status = "archived";
    nextPlan.tasks[1].task_status = "archived";
    nextPlan.tasks.push({
        id: "task-new", goal: "新的当前目标", task_status: "active",
        stage: "implementation", stage_status: "in_progress",
        items: [{
            id: "item-new", key: "new", title: "新的当前事项", kind: "work",
            scope: "suggested", status: "pending", order: 0, depends_on: [],
            completion_criteria: ["完成新事项"],
        }],
    });
    nextPlan.active_task_id = "task-new";
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        plan: nextPlan, selected_item_id: "item-new", task_id: "task-new",
    }));
    await h.click("#next-step-analyze");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /新的当前目标/);
    assert.match(rendered, /新的当前事项/);
    assert.match(rendered, /<option value="task-new"\s+selected>[\s\S]*新的当前目标/);
});

test("plan items show the auto-dispatch worker session and failed dispatch reason", async () => {
    const plan = autoDispatchPlanningFixture();
    const detail = {
        run: { run_id: "run-one", status: "running" },
        task: null,
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "01a21c22-4ac9-7d43-904c-9a08df38d8c6",
            worker_id: "worker-one", status: "exception", attempt_number: 1,
            reason: "Codex queue 不支持覆盖模型；请使用当前线程模型。",
            resources: [], result: {},
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /自动派发会话/);
    assert.match(rendered, /codex · 01a21c22-4ac9-7d43-904c-9a08df38d8c6/);
    assert.match(rendered, /派发异常/);
    assert.match(rendered, /Codex queue 不支持覆盖模型/);
    assert.match(rendered, /重试自动派发/);
});

test("worker turn correlation failures are shown as result review rather than send failure", async () => {
    const plan = autoDispatchPlanningFixture();
    const detail = {
        run: { run_id: "run-one", status: "running", policy: { auto_accept_l1: false } },
        task: plan.tasks[0],
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "session-one", worker_id: "worker-one",
            status: "unknown", attempt_number: 1,
            reason: "Latest Worker turn does not match the dispatched envelope",
            resources: [], result: {},
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /结果待核对/);
    assert.match(rendered, /投递已被接受/);
    assert.match(rendered, /重新提交并核对/);
    assert.doesNotMatch(rendered, /派发失败：Latest Worker turn/);
});

test("delivered worker result failures are shown as acceptance failure", async () => {
    const plan = autoDispatchPlanningFixture();
    const detail = {
        run: { run_id: "run-one", status: "running", policy: { auto_accept_l1: false } },
        task: plan.tasks[0],
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "session-one", worker_id: "worker-one",
            status: "failed", attempt_number: 1,
            turn_id: "turn-result",
            reason: "Worker reported status: failed",
            resources: [], result: { evidence: "criteria failed" },
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /验收未通过/);
    assert.match(rendered, /验收失败：Worker 已返回结果/);
    assert.match(rendered, /重新执行验证/);
    assert.doesNotMatch(rendered, /派发异常/);
    assert.doesNotMatch(rendered, /派发失败：Worker reported status/);
});

test("verification evidence shows the applied profile and skipped commands", async () => {
    const evidence = JSON.stringify({
        final_result: "{}",
        verification: {
            reason: "Verification passed",
            results: [],
            verification_profile: "docs_only",
            skipped_commands: [{
                argv: ["python3", "scripts/check_repo_policy.py"],
                reason: "not_applicable",
                profile: "docs_only",
            }],
        },
    });
    const detail = {
        run: { run_id: "run-one", status: "running" },
        task: planningFixture().tasks[0],
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "session-one", worker_id: "worker-one",
            status: "failed", attempt_number: 1, turn_id: "turn-result",
            reason: "Verification command failed", resources: [],
            result: { evidence },
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [[
        "GET /api/orchestrator/runs/run-one", () => detail,
    ]] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /验证策略：docs_only/);
    assert.match(rendered, /已跳过：.*check_repo_policy\.py/);
});

test("quiet orchestrator refresh skips unchanged plan DOM replacement", async () => {
    const first = {
        run: { run_id: "run-one", status: "running", updated_at: "one" },
        task: planningFixture().tasks[0],
        attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const changed = {
        ...first,
        run: { ...first.run, updated_at: "two" },
    };
    let response = first;
    const h = await planningHarness({ extraRoutes: [[
        "GET /api/orchestrator/runs/run-one", () => response,
    ]] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");

    h.run(`globalThis.__originalRenderNextStepPlan = renderNextStepPlan;
        globalThis.__renderWrites = 0;
        renderNextStepPlan = function (...args) {
            globalThis.__renderWrites += 1;
            return globalThis.__originalRenderNextStepPlan(...args);
        };`);

    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.equal(h.run("__renderWrites"), 0,
        "unchanged automatic refresh must not replace plan DOM");

    response = changed;
    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.equal(h.run("__renderWrites"), 1,
        "changed run data must still refresh the plan DOM");
});

test("orchestrator retry shows an in-card pending state", async () => {
    const plan = autoDispatchPlanningFixture();
    const detail = {
        run: { run_id: "run-one", status: "running" },
        task: plan.tasks[0],
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "session-one", worker_id: "worker-one",
            status: "exception", attempt_number: 1,
            reason: "No verification commands configured", resources: [], result: {},
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const retryResponse = deferred();
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/items/item-b/retry", () => retryResponse.promise],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const target = {
        disabled: false,
        dataset: { orchestratorRetry: "item-b" },
        closest(selector) {
            return selector === "button[data-orchestrator-retry]" ? this : null;
        },
    };
    const pending = h.elements.get("#next-step-plan-content")
        .dispatchEvent({ type: "click", target });
    await h.flush();
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /正在重新派发/);
    assert.match(rendered, /disabled/);
    retryResponse.resolve({ ok: true, attempt: { ...detail.attempts[0], status: "sent" } });
    await pending;
    assert.equal(h.requests("/api/orchestrator/items/item-b/retry").length, 1);
});

test("future-stage suggestions do not expose automatic retry", async () => {
    const plan = planningFixture();
    const task = plan.tasks[0];
    const future = task.items.find((entry) => entry.id === "item-b");
    future.stage = "verification";
    future.scope = "suggested";
    const detail = {
        run: { run_id: "run-one", status: "running" },
        task,
        attempts: [{
            attempt_id: "attempt-one", run_id: "run-one", item_id: "item-b",
            source: "codex", session_id: "session-one", worker_id: "worker-one",
            status: "exception", attempt_number: 1,
            reason: "Item is not in the current stage", resources: [], result: {},
        }],
        worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /阶段未到/);
    assert.doesNotMatch(rendered, /重试自动派发/);
});

test("orchestrator starts write work without a verification command", async () => {
    let savedPolicy;
    const h = await planningHarness({ extraRoutes: [
        ["POST /api/orchestrator/plans", (_, options) => {
            savedPolicy = JSON.parse(options.body).policy;
            return { run: { run_id: "worker-run", status: "created", policy: savedPolicy } };
        }],
        ["POST /api/orchestrator/runs/worker-run/start", (_, options) => {
            assert.equal(JSON.parse(options.body).worker_verification, true);
            return { run: { run_id: "worker-run", status: "running", policy: savedPolicy } };
        }],
        ["GET /api/orchestrator/runs/worker-run", () => ({
            run: { run_id: "worker-run", status: "running", policy: savedPolicy },
            task: planningFixture().tasks[0], attempts: [], worktrees: [], events: [],
        })],
    ] });
    h.run(`nextStepPlan.tasks[0].items[1].write_paths = ["backend/module.py"];
        nextStepPlan.tasks[0].items[1].verification_commands = [];
        nextStepPlan.tasks[0].items[2].verification_commands = [["git", "status"]];
        renderOrchestratorPanel();`);
    await h.click("#orchestrator-start");
    assert.equal(h.requests("/api/orchestrator/plans").length, 1);
    assert.equal(savedPolicy.verification_mode, "worker");
    assert.ok(savedPolicy.allowed_write_paths.includes("backend/module.py"));
    assert.equal(Object.hasOwn(savedPolicy, "verification_commands"), false);
    assert.equal(Object.hasOwn(savedPolicy, "verification_allowlist"), false);
    assert.equal(h.run("orchestratorRun.run.status"), "running");
});

test("cancelled orchestrator run exposes a new run action", async () => {
    const plan = planningFixture();
    const oldDetail = {
        run: { run_id: "run-old", status: "cancelled", policy: { auto_accept_l1: false } },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const newDetail = {
        run: { run_id: "run-new", status: "running", policy: { auto_accept_l1: false } },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    let replacementPolicy = {};
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-old", () => oldDetail],
        ["POST /api/orchestrator/plans", (_, options) => {
            replacementPolicy = JSON.parse(options.body).policy;
            return { run: { run_id: "run-new", status: "created", policy: replacementPolicy } };
        }],
        ["POST /api/orchestrator/runs/run-new/start", () => ({ run: newDetail.run })],
        ["GET /api/orchestrator/runs/run-new", () => newDetail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-old"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.equal(h.elements.get("#orchestrator-start").hidden, false);
    assert.equal(h.elements.get("#orchestrator-start").textContent, "新建运行");
    assert.equal(h.elements.get("#orchestrator-status").textContent, "上次运行已取消");
    assert.equal(h.elements.get("#orchestrator-stage-planning").checked, true);
    await h.click("#orchestrator-start");
    await h.flush();
    assert.equal(h.requests("/api/orchestrator/plans").length, 1);
    assert.equal(replacementPolicy.stage_planning.enabled, true);
    assert.equal(h.run("orchestratorRun.run.run_id"), "run-new");
});

test("legacy verification approval can continue with Worker verification", async () => {
    const plan = planningFixture();
    const run = {
        run_id: "run-legacy", status: "waiting_user", wait_code: "verification_approval",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-legacy", () => ({
            run, task: plan.tasks[0], attempts: [], worktrees: [], events: [],
        })],
        ["POST /api/orchestrator/runs/run-legacy/resume", (_, options) => {
            assert.equal(JSON.parse(options.body).worker_verification, true);
            run.status = "running";
            run.wait_code = "";
            return { run };
        }],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-legacy"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const resume = h.elements.get("#orchestrator-resume");
    assert.equal(resume.hidden, false);
    assert.equal(resume.textContent, "交给 Worker 验证并继续");
    await h.click("#orchestrator-resume");
    assert.equal(h.run("orchestratorRun.run.status"), "running");
});

test("orchestrator auto-accept switch persists to the run policy", async () => {
    const plan = planningFixture();
    const detail = {
        run: {
            run_id: "run-one", status: "running",
            policy: { auto_accept_l1: false },
        },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/runs/run-one/policy", (_, options) => ({
            ok: true,
            run: {
                ...detail.run,
                policy: { auto_accept_l1: JSON.parse(options.body).auto_accept_l1 },
            },
        })],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const toggle = h.elements.get("#orchestrator-auto-accept-l1");
    assert.equal(toggle.checked, false);
    toggle.checked = true;
    await toggle.dispatchEvent({ type: "change" });
    await h.flush();
    const request = h.requests("/api/orchestrator/runs/run-one/policy").at(-1);
    assert.deepEqual(JSON.parse(request.body), { auto_accept_l1: true });
    assert.equal(toggle.checked, true);
    assert.match(h.elements.get("#orchestrator-summary").innerHTML, /L1 自动/);
});

test("orchestrator worktree summary shows lease and update time", async () => {
    const plan = planningFixture();
    const detail = {
        run: { run_id: "run-one", status: "running", policy: {}, stall_count: 2 },
        task: plan.tasks[0], attempts: [], events: [], plan_error: "",
        worktrees: [{
            id: "wt-one", path: "/tmp/sidecar-worktree", state: "leased",
            branch: "codex/run-one", lease_count: 1,
            updated_at: "2026-12-02T09:30:00Z",
        }],
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-one", () => detail],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const summary = h.elements.get("#orchestrator-summary").innerHTML;
    assert.match(summary, /\/tmp\/sidecar-worktree/);
    assert.match(summary, /租约 1/);
    assert.match(summary, /更新/);
    assert.match(summary, /连续无进展[\s\S]*2 轮/);
});

test("orchestrator shows the next-stage draft and requires explicit approve", async () => {
    const plan = planningFixture();
    plan.tasks[0].stage_gate = {
        from_stage: "analysis",
        to_stage: "design",
        status: "awaiting_approval",
        request_id: "stage-request",
        draft_digest: "stage-digest",
        draft: {
            reason: "分析已经完成",
            items: [{
                title: "完成设计", reason: "进入下一阶段",
                verification_commands: [["python3", "-m", "unittest"]],
                completion_criteria: ["给出设计方案"],
            }],
        },
    };
    const detail = {
        run: {
            run_id: "run-stage", status: "waiting_stage_approval",
            policy: { auto_accept_l1: false, stage_planning: { enabled: true } },
        },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-stage", () => detail],
        ["POST /api/orchestrator/runs/run-stage/stage-plan/approve", (_, options) => ({
            ok: true,
            run: { ...detail.run, status: "running" },
            plan,
            request: JSON.parse(options.body),
        })],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-stage"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.equal(h.elements.get("#orchestrator-status").textContent, "等待阶段批准");
    assert.match(h.elements.get("#orchestrator-summary").innerHTML, /完成设计/);
    assert.match(h.elements.get("#orchestrator-summary").innerHTML, /给出设计方案/);
    assert.doesNotMatch(h.elements.get("#orchestrator-summary").innerHTML, /python3/);
    const approve = h.elements.get("#orchestrator-stage-approve");
    assert.equal(approve.hidden, false);
    await h.click("#orchestrator-stage-approve");
    const request = h.requests("/api/orchestrator/runs/run-stage/stage-plan/approve").at(-1);
    assert.deepEqual(JSON.parse(request.body), {
        request_id: "stage-request",
        draft_digest: "stage-digest",
        reason: "",
        worker_verification: true,
    });
});

test("late orchestrator mutations cannot bind a different session", async () => {
    const plan = planningFixture();
    const detail = {
        run: {
            run_id: "run-one", status: "created",
            policy: { auto_accept_l1: false },
        },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const started = deferred();
    const policy = deferred();
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/runs/run-one/start", () => started.promise],
        ["POST /api/orchestrator/runs/run-one/policy", () => policy.promise],
    ] });
    const key = (sessionId) => `prompt-sidecar-orchestrator-run:local:codex:${sessionId}`;
    h.run(`window.localStorage.setItem(${JSON.stringify(key("session-one"))}, "run-one")`);
    await h.run("loadOrchestratorRun({ quiet: true })");

    const startRequest = h.run("startOrchestratorRun()");
    await h.run('loadContext("session-two", "codex")');
    started.resolve({
        ok: true,
        run: { run_id: "run-one", status: "running", policy: { auto_accept_l1: false } },
    });
    await startRequest;
    assert.equal(h.run("orchestratorRun"), null);
    assert.equal(h.run(`window.localStorage.getItem(${JSON.stringify(key("session-two"))})`), null);

    detail.run = { run_id: "run-one", status: "running", policy: { auto_accept_l1: false } };
    h.run(`window.localStorage.setItem(${JSON.stringify(key("session-one"))}, "run-one")`);
    await h.run('loadContext("session-one", "codex")');
    const policyRequest = h.run("updateOrchestratorAutoAccept(true)");
    await h.run('loadContext("session-two", "codex")');
    policy.resolve({
        ok: true,
        run: { run_id: "run-one", status: "running", policy: { auto_accept_l1: true } },
    });
    await policyRequest;
    assert.equal(h.run("orchestratorRun"), null);
    assert.equal(h.run(`window.localStorage.getItem(${JSON.stringify(key("session-two"))})`), null);
});

test("failed orchestrator run can be recovered to paused without resending", async () => {
    const plan = planningFixture();
    const detail = {
        run: {
            run_id: "run-one", status: "failed",
            last_error: "invalid dispatch transition: reserved -> started",
            policy: { auto_accept_l1: false },
        },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/runs/run-one/recover", (_, options) => {
            detail.run = { ...detail.run, status: "paused", last_error: "" };
            return { ok: true, run: detail.run, request: JSON.parse(options.body) };
        }],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    assert.equal(h.elements.get("#orchestrator-recover").hidden, false);
    await h.click("#orchestrator-recover");
    await h.flush();
    const request = h.requests("/api/orchestrator/runs/run-one/recover").at(-1);
    assert.match(JSON.parse(request.body).reason, /恢复异常运行/);
    assert.equal(h.run("orchestratorRun.run.status"), "paused");
    assert.match(h.elements.get("#orchestrator-message").textContent, /已恢复为暂停/);
});

test("conditional follow-up is archived as skipped after successful verification", async () => {
    const plan = planningFixture();
    plan.tasks[0].items.push({
        id: "item-gated", key: "gated", title: "发现问题时修复",
        kind: "work", scope: "in_scope", status: "skipped", order: 3,
        activation_condition: "on_dependency_failure", activation_item_id: "item-a",
        requires_approval: true, approval_status: "pending", depends_on: [],
        skip_reason: "前置验证未发现需要修复的问题，无需执行。",
        completion_criteria: ["仅在验证失败后修复"],
    });
    const h = await planningHarness({ extraRoutes: [[
        "GET /api/next-step/plan", () => ({ ok: true, plan }),
    ]] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    const archiveStart = rendered.indexOf('class="next-step-archive"');
    const active = rendered.slice(0, archiveStart);
    const archive = rendered.slice(archiveStart);
    assert.doesNotMatch(active, /data-plan-item="item-gated"/);
    assert.match(archive, /已跳过/);
    assert.match(archive, /跳过原因：前置验证未发现需要修复的问题/);
    assert.doesNotMatch(archive, /条件未满足/);
    assert.doesNotMatch(archive, /阻塞：前置验证未发现需要修复的问题/);
    assert.doesNotMatch(archive, /data-plan-action="approve"[^>]*data-item-id="item-gated"/);
});

test("conditional follow-up requires explicit approval when verification fails", async () => {
    const plan = planningFixture();
    plan.tasks[0].items[0].status = "blocked";
    plan.tasks[0].items.push({
        id: "item-gated", key: "gated", title: "发现问题时修复",
        kind: "work", scope: "in_scope", status: "blocked", order: 3,
        activation_condition: "on_dependency_failure", activation_item_id: "item-a",
        requires_approval: true, approval_status: "pending", depends_on: [],
        completion_criteria: ["验证失败后修复"],
    });
    const updated = JSON.parse(JSON.stringify(plan));
    updated.version = 2;
    updated.tasks[0].items.at(-1).approval_status = "approved";
    updated.tasks[0].items.at(-1).status = "pending";
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["POST /api/next-step/plan", () => ({ ok: true, plan: updated })],
    ] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /待批准/);
    assert.match(rendered, /data-plan-action="approve"[^>]*data-item-id="item-gated"/);
    await clickPlanAction(h, "approve", "item-gated");
    assert.equal(h.elements.get("#next-step-plan-form").hidden, false);
    assert.equal(h.elements.get("#next-step-plan-risk-row").hidden, true);
    assert.match(h.elements.get("#next-step-plan-form-label").textContent, /批准/);
    await submitPlanForm(h, "确认前置验证失败，需要执行修复事项。");
    const request = h.requests("/api/next-step/plan").find((entry) => entry.method === "POST");
    assert.deepEqual(JSON.parse(request.body), {
        source: "codex", session_id: "session-one", version: 1,
        task_id: "task-one", action: "approve", item_id: "item-gated",
        reason: "确认前置验证失败，需要执行修复事项。",
        risk_acknowledged: false,
    });
});

test("high-risk suggested item approves through the active run without a second column", async () => {
    const plan = planningFixture();
    plan.tasks[0].stage = "implementation";
    plan.tasks[0].items[0].status = "completed";
    plan.tasks[0].items.push({
        id: "item-rewrite", key: "rewrite", title: "执行远程 dev 历史重写",
        kind: "work", scope: "suggested", status: "blocked", order: 3,
        stage: "implementation", actions: ["rewrite", "push"], depends_on: [],
        blocker: "等待用户明确授权历史重写和强制推送",
        blocker_kind: "approval", blocker_basis: "runtime", requires_approval: true,
        approval_status: "pending", completion_criteria: ["完成历史重写并验证"],
    });
    const approvedPlan = JSON.parse(JSON.stringify(plan));
    approvedPlan.version = 2;
    const approvedItem = approvedPlan.tasks[0].items.at(-1);
    approvedItem.scope = "in_scope";
    approvedItem.status = "pending";
    approvedItem.blocker = "";
    approvedItem.blocker_kind = "";
    approvedItem.approval_status = "approved";
    const detail = {
        run: {
            run_id: "run-one", status: "waiting_user",
            last_error: "有事项等待人工批准后执行。", policy: {},
        },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/items/item-rewrite/approve", (_, options) => ({
            ok: true, plan: approvedPlan, request: JSON.parse(options.body),
        })],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /执行远程 dev 历史重写/);
    assert.match(rendered, /待批准/);
    assert.match(rendered, /判断依据：系统校验/);
    assert.doesNotMatch(rendered, /判断依据：原文证据/);
    assert.match(rendered, /data-plan-action="approve"[^>]*data-item-id="item-rewrite"/);

    await clickPlanAction(h, "approve", "item-rewrite");
    assert.equal(h.elements.get("#next-step-plan-form").hidden, false);
    assert.equal(h.elements.get("#next-step-plan-risk-row").hidden, false);
    assert.match(h.elements.get("#next-step-plan-form-label").textContent, /执行远程 dev 历史重写/);
    await submitPlanForm(h, "仅重写 dev 分支并强制推送 origin/dev；先备份仓库");
    assert.equal(
        h.requests("/api/orchestrator/items/item-rewrite/approve").length,
        0,
    );
    assert.match(h.elements.get("#next-step-plan-form-error").textContent, /不可逆影响/);
    h.elements.get("#next-step-plan-risk").checked = true;
    await submitPlanForm(h, "仅重写 dev 分支并强制推送 origin/dev；先备份仓库");
    const request = h.requests("/api/orchestrator/items/item-rewrite/approve").at(-1);
    assert.deepEqual(JSON.parse(request.body), {
        run_id: "run-one",
        reason: "仅重写 dev 分支并强制推送 origin/dev；先备份仓库",
        risk_acknowledged: true,
    });
    assert.equal(
        h.requests("/api/next-step/plan").filter((entry) => entry.method === "POST").length,
        0,
    );
    assert.match(h.elements.get("#next-step-plan-content").innerHTML, /已批准/);
});

test("stale-stage high-risk item is converted to a follow-up task before approval", async () => {
    const plan = planningFixture();
    const oldTask = plan.tasks[0];
    oldTask.stage = "verification";
    oldTask.stage_status = "completed";
    oldTask.items = oldTask.items.filter((item) => item.id === "item-a");
    oldTask.items[0].status = "completed";
    oldTask.items[0].stage = "verification";
    oldTask.items[0].completion_evidence = "验收通过";
    oldTask.items.push({
        id: "item-rewrite", key: "rewrite", title: "执行远程 dev 历史重写",
        kind: "work", scope: "suggested", status: "blocked", order: 1,
        stage: "implementation", actions: ["rewrite", "push"], depends_on: [],
        blocker: "等待用户明确授权", blocker_kind: "approval",
        requires_approval: true, approval_status: "pending",
    });
    const followUp = planningFixture(2);
    followUp.active_task_id = "task-follow-up";
    followUp.tasks[0].task_status = "archived";
    followUp.tasks.push({
        id: "task-follow-up", goal: "执行远程 dev 历史重写",
        task_status: "active", stage: "implementation", stage_status: "in_progress",
        stage_entry: { stage: "implementation", approved: true },
        items: [{
            id: "item-follow-up", key: "rewrite", title: "执行远程 dev 历史重写",
            kind: "work", scope: "suggested", status: "blocked", order: 0,
            stage: "implementation", actions: ["rewrite", "push"], depends_on: [],
            blocker: "等待用户明确授权", blocker_kind: "approval",
            requires_approval: true, approval_status: "pending",
        }],
    });
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["POST /api/next-step/plan", () => ({ ok: true, plan: followUp })],
    ] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /阶段已过/);
    assert.match(rendered, /data-plan-action="extract_task"[^>]*data-item-id="item-rewrite"/);
    assert.doesNotMatch(rendered, /data-plan-action="approve"[^>]*data-item-id="item-rewrite"/);

    await clickPlanAction(h, "extract_task", "item-rewrite");

    const request = h.requests("/api/next-step/plan")
        .filter((entry) => entry.method === "POST").at(-1);
    assert.equal(JSON.parse(request.body).action, "extract_task");
    assert.match(h.elements.get("#next-step-plan-content").innerHTML, /批准执行/);
});

test("manual acceptance uses the active run endpoint instead of rewriting the plan directly", async () => {
    const plan = planningFixture();
    plan.tasks[0].items[1].status = "awaiting_acceptance";
    const completedPlan = planningFixture(2);
    completedPlan.tasks[0].items[1].status = "completed";
    completedPlan.tasks[0].items[1].completion_evidence = "用户核对结果后确认验收。";
    const detail = {
        run: { run_id: "run-one", status: "running", policy: {} },
        task: plan.tasks[0], attempts: [], worktrees: [], events: [], plan_error: "",
    };
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ["GET /api/orchestrator/runs/run-one", () => detail],
        ["POST /api/orchestrator/items/item-b/complete", (_, options) => ({
            ok: true, source: "codex", session_id: "session-one",
            plan: completedPlan, request: JSON.parse(options.body),
        })],
    ] });
    h.run(`window.localStorage.setItem(
        "prompt-sidecar-orchestrator-run:local:codex:session-one", "run-one"
    )`);
    await h.run("loadOrchestratorRun({ quiet: true })");

    await clickPlanAction(h, "complete", "item-b");
    await submitPlanForm(h, "用户核对结果后确认验收。");

    const request = h.requests("/api/orchestrator/items/item-b/complete").at(-1);
    assert.deepEqual(JSON.parse(request.body), {
        run_id: "run-one", evidence: "用户核对结果后确认验收。",
    });
    assert.equal(h.requests("/api/next-step/plan")
        .filter((entry) => entry.method === "POST").length, 0);
    assert.match(h.elements.get("#next-step-plan-content").innerHTML, /验收通过/);
});

test("plan completion form exposes and submits an optional commit", async () => {
    const h = await planningHarness();
    const updated = planningFixture(2);
    updated.tasks[0].items[1].status = "completed";
    h.routes.set("POST /api/next-step/plan", () => ({ ok: true, plan: updated }));
    await clickPlanAction(h, "complete", "item-b");
    assert.equal(h.elements.get("#next-step-plan-commit-row").hidden, false);
    h.elements.get("#next-step-plan-note").value = "已核对目标提交";
    h.elements.get("#next-step-plan-commit").value = " abc1234 ";
    await h.elements.get("#next-step-plan-form").dispatchEvent({
        type: "submit", preventDefault() {},
    });
    const request = h.requests("/api/next-step/plan").find((r) => r.method === "POST");
    assert.deepEqual(JSON.parse(request.body), {
        source: "codex", session_id: "session-one", version: 1, task_id: "task-one",
        action: "complete", item_id: "item-b", evidence: "已核对目标提交", commit: "abc1234",
    });
    assert.equal(h.elements.get("#next-step-plan-form").hidden, true);
});

test("plan refuses non-pending and unfinished dependencies", async () => {
    const h = await planningHarness();
    await h.run('analyzeNextStep({ itemId: "item-a" })');
    await h.run('analyzeNextStep({ itemId: "item-c" })');
    assert.equal(h.requests("/api/next-step").length, 0);
    assert.equal(h.requests("/api/send").length, 0);
});

test("plan changes expire old drafts without overwriting the original input", async () => {
    const h = await planningHarness();
    h.elements.get("#draft").value = "原文";
    h.routes.set("POST /api/next-step", () => nextStepResponse({ plan: planningFixture() }));
    await h.run('analyzeNextStep({ itemId: "item-b" })');
    h.routes.set("GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture(2) }));
    await h.run("loadNextStepPlan()");
    assert.equal(h.elements.get("#draft").value, "原文");
    assert.equal(h.elements.get("#result").value, "继续验证");
    assert.equal(h.elements.get("#send-button").disabled, true);
    assert.match(h.elements.get("#next-step-status").textContent, /过期|重新分析/);
});

async function clickPlanAction(h, action, itemId) {
    const button = { disabled: false, dataset: { planAction: action, itemId } };
    await h.elements.get("#next-step-plan-content").dispatchEvent({
        type: "click", target: { closest: () => button },
    });
}

async function submitPlanForm(h, note) {
    h.elements.get("#next-step-plan-note").value = note;
    await h.elements.get("#next-step-plan-form").dispatchEvent({
        type: "submit", preventDefault() {},
    });
}

for (const action of ["defer", "cancel", "supersede", "complete"]) {
    test(`plan ${action} uses an inline required note and the profile-scoped version`, async () => {
        const h = await planningHarness({ search: "?source=codex&session_id=session-one&user=alice" });
        const updated = planningFixture(2);
        updated.tasks[0].items[1].status = {
            defer: "deferred", cancel: "cancelled", supersede: "superseded", complete: "completed",
        }[action];
        h.routes.set("POST /api/next-step/plan", () => ({ ok: true, plan: updated }));
        await clickPlanAction(h, action, "item-b");
        assert.equal(h.elements.get("#next-step-plan-form").hidden, false);
        assert.equal(h.elements.get("#next-step-plan-commit-row").hidden, action !== "complete");
        await submitPlanForm(h, "  ");
        assert.equal(h.requests("/api/next-step/plan").filter((r) => r.method === "POST").length, 0);
        assert.match(h.elements.get("#next-step-plan-form-error").textContent, /请填写/);
        await submitPlanForm(h, "  已核对原文  ");
        const request = h.requests("/api/next-step/plan").find((r) => r.method === "POST");
        assert.deepEqual(JSON.parse(request.body), {
            source: "codex", session_id: "session-one", version: 1, task_id: "task-one",
            action, item_id: "item-b", [action === "complete" ? "evidence" : "reason"]: "已核对原文",
        });
        assert.equal(request.url.searchParams.get("user"), "alice");
        assert.equal(request.headers["X-Prompt-Sidecar-User"], "alice");
        assert.equal(h.elements.get("#next-step-plan-form").hidden, true);
        assert.equal(h.run("nextStepPlan.version"), 2);
        assert.equal(h.requests("/api/send").length, 0);
    });
}

test("plan reorder honors canonical server order and posts swapped displayed IDs", async () => {
    const initial = planningFixture();
    initial.tasks[0].items.reverse(); // Deliberately conflicts with numeric order values.
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan: initial })],
    ] });
    let rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.ok(rendered.indexOf('data-plan-item="item-c"') < rendered.indexOf('data-plan-item="item-b"'));
    h.routes.set("POST /api/next-step/plan", () => ({ ok: true, plan: planningFixture(2) }));
    await clickPlanAction(h, "down", "item-c");
    const request = h.requests("/api/next-step/plan").find((r) => r.method === "POST");
    assert.deepEqual(JSON.parse(request.body).order, ["item-b", "item-c", "item-a"]);
    rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.ok(rendered.indexOf('data-plan-item="item-b"') < rendered.indexOf('data-plan-item="item-c"'));
});

test("plan task selection activates saved tasks without generating or sending", async () => {
    const h = await planningHarness();
    h.routes.set("POST /api/next-step/plan", (_, options) => {
        const plan = planningFixture(2);
        plan.active_task_id = JSON.parse(options.body).task_id;
        return { ok: true, plan };
    });
    await h.elements.get("#next-step-plan-content").dispatchEvent({
        type: "change", target: { matches: () => true, value: "task-old" },
    });
    assert.equal(h.run("nextStepPlan.active_task_id"), "task-old");
    assert.equal(h.run("nextStepPlan.tasks.length"), 2);
    const request = h.requests("/api/next-step/plan").find((r) => r.method === "POST");
    assert.equal(JSON.parse(request.body).action, "activate");
    assert.equal(h.requests("/api/next-step").length, 0);
    assert.equal(h.requests("/api/send").length, 0);
});

for (const operation of ["read", "mutation", "analysis"]) {
    test(`late plan ${operation} cannot pollute another session or the same session after returning`, async () => {
        const h = await planningHarness();
        const late = deferred();
        let request;
        if (operation === "read") {
            h.routes.set("GET /api/next-step/plan", () => late.promise);
            request = h.run("loadNextStepPlan()");
        } else if (operation === "mutation") {
            h.routes.set("POST /api/next-step/plan", () => late.promise);
            request = h.run('mutateNextStepPlan("resume", {item_id:"item-b"})');
        } else {
            h.routes.set("POST /api/next-step", () => late.promise);
            request = h.run('analyzeNextStep({itemId:"item-b"})');
        }
        h.routes.set("GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture(9) }));
        await h.run('loadContext("session-two", "codex")');
        await h.run('loadContext("session-one", "codex")');
        late.resolve(operation === "analysis" ? nextStepResponse({ plan: planningFixture(2) })
            : { ok: true, plan: planningFixture(2) });
        await request;
        assert.equal(h.run("nextStepPlan.version"), 9);
        assert.equal(h.run("nextStepPlanBusy"), null);
        assert.equal(h.requests("/api/send").length, 0);
    });
}

test("plan 409 refreshes once, expires the draft and never retries the mutation", async () => {
    const h = await planningHarness();
    h.routes.set("POST /api/next-step", () => nextStepResponse({ plan: planningFixture() }));
    await h.run('analyzeNextStep({itemId:"item-b"})');
    h.routes.set("POST /api/next-step/plan", () => ({
        httpStatus: 409, body: { error: "冲突", error_code: "plan_conflict" },
    }));
    h.routes.set("GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture(3) }));
    await clickPlanAction(h, "defer", "item-b");
    await submitPlanForm(h, "改天处理");
    assert.equal(h.run("nextStepPlan.version"), 3);
    assert.match(h.elements.get("#next-step-plan-status").textContent, /版本冲突，已刷新/);
    assert.equal(h.elements.get("#send-button").disabled, true);
    assert.equal(h.elements.get("#result").value, "继续验证");
    assert.equal(h.requests("/api/next-step/plan").filter((r) => r.method === "POST").length, 1);
    assert.equal(h.requests("/api/send").length, 0);
});

test("plan GET failure and session mismatch preserve the plan and both text fields", async () => {
    const h = await planningHarness();
    h.elements.get("#draft").value = "左侧原文";
    h.run('setResult("已有结果")');
    for (const response of [
        { httpStatus: 404, body: { error: "接口不可用" } },
        { ok: true, source: "codex", session_id: "wrong", plan: planningFixture(99) },
    ]) {
        h.routes.set("GET /api/next-step/plan", () => response);
        await h.run("loadNextStepPlan()");
        assert.match(h.elements.get("#next-step-plan-status").textContent, /计划读取失败/);
        assert.equal(h.run("nextStepPlan.version"), 1);
        assert.equal(h.elements.get("#draft").value, "左侧原文");
        assert.equal(h.elements.get("#result").value, "已有结果");
    }
});

test("plan refresh is read-only and unsupported sources never request it", async () => {
    const h = await planningHarness();
    await h.run('loadContext("session-one", "codex")');
    assert.equal(h.requests("/api/next-step/plan").length, 2);
    await h.run('loadContext("claude-one", "claude-code")');
    assert.equal(h.requests("/api/next-step/plan").length, 2);
    assert.equal(h.elements.get("#next-step-plan").hidden, true);
    assert.equal(h.requests("/api/next-step").length, 0);
    assert.equal(h.requests("/api/send").length, 0);
});

test("profile changes reset direction, plan, drafts and discard late reads", async () => {
    const h = await planningHarness();
    const late = deferred();
    h.elements.get("#next-step-use-direction").checked = true;
    h.routes.set("GET /api/next-step/plan", () => late.promise);
    const request = h.run("loadNextStepPlan()");
    h.routes.set("GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture(8) }));
    h.elements.get("#prompt-config-user").value = "bob";
    await h.run("switchPromptUser()");
    late.resolve({ ok: true, plan: planningFixture(2) });
    await request;
    assert.equal(h.run("nextStepPlan.version"), 8);
    assert.equal(h.elements.get("#next-step-use-direction").checked, false);
    assert.equal(h.requests("/api/next-step/plan").at(-1).url.searchParams.get("user"), "bob");
});

test("empty saved plans keep legacy unstructured analysis sendable", async () => {
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true,
            plan: { version: 0, active_task_id: "", tasks: [] } })],
    ] });
    h.routes.set("POST /api/next-step", () => nextStepResponse());
    await h.click("#next-step-analyze");
    assert.equal(h.elements.get("#send-button").disabled, false);
    assert.equal(h.requests("/api/send").length, 0);
});

test("analysis exposes escaped context warnings and profile-scoped delivery stops at started", async () => {
    const h = await planningHarness({ search: "?source=codex&session_id=session-one&user=alice" });
    h.routes.set("POST /api/next-step", () => nextStepResponse({
        plan: planningFixture(), context_warnings: ["历史已截断 <history>"],
    }));
    h.routes.set("POST /api/send", () => ({ ok: true, delivery_status: "queued", delivery_id: "delivery" }));
    const delivered = planningFixture(2);
    delivered.tasks[0].items[1].status = "in_progress";
    h.routes.set("GET /api/next-step/delivery", () => ({
        ok: true, delivery_status: "started", plan: delivered,
    }));
    await h.run('analyzeNextStep({itemId:"item-b"})');
    assert.match(h.elements.get("#next-step-basis").innerHTML, /历史已截断 &lt;history&gt;/);
    assert.equal(h.requests("/api/send").length, 0);
    await h.click("#send-button");
    await advanceNextStepPoll(h);
    for (const pathname of ["/api/send", "/api/next-step/delivery"]) {
        const request = h.requests(pathname)[0];
        assert.equal(request.url.searchParams.get("user"), "alice");
        assert.equal(request.headers["X-Prompt-Sidecar-User"], "alice");
    }
    assert.equal(h.run("nextStepPlan.version"), 2);
    assert.equal(h.elements.get("#next-step-check-result").hidden, false);
    assert.match(h.elements.get("#next-step-status").textContent, /核对结果后验收/);
    assert.equal(h.requests("/api/next-step").length, 1);
    assert.equal([...h.timers.values()].filter((timer) => timer.delay === 2000).length, 0);
    await h.click("#next-step-check-result");
    assert.equal(h.requests("/api/next-step").length, 2);
    assert.equal(h.requests("/api/send").length, 1);
});

test("persisted started deliveries restore the result-check action without polling the model", async () => {
    const plan = planningFixture();
    plan.deliveries = [{ delivery_id: "d", delivery_status: "started", task_id: "task-one",
        item_id: "item-b", started_turn_id: "turn-two" }];
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, source: "codex", session_id: "session-one", plan })],
    ] });
    assert.equal(h.elements.get("#next-step-check-result").hidden, false);
    assert.match(h.elements.get("#next-step-plan-content").innerHTML, /turn-two/);
    assert.equal(h.requests("/api/next-step").length, 0);
    assert.equal(h.requests("/api/next-step/delivery").length, 0);
    assert.equal(h.requests("/api/send").length, 0);
});

test("eligibility honors blockers and in-progress work while independent acceptance can wait", async () => {
    const h = await planningHarness();
    h.run('nextStepPlan.tasks[0].items[0].status = "awaiting_acceptance"');
    h.run('nextStepPlan.tasks[0].items[1].depends_on = []');
    assert.equal(h.run("nextStepItemReady(activeNextStepTask(), activeNextStepTask().items[1])"), true);
    h.run('nextStepPlan.tasks[0].items[1].blocker = "外部依赖"');
    assert.equal(h.run("nextStepItemReady(activeNextStepTask(), activeNextStepTask().items[1])"), false);
    h.run('nextStepPlan.tasks[0].items[1].blocker = ""');
    h.run('nextStepPlan.tasks[0].items[0].status = "in_progress"');
    assert.equal(h.run("nextStepItemReady(activeNextStepTask(), activeNextStepTask().items[1])"), false);
    h.run('nextStepPlan.tasks[0].items[1].authorized_by = "user"; renderNextStepPlan()');
    assert.match(h.elements.get("#next-step-plan-content").innerHTML, /当前选择/);
    assert.doesNotMatch(h.elements.get("#next-step-plan-content").innerHTML, /待授权/);
});

for (const [status, action] of [["blocked", "complete"], ["deferred", "complete"],
    ["completed", "complete"], ["in_progress", "defer"], ["awaiting_acceptance", "defer"]]) {
    test(`plan hides unsupported ${action} for ${status}`, async () => {
        const h = await planningHarness();
        h.run(`nextStepPlan.tasks[0].items[1].status = ${JSON.stringify(status)}; renderNextStepPlan()`);
        const rendered = h.elements.get("#next-step-plan-content").innerHTML;
        const start = rendered.indexOf('data-plan-item="item-b"');
        const row = rendered.slice(start, rendered.indexOf('</li>', start));
        assert.doesNotMatch(row, new RegExp(`data-plan-action="${action}"`));
        await clickPlanAction(h, action, "item-b");
        assert.equal(h.elements.get("#next-step-plan-form").hidden, true);
    });
}

for (const endpoint of ["/api/next-step", "/api/send"]) {
    test(`${endpoint} plan conflict refreshes without resending or replacing the draft`, async () => {
        const h = await planningHarness();
        h.elements.get("#draft").value = "原文";
        h.routes.set("POST /api/next-step", () => nextStepResponse({ plan: planningFixture() }));
        await h.run('analyzeNextStep({itemId:"item-b"})');
        h.routes.set(`POST ${endpoint}`, () => ({
            httpStatus: 409, body: { error: "冲突", error_code: "plan_conflict" },
        }));
        h.routes.set("GET /api/next-step/plan", () => ({ ok: true, plan: planningFixture(3) }));
        await h.click(endpoint === "/api/send" ? "#send-button" : "#next-step-analyze");
        assert.equal(h.run("nextStepPlan.version"), 3);
        assert.equal(h.elements.get("#result").value, "继续验证");
        assert.equal(h.elements.get("#draft").value, "原文");
        assert.equal(h.elements.get("#send-button").disabled, true);
        assert.equal(h.requests("/api/send").length, endpoint === "/api/send" ? 1 : 0);
    });
}

test("plan resume persists and new-session retrieval does not retain previous direction", async () => {
    const plan = planningFixture();
    plan.tasks[0].items[1].status = "deferred";
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan })],
    ] });
    h.routes.set("POST /api/next-step/plan", () => ({ ok: true, plan: planningFixture(2) }));
    await clickPlanAction(h, "resume", "item-b");
    const request = h.requests("/api/next-step/plan").find((r) => r.method === "POST");
    assert.equal(JSON.parse(request.body).action, "resume");
    assert.equal(h.run('nextStepPlan.tasks[0].items[1].status'), "pending");
    h.elements.get("#next-step-use-direction").checked = true;
    await h.run('loadContext("session-two", "codex")');
    assert.equal(h.elements.get("#next-step-use-direction").checked, false);
});

test("an older plan GET cannot overwrite a newer analysis plan", async () => {
    const h = await planningHarness();
    const late = deferred();
    h.routes.set("GET /api/next-step/plan", () => late.promise);
    const read = h.run("loadNextStepPlan()");
    h.routes.set("POST /api/next-step", () => nextStepResponse({ plan: planningFixture(5) }));
    await h.run('analyzeNextStep({itemId:"item-b"})');
    late.resolve({ ok: true, plan: planningFixture(1) });
    await read;
    assert.equal(h.run("nextStepPlan.version"), 5);
    assert.equal(h.elements.get("#send-button").disabled, false);
});

test("ordinary send also carries the prompt user", async () => {
    const h = await harness({ search: "?source=codex&session_id=session-one&user=bob" });
    h.run('setResult("手写结果")');
    h.routes.set("POST /api/send", () => ({ ok: true }));
    await h.click("#send-button");
    const request = h.requests("/api/send")[0];
    assert.equal(request.url.searchParams.get("user"), "bob");
    assert.equal(request.headers["X-Prompt-Sidecar-User"], "bob");
});

for (const [stage, label] of [["analysis", "分析"], ["design", "设计"],
    ["pre_implementation_verification", "实施前验证"],
    ["implementation", "实施"], ["verification", "实施后验证"]]) {
    test(`plan localizes ${stage} and known owners`, async () => {
        const plan = planningFixture();
        plan.tasks[0].stage = stage;
        plan.tasks[0].items[0].stage = stage;
        plan.tasks[0].items[0].owner = "user";
        plan.tasks[0].items[1].owner = "agent";
        const h = await planningHarness({ extraRoutes: [
            ["GET /api/next-step/plan", () => ({ ok: true, plan })],
        ] });
        const rendered = h.elements.get("#next-step-plan-content").innerHTML;
        assert.match(rendered, new RegExp(`阶段：${label}`));
        assert.match(rendered, /负责人：用户/);
        assert.match(rendered, /负责人：Agent/);
    });
}

test("plan renders the native SVG graph with stage, blocker and revision nodes", async () => {
    const h = await planningHarness();
    h.run(`nextStepPlan.graph = {
        version: 1, task_id: "task-one", plan_revision: 2,
        lanes: [
            {id: "analysis", state: "completed", item_ids: ["item:one"]},
            {id: "design", state: "in_progress", item_ids: ["item:two"]},
            {id: "implementation", state: "future", item_ids: []},
            {id: "verification", state: "future", item_ids: []}
        ],
        nodes: [
            {id: "start", type: "start", label: "开始", state: "start"},
            {id: "stage:analysis", type: "stage", label: "分析", stage: "analysis", state: "completed"},
            {id: "gate:analysis", type: "gate", label: "闸门", stage: "analysis", state: "approved"},
            {id: "item:one", type: "item", item_id: "one", label: "已完成事项",
                stage: "analysis", scope: "in_scope", status: "completed", state: "terminal",
                added_plan_revision: 1, last_plan_revision: 1},
            {id: "stage:design", type: "stage", label: "设计", stage: "design", state: "in_progress"},
            {id: "gate:design", type: "gate", label: "闸门", stage: "design", state: "pending"},
            {id: "item:two", type: "item", item_id: "two", label: "补充设计",
                stage: "design", scope: "in_scope", status: "blocked", state: "blocked",
                blocker: "需要人工批准", added_plan_revision: 2, last_plan_revision: 2},
            {id: "stage:implementation", type: "stage", label: "实施",
                stage: "implementation", state: "future"},
            {id: "gate:implementation", type: "gate", label: "闸门",
                stage: "implementation", state: "pending"},
            {id: "stage:verification", type: "stage", label: "验证",
                stage: "verification", state: "future"},
            {id: "gate:verification", type: "gate", label: "闸门",
                stage: "verification", state: "pending"},
            {id: "end", type: "end", label: "结束", state: "end"}
        ],
        edges: [
            {id: "edge:item:one:item:two:depends_on", type: "depends_on",
                from: "item:one", to: "item:two", state: "completed"}
        ],
        meta: {ready_item_ids: [], revisions: [{}, {}]}
    }; renderNextStepPlan();`);
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /plan-graph-svg/);
    assert.match(rendered, /data-node-id="start"/);
    assert.match(rendered, /data-node-id="item:two"/);
    assert.match(rendered, /需要人工批准/);
    assert.match(rendered, /R2/);
});

test("empty plan has a simple analyze-first message", async () => {
    const h = await planningHarness({ extraRoutes: [
        ["GET /api/next-step/plan", () => ({ ok: true, plan: { version: 0, tasks: [] } })],
    ] });
    const rendered = h.elements.get("#next-step-plan-content").innerHTML;
    assert.match(rendered, /尚未建立计划，点击分析下一步/);
    assert.doesNotMatch(rendered, /请选择任务|验收/);
});
