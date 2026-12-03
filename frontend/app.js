const state = {
    mode: "quick",
    modeSelectedManually: false,
    outputStyle: "concise",
    outputStyleSelectedManually: false,
    outputStructure: "结论,变更,验证,限制,下一步",
    outputStructureSelectedManually: false,
    result: "",
    draftAnalysis: null,
    draftAnalysisDraft: "",
    context: "",
    sessionId: "",
    source: "",
    sendMode: "",
    sessions: [],
    bridges: {},
    configReady: false,
    health: {},
    selectedBridgeSource: "",
    model: "",
    codexModelProvider: "",
    polishModelPreference: loadStoredPolishModelPreference(),
    polishModelCatalog: null,
    polishProviderModels: [],
    polishModelDraft: null,
    sessionModel: "",
    sessionModelSource: "",
    sessionModelTimestamp: "",
    effectiveModel: "",
    effectiveModelSource: "",
    sessionCwd: "",
    newSessionModels: [],
    newSessionDefaultModelId: "",
    newSessionModelsStatus: "idle",
    newSessionModelsError: "",
    newSessionBusy: false,
    newSessionProject: null,
    sessionsLoading: false,
    sessionSourceFilter: "all",
    busy: false,
    sending: false,
    connector: {
        status: "checking",
        version: "",
        apiBase: "",
    },
    promptConfig: null,
    projectEnabled: false,
    projectSuggestion: "",
    contextPacket: null,
    contextOverview: null,
    contextOverviewStatus: "idle",
    contextOverviewError: "",
    contextLoadError: "",
    contextOverviewRefreshing: false,
    contextOverviewCacheHit: false,
    contextOverviewTab: "evidence",
    activeProjectConfig: null,
    projectSkillOverview: null,
    projectSkillStatus: "idle",
    projectSkillError: "",
    projectFingerprint: "",
    projectPreview: null,
    projectBaseline: "",
    targetCwd: "",
    promptConfigDraft: null,
    promptConfigBaseline: "",
    promptConfigStatus: "idle",
    promptConfigError: "",
    promptUser: "local",
    installStatus: null,
    discovery: null,
    fallbackContext: storageGet("prompt-sidecar-fallback-context"),
    onboardingBusy: false,
};

const SessionModelApi = globalThis.PromptSidecarSessionModel;
const SettingsModelApi = globalThis.PromptSidecarSettingsModel;
const PlanModelApi = globalThis.PromptSidecarPlanModel;
const PlanGraphApi = globalThis.PromptSidecarPlanGraph;
if (!SessionModelApi || !SettingsModelApi || !PlanModelApi || !PlanGraphApi) {
    throw new Error("Prompt Sidecar frontend modules failed to load");
}
const sessionModel = new SessionModelApi.SessionModel(state.sessions);
const settingsModel = new SettingsModelApi.SettingsModel();

const $ = (selector) => document.querySelector(selector);
const draftEl = $("#draft");
const draftUndoButton = $("#draft-undo");
const draftRedoButton = $("#draft-redo");
const resultEl = $("#result");
const draftAnalysisEl = $("#draft-analysis");
const draftAnalysisSummary = $("#draft-analysis-summary");
const draftAnalysisBody = $("#draft-analysis-body");
const contextPreview = $("#context-preview");
const contextPreviewDetails = $("#context-overview-details");
const contextOverviewSummaryEl = $("#context-overview-summary");
const contextMeta = $("#context-meta");
const contextOverviewStatusEl = $("#context-overview-status");
const contextOverviewDialogueEl = $("#context-overview-dialogue");
const contextOverviewProjectEl = $("#context-overview-project");
const contextOverviewMemoryEl = $("#context-overview-memory");
const contextOverviewSkillsEl = $("#context-overview-skills");
const contextOverviewValidationEl = $("#context-overview-validation");
const contextOverviewRuntimeEl = $("#context-overview-runtime");
const contextOverviewRulesEl = $("#context-overview-rules");
const contextOverviewBasisEl = $("#context-overview-basis");
const polishButton = $("#polish-button");
const sendButton = $("#send-button");
const copyButton = $("#copy-button");
const restoreButton = $("#restore-button");
const repolishButton = $("#repolish-button");
const loadingOverlay = $("#loading-overlay");
const emptyState = $("#empty-state");
const statusBadge = $("#status-badge");
const connectorStatus = $("#connector-status");
const onboardingModal = $("#onboarding-modal");
const installStatusEl = $("#install-status");
const installMessageEl = $("#install-message");
const installerDownload = $("#installer-download");
const installerCommandEl = $("#installer-command");
const discoveryList = $("#agent-discovery-list");
const manualSourceEl = $("#manual-source");
const manualHomeEl = $("#manual-home");
const fallbackContextEl = $("#fallback-context");
const onboardingSummary = $("#onboarding-summary");
const bindingSummary = $("#binding-summary");
const bindingNote = $("#binding-note");
const followLatestSessionButton = $("#follow-latest-session");
const newSessionControls = $("#new-session-controls");
const newSessionModelSelect = $("#new-session-model");
const newSessionButton = $("#new-session-button");
const sessionModal = $("#session-modal");
const sessionList = $("#session-list");
const sessionProjectConfig = $("#session-project-config");
const sessionFilter = $("#session-filter");
const sessionPlatforms = $("#session-platforms");
const settingsModal = $("#settings-modal");
const settingsBody = $("#settings-body");
const promptSettingsModal = $("#prompt-settings-modal");
const promptDiscardModal = $("#prompt-discard-modal");
const promptTemplateEl = $("#prompt-template");
const promptPreferencesEl = $("#prompt-preferences");
const promptPreviewEl = $("#prompt-config-preview");
const promptConfigStatusEl = $("#prompt-config-status");
const promptConfigRetry = $("#prompt-config-retry");
const promptConfigOrigin = $("#prompt-config-origin");
const promptUserEl = $("#prompt-config-user");
const bridgeStatus = $("#bridge-status");
const sendModeRow = $("#send-mode-row");
const sendModeGroup = $("#send-mode-group");
const sendModeHint = $("#send-mode-hint");
const sendEffectiveModel = $("#send-effective-model");
const sendFeedback = $("#send-feedback");
const targetModelLabel = $("#target-model-label");
const polishModelModal = $("#polish-model-modal");
const polishModelLabel = $("#model-label");
const polishFollowModelEl = $("#polish-follow-model");
const polishFollowProviderEl = $("#polish-follow-provider");
const polishProviderSelect = $("#polish-provider-select");
const polishModelSearch = $("#polish-model-search");
const polishModelList = $("#polish-model-list");
const polishModelIdInput = $("#polish-model-id");
const polishModelStatusEl = $("#polish-model-status");
const nextStep = {
    analyze: $("#next-step-analyze"),
    panel: $("#next-step-panel"),
    status: $("#next-step-status"),
    details: $("#next-step-details"),
    basis: $("#next-step-basis"),
    questions: $("#next-step-questions"),
    resultShell: $("#result-shell"),
    autoCopyRow: $("#auto-copy-row"),
    answer: $("#next-step-answer"),
    directionRow: $("#next-step-direction-row"),
    useDirection: $("#next-step-use-direction"),
    selected: $("#next-step-selected"),
    checkResult: $("#next-step-check-result"),
    plan: $("#next-step-plan"),
    planStatus: $("#next-step-plan-status"),
    planContent: $("#next-step-plan-content"),
    planTask: $("#next-step-plan-task"),
    planGraph: $("#next-step-plan-graph"),
    planGraphScroll: $("#next-step-plan-graph-scroll"),
    planItems: $("#next-step-plan-items"),
    planRefresh: $("#next-step-plan-refresh"),
    planForm: $("#next-step-plan-form"),
    planFormLabel: $("#next-step-plan-form-label"),
    planNote: $("#next-step-plan-note"),
    planCommitRow: $("#next-step-plan-commit-row"),
    planCommit: $("#next-step-plan-commit"),
    planRiskRow: $("#next-step-plan-risk-row"),
    planRisk: $("#next-step-plan-risk"),
    planFormError: $("#next-step-plan-form-error"),
    planSubmit: $("#next-step-plan-submit"),
    planDismiss: $("#next-step-plan-dismiss"),
    orchestratorPanel: $("#orchestrator-panel"),
    orchestratorStatus: $("#orchestrator-status"),
    orchestratorMessage: $("#orchestrator-message"),
    orchestratorSummary: $("#orchestrator-summary"),
    orchestratorAutoAcceptL1: $("#orchestrator-auto-accept-l1"),
    orchestratorStagePlanning: $("#orchestrator-stage-planning"),
    orchestratorIsolatedWorktrees: $("#orchestrator-isolated-worktrees"),
    orchestratorStart: $("#orchestrator-start"),
    orchestratorPause: $("#orchestrator-pause"),
    orchestratorResume: $("#orchestrator-resume"),
    orchestratorRecover: $("#orchestrator-recover"),
    orchestratorStageApprove: $("#orchestrator-stage-approve"),
    orchestratorStageReject: $("#orchestrator-stage-reject"),
    orchestratorStageRetry: $("#orchestrator-stage-retry"),
    orchestratorCancel: $("#orchestrator-cancel"),
    orchestratorRefresh: $("#orchestrator-refresh"),
    columnEmpty: $("#next-step-column-empty"),
    railCount: $("#plan-rail-count"),
};
const layoutUi = {
    workspace: $("#workspace"),
    draftColumn: $("#draft-column"),
    draftRail: $("#draft-rail"),
    draftCollapse: $("#draft-collapse"),
    draftExpand: $("#draft-expand"),
    draftRailCount: $("#draft-rail-count"),
    planColumn: $("#next-step-column"),
    planRail: $("#plan-rail"),
    planCollapse: $("#plan-collapse"),
    planExpand: $("#plan-expand"),
};
const layoutStorageKeys = {
    draft: "prompt-sidecar-layout-draft-collapsed",
    plan: "prompt-sidecar-layout-plan-collapsed",
};
let nextStepAnalysis = null;
let nextStepPlan = null;
let nextStepPlanMessage = "";
let nextStepPlanGeneration = 0;
let nextStepPlanBinding = 0;
let nextStepPlanAttempted = false;
let nextStepPlanBusy = null;
let nextStepPlanAction = null;
let nextStepArchiveOpen = false;
let nextStepGraphMarkup = "";
let orchestratorRun = null;
let orchestratorBinding = 0;
let orchestratorTimer = null;
let orchestratorBusy = false;
let orchestratorMessage = "";
let orchestratorRetryItemId = "";
let skillRecommendationEntries = [];
const toast = $("#toast");
let toastTimer = null;
let contextLoadGeneration = 0;
let contextOverviewGeneration = 0;
let bindingGeneration = 0;
let polishRequestGeneration = 0;
let draftAnalysisGeneration = 0;
let bridgeStatusGeneration = 0;
let projectSuggestionGeneration = 0;
let projectSkillGeneration = 0;
let contextOverviewTimer = null;
let projectSkillTimer = null;
let bridgeConfigRenderPending = false;
const contextOverviewCache = new Map();
const CONTEXT_OVERVIEW_CACHE_MAX_ENTRIES = 24;
const CONTEXT_OVERVIEW_CACHE_TTL_MS = 10 * 60 * 1000;

function contextOverviewCacheGet(key) {
    const entry = contextOverviewCache.get(key);
    if (!entry) return null;
    const storedAt = Number(entry.stored_at);
    if (!Number.isFinite(storedAt) || Date.now() - storedAt >= CONTEXT_OVERVIEW_CACHE_TTL_MS) {
        contextOverviewCache.delete(key);
        return null;
    }
    contextOverviewCache.delete(key);
    contextOverviewCache.set(key, entry);
    return entry;
}

function contextOverviewCacheStore(key, value) {
    contextOverviewCache.delete(key);
    contextOverviewCache.set(key, {
        ...value,
        stored_at: Date.now(),
    });
    while (contextOverviewCache.size > CONTEXT_OVERVIEW_CACHE_MAX_ENTRIES) {
        contextOverviewCache.delete(contextOverviewCache.keys().next().value);
    }
}

const SOURCE_LABELS = {
    codex: "Codex",
    claude: "Claude CLI",
    claude_desktop: "Claude 桌面 App",
    openclaw: "OpenClaw",
    openhands: "OpenHands",
    cursor: "Cursor",
    copilot: "Copilot",
    gemini: "Gemini CLI",
    devin: "Devin",
    doubao_work: "豆包工作",
    workbuddy: "WorkBuddy",
    workbuddy_cloud: "WorkBuddy",
    workbuddy_local: "WorkBuddy",
    dsh: "DSH",
};
const BRIDGE_FIELDS = [
    { key: "adapter", label: "适配器", placeholder: "generic" },
    { key: "label", label: "显示名称", placeholder: "来源名称" },
    { key: "transport", label: "传输", placeholder: "auto / http / cli" },
    { key: "surface", label: "界面", placeholder: "cloud_task / local" },
    { key: "endpoint", label: "端点", placeholder: "http://127.0.0.1:..." },
    { key: "auth_ref", label: "认证引用", placeholder: "WORKBUDDY_ACCESS_TOKEN" },
    { key: "session_binding", label: "会话绑定", placeholder: "route / explicit" },
    { key: "home", label: "主目录", placeholder: "~/.agent" },
    { key: "projects_dir", label: "会话目录", placeholder: "~/.claude/projects" },
    { key: "sessions_root", label: "会话根目录", placeholder: "留空时跟随主目录" },
    { key: "app_name", label: "App 名称", placeholder: "Claude" },
    { key: "session_registry", label: "会话登记表", placeholder: "留空时使用默认路径" },
    { key: "db_path", label: "会话数据库", placeholder: "~/.workbuddy/workbuddy.db" },
    { key: "sessions_dir", label: "会话目录", placeholder: "~/.agents/sessions" },
    { key: "workspace_storage", label: "会话索引", placeholder: "~/.agents/workspace.json" },
    { key: "bin", label: "CLI 路径", placeholder: "claude" },
    { key: "script", label: "CLI 脚本", placeholder: "codebuddy-lite-wb.mjs" },
    { key: "organization_id", label: "组织 ID", placeholder: "org-..." },
    { key: "repo", label: "仓库", placeholder: "owner/repo" },
    { key: "api_version", label: "API 版本", placeholder: "2026-03-10" },
    { key: "bridge_url", label: "本地桥地址", placeholder: "http://127.0.0.1:8766" },
    { key: "token_file", label: "Token 文件", placeholder: "~/.agent/bridge.token" },
    {
        key: "timeout_ms",
        label: "超时 (ms)",
        placeholder: "30000",
        type: "number",
        inputMode: "numeric",
        min: "1",
    },
    {
        key: "retry_count",
        label: "重试次数",
        placeholder: "1",
        type: "number",
        inputMode: "numeric",
        min: "0",
    },
];
const CAPABILITY_LABELS = {
    list_sessions: "会话列表",
    read_context: "读取上下文",
    send: "发送",
};
const SEND_MODE_LABELS = {
    queue: "排队",
    steer: "插入",
};
const HEALTH_STATUS_LABELS = {
    available: "可用",
    ok: "可用",
    healthy: "健康",
    ready: "可用",
    degraded: "降级",
    partial: "部分可用",
    configured: "已配置",
    tool_only: "MCP 只读",
    unverified: "未验证",
    unavailable: "不可用",
    offline: "离线",
    error: "异常",
    failed: "失败",
    auth_missing: "缺少认证",
    disabled: "已停用",
    unknown: "未知",
};

const SELECT_OPEN_KEYS = new Set(["Enter", " ", "ArrowDown", "ArrowUp", "F4"]);

function selectControlFromTarget(target) {
    return target?.closest?.("select:not([multiple])") || null;
}

function clearSelectOpenState(except = null) {
    document.querySelectorAll('select[data-menu-open="true"]').forEach((select) => {
        if (select !== except) delete select.dataset.menuOpen;
    });
}

if (typeof document.addEventListener === "function") {
    document.addEventListener("pointerdown", (event) => {
        const select = selectControlFromTarget(event.target);
        if (!select || select.disabled) return;
        clearSelectOpenState(select);
        select.dataset.menuOpen = "true";
    });
    document.addEventListener("focusin", (event) => {
        const select = selectControlFromTarget(event.target);
        if (!select || select.disabled) return;
        clearSelectOpenState(select);
        select.dataset.menuOpen = "true";
    });
    document.addEventListener("keydown", (event) => {
        const select = selectControlFromTarget(event.target);
        if (!select || select.disabled) return;
        if (SELECT_OPEN_KEYS.has(event.key)) select.dataset.menuOpen = "true";
        if (event.key === "Escape") delete select.dataset.menuOpen;
    });
    document.addEventListener("change", (event) => {
        const select = selectControlFromTarget(event.target);
        if (select) delete select.dataset.menuOpen;
    });
    document.addEventListener("focusout", (event) => {
        const select = selectControlFromTarget(event.target);
        if (select) delete select.dataset.menuOpen;
    });
    document.addEventListener("click", (event) => {
        if (!selectControlFromTarget(event.target)) clearSelectOpenState();
    });
}

function normalizePolishModelPreference(value) {
    const raw = value && typeof value === "object" ? value : {};
    const mode = raw.mode === "explicit" ? "explicit" : "follow";
    const status = ["follow", "pending", "verified"].includes(raw.status)
        ? raw.status
        : (mode === "follow" ? "follow" : "pending");
    const lastGood = raw.lastGood && typeof raw.lastGood === "object"
        ? {
            mode: raw.lastGood.mode === "explicit" ? "explicit" : "follow",
            provider: String(raw.lastGood.provider || ""),
            modelId: String(raw.lastGood.modelId || ""),
            status: ["follow", "verified"].includes(raw.lastGood.status)
                ? raw.lastGood.status
                : "follow",
        }
        : null;
    return {
        mode,
        provider: mode === "explicit" ? String(raw.provider || "") : "",
        modelId: mode === "explicit" ? String(raw.modelId || "") : "",
        status,
        lastGood,
    };
}

function loadStoredPolishModelPreference() {
    const raw = storageGet("prompt-sidecar-polish-model-v1");
    if (!raw) return normalizePolishModelPreference({ mode: "follow" });
    try {
        return normalizePolishModelPreference(JSON.parse(raw));
    } catch {
        return normalizePolishModelPreference({ mode: "follow" });
    }
}

function persistPolishModelPreference(value) {
    state.polishModelPreference = normalizePolishModelPreference(value);
    storageSet(
        "prompt-sidecar-polish-model-v1",
        JSON.stringify(state.polishModelPreference),
    );
    renderPolishModelLabel();
    return state.polishModelPreference;
}

const ONBOARDING_STORAGE_KEY = "prompt-sidecar-onboarding-v1";
const FALLBACK_CONTEXT_STORAGE_KEY = "prompt-sidecar-fallback-context";
const PROMPT_USER_STORAGE_KEY = "prompt-sidecar-prompt-user";
const PROMPT_USER_HEADER = "X-Prompt-Sidecar-User";
const INSTALLER_URL =
    "https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/scripts/install-local.sh";
const INSTALLER_COMMAND =
    "curl -fsSL https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/scripts/install-local.sh | bash";
const AGENT_EXPORT_REQUEST =
    "请读取当前会话，导出一份可交接的任务说明。只根据会话中的证据填写：" +
    "任务目标、已完成内容、未完成事项、阻塞、关键文件或路径、验证结果、完成条件。" +
    "不要修改代码，不要发送消息，不要猜测缺失信息。输出纯文本或 Markdown。";

function storageGet(key) {
    try {
        return String(window.localStorage?.getItem(key) || "");
    } catch {
        return "";
    }
}

function storageSet(key, value) {
    try {
        window.localStorage?.setItem(key, value);
    } catch {
        // Onboarding still works for this page when storage is unavailable.
    }
}

function storageRemove(key) {
    try {
        window.localStorage?.removeItem(key);
    } catch {
        // Ignore storage restrictions in embedded or privacy-focused contexts.
    }
}

function showToast(message) {
    toast.textContent = message;
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 1800);
}

function sourceKey(source) {
    return SessionModelApi.sourceKey(source);
}

// Some sources are channels of the same product; the picker lists one platform for them.
const SOURCE_PLATFORMS = SessionModelApi.SOURCE_PLATFORMS;
const PLATFORM_LABELS = SessionModelApi.PLATFORM_LABELS;
const CHANNEL_LABELS = SessionModelApi.CHANNEL_LABELS;

function sessionPlatform(source) {
    return SessionModelApi.sessionPlatform(source);
}

function platformLabel(platform) {
    return SessionModelApi.platformLabel(platform, sourceLabel);
}

function channelLabel(source) {
    return SessionModelApi.channelLabel(source);
}

function platformChannelCount(platform) {
    return new Set(
        state.sessions
            .filter((session) => sessionPlatform(session.source) === platform)
            .map((session) => session.source || ""),
    ).size;
}

function humanizeIdentifier(value) {
    return String(value || "")
        .replace(/[_-]+/g, " ")
        .trim()
        .replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

function bridgeFor(source) {
    const configured = state.bridges[source] && typeof state.bridges[source] === "object"
        ? state.bridges[source]
        : {};
    const healthEntry = state.health[source] && typeof state.health[source] === "object"
        ? state.health[source]
        : {};
    return { ...configured, ...healthEntry };
}

function sourceLabel(source) {
    if (!source) return "通用桥接";
    return bridgeFor(source).label || SOURCE_LABELS[source] || humanizeIdentifier(source);
}

function normalizeModelCapability(value) {
    const capability = value && typeof value === "object" ? value : {};
    const mode = ["dynamic", "fixed", "unsupported"].includes(capability.mode)
        ? capability.mode
        : "unsupported";
    const options = Array.isArray(capability.options)
        ? capability.options
            .filter((option) => option && typeof option === "object" && option.id)
            .map((option) => ({
                id: String(option.id),
                label: String(option.label || option.id),
            }))
        : [];
    return {
        mode,
        default_model_id: String(capability.default_model_id || ""),
        fixed_model_id: String(capability.fixed_model_id || ""),
        fixed_model_label: String(capability.fixed_model_label || ""),
        options,
        allow_custom: capability.allow_custom === true,
        reason: String(capability.reason || ""),
    };
}

function capabilitiesFor(source) {
    const bridge = bridgeFor(source);
    const capabilities = bridge.capabilities && typeof bridge.capabilities === "object"
        ? bridge.capabilities
        : {};
    const rawModes = capabilities.send_modes;
    const sendModes = Array.isArray(rawModes)
        ? rawModes.map((mode) => String(mode).trim()).filter(Boolean)
        : String(rawModes || "").split(",").map((mode) => mode.trim()).filter(Boolean);
    return {
        list_sessions: capabilities.list_sessions === true,
        read_context: capabilities.read_context === true,
        send: capabilities.send === true,
        send_modes: [...new Set(sendModes)],
        context_mode: String(capabilities.context_mode || ""),
        model_selection: normalizeModelCapability(capabilities.model_selection),
        turn_continuation: {
            analysis: capabilities.turn_continuation?.analysis === true,
        },
        session_creation: {
            supported: capabilities.session_creation?.supported === true,
            model_discovery: capabilities.session_creation?.model_discovery === true,
        },
    };
}

function modelLabel(modelId, capability = null) {
    const normalized = String(modelId || "").trim();
    if (!normalized) return "未指定";
    if (normalized === "session-default") return "会话默认模型";
    if (normalized === "current-thread") return "当前会话模型";
    if (normalized === "session") return "会话模型";
    const option = capability && capability.options
        ? capability.options.find((item) => item.id === normalized)
        : null;
    return option ? option.label : normalized;
}

function effectiveModelLabel(modelId, capability = null) {
    const normalized = String(modelId || "").trim();
    if (!normalized) return "未知";
    if (["session-default", "current-thread", "session", "default"].includes(normalized)) {
        return "未知（跟随会话）";
    }
    if (["unknown", "<synthetic>"].includes(normalized)) return "未知";
    const label = modelLabel(normalized, capability);
    return label === normalized ? normalized : `${label} (${normalized})`;
}

function applySessionModel(packet = {}) {
    const modelId = typeof packet.model_id === "string" ? packet.model_id.trim() : "";
    const source = typeof packet.model_source === "string" ? packet.model_source : "";
    const known = modelId && source && !["session-default", "current-thread", "session",
        "default", "unknown", "<synthetic>"].includes(modelId);
    state.sessionModel = known ? modelId : "";
    state.sessionModelSource = known ? source : "";
    state.sessionModelTimestamp = known ? String(packet.model_timestamp || "") : "";
}

function targetModelText(source) {
    if (source !== state.source || !state.sessionId) return "目标模型 · 未知（未绑定会话）";
    return state.sessionModel
        ? `目标模型 · ${state.sessionModel}（最近记录）`
        : "目标模型 · 未知（桥接未提供可确认的模型名）";
}

function renderTargetModel() {
    if (!targetModelLabel) return;
    targetModelLabel.textContent = targetModelText(state.source);
    targetModelLabel.setAttribute("aria-label", state.sessionModel
        ? `${targetModelLabel.textContent}，来源 ${state.sessionModelSource || "会话记录"}`
        : targetModelLabel.textContent);
    targetModelLabel.title = state.sessionModel
        ? `来源：${state.sessionModelSource}${state.sessionModelTimestamp
            ? ` · ${state.sessionModelTimestamp}` : ""}；最近记录不能保证下一次执行使用同一模型。`
        : "固定表示跟随目标会话的模型；Sidecar 润色模型不能用来推断目标模型。";
    const fixedModel = settingsBody?.querySelector("[data-model-source]");
    if (fixedModel) fixedModel.textContent = targetModelText(fixedModel.dataset.modelSource);
}

function setSendFeedback(message = "", status = "") {
    sendFeedback.textContent = message;
    sendFeedback.dataset.status = status;
    sendFeedback.classList.toggle("hidden", !message);
}

function renderEffectiveModel() {
    if (!sendEffectiveModel) return;
    const modelId = String(state.effectiveModel || "").trim();
    const source = state.effectiveModelSource || state.source;
    const capability = capabilitiesFor(source).model_selection;
    const label = effectiveModelLabel(modelId, capability);
    if (!modelId || label.startsWith("未知")) {
        sendEffectiveModel.classList.add("hidden");
        sendEffectiveModel.textContent = "";
        sendEffectiveModel.removeAttribute("title");
        delete sendEffectiveModel.dataset.modelId;
        return;
    }
    sendEffectiveModel.textContent = `实际使用模型 · ${label}`;
    sendEffectiveModel.title = `effective_model: ${modelId}`;
    sendEffectiveModel.dataset.modelId = modelId;
    sendEffectiveModel.classList.remove("hidden");
}

function healthFor(source) {
    const bridge = bridgeFor(source);
    const configured = bridge.health && typeof bridge.health === "object" ? bridge.health : {};
    const remoteBridge = state.health[source];
    const remote = remoteBridge && remoteBridge.health && typeof remoteBridge.health === "object"
        ? remoteBridge.health
        : remoteBridge;
    return { ...configured, ...(remote && typeof remote === "object" ? remote : {}) };
}

function healthTone(health) {
    const status = String(health.status || "").toLowerCase();
    if (health.available === true) return "available";
    if (["degraded", "partial", "unverified", "configured", "tool_only", "warning", "warn"].includes(status)) return "degraded";
    if (["disabled", "unknown"].includes(status)) return "unknown";
    if (health.available === false || ["unavailable", "offline", "error", "failed"].includes(status)) {
        return "unavailable";
    }
    return "unknown";
}

function healthLabel(health) {
    const status = String(health.status || "").toLowerCase();
    if (HEALTH_STATUS_LABELS[status]) return HEALTH_STATUS_LABELS[status];
    if (humanizeIdentifier(status)) return humanizeIdentifier(status);
    if (health.available === true) return "可用";
    if (health.available === false) return "不可用";
    return "未知";
}

function healthBadge(source) {
    const health = healthFor(source);
    const tone = healthTone(health);
    const status = health.status || (health.available ? "available" : "unknown");
    const title = [status, health.message].filter(Boolean).join(" · ");
    return `<span class="health-badge ${tone}" title="${escapeHtml(title)}">${escapeHtml(healthLabel(health))}</span>`;
}

function capabilityBadge(label, enabled, title = "") {
    const tone = enabled ? "on" : "off";
    const detail = title || (enabled ? "已声明" : "未声明");
    return `<span class="capability-badge ${tone}" title="${escapeHtml(detail)}">${escapeHtml(label)}</span>`;
}

function capabilityBadges(source, { includeModes = true } = {}) {
    const capabilities = capabilitiesFor(source);
    const badges = Object.entries(CAPABILITY_LABELS).map(([key, label]) => (
        capabilityBadge(label, capabilities[key])
    ));
    if (includeModes && capabilities.send_modes.length) {
        capabilities.send_modes.forEach((mode) => {
            badges.push(capabilityBadge(sendModeLabel(mode), true, `send_modes: ${mode}`));
        });
    }
    if (capabilities.read_context && capabilities.context_mode !== "none") {
        const contextModeLabels = {
            full: "可读取会话内容",
            best_effort: "可读取部分上下文",
            metadata: "仅会话元数据",
        };
        const contextLabel = contextModeLabels[capabilities.context_mode]
            || `上下文 ${capabilities.context_mode}`;
        badges.push(capabilityBadge(
            contextLabel,
            true,
            `context_mode: ${capabilities.context_mode}`,
        ));
    }
    const modelMode = capabilities.model_selection.mode;
    const modelModeLabels = {
        dynamic: "模型可调",
        fixed: "跟随会话模型",
        unsupported: "不支持模型选择",
    };
    badges.push(capabilityBadge(
        modelModeLabels[modelMode] || "模型未知",
        modelMode === "dynamic" || modelMode === "fixed",
        modelMode === "fixed"
            ? "跟随目标会话模型；Sidecar 不能覆盖模型，不表示模型不可用。"
            : capabilities.model_selection.reason || `model_selection: ${modelMode}`,
    ));
    return badges.join("");
}

/** @returns {boolean} Whether the bridge declares model discovery and session creation. */
function canCreateNewSession() {
    const capability = capabilitiesFor("codex").session_creation;
    return capability.supported && capability.model_discovery;
}

/** @param {{path: string, name: string}} project @returns {Promise<void>} */
async function openNewSessionProject(project) {
    if (!project.path || !canCreateNewSession()
        || state.newSessionBusy || state.busy || state.sending) return;
    closeProjectConfig();
    state.newSessionProject = { path: project.path, name: project.name };
    $("#session-new-project-title").textContent = `${project.name} · 新建 Codex 会话`;
    $("#session-new-project-path").textContent = project.path;
    sessionList.classList.add("hidden");
    $("#session-new-project").classList.remove("hidden");
    await loadNewSessionModels();
    if (state.newSessionProject) newSessionModelSelect.focus();
}

/** @returns {void} */
function closeNewSessionProject() {
    state.newSessionProject = null;
    $("#session-new-project").classList.add("hidden");
    sessionList.classList.remove("hidden");
    renderNewSessionControls();
}

function renderNewSessionControls() {
    if (!newSessionControls || !newSessionModelSelect || !newSessionButton) return;
    const supported = canCreateNewSession() && Boolean(state.newSessionProject);
    newSessionControls.hidden = !supported;
    if (!supported) {
        newSessionButton.disabled = true;
        return;
    }
    const loading = state.newSessionModelsStatus === "loading";
    const unavailable = state.newSessionModelsStatus === "error";
    const models = state.newSessionModels;
    const previous = String(newSessionModelSelect.value || "");
    const selectedContent = '<button class="model-select-value" type="button">'
        + '<selectedcontent></selectedcontent></button>';
    if (loading) {
        newSessionModelSelect.innerHTML = selectedContent
            + '<option value="">正在识别可用模型...</option>';
    } else if (unavailable) {
        newSessionModelSelect.innerHTML = selectedContent + `<option value="">${escapeHtml(
            state.newSessionModelsError || "无法读取可用模型",
        )}</option>`;
    } else if (!models.length) {
        newSessionModelSelect.innerHTML = selectedContent + '<option value="">未发现可用模型</option>';
    } else {
        newSessionModelSelect.innerHTML = selectedContent + models.map((model) => {
            const label = model.label || model.id;
            return `<option value="${escapeHtml(model.id)}" title="${escapeHtml(model.id)}">${escapeHtml(label)}</option>`;
        }).join("");
        const selected = models.some((model) => model.id === previous)
            ? previous
            : state.newSessionDefaultModelId || models[0].id;
        newSessionModelSelect.value = selected;
    }
    newSessionButton.disabled = loading || unavailable || !models.length
        || state.newSessionBusy || state.busy || state.sending;
    newSessionModelSelect.disabled = newSessionButton.disabled;
    newSessionModelSelect.title = newSessionModelSelect.value || "新会话模型";
    newSessionButton.textContent = state.newSessionBusy ? "创建中..." : "新建会话";
}

async function loadNewSessionModels({ force = false } = {}) {
    if (!canCreateNewSession()) {
        renderNewSessionControls();
        return null;
    }
    if (!force && ["loading", "ready"].includes(state.newSessionModelsStatus)) {
        renderNewSessionControls();
        return state.newSessionModels;
    }
    state.newSessionModelsStatus = "loading";
    state.newSessionModelsError = "";
    renderNewSessionControls();
    try {
        const data = await fetchJson("/api/models?source=codex");
        const models = Array.isArray(data.models)
            ? data.models
                .filter((model) => model && typeof model === "object" && model.id)
                .map((model) => ({
                    id: String(model.id),
                    label: String(model.label || model.id),
                    description: String(model.description || ""),
                }))
            : [];
        if (!models.length) throw new Error("没有发现可用模型");
        state.newSessionModels = models;
        state.newSessionDefaultModelId = String(data.default_model_id || models[0].id);
        state.newSessionModelsStatus = "ready";
        renderNewSessionControls();
        return models;
    } catch (error) {
        state.newSessionModels = [];
        state.newSessionDefaultModelId = "";
        state.newSessionModelsStatus = "error";
        state.newSessionModelsError = error.message || "无法读取可用模型";
        renderNewSessionControls();
        return null;
    }
}

async function createNewSession() {
    if (state.newSessionBusy || state.busy || state.sending) return;
    const project = state.newSessionProject;
    if (!project?.path || !canCreateNewSession()
        || state.newSessionModelsStatus !== "ready") return;
    const modelId = String(newSessionModelSelect?.value || "").trim();
    if (!modelId) {
        showToast("没有可用模型，无法新建会话");
        return;
    }
    state.newSessionBusy = true;
    renderNewSessionControls();
    try {
        const data = await fetchJson("/api/sessions/new", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                source: "codex",
                model_id: modelId,
                cwd: project.path,
            }),
        });
        if (data.ok === false) throw new Error(data.error || "新建会话失败");
        const sessionId = cleanSessionId(data.session_id);
        if (!sessionId) throw new Error("新建会话没有返回 session_id");
        state.sessionCwd = String(data.cwd || "");
        await bindSession("codex", sessionId);
        const url = new URL(window.location.href);
        url.searchParams.set("source", "codex");
        url.searchParams.set("session_id", sessionId);
        history.replaceState(null, "", url);
        if (!state.sessionModel) {
            applySessionModel({
                model_id: data.model_id || modelId,
                model_source: data.model_source || "thread/start",
                model_timestamp: data.model_timestamp || "",
            });
            renderTargetModel();
        }
        contextMeta.textContent = "新会话已创建";
        contextPreview.textContent = "新会话尚无历史上下文，可直接生成并发送首条任务提示词。";
        bindingNote.textContent = `新 Codex 会话 · ${shortId(sessionId)} · ${projectName(data.cwd)}`;
        bindingNote.title = data.cwd || "";
        await loadSessions();
        closeSessionModal();
        showToast(`已创建并绑定新会话 · ${String(data.model_id || modelId)}`);
    } catch (error) {
        showToast(error.message || "新建会话失败");
    } finally {
        state.newSessionBusy = false;
        renderNewSessionControls();
    }
}

function updateBridgeStatus() {
    if (!bridgeStatus) return;
    if (!state.source) {
        bridgeStatus.className = "bridge-status empty";
        bridgeStatus.textContent = "绑定会话后显示桥接健康状态与能力";
        return;
    }
    bridgeStatus.className = "bridge-status";
    const healthMessage = healthFor(state.source).message;
    bridgeStatus.innerHTML = `
        <span class="bridge-status-source">${escapeHtml(sourceLabel(state.source))}</span>
        ${healthBadge(state.source)}
        ${healthMessage ? `<span class="bridge-health-message">${escapeHtml(healthMessage)}</span>` : ""}
        <span class="capability-list">${capabilityBadges(state.source)}</span>`;
}

function sendModeLabel(mode) {
    return SEND_MODE_LABELS[mode] || humanizeIdentifier(mode) || mode;
}

function sendModeDescription(mode) {
    if (mode === "queue") return "加入待处理队列";
    if (mode === "steer") return "尝试插入当前轮次";
    return `使用 ${mode} 方式发送`;
}

function currentSendModes() {
    return capabilitiesFor(state.source).send_modes;
}

function bridgeIsWritable(source) {
    return state.bridges[source]?.read_only === false;
}

function updateSendControls() {
    renderNextStepControls();
    updateSkillRecommendationControls();
    if (nextStepAnalysis) {
        const mode = nextStepSendMode();
        sendButton.hidden = !mode || !nextStepAnalysis.hasDraft;
        sendButton.disabled = !canSendNextStep(nextStepAnalysis, mode);
        sendButton.textContent = "发送到原会话";
        sendButton.title = mode ? `${sendModeLabel(mode)}发送到原会话` : "当前会话只支持复制结果";
        return;
    }
    sendButton.hidden = false;
    const capabilities = capabilitiesFor(state.source);
    const modeReady = capabilities.send && currentSendModes().includes(state.sendMode);
    sendButton.disabled = state.busy || state.sending
        || !state.result || !state.sessionId
        || !bridgeIsWritable(state.source) || !modeReady;
    if (!state.source) {
        sendButton.textContent = "发送到原会话";
        sendButton.title = "先绑定会话";
    } else if (!bridgeIsWritable(state.source)) {
        sendButton.textContent = "当前桥接为只读";
        sendButton.title = "桥接配置必须明确设置 read_only 为 false";
    } else if (!capabilities.send) {
        sendButton.textContent = "当前桥接不支持发送";
        sendButton.title = "当前桥接的 capabilities.send 为 false";
    } else if (!capabilities.send_modes.length) {
        sendButton.textContent = "未配置发送方式";
        sendButton.title = "当前桥接未声明 capabilities.send_modes";
    } else {
        sendButton.textContent = "发送到原会话";
        sendButton.title = modeReady ? "按所选方式发送润色结果" : "请选择发送方式";
    }
}

function renderSendModes() {
    if (!sendModeRow || !sendModeGroup || !sendModeHint) return;
    const capabilities = capabilitiesFor(state.source);
    let hint = "";
    if (!state.source) {
        hint = "绑定会话后读取发送能力";
    } else if (!bridgeIsWritable(state.source)) {
        hint = "当前桥接配置为只读";
    } else if (!capabilities.send) {
        hint = "当前桥接未声明发送能力";
    } else if (!capabilities.send_modes.length) {
        hint = "当前桥接未声明发送方式";
    }

    sendModeGroup.innerHTML = "";
    if (hint) {
        sendModeGroup.hidden = true;
        sendModeHint.hidden = false;
        sendModeHint.textContent = hint;
        state.sendMode = "";
        updateSendControls();
        return;
    }

    const modes = capabilities.send_modes;
    if (!modes.includes(state.sendMode)) state.sendMode = modes[0];
    sendModeGroup.hidden = false;
    sendModeHint.hidden = true;
    modes.forEach((mode) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "send-mode" + (mode === state.sendMode ? " active" : "");
        button.dataset.sendMode = mode;
        button.textContent = sendModeLabel(mode);
        button.title = sendModeDescription(mode);
        button.disabled = state.sending;
        button.addEventListener("click", () => {
            if (state.sending) return;
            state.sendMode = mode;
            renderSendModes();
        });
        sendModeGroup.appendChild(button);
    });
    updateSendControls();
}

function updateSourceUi() {
    renderSendModes();
    updateBridgeStatus();
    renderTargetModel();
    renderNewSessionControls();
}

const DRAFT_ANALYSIS_FIELD_LABELS = {
    task_goal: "任务目标",
    context: "上下文",
    constraints: "约束条件",
    expected_output: "期望产出",
    acceptance_criteria: "验收标准",
};
const DRAFT_ANALYSIS_INPUT_TYPE_LABELS = {
    general: "通用需求",
    feature_request: "功能需求",
    bug_report: "问题报告",
    code_review: "代码审查",
    refactor: "重构",
    documentation: "文档",
    question: "问答",
    handoff: "任务交接",
    system_prompt: "系统提示词",
    other: "其他",
    unknown: "未知",
};
const DRAFT_ANALYSIS_SOURCE_LABELS = {
    draft: "草稿",
    context: "上下文",
    inferred: "推断",
};
const DRAFT_ANALYSIS_STATUS_LABELS = {
    explicit: "显式",
    inferred: "推断",
    missing: "缺失",
};

function draftAnalysisSource(value) {
    return Object.hasOwn(DRAFT_ANALYSIS_SOURCE_LABELS, value) ? value : "inferred";
}

function draftAnalysisStatus(value) {
    return Object.hasOwn(DRAFT_ANALYSIS_STATUS_LABELS, value) ? value : "missing";
}

function draftAnalysisItems(field) {
    return field && Array.isArray(field.items)
        ? field.items.filter((item) => item && typeof item.text === "string" && item.text.trim())
        : [];
}

function renderDraftAnalysisListGroup(key, title, values, note = "") {
    if (!Array.isArray(values) || !values.length) return "";
    const items = values
        .filter((value) => typeof value === "string" && value.trim())
        .map((value) => `<li>${escapeHtml(value)}</li>`)
        .join("");
    if (!items) return "";
    return `
        <section class="draft-analysis-group" data-analysis-group="${escapeHtml(key)}">
            <h3>${escapeHtml(title)}</h3>
            ${note ? `<p>${escapeHtml(note)}</p>` : ""}
            <ul>${items}</ul>
        </section>`;
}

function renderDraftAnalysisField(key, field) {
    const status = draftAnalysisStatus(field?.status);
    const items = draftAnalysisItems(field);
    const itemMarkup = items.map((item) => {
        const source = draftAnalysisSource(item.source);
        const text = item.text.trim();
        return `
            <li class="draft-analysis-item${source === "inferred" ? " inferred" : ""}">
                <span class="draft-analysis-item-text">${escapeHtml(text)}</span>
                <span class="draft-analysis-source source-${source}">
                    来源 · ${escapeHtml(DRAFT_ANALYSIS_SOURCE_LABELS[source])}
                </span>
            </li>`;
    }).join("");
    const missingCopy = "草稿和上下文中都没有明确给出此项。";
    const body = itemMarkup
        ? `<ul class="draft-analysis-items">${itemMarkup}</ul>`
        : `<p class="draft-analysis-missing-copy">${missingCopy}</p>`;
    return `
        <section class="draft-analysis-field status-${status}" data-field="${escapeHtml(key)}">
            <div class="draft-analysis-field-head">
                <h3>${escapeHtml(DRAFT_ANALYSIS_FIELD_LABELS[key])}</h3>
                <span class="draft-analysis-status ${status}">
                    ${escapeHtml(DRAFT_ANALYSIS_STATUS_LABELS[status])}
                </span>
            </div>
            ${body}
        </section>`;
}

function renderDraftAnalysisReady(analysis) {
    const rawInputType = String(analysis.input_type || "unknown");
    const inputType = Object.hasOwn(DRAFT_ANALYSIS_INPUT_TYPE_LABELS, rawInputType)
        ? DRAFT_ANALYSIS_INPUT_TYPE_LABELS[rawInputType]
        : DRAFT_ANALYSIS_INPUT_TYPE_LABELS.unknown;
    const fields = Object.entries(DRAFT_ANALYSIS_FIELD_LABELS)
        .map(([key]) => renderDraftAnalysisField(key, analysis[key]))
        .join("");
    const missing = Array.isArray(analysis.missing_fields)
        ? [...new Set(analysis.missing_fields)]
            .filter((key) => Object.hasOwn(DRAFT_ANALYSIS_FIELD_LABELS, key))
            .map((key) => DRAFT_ANALYSIS_FIELD_LABELS[key])
        : [];
    return `
        <p class="draft-analysis-note">
            草稿和上下文条目来自现有材料；标记为“推断”的内容只是模型判断，
            需要人工确认。
        </p>
        <div class="draft-analysis-meta">
            <span>输入类型</span>
            <strong>${escapeHtml(inputType)}</strong>
            <code>${escapeHtml(rawInputType)}</code>
        </div>
        <div class="draft-analysis-fields">${fields}</div>
        ${renderDraftAnalysisListGroup(
            "missing_fields",
            "缺失字段",
            missing,
            "以下信息未在草稿或上下文中明确给出。",
        )}
        ${renderDraftAnalysisListGroup(
            "open_questions",
            "待确认问题",
            analysis.open_questions,
            "这些问题尚未得到确认，不能当作已定事实。",
        )}
        ${renderDraftAnalysisListGroup(
            "assumptions",
            "假设",
            analysis.assumptions,
            "以下假设由模型推断，不是用户已确认的事实。",
        )}`;
}

function renderDraftAnalysisUnavailable(analysis) {
    const reason = String(analysis?.reason || "模型未返回可校验的草稿分析");
    return `
        <div class="draft-analysis-unavailable" data-analysis-status="unavailable">
            <strong>本次未返回结构化草稿分析</strong>
            <p>润色结果仍可继续编辑、复制或发送。</p>
            <p class="muted">${escapeHtml(reason)}</p>
        </div>`;
}

function renderDraftAnalysis() {
    const analysis = state.draftAnalysis;
    if (!analysis || !["ready", "unavailable"].includes(analysis.status)) {
        draftAnalysisEl.hidden = true;
        draftAnalysisEl.classList.add("hidden");
        draftAnalysisSummary.textContent = "";
        draftAnalysisBody.innerHTML = "";
        return;
    }
    draftAnalysisEl.hidden = false;
    draftAnalysisEl.classList.remove("hidden");
    if (analysis.status === "ready") {
        const rawInputType = String(analysis.input_type || "unknown");
        const inputType = DRAFT_ANALYSIS_INPUT_TYPE_LABELS[rawInputType]
            || DRAFT_ANALYSIS_INPUT_TYPE_LABELS.unknown;
        draftAnalysisSummary.textContent = `已返回 · ${inputType}`;
        draftAnalysisBody.innerHTML = renderDraftAnalysisReady(analysis);
    } else {
        draftAnalysisSummary.textContent = "未返回结构化分析";
        draftAnalysisBody.innerHTML = renderDraftAnalysisUnavailable(analysis);
    }
}

function resetDraftAnalysis() {
    draftAnalysisGeneration += 1;
    state.draftAnalysis = null;
    state.draftAnalysisDraft = "";
    draftAnalysisEl.open = false;
    renderDraftAnalysis();
}

function beginDraftAnalysis(draft) {
    resetDraftAnalysis();
    state.draftAnalysisDraft = draft;
    return draftAnalysisGeneration;
}

function applyDraftAnalysis(analysis, generation, expected) {
    if (generation !== draftAnalysisGeneration
        || expected.binding !== bindingGeneration
        || expected.source !== state.source
        || expected.sessionId !== state.sessionId
        || expected.draft !== draftEl.value.trim()) {
        return false;
    }
    state.draftAnalysis = analysis && typeof analysis === "object"
        ? analysis
        : { status: "unavailable", reason: "模型未返回可展示的草稿分析" };
    state.draftAnalysisDraft = expected.draft;
    renderDraftAnalysis();
    draftAnalysisEl.open = true;
    return true;
}

function setBusy(busy) {
    state.busy = busy;
    polishButton.disabled = busy;
    repolishButton.disabled = busy || !state.result;
    updateSendControls();
    renderNewSessionControls();
    loadingOverlay.classList.toggle("hidden", !busy);
    statusBadge.className = "status-badge" + (busy ? " loading" : state.result ? " ready" : "");
    statusBadge.textContent = busy ? "润色中" : state.result ? "已生成" : "等待润色";
}

function invalidatePolishRequest() {
    polishRequestGeneration += 1;
}

function setResult(
    text,
    {
        fromNextStep = false,
        skillMatching,
        preserveDraftAnalysis = false,
        preservePolishRequest = false,
    } = {},
) {
    if (!preservePolishRequest) invalidatePolishRequest();
    if (!preserveDraftAnalysis) resetDraftAnalysis();
    if (!fromNextStep) resetNextStep();
    state.result = text;
    setSendFeedback();
    state.effectiveModel = "";
    state.effectiveModelSource = "";
    renderEffectiveModel();
    resultEl.value = text;
    emptyState.classList.toggle("hidden", Boolean(text));
    copyButton.disabled = !text;
    restoreButton.disabled = !text;
    repolishButton.disabled = !text || state.busy;
    renderSkillRecommendations(text?.trim() ? skillMatching : null);
    updateSendControls();
    if (text) {
        statusBadge.className = "status-badge ready";
        statusBadge.textContent = "已生成";
    }
}

function syncResultEdits() {
    invalidatePolishRequest();
    state.result = resultEl.value;
    if (!state.result.trim() && state.draftAnalysis) resetDraftAnalysis();
    if (state.projectPreview) renderProjectPreview(state.projectPreview);
    copyButton.disabled = !state.result;
    restoreButton.disabled = !state.result;
    emptyState.classList.toggle("hidden", Boolean(state.result) || Boolean(nextStepAnalysis));
    updateSendControls();
}

function canAdoptSkillRecommendation() {
    return !state.busy && !state.sending && !resultEl.readOnly && !resultEl.disabled
        && Boolean(resultEl.value.trim());
}

function updateSkillRecommendationControls() {
    const canAdopt = canAdoptSkillRecommendation();
    for (const entry of skillRecommendationEntries) {
        entry.button.disabled = !canAdopt || entry.adopted;
    }
}

function renderSkillRecommendations(matching) {
    const panel = $("#skill-recommendations");
    if (!panel) return;
    const list = $("#skill-recommendations-list");
    const status = $("#skill-recommendations-status");
    list.innerHTML = "";
    skillRecommendationEntries = [];
    const canRecommend = matching?.status === "ready" || matching?.status === "stale";
    const recommendations = canRecommend && Array.isArray(matching.recommendations)
        ? matching.recommendations : [];
    const seenIds = new Set();
    const seenSteps = new Set();

    for (const recommendation of recommendations) {
        const { id, name, step, scope } = recommendation || {};
        if (typeof id !== "string" || !id.trim() || typeof name !== "string" || !name.trim()
            || typeof step !== "string" || !step.trim()) continue;
        const key = JSON.stringify([name.trim(), step.trim()]);
        if (seenIds.has(id) || seenSteps.has(key)) continue;
        seenIds.add(id);
        seenSteps.add(key);

        const row = document.createElement("li");
        const detail = document.createElement("div");
        const title = document.createElement("strong");
        const scopeLabel = document.createElement("span");
        const description = document.createElement("p");
        const button = document.createElement("button");
        title.textContent = name.trim();
        scopeLabel.className = "skill-recommendation-scope";
        scopeLabel.textContent = scope === "project" ? "项目技能"
            : scope === "platform" ? "平台技能" : "范围未知";
        description.textContent = step.trim();
        button.type = "button";
        button.className = "small-button ghost";
        button.textContent = "采纳";
        button.setAttribute("aria-label", `采纳技能「${title.textContent}」：${description.textContent}`);
        const entry = { button, adopted: false };
        button.addEventListener("click", () => {
            if (!skillRecommendationEntries.includes(entry) || entry.adopted
                || !canAdoptSkillRecommendation()) return;
            const instruction = `请用「${title.textContent}」完成这一步：${description.textContent}`;
            const current = resultEl.value;
            if (!current.split("\n").includes(instruction)) {
                const separator = current.endsWith("\n\n") ? "" : current.endsWith("\n") ? "\n" : "\n\n";
                resultEl.value = current + separator + instruction;
            }
            entry.adopted = true;
            button.textContent = "已采纳";
            syncResultEdits();
        });
        detail.appendChild(title);
        detail.appendChild(scopeLabel);
        detail.appendChild(description);
        row.appendChild(detail);
        row.appendChild(button);
        list.appendChild(row);
        skillRecommendationEntries.push(entry);
    }

    panel.hidden = !skillRecommendationEntries.length;
    status.hidden = panel.hidden || matching?.status !== "stale";
    status.textContent = status.hidden ? "" : "根据上次读取的技能名单推荐，可用性可能已变化。";
}

function shortId(sessionId) {
    return sessionId ? sessionId.replace(/^session-/, "").slice(0, 8) : "未绑定";
}

function sourceBadge(source, label = "") {
    const key = sourceKey(source);
    const known = Object.prototype.hasOwnProperty.call(SOURCE_LABELS, source);
    const genericClass = known || key === "generic" ? "" : " generic source-generic";
    return `<span class="source-badge ${key} source-${key}${genericClass}">${escapeHtml(label || sourceLabel(source))}</span>`;
}

function updateBindingSummary(title, sessionId, source) {
    const name = title || sessionId || "未绑定";
    bindingSummary.innerHTML = sessionId
        ? `${sourceBadge(source)} <strong>${escapeHtml(name)}</strong> <span class="muted">· ${shortId(sessionId)}</span>`
        : "未绑定";
}

function latestSessionForSource(source) {
    return sessionModel.latestForSource(source);
}

function staleLatestSession() {
    if (!state.sessionId || !state.source) return null;
    const latest = latestSessionForSource(state.source);
    if (!latest || latest.session_id === state.sessionId) return null;
    const current = sessionModel.find(state.source, state.sessionId);
    if (current && Number(latest.recency_at || 0) <= Number(current.recency_at || 0)) return null;
    return latest;
}

function renderLatestSessionAction() {
    if (!followLatestSessionButton) return;
    const latest = staleLatestSession();
    followLatestSessionButton.hidden = !latest;
    if (!latest) return;
    const latestTitle = latest.title || latest.cwd || shortId(latest.session_id);
    followLatestSessionButton.title = `切换到最新会话：${latestTitle}`;
    bindingNote.textContent = `当前绑定的是旧会话；最新会话为 ${latestTitle} · ${shortId(latest.session_id)}`;
    bindingNote.title = latest.cwd || "";
}

function switchToLatestSession() {
    const latest = staleLatestSession();
    if (!latest) return;
    bindSession(latest.source, latest.session_id);
    showToast(`已切换到最新会话 · ${latest.title || shortId(latest.session_id)}`);
}

function projectName(cwd) {
    return SessionModelApi.projectName(cwd);
}

function sessionProjectPath(session) {
    return SessionModelApi.sessionProjectPath(session);
}

function sessionProjectGroups(sessions) {
    return sessionModel.projectGroups(sessions);
}

function escapeHtml(value) {
    return String(value)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;");
}

function cleanSessionId(value) {
    const normalized = String(value || "").trim();
    return ["", "undefined", "null"].includes(normalized) ? "" : normalized;
}

function sessionPlatformSources() {
    return sessionModel.platformSources();
}

const RECENT_SESSIONS_LIMIT = 3;
const RECENT_SESSIONS_STORAGE_KEY = "prompt-sidecar-recent-limit-v1";
const platformChannelFilters = sessionModel.channelFilters;
const sessionProjectExpansion = sessionModel.projectExpansion;
let activeProjectConfigPath = null;

function activeChannel(platform = state.sessionSourceFilter) {
    return sessionModel.activeChannel(platform);
}

function sessionMatchesPlatform(session, platform, channel) {
    return sessionModel.matches(session, platform, channel);
}

function platformChannels(platform) {
    return sessionModel.channels(platform);
}

function projectGroupExpanded(path) {
    return sessionModel.isProjectExpanded(path);
}

function setProjectGroupExpanded(group, path, expanded) {
    sessionModel.setProjectExpanded(path, expanded);
    const items = group.querySelector(".session-group-items") || group.projectItems;
    items?.classList.toggle("hidden", !expanded);
    const button = group.querySelector('[data-project-action="toggle"]');
    if (!button) return;
    button.innerHTML = `<span class="session-project-chevron${expanded ? " expanded" : ""}" aria-hidden="true"></span>`;
    button.title = expanded ? "收起项目会话" : "展开项目会话";
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-expanded", String(expanded));
}

function openProjectConfig(project, { selectRoot = true } = {}) {
    closeNewSessionProject();
    state.activeProjectConfig = project && typeof project === "object" ? project : null;
    projectSkillGeneration += 1;
    activeProjectConfigPath = project.path;
    $("#session-project-config-title").textContent = `${project.name} · 项目配置`;
    $("#session-project-config-path").textContent = project.path
        || "会话未提供可识别的项目路径";
    const root = $("#project-root");
    if (selectRoot && root && root.value.trim() !== project.path) {
        $("#project-target-files").value = "";
        $("#project-references").value = "";
        $("#project-rules").value = "";
        root.value = project.path;
        root.dispatchEvent(typeof Event === "function"
            ? new Event("input", { bubbles: true })
            : { type: "input" });
    }
    showProjectSuggestion();
    sessionList.classList.add("hidden");
    sessionProjectConfig.classList.remove("hidden");
    renderProjectSkillSources(project);
    void loadProjectSkillOverview({ refreshSkills: false });
}

function closeProjectConfig() {
    state.activeProjectConfig = null;
    projectSkillGeneration += 1;
    activeProjectConfigPath = null;
    $("#project-skill-list").innerHTML = "";
    $("#project-skill-status").textContent = "";
    $("#project-skill-summary").textContent = "等待读取";
    sessionProjectConfig.classList.add("hidden");
    sessionList.classList.remove("hidden");
}

function recentSessionsLimit() {
    const stored = Number(storageGet(RECENT_SESSIONS_STORAGE_KEY));
    if (Number.isFinite(stored) && stored >= 1) return Math.min(Math.floor(stored), RECENT_SESSIONS_LIMIT);
    return RECENT_SESSIONS_LIMIT;
}

function recentSessions(sessions) {
    return sessionModel.recent(sessions, recentSessionsLimit());
}

function renderSessionPlatforms() {
    if (!sessionPlatforms) return;
    sessionPlatforms.innerHTML = "";
    const addPlatform = (source, count, badgeHtml, label, channels = new Map()) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `session-platform${state.sessionSourceFilter === source ? " active" : ""}`;
        button.setAttribute("aria-pressed", String(state.sessionSourceFilter === source));
        button.innerHTML = `${badgeHtml}<span class="session-platform-label">${escapeHtml(label)}</span><span class="session-platform-count">${count}</span>`;
        button.addEventListener("click", () => {
            state.sessionSourceFilter = source;
            renderSessionList();
        });
        sessionPlatforms.appendChild(button);
        if (!channels.size) return;
        const current = activeChannel(source);
        const channelBar = document.createElement("div");
        channelBar.className = "session-channels";
        const addChannel = (value, channelCount, channelText) => {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = `session-channel${current === value ? " active" : ""}`;
            chip.setAttribute("aria-pressed", String(current === value));
            chip.innerHTML = `${escapeHtml(channelText)}<span class="session-channel-count">${channelCount}</span>`;
            chip.addEventListener("click", () => {
                // A channel only makes sense inside its platform, so select it too.
                state.sessionSourceFilter = source;
                if (value) platformChannelFilters.set(source, value);
                else platformChannelFilters.delete(source);
                renderSessionList();
            });
            channelBar.appendChild(chip);
        };
        addChannel(null, count, "全部");
        channels.forEach((channelCount, channelSource) => {
            addChannel(
                channelSource, channelCount,
                channelLabel(channelSource) || sourceLabel(channelSource),
            );
        });
        if (state.sessionSourceFilter === source) sessionPlatforms.appendChild(channelBar);
    };
    addPlatform("all", state.sessions.length, '<span class="session-platform-icon all">✦</span>', "全部平台");
    sessionPlatformSources().forEach(([platform, count]) => {
        const channels = platformChannels(platform);
        const selected = activeChannel(platform);
        // Drop a remembered channel filter that no longer has any sessions.
        if (selected && !channels.has(selected)) platformChannelFilters.delete(platform);
        const symbol = escapeHtml(platformLabel(platform).slice(0, 1).toUpperCase());
        addPlatform(
            platform, count,
            `<span class="session-platform-icon platform-source source-${sourceKey(platform)}">${symbol}</span>`,
            platformLabel(platform),
            channels,
        );
    });
}

function renderSessionList() {
    const keyword = sessionFilter.value.trim().toLowerCase();
    const sessions = state.sessions
        .filter((session) => sessionMatchesPlatform(
            session, state.sessionSourceFilter, activeChannel(),
        ))
        .filter((session) => {
            if (!keyword) return true;
            const haystack = `${session.title || ""} ${session.cwd || ""} ${session.session_id} ${sourceLabel(session.source)} ${channelLabel(session.source)}`
                .toLowerCase();
            return haystack.includes(keyword);
        })
        .sort((a, b) => Number(b.recency_at || 0) - Number(a.recency_at || 0));
    sessionList.innerHTML = "";
    renderSessionPlatforms();
    const projects = sessionProjectGroups(sessions);
    if (!projects.length) {
        const empty = document.createElement("p");
        empty.className = "session-empty muted";
        empty.textContent = state.sessions.length
            ? "没有匹配的会话"
            : state.sessionsLoading
              ? "正在加载会话..."
              : "未发现会话";
        sessionList.appendChild(empty);
    }

    const renderSessionItem = (session, source, recent = false) => {
        const item = document.createElement("button");
        item.type = "button";
        const isActive = session.session_id === state.sessionId && source === state.source;
        item.className = "session-item" + (isActive ? " active" : "");
        item.setAttribute("aria-pressed", String(isActive));
        const title = session.title || session.cwd || "未命名会话";
        const channel = channelLabel(source);
        const project = sessionProjectPath(session);
        item.title = [title, project || "未识别项目", session.session_id].join(" · ");
        item.innerHTML = `
            <span class="session-item-main">
                <span class="session-item-radio" aria-hidden="true">${isActive ? "✓" : ""}</span>
                <span class="session-item-copy">
                    <strong>${escapeHtml(title)}</strong>
                    <span class="session-item-details">${sourceBadge(sessionPlatform(source), platformLabel(sessionPlatform(source)))}${channel ? `<span class="session-item-channel">${escapeHtml(channel)}</span>` : ""}<span class="session-item-id">${escapeHtml(shortId(session.session_id))}</span></span>
                    ${recent ? `<small class="session-item-cwd">${escapeHtml(project || "未识别项目")}</small>` : ""}
                </span>
            </span>
            <span class="session-item-meta">${escapeHtml(session.updated_at || "活跃时间未知")}</span>`;
        item.addEventListener("click", () => {
            closeSessionModal();
            bindSession(source, session.session_id);
        });
        return item;
    };

    if (state.sessionSourceFilter === "all" && !keyword && sessions.length) {
        const recentGroup = document.createElement("section");
        recentGroup.className = "session-group session-group-recent";
        const recent = recentSessions(sessions);
        recentGroup.innerHTML = `<div class="session-group-head"><span class="session-group-dot recent"></span><strong>最近使用 · 全平台</strong><span class="muted">${recent.length} 个</span></div>`;
        const recentItems = document.createElement("div");
        recentItems.className = "session-group-items";
        recent.forEach((session) => recentItems.appendChild(
            renderSessionItem(session, session.source || "", true),
        ));
        recentGroup.appendChild(recentItems);
        sessionList.appendChild(recentGroup);
    }

    projects.forEach((project) => {
        const items = project.sessions;
        const group = document.createElement("section");
        group.className = "session-group session-project-group";
        group.dataset.projectPath = project.path;
        const expanded = projectGroupExpanded(project.path);
        const canCreate = Boolean(project.path) && canCreateNewSession();
        group.innerHTML = `<div class="session-project-head${canCreate ? " has-create" : ""}">
            <div class="session-project-actions${canCreate ? " has-create" : ""}" role="group" aria-label="${escapeHtml(project.name)} 项目操作">
                <button class="session-project-action" type="button" data-project-action="toggle"
                    aria-expanded="${expanded}" aria-label="${expanded ? "收起项目会话" : "展开项目会话"}"
                    title="${expanded ? "收起项目会话" : "展开项目会话"}"><span class="session-project-chevron${expanded ? " expanded" : ""}" aria-hidden="true"></span></button>
                <button class="session-project-action" type="button" data-project-action="config"
                    aria-label="配置 ${escapeHtml(project.name)}" title="配置项目空间"${state.projectEnabled ? "" : " disabled"}>
                    <span class="session-project-settings" aria-hidden="true"><svg viewBox="0 0 24 24" focusable="false"><path d="M9.7 3.5h4.6l.7 2.3a7.5 7.5 0 0 1 1.6.9l2.3-.8 2.3 4-1.7 1.6a7.4 7.4 0 0 1 0 1.9l1.7 1.6-2.3 4-2.3-.8a7.5 7.5 0 0 1-1.6.9l-.7 2.3H9.7L9 19.1a7.5 7.5 0 0 1-1.6-.9l-2.3.8-2.3-4 1.7-1.6a7.4 7.4 0 0 1 0-1.9L2.8 10l2.3-4 2.3.8A7.5 7.5 0 0 1 9 5.8l.7-2.3Z"/><circle cx="12" cy="12.5" r="2.7"/></svg></span>
                </button>
                ${canCreate ? `<button class="session-project-action" type="button"
                    data-project-action="new" aria-label="在 ${escapeHtml(project.name)} 新建 Codex 会话"
                    title="新建 Codex 会话" aria-controls="session-new-project">
                    <span class="session-project-settings" aria-hidden="true"><svg
                        viewBox="0 0 24 24" focusable="false"><path
                        d="M20.5 11.5a9 9 0 0 1-9 9 9.3 9.3 0 0 1-3.7-.8L3 21l1.3-4.8a9 9 0 1 1 16.2-4.7Z"/>
                        <path d="M11.5 7v9m-4.5-4.5h9"/></svg></span>
                </button>` : ""}
            </div>
            <div class="session-project-main">
                <div class="session-project-title">
                    <span class="session-project-icon" aria-hidden="true">▱</span>
                    <strong>${escapeHtml(project.name)}</strong>
                    <span class="session-project-count">${items.length} 个会话</span>
                </div>
                <div class="session-project-path">${escapeHtml(project.path || "会话未提供可识别的项目路径")}</div>
                <div class="session-project-activity">最近活跃 · ${escapeHtml(items[0].updated_at || "未知")}</div>
            </div>
        </div>`;
        group.addEventListener("click", (event) => {
            const target = event.target?.closest?.("[data-project-action]") || event.target;
            const action = target?.dataset?.projectAction;
            if (!action) return;
            event.stopPropagation?.();
            if (action === "toggle") {
                setProjectGroupExpanded(group, project.path, !projectGroupExpanded(project.path));
            } else if (action === "config" && state.projectEnabled) {
                openProjectConfig(project);
            } else if (action === "new" && canCreate) {
                void openNewSessionProject(project);
            }
        });
        const groupItems = document.createElement("div");
        groupItems.className = "session-group-items";
        groupItems.classList.toggle("hidden", !expanded);
        group.projectItems = groupItems;
        items.forEach((session) => groupItems.appendChild(renderSessionItem(session, session.source || "")));
        group.appendChild(groupItems);
        sessionList.appendChild(group);
    });
    const total = state.sessions.length;
    const loadingSuffix = state.sessionsLoading ? " · 正在加载" : "";
    $("#session-count").textContent = keyword || state.sessionSourceFilter !== "all"
        ? `${sessions.length} / ${total} 个会话${loadingSuffix}`
        : total
          ? `${total} 个会话${loadingSuffix}`
          : state.sessionsLoading
            ? "正在加载会话..."
            : "未发现会话";
    renderLatestSessionAction();
}

function openSessionModal() {
    closeNewSessionProject();
    closeProjectConfig();
    renderSessionList();
    sessionModal.classList.remove("hidden");
    sessionFilter.focus();
}

function closeSessionModal() {
    sessionModal.classList.add("hidden");
    closeNewSessionProject();
    closeProjectConfig();
    sessionFilter.value = "";
    state.sessionSourceFilter = "all";
    platformChannelFilters.clear();
}

function bridgeOptionLabel(source, bridge) {
    const health = healthFor(source);
    const capabilities = capabilitiesFor(source);
    const enabled = bridge.enabled === false ? "停用" : "启用";
    const sendable = capabilities.send
        ? `可发送${capabilities.send_modes.length ? `(${capabilities.send_modes.join("/")})` : ""}`
        : "只读";
    return `${settingsSourceLabel(source, bridge)} · ${enabled} · ${healthLabel(health)} · ${sendable}`;
}

function settingsSourceLabel(source, bridge = bridgeFor(source)) {
    const label = bridge.label || SOURCE_LABELS[source] || humanizeIdentifier(source);
    const adapter = String(bridge.adapter || source).trim();
    if (adapter === "workbuddy" && !label.endsWith("（只读）")) {
        return `${label}（只读）`;
    }
    return label;
}

function bridgeChildPathFields(source, bridge) {
    return SettingsModelApi.bridgeChildPathFields(source, bridge);
}

function visibleBridgeFields(source, bridge) {
    const keys = SettingsModelApi.visibleBridgeFieldKeys(source, bridge);
    return BRIDGE_FIELDS.filter((field) => keys.has(field.key));
}

function bridgeFieldsHtml(source, bridge) {
    const visibleKeys = new Set(visibleBridgeFields(source, bridge).map((field) => field.key));
    const childPaths = new Set(bridgeChildPathFields(source, bridge));
    return BRIDGE_FIELDS
        .filter((field) => visibleKeys.has(field.key))
        .map((field) => `
            <label class="settings-field">
                <span>${field.label}</span>
                <input type="${field.type || "text"}" data-field="${field.key}"
                    value="${escapeHtml(bridge[field.key] ?? "")}"
                    placeholder="${escapeHtml(childPaths.has(field.key)
                        ? "留空时跟随主目录" : field.placeholder || "")}"
                    ${field.inputMode ? `inputmode="${field.inputMode}"` : ""}
                    ${field.min ? `min="${field.min}"` : ""}>
            </label>`)
        .join("");
}

function modelSelectionConfigFor(bridge) {
    return SettingsModelApi.modelSelectionConfig(bridge);
}

function modelSelectionHtml(source, bridge) {
    const capability = capabilitiesFor(source).model_selection;
    const config = modelSelectionConfigFor(bridge);
    if (capability.mode === "dynamic") {
        const options = capability.options.map((option) => (
            `<option value="${escapeHtml(option.id)}">${escapeHtml(option.label)}</option>`
        )).join("");
        const listId = `model-options-${sourceKey(source)}`;
        return `
            <div class="settings-model" data-model-section>
                <div class="settings-model-head">
                    <strong>模型选择</strong>
                    <span class="capability-badge on">可配置</span>
                </div>
                <label class="settings-field">
                    <span>取值方式</span>
                    <select data-model-mode>
                        <option value="bridge_default" ${config.mode === "bridge_default" ? "selected" : ""}>跟随会话默认</option>
                        <option value="explicit" ${config.mode === "explicit" ? "selected" : ""}>指定模型</option>
                    </select>
                </label>
                <label class="settings-field">
                    <span>模型 ID</span>
                    <input data-model-id list="${escapeHtml(listId)}"
                        value="${escapeHtml(config.model_id)}"
                        placeholder="${escapeHtml(capability.options[0]?.id || "模型名称")}">
                </label>
                <datalist id="${escapeHtml(listId)}">${options}</datalist>
                ${capability.reason ? `<p class="settings-model-note">${escapeHtml(capability.reason)}</p>` : ""}
            </div>`;
    }
    if (capability.mode === "fixed") {
        return `
            <div class="settings-model" data-model-section>
                <div class="settings-model-head">
                    <strong>模型选择</strong>
                    <span class="capability-badge on">跟随会话</span>
                </div>
                <p class="settings-model-fixed" data-model-source="${escapeHtml(source)}">${escapeHtml(
                    targetModelText(source),
                )}</p>
                <p class="settings-model-note">跟随目标会话模型；Sidecar 不支持覆盖模型。</p>
                ${capability.reason ? `<p class="settings-model-note">${escapeHtml(capability.reason)}</p>` : ""}
            </div>`;
    }
    return `
        <div class="settings-model" data-model-section>
            <div class="settings-model-head">
                <strong>模型选择</strong>
                <span class="capability-badge off">不可用</span>
            </div>
            <p class="settings-model-note">${escapeHtml(capability.reason || "当前桥接不支持模型选择。")}</p>
        </div>`;
}

function bindModelSelectionControls(detail) {
    const mode = detail.querySelector("[data-model-mode]");
    const modelId = detail.querySelector("[data-model-id]");
    if (!mode || !modelId) return;
    const sync = () => {
        modelId.disabled = mode.value !== "explicit";
    };
    mode.addEventListener("change", sync);
    sync();
}

function renderBridgeDetail(source) {
    const detail = $("#bridge-detail");
    if (!detail) return;
    const bridge = state.bridges[source] || {};
    const health = healthFor(source);
    const enabledHtml = `
        <label class="settings-enabled">
            <input type="checkbox" data-field="enabled" ${bridge.enabled === false ? "" : "checked"}>
            <span>启用</span>
        </label>`;
    const readOnlyHtml = `
        <label class="settings-check">
            <input type="checkbox" data-field="read_only" ${bridge.read_only === true ? "checked" : ""}>
            <span>只读桥接</span>
            <small>开启后禁止向该来源发送内容</small>
        </label>`;
    detail.innerHTML = `
        <div class="settings-section" data-source="${escapeHtml(source)}">
            <div class="settings-section-head">
                ${sourceBadge(source, settingsSourceLabel(source, bridge))}
                <strong>${escapeHtml(settingsSourceLabel(source, bridge))}</strong>
                <span class="settings-source-id">${escapeHtml(source)}</span>
                ${enabledHtml}
            </div>
            <div class="settings-badges">
                ${healthBadge(source)}
                <span class="capability-list">${capabilityBadges(source)}</span>
            </div>
            ${health.message ? `<p class="settings-health-message">${escapeHtml(health.message)}</p>` : ""}
            ${modelSelectionHtml(source, bridge)}
            <div class="settings-grid">${bridgeFieldsHtml(source, bridge)}</div>
            ${readOnlyHtml}
        </div>`;
    bindModelSelectionControls(detail);
}

function captureBridgeForm() {
    const section = settingsBody.querySelector(".settings-section");
    if (!section) return null;
    const source = section.dataset.source;
    const bridge = state.bridges[source] || {};
    const childPaths = new Set(bridgeChildPathFields(source, bridge));
    const enabled = section.querySelector('[data-field="enabled"]');
    const readOnly = section.querySelector('[data-field="read_only"]');
    bridge.enabled = Boolean(enabled && enabled.checked);
    bridge.read_only = Boolean(readOnly && readOnly.checked);
    const modelMode = section.querySelector("[data-model-mode]");
    if (modelMode) {
        const modelId = section.querySelector("[data-model-id]");
        const mode = modelMode.value === "explicit" ? "explicit" : "bridge_default";
        const value = modelId ? modelId.value.trim() : "";
        if (mode === "explicit" && !value) {
            throw new Error(`${source} 指定模型时必须填写模型 ID`);
        }
        bridge.model_selection = {
            mode,
            model_id: mode === "explicit" ? value : "",
        };
    }
    section.querySelectorAll('input[data-field]:not([type="checkbox"])').forEach((input) => {
        const field = input.dataset.field;
        const value = input.value.trim();
        if (!value) {
            if (field === "auth_ref" || childPaths.has(field)) bridge[field] = "";
            else delete bridge[field];
            return;
        }
        if (field === "timeout_ms" || field === "retry_count") {
            const number = Number(value);
            const minimum = field === "retry_count" ? 0 : 1;
            if (!Number.isFinite(number) || number < minimum || !Number.isInteger(number)) {
                throw new Error(`${source} 的 ${field} 必须是${minimum === 0 ? "非负" : "正"}整数`);
            }
            bridge[field] = number;
            return;
        }
        bridge[field] = value;
    });
    state.bridges[source] = bridge;
    return source;
}

function renderSettings(bridges) {
    const sources = Object.keys(bridges);
    if (!sources.length) {
        settingsBody.innerHTML = '<p class="session-empty muted">暂无桥接配置</p>';
        return;
    }
    if (!sources.includes(state.selectedBridgeSource)) {
        state.selectedBridgeSource = sources.includes(state.source) ? state.source : sources[0];
    }
    const options = sources.map((source) => {
        const label = bridgeOptionLabel(source, bridges[source] || {});
        return `<option value="${escapeHtml(source)}" ${source === state.selectedBridgeSource ? "selected" : ""}>${escapeHtml(label)}</option>`;
    }).join("");
    settingsBody.innerHTML = `
        <div class="settings-picker">
            <label class="settings-picker-label" for="bridge-selector">桥接来源</label>
            <select id="bridge-selector" class="bridge-selector">${options}</select>
            <span class="settings-picker-hint">${sources.length} 个桥接 · 选择后查看详细配置</span>
        </div>
        <div id="bridge-detail"></div>`;
    $("#bridge-selector").addEventListener("change", (event) => {
        try {
            captureBridgeForm();
        } catch (error) {
            showToast(error.message);
            event.target.value = state.selectedBridgeSource;
            return;
        }
        state.selectedBridgeSource = event.target.value;
        renderBridgeDetail(state.selectedBridgeSource);
    });
    renderBridgeDetail(state.selectedBridgeSource);
}

function isLoopbackHostname(hostname) {
    return ["127.0.0.1", "localhost", "::1"].includes(hostname);
}

function resolveApiBase() {
    const raw = new URLSearchParams(window.location.search).get("api");
    const fallback = isLoopbackHostname(window.location.hostname)
        ? ""
        : "http://127.0.0.1:9876";
    if (!raw) return fallback;
    try {
        const parsed = new URL(raw, window.location.href);
        if (!["http:", "https:"].includes(parsed.protocol)) return fallback;
        if (!isLoopbackHostname(parsed.hostname)) return fallback;
        return parsed.origin;
    } catch {
        return fallback;
    }
}

const API_BASE = resolveApiBase();

function apiRequestUrl(url) {
    return API_BASE ? new URL(url, `${API_BASE}/`).toString() : url;
}

function renderConnectorStatus(status, label, title = "") {
    if (!connectorStatus) return;
    connectorStatus.className = `pill connector ${status}`;
    connectorStatus.textContent = label;
    connectorStatus.title = title;
}

async function loadBootstrap() {
    try {
        const data = await fetchJson("/api/bootstrap");
        state.connector = {
            status: "available",
            version: String(data.version || ""),
            apiBase: String(data.api_base || API_BASE || window.location.origin),
        };
        renderConnectorStatus(
            "available",
            "本机连接器 · 已连接",
            `API：${state.connector.apiBase}`,
        );
        return data;
    } catch (error) {
        state.connector = { status: "unavailable", version: "", apiBase: API_BASE };
        renderConnectorStatus(
            "unavailable",
            "本机连接器 · 未连接",
            error.message || "无法连接本机 Prompt Sidecar 服务",
        );
        return null;
    }
}

async function fetchJson(url, options = {}) {
    const response = await fetch(apiRequestUrl(url), { cache: "no-store", ...options });
    const data = await response.json();
    if (!response.ok) {
        const error = new Error(data.error || `请求失败 (${response.status})`);
        error.code = data.error_code || "";
        error.status = response.status;
        error.data = data;
        throw error;
    }
    return data;
}

function onboardingSeen() {
    return ["complete", "dismissed"].includes(storageGet(ONBOARDING_STORAGE_KEY));
}

function setOnboardingState(value) {
    storageSet(ONBOARDING_STORAGE_KEY, value);
}

function safeInstallerUrl(value) {
    try {
        const parsed = new URL(value);
        return parsed.protocol === "https:" ? parsed.toString() : INSTALLER_URL;
    } catch {
        return INSTALLER_URL;
    }
}

function polishModelStatusLabel(status) {
    return {
        follow: "跟随 Codex",
        pending: "待验证",
        verified: "可用",
        unavailable: "不可用",
    }[status] || "待验证";
}

function effectivePolishModelSelection() {
    const preference = state.polishModelPreference;
    if (preference.mode === "explicit" && preference.modelId) {
        return {
            mode: "explicit",
            provider: preference.provider,
            modelId: preference.modelId,
            status: preference.status === "verified" ? "verified" : "pending",
        };
    }
    return {
        mode: "follow",
        provider: state.codexModelProvider,
        modelId: state.model,
        status: state.model ? "follow" : "unavailable",
    };
}

function polishModelRequestFields(selection) {
    return selection.mode === "explicit" ? {
        polish_provider: selection.provider,
        polish_model: selection.modelId,
    } : {};
}

function renderPolishModelLabel() {
    if (!polishModelLabel) return;
    const selection = effectivePolishModelSelection();
    const model = selection.modelId || "未配置";
    polishModelLabel.textContent =
        `润色模型 · ${model}（${polishModelStatusLabel(selection.status)}）`;
    const provider = selection.provider ? `Provider：${selection.provider}` : "";
    const statusHint = selection.status === "pending"
        ? "首次润色草稿或分析下一步成功后确认可用。"
        : selection.mode === "follow"
            ? "跟随 Codex 当前生效配置。"
            : "该模型已成功完成生成。";
    $("#open-polish-model").title = [provider, statusHint].filter(Boolean).join(" · ");
}

function setPolishModelStatus(status, message) {
    polishModelStatusEl.className = `polish-model-status ${status}`;
    polishModelStatusEl.textContent = message;
}

function setPolishModelModalMode(mode) {
    const explicit = mode === "explicit";
    $("#polish-model-follow").classList.toggle("active", !explicit);
    $("#polish-model-manual").classList.toggle("active", explicit);
    $("#polish-model-follow").setAttribute("aria-selected", String(!explicit));
    $("#polish-model-manual").setAttribute("aria-selected", String(explicit));
    $("#polish-model-follow-panel").classList.toggle("hidden", explicit);
    $("#polish-model-explicit-panel").classList.toggle("hidden", !explicit);
    if (state.polishModelDraft) state.polishModelDraft.mode = explicit ? "explicit" : "follow";
}

function renderPolishProviderModels() {
    const query = String(polishModelSearch.value || "").trim().toLowerCase();
    const models = state.polishProviderModels.filter((model) => {
        if (!query) return true;
        return model.id.toLowerCase().includes(query)
            || model.label.toLowerCase().includes(query);
    });
    polishModelList.innerHTML = "";
    if (!models.length) {
        const empty = document.createElement("p");
        empty.className = "session-empty muted";
        empty.textContent = query
            ? "没有匹配的模型。"
            : "未读取到模型目录，可在下方手动输入模型 ID。";
        polishModelList.appendChild(empty);
        return;
    }
    models.forEach((model) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "polish-model-option";
        button.classList.toggle("selected", state.polishModelDraft?.modelId === model.id);
        button.innerHTML = `
            <strong>${escapeHtml(model.id)}</strong>
            <small>${escapeHtml(model.label === model.id ? "可用模型" : model.label)}</small>`;
        button.addEventListener("click", () => {
            state.polishModelDraft.modelId = model.id;
            polishModelIdInput.value = model.id;
            renderPolishProviderModels();
            setPolishModelStatus("pending", `已选择 ${model.id}，首次生成时验证。`);
        });
        polishModelList.appendChild(button);
    });
}

async function loadPolishProviderModels(provider) {
    if (!provider) return;
    setPolishModelStatus("", `正在读取 ${provider} 的模型目录...`);
    try {
        const data = await fetchJson(
            `/api/polish-models?provider=${encodeURIComponent(provider)}`,
        );
        state.polishModelCatalog = data;
        state.polishProviderModels = Array.isArray(data.models) ? data.models : [];
        renderPolishProviderModels();
        setPolishModelStatus(
            data.models?.length ? "pending" : "",
            data.models?.length
                ? `读取到 ${data.models.length} 个模型。选择后点击“选择模型”。`
                : "该 Provider 没有返回模型目录，请手动输入模型 ID。",
        );
    } catch (error) {
        state.polishProviderModels = [];
        renderPolishProviderModels();
        setPolishModelStatus("error", error.message || "模型目录读取失败");
    }
}

async function openPolishModelModal() {
    polishModelModal.classList.remove("hidden");
    setPolishModelStatus("", "正在读取 Codex Provider 配置...");
    try {
        const catalog = await fetchJson("/api/polish-models");
        state.polishModelCatalog = catalog;
        state.codexModelProvider = catalog.active_provider || state.codexModelProvider;
        state.model = catalog.active_model_id || state.model;
        polishFollowModelEl.textContent = catalog.active_model_id || "未配置";
        polishFollowProviderEl.textContent = catalog.active_provider
            ? `Provider：${catalog.active_provider}`
            : "";
        const providers = Array.isArray(catalog.providers) ? catalog.providers : [];
        polishProviderSelect.innerHTML = providers.map((provider) => (
            `<option value="${escapeHtml(provider.id)}">${escapeHtml(provider.label)}${provider.has_auth ? "" : " · 缺少认证"}</option>`
        )).join("");
        const preference = state.polishModelPreference;
        const selectedProvider = preference.provider || catalog.active_provider || providers[0]?.id || "";
        if (selectedProvider) polishProviderSelect.value = selectedProvider;
        state.polishModelDraft = {
            mode: preference.mode,
            provider: selectedProvider,
            modelId: preference.modelId,
        };
        polishModelIdInput.value = preference.modelId || "";
        polishModelSearch.value = "";
        setPolishModelModalMode(preference.mode);
        renderPolishModelLabel();
        if (preference.mode === "explicit") {
            await loadPolishProviderModels(selectedProvider);
        } else {
            setPolishModelStatus("", "跟随 Codex 当前 Provider 和模型，不额外发起调用。");
        }
    } catch (error) {
        setPolishModelStatus("error", error.message || "读取模型配置失败");
    }
}

function closePolishModelModal() {
    polishModelModal.classList.add("hidden");
}

function applyPolishModelSelection() {
    const draft = state.polishModelDraft || {};
    if (draft.mode === "explicit") {
        draft.provider = String(polishProviderSelect.value || "").trim();
        draft.modelId = String(polishModelIdInput.value || draft.modelId || "").trim();
        if (!draft.provider || !draft.modelId) {
            setPolishModelStatus("error", "请选择 Provider 并填写模型 ID。");
            return;
        }
    }
    const current = effectivePolishModelSelection();
    const lastGood = current.status === "pending" || !current.modelId
        ? state.polishModelPreference.lastGood
        : {
            mode: current.mode,
            provider: current.provider,
            modelId: current.modelId,
            status: current.mode === "follow" ? "follow" : "verified",
        };
    const sameVerified = draft.mode === "explicit"
        && current.mode === "explicit"
        && current.provider === draft.provider
        && current.modelId === draft.modelId
        && current.status === "verified";
    persistPolishModelPreference({
        mode: draft.mode,
        provider: draft.mode === "explicit" ? draft.provider : "",
        modelId: draft.mode === "explicit" ? draft.modelId : "",
        status: draft.mode === "follow" ? "follow" : (sameVerified ? "verified" : "pending"),
        lastGood,
    });
    closePolishModelModal();
    const selected = effectivePolishModelSelection();
    showToast(
        selected.mode === "follow"
            ? "润色模型将跟随 Codex 当前配置"
            : `${selected.modelId} 已设为待验证模型`,
    );
}

function confirmPolishModelAfterSuccess(data = {}) {
    const preference = state.polishModelPreference;
    if (preference.mode !== "explicit" || preference.status !== "pending") return;
    if (
        data.polish_provider
        && data.polish_provider !== preference.provider
    ) return;
    if (data.polish_model && data.polish_model !== preference.modelId) return;
    persistPolishModelPreference({ ...preference, status: "verified" });
    showToast("润色模型验证成功，已保留此模型");
}

function revertPolishModelAfterFailure() {
    const preference = state.polishModelPreference;
    if (preference.mode !== "explicit") return false;
    const fallback = preference.lastGood;
    if (fallback?.modelId) {
        persistPolishModelPreference({
            mode: fallback.mode,
            provider: fallback.provider,
            modelId: fallback.modelId,
            status: fallback.status === "verified" ? "verified" : "follow",
            lastGood: null,
        });
    } else {
        persistPolishModelPreference({ mode: "follow", status: "follow", lastGood: null });
    }
    return true;
}

function installModeLabel(mode) {
    return {
        "managed-copy": "独立安装副本",
        "local-checkout": "本地源码",
        "launch-agent": "常驻服务",
    }[String(mode || "").trim()] || humanizeIdentifier(mode || "未知");
}

function renderInstallStatus(data = null) {
    const connected = state.connector.status === "available";
    const installerUrl = safeInstallerUrl(data?.installer_url || INSTALLER_URL);
    installerDownload.href = installerUrl;
    installerCommandEl.textContent = String(data?.installer_command || INSTALLER_COMMAND);
    if (!connected) {
        installStatusEl.className = "onboarding-status unavailable";
        installStatusEl.textContent = "未连接";
        installMessageEl.textContent =
            "未检测到 Prompt Sidecar Local。下载安装器并运行，或复制安装命令。";
        return;
    }
    installStatusEl.className = "onboarding-status ready";
    installStatusEl.textContent = data?.installed ? "已安装" : "已连接";
    const mode = data?.install_mode ? `方式：${installModeLabel(data.install_mode)} · ` : "";
    const version = data?.version ? `版本 ${data.version}` : `版本 ${state.connector.version || "未知"}`;
    installMessageEl.textContent =
        `Prompt Sidecar Local 正在运行。${mode}${version}。` +
        (data?.config_path ? ` 配置：${data.config_path}` : "");
}

function agentHealthLabel(agent) {
    const health = agent?.health && typeof agent.health === "object" ? agent.health : {};
    if (agent?.detected) return agent.session_count ? `${agent.session_count} 个会话` : "Agent 可用";
    if (!agent?.enabled) return "未启用";
    return healthLabel(health);
}

function renderAgentDiscovery(data = null) {
    const agents = Array.isArray(data?.agents) ? data.agents : [];
    const visible = agents.filter((agent) => agent.detected || agent.enabled);
    discoveryList.innerHTML = "";
    if (!visible.length) {
        const empty = document.createElement("p");
        empty.className = "session-empty muted";
        empty.textContent = state.connector.status === "available"
            ? "没有发现可用 Agent，请展开手动目录配置。"
            : "本机服务连接后自动扫描。";
        discoveryList.appendChild(empty);
    }
    visible.forEach((agent) => {
        const card = document.createElement("div");
        card.className = "agent-discovery-card";
        const path = String(agent.configured_path || "");
        const latest = agent.latest_session || {};
        const detail = latest.title || latest.cwd || path || "尚未发现会话";
        card.innerHTML = `
            <div class="agent-discovery-copy">
                <div class="agent-discovery-title">
                    <span class="agent-dot ${agent.detected ? "detected" : ""}"></span>
                    <span>${escapeHtml(agent.label || agent.source)}</span>
                    <span class="muted">${escapeHtml(agentHealthLabel(agent))}</span>
                </div>
                <div class="agent-discovery-meta">${escapeHtml(detail)}</div>
                ${path ? `<div class="agent-discovery-path" title="${escapeHtml(path)}">${escapeHtml(path)}</div>` : ""}
            </div>
            <div class="agent-discovery-actions">
                <button class="small-button ghost" type="button" data-agent-action="path" data-source="${escapeHtml(agent.source)}">配置路径</button>
                <button class="small-button" type="button" data-agent-action="sessions" data-source="${escapeHtml(agent.source)}" ${agent.session_count ? "" : "disabled"}>查看会话</button>
            </div>`;
        discoveryList.appendChild(card);
        card.querySelectorAll("[data-agent-action]").forEach((button) => {
            button.addEventListener("click", () => {
                const source = button.dataset.source || "";
                if (button.dataset.agentAction === "path") {
                    closeOnboardingModal("dismissed");
                    openSettingsModal(source);
                } else {
                    closeOnboardingModal("complete");
                    loadSessions().then(openSessionModal);
                }
            });
        });
    });

    manualSourceEl.innerHTML = visible.map((agent) => (
        `<option value="${escapeHtml(agent.source)}">${escapeHtml(agent.label || agent.source)}</option>`
    )).join("");
    const current = visible.find((agent) => agent.source === manualSourceEl.value) || visible[0];
    if (current) {
        manualSourceEl.value = current.source;
        manualHomeEl.value = String(current.configured_path || "");
    }
    onboardingSummary.textContent = state.connector.status === "available"
        ? `发现 ${data?.detected_count || 0} 个 Agent，共 ${data?.session_count || 0} 个会话`
        : "本机服务尚未连接";
}

async function loadOnboarding() {
    onboardingModal.classList.remove("hidden");
    renderConnectorStatus("checking", "本机连接器 · 检测中");
    installStatusEl.className = "onboarding-status checking";
    installStatusEl.textContent = "检测中";
    onboardingSummary.textContent = "正在检查本机服务...";
    await loadBootstrap();
    if (state.connector.status !== "available") {
        state.installStatus = null;
        state.discovery = null;
        renderInstallStatus();
        renderAgentDiscovery();
        return;
    }
    const [installResult, discoveryResult] = await Promise.allSettled([
        fetchJson("/api/install-status"),
        fetchJson("/api/discovery"),
    ]);
    state.installStatus = installResult.status === "fulfilled" ? installResult.value : null;
    state.discovery = discoveryResult.status === "fulfilled" ? discoveryResult.value : null;
    renderInstallStatus(state.installStatus);
    renderAgentDiscovery(state.discovery);
    if (discoveryResult.status === "rejected") {
        onboardingSummary.textContent = discoveryResult.reason?.message || "Agent 扫描失败";
    }
}

async function openOnboardingModal({ automatic = false } = {}) {
    if (state.onboardingBusy) return;
    state.onboardingBusy = true;
    closeSessionModal();
    onboardingModal.dataset.automatic = automatic ? "true" : "false";
    try {
        await loadOnboarding();
    } finally {
        state.onboardingBusy = false;
    }
}

function closeOnboardingModal(stateValue = "dismissed") {
    onboardingModal.classList.add("hidden");
    setOnboardingState(stateValue);
}

async function copyText(text, successMessage) {
    let copied = false;
    try {
        await navigator.clipboard.writeText(text);
        copied = true;
    } catch {
        const helper = document.createElement("textarea");
        helper.value = text;
        document.body?.appendChild(helper);
        helper.select?.();
        copied = Boolean(document.execCommand?.("copy"));
        helper.remove?.();
    }
    showToast(copied ? successMessage : "复制失败，请手动选择文本");
    return copied;
}

async function saveManualAgentPath() {
    const source = manualSourceEl.value;
    const home = manualHomeEl.value.trim();
    if (!source || !home) {
        showToast("请选择 Agent 并填写本机会话目录");
        return;
    }
    const button = $("#manual-path-save");
    button.disabled = true;
    try {
        const config = await fetchJson("/api/config");
        const bridge = config.bridges?.[source];
        if (!bridge || typeof bridge !== "object") throw new Error("未找到该 Agent 的桥接配置");
        const payload = { ...bridge, enabled: true, home };
        const saved = await fetchJson("/api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bridges: { [source]: payload } }),
        });
        applyBridgeConfig(saved);
        await loadBridgeStatus();
        await loadSessions();
        await loadOnboarding();
        showToast("Agent 会话目录已保存");
    } catch (error) {
        showToast(error.message || "保存 Agent 路径失败");
    } finally {
        button.disabled = false;
    }
}

function useFallbackContext() {
    const value = fallbackContextEl.value.trim();
    if (!value) {
        showToast("先粘贴 Agent 导出的任务交接单");
        fallbackContextEl.focus();
        return;
    }
    state.fallbackContext = value;
    storageSet(FALLBACK_CONTEXT_STORAGE_KEY, value);
    contextMeta.textContent = `手动交接单 · ${value.length} 字`;
    contextPreview.textContent = value;
    bindingNote.textContent = "已使用 Agent 导出的任务上下文";
    closeOnboardingModal("complete");
    showToast("任务交接单已用于下一次润色");
}

function maybeOpenOnboarding() {
    if (onboardingSeen()) return;
    void openOnboardingModal({ automatic: true });
}

const promptLabels = {
    modes: {
        quick: "快速", structured: "结构化", agent: "Agent",
        system: "系统提示词", review: "审查",
    },
    styles: { concise: "精简", standard: "标准", detailed: "详细" },
};

function copyPromptConfig(data) {
    return JSON.parse(JSON.stringify(data));
}

function promptConfigValues() {
    return state.promptConfigDraft;
}

function normalizePromptUser(value) {
    const user = String(value || "").trim();
    if (!/^[A-Za-z0-9._@-]{1,64}$/.test(user)) {
        throw new Error("用户标识需为 1–64 个字母、数字、点、下划线、@ 或连字符");
    }
    return user;
}

function initializePromptUser() {
    const queryUser = new URLSearchParams(window.location.search).get("user");
    const storedUser = storageGet(PROMPT_USER_STORAGE_KEY);
    try {
        state.promptUser = normalizePromptUser(queryUser || storedUser || "local");
    } catch {
        state.promptUser = "local";
    }
}

function updatePromptUserUrl(user) {
    const url = new URL(window.location.href);
    if (user === "local") url.searchParams.delete("user");
    else url.searchParams.set("user", user);
    history.replaceState(null, "", url);
}

function promptApiUrl(url) {
    const absolute = new URL(apiRequestUrl(url), window.location.href);
    absolute.searchParams.set("user", state.promptUser);
    return absolute.toString();
}

function promptRequestOptions(options = {}) {
    return {
        ...options,
        headers: {
            [PROMPT_USER_HEADER]: state.promptUser,
            ...(options.headers || {}),
        },
    };
}

const promptEditableControls = [
    "#prompt-config-kind",
    "#prompt-config-item",
    "#prompt-template",
    "#prompt-preferences",
    "#prompt-default-mode",
    "#prompt-default-style",
    "#prompt-default-structure",
    "#prompt-reset-current",
    "#prompt-reset-preferences",
    "#prompt-settings-save",
    "#prompt-config-user",
    "#prompt-config-switch-user",
    "#prompt-config-export",
    "#prompt-config-import",
];

function setPromptConfigStatus(status, message = "") {
    state.promptConfigStatus = status;
    state.promptConfigError = message;
    const loading = status === "loading";
    const failed = status === "error";
    promptConfigStatusEl.textContent = loading
        ? "正在读取配置..."
        : failed
            ? `读取配置失败：${message || "未知错误"}`
            : message || "配置已读取，可编辑当前生效值";
    promptConfigRetry.classList.toggle("hidden", !failed);
    promptEditableControls.forEach((selector) => {
        $(selector).disabled = status !== "ready";
    });
}

function refreshPromptDirtyHint() {
    if (state.promptConfigStatus !== "ready" || !state.promptConfigDraft) return;
    const dirty = state.promptConfigBaseline
        ? JSON.stringify(state.promptConfigDraft) !== state.promptConfigBaseline
        : false;
    setPromptConfigStatus(
        "ready",
        dirty
            ? "有未保存的修改，点击保存后生效"
            : "配置已读取，可编辑当前生效值",
    );
}

function applyPromptDefaults() {
    const effective = promptConfigValues();
    if (!effective) return;
    if (!state.modeSelectedManually) state.mode = effective.defaults.mode;
    if (!state.outputStyleSelectedManually) {
        state.outputStyle = effective.defaults.style;
    }
    if (!state.outputStructureSelectedManually) {
        state.outputStructure = effective.defaults.output_structure.join(",");
    }
    $("#output-structure").value = state.outputStructure;
    $("#output-style").value = state.outputStyle;
    document.querySelectorAll(".mode").forEach((button) => {
        button.classList.toggle("active", button.dataset.mode === state.mode);
    });
}

function renderPromptConfigSelectors() {
    const kindEl = $("#prompt-config-kind");
    const kind = kindEl.value || "modes";
    kindEl.value = kind;
    const itemEl = $("#prompt-config-item");
    const keys = Object.keys(promptConfigValues()[kind]);
    itemEl.innerHTML = keys.map((key) => {
        const label = promptLabels[kind][key] || key;
        return `<option value="${key}">${label} · ${promptSourceLabel(kind, key)}</option>`;
    }).join("");
    if (!itemEl.value) itemEl.value = keys[0] || "";
    renderPromptTemplate();
}

function renderPromptTemplate() {
    const effective = promptConfigValues();
    if (!effective) return;
    const kind = $("#prompt-config-kind").value || "modes";
    const key = $("#prompt-config-item").value;
    promptTemplateEl.value = effective[kind][key] || "";
    promptPreferencesEl.value = effective.general_preferences || "";
    const source = promptConfigSource(kind, key);
    const custom = source === "custom";
    promptConfigOrigin.textContent = custom
        ? "已自定义 · 当前使用本机覆盖"
        : "内置默认 · 修改后保存为个人覆盖";
    promptConfigOrigin.className = `prompt-config-origin ${custom ? "custom" : "builtin"}`;
    renderPromptPreview();
}

function promptConfigSource(kind, key) {
    const declared = state.promptConfig?.sources?.[kind]?.[key];
    if (declared === "custom" || declared === "builtin") return declared;
    const effective = state.promptConfig?.effective?.[kind]?.[key];
    const builtin = state.promptConfig?.builtins?.[kind]?.[key];
    return effective !== builtin ? "custom" : "builtin";
}

function promptSourceLabel(kind, key) {
    return promptConfigSource(kind, key) === "custom" ? "已有自定义" : "内置默认";
}

function renderPromptPreview() {
    const effective = promptConfigValues();
    if (!effective) return;
    const defaults = effective.defaults;
    const mode = defaults.mode;
    const style = defaults.style;
    promptPreviewEl.textContent = [
        `默认模式：${promptLabels.modes[mode] || mode}`,
        `默认风格：${promptLabels.styles[style] || style}`,
        `默认结构：${defaults.output_structure.join("、")}`,
        "",
        `模式规则：${effective.modes[mode]}`,
        "",
        `风格规则：${effective.styles[style]}`,
        "",
        `通用偏好：${effective.general_preferences || "（未配置通用偏好）"}`,
    ].join("\n");
}

function updatePromptConfigFromForm() {
    const effective = promptConfigValues();
    if (!effective) return;
    const kind = $("#prompt-config-kind").value || "modes";
    const key = $("#prompt-config-item").value || Object.keys(effective[kind])[0];
    effective[kind][key] = promptTemplateEl.value;
    effective.general_preferences = promptPreferencesEl.value;
    effective.defaults.mode = $("#prompt-default-mode").value;
    effective.defaults.style = $("#prompt-default-style").value;
    effective.defaults.output_structure = normalizePromptStructure(
        $("#prompt-default-structure").value,
    );
    renderPromptPreview();
    refreshPromptDirtyHint();
}

function normalizePromptStructure(value) {
    const parts = String(value || "").split(/[,，、|\n]+/)
        .map((part) => part.trim()).filter(Boolean).slice(0, 8);
    return parts.length ? parts : ["结论", "变更", "验证", "限制", "下一步"];
}

function renderPromptSettingsDialog() {
    const effective = promptConfigValues();
    if (!effective) return;
    $("#prompt-default-mode").innerHTML = Object.keys(promptLabels.modes).map((key) => (
        `<option value="${key}">${promptLabels.modes[key]}</option>`
    )).join("");
    $("#prompt-default-style").innerHTML = Object.keys(promptLabels.styles).map((key) => (
        `<option value="${key}">${promptLabels.styles[key]}</option>`
    )).join("");
    $("#prompt-default-mode").value = effective.defaults.mode;
    $("#prompt-default-style").value = effective.defaults.style;
    $("#prompt-default-structure").value = effective.defaults.output_structure.join(",");
    promptUserEl.value = state.promptUser;
    renderPromptConfigSelectors();
    setPromptConfigStatus("ready", `用户 ${state.promptUser} · 可编辑当前生效值`);
}

async function loadPromptConfig() {
    setPromptConfigStatus("loading");
    let timeoutId = null;
    try {
        const timeout = new Promise((_, reject) => {
            timeoutId = setTimeout(() => {
                reject(new Error("读取超时，请检查本机服务后重试"));
            }, 8000);
        });
        const data = await Promise.race([
            fetchJson(
                promptApiUrl("/api/prompt-config"),
                promptRequestOptions(),
            ),
            timeout,
        ]);
        state.promptUser = normalizePromptUser(data.user_id || state.promptUser);
        state.promptConfig = copyPromptConfig(data);
        state.promptConfigDraft = copyPromptConfig(data.effective);
        state.promptConfigBaseline = JSON.stringify(data.effective);
        applyPromptDefaults();
        renderPromptSettingsDialog();
        return data;
    } catch (error) {
        state.promptConfig = null;
        state.promptConfigDraft = null;
        state.promptConfigBaseline = "";
        promptTemplateEl.value = "";
        promptPreferencesEl.value = "";
        promptPreviewEl.textContent = "";
        promptConfigOrigin.textContent = "配置尚未加载";
        promptConfigOrigin.className = "prompt-config-origin error";
        setPromptConfigStatus("error", error.message || "无法读取提示词配置");
        showToast(error.message || "读取提示词配置失败");
        return null;
    } finally {
        if (timeoutId !== null) clearTimeout(timeoutId);
        renderContextOverview();
    }
}

async function openPromptSettingsModal() {
    promptSettingsModal.classList.remove("hidden");
    await loadPromptConfig();
}

function closePromptSettingsModal() {
    promptSettingsModal.classList.add("hidden");
}

async function savePromptSettings() {
    if (
        !state.promptConfig
        || !state.promptConfigDraft
        || state.promptConfigStatus !== "ready"
    ) return;
    updatePromptConfigFromForm();
    const saveButton = $("#prompt-settings-save");
    saveButton.disabled = true;
    try {
        const data = await fetchJson(
            promptApiUrl("/api/prompt-config"),
            promptRequestOptions({
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(state.promptConfigDraft),
            }),
        );
        state.promptConfig = copyPromptConfig(data);
        state.promptConfigDraft = copyPromptConfig(data.effective);
        applyPromptDefaults();
        setPromptConfigStatus("ready", "提示词配置已保存");
        renderContextOverview();
        closePromptSettingsModal();
        showToast("提示词配置已保存并生效");
    } catch (error) {
        showToast(error.message || "保存提示词配置失败");
    } finally {
        saveButton.disabled = false;
    }
}

function resetCurrentPromptTemplate() {
    const kind = $("#prompt-config-kind").value;
    const key = $("#prompt-config-item").value;
    promptConfigValues()[kind][key] = state.promptConfig.builtins[kind][key];
    renderPromptTemplate();
}

function resetPromptPreferences() {
    promptConfigValues().general_preferences = state.promptConfig.builtins.general_preferences;
    renderPromptTemplate();
}

async function retryPromptConfig() {
    await loadPromptConfig();
}

async function switchPromptUser() {
    try {
        const user = normalizePromptUser(promptUserEl.value);
        if (user !== state.promptUser) {
            state.modeSelectedManually = false;
            state.outputStyleSelectedManually = false;
            state.outputStructureSelectedManually = false;
            resetNextStepPlan();
            resetProjectResult();
        }
        state.promptUser = user;
        storageSet(PROMPT_USER_STORAGE_KEY, user);
        updatePromptUserUrl(user);
        const data = await loadPromptConfig();
        if (data) showToast(`已切换到用户配置：${user}`);
        await loadNextStepPlan();
    } catch (error) {
        promptUserEl.value = state.promptUser;
        showToast(error.message || "无法切换用户");
    }
}

async function exportPromptSettings() {
    try {
        const response = await fetchJson(
            promptApiUrl("/api/prompt-config/export"),
            promptRequestOptions(),
        );
        const content = JSON.stringify(response.document, null, 2);
        const blob = new Blob([content], { type: "application/json" });
        const downloadUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = downloadUrl;
        link.download = `prompt-settings-${state.promptUser}-v1.json`;
        link.click();
        URL.revokeObjectURL(downloadUrl);
        setPromptConfigStatus("ready", `用户 ${state.promptUser} · JSON 已导出`);
        showToast("提示词配置已导出");
    } catch (error) {
        showToast(error.message || "导出提示词配置失败");
    }
}

async function importPromptDocument(document) {
    const data = await fetchJson(
        promptApiUrl("/api/prompt-config/import"),
        promptRequestOptions({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(document),
        }),
    );
    state.promptUser = normalizePromptUser(data.user_id || state.promptUser);
    state.promptConfig = copyPromptConfig(data);
    state.promptConfigDraft = copyPromptConfig(data.effective);
    applyPromptDefaults();
    renderPromptSettingsDialog();
    setPromptConfigStatus("ready", `用户 ${state.promptUser} · JSON 已导入`);
    return data;
}

async function importPromptSettingsFromFile(event) {
    const input = event.target;
    const file = input.files?.[0];
    if (!file) return;
    try {
        const document = JSON.parse(await file.text());
        await importPromptDocument(document);
        showToast("提示词配置已导入并生效");
    } catch (error) {
        showToast(error.message || "导入提示词配置失败");
    } finally {
        input.value = "";
    }
}

function applyBridgeConfig(data) {
    if (data && data.bridges && typeof data.bridges === "object") {
        state.bridges = data.bridges;
        state.configReady = true;
        $("#settings-save").disabled = false;
    }
    updateSourceUi();
}

function applyHealth(data) {
    if (data && data.bridges && typeof data.bridges === "object") {
        state.health = data.bridges;
    }
    if (data && data.model) {
        state.model = data.model;
        state.codexModelProvider = String(data.model_provider || state.codexModelProvider || "");
        renderPolishModelLabel();
    }
    updateSourceUi();
}

async function loadBridgeStatus({ renderConfig = false } = {}) {
    const generation = ++bridgeStatusGeneration;
    bridgeConfigRenderPending ||= renderConfig;
    state.configReady = false;
    $("#settings-save").disabled = true;
    const [configResult, healthResult] = await Promise.allSettled([
        fetchJson("/api/config"),
        fetchJson("/api/health"),
    ]);
    if (generation !== bridgeStatusGeneration) {
        return { configError: null, healthError: null, stale: true };
    }
    const shouldRenderConfig = bridgeConfigRenderPending;
    bridgeConfigRenderPending = false;
    if (configResult.status === "fulfilled") applyBridgeConfig(configResult.value);
    if (healthResult.status === "fulfilled") applyHealth(healthResult.value);
    if (healthResult.status === "rejected" && !state.model) {
        polishModelLabel.textContent = "润色模型 · 不可用";
    }

    if (shouldRenderConfig) {
        if (state.configReady && Object.keys(state.bridges).length) {
            renderSettings(state.bridges);
        } else {
            settingsBody.innerHTML = '<p class="session-empty muted">读取配置失败，请检查本地服务。</p>';
        }
    }
    return {
        configError: configResult.status === "rejected" ? configResult.reason : null,
        healthError: healthResult.status === "rejected" ? healthResult.reason : null,
    };
}

async function openSettingsModal(source = "") {
    if (source) state.selectedBridgeSource = source;
    settingsModal.classList.remove("hidden");
    settingsBody.innerHTML = '<p class="session-empty muted">正在读取配置...</p>';
    const result = await loadBridgeStatus({ renderConfig: true });
    if (result.configError) {
        showToast(result.configError.message || "读取配置失败");
    }
}

function closeSettingsModal() {
    settingsModal.classList.add("hidden");
}

async function saveSettings() {
    if (!state.configReady) {
        showToast("配置尚未读取成功，请重新打开设置后再保存");
        return;
    }
    try {
        captureBridgeForm();
    } catch (error) {
        showToast(error.message || "配置不合法");
        return;
    }
    settingsModel.bridges = state.bridges;
    const bridges = settingsModel.payload(BRIDGE_FIELDS);
    if (!Object.keys(bridges).length) {
        showToast("没有可保存的桥接配置");
        return;
    }
    const saveButton = $("#settings-save");
    saveButton.disabled = true;
    try {
        const data = await fetchJson("/api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bridges }),
        });
        if (data.ok === false) throw new Error(data.error || "保存失败");
        closeSettingsModal();
        showToast("桥接设置已保存并生效");
        const status = await loadBridgeStatus();
        if (status.configError) applyBridgeConfig(data);
        await loadSessions();
    } catch (error) {
        showToast(error.message || "保存失败");
    } finally {
        saveButton.disabled = !state.configReady;
    }
}

async function refreshSessions() {
    try {
        const data = await fetchJson("/api/sessions");
        const sessions = Array.isArray(data.sessions) ? data.sessions : [];
        state.sessions = sessions.sort(
            (left, right) => Number(right.recency_at || 0) - Number(left.recency_at || 0),
        );
        if (sessionModel) state.sessions = sessionModel.replace(sessions);
    } catch {
        // Keep the last successful list while the local service reconnects.
    }
    renderSessionList();
}

let sessionsLoadPromise = null;

async function loadSessions() {
    if (sessionsLoadPromise) return sessionsLoadPromise;
    state.sessionsLoading = true;
    renderSessionList();
    sessionsLoadPromise = refreshSessions().finally(() => {
        state.sessionsLoading = false;
        sessionsLoadPromise = null;
        renderSessionList();
    });
    return sessionsLoadPromise;
}

function projectLines(selector) {
    return $(selector).value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}

function projectPayload() {
    if (!state.projectEnabled) return {};
    return { project_space: {
        root: $("#project-root").value.trim(),
        target_files: projectLines("#project-target-files"),
        references: projectLines("#project-references"),
        rules: projectLines("#project-rules"),
    } };
}

function contextOverviewProjectSpace() {
    return projectPayload().project_space || {};
}

function currentOverviewDraft() {
    return normalizeOverviewDraft(draftEl?.value);
}

function normalizeOverviewDraft(value) {
    return String(value || "").replace(/\r\n?/g, "\n").trim();
}

function contextOverviewKey(
    source,
    sessionId,
    projectSpace,
    draft = "",
    purpose = "overview",
) {
    return JSON.stringify({
        purpose,
        source: String(source || ""),
        session_id: String(sessionId || ""),
        project_space: projectSpace || {},
        draft: normalizeOverviewDraft(draft),
    });
}

function overviewTimestamp(overview, fallback = null) {
    const raw = Number(overview?.skills?.updated_at);
    if (Number.isFinite(raw) && raw > 0) return Math.floor(raw);
    const cached = Number(overview?.cached_at);
    if (Number.isFinite(cached) && cached > 0) return Math.floor(cached);
    const fallbackValue = Number(fallback);
    return Number.isFinite(fallbackValue) && fallbackValue > 0 ? Math.floor(fallbackValue) : null;
}

function overviewTimeLabel(timestamp) {
    if (!timestamp) return "时间未知";
    const date = new Date(timestamp * 1000);
    if (Number.isNaN(date.getTime())) return "时间未知";
    return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
}

function normalizeSkillItem(item) {
    if (!item || typeof item !== "object") return null;
    const name = String(item.name || "").trim();
    if (!name) return null;
    const scope = ["project", "platform", "unknown"].includes(item.scope)
        ? item.scope
        : "unknown";
    return {
        name,
        description: String(item.description || ""),
        scope,
        source: String(item.source || ""),
        enabled: typeof item.enabled === "boolean" ? item.enabled : null,
    };
}

function normalizeRuntimeMessage(value) {
    const raw = value && typeof value === "object" ? value : {};
    return {
        status: String(raw.status || ""),
        message: String(raw.message || ""),
    };
}

function normalizeRuntimeFeature(value) {
    const present = value !== undefined && value !== null;
    const feature = {
        provided: present,
        status: "",
        message: "",
        count: null,
        label: "",
    };
    if (!present) return feature;
    if (typeof value === "boolean") {
        feature.status = value ? "available" : "unavailable";
        return feature;
    }
    if (typeof value === "number") {
        feature.status = "available";
        feature.count = Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
        return feature;
    }
    if (typeof value === "string") {
        feature.label = value.trim();
        return feature;
    }
    if (Array.isArray(value)) {
        feature.status = value.length ? "available" : "unavailable";
        feature.count = value.length;
        return feature;
    }
    if (typeof value !== "object") return feature;
    const available = value.available ?? value.enabled;
    feature.status = String(value.status || (
        typeof available === "boolean" ? (available ? "available" : "unavailable") : ""
    ));
    feature.message = String(value.message || "");
    feature.label = String(
        value.mode || value.name || value.type || value.value || "",
    ).trim();
    const rawCount = value.count ?? value.total ?? value.items ?? value.servers;
    const count = Array.isArray(rawCount) ? rawCount.length : Number(rawCount);
    if (rawCount !== undefined && rawCount !== null && rawCount !== ""
            && Number.isFinite(count) && count >= 0) {
        feature.count = Math.floor(count);
    }
    return feature;
}

function normalizeRuntimeInfo(value) {
    const raw = value && typeof value === "object" ? value : null;
    const runtime = raw || {};
    const rawCount = runtime.tools?.count;
    const count = rawCount === null || rawCount === undefined || rawCount === ""
        ? Number.NaN
        : Number(rawCount);
    const sendModes = Array.isArray(runtime.send_modes)
        ? runtime.send_modes
        : typeof runtime.send_modes === "string" ? [runtime.send_modes] : [];
    return {
        provided: Boolean(raw),
        status: String(runtime.status || (raw ? "unknown" : "unavailable")),
        source: String(runtime.source || ""),
        adapter: String(runtime.adapter || ""),
        cwd: String(runtime.cwd || ""),
        model_id: String(runtime.model_id || ""),
        model_source: String(runtime.model_source || ""),
        read_only: typeof runtime.read_only === "boolean" ? runtime.read_only : null,
        send_modes: sendModes.map((item) => String(item || "").trim()).filter(Boolean),
        target_system_prompt: normalizeRuntimeMessage(runtime.target_system_prompt),
        tools: {
            ...normalizeRuntimeMessage(runtime.tools),
            count: Number.isFinite(count) && count >= 0 ? Math.floor(count) : null,
        },
        permissions: normalizeRuntimeMessage(runtime.permissions),
        send: normalizeRuntimeFeature(runtime.send),
        context_mode: normalizeRuntimeFeature(runtime.context_mode),
        mcp: normalizeRuntimeFeature(runtime.mcp),
        message: String(runtime.message || ""),
    };
}

function normalizeMemoryScope(value) {
    const raw = value && typeof value === "object" ? value : {};
    return {
        status: String(raw.status || "unknown"),
        path: String(raw.path || ""),
        message: String(raw.message || ""),
        fallback: raw.fallback === true,
    };
}

function normalizeMemoryItem(item) {
    if (!item || typeof item !== "object") return null;
    const name = String(item.name || "").trim();
    if (!name) return null;
    const scope = ["project", "global"].includes(item.scope) ? item.scope : "";
    return {
        name,
        summary: String(item.summary || ""),
        scope,
        source: String(item.source || ""),
        last_verified: String(item.last_verified || ""),
        reason: String(item.reason || ""),
        status: String(item.status || "unknown"),
    };
}

function normalizeMemoryInfo(value) {
    const raw = value && typeof value === "object" ? value : null;
    const memory = raw || {};
    return {
        provided: Boolean(raw),
        status: String(memory.status || (raw ? "unknown" : "unavailable")),
        project: normalizeMemoryScope(memory.project),
        global: normalizeMemoryScope(memory.global),
        items: Array.isArray(memory.items)
            ? memory.items.map(normalizeMemoryItem).filter(Boolean)
            : [],
        message: String(memory.message || ""),
    };
}

function normalizeContextOverview(data) {
    const source = data && typeof data === "object" ? data : {};
    const skills = source.skills && typeof source.skills === "object" ? source.skills : null;
    const status = ["ready", "unavailable", "error", "stale"].includes(skills?.status)
        ? skills.status
        : skills ? "error" : "unavailable";
    const scope = ["cwd", "session"].includes(skills?.scope) ? skills.scope : null;
    return {
        project_space: source.project_space && typeof source.project_space === "object"
            ? source.project_space
            : null,
        skills: {
            status,
            scope,
            updated_at: overviewTimestamp(source, null),
            items: Array.isArray(skills?.items)
                ? skills.items.map(normalizeSkillItem).filter(Boolean)
                : [],
            message: String(skills?.message || ""),
        },
        runtime: normalizeRuntimeInfo(source.runtime),
        memory: normalizeMemoryInfo(source.memory),
    };
}

function overviewSourceCounts(space) {
    const sources = Array.isArray(space?.sources) ? space.sources : [];
    const targetFiles = overviewTargetFiles(space);
    return {
        files: new Set([
            ...sources.map((item) => String(item?.path || "")).filter(Boolean),
            ...targetFiles,
        ]).size,
        rules: sources.filter((item) => item?.kind === "rule").length,
    };
}

function overviewTargetFiles(space) {
    const raw = space?.target_files ?? space?.project?.target_files;
    return Array.isArray(raw)
        ? [...new Set(raw.map((item) => String(item || "").trim()).filter(Boolean))]
        : [];
}

function overviewSkillCounts(overview) {
    const items = Array.isArray(overview?.skills?.items) ? overview.skills.items : [];
    return items.reduce((counts, item) => {
        counts[item.scope] += 1;
        return counts;
    }, { project: 0, platform: 0, unknown: 0 });
}

function currentOverviewProjectName(overview) {
    const project = overview?.project_space?.project || {};
    const root = String(project.root || state.contextPacket?.cwd || state.sessionCwd || "");
    return String(project.name || projectName(root) || "未关联项目");
}

function overviewMemoryCounts(memory) {
    const items = Array.isArray(memory?.items) ? memory.items : [];
    return items.reduce((counts, item) => {
        if (item.scope === "project") counts.project += 1;
        else if (item.scope === "global") counts.global += 1;
        return counts;
    }, { project: 0, global: 0 });
}

function overviewRuntimeLabel(runtime) {
    if (!runtime?.provided) return "运行未提供";
    const status = String(runtime.status || "").toLowerCase();
    if (["ready", "available", "ok", "connected"].includes(status)) return "会话能力已读取";
    if (["error", "failed"].includes(status)) return "会话能力读取失败";
    if (status === "unavailable") return "会话能力不可用";
    if (["degraded", "partial"].includes(status)) return "会话能力部分读取";
    return status ? `会话能力 ${humanizeIdentifier(status)}` : "会话能力未验证";
}

function contextOverviewSummary() {
    if (!state.sessionId || !state.source) {
        return "选择会话后显示项目、资料、记忆、技能与运行状态";
    }
    const overview = state.contextOverview;
    if (!overview) {
        if (state.contextOverviewStatus === "error") return "上下文概览读取失败";
        return state.contextOverviewStatus === "loading" ? "正在读取项目、资料和技能..." : "尚未发现上下文";
    }
    const project = currentOverviewProjectName(overview);
    const { files, rules } = overviewSourceCounts(overview.project_space);
    const skills = overviewSkillCounts(overview);
    let skillText = "技能不可用";
    if (overview.skills.status === "error") {
        skillText = "技能读取失败";
    } else if (overview.skills.status !== "unavailable") {
        skillText = `技能 ${skills.project}+${skills.platform}`;
        if (skills.unknown) skillText += ` · 未知 ${skills.unknown}`;
    }
    const memoryCounts = overviewMemoryCounts(overview.memory);
    const memoryText = overview.memory?.provided
        ? `记忆 ${memoryCounts.project}+${memoryCounts.global}`
        : "记忆未提供";
    const parts = [
        `项目 ${project}`,
        `文件 ${files}`,
        `规则 ${rules}`,
        memoryText,
        skillText,
        overviewRuntimeLabel(overview.runtime),
    ];
    if (state.contextOverviewStatus === "error") parts.push("读取失败");
    if (state.contextLoadError) parts.push("会话上下文读取失败");
    if (state.contextOverviewCacheHit) {
        parts.push(`缓存 ${overviewTimeLabel(overviewTimestamp(overview))}`);
    } else if (overview.skills.status === "stale") {
        parts.push(`技能更新失败 · 缓存 ${overviewTimeLabel(overviewTimestamp(overview))}`);
    }
    if (state.contextOverviewRefreshing) parts.push("更新中");
    return parts.join(" · ");
}

const OVERVIEW_STATUS_LABELS = {
    loaded: "已加载",
    discovered: "按平台配置发现",
    pending: "待匹配",
    unmatched: "不匹配",
    explicit: "用户指定",
};

function renderOverviewSources(space) {
    const sources = Array.isArray(space?.sources) ? space.sources : [];
    if (!sources.length) return '<p class="context-overview-empty muted">未发现项目规则或参考资料。</p>';
    const ordered = [...sources].sort((left, right) => {
        if (left.kind === right.kind) return String(left.path || "").localeCompare(String(right.path || ""));
        return left.kind === "rule" ? -1 : 1;
    });
    const rows = ordered.map((item) => {
        const kind = item.kind === "reference" ? "参考资料" : "项目规则";
        const status = OVERVIEW_STATUS_LABELS[item.status] || item.status || "已发现";
        const excerpt = String(item.excerpt || "").trim();
        return `<details class="context-overview-source">
            <summary>
                <strong>${escapeHtml(item.path || "未命名来源")}</strong>
                <span>${escapeHtml(kind)} · ${escapeHtml(status)}</span>
            </summary>
            <p class="context-overview-meta">${escapeHtml(item.scope || "")}</p>
            ${excerpt ? `<blockquote>${escapeHtml(excerpt)}</blockquote>` : ""}
        </details>`;
    }).join("");
    return `<div class="context-overview-source-list">${rows}</div>`;
}

function renderOverviewProject(space) {
    const targetFiles = overviewTargetFiles(space);
    const targets = targetFiles.length
        ? `<details class="context-overview-source context-overview-targets">
            <summary>
                <strong>目标文件</strong>
                <span>项目配置 · ${targetFiles.length}</span>
            </summary>
            <ul>${targetFiles.map((path) => `<li>${escapeHtml(path)}</li>`).join("")}</ul>
        </details>`
        : "";
    return targets + renderOverviewSources(space);
}

function overviewDialogueEntries() {
    const packet = state.contextPacket || {};
    const messages = Array.isArray(packet.messages) ? packet.messages : [];
    const dialogue = Array.isArray(packet.recent_dialogue) && packet.recent_dialogue.length
        ? packet.recent_dialogue
        : messages;
    const visible = dialogue
        .map((message) => ({
            ...message,
            role: String(message?.role || "").toLowerCase(),
            text: String(message?.text || "").replace(/\s+/g, " ").trim(),
        }))
        .filter((message) => ["user", "assistant"].includes(message.role))
        .slice(-4)
        .map((message) => {
            const characters = Array.from(message.text);
            return {
                ...message,
                characters: characters.length,
                excerpt: characters.length > 120
                    ? `${characters.slice(0, 120).join("")}…`
                    : message.text,
            };
        });
    return {
        visible,
        count: Math.max(0, Math.floor(Number(visible.length) || 0)),
        chars: Math.max(0, Math.floor(visible.reduce(
            (total, message) => total + message.characters,
            0,
        ))),
    };
}

function renderOverviewDialogue() {
    const { visible, count, chars } = overviewDialogueEntries();
    if (!visible.length) return `<p>近期 ${count} 条消息 · ${chars} 字符</p>`;
    const rows = visible.map((message) => {
        return `<li><strong>${message.role === "user" ? "你" : "助手"}</strong>
            <span>${escapeHtml(message.excerpt)}</span></li>`;
    }).join("");
    return `<p>近期 ${count} 条消息 · ${chars} 字符</p>
        <ul class="context-dialogue-list">${rows}</ul>`;
}

function renderOverviewSkills(overview) {
    const skills = overview?.skills;
    if (!skills) return '<p class="context-overview-empty muted">当前桥接未提供技能目录。</p>';
    const counts = overviewSkillCounts(overview);
    if (skills.status === "unavailable") {
        return `<p class="context-overview-empty muted">${escapeHtml(skills.message || "当前平台无法发现技能目录。")}</p>`;
    }
    const projectNames = skills.items
        .filter((item) => item.scope === "project")
        .slice(0, 3)
        .map((item) => item.name);
    const nameText = projectNames.length ? ` · ${projectNames.join("、")}` : "";
    const stale = skills.status === "stale"
        ? `<p class="context-overview-warning">${escapeHtml([
            `技能更新失败 · 缓存 ${overviewTimeLabel(skills.updated_at)}`,
            skills.message,
        ].filter(Boolean).join(" · "))}</p>`
        : "";
    const error = skills.status === "error"
        ? `<p class="context-overview-warning">${escapeHtml(skills.message || "技能目录读取失败。")}</p>`
        : "";
    return `<div class="context-overview-skill-summary">
        <strong>项目技能 ${counts.project}${escapeHtml(nameText)}</strong>
        <span>平台技能 ${counts.platform} · 未知来源 ${counts.unknown}</span>
        ${error}
        ${stale}
    </div>`;
}

function overviewStatusLabel(value, fallback = "未验证") {
    const status = String(value || "").trim();
    if (!status) return fallback;
    const labels = {
        ready: "可用",
        available: "可用",
        ok: "可用",
        connected: "已连接",
        loaded: "已加载",
        applied: "已应用",
        enabled: "已启用",
        disabled: "未启用",
        partial: "部分可用",
        degraded: "受限",
        stale: "缓存",
        unavailable: "不可用",
        missing: "未建立",
        not_found: "未建立",
        unknown: "未验证",
        unverified: "未验证",
        inferred: "推断",
        verified: "已验证",
        error: "读取失败",
        failed: "读取失败",
        not_passed: "未传入",
        not_sent: "未传入",
        loading: "读取中",
        idle: "待读取",
    };
    return labels[status.toLowerCase()] || humanizeIdentifier(status);
}

function overviewRecordText(record, fallback = "未提供") {
    const status = overviewStatusLabel(record?.status, "");
    const message = String(record?.message || "").trim();
    if (status && message) return `${status} · ${message}`;
    return status || message || fallback;
}

function renderMemoryItems(items, heading, collapsed = false) {
    if (!items.length) return "";
    const rows = items.map((item) => {
        const details = [
            item.summary || "未提供摘要",
            item.reason ? `命中原因：${item.reason}` : "",
            item.source ? `来源：${item.source}` : "",
            item.last_verified ? `验证时间：${item.last_verified}` : "",
        ].filter(Boolean);
        return `<li class="context-memory-item">
            <details>
                <summary>
                    <strong>${escapeHtml(item.name)}</strong>
                    <span>${escapeHtml(overviewStatusLabel(item.status))}</span>
                </summary>
                ${details.map((line, index) => (
                    index === 0
                        ? `<p>${escapeHtml(line)}</p>`
                        : `<small>${escapeHtml(line)}</small>`
                )).join("")}
            </details>
        </li>`;
    }).join("");
    return `<details class="context-memory-group"${collapsed ? "" : " open"}>
        <summary>${escapeHtml(heading)} <span>${items.length}</span></summary>
        <ul>${rows}</ul>
    </details>`;
}

function renderOverviewMemory(memory) {
    if (!memory?.provided) {
        return '<p class="context-overview-empty muted">记忆未提供。旧版服务仍可继续读取会话、项目和技能。</p>';
    }
    const projectItems = memory.items.filter((item) => item.scope === "project");
    const globalItems = memory.items.filter((item) => item.scope === "global");
    const projectEmpty = !projectItems.length;
    const fallbackActive = memory.global.fallback || (projectEmpty && globalItems.length > 0);
    const projectPath = memory.project.path
        ? `项目记忆：${memory.project.path}`
        : "项目记忆：未提供路径";
    const globalPath = memory.global.path
        ? `全局记忆：${memory.global.path}`
        : "全局记忆：未提供路径";
    let fallbackNote = "";
    if (fallbackActive) {
        fallbackNote = `项目记忆未建立或无匹配项，已回退${memory.global.path
            ? `全局记忆（${memory.global.path}）`
            : "全局记忆（来源路径未提供）"}。`;
    } else if (projectEmpty) {
        fallbackNote = "项目记忆未建立；当前也没有可用的全局回退。";
    }
    const messages = [
        fallbackNote,
        memory.project.message,
        memory.global.message,
        memory.message,
    ].filter(Boolean);
    return `<div class="context-memory-summary">
        <strong>项目 ${projectItems.length} · 全局 ${globalItems.length}</strong>
        <span>${escapeHtml(projectPath)}</span>
        <span>${escapeHtml(globalPath)}</span>
        ${messages.map((message) => (
            `<p class="${fallbackNote && message === fallbackNote ? "context-overview-note" : "context-overview-meta"}">${escapeHtml(message)}</p>`
        )).join("")}
    </div>
    ${renderMemoryItems(projectItems, "项目记忆")}
    ${renderMemoryItems(globalItems, "全局回退记忆", projectItems.length > 0 || !fallbackActive)}`;
}

function renderOverviewValidation(overview) {
    const runtime = overview?.runtime;
    const projectSpaceProvided = Boolean(
        overview?.project_space && typeof overview.project_space === "object",
    );
    const issues = Array.isArray(overview?.project_space?.issues)
        ? overview.project_space.issues
        : [];
    const rows = [];
    if (runtime?.provided && (
        runtime.tools.status || runtime.tools.message || runtime.tools.count !== null
    )) {
        const count = runtime.tools.count === null ? "数量未提供" : `${runtime.tools.count} 项`;
        rows.push(`工具/MCP：${overviewRecordText(runtime.tools)} · ${count}`);
    } else {
        rows.push("工具/MCP：未提供");
    }
    if (state.contextPacket) {
        const dialogue = overviewDialogueEntries();
        rows.push(`近期对话：${dialogue.count} 条，${dialogue.chars} 字符`);
    } else {
        rows.push("近期对话：未提供");
    }
    if (issues.length) {
        rows.push(`项目发现：${issues.length} 项待确认`);
    } else if (projectSpaceProvided) {
        rows.push("项目发现：未返回冲突或待确认项");
    } else {
        rows.push("项目发现：未提供");
    }
    rows.push("工具调用原文与完整日志默认不展示。");
    const evidenceMessages = (Array.isArray(state.contextPacket?.messages)
        ? state.contextPacket.messages
        : [])
        .filter((message) => String(message?.role || "").toLowerCase() === "evidence")
        .slice(-3)
        .map((message) => {
            const text = String(message.text || "").replace(/\s+/g, " ").trim();
            return text.length > 180 ? `${text.slice(0, 179)}…` : text;
        })
        .filter(Boolean);
    const evidenceMarkup = evidenceMessages.length
        ? `<div class="context-evidence-summary">
            <strong>最近工具/验证证据</strong>
            <ul>${evidenceMessages.map((message) => `<li>${escapeHtml(message)}</li>`).join("")}</ul>
        </div>`
        : '<p class="context-overview-meta">未提供 role=evidence 的工具或验证摘要。</p>';
    return `${evidenceMarkup}<ul class="context-overview-basis">${rows.map((row) => (
        `<li>${escapeHtml(row)}</li>`
    )).join("")}</ul>`;
}

function overviewFact(label, value, note = "") {
    const valueText = String(value || "未提供");
    return `<div class="context-runtime-row">
        <dt>${escapeHtml(label)}</dt>
        <dd><span>${escapeHtml(valueText)}</span>${note ? `<small>${escapeHtml(note)}</small>` : ""}</dd>
    </div>`;
}

function sidecarRuleState() {
    if (state.promptConfigStatus === "ready") return "已应用 · 原文不展示";
    if (state.promptConfigStatus === "error") return "配置读取失败 · 应用状态未验证";
    return "配置读取中 · 应用状态未验证";
}

function runtimeFeatureText(feature) {
    if (!feature?.provided) return "未提供";
    const details = overviewRecordText(feature, "");
    const count = feature.count === null ? "" : `${feature.count} 项`;
    return [details, feature.label, count].filter(Boolean).join(" · ") || "已提供";
}

function contextModeText(feature) {
    if (!feature?.provided) return "未提供";
    const labels = {
        full: "完整上下文",
        best_effort: "尽力读取",
        metadata: "仅会话元数据",
        none: "不可读取",
    };
    const mode = String(feature.label || feature.status || "").toLowerCase();
    return labels[mode] || runtimeFeatureText(feature);
}

function renderOverviewRuntime(overview) {
    const runtime = overview?.runtime;
    if (!runtime?.provided) {
        return `<p class="context-overview-warning">运行信息未提供，模型、工具与目标系统提示状态均未验证。</p>
            <dl class="context-runtime-grid">
                ${overviewFact("目标平台", "未提供")}
                ${overviewFact("模型", "未提供")}
                ${overviewFact("工作目录", "未提供")}
                ${overviewFact("发送方式", "未提供")}
                ${overviewFact("目标发送能力", "未提供")}
                ${overviewFact("上下文读取", "未提供")}
                ${overviewFact("目标系统提示", "未提供")}
                ${overviewFact("工具/MCP", "未提供")}
                ${overviewFact("MCP", "未提供")}
                ${overviewFact("Sidecar 发送策略", "未知")}
            </dl>`;
    }
    const source = runtime.source ? sourceLabel(runtime.source) : "未提供";
    const model = runtime.model_id || "未提供";
    const modelNote = runtime.model_source ? `来源：${runtime.model_source}` : "";
    const sendModes = runtime.send_modes.length ? runtime.send_modes.join("、") : "未提供";
    const sendPolicy = runtime.read_only === null
        ? "未知"
        : runtime.read_only ? "只读" : "可写";
    const tools = runtime.tools.count === null
        ? overviewRecordText(runtime.tools)
        : `${overviewRecordText(runtime.tools)} · ${runtime.tools.count} 项`;
    const skillCounts = overviewSkillCounts(overview);
    const skillScope = overview.skills.scope === "session"
        ? "当前会话"
        : overview.skills.scope === "cwd" ? "工作目录" : "范围未提供";
    return `<dl class="context-runtime-grid">
        ${overviewFact("运行状态", overviewRuntimeLabel(runtime), runtime.message)}
        ${overviewFact("目标平台", source, runtime.adapter ? `适配器：${runtime.adapter}` : "")}
        ${overviewFact("模型", model, modelNote)}
        ${overviewFact("工作目录", runtime.cwd || "未提供")}
        ${overviewFact("发送方式", sendModes, `Sidecar 发送策略：${sendPolicy}`)}
        ${overviewFact("目标发送能力", runtimeFeatureText(runtime.send))}
        ${overviewFact("上下文读取", contextModeText(runtime.context_mode))}
        ${overviewFact("Sidecar 系统规则", sidecarRuleState())}
        ${overviewFact("目标 Agent 系统提示", overviewRecordText(runtime.target_system_prompt, "未提供"))}
        ${overviewFact("工具/MCP", tools)}
        ${overviewFact("MCP", runtimeFeatureText(runtime.mcp))}
        ${overviewFact("权限", overviewRecordText(runtime.permissions, "未提供"))}
        ${overviewFact("技能目录", `项目 ${skillCounts.project} · 平台 ${skillCounts.platform} · 未知 ${skillCounts.unknown}`, `范围：${skillScope}`)}
    </dl>`;
}

function projectRuleSummary(overview) {
    const rules = (Array.isArray(overview?.project_space?.sources)
        ? overview.project_space.sources
        : [])
        .filter((source) => source?.kind === "rule");
    if (!rules.length) return { value: "未提供", note: "未返回项目规则来源" };
    const names = rules.slice(0, 4).map((rule) => String(rule.path || "未命名规则"));
    const value = names.join("、") + (rules.length > names.length ? ` 等 ${rules.length} 项` : "");
    const statusCounts = rules.reduce((counts, rule) => {
        const status = OVERVIEW_STATUS_LABELS[rule.status]
            || overviewStatusLabel(rule.status, "已发现");
        counts.set(status, (counts.get(status) || 0) + 1);
        return counts;
    }, new Map());
    return {
        value,
        note: `状态：${[...statusCounts.entries()].map(([status, count]) => `${status} ${count}`).join(" · ")}`,
    };
}

function renderOverviewRules(overview = state.contextOverview) {
    const mode = promptLabels.modes[state.mode] || state.mode || "未提供";
    const style = promptLabels.styles[state.outputStyle] || state.outputStyle || "未提供";
    const structure = state.outputStructure || "未提供";
    const preferences = state.promptConfig?.effective?.general_preferences?.trim();
    const rules = projectRuleSummary(overview);
    const targetPrompt = overviewRecordText(
        overview?.runtime?.target_system_prompt,
        "未提供",
    );
    return `<dl class="context-runtime-grid">
        ${overviewFact("润色模式", mode)}
        ${overviewFact("输出风格", style)}
        ${overviewFact("输出结构", structure)}
        ${overviewFact("用户偏好", preferences || "未配置")}
        ${overviewFact("项目规则来源", rules.value, rules.note)}
        ${overviewFact("目标 Agent 系统提示", targetPrompt, "只读摘要 · 不展示原文")}
        ${overviewFact("Sidecar 固定规则", sidecarRuleState(), `配置状态：${overviewStatusLabel(state.promptConfigStatus)}`)}
    </dl>
    <p class="context-overview-meta">这里只展示当前生效摘要；模板原文和编辑入口仍由现有提示词配置管理。</p>`;
}

function renderOverviewBasis(overview) {
    const space = overview?.project_space || {};
    const target = space.target || {};
    const skills = overview?.skills || {};
    const rows = [];
    if (target.source) rows.push(`平台：${sourceLabel(target.source)}`);
    if (target.cwd || space.project?.root) rows.push(`工作目录：${target.cwd || space.project.root}`);
    if (space.discovery_inferred) rows.push("项目规则：按当前平台本机配置发现");
    if (skills.scope) rows.push(`技能范围：${skills.scope === "session" ? "当前会话" : "工作目录"}`);
    if (!rows.length) rows.push("当前桥接未返回额外发现依据。");
    return `<ul class="context-overview-basis">${rows.map((row) => (
        `<li>${escapeHtml(row)}</li>`
    )).join("")}</ul>`;
}

function contextTabEntries() {
    return [
        { name: "evidence", tab: $("#context-tab-evidence"), panel: $("#context-panel-evidence") },
        { name: "runtime", tab: $("#context-tab-runtime"), panel: $("#context-panel-runtime") },
        { name: "rules", tab: $("#context-tab-rules"), panel: $("#context-panel-rules") },
    ];
}

function activateContextTab(name, { focus = false } = {}) {
    const entries = contextTabEntries().filter((entry) => entry.tab && entry.panel);
    if (!entries.length) return;
    const active = entries.some((entry) => entry.name === name) ? name : "evidence";
    state.contextOverviewTab = active;
    entries.forEach((entry) => {
        const selected = entry.name === active;
        entry.tab.classList.toggle("active", selected);
        entry.tab.setAttribute("aria-selected", selected ? "true" : "false");
        entry.tab.tabIndex = selected ? 0 : -1;
        entry.panel.hidden = !selected;
        if (selected && focus) entry.tab.focus();
    });
}

function renderContextOverview() {
    contextMeta.textContent = contextOverviewSummary();
    contextMeta.title = contextMeta.textContent;
    const status = state.contextOverviewStatus;
    if (contextOverviewStatusEl) {
        const overview = state.contextOverview;
        const contextError = state.contextLoadError
            ? `会话上下文读取失败：${state.contextLoadError}`
            : "";
        if (status === "loading") {
            const loading = state.contextOverviewCacheHit
                ? `正在更新 · 当前显示缓存 ${overviewTimeLabel(overviewTimestamp(overview))}`
                : "正在读取当前工作现场...";
            contextOverviewStatusEl.textContent = [loading, contextError].filter(Boolean).join(" · ");
        } else if (status === "error") {
            contextOverviewStatusEl.textContent = [
                state.contextOverviewError || overview?.skills.message || "上下文概览读取失败",
                contextError,
            ].filter(Boolean).join(" · ");
        } else if (overview?.skills.status === "stale") {
            const timestamp = overviewTimeLabel(overview.skills.updated_at);
            contextOverviewStatusEl.textContent = [
                `技能更新失败 · 缓存 ${timestamp}`,
                overview.skills.message,
                overviewRuntimeLabel(overview.runtime),
                contextError,
            ].filter(Boolean).join(" · ");
        } else if (overview?.skills.status === "unavailable") {
            contextOverviewStatusEl.textContent = [
                "已更新",
                overview.skills.message || "当前桥接不提供技能目录",
                overviewRuntimeLabel(overview.runtime),
                contextError,
            ].join(" · ");
        } else if (overview) {
            const memoryCounts = overviewMemoryCounts(overview.memory);
            contextOverviewStatusEl.textContent = [
                `已更新 · ${overviewTimeLabel(overview.skills.updated_at)}`,
                overview.memory.provided
                    ? `记忆 ${memoryCounts.project}+${memoryCounts.global}`
                    : "记忆未提供",
                overviewRuntimeLabel(overview.runtime),
                contextError,
            ].join(" · ");
        } else {
            contextOverviewStatusEl.textContent = "";
        }
    }
    if (contextOverviewDialogueEl) {
        contextOverviewDialogueEl.innerHTML = (!state.sessionId || !state.source)
            ? "尚未绑定会话"
            : renderOverviewDialogue();
    }
    if (contextOverviewProjectEl) {
        contextOverviewProjectEl.innerHTML = renderOverviewProject(state.contextOverview?.project_space);
    }
    const loadingWithoutOverview = status === "loading" && !state.contextOverview;
    if (contextOverviewMemoryEl) {
        contextOverviewMemoryEl.innerHTML = loadingWithoutOverview
            ? '<p class="context-overview-empty muted">正在按当前草稿读取相关记忆...</p>'
            : renderOverviewMemory(state.contextOverview?.memory);
    }
    if (contextOverviewSkillsEl) {
        contextOverviewSkillsEl.innerHTML = renderOverviewSkills(state.contextOverview);
    }
    if (contextOverviewValidationEl) {
        contextOverviewValidationEl.innerHTML = loadingWithoutOverview
            ? '<p class="context-overview-empty muted">正在读取工具与验证摘要...</p>'
            : renderOverviewValidation(state.contextOverview);
    }
    if (contextOverviewRuntimeEl) {
        contextOverviewRuntimeEl.innerHTML = loadingWithoutOverview
            ? '<p class="context-overview-empty muted">正在读取会话能力...</p>'
            : renderOverviewRuntime(state.contextOverview);
    }
    if (contextOverviewRulesEl) {
        contextOverviewRulesEl.innerHTML = renderOverviewRules(state.contextOverview);
    }
    if (contextOverviewBasisEl) {
        contextOverviewBasisEl.innerHTML = renderOverviewBasis(state.contextOverview);
    }
    activateContextTab(state.contextOverviewTab);
    const projectButton = $("#open-context-project-config");
    if (projectButton) {
        const root = state.contextOverview?.project_space?.project?.root
            || state.contextPacket?.cwd
            || state.sessionCwd
            || "";
        projectButton.disabled = !root || !state.projectEnabled;
    }
}

function resetContextOverview({ primeCache = false, clearContextError = false } = {}) {
    contextOverviewGeneration += 1;
    if (contextOverviewTimer) {
        clearTimeout(contextOverviewTimer);
        contextOverviewTimer = null;
    }
    state.contextOverview = null;
    state.contextOverviewStatus = state.sessionId && state.source ? "loading" : "idle";
    state.contextOverviewError = "";
    state.contextOverviewRefreshing = false;
    state.contextOverviewCacheHit = false;
    if (clearContextError) state.contextLoadError = "";
    if (primeCache && state.source && state.sessionId) {
        const key = contextOverviewKey(
            state.source,
            state.sessionId,
            contextOverviewProjectSpace(),
            currentOverviewDraft(),
            "overview",
        );
        const cached = contextOverviewCacheGet(key);
        if (cached) {
            state.contextOverview = cached.data;
            state.contextOverviewCacheHit = true;
            state.contextOverviewRefreshing = true;
        }
    }
    renderContextOverview();
}

function applyContextSoftFailure(message) {
    const error = String(message || "上下文加载失败");
    const key = state.source && state.sessionId
        ? contextOverviewKey(
            state.source,
            state.sessionId,
            contextOverviewProjectSpace(),
            currentOverviewDraft(),
            "overview",
        )
        : "";
    const cached = key ? contextOverviewCacheGet(key) : null;
    contextOverviewGeneration += 1;
    if (contextOverviewTimer) {
        clearTimeout(contextOverviewTimer);
        contextOverviewTimer = null;
    }
    state.contextLoadError = error;
    if (cached) {
        state.contextOverview = cached.data;
        state.contextOverviewStatus = cached.data.skills.status === "ready"
            ? "ready"
            : cached.data.skills.status;
        state.contextOverviewError = "";
        state.contextOverviewRefreshing = false;
        state.contextOverviewCacheHit = true;
        renderContextOverview();
        return true;
    }
    resetContextOverview({ clearContextError: false });
    state.contextOverviewStatus = "error";
    state.contextOverviewError = error;
    renderContextOverview();
    return false;
}

async function loadContextOverview({ refreshSkills = false } = {}) {
    const source = state.source;
    const sessionId = state.sessionId;
    if (!source || !sessionId) {
        resetContextOverview();
        return null;
    }
    const projectSpace = contextOverviewProjectSpace();
    const draft = currentOverviewDraft();
    const key = contextOverviewKey(source, sessionId, projectSpace, draft, "overview");
    const cached = contextOverviewCacheGet(key);
    const generation = ++contextOverviewGeneration;
    state.contextOverviewError = "";
    state.contextOverviewRefreshing = Boolean(cached);
    state.contextOverviewCacheHit = Boolean(cached);
    if (cached) {
        state.contextOverview = cached.data;
        state.contextOverviewStatus = "loading";
    } else {
        state.contextOverview = null;
        state.contextOverviewStatus = "loading";
    }
    renderContextOverview();
    try {
        const body = {
            source,
            session_id: sessionId,
            refresh_skills: Boolean(refreshSkills),
            draft,
        };
        if (state.projectEnabled) body.project_space = projectSpace;
        const data = normalizeContextOverview(await fetchJson("/api/context-overview", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }));
        const currentKey = contextOverviewKey(
            state.source,
            state.sessionId,
            contextOverviewProjectSpace(),
            currentOverviewDraft(),
            "overview",
        );
        if (generation !== contextOverviewGeneration || key !== currentKey) return null;
        state.contextOverview = data;
        state.contextOverviewStatus = data.skills.status === "ready" ? "ready" : data.skills.status;
        state.contextOverviewRefreshing = false;
        state.contextOverviewCacheHit = Boolean(state.contextLoadError);
        data.cached_at = overviewTimestamp(data) || Math.floor(Date.now() / 1000);
        contextOverviewCacheStore(key, { data, cached_at: data.cached_at });
        renderContextOverview();
        return data;
    } catch (error) {
        if (generation !== contextOverviewGeneration) return null;
        state.contextOverviewRefreshing = false;
        state.contextOverviewStatus = "error";
        state.contextOverviewError = error.message || "上下文概览读取失败";
        if (cached) {
            state.contextOverview = cached.data;
            state.contextOverviewCacheHit = true;
        }
        renderContextOverview();
        return null;
    }
}

function scheduleContextOverviewRefresh() {
    if (!state.source || !state.sessionId) return;
    if (contextOverviewTimer) clearTimeout(contextOverviewTimer);
    contextOverviewTimer = setTimeout(() => {
        contextOverviewTimer = null;
        void loadContextOverview();
    }, 250);
}

function projectSkillSessions(project) {
    return Array.isArray(project?.sessions) ? project.sessions : [];
}

function renderProjectSkillSources(project = state.activeProjectConfig) {
    const select = $("#project-skill-source");
    if (!select) return;
    const sessions = projectSkillSessions(project);
    const sources = [...new Set(sessions.map((session) => session.source).filter(Boolean))];
    if (!sources.length && state.source) sources.push(state.source);
    select.innerHTML = sources.map((source) => {
        const channel = channelLabel(source);
        const label = channel
            ? `${platformLabel(sessionPlatform(source))} ${channel}`
            : sourceLabel(source);
        return `<option value="${escapeHtml(source)}">${escapeHtml(label)}</option>`;
    }).join("");
    const preferred = sources.includes(state.source) ? state.source : sources[0] || "";
    select.value = preferred;
    select.disabled = sources.length <= 1;
}

function selectedProjectSkillTarget() {
    const project = state.activeProjectConfig;
    const source = String($("#project-skill-source")?.value || state.source || "");
    const sessions = projectSkillSessions(project).filter((session) => session.source === source);
    const current = sessions.find((session) => session.session_id === state.sessionId);
    const fallback = current || sessions[0];
    if (fallback) return { source, sessionId: fallback.session_id };
    const projectPath = String(project?.path || "");
    const matching = state.sessions.find((session) => (
        session.source === source && sessionProjectPath(session) === projectPath
    ));
    return matching ? { source, sessionId: matching.session_id } : { source, sessionId: "" };
}

function projectSkillProjectSpace(project) {
    const formSpace = projectPayload().project_space || {};
    return {
        ...formSpace,
        root: String(project?.path || "").trim(),
    };
}

function skillItemMarkup(item) {
    const enabled = item.enabled === true ? "已启用" : item.enabled === false ? "未启用" : "状态未知";
    return `<li class="project-skill-item">
        <div><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(enabled)}</span></div>
        <p>${escapeHtml(item.description || "无说明")}</p>
        <small>${escapeHtml(item.source || "来源未知")}</small>
    </li>`;
}

function renderProjectSkillOverview() {
    const summary = $("#project-skill-summary");
    const status = $("#project-skill-status");
    const list = $("#project-skill-list");
    if (!summary || !status || !list) return;
    const overview = state.projectSkillOverview;
    const currentStatus = state.projectSkillStatus;
    if (currentStatus === "loading" && !overview) {
        summary.textContent = "正在读取";
        status.textContent = "正在读取当前平台技能...";
        list.innerHTML = "";
        return;
    }
    if (!overview) {
        summary.textContent = currentStatus === "error" ? "读取失败" : "未发现";
        status.textContent = state.projectSkillError || "当前平台未返回技能目录。";
        list.innerHTML = "";
        return;
    }
    const counts = overviewSkillCounts(overview);
    summary.textContent = `项目 ${counts.project} · 平台 ${counts.platform} · 未知 ${counts.unknown}`;
    if (currentStatus === "loading") {
        status.textContent = `缓存 ${overviewTimeLabel(overview.skills.updated_at)} · 正在更新`;
    } else if (currentStatus === "error") {
        status.textContent = state.projectSkillError || "技能名单读取失败";
    } else if (overview.skills.status === "stale") {
        status.textContent = `更新失败 · 上次更新 ${overviewTimeLabel(overview.skills.updated_at)}`;
    } else if (overview.skills.status === "unavailable") {
        status.textContent = overview.skills.message || "当前平台不提供技能目录。";
    } else {
        status.textContent = `已更新 · ${overviewTimeLabel(overview.skills.updated_at)}`;
    }
    const groups = {
        project: overview.skills.items.filter((item) => item.scope === "project"),
        platform: overview.skills.items.filter((item) => item.scope === "platform"),
        unknown: overview.skills.items.filter((item) => item.scope === "unknown"),
    };
    const renderGroup = (items, heading, collapsed = false) => {
        if (!items.length) return "";
        return `<details class="project-skill-group"${collapsed ? "" : " open"}>
            <summary>${escapeHtml(heading)} <span>${items.length}</span></summary>
            <ul>${items.map(skillItemMarkup).join("")}</ul>
        </details>`;
    };
    list.innerHTML = [
        renderGroup(groups.project, "项目技能"),
        renderGroup(groups.platform, "平台通用技能", true),
        groups.unknown.length
            ? `<section class="project-skill-unknown"><h4>未知来源</h4><ul>${groups.unknown.map(skillItemMarkup).join("")}</ul></section>`
            : "",
    ].join("") || '<p class="muted">当前平台未发现技能。</p>';
}

async function loadProjectSkillOverview({ refreshSkills = false } = {}) {
    const project = state.activeProjectConfig;
    if (!project) return null;
    const target = selectedProjectSkillTarget();
    if (!target.source || !target.sessionId) {
        state.projectSkillOverview = null;
        state.projectSkillStatus = "unavailable";
        state.projectSkillError = "当前项目没有可用于读取技能的平台会话。";
        renderProjectSkillOverview();
        return null;
    }
    const projectSpace = projectSkillProjectSpace(project);
    const key = contextOverviewKey(
        target.source,
        target.sessionId,
        projectSpace,
        "",
        "project-skills",
    );
    const cached = contextOverviewCacheGet(key);
    const generation = ++projectSkillGeneration;
    state.projectSkillError = "";
    if (cached) {
        state.projectSkillOverview = cached.data;
        state.projectSkillStatus = "loading";
    } else {
        state.projectSkillOverview = null;
        state.projectSkillStatus = "loading";
    }
    renderProjectSkillOverview();
    try {
        const body = {
            source: target.source,
            session_id: target.sessionId,
            refresh_skills: Boolean(refreshSkills),
            draft: "",
        };
        if (state.projectEnabled || project.path) body.project_space = projectSpace;
        const data = normalizeContextOverview(await fetchJson("/api/context-overview", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }));
        if (generation !== projectSkillGeneration || project !== state.activeProjectConfig) return null;
        state.projectSkillOverview = data;
        state.projectSkillStatus = data.skills.status === "ready" ? "ready" : data.skills.status;
        data.cached_at = overviewTimestamp(data) || Math.floor(Date.now() / 1000);
        contextOverviewCacheStore(key, { data, cached_at: data.cached_at });
        renderProjectSkillOverview();
        return data;
    } catch (error) {
        if (generation !== projectSkillGeneration) return null;
        state.projectSkillStatus = "error";
        state.projectSkillError = error.message || "技能名单读取失败";
        if (cached) state.projectSkillOverview = cached.data;
        renderProjectSkillOverview();
        return null;
    }
}

function currentContextProject() {
    const root = String(
        state.contextOverview?.project_space?.project?.root
        || state.contextPacket?.cwd
        || state.sessionCwd
        || "",
    ).trim();
    if (!root) return null;
    const groups = sessionProjectGroups(state.sessions);
    const group = groups.find((project) => project.path === root);
    if (group) return group;
    const sessions = state.sessions.filter((session) => sessionProjectPath(session) === root);
    if (state.sessionId && state.source
            && !sessions.some((session) => session.source === state.source
                && session.session_id === state.sessionId)) {
        sessions.unshift({
            source: state.source,
            session_id: state.sessionId,
            title: state.contextPacket?.session_title || "当前会话",
            cwd: root,
        });
    }
    return { path: root, name: projectName(root), sessions };
}

function scheduleProjectSkillReload() {
    if (projectSkillTimer) clearTimeout(projectSkillTimer);
    projectSkillTimer = setTimeout(() => {
        projectSkillTimer = null;
        if (state.activeProjectConfig) void loadProjectSkillOverview();
    }, 250);
}

function showProjectSuggestion() {
    const root = $("#project-root").value.trim();
    const suggestion = state.projectSuggestion;
    const selectedRoot = root || suggestion;
    const sourceLabel = root ? "手动关联" : suggestion ? "会话建议" : "尚未关联";
    $("#project-summary").textContent = selectedRoot
        ? `· ${projectName(selectedRoot)} · ${selectedRoot}（${sourceLabel}）`
        : "· 尚未关联";
    $("#project-suggestion").textContent = suggestion
        ? `会话建议 ${suggestion}` : "当前会话没有可用的本机目录，可以手动填写项目路径。";
    $("#project-use-suggestion").disabled = !root || !suggestion;
}

async function loadProjectSuggestion() {
    if (!state.projectEnabled || !state.sessionId) return;
    const generation = ++projectSuggestionGeneration;
    const source = state.source;
    const sessionId = state.sessionId;
    const isCurrent = () => generation === projectSuggestionGeneration
        && source === state.source && sessionId === state.sessionId;
    try {
        const data = await fetchJson("/api/project-space", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ source, session_id: sessionId }),
        });
        if (!isCurrent()) return;
        state.projectSuggestion = data.suggested_root || "";
        showProjectSuggestion();
    } catch {
        if (!isCurrent()) return;
        $("#project-suggestion").textContent = "暂时无法读取项目建议，可以手动填写项目路径。";
    }
}

function renderProjectPreview(data = null) {
    state.projectPreview = data;
    const panel = $("#project-evidence");
    panel.classList.toggle("hidden", !data);
    if (!data) {
        $("#project-evidence-body").innerHTML = "";
        return;
    }
    const uses = data.uses || [];
    const labels = { loaded: "Agent 已加载", discovered: "按平台配置发现", pending: "待匹配",
        unmatched: "不匹配", explicit: "用户指定" };
    const target = data.target || {};
    const destination = target.session_id
        ? [sourceLabel(target.source), target.title || target.session_id, target.cwd].filter(Boolean).join(" · ")
        : "尚未绑定会话";
    const edited = state.result !== state.projectBaseline;
    $("#project-evidence-count").textContent = edited ? "· 原始生成记录" : `· 采用 ${uses.length} 项`;
    const sources = (data.sources || []).map((item) => {
        const adopted = uses.filter((use) => use.id === item.id);
        const disposition = adopted.length ? "已写入提示词" : item.considered ? "模型参考，未写入" : "未采用";
        return `<li class="project-source">
            <strong>${escapeHtml(item.id)} · ${escapeHtml(item.path)}</strong>
            <div class="muted">${item.kind === "reference" ? "参考资料" : "项目规则"} · ${escapeHtml(labels[item.status] || item.status)} · ${disposition}</div>
            <div class="project-path">${escapeHtml(item.origin || "")}</div>
            <div class="muted">适用范围 ${escapeHtml(item.scope || "")}</div>
            ${adopted.length ? adopted.map((use) => `<p>${escapeHtml(use.requirement)}</p><blockquote>${escapeHtml(use.quote)}</blockquote>`).join("")
                : `<blockquote>${escapeHtml(item.excerpt || "")}</blockquote>`}
        </li>`;
    }).join("");
    const issues = (data.issues || []).map((issue) =>
        `<li>${escapeHtml(issue.path)} · ${escapeHtml(issue.detail)}</li>`).join("");
    $("#project-evidence-body").innerHTML = `
        <div class="project-path"><strong>目标会话</strong> ${escapeHtml(destination)}</div>
        <div class="project-path"><strong>关联项目</strong> ${escapeHtml(data.project?.root || "未关联")}</div>
        ${edited ? '<p class="muted">结果已编辑，下方出处对应原始生成版本。</p>' : ""}
        ${data.discovery_inferred ? '<p class="muted">平台发现基于当前本机配置，会话启动参数可能影响加载范围。</p>' : ""}
        ${issues ? `<ul class="project-issues">${issues}</ul>` : ""}
        ${sources ? `<ul class="project-sources">${sources}</ul>` : '<p class="muted">本次没有可引用的规则或资料。</p>'}`;
}

function resetProjectResult() {
    bindingGeneration += 1;
    state.projectFingerprint = "";
    state.projectBaseline = "";
    renderProjectPreview();
    setResult("");
    setBusy(false);
}

function updateDraftHistoryControls() {
    draftUndoButton.disabled = !document.queryCommandEnabled?.("undo");
    draftRedoButton.disabled = !document.queryCommandEnabled?.("redo");
}

function showGeneratedProject(data, text) {
    state.projectFingerprint = data.project_fingerprint || "";
    state.projectBaseline = text;
    renderProjectPreview(data.project_space || null);
}

function setSessionBinding(source, sessionId) {
    if (state.source === source && state.sessionId === sessionId) return;
    state.source = source;
    state.sessionId = sessionId;
    resetNextStepPlan();
    projectSuggestionGeneration += 1;
    state.context = "";
    state.contextPacket = null;
    state.targetCwd = "";
    state.projectSuggestion = "";
    if (state.projectEnabled) {
        $("#project-target-files").value = "";
        $("#project-rules").value = "";
        if (!$("#project-root").value.trim()) $("#project-references").value = "";
        showProjectSuggestion();
    }
    resetContextOverview({ primeCache: true, clearContextError: true });
    resetProjectResult();
    applySessionModel();
}

async function loadContext(sessionId = null, source = null) {
    const generation = ++contextLoadGeneration;
    const requestedSessionId = cleanSessionId(sessionId);
    const wantedSource = source || state.source || "";
    if (requestedSessionId || wantedSource !== state.source) {
        setSessionBinding(wantedSource, requestedSessionId || "");
        updateSourceUi();
    }
    state.contextLoadError = "";
    applySessionModel();
    renderTargetModel();
    contextPreview.textContent = "正在读取当前会话...";
    let overviewRequest = loadContextOverview();
    const params = new URLSearchParams();
    if (wantedSource) params.set("source", wantedSource);
    if (requestedSessionId) params.set("session_id", requestedSessionId);
    const suffix = params.size ? `?${params.toString()}` : "";
    try {
        const data = await fetchJson(`/api/context${suffix}`);
        if (generation !== contextLoadGeneration) return;
        const nextSource = data.source || wantedSource || "";
        const nextSessionId = cleanSessionId(data.session_id) || requestedSessionId || "";
        const bindingChanged = state.source !== nextSource || state.sessionId !== nextSessionId;
        setSessionBinding(nextSource, nextSessionId);
        if (bindingChanged) overviewRequest = loadContextOverview();
        const cwd = data.cwd || "";
        if (state.projectEnabled && state.targetCwd && state.targetCwd !== cwd) {
            $("#project-target-files").value = "";
            $("#project-rules").value = "";
            if (!$("#project-root").value.trim()) $("#project-references").value = "";
            resetProjectResult();
        }
        state.targetCwd = cwd;
        state.context = data.context || "";
        state.contextPacket = data;
        renderContextOverview();
        void loadProjectSuggestion();
        state.sessionCwd = String(data.cwd || "");
        applySessionModel(data);
        updateSourceUi();
        updateBindingSummary(data.session_title || data.cwd, state.sessionId, state.source);
        if (data.requires_binding) {
            const message = data.error || "Sidecar 无法明确判断当前归属会话";
            state.contextPacket = null;
            applyContextSoftFailure(message);
            contextPreview.textContent = `${message}，请打开会话列表选择。`;
            bindingNote.textContent = "未自动绑定；请选择一个会话，不会使用最新文件猜测。";
            await loadSessions();
            openSessionModal();
            history.replaceState(null, "", window.location.pathname);
            return;
        }
        if (!data.available) {
            const message = data.error || "没有可用上下文";
            state.contextPacket = null;
            applyContextSoftFailure(message);
            contextPreview.textContent = message;
            bindingNote.textContent = message;
            return;
        }
        const methodLabels = {
            "url-explicit": "URL 显式绑定",
            "right-panel-route": "右侧面板自动绑定",
            "path-explicit": "路径绑定",
            "file-log": "会话日志绑定",
        };
        const method = methodLabels[data.binding_method]
            || humanizeIdentifier(data.binding_method)
            || "自动绑定";
        const title = data.session_title || data.cwd || "未命名会话";
        contextMeta.title = `${method} · ${title}`;
        contextPreview.textContent = data.context;
        bindingNote.textContent = `项目：${projectName(data.cwd)} · session ${shortId(state.sessionId)}`;
        bindingNote.title = data.cwd || "";
        const url = new URL(window.location.href);
        if (state.source) url.searchParams.set("source", state.source);
        else url.searchParams.delete("source");
        url.searchParams.set("session_id", state.sessionId);
        history.replaceState(null, "", url);
        await loadSessions();
        if (generation !== contextLoadGeneration) return;
        renderLatestSessionAction();
        await overviewRequest;
        if (generation === contextLoadGeneration) await loadNextStepPlan();
    } catch (error) {
        if (generation !== contextLoadGeneration) return;
        state.contextLoadError = error.message || "上下文读取失败";
        if (state.contextOverview) state.contextOverviewCacheHit = true;
        renderContextOverview();
        contextPreview.textContent = String(error);
        bindingNote.textContent = "读取失败，请检查本地服务。";
        await overviewRequest;
    }
}

function refreshBoundContext() {
    if (!state.sessionId || !state.source || state.busy || state.sending) {
        return Promise.resolve();
    }
    return loadContext(state.sessionId, state.source);
}

function bindSession(source, sessionId) {
    setSessionBinding(source, cleanSessionId(sessionId));
    setOnboardingState("complete");
    state.effectiveModel = "";
    state.effectiveModelSource = "";
    applySessionModel();
    renderEffectiveModel();
    updateSourceUi();
    updateBindingSummary("", state.sessionId, state.source);
    loadNewSessionModels();
    return loadContext(sessionId, source);
}

async function polish() {
    const draft = draftEl.value.trim();
    if (!draft || state.busy) {
        if (!draft) {
            showToast("先写一段草稿");
            draftEl.focus();
        }
        return;
    }
    const generation = bindingGeneration;
    const polishGeneration = ++polishRequestGeneration;
    const requestSource = state.source;
    const requestSessionId = state.sessionId;
    const analysisGeneration = beginDraftAnalysis(draft);
    setBusy(true);
    emptyState.classList.add("hidden");
    try {
        const modelSelection = effectivePolishModelSelection();
        const data = await fetchJson("/api/polish", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                draft,
                mode: state.mode,
                use_context: $("#use-context").checked,
                context: state.fallbackContext.trim() || state.context,
                session_id: state.sessionId,
                source: state.source,
                output_style: state.outputStyle,
                output_structure: state.outputStructure,
                ...projectPayload(),
                ...polishModelRequestFields(modelSelection),
            }),
        });
        if (generation !== bindingGeneration || polishGeneration !== polishRequestGeneration) {
            return;
        }
        if (data.ok === false) throw new Error(data.error || "润色失败");
        confirmPolishModelAfterSuccess(data);
        setResult(data.polished, {
            skillMatching: data.skill_matching,
            preserveDraftAnalysis: true,
            preservePolishRequest: true,
        });
        applyDraftAnalysis(data.draft_analysis, analysisGeneration, {
            binding: generation,
            source: requestSource,
            sessionId: requestSessionId,
            draft,
        });
        showGeneratedProject(data, data.polished);
        const autoCopy = $("#auto-copy").checked;
        const copied = autoCopy ? await copyResult({ silent: true }) : false;
        if (generation !== bindingGeneration) return;
        let message = `润色完成 · ${data.elapsed_ms} ms`;
        if (autoCopy) {
            message += copied ? " · 已自动复制" : " · 自动复制失败，请点击“复制结果”";
        }
        showToast(message);
    } catch (error) {
        if (generation !== bindingGeneration || polishGeneration !== polishRequestGeneration) {
            return;
        }
        const reverted = error.code === "polish_model_failed"
            ? revertPolishModelAfterFailure()
            : false;
        emptyState.classList.remove("hidden");
        statusBadge.textContent = "失败";
        showToast(
            reverted
                ? `润色模型验证失败，已恢复上一模型：${error.message || "未知错误"}`
                : (error.message || "润色失败"),
        );
    } finally {
        if (generation === bindingGeneration) setBusy(false);
    }
}

const NEXT_STEP_PLANNING_LABELS = {
    execute_existing: "继续已有事项", replan_same_task: "同一任务补充计划",
    stage_completion: "阶段完成，等待人工门", goal_complete: "目标完成",
    new_task: "明确的新任务",
};
const NEXT_STEP_LABELS = {
    ready: "草稿已生成，可以编辑后发送或复制。",
    stage_ready: "当前阶段已完成，请处理下一阶段计划或人工批准。",
    in_progress: "当前会话仍在处理这一轮。",
    insufficient_context: "会话中可用的信息不足，请补充上下文后手动重试。",
    completed: "当前任务已完成。",
    needs_user_decision: "请在下方填写回答，再重新分析。",
    stale: "会话已有变化，请重新分析。",
    blocked: "当前任务遇到阻塞。",
};

const NEXT_STEP_ITEM_LABELS = {
    pending: "待处理", blocked: "受阻", deferred: "已延期", in_progress: "进行中",
    awaiting_acceptance: "待验收", completed: "已完成", cancelled: "已取消",
    superseded: "已替代", skipped: "已跳过",
};
const NEXT_STEP_STAGE_LABELS = {
    analysis: "分析", design: "设计",
    pre_implementation_verification: "实施前验证",
    implementation: "实施", verification: "实施后验证",
};
const NEXT_STEP_STAGE_ORDER = {
    analysis: 0, design: 1, pre_implementation_verification: 2,
    implementation: 3, verification: 4,
};
const NEXT_STEP_OWNER_LABELS = { agent: "Agent", user: "用户" };
const NEXT_STEP_ACTION_LABELS = {
    activate: "切换任务", defer: "延期", resume: "恢复", cancel: "取消事项",
    supersede: "标记替代", complete: "确认验收", approve: "批准执行",
};
const NEXT_STEP_HIGH_RISK_ACTIONS = new Set([
    "delete", "deploy", "force_push", "merge", "publish", "push", "release",
    "reset", "rewrite",
]);
const ORCHESTRATOR_WAIT_LABELS = {
    stage_not_approved: "当前阶段尚未批准",
    awaiting_acceptance: "有事项等待验收",
    missing_evidence: "缺少验收证据",
    no_items: "当前阶段没有事项",
    no_dispatchable_items: "当前没有可派发事项",
    ambiguous_dispatch: "派发结果无法确认",
    approval_pending: "有事项等待人工批准",
    gate_rejected: "阶段计划已被拒绝",
    verification_approval: "旧运行正在等待验证命令授权",
    attempt_abandoned: "已放弃一次未知派发",
};

function nextStepApprovalNeedsRiskConfirmation(item) {
    const actions = Array.isArray(item?.actions) ? item.actions : [];
    return actions.some((action) => {
        const tokens = String(action || "").toLowerCase().replaceAll("-", "_")
            .match(/[a-z][a-z0-9_]*/g) || [];
        return tokens.some((token) => NEXT_STEP_HIGH_RISK_ACTIONS.has(token));
    });
}

function updateDraftCount() {
    const label = `${draftEl.value.length} 字`;
    $("#draft-count").textContent = label;
    layoutUi.draftRailCount.textContent = label;
}

function setColumnCollapsed(side, collapsed, { persist = true } = {}) {
    const draft = side === "draft";
    const column = draft ? layoutUi.draftColumn : layoutUi.planColumn;
    const rail = draft ? layoutUi.draftRail : layoutUi.planRail;
    const collapseButton = draft ? layoutUi.draftCollapse : layoutUi.planCollapse;
    const expandButton = draft ? layoutUi.draftExpand : layoutUi.planExpand;
    column.classList.toggle("collapsed", collapsed);
    layoutUi.workspace.classList.toggle(`is-${side}-collapsed`, collapsed);
    rail.hidden = !collapsed;
    collapseButton.setAttribute("aria-expanded", String(!collapsed));
    expandButton.setAttribute("aria-expanded", String(collapsed));
    if (persist) {
        try {
            window.localStorage.setItem(layoutStorageKeys[side], collapsed ? "1" : "0");
        } catch {
            // Layout still works when storage is unavailable.
        }
    }
}

function initializeColumnLayout() {
    for (const side of ["draft", "plan"]) {
        let collapsed = false;
        try {
            collapsed = window.localStorage.getItem(layoutStorageKeys[side]) === "1";
        } catch {
            // Default to expanded.
        }
        setColumnCollapsed(side, collapsed, { persist: false });
    }
    updateDraftCount();
}

layoutUi.draftCollapse.addEventListener("click", () => setColumnCollapsed("draft", true));
layoutUi.draftExpand.addEventListener("click", () => setColumnCollapsed("draft", false));
layoutUi.planCollapse.addEventListener("click", () => setColumnCollapsed("plan", true));
layoutUi.planExpand.addEventListener("click", () => setColumnCollapsed("plan", false));
nextStep.orchestratorStart.addEventListener("click", startOrchestratorRun);
nextStep.orchestratorAutoAcceptL1.addEventListener("change", (event) => {
    updateOrchestratorAutoAccept(event.target.checked);
});
nextStep.orchestratorStagePlanning.addEventListener("change", (event) => {
    updateOrchestratorStagePlanning(event.target.checked);
});
nextStep.orchestratorIsolatedWorktrees.addEventListener("change", (event) => {
    storageSet(`${orchestratorStorageKey()}:isolated-worktrees`, event.target.checked ? "1" : "0");
});
nextStep.orchestratorPause.addEventListener("click", () => changeOrchestratorState("pause"));
nextStep.orchestratorResume.addEventListener("click", () => changeOrchestratorState("resume"));
nextStep.orchestratorRecover.addEventListener("click", recoverOrchestratorRun);
nextStep.orchestratorStageApprove.addEventListener("click", () => changeStagePlan("approve"));
nextStep.orchestratorStageReject.addEventListener("click", () => changeStagePlan("reject"));
nextStep.orchestratorStageRetry.addEventListener("click", () => changeStagePlan("retry"));
nextStep.orchestratorCancel.addEventListener("click", cancelOrchestratorRun);
nextStep.orchestratorRefresh.addEventListener("click", () => loadOrchestratorRun());
initializeColumnLayout();

function resetNextStepPlan() {
    nextStepPlanBinding += 1;
    nextStepPlanGeneration += 1;
    nextStepPlan = null;
    nextStepPlanMessage = "";
    nextStepPlanAttempted = false;
    nextStepPlanBusy = null;
    nextStepPlanAction = null;
    nextStepArchiveOpen = false;
    nextStep.useDirection.checked = false;
    resetOrchestratorPanel();
    renderNextStepPlan();
}

function orchestratorStorageKey() {
    return [
        "prompt-sidecar-orchestrator-run", state.promptUser, state.source, state.sessionId,
    ].join(":");
}

function orchestratorAutoAcceptStorageKey() {
    return `${orchestratorStorageKey()}:auto-accept-l1`;
}

function resetOrchestratorPanel() {
    orchestratorBinding += 1;
    if (orchestratorTimer) window.clearTimeout(orchestratorTimer);
    orchestratorTimer = null;
    orchestratorRun = null;
    orchestratorBusy = false;
    orchestratorMessage = "";
    orchestratorRetryItemId = "";
    renderOrchestratorPanel();
}

function orchestratorStatusLabel(status) {
    return {
        created: "待启动",
        running: "运行中",
        paused: "已暂停",
        waiting_stage_plan: "等待阶段计划",
        waiting_stage_approval: "等待阶段批准",
        waiting_user: "等待人工处理",
        completed: "已完成",
        failed: "异常",
        cancelled: "已取消",
    }[status] || status || "未启动";
}

function renderOrchestratorPanel() {
    const available = nextStepIsAvailable() && Boolean(nextStepPlan);
    nextStep.orchestratorPanel.hidden = !available;
    if (!available) return;
    const run = orchestratorRun?.run || null;
    const detail = orchestratorRun;
    const task = detail?.task || null;
    const status = run?.status || "idle";
    const terminalRun = Boolean(
        run && ["completed", "cancelled"].includes(run.status),
    );
    const autoAccept = run
        ? Boolean(run.policy?.auto_accept_l1)
        : storageGet(orchestratorAutoAcceptStorageKey()) === "1";
    const stagePlanning = run && !terminalRun
        ? run.policy?.stage_planning?.enabled === true
        : true;
    nextStep.orchestratorStatus.textContent = terminalRun
        ? (run.status === "cancelled" ? "上次运行已取消" : "上次运行已完成")
        : orchestratorStatusLabel(status);
    nextStep.orchestratorStatus.className = `orchestrator-status ${status}`;
    nextStep.orchestratorMessage.textContent = orchestratorMessage;
    nextStep.orchestratorAutoAcceptL1.checked = autoAccept;
    nextStep.orchestratorAutoAcceptL1.disabled = orchestratorBusy || Boolean(
        run && !["created", "running", "paused"].includes(run.status));
    nextStep.orchestratorIsolatedWorktrees.checked = run && !terminalRun
        ? run.policy?.worker_mode !== "shared"
        : storageGet(`${orchestratorStorageKey()}:isolated-worktrees`) === "1";
    nextStep.orchestratorIsolatedWorktrees.disabled = orchestratorBusy || Boolean(run && !terminalRun);
    nextStep.orchestratorStagePlanning.checked = stagePlanning;
    nextStep.orchestratorStagePlanning.disabled = orchestratorBusy || Boolean(
        run && ![
            "created", "running", "paused", "waiting_stage_plan",
            "waiting_stage_approval", "waiting_user",
        ].includes(run.status));
    nextStep.orchestratorStart.hidden = Boolean(
        run && run.status !== "created" && !terminalRun,
    );
    nextStep.orchestratorStart.textContent = run?.status === "created"
        ? "启动此运行"
        : terminalRun ? "新建运行" : "启动";
    nextStep.orchestratorStart.disabled = orchestratorBusy || !nextStepPlan;
    nextStep.orchestratorPause.hidden = !run || run.status !== "running";
    nextStep.orchestratorPause.disabled = orchestratorBusy;
    const legacyVerificationWait = status === "waiting_user"
        && run?.wait_code === "verification_approval";
    nextStep.orchestratorResume.hidden = status !== "paused" && !legacyVerificationWait;
    nextStep.orchestratorResume.textContent = legacyVerificationWait
        ? "交给 Worker 验证并继续" : "恢复";
    nextStep.orchestratorResume.disabled = orchestratorBusy;
    nextStep.orchestratorRecover.hidden = !run || run.status !== "failed";
    nextStep.orchestratorRecover.disabled = orchestratorBusy;
    const gate = task?.stage_gate || {};
    const gateDraft = gate.draft && Array.isArray(gate.draft.items) ? gate.draft.items : [];
    const canApproveGate = Boolean(
        run && gate.status === "awaiting_approval"
        && ["waiting_stage_approval", "waiting_user"].includes(run.status),
    );
    const canRetryGate = Boolean(
        run && ["failed", "rejected"].includes(gate.status)
        && ["waiting_user", "waiting_stage_plan"].includes(run.status),
    );
    nextStep.orchestratorStageApprove.hidden = !canApproveGate;
    nextStep.orchestratorStageReject.hidden = !canApproveGate;
    nextStep.orchestratorStageRetry.hidden = !canRetryGate;
    nextStep.orchestratorStageApprove.disabled = orchestratorBusy;
    nextStep.orchestratorStageReject.disabled = orchestratorBusy;
    nextStep.orchestratorStageRetry.disabled = orchestratorBusy;
    nextStep.orchestratorCancel.hidden = !run || ["completed", "cancelled"].includes(run.status);
    nextStep.orchestratorCancel.disabled = orchestratorBusy;
    nextStep.orchestratorRefresh.disabled = orchestratorBusy || !run;
    if (!run) {
        nextStep.orchestratorSummary.innerHTML = `
            <p class="orchestrator-message">当前事项尚未交给自动调度；${
                autoAccept ? "L1 验证通过后将自动验收。" : "L1 验证通过后等待人工验收。"
            }</p>`;
        return;
    }
    const items = Array.isArray(task?.items) ? task.items : [];
    const activeItems = items.filter((item) =>
        !NEXT_STEP_TERMINAL_STATUSES.has(item.status));
    const running = detail.attempts.filter((attempt) =>
        ["reserved", "sent", "started", "result_ready"].includes(attempt.status)).length;
    const awaiting = items.filter((item) => item.status === "awaiting_acceptance").length;
    const approvedItemIds = new Set(detail.events
        .filter((event) => event.event_type === "item_approved")
        .map((event) => event.item_id));
    const approvals = detail.events.filter((event) =>
        event.event_type === "approval_required" && !approvedItemIds.has(event.item_id));
    const itemRows = activeItems.slice(0, 8).map((item) => `<li class="orchestrator-item">
        <strong>${escapeHtml(item.title || item.id)}</strong>
        <span>${escapeHtml(NEXT_STEP_ITEM_LABELS[item.status] || item.status)}</span>
    </li>`).join("");
    const expectsWorktree = activeItems.some((item) =>
        Array.isArray(item.write_paths) && item.write_paths.length);
    const worktreeText = detail.worktrees.length
        ? `${detail.worktrees.length} 个`
        : expectsWorktree ? "等待创建" : "只读执行，无 worktree";
    const worktreeMarkup = detail.worktrees.length ? `<ul class="orchestrator-items">${
        detail.worktrees.slice(0, 4).map((worktree) => `<li class="orchestrator-item">
            <strong>${escapeHtml(worktree.path || worktree.id || "worktree")}</strong>
            <span>${escapeHtml(worktree.state || "unknown")}</span>
            ${worktree.branch ? `<small>${escapeHtml(worktree.branch)}</small>` : ""}
            <small>租约 ${escapeHtml(String(worktree.lease_count ?? 0))} · 更新 ${
                escapeHtml(formatPlanTimestamp(worktree.updated_at) || "未记录")
            }</small>
        </li>`).join("")
    }</ul>` : "";
    const gateMarkup = gate.status ? `
        <div class="orchestrator-stage-gate">
            <p><strong>阶段闸门</strong>：
                ${escapeHtml(gate.from_stage || "?")} → ${escapeHtml(gate.to_stage || "?")}
                · ${escapeHtml(gate.status || "")}
            </p>
            ${gate.error ? `<p class="orchestrator-alert">${escapeHtml(gate.error)}</p>` : ""}
            ${gateDraft.length ? `<ul class="orchestrator-items">${gateDraft.map((item) => `
                <li class="orchestrator-item"><strong>${escapeHtml(item.title || item.key || "下一阶段事项")}</strong>
                <span>${escapeHtml(item.reason || item.scope || "")}</span>
                ${Array.isArray(item.actions) && item.actions.length
                    ? `<small>动作：${escapeHtml(item.actions.join("、"))}</small>` : ""}
                ${Array.isArray(item.write_paths) && item.write_paths.length
                    ? `<small>路径：${escapeHtml(item.write_paths.join("、"))}</small>` : ""}
                ${Array.isArray(item.completion_criteria) && item.completion_criteria.length
                    ? `<small>完成条件：${escapeHtml(item.completion_criteria.join("；"))}</small>` : ""}
                </li>`).join("")}</ul>` : ""}
            ${canApproveGate ? '<p class="orchestrator-message">请审核下一阶段的事项和完成条件，批准后才会派发。</p>' : ""}
        </div>` : "";
    nextStep.orchestratorSummary.innerHTML = `
        <div class="orchestrator-meter"><span>活动事项</span><span>${activeItems.length}</span></div>
        <div class="orchestrator-meter"><span>运行中派发</span><span>${running}</span></div>
        <div class="orchestrator-meter"><span>连续无进展</span><span>${
            escapeHtml(String(run.stall_count || 0))
        } 轮</span></div>
        <div class="orchestrator-meter"><span>验收方式</span><span>${
            autoAccept ? "L1 自动" : `L1 人工 · ${awaiting} 待验收`
        }</span></div>
        <div class="orchestrator-meter"><span>Worktree</span><span>${escapeHtml(worktreeText)}</span></div>
        ${run.status === "failed" ? `<p class="orchestrator-alert">运行异常：${
            escapeHtml(run.last_error || "未知错误")
        }。恢复后未确认的派发会转为未知，且不会自动重发。</p>` : ""}
        ${run.status === "waiting_user" ? `<p class="orchestrator-alert">等待人工处理：${
            escapeHtml(ORCHESTRATOR_WAIT_LABELS[run.wait_code]
                || run.last_error || run.wait_code || "需要确认下一步")
        }</p>` : ""}
        ${approvals.length ? `<p class="orchestrator-alert">有 ${approvals.length} 个事项需要审批；
            首版不会自动执行 L2/L3。</p>` : ""}
        ${gateMarkup}
        ${worktreeMarkup}
        <ul class="orchestrator-items">${itemRows || '<li class="orchestrator-item">当前没有活动事项</li>'}</ul>`;
}

function scheduleOrchestratorRefresh(runId, binding) {
    if (orchestratorTimer) window.clearTimeout(orchestratorTimer);
    orchestratorTimer = null;
    const status = orchestratorRun?.run?.status;
    if (!runId || ![
        "running", "paused", "waiting_stage_plan",
        "waiting_stage_approval", "waiting_user",
    ].includes(status)) return;
    orchestratorTimer = setTimeout(() => {
        if (binding === orchestratorBinding) loadOrchestratorRun({ quiet: true });
    }, 2000);
}

async function loadOrchestratorRun({ quiet = false } = {}) {
    const binding = orchestratorBinding;
    const runId = storageGet(orchestratorStorageKey());
    if (!runId) {
        orchestratorRun = null;
        orchestratorMessage = "";
        renderOrchestratorPanel();
        return;
    }
    if (!quiet) orchestratorBusy = true;
    renderOrchestratorPanel();
    let shouldRenderPlan = !quiet;
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(runId)}`),
            promptRequestOptions(),
        );
        if (binding !== orchestratorBinding || runId !== storageGet(orchestratorStorageKey())) return;
        const changed = JSON.stringify(data) !== JSON.stringify(orchestratorRun);
        orchestratorRun = data;
        if (changed) {
            orchestratorMessage = data.plan_error || "";
            shouldRenderPlan = true;
        }
    } catch (error) {
        if (binding !== orchestratorBinding
            || runId !== storageGet(orchestratorStorageKey())) return;
        orchestratorRun = null;
        shouldRenderPlan = true;
        if (error.status === 404) {
            storageSet(orchestratorStorageKey(), "");
            orchestratorMessage = "保存的运行记录已不存在。";
        } else {
            orchestratorMessage = error.message || "自动调度状态读取失败。";
        }
    } finally {
        if (binding === orchestratorBinding
            && runId === storageGet(orchestratorStorageKey())) {
            orchestratorBusy = false;
            if (shouldRenderPlan) renderNextStepPlan();
            scheduleOrchestratorRefresh(runId, binding);
        }
    }
}

async function startOrchestratorRun() {
    if (orchestratorBusy || !nextStepPlan) return;
    const binding = orchestratorBinding;
    const task = activeNextStepTask();
    if (!task) return;
    const allowedWritePaths = [...new Set((task.items || [])
        .flatMap((item) => Array.isArray(item.write_paths) ? item.write_paths : []))];
    const autoAcceptL1 = nextStep.orchestratorAutoAcceptL1.checked;
    const workerMode = nextStep.orchestratorIsolatedWorktrees.checked ? "isolated" : "shared";
    const projectDirectory = state.targetCwd || state.contextPacket?.cwd || "";
    orchestratorBusy = true;
    orchestratorMessage = "正在创建自动调度运行…";
    renderOrchestratorPanel();
    try {
        let run = orchestratorRun?.run;
        if (!run || run.status !== "created") {
            const created = await fetchJson(promptApiUrl("/api/orchestrator/plans"), promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    source: state.source,
                    session_id: state.sessionId,
                    task_id: task.id,
                    max_workers: 1,
                    policy: {
                        repo_root: projectDirectory,
                        worker_mode: projectDirectory ? workerMode : "isolated",
                        verification_mode: "worker",
                        allowed_write_paths: allowedWritePaths,
                        auto_accept_l1: autoAcceptL1,
                        worker_model_id: state.sessionModel || "",
                        stage_planning: {
                            enabled: nextStep.orchestratorStagePlanning.checked,
                            timeout_seconds: 120,
                            max_attempts: 1,
                            model_id: "",
                        },
                    },
                }),
            }));
            if (binding !== orchestratorBinding) return;
            run = created.run;
            storageSet(orchestratorStorageKey(), run.run_id);
        }
        const started = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/start`),
            promptRequestOptions({
                method: "POST", body: JSON.stringify({ worker_verification: true }),
            }),
        );
        if (binding !== orchestratorBinding) return;
        orchestratorRun = { run: started.run, task, attempts: [], worktrees: [], events: [] };
        orchestratorMessage = "已启动；状态会每 2 秒刷新。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "启动自动调度失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderOrchestratorPanel();
        }
    }
}

async function updateOrchestratorAutoAccept(enabled) {
    storageSet(orchestratorAutoAcceptStorageKey(), enabled ? "1" : "0");
    const binding = orchestratorBinding;
    const run = orchestratorRun?.run;
    if (!run) {
        renderOrchestratorPanel();
        return;
    }
    if (orchestratorBusy || !["created", "running", "paused"].includes(run.status)) {
        renderOrchestratorPanel();
        return;
    }
    orchestratorBusy = true;
    orchestratorMessage = enabled ? "正在开启 L1 自动验收…" : "正在切回 L1 人工验收…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/policy`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({ auto_accept_l1: enabled }),
            }),
        );
        if (binding !== orchestratorBinding || orchestratorRun?.run?.run_id !== run.run_id) return;
        orchestratorRun.run = data.run;
        orchestratorMessage = enabled ? "后续 L1 验证结果将自动验收。" : "后续 L1 验证结果将等待人工验收。";
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "自动验收设置失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderOrchestratorPanel();
        }
    }
}

async function updateOrchestratorStagePlanning(enabled) {
    const run = orchestratorRun?.run;
    if (!run) {
        renderOrchestratorPanel();
        return;
    }
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = enabled ? "正在启用阶段计划生成…" : "正在关闭阶段计划生成…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/policy`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    stage_planning_enabled: enabled,
                    stage_planning_timeout: 120,
                }),
            }),
        );
        if (binding !== orchestratorBinding) return;
        orchestratorRun.run = data.run;
        orchestratorMessage = enabled
            ? "阶段完成后会生成下一阶段草稿，批准前不会派发。"
            : "阶段完成后不会自动生成下一阶段计划。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "阶段计划设置失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderOrchestratorPanel();
        }
    }
}

async function changeStagePlan(action) {
    const run = orchestratorRun?.run;
    const gate = orchestratorRun?.task?.stage_gate;
    if (!run || !gate || orchestratorBusy) return;
    let reason = "";
    if (action === "reject") {
        reason = window.prompt("请输入拒绝阶段草稿的理由。", "")?.trim() || "";
        if (!reason) {
            orchestratorMessage = "拒绝草稿需要填写理由。";
            renderOrchestratorPanel();
            return;
        }
    }
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = action === "approve"
        ? "正在批准下一阶段…"
        : action === "reject" ? "正在拒绝草稿…" : "正在重新生成阶段计划…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/stage-plan/${action}`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    request_id: gate.request_id || "",
                    draft_digest: gate.draft_digest || "",
                    reason,
                    worker_verification: action === "approve",
                }),
            }),
        );
        if (binding !== orchestratorBinding) return;
        orchestratorRun.run = data.run;
        orchestratorMessage = action === "approve"
            ? "已批准，下一阶段事项会重新进入调度。"
            : action === "reject" ? "已拒绝，当前不会派发下一阶段事项。"
                : "已请求重新生成，稍后刷新状态。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "阶段闸门操作失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderOrchestratorPanel();
        }
    }
}

async function changeOrchestratorState(action) {
    const run = orchestratorRun?.run;
    if (!run || orchestratorBusy) return;
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = action === "pause" ? "正在暂停…" : "正在恢复…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/${action}`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    worker_verification: action === "resume",
                }),
            }),
        );
        orchestratorRun.run = data.run;
        orchestratorMessage = action === "pause" ? "已暂停新派发。" : "已恢复调度。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        orchestratorMessage = error.message || "自动调度状态更新失败。";
    } finally {
        orchestratorBusy = false;
        renderOrchestratorPanel();
    }
}

async function cancelOrchestratorRun() {
    const run = orchestratorRun?.run;
    if (!run || orchestratorBusy || ["completed", "cancelled"].includes(run.status)) return;
    const reason = window.prompt("请输入取消自动调度运行的理由。", "")?.trim() || "";
    if (!reason) {
        orchestratorMessage = "取消运行需要填写理由。";
        renderOrchestratorPanel();
        return;
    }
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = "正在取消自动调度运行…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/cancel`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({ reason }),
            }),
        );
        if (binding !== orchestratorBinding) return;
        orchestratorRun.run = data.run;
        orchestratorMessage = "运行已取消；不会继续派发新事项。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "取消运行失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderOrchestratorPanel();
        }
    }
}

async function recoverOrchestratorRun() {
    const run = orchestratorRun?.run;
    if (!run || run.status !== "failed" || orchestratorBusy) return;
    orchestratorBusy = true;
    orchestratorMessage = "正在恢复异常运行…";
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/runs/${encodeURIComponent(run.run_id)}/recover`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({ reason: "用户从自动调度面板恢复异常运行" }),
            }),
        );
        orchestratorRun.run = data.run;
        await loadOrchestratorRun({ quiet: true });
        orchestratorMessage = "已恢复为暂停；未确认派发已转为未知，请检查后重试。";
    } catch (error) {
        orchestratorMessage = error.message || "恢复异常运行失败。";
    } finally {
        orchestratorBusy = false;
        renderOrchestratorPanel();
    }
}

function activeNextStepTask() {
    return PlanModelApi.activeTask(nextStepPlan);
}

function sortedNextStepItems(task) {
    // The server applies dependencies, priority and the user's preferred order.
    return task?.items || [];
}

const NEXT_STEP_TERMINAL_STATUSES = PlanModelApi.TERMINAL_STATUSES;

function isNextStepTerminal(item) {
    return PlanModelApi.isTerminal(item);
}

function activeNextStepItems(task) {
    return PlanModelApi.activeItems(task);
}

function nextStepItemReady(task, item) {
    return Boolean(item && item.status === "pending" && !item.blocker
        && (!item.stage || item.stage === task.stage)
        && !task.items.some((entry) => entry.status === "in_progress")
        && (item.depends_on || []).every((id) => task.items.some((dependency) =>
            dependency.id === id && dependency.status === "completed")));
}

function nextStepPlanLocked() {
    return Boolean(orchestratorBusy) || PlanModelApi.planLocked({
        planBusy: nextStepPlanBusy,
        busy: state.busy,
        sending: state.sending,
        analysis: nextStepAnalysis,
    });
}

function planText(value) {
    if (value == null) return "";
    return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function compactPlanText(value, limit = 36) {
    const text = planText(value).replace(/\s+/g, " ").trim();
    if (text.length <= limit) return text;
    return `${text.slice(0, Math.max(1, limit - 1))}…`;
}

function formatPlanTimestamp(value) {
    const text = planText(value);
    if (!text) return "";
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? text : date.toLocaleString("zh-CN", { hour12: false });
}

function planList(values) {
    return (Array.isArray(values) ? values : []).map((value) =>
        `<li>${escapeHtml(planText(value))}</li>`).join("");
}

function capturePlanDetailsState(root = nextStep.planContent) {
    const state = new Map();
    for (const details of root?.querySelectorAll?.("details[data-plan-details]") || []) {
        const key = String(details.dataset?.planDetails || "");
        if (key) state.set(key, Boolean(details.open));
    }
    return state;
}

function restorePlanDetailsState(state, root = nextStep.planContent) {
    for (const details of root?.querySelectorAll?.("details[data-plan-details]") || []) {
        const key = String(details.dataset?.planDetails || "");
        if (key && state.has(key)) details.open = state.get(key);
    }
}

function orchestratorVerificationEvidence(attempt) {
    const raw = attempt?.result?.evidence;
    if (typeof raw !== "string" || !raw.trim()) return null;
    try {
        const evidence = JSON.parse(raw);
        return evidence?.verification && typeof evidence.verification === "object"
            ? evidence.verification : null;
    } catch {
        return null;
    }
}

function renderNextStepGraph(graph, taskId) {
    const details = nextStep.planGraph;
    const scroller = nextStep.planGraphScroll;
    const markup = graph ? PlanGraphApi.renderPlanGraph(graph) : "";
    details.hidden = !graph;
    // Keep the native scrollbar mounted during refresh, including while it is being dragged.
    if (markup !== nextStepGraphMarkup) {
        scroller.innerHTML = markup;
        nextStepGraphMarkup = markup;
    }
    const graphTaskId = graph ? taskId : "";
    if (details.dataset.taskId !== graphTaskId) {
        details.dataset.taskId = graphTaskId;
        if (graph) {
            details.open = true;
            scroller.scrollLeft = 0;
        }
    }
}

function renderNextStepPlan() {
    const detailsState = capturePlanDetailsState();
    const available = nextStepIsAvailable();
    renderOrchestratorPanel();
    const locked = nextStepPlanLocked();
    const hasPlan = Boolean(nextStepPlan || nextStepPlanMessage);
    nextStep.plan.hidden = !available || !hasPlan;
    nextStep.columnEmpty.hidden = !available || hasPlan;
    nextStep.planStatus.textContent = nextStepPlanMessage;
    nextStep.planRefresh.disabled = locked;
    nextStep.planForm.hidden = !nextStepPlanAction;
    nextStep.planSubmit.disabled = locked;
    nextStep.planDismiss.disabled = locked;
    nextStep.planNote.disabled = locked;
    nextStep.planCommit.disabled = locked;
    nextStep.planRisk.disabled = locked;
    if (!nextStepPlan?.tasks.length) {
        nextStep.planTask.innerHTML = "";
        renderNextStepGraph(null, "");
        nextStep.planItems.innerHTML = nextStepPlan
            ? "<p>尚未建立计划，点击分析下一步。</p>" : "";
        nextStep.railCount.textContent = "0 项";
        return;
    }
    const task = activeNextStepTask();
    renderNextStepGraph(nextStepPlan.graph, task?.id || "");
    const tasks = nextStepPlan.tasks.map((entry) => `<option value="${escapeHtml(entry.id)}"
        ${entry.id === task?.id ? "selected" : ""}>${escapeHtml(compactPlanText(entry.goal || entry.id, 34))}
        ${entry.task_status === "archived" ? " · 已归档" : ""}</option>`);
    const items = sortedNextStepItems(task);
    const activeItems = activeNextStepItems(task);
    const archivedItems = items.filter((item) => isNextStepTerminal(item));
    const run = orchestratorRun?.run;
    const canSkipStage = task && Object.hasOwn(NEXT_STEP_STAGE_ORDER, task.stage)
        && task.stage !== "verification"
        && !items.some((item) => item.stage === task.stage && item.status === "completed")
        && !nextStepPlan.decision_required
        && !["planning", "awaiting_approval"].includes(task.stage_gate?.status)
        && !items.some((item) => (!item.stage || item.stage === task.stage)
            && (["in_progress", "awaiting_acceptance"].includes(item.status)
                || (item.scope !== "suggested" && !isNextStepTerminal(item))))
        && (!run || ["created", "paused", "completed", "cancelled"].includes(run.status)
            || (run.status === "waiting_user" && run.wait_code === "no_items"));
    const orchestratorFailed = orchestratorRun?.run?.status === "failed";
    const orchestratorAttemptForItem = (itemId) => (orchestratorRun?.attempts || [])
        .filter((attempt) => attempt.item_id === itemId)
        .sort((left, right) => (left.attempt_number || 0) - (right.attempt_number || 0))
        .at(-1) || null;
    nextStep.railCount.textContent = `${activeItems.length} 项`;
    const button = (action, item, label, disabled = false) =>
        `<button class="small-button" type="button" data-plan-action="${action}"
            data-item-id="${escapeHtml(item.id)}" ${locked || disabled ? "disabled" : ""}>
            ${label}</button>`;
    const renderItem = (item, index, total, { archived = false } = {}) => {
        const recommended = !archived && item.id === task.recommended_item_id;
        const dependencies = (item.depends_on || []).map((id) => {
            const dependency = task.items.find((entry) => entry.id === id);
            return `${dependency?.title || id}（${NEXT_STEP_ITEM_LABELS[dependency?.status]
                || "依赖缺失"}）`;
        });
        const terminal = isNextStepTerminal(item);
        const skipped = item.status === "skipped";
        const dispatchAttempt = orchestratorAttemptForItem(item.id);
        const verificationEvidence = orchestratorVerificationEvidence(dispatchAttempt);
        const stageEligible = !item.stage || item.stage === task.stage;
        const stagePassed = !terminal && item.stage && task.stage
            && Object.hasOwn(NEXT_STEP_STAGE_ORDER, item.stage)
            && Object.hasOwn(NEXT_STEP_STAGE_ORDER, task.stage)
            && NEXT_STEP_STAGE_ORDER[item.stage] < NEXT_STEP_STAGE_ORDER[task.stage];
        const autoDispatchEligible = stageEligible
            && (!item.scope || item.scope === "in_scope")
            && task.stage_entry?.approved !== false
            && (!item.requires_approval || item.approval_status === "approved");
        const activationDependency = (task.items || []).find((entry) =>
            entry.id === item.activation_item_id);
        const activationUnavailable = !terminal
            && item.activation_condition === "on_dependency_failure"
            && activationDependency?.status !== "blocked";
        const correlationIssue = Boolean(
            !terminal && dispatchAttempt && dispatchAttempt.status === "unknown"
            && /(does not match|correlation|does not identify the dispatched|no worker turn matches)/i
                .test(String(dispatchAttempt.reason || "")),
        );
        const resultFailed = Boolean(
            !terminal && dispatchAttempt && dispatchAttempt.status === "failed"
            && (
                dispatchAttempt.turn_id
                || (dispatchAttempt.result || {}).evidence
                || /Worker reported status|Completion criteria failed/i.test(
                    String(dispatchAttempt.reason || ""),
                )
            ),
        );
        const attemptAbandoned = Boolean(
            !terminal && item.status === "pending" && dispatchAttempt?.status === "cancelled",
        );
        const dispatchFailed = Boolean(!terminal && !activationUnavailable && stageEligible
            && autoDispatchEligible && dispatchAttempt
            && ["exception", "failed", "unknown"].includes(dispatchAttempt.status)
            && !correlationIssue && !resultFailed);
        const approvalPending = Boolean(item.requires_approval
            && item.approval_status !== "approved")
            && !terminal && !activationUnavailable && stageEligible
            && task.stage_entry?.approved !== false;
        const displayStatus = skipped
            ? "已跳过"
            : correlationIssue ? "结果待核对"
                : resultFailed ? "验收未通过"
                    : dispatchFailed ? "派发异常"
                : attemptAbandoned ? "已放弃派发"
                : stagePassed ? "阶段已过"
                : !stageEligible ? "阶段未到"
                : item.scope === "suggested" && item.status === "pending" ? "待你选择"
                : activationUnavailable ? "条件未满足"
                    : approvalPending ? "待批准"
                        : NEXT_STEP_ITEM_LABELS[item.status] || item.status;
        const primaryActions = [];
        const moreActions = [];
        const retryAction = (label) => `<button class="small-button" type="button"
            data-orchestrator-retry="${escapeHtml(item.id)}"${
                orchestratorBusy ? " disabled" : ""
            }>${orchestratorBusy && orchestratorRetryItemId === item.id
                ? "正在重新派发…" : label}</button>`;
        if (!terminal && !archived) {
            if (resultFailed && autoDispatchEligible) {
                primaryActions.push(retryAction("重新执行验证"));
            } else if (correlationIssue && autoDispatchEligible) {
                primaryActions.push(retryAction("重新提交并核对"));
            } else if (dispatchFailed) {
                primaryActions.push(retryAction("重试自动派发"));
            } else if (attemptAbandoned && autoDispatchEligible) {
                primaryActions.push(retryAction("重新派发"));
            } else if (approvalPending) {
                primaryActions.push(button("approve", item, "批准执行"));
            } else if (stagePassed) {
                primaryActions.push(button("extract_task", item, "转为后续任务"));
            }
            if (dispatchFailed || correlationIssue || resultFailed) {
                // Keep retry as the only primary action for failed delivery or execution.
            } else if (approvalPending) {
                // Approval is the only executable action until the user confirms.
            } else if (stagePassed) {
                // Convert a stale-stage item before it can enter another run.
            } else if (activationUnavailable || !stageEligible) {
                // A conditional follow-up stays hidden from dispatch until its condition changes.
            } else if (["deferred", "blocked"].includes(item.status)) {
                primaryActions.push(button("resume", item, "恢复事项"));
            } else if (item.status === "awaiting_acceptance" && !orchestratorFailed) {
                primaryActions.push(button("complete", item, "确认验收"));
            } else {
                primaryActions.push(button(
                    "generate", item, "生成本轮草稿", !nextStepItemReady(task, item),
                ));
            }
            moreActions.push(button("up", item, "上移", index === 0));
            moreActions.push(button("down", item, "下移", index === total - 1));
            if (item.activation_condition !== "on_dependency_failure"
                && !["deferred", "in_progress", "awaiting_acceptance"].includes(item.status)) {
                moreActions.push(button("defer", item, "延期"));
            }
            moreActions.push(button("cancel", item, "取消事项"));
            moreActions.push(button("supersede", item, "标记替代"));
            if (dispatchAttempt?.status === "unknown"
                && orchestratorRun?.run?.status === "waiting_user") {
                moreActions.push(`<button class="small-button" type="button"
                    data-orchestrator-abandon="${escapeHtml(item.id)}"${
                        orchestratorBusy ? " disabled" : ""
                    }>放弃未知派发</button>`);
            }
            if (["pending", "in_progress"].includes(item.status)
                || (item.status === "awaiting_acceptance" && orchestratorFailed)) {
                moreActions.push(button("complete", item, "手动标记完成"));
            }
        }
        const completed = item.status === "completed";
        const completionEvidence = completed
            ? item.completion_evidence || (item.evidence || []).at(-1) || ""
            : "";
        const completionMeta = completed
            ? [
                `验收人：${item.completed_by || "未记录"}`,
                `验收时间：${formatPlanTimestamp(item.completed_at) || "未记录"}`,
            ].join(" · ")
            : "";
        const completionMarkup = completed ? `<div class="next-step-completion">
            <p><strong>✓ 验收通过</strong></p>
            <p class="next-step-completion-meta">${escapeHtml(completionMeta)}</p>
            <p class="next-step-completion-evidence"><span>验收证据</span>
                ${escapeHtml(completionEvidence || "未填写")}</p>
            ${item.completion_commit ? `<p class="next-step-completion-commit">Commit：
                <code>${escapeHtml(item.completion_commit)}</code></p>` : ""}
        </div>` : "";
        const number = archived ? "" : `${index + 1}. `;
        const detailMeta = [
            item.owner ? `负责人：${NEXT_STEP_OWNER_LABELS[item.owner] || item.owner}` : "",
            item.stage ? `阶段：${NEXT_STEP_STAGE_LABELS[item.stage] || item.stage}` : "",
            item.priority != null ? `优先级：${item.priority}` : "",
            dependencies.length ? `前置事项：${dependencies.join("；")}` : "",
            item.reason ? `推进理由：${item.reason}` : "",
        ].filter(Boolean);
        const actionMarkup = !terminal && !archived ? `
            <div class="next-step-item-actions">
                ${primaryActions.length ? `<div class="next-step-plan-actions">${primaryActions.join("")}</div>` : ""}
                ${moreActions.length ? `<details class="next-step-item-more"
                    data-plan-details="item:${escapeHtml(item.id)}:more">
                    <summary>更多操作</summary>
                    <div class="next-step-plan-actions">${moreActions.join("")}</div>
                </details>` : ""}
            </div>` : "";
        const dispatchSessionMarkup = dispatchAttempt?.session_id ? `
            <div class="next-step-item-session">
                <span>自动派发会话</span>
                <code title="${escapeHtml(`${dispatchAttempt.source || state.source} · ${dispatchAttempt.session_id}`)}">${escapeHtml(dispatchAttempt.source || state.source)} · ${escapeHtml(dispatchAttempt.session_id)}</code>
            </div>` : "";
        const dispatchErrorMarkup = dispatchFailed && dispatchAttempt.reason
            ? `<p class="next-step-warning">派发失败：${escapeHtml(dispatchAttempt.reason)}</p>` : "";
        const resultFailureMarkup = resultFailed
            ? `<p class="next-step-warning">验收失败：Worker 已返回结果，但执行或完成条件未通过。${escapeHtml(dispatchAttempt.reason || "")}</p>`
            : "";
        const correlationMarkup = correlationIssue
            ? `<p class="next-step-warning">结果待核对：投递已被接受，但未找到与当前事项匹配的 Worker 轮次。${escapeHtml(dispatchAttempt.reason || "")}</p>`
            : "";
        const orchestratorRecoveryMarkup = orchestratorFailed && !terminal
            ? '<p class="next-step-warning">自动运行已异常，请先在自动调度面板恢复运行；也可从“更多操作”手动标记完成。</p>'
            : "";
        const activationReasonMarkup = activationUnavailable
            ? '<p class="next-step-warning">条件未满足：前置验证未发现需要修复的问题，无需执行。</p>'
            : "";
        const skipReasonMarkup = skipped && item.skip_reason
            ? `<p class="next-step-skip-reason">跳过原因：${escapeHtml(item.skip_reason)}</p>`
            : "";
        const blockerBasis = {
            explicit: "原文证据",
            inferred: "模型推断",
            runtime: "系统校验",
        }[item.blocker_basis] || "";
        const blockerMarkup = !terminal && item.blocker ? `<div class="next-step-blocker">
            <p class="next-step-warning">阻塞：${escapeHtml(item.blocker)}</p>
            ${blockerBasis ? `<small class="next-step-blocker-basis">判断依据：${blockerBasis}</small>` : ""}
        </div>` : "";
        const skippedVerification = verificationEvidence?.skipped_commands || [];
        const verificationEvidenceMarkup = verificationEvidence ? `
            <p class="next-step-verification-meta">验证策略：${
                escapeHtml(verificationEvidence.verification_profile || "未记录")
            }</p>
            ${skippedVerification.length ? `<p class="next-step-verification-meta">已跳过：${
                escapeHtml(skippedVerification.map((entry) => JSON.stringify(entry.argv)).join("，"))
            }</p>` : ""}` : "";
        return `<li class="next-step-plan-item${recommended ? " recommended" : ""}${terminal ? " is-terminal" : ""}${archived ? " is-archived" : ""}" data-plan-item="${escapeHtml(item.id)}">
            <div class="next-step-item-title"><strong>${number}${escapeHtml(item.title)}</strong>
                ${completed ? '<span class="next-step-tag next-step-complete-tag">✓ 验收通过</span>' : ""}
                <span class="next-step-tag${dispatchFailed || resultFailed || activationUnavailable ? " next-step-error-tag" : ""}">${escapeHtml(displayStatus)}</span>
                ${item.requires_approval && item.approval_status === "approved"
                    ? '<span class="next-step-context-tag">已批准</span>' : ""}
                ${!terminal && !activationUnavailable && item.scope === "suggested" ? `<span class="next-step-context-tag">${item.authorized_by === "user" ? "当前选择" : "建议"}</span>` : ""}
            </div>
            ${dispatchSessionMarkup}
            ${dispatchErrorMarkup}
            ${resultFailureMarkup}
            ${correlationMarkup}
            ${orchestratorRecoveryMarkup}
            ${activationReasonMarkup}
            ${skipReasonMarkup}
            ${blockerMarkup}
            ${completionMarkup}
            <details data-plan-details="item:${escapeHtml(item.id)}:verification">
                <summary>事项说明与验收条件</summary>
                ${detailMeta.length ? `<ul class="next-step-item-meta">${planList(detailMeta)}</ul>` : ""}
                <p>验收条件</p><ul>${planList(item.completion_criteria) || "<li>尚未提供</li>"}</ul>
                ${verificationEvidenceMarkup}
                <p>来源轮次：${escapeHtml(item.source_turn_id || "未提供")}</p>
                <p>来源原文</p>
                <blockquote>${escapeHtml(item.source_quote || "暂无来源原文")}</blockquote>
                ${item.evidence?.length ? `<p>已有证据</p><ul>${planList(item.evidence)}</ul>` : ""}
            </details>
            ${actionMarkup}
        </li>`;
    };
    const activeRows = activeItems.map((item, index) =>
        renderItem(item, index, activeItems.length, { archived: false }));
    const archivedRows = archivedItems.map((item, index) =>
        renderItem(item, index, archivedItems.length, { archived: true }));
    const archiveMarkup = archivedItems.length ? `<details class="next-step-archive"
        data-plan-details="archive"
        ${nextStepArchiveOpen ? "open" : ""}>
        <summary>已完成与归档 · ${archivedItems.length} 项</summary>
        <ol class="next-step-plan-items next-step-archive-list">${archivedRows.join("")}</ol>
    </details>` : "";
    const deliveries = (nextStepPlan.deliveries || []).filter((entry) => !task
        || entry.task_id === task.id).map((entry) => `<li>${escapeHtml(entry.item_id || "本轮")}
            · ${escapeHtml(NEXT_STEP_DELIVERY_LABELS[entry.delivery_status]
                || entry.delivery_status || "送达状态未知")}
            ${entry.started_turn_id ? ` · 轮次 ${escapeHtml(entry.started_turn_id)}` : ""}</li>`);
    nextStep.planTask.innerHTML = `
        <div class="next-step-task-label">
            <div class="next-step-task-label-row"><span>任务</span>
                <span class="next-step-inline-help" role="img" aria-label="任务归档说明"
                    title="切换历史任务会恢复该任务；归档任务不会参与当前分析和推荐。">?</span>
            </div>
            <select data-plan-task aria-label="任务（切换历史任务会恢复该任务）" ${locked ? "disabled" : ""}>
                ${task ? "" : '<option value="">请选择任务</option>'}${tasks.join("")}
            </select>
        </div>
        ${nextStepPlan.decision_required || nextStepPlan.task_relation === "uncertain"
            ? '<p class="next-step-warning">任务关系待确认，请选择要继续的任务。</p>' : ""}`;
    nextStep.planItems.innerHTML = `
        ${canSkipStage ? `<button class="small-button" type="button"
            data-plan-action="skip_stage" ${locked ? "disabled" : ""}>跳过当前阶段</button>` : ""}
        ${task ? `<div class="next-step-task-badges">
                <span class="next-step-tag">${task.goal_basis === "inferred" ? "推测目标" : "明确目标"}</span>
                <span class="next-step-tag">${escapeHtml(NEXT_STEP_STAGE_LABELS[task.stage] || task.stage || "未指定")}</span>
                <span class="next-step-tag">${task.stage_status === "completed"
                    ? "阶段已完成"
                    : activeItems.length ? `待处理 ${activeItems.length}`
                        : escapeHtml(NEXT_STEP_ITEM_LABELS[task.stage_status]
                            || task.stage_status || "未指定")}</span>
                ${task.stage_status === "completed" && activeItems.length
                    ? `<span class="next-step-tag">后续 ${activeItems.length} 项</span>` : ""}
            </div>
            <details class="next-step-task-context"
                data-plan-details="task:${escapeHtml(task.id)}:context">
                <summary>任务说明、依据与约束</summary>
                <p class="next-step-task-full-goal">${escapeHtml(task.goal)}</p>
                ${task.reason ? `<p>目标依据：${escapeHtml(task.reason)}</p>` : ""}
                ${task.last_planning_mode ? `<p>上次规划：${escapeHtml(
                    NEXT_STEP_PLANNING_LABELS[task.last_planning_mode] || task.last_planning_mode,
                )}${task.last_mode_reason ? ` · ${escapeHtml(task.last_mode_reason)}` : ""}</p>` : ""}
                <p>推荐原因：${escapeHtml(task.selection_reason || "暂无推荐")}</p>
                ${(task.stage_history || []).filter((entry) => entry.status === "skipped")
                    .map((entry) => `<p>已跳过${escapeHtml(
                        NEXT_STEP_STAGE_LABELS[entry.from_stage] || entry.from_stage,
                    )} · ${escapeHtml(entry.reason)}</p>`).join("")}
                ${task.persistent_constraints?.length ? `<p>持续约束</p>
                    <ul>${planList(task.persistent_constraints)}</ul>` : ""}
                ${task.constraints?.length ? `<p>本轮约束</p>
                    <ul>${planList(task.constraints)}</ul>` : ""}
            </details>` : ""}
        ${activeRows.length ? `<ol class="next-step-plan-items">${activeRows.join("")}</ol>`
            : '<p class="column-empty">当前阶段没有待处理事项，可切换任务或重新分析下一步。</p>'}
        ${archiveMarkup}
        ${deliveries.length ? `<ul class="next-step-deliveries">${deliveries.join("")}</ul>` : ""}`;
    restorePlanDetailsState(detailsState);
    const archive = nextStep.planContent.querySelector?.(".next-step-archive");
    if (archive) {
        nextStepArchiveOpen = archive.open;
        archive.addEventListener("toggle", () => {
            nextStepArchiveOpen = archive.open;
        });
    }
}

function focusNextStepRecommendation() {
    const row = nextStep.planContent.querySelector?.(".next-step-plan-item.recommended");
    if (!row) return;
    row.classList.add("next-step-flash");
    row.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    setTimeout(() => row.classList.remove("next-step-flash"), 1200);
}

function acceptNextStepPlan(plan, { analysis = null } = {}) {
    if (plan !== null && (!plan || !Array.isArray(plan.tasks) || plan.version == null)) {
        throw new Error("计划响应格式不完整，请刷新清单。");
    }
    const changed = JSON.stringify(plan) !== JSON.stringify(nextStepPlan);
    nextStepPlan = plan;
    if (changed) {
        nextStepPlanAction = null;
        if (nextStepAnalysis && nextStepAnalysis !== analysis && !nextStepAnalysis.submitted) {
            markNextStepStale(nextStepAnalysis);
            nextStepAnalysis.message = "清单已变化，旧草稿已过期，请重新生成本轮草稿。";
        }
    }
    nextStepPlanMessage = "";
    updateSendControls();
}

function validateNextStepPlanResponse(data, source, sessionId) {
    if (data.source != null && data.source !== source
        || data.session_id != null && data.session_id !== sessionId) {
        throw new Error("计划结果与当前会话不一致。");
    }
    if (!data.ok || !Object.hasOwn(data, "plan")) {
        throw new Error(data.error || "无法读取计划，请刷新清单。");
    }
}

async function loadNextStepPlan() {
    if (!nextStepIsAvailable() || nextStepPlanBusy || nextStepAnalysis?.pending) return;
    nextStepPlanAttempted = true;
    const generation = ++nextStepPlanGeneration;
    const binding = nextStepPlanBinding;
    const { source, sessionId, promptUser } = state;
    const current = () => generation === nextStepPlanGeneration
        && binding === nextStepPlanBinding && promptUser === state.promptUser;
    try {
        const query = new URLSearchParams({ source, session_id: sessionId });
        const data = await fetchJson(promptApiUrl(`/api/next-step/plan?${query}`),
            promptRequestOptions());
        if (!current()) return;
        validateNextStepPlanResponse(data, source, sessionId);
        acceptNextStepPlan(data.plan);
        renderNextStepPlan();
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (!current()) return;
        nextStepPlanMessage = `计划读取失败：${error.message || "请稍后刷新清单"}`;
        renderNextStepPlan();
    }
}

function beginNextStepPlanAction(action, itemId) {
    if (nextStepPlanLocked()) return;
    const task = activeNextStepTask();
    const item = task?.items.find((entry) => entry.id === itemId);
    if (!task || (action !== "skip_stage" && (!item || isNextStepTerminal(item)))) return;
    if (!["skip_stage", "approve", "defer", "cancel", "supersede", "complete"].includes(action)) return;
    if (action === "approve" && orchestratorBusy) return;
    if (action === "defer" && ["in_progress", "awaiting_acceptance"].includes(item.status)) return;
    if (action === "complete" && !["pending", "in_progress", "awaiting_acceptance"]
        .includes(item.status)) return;
    const highRisk = action === "approve" && nextStepApprovalNeedsRiskConfirmation(item);
    nextStepPlanAction = {
        action, itemId, taskId: task.id, version: nextStepPlan.version, highRisk,
    };
    nextStep.planNote.value = "";
    nextStep.planNote.placeholder = action === "approve"
        ? "例如：仅重写 dev 分支，保留 deploy/releases ZIP 提交，并强制推送 origin/dev；执行前先备份仓库。"
        : "";
    nextStep.planCommit.value = "";
    nextStep.planCommitRow.hidden = action !== "complete";
    nextStep.planRisk.checked = false;
    nextStep.planRiskRow.hidden = !highRisk;
    nextStep.planFormError.textContent = "";
    nextStep.planFormLabel.textContent = action === "approve"
        ? `批准“${item.title}”的具体范围（必填）`
        : action === "complete"
            ? "验收证据（必填，请说明实际结果）"
            : action === "skip_stage" ? "跳过当前阶段的原因（必填）"
                : `${NEXT_STEP_ACTION_LABELS[action]}的原因（必填）`;
    nextStep.planSubmit.textContent = action === "approve" ? "批准并继续"
        : action === "skip_stage" ? "确认跳过" : "保存";
    renderNextStepPlan();
    nextStep.planNote.focus();
}

async function submitNextStepPlanAction(event) {
    event.preventDefault();
    if (!nextStepPlanAction || nextStepPlanLocked()) return;
    const note = nextStep.planNote.value.trim();
    if (!note) {
        nextStep.planFormError.textContent = "请填写批准范围、原因或验收证据。";
        nextStep.planNote.focus();
        return;
    }
    const { action, itemId, taskId, version, highRisk } = nextStepPlanAction;
    if (version !== nextStepPlan?.version || taskId !== activeNextStepTask()?.id) return;
    if (action === "approve" && highRisk && !nextStep.planRisk.checked) {
        nextStep.planFormError.textContent = "请先确认历史重写和强制推送的不可逆影响。";
        nextStep.planRisk.focus();
        return;
    }
    const commit = action === "complete" ? nextStep.planCommit.value.trim() : "";
    if (action === "approve") {
        const approval = {
            reason: note,
            risk_acknowledged: Boolean(highRisk && nextStep.planRisk.checked),
        };
        const run = orchestratorRun?.run;
        if (run && !["completed", "cancelled"].includes(run.status)) {
            return approveOrchestratorItem(itemId, approval);
        }
        return mutateNextStepPlan("approve", { item_id: itemId, ...approval });
    }
    await mutateNextStepPlan(action, { item_id: itemId,
        ...(action === "complete"
            ? { evidence: note, ...(commit ? { commit } : {}) }
            : { reason: note }) });
}


async function mutateNextStepPlan(action, fields = {}) {
    if (!nextStepPlan || nextStepPlanLocked()) return;
    const binding = nextStepPlanBinding;
    const operation = {};
    const { source, sessionId } = state;
    const activeRun = orchestratorRun?.run;
    const writableRun = activeRun && !["completed", "cancelled"].includes(activeRun.status);
    const completeThroughRun = action === "complete" && writableRun;
    const skipThroughRun = action === "skip_stage" && writableRun;
    nextStepPlanGeneration += 1;
    nextStepPlanBusy = operation;
    nextStepPlanMessage = "正在保存清单…";
    updateSendControls();
    try {
        const endpoint = completeThroughRun
            ? `/api/orchestrator/items/${encodeURIComponent(fields.item_id)}/complete`
            : skipThroughRun
                ? `/api/orchestrator/runs/${encodeURIComponent(activeRun.run_id)}/skip-stage`
                : "/api/next-step/plan";
        const body = completeThroughRun
            ? {
                run_id: activeRun.run_id,
                evidence: fields.evidence,
                ...(fields.commit ? { commit: fields.commit } : {}),
            }
            : {
                source, session_id: sessionId, version: nextStepPlan.version,
                task_id: nextStepPlan.active_task_id, action, ...fields,
            };
        const data = await fetchJson(promptApiUrl(endpoint), promptRequestOptions({
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }));
        if (binding !== nextStepPlanBinding) return;
        validateNextStepPlanResponse(data, source, sessionId);
        acceptNextStepPlan(data.plan);
        operation.focusRecommendation = true;
        nextStepPlanAction = null;
        if (completeThroughRun || skipThroughRun) {
            await loadOrchestratorRun({ quiet: true });
        }
    } catch (error) {
        if (binding !== nextStepPlanBinding) return;
        if (nextStepErrorCode(error) === "orchestrator_active") {
            nextStepPlanBusy = null;
            nextStepPlanMessage = `清单未保存：${error.message || "请先处理自动调度运行"} `;
        } else if (error.status === 409) {
            if (nextStepAnalysis) markNextStepStale(nextStepAnalysis);
            nextStepPlanBusy = null;
            nextStepPlanAction = null;
            await loadNextStepPlan();
            if (binding !== nextStepPlanBinding) return;
            nextStepPlanMessage = nextStepPlanMessage
                ? `清单版本冲突；${nextStepPlanMessage}`
                : "清单版本冲突，已刷新。请核对后重新操作。";
        } else {
            nextStepPlanMessage = `清单未保存：${error.message || "请稍后重试"}`;
        }
    } finally {
        if (binding === nextStepPlanBinding) {
            if (nextStepPlanBusy === operation) nextStepPlanBusy = null;
            updateSendControls();
            if (operation.focusRecommendation) focusNextStepRecommendation();
        }
    }
}

async function handleNextStepPlanClick(event) {
    const button = event.target.closest("button[data-plan-action]");
    if (button && !button.disabled && !nextStepPlanLocked()) {
        const { planAction: action, itemId } = button.dataset;
        if (action === "generate") return analyzeNextStep({ itemId });
        if (action === "resume") return mutateNextStepPlan("resume", { item_id: itemId });
        if (action === "extract_task") {
            return mutateNextStepPlan("extract_task", {
                item_id: itemId, reason: "将阶段已过的事项转为独立后续任务",
            });
        }
        if (action === "approve") {
            return beginNextStepPlanAction("approve", itemId);
        }
        if (["up", "down"].includes(action)) {
            const task = activeNextStepTask();
            const allItems = sortedNextStepItems(task);
            const ids = activeNextStepItems(task).map((item) => item.id);
            const index = ids.indexOf(itemId);
            const other = index + (action === "up" ? -1 : 1);
            if (index < 0 || other < 0 || other >= ids.length) return;
            [ids[index], ids[other]] = [ids[other], ids[index]];
            let activeIndex = 0;
            const order = allItems.map((item) =>
                isNextStepTerminal(item) ? item.id : ids[activeIndex++]);
            return mutateNextStepPlan("reorder", { order });
        }
        beginNextStepPlanAction(action, itemId);
        return;
    }
    const retryButton = event.target.closest("button[data-orchestrator-retry]");
    if (retryButton && !retryButton.disabled && !orchestratorBusy && orchestratorRun?.run) {
        return retryOrchestratorItem(retryButton.dataset.orchestratorRetry);
    }
    const abandonButton = event.target.closest("button[data-orchestrator-abandon]");
    if (abandonButton && !abandonButton.disabled && !orchestratorBusy
        && orchestratorRun?.run) {
        return abandonOrchestratorItem(abandonButton.dataset.orchestratorAbandon);
    }
}

async function approveOrchestratorItem(itemId, approval) {
    const run = orchestratorRun?.run;
    if (!run || !itemId || !approval?.reason || orchestratorBusy) return;
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = "正在批准事项并恢复调度…";
    renderNextStepPlan();
    renderOrchestratorPanel();
    try {
        const data = await fetchJson(
            promptApiUrl(`/api/orchestrator/items/${encodeURIComponent(itemId)}/approve`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    run_id: run.run_id,
                    reason: approval.reason,
                    risk_acknowledged: approval.risk_acknowledged,
                }),
            }),
        );
        if (binding !== orchestratorBinding) return;
        if (data.plan) {
            acceptNextStepPlan(data.plan);
            nextStepPlanAction = null;
            renderNextStepPlan();
        }
        orchestratorMessage = "事项已批准，原自动调度流程将继续执行。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "批准事项失败。";
        await loadOrchestratorRun({ quiet: true });
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderNextStepPlan();
            renderOrchestratorPanel();
        }
    }
}

async function retryOrchestratorItem(itemId) {
    const run = orchestratorRun?.run;
    if (!run || !itemId || orchestratorBusy) return;
    orchestratorBusy = true;
    orchestratorRetryItemId = itemId;
    orchestratorMessage = "正在重新派发事项…";
    renderNextStepPlan();
    try {
        await fetchJson(
            promptApiUrl(`/api/orchestrator/items/${encodeURIComponent(itemId)}/retry`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({
                    run_id: run.run_id,
                    reason: "用户在目标与待办中手动重试",
                }),
            }),
        );
        orchestratorMessage = "已重新派发，正在刷新状态。";
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        await loadOrchestratorRun({ quiet: true });
        orchestratorMessage = error.message || "重新派发失败。";
    } finally {
        orchestratorBusy = false;
        orchestratorRetryItemId = "";
        renderNextStepPlan();
    }
}

async function abandonOrchestratorItem(itemId) {
    const run = orchestratorRun?.run;
    if (!run || !itemId || orchestratorBusy) return;
    const reason = window.prompt("请输入放弃这次未知派发的原因。", "")?.trim() || "";
    if (!reason) return;
    const binding = orchestratorBinding;
    orchestratorBusy = true;
    orchestratorMessage = "正在放弃无法确认的派发…";
    renderNextStepPlan();
    renderOrchestratorPanel();
    try {
        await fetchJson(
            promptApiUrl(`/api/orchestrator/items/${encodeURIComponent(itemId)}/abandon`),
            promptRequestOptions({
                method: "POST",
                body: JSON.stringify({ run_id: run.run_id, reason }),
            }),
        );
        orchestratorMessage = "已放弃未知派发，可人工决定是否重新派发。";
        await loadNextStepPlan();
        await loadOrchestratorRun({ quiet: true });
    } catch (error) {
        if (binding !== orchestratorBinding) return;
        orchestratorMessage = error.message || "放弃派发失败。";
    } finally {
        if (binding === orchestratorBinding) {
            orchestratorBusy = false;
            renderNextStepPlan();
            renderOrchestratorPanel();
        }
    }
}

function nextStepIsAvailable() {
    return Boolean(state.source && state.sessionId)
        && capabilitiesFor(state.source).turn_continuation.analysis;
}

function nextStepSendMode() {
    if (!nextStepIsAvailable() || !bridgeIsWritable(state.source)) return "";
    const capabilities = capabilitiesFor(state.source);
    if (!capabilities.send) return "";
    return ["queue", "steer"].find((mode) => capabilities.send_modes.includes(mode)) || "";
}

function canSendNextStep(analysis, mode) {
    return Boolean(mode && analysis.source === state.source && analysis.sessionId === state.sessionId
        && analysis.hasDraft && analysis.data?.status === "ready" && !analysis.submitted
        && !analysis.pending && !nextStepPlanBusy && !state.sending && !state.busy
        && (!nextStepPlan?.tasks.length || (analysis.planVersion === nextStepPlan.version
            && analysis.taskId === nextStepPlan.active_task_id
            && nextStepItemReady(activeNextStepTask(), activeNextStepTask()?.items.find(
                (item) => item.id === analysis.itemId)))) && resultEl.value.trim());
}

function renderNextStepControls() {
    const analysis = nextStepAnalysis;
    const available = nextStepIsAvailable();
    const decision = analysis?.data?.status === "needs_user_decision";
    const hasDraft = analysis?.hasDraft === true;
    const hasText = Boolean(resultEl.value.trim());
    const activeOrchestrator = orchestratorRun?.run;
    const orchestratorOwnsSession = Boolean(
        activeOrchestrator
        && !["completed", "cancelled"].includes(activeOrchestrator.status),
    );
    nextStep.analyze.hidden = !available;
    nextStep.directionRow.hidden = !available;
    nextStep.useDirection.disabled = nextStepPlanLocked();
    const needsCheck = analysis?.needsResultCheck || (nextStepPlan?.deliveries || [])
        .some((entry) => entry.delivery_status === "started");
    nextStep.checkResult.hidden = !available || !needsCheck;
    nextStep.checkResult.disabled = nextStepPlanLocked();
    const selectedItem = activeNextStepTask()?.items.find((item) => item.id === analysis?.itemId);
    nextStep.selected.hidden = !selectedItem;
    nextStep.selected.textContent = selectedItem ? `草稿已选项：${selectedItem.title}` : "";
    nextStep.analyze.disabled = !available || state.busy || state.sending
        || Boolean(analysis?.pending || analysis?.polling || nextStepPlanBusy)
        || orchestratorOwnsSession;
    nextStep.panel.hidden = !analysis && !needsCheck;
    nextStep.status.textContent = analysis?.message
        || (needsCheck ? "原会话已开始新一轮，需要核对结果后验收。" : "");
    if (orchestratorOwnsSession) {
        nextStep.status.textContent = "自动调度运行期间不能重新分析下一步；请先取消或终结运行。";
    }
    if (hasDraft && analysis.data?.status === "ready" && !analysis.submitted
        && !analysis.pending && !nextStepSendMode()) {
        nextStep.status.textContent = "草稿已生成。当前会话只支持复制结果。";
    }
    nextStep.resultShell.hidden = Boolean(analysis && !hasDraft && !decision && !state.busy);
    statusBadge.hidden = Boolean(analysis) && !state.busy;
    sendModeRow.hidden = Boolean(analysis);
    nextStep.autoCopyRow.hidden = Boolean(analysis);
    resultEl.readOnly = Boolean(analysis && (analysis.pending || analysis.submitted
        || (hasDraft && analysis.data?.status !== "ready")));
    if (analysis) emptyState.classList.add("hidden");
    const label = decision ? "你的回答" : analysis ? "下一步草稿" : "润色结果";
    resultEl.setAttribute("aria-label", label);
    resultEl.placeholder = decision ? "在这里填写回答" : analysis ? "" : "润色结果会出现在这里";
    nextStep.answer.hidden = !decision;
    nextStep.answer.disabled = !available || !decision || !analysis.data.analysis_id || !hasText
        || analysis.pending || nextStepPlanBusy || state.busy || state.sending;
    renderNextStepPlan();
    if (analysis) {
        copyButton.disabled = !hasDraft || !hasText || analysis.pending || state.busy;
        restoreButton.disabled = !draftEl.value;
        repolishButton.disabled = !draftEl.value.trim() || state.busy;
    }
}

function resetNextStep() {
    if (!nextStepAnalysis) return;
    clearTimeout(nextStepAnalysis.pollTimer);
    clearTimeout(nextStepAnalysis.progressTimer);
    nextStepAnalysis = null;
    renderNextStepBasis();
}

function renderNextStepBasis(data = {}) {
    const basis = data.basis || {};
    const fields = [
        ["用户请求", basis.user_request],
        ["最终结果", basis.final_result],
        ["证据", basis.evidence],
        ["判断理由", basis.reason],
        ["本轮规划", data.planning_mode
            ? (NEXT_STEP_PLANNING_LABELS[data.planning_mode] || data.planning_mode) : ""],
        ["规划依据", data.mode_reason],
        ["需要的动作", data.required_action],
        ["历史与上下文说明", data.context_warnings],
    ];
    nextStep.basis.innerHTML = fields.map(([label, value]) => {
        if (!value || (Array.isArray(value) && !value.length)) return "";
        const text = Array.isArray(value) ? value.join("\n") : value;
        return `<div><dt>${label}</dt><dd>${escapeHtml(text)}</dd></div>`;
    }).join("");
    nextStep.details.hidden = !nextStep.basis.innerHTML;
    nextStep.details.open = false;
    const questions = Array.isArray(data.questions) ? data.questions : [];
    nextStep.questions.innerHTML = questions.map((question) => `<li>${escapeHtml(question)}</li>`).join("");
    nextStep.questions.hidden = data.status !== "needs_user_decision" || !questions.length;
}

function nextStepErrorCode(error) {
    return error.code || error.data?.error_code || error.error_code;
}

function isStaleNextStep(data) {
    return data.status === "stale" || data.data?.status === "stale"
        || ["next_step_stale", "project_changed"].includes(nextStepErrorCode(data));
}

function markNextStepStale(analysis) {
    analysis.data = { ...analysis.data, status: "stale" };
    analysis.message = NEXT_STEP_LABELS.stale;
    nextStep.questions.hidden = true;
    if (!analysis.hasDraft) setResult("", { fromNextStep: true });
}

const NEXT_STEP_TRANSIENT_RETRY_MS = 1500;
const NEXT_STEP_TRANSIENT_MAX_RETRIES = 40;
const NEXT_STEP_TRANSIENT_MAX_DELAY_MS = 10_000;

function startNextStepProgress(analysis) {
    analysis.startedAt = Date.now();
    const base = "正在分析当前会话… 若目标会话仍在执行，完成后会自动继续。";
    analysis.message = base;
    const tick = () => {
        if (nextStepAnalysis !== analysis || !analysis.pending) return;
        const elapsed = Math.max(0, Math.floor((Date.now() - analysis.startedAt) / 1000));
        analysis.message = elapsed < 2
            ? base
            : `正在分析当前会话… 已等待 ${elapsed} 秒。若目标会话仍在执行，完成后会自动继续。`;
        renderNextStepControls();
        analysis.progressTimer = setTimeout(tick, 1000);
    };
    analysis.progressTimer = setTimeout(tick, 1000);
}

function scheduleNextStepAnalysisRetry(analysis) {
    const status = analysis.data?.status;
    if (status !== "in_progress") return;
    const remaining = Number.isInteger(analysis.transientRetries)
        ? analysis.transientRetries
        : NEXT_STEP_TRANSIENT_MAX_RETRIES;
    const delay = Number.isFinite(analysis.transientRetryDelay)
        ? Math.max(NEXT_STEP_TRANSIENT_RETRY_MS, analysis.transientRetryDelay)
        : NEXT_STEP_TRANSIENT_RETRY_MS;
    if (remaining <= 0) {
        analysis.polling = false;
        analysis.message = `${NEXT_STEP_LABELS[status]} 自动重试已停止，请稍后手动重试。`;
        return;
    }
    clearTimeout(analysis.pollTimer);
    analysis.polling = true;
    analysis.message = `${NEXT_STEP_LABELS[status]} ${delay / 1000}
        秒后自动重试（剩余 ${remaining} 次）。`;
    analysis.pollTimer = setTimeout(async () => {
        if (nextStepAnalysis !== analysis) return;
        analysis.polling = false;
        analysis.pollTimer = null;
        await analyzeNextStep({
            itemId: analysis.itemId,
            transientRetries: remaining - 1,
            transientRetryDelay: Math.min(
                NEXT_STEP_TRANSIENT_MAX_DELAY_MS,
                Math.round(delay * 1.5),
            ),
        });
    }, delay);
}

async function analyzeNextStep({
    withAnswer = false, itemId = "", transientRetries = NEXT_STEP_TRANSIENT_MAX_RETRIES,
    transientRetryDelay = NEXT_STEP_TRANSIENT_RETRY_MS,
} = {}) {
    const previous = nextStepAnalysis;
    if (!nextStepIsAvailable() || previous?.pending || previous?.polling
        || nextStepPlanBusy || state.busy || state.sending) return;
    const task = activeNextStepTask();
    if (withAnswer && !itemId) itemId = previous?.itemId || "";
    if (itemId && !nextStepItemReady(task, task?.items.find((item) => item.id === itemId))) return;
    const answer = resultEl.value;
    if (withAnswer && (previous?.data?.status !== "needs_user_decision"
        || !previous.data.analysis_id || !answer.trim())) return;
    const { source, sessionId, polishModelPreference } = state;
    const modelSelection = effectivePolishModelSelection();
    nextStepPlanGeneration += 1;
    const analysis = {
        source,
        sessionId,
        itemId,
        taskId: itemId ? task.id : "",
        planVersion: nextStepPlan?.version,
        data: withAnswer ? previous.data : null,
        hasDraft: previous?.hasDraft === true,
        pending: true,
        transientRetries,
        transientRetryDelay,
        message: "正在分析当前会话… 若目标会话仍在执行，完成后会自动继续。",
    };
    nextStepAnalysis = analysis;
    startNextStepProgress(analysis);
    renderSkillRecommendations();
    setSendFeedback();
    state.effectiveModel = "";
    state.effectiveModelSource = "";
    renderEffectiveModel();
    nextStep.questions.hidden = !withAnswer;
    updateSendControls();
    try {
        const data = await fetchJson(
            promptApiUrl("/api/next-step"),
            promptRequestOptions({
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    source, session_id: sessionId, mode: state.mode,
                    output_style: state.outputStyle,
                    output_structure: state.outputStructure,
                    ...polishModelRequestFields(modelSelection),
                    ...projectPayload(),
                    ...(withAnswer ? { analysis_id: previous.data.analysis_id, answer } : {}),
                    ...(nextStep.useDirection.checked ? { direction: draftEl.value } : {}),
                    ...(itemId ? { selected_item_id: itemId, task_id: task.id,
                        plan_version: nextStepPlan.version } : {}),
                }),
            }),
        );
        if (nextStepAnalysis !== analysis) return;
        const responseSource = data.source ?? (data.ok ? "" : source);
        const responseSession = data.session_id ?? (data.ok ? "" : sessionId);
        if (responseSource !== source || responseSession !== sessionId) {
            throw new Error("分析结果与当前会话不一致。");
        }
        if (isStaleNextStep(data)) {
            markNextStepStale(analysis);
            return;
        }
        if (!data.ok || !Object.hasOwn(NEXT_STEP_LABELS, data.status)) {
            throw new Error(data.error || "无法读取当前会话的分析结果");
        }
        if (data.polish_provider && data.polish_model) confirmPolishModelAfterSuccess(data);
        if (Object.hasOwn(data, "plan")) {
            acceptNextStepPlan(data.plan, { analysis });
            renderNextStepPlan();
        }
        if (nextStepPlan) {
            analysis.itemId = itemId || data.selected_item_id || data.item_id
                || activeNextStepTask()?.recommended_item_id || "";
            analysis.taskId = data.task_id || nextStepPlan.active_task_id;
            analysis.planVersion = nextStepPlan.version;
        }
        analysis.data = data;
        analysis.hasDraft = data.status === "ready" && Boolean(data.analysis_id && data.anchor_turn_id)
            && typeof data.request_text === "string" && Boolean(data.request_text.trim());
        analysis.message = data.status === "ready" && !analysis.hasDraft
            ? "分析结果缺少可用的草稿或轮次信息，请重新分析。"
            : NEXT_STEP_LABELS[data.status];
        scheduleNextStepAnalysisRetry(analysis);
        const text = analysis.hasDraft ? data.request_text : "";
        setResult(text, { fromNextStep: true, skillMatching: data.skill_matching });
        showGeneratedProject(data, text);
        renderNextStepBasis(data);
    } catch (error) {
        if (nextStepAnalysis !== analysis) return;
        if (error.status === 409) {
            markNextStepStale(analysis);
            analysis.pending = false;
            await loadNextStepPlan();
            if (nextStepAnalysis !== analysis) return;
            analysis.message = "清单或会话已变化，请核对刷新后的清单并重新分析。";
        } else if (isStaleNextStep(error)) {
            markNextStepStale(analysis);
        } else {
            const canRevert = error.code === "polish_model_failed"
                && state.polishModelPreference === polishModelPreference
                && polishModelPreference.status === "pending";
            const message = error.message || "下一步分析失败";
            analysis.message = canRevert && revertPolishModelAfterFailure()
                ? `润色模型验证失败，已恢复上一模型。${message}`
                : message;
        }
    } finally {
        if (nextStepAnalysis === analysis) {
            clearTimeout(analysis.progressTimer);
            analysis.progressTimer = null;
            analysis.pending = false;
            updateSendControls();
            if (analysis.focusRecommendation) focusNextStepRecommendation();
        }
    }
}

const NEXT_STEP_POLL_INTERVAL_MS = 2000;
const NEXT_STEP_MAX_POLLS = 30;
const NEXT_STEP_DELIVERY_LABELS = {
    queued: "已排队，等待原会话开始新一轮。",
    started: "原会话已开始新一轮，需要核对结果后验收。",
    unknown: "送达状态未知，请到原会话确认。",
};

function scheduleNextStepDeliveryPoll(analysis, deliveryId, remaining) {
    analysis.polling = true;
    analysis.pollTimer = setTimeout(async () => {
        if (nextStepAnalysis !== analysis) return;
        let status = "unknown";
        try {
            const query = new URLSearchParams({ source: analysis.source, delivery_id: deliveryId });
            const data = await fetchJson(promptApiUrl(`/api/next-step/delivery?${query}`),
                promptRequestOptions());
            if (nextStepAnalysis !== analysis) return;
            if (Object.hasOwn(data, "plan")) acceptNextStepPlan(data.plan);
            if (data.ok && Object.hasOwn(NEXT_STEP_DELIVERY_LABELS, data.delivery_status)) {
                status = data.delivery_status;
            }
        } catch {
            // A failed lookup is not a reason to submit again.
        }
        if (nextStepAnalysis !== analysis) return;
        analysis.message = NEXT_STEP_DELIVERY_LABELS[status];
        analysis.needsResultCheck = status === "started";
        if (status === "started" || remaining === 1) {
            analysis.polling = false;
            if (status !== "started") analysis.message += " 已停止查询。";
        } else {
            scheduleNextStepDeliveryPoll(analysis, deliveryId, remaining - 1);
        }
        renderNextStepControls();
    }, NEXT_STEP_POLL_INTERVAL_MS);
}

async function sendNextStep() {
    const analysis = nextStepAnalysis;
    const mode = nextStepSendMode();
    if (!analysis || !canSendNextStep(analysis, mode)) return;
    const message = resultEl.value;
    nextStepPlanGeneration += 1;
    analysis.pending = true;
    // A lost receipt may still mean the server accepted the request.
    analysis.submitted = true;
    analysis.message = "正在发送到原会话…";
    updateSendControls();
    try {
        const data = await fetchJson(promptApiUrl("/api/send"), promptRequestOptions({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                source: analysis.source, session_id: analysis.sessionId, mode, message,
                analysis_id: analysis.data.analysis_id,
                ...(state.projectFingerprint ? { ...projectPayload(),
                    project_fingerprint: state.projectFingerprint } : {}),
            }),
        }));
        if (nextStepAnalysis !== analysis) return;
        if (isStaleNextStep(data)) {
            markNextStepStale(analysis);
            return;
        }
        if (nextStepErrorCode(data) === "next_step_already_sent") {
            analysis.message = "此分析已提交，请到原会话确认。";
            return;
        }
        if (!data.ok || !Object.hasOwn(NEXT_STEP_DELIVERY_LABELS, data.delivery_status)) {
            throw new Error(data.error || "未收到送达回执");
        }
        if (Object.hasOwn(data, "plan")) acceptNextStepPlan(data.plan);
        analysis.needsResultCheck = data.delivery_status === "started";
        analysis.message = NEXT_STEP_DELIVERY_LABELS[data.delivery_status];
        if (data.delivery_status !== "started" && data.delivery_id) {
            scheduleNextStepDeliveryPoll(analysis, data.delivery_id, NEXT_STEP_MAX_POLLS);
        }
    } catch (error) {
        if (nextStepAnalysis !== analysis) return;
        if (isStaleNextStep(error)) {
            markNextStepStale(analysis);
        } else if (nextStepErrorCode(error) === "next_step_already_sent") {
            analysis.message = "此分析已提交，请到原会话确认。";
        } else if (error.status === 409) {
            markNextStepStale(analysis);
            analysis.pending = false;
            await loadNextStepPlan();
            if (nextStepAnalysis !== analysis) return;
            analysis.message = "清单版本冲突，草稿已过期，请核对清单并重新分析。";
        } else {
            analysis.message = `无法确认提交结果，请到原会话查看。${error.message || ""}`;
        }
    } finally {
        if (nextStepAnalysis === analysis) {
            analysis.pending = false;
            updateSendControls();
        }
    }
}

async function sendToCurrentSession() {
    if (nextStepAnalysis) return sendNextStep();
    if (state.busy || state.sending) return;
    if (!state.result || !state.sessionId || !state.source) {
        setSendFeedback(state.sessionId ? "先生成润色结果" : "请先绑定会话", "error");
        return;
    }
    if (!bridgeIsWritable(state.source)) {
        setSendFeedback("当前桥接配置为只读，不能发送", "error");
        return;
    }
    const capabilities = capabilitiesFor(state.source);
    if (!capabilities.send) {
        setSendFeedback("当前桥接未声明发送能力", "error");
        return;
    }
    if (!capabilities.send_modes.includes(state.sendMode)) {
        setSendFeedback("当前桥接不支持所选发送方式", "error");
        return;
    }
    state.sending = true;
    state.effectiveModel = "";
    state.effectiveModelSource = "";
    renderEffectiveModel();
    setSendFeedback("正在发送到当前会话…", "pending");
    renderSendModes();
    renderNewSessionControls();
    const previousStatus = statusBadge.textContent;
    const requestSource = state.source;
    const requestSessionId = state.sessionId;
    const requestMode = state.sendMode;
    const generation = bindingGeneration;
    statusBadge.className = "status-badge loading";
    statusBadge.textContent = "发送中";
    try {
        const data = await fetchJson(promptApiUrl("/api/send"), promptRequestOptions({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                session_id: requestSessionId,
                message: state.result,
                source: requestSource,
                mode: requestMode,
                ...(state.projectFingerprint ? { ...projectPayload(),
                    project_fingerprint: state.projectFingerprint } : {}),
            }),
        }));
        if (generation !== bindingGeneration) return;
        if (state.source !== requestSource || state.sessionId !== requestSessionId) return;
        if (data.ok === false || data.accepted === false || data.delivery === "rejected") {
            throw new Error(data.error || data.stop_reason || "目标桥接未接受消息");
        }
        state.effectiveModel = String(data.effective_model || "unknown").trim();
        state.effectiveModelSource = state.source;
        renderEffectiveModel();
        if (data.model_id && data.model_source) {
            applySessionModel(data);
            renderTargetModel();
        }
        statusBadge.className = "status-badge ready";
        statusBadge.textContent = "已发送";
        const sentMode = data.mode || requestMode;
        const modeLabel = sentMode === "steer"
            ? "已插入当前轮"
            : sentMode === "queue"
              ? "已排队"
              : `已通过${sendModeLabel(sentMode)}发送`;
        // A desktop prompt fill is not a submission: say so instead of "已发送".
        const awaitingSubmit = String(data.stop_reason || "") === "awaiting_manual_submit";
        if (awaitingSubmit) {
            statusBadge.className = "status-badge ready";
            statusBadge.textContent = "已填入待发送";
            setSendFeedback("已填入桌面 App 的输入框，请在 App 内确认后按回车发送", "warning");
        } else if (data.delivery === "queued" || data.queue_id) {
            const receipt = data.queue_id ? ` · 回执 ${data.queue_id}` : "";
            const resumeWarning = Boolean(data.resume_warning);
            statusBadge.textContent = resumeWarning ? "已排队，待唤醒" : "已排队";
            setSendFeedback(
                (resumeWarning
                    ? "消息已排队，但未能唤醒目标会话；请在宿主中打开该会话，勿重复发送"
                    : "已加入目标会话队列，尚未确认开始执行") + receipt,
                resumeWarning ? "warning" : "success",
            );
        } else {
            statusBadge.className = "status-badge ready";
            statusBadge.textContent = "已发送";
            setSendFeedback(
                `已发送到当前会话 · ${modeLabel}`,
                "success",
            );
        }
    } catch (error) {
        if (generation !== bindingGeneration) return;
        if (state.source !== requestSource || state.sessionId !== requestSessionId) return;
        statusBadge.textContent = previousStatus;
        setSendFeedback(error.message || "发送失败", "error");
    } finally {
        state.sending = false;
        renderSendModes();
        renderNewSessionControls();
    }
}


async function copyResult({ silent = false } = {}) {
    const generation = bindingGeneration;
    const analysis = nextStepAnalysis;
    const text = resultEl.value;
    if (!text || (analysis && (!analysis.hasDraft || analysis.pending || state.busy || !text.trim()))) {
        return false;
    }
    let copied = false;
    try {
        await navigator.clipboard.writeText(text);
        copied = true;
    } catch {
        if (generation !== bindingGeneration || analysis !== nextStepAnalysis
            || resultEl.value !== text) return false;
        resultEl.focus();
        resultEl.select();
        try {
            copied = Boolean(document.execCommand?.("copy"));
        } catch {
            // Leave the text selected for manual copying.
        }
    }
    if (!silent && generation === bindingGeneration && analysis === nextStepAnalysis) {
        showToast(copied ? "结果已复制，可粘贴到目标会话" : "请手动复制选中的结果");
    }
    return copied;
}

function restoreOriginal() {
    if (!draftEl.value) return;
    setResult(draftEl.value);
    showGeneratedProject({}, draftEl.value);
    showToast("已恢复为原始草稿");
}

for (const selector of ["#project-root", "#project-target-files", "#project-references", "#project-rules"]) {
    $(selector)?.addEventListener("input", () => {
        if (selector === "#project-root") $("#project-references").value = "";
        resetProjectResult();
        resetContextOverview({ primeCache: true });
        showProjectSuggestion();
        scheduleContextOverviewRefresh();
        scheduleProjectSkillReload();
    });
}
$("#project-use-suggestion")?.addEventListener("click", () => {
    $("#project-root").value = "";
    $("#project-root").dispatchEvent(new Event("input"));
});

polishButton.addEventListener("click", polish);
nextStep.planRefresh.addEventListener("click", () => loadNextStepPlan());
nextStep.planContent.addEventListener("click", handleNextStepPlanClick);
nextStep.planContent.addEventListener("change", (event) => {
    if (!event.target.matches("select[data-plan-task]")) return;
    const taskId = event.target.value;
    if (!nextStepPlan?.tasks.some((task) => task.id === taskId)) return;
    return mutateNextStepPlan("activate", { task_id: taskId });
});
nextStep.planForm.addEventListener("submit", submitNextStepPlanAction);
nextStep.planDismiss.addEventListener("click", () => {
    nextStepPlanAction = null;
    renderNextStepPlan();
});
nextStep.checkResult.addEventListener("click", () => analyzeNextStep());
nextStep.analyze.addEventListener("click", () => analyzeNextStep());
nextStep.answer.addEventListener("click", () => analyzeNextStep({ withAnswer: true }));
repolishButton.addEventListener("click", polish);
sendButton.addEventListener("click", sendToCurrentSession);
copyButton.addEventListener("click", () => copyResult());
restoreButton.addEventListener("click", restoreOriginal);
$("#refresh-context").addEventListener("click", async () => {
    await loadContext(state.sessionId || null, state.source);
    await loadContextOverview({ refreshSkills: true });
});
contextPreviewDetails?.addEventListener("toggle", () => {
    const summary = contextPreviewDetails.querySelector("summary");
    const chevron = summary?.querySelector(".session-project-chevron");
    const expanded = contextPreviewDetails.open;
    chevron?.classList.toggle("expanded", expanded);
    summary?.setAttribute("aria-expanded", expanded ? "true" : "false");
    summary?.setAttribute("title", expanded ? "收起自动载入的上下文" : "查看自动载入的上下文");
    if (expanded && state.sessionId && state.source && !state.contextOverview) {
        void loadContextOverview();
    }
});
const contextTabs = contextTabEntries().filter((entry) => entry.tab && entry.panel);
contextTabs.forEach((entry, index) => {
    entry.tab.addEventListener("click", () => activateContextTab(entry.name));
    entry.tab.addEventListener("keydown", (event) => {
        let nextIndex = null;
        if (event.key === "ArrowRight") nextIndex = (index + 1) % contextTabs.length;
        if (event.key === "ArrowLeft") {
            nextIndex = (index - 1 + contextTabs.length) % contextTabs.length;
        }
        if (event.key === "Home") nextIndex = 0;
        if (event.key === "End") nextIndex = contextTabs.length - 1;
        if (nextIndex === null) return;
        event.preventDefault?.();
        activateContextTab(contextTabs[nextIndex].name, { focus: true });
    });
});
function closeContextOverviewPanel() {
    if (!contextPreviewDetails) return;
    contextPreviewDetails.open = false;
    contextOverviewSummaryEl?.focus();
}
$("#close-context-overview")?.addEventListener("click", () => {
    closeContextOverviewPanel();
});
$("#open-context-project-config")?.addEventListener("click", () => {
    const project = currentContextProject();
    if (!project) {
        showToast("当前会话没有可用的项目目录");
        return;
    }
    contextPreviewDetails.open = false;
    openSessionModal();
    openProjectConfig(project, { selectRoot: false });
});
$("#open-context-prompt-config")?.addEventListener("click", () => {
    contextPreviewDetails.open = false;
    void openPromptSettingsModal();
});
$("#project-skill-source")?.addEventListener("change", () => {
    void loadProjectSkillOverview();
});
$("#refresh-project-skills")?.addEventListener("click", () => {
    void loadProjectSkillOverview({ refreshSkills: true });
});
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && contextPreviewDetails?.open) {
        closeContextOverviewPanel();
    }
});
document.addEventListener("click", (event) => {
    if (!contextPreviewDetails?.open) return;
    if (contextPreviewDetails.contains?.(event.target)) return;
    if (event.target?.closest?.("#context-overview-details")) return;
    contextPreviewDetails.open = false;
});
$("#follow-latest-session").addEventListener("click", switchToLatestSession);
newSessionButton?.addEventListener("click", createNewSession);
newSessionModelSelect?.addEventListener("change", () => {
    newSessionModelSelect.title = newSessionModelSelect.value || "新会话模型";
});
$("#open-session-modal").addEventListener("click", openSessionModal);
$("#close-session-modal").addEventListener("click", closeSessionModal);
sessionModal.addEventListener("click", (event) => {
    if (event.target === sessionModal) closeSessionModal();
});
sessionFilter.addEventListener("input", renderSessionList);
$("#open-polish-model").addEventListener("click", openPolishModelModal);
$("#close-polish-model").addEventListener("click", closePolishModelModal);
$("#polish-model-cancel").addEventListener("click", closePolishModelModal);
$("#polish-model-apply").addEventListener("click", applyPolishModelSelection);
$("#polish-model-follow").addEventListener("click", () => {
    setPolishModelModalMode("follow");
    setPolishModelStatus("", "跟随 Codex 当前 Provider 和模型，不额外发起调用。");
});
$("#polish-model-manual").addEventListener("click", () => {
    setPolishModelModalMode("explicit");
    const provider = polishProviderSelect.value || state.codexModelProvider;
    if (provider && (!state.polishProviderModels.length || state.polishModelCatalog?.provider !== provider)) {
        loadPolishProviderModels(provider);
    }
});
polishProviderSelect.addEventListener("change", () => {
    state.polishModelDraft.provider = polishProviderSelect.value;
    state.polishModelDraft.modelId = "";
    polishModelIdInput.value = "";
    loadPolishProviderModels(polishProviderSelect.value);
});
polishModelSearch.addEventListener("input", renderPolishProviderModels);
polishModelIdInput.addEventListener("input", () => {
    if (state.polishModelDraft) state.polishModelDraft.modelId = polishModelIdInput.value.trim();
});
polishModelModal.addEventListener("click", (event) => {
    if (event.target === polishModelModal) closePolishModelModal();
});
$("#open-onboarding").addEventListener("click", () => openOnboardingModal());
$("#close-onboarding").addEventListener("click", () => closeOnboardingModal("dismissed"));
$("#onboarding-later").addEventListener("click", () => closeOnboardingModal("dismissed"));
$("#retry-connector").addEventListener("click", loadOnboarding);
$("#refresh-discovery").addEventListener("click", loadOnboarding);
$("#copy-installer-command").addEventListener("click", () => {
    copyText(installerCommandEl.textContent, "安装命令已复制");
});
$("#copy-export-request").addEventListener("click", () => {
    copyText(AGENT_EXPORT_REQUEST, "任务导出提示已复制");
});
$("#use-fallback-context").addEventListener("click", useFallbackContext);
$("#manual-path-save").addEventListener("click", saveManualAgentPath);
manualSourceEl.addEventListener("change", () => {
    const agent = state.discovery?.agents?.find((item) => item.source === manualSourceEl.value);
    manualHomeEl.value = String(agent?.configured_path || "");
});
$("#open-session-from-onboarding").addEventListener("click", async () => {
    closeOnboardingModal("complete");
    await loadSessions();
    openSessionModal();
});
onboardingModal.addEventListener("click", (event) => {
    if (event.target === onboardingModal) closeOnboardingModal("dismissed");
});
$("#open-settings-modal").addEventListener("click", () => openSettingsModal());
$("#close-settings-modal").addEventListener("click", closeSettingsModal);
$("#settings-cancel").addEventListener("click", closeSettingsModal);
$("#settings-save").addEventListener("click", saveSettings);
settingsModal.addEventListener("click", (event) => {
    if (event.target === settingsModal) closeSettingsModal();
});
$("#open-prompt-settings").addEventListener("click", (event) => {
    event.preventDefault?.();
    event.stopPropagation?.();
    return openPromptSettingsModal();
});
$("#close-prompt-settings").addEventListener("click", closePromptSettingsModal);
$("#prompt-settings-cancel").addEventListener("click", closePromptSettingsModal);
$("#prompt-settings-save").addEventListener("click", savePromptSettings);
promptSettingsModal.addEventListener("click", (event) => {
    if (event.target === promptSettingsModal) closePromptSettingsModal();
});
$("#prompt-config-retry").addEventListener("click", retryPromptConfig);
$("#prompt-config-switch-user").addEventListener("click", switchPromptUser);
$("#prompt-config-export").addEventListener("click", exportPromptSettings);
$("#prompt-config-import").addEventListener("change", importPromptSettingsFromFile);
$("#prompt-config-kind").addEventListener("change", renderPromptConfigSelectors);
$("#prompt-config-item").addEventListener("change", renderPromptTemplate);
promptTemplateEl.addEventListener("input", updatePromptConfigFromForm);
promptPreferencesEl.addEventListener("input", updatePromptConfigFromForm);
$("#prompt-default-mode").addEventListener("change", updatePromptConfigFromForm);
$("#prompt-default-style").addEventListener("change", updatePromptConfigFromForm);
$("#prompt-default-structure").addEventListener("input", updatePromptConfigFromForm);
$("#prompt-reset-current").addEventListener("click", resetCurrentPromptTemplate);
$("#prompt-reset-preferences").addEventListener("click", resetPromptPreferences);
$("#refresh-sessions").addEventListener("click", async () => {
    await loadSessions();
    showToast("会话列表已刷新");
});
window.addEventListener("focus", () => {
    loadSessions();
    loadBridgeStatus();
    refreshBoundContext();
});
document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
        loadSessions();
        loadBridgeStatus();
        refreshBoundContext();
    }
});
function runDraftHistoryCommand(command) {
    draftEl.focus();
    document.execCommand(command);
    invalidatePolishRequest();
    resetDraftAnalysis();
    updateDraftCount();
    updateDraftHistoryControls();
}

draftUndoButton.addEventListener("click", () => runDraftHistoryCommand("undo"));
draftRedoButton.addEventListener("click", () => runDraftHistoryCommand("redo"));
$("#sample-button").addEventListener("click", () => {
    draftEl.focus();
    draftEl.select();
    // Keep programmatic edits in the same native undo history as typing and paste.
    document.execCommand("insertText", false,
        "我觉得现在这个插件方向不太对，帮我把它改成独立侧边面板，既能结合当前对话上下文，又不要把润色流程塞进主会话。",
    );
    invalidatePolishRequest();
    resetDraftAnalysis();
    updateDraftHistoryControls();
});
$("#output-style").addEventListener("change", (event) => {
    state.outputStyle = event.target.value;
    state.outputStyleSelectedManually = true;
    if (contextOverviewRulesEl) {
        contextOverviewRulesEl.innerHTML = renderOverviewRules(state.contextOverview);
    }
});
$("#output-structure").addEventListener("input", (event) => {
    state.outputStructure = event.target.value;
    state.outputStructureSelectedManually = true;
    if (contextOverviewRulesEl) {
        contextOverviewRulesEl.innerHTML = renderOverviewRules(state.contextOverview);
    }
});
draftEl.addEventListener("input", () => {
    invalidatePolishRequest();
    if (state.draftAnalysisDraft) resetDraftAnalysis();
    updateDraftCount();
    updateDraftHistoryControls();
    if (nextStepAnalysis) renderNextStepControls();
    resetContextOverview({ primeCache: true });
    scheduleContextOverviewRefresh();
});
draftEl.addEventListener("focus", updateDraftHistoryControls);
draftEl.addEventListener("keyup", updateDraftHistoryControls);
resultEl.addEventListener("input", syncResultEdits);
draftEl.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault();
        polish();
    }
});
document.querySelectorAll(".mode").forEach((button) => {
    button.addEventListener("click", () => {
        document.querySelectorAll(".mode").forEach((item) => {
            item.classList.toggle("active", item === button);
        });
        state.mode = button.dataset.mode;
        state.modeSelectedManually = true;
        if (contextOverviewRulesEl) {
            contextOverviewRulesEl.innerHTML = renderOverviewRules(state.contextOverview);
        }
    });
});
$("#close-session-project-config")?.addEventListener("click", closeProjectConfig);
$("#close-session-new-project")?.addEventListener("click", closeNewSessionProject);
const urlParams = new URLSearchParams(window.location.search);

async function initialize() {
    initializePromptUser();
    fallbackContextEl.value = state.fallbackContext;
    const bootstrap = await loadBootstrap();
    if (bootstrap?.capabilities?.includes("project_space")) {
        const apiOrigin = new URL(apiRequestUrl("/api/project-space"), window.location.href).origin;
        state.projectEnabled = isLoopbackHostname(window.location.hostname)
            && apiOrigin === new URL(window.location.href).origin;
        showProjectSuggestion();
    }
    updateSourceUi();
    await Promise.allSettled([
        loadPromptConfig(),
        loadBridgeStatus(),
        loadSessions(),
        loadContext(cleanSessionId(urlParams.get("session_id")), urlParams.get("source")),
    ]);
    if (!nextStepPlanAttempted) await loadNextStepPlan();
    await loadNewSessionModels();
    maybeOpenOnboarding();
}

initialize();
