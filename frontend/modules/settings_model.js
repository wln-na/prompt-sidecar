(function initSettingsModel(root, factory) {
    const api = factory();
    if (typeof module === "object" && module.exports) module.exports = api;
    else root.PromptSidecarSettingsModel = api;
})(typeof globalThis === "object" ? globalThis : this, function createSettingsModelModule() {
    "use strict";

    const CHILD_PATHS = {
        dsh: ["sessions_dir", "workspace_storage", "token_file"],
        claude: ["projects_dir"],
        claude_desktop: ["sessions_root"],
        workbuddy: ["db_path", "projects_dir", "token_file"],
        gemini: ["sessions_dir"],
    };
    const COMMON_FIELDS = new Set([
        "adapter", "label", "transport", "surface", "endpoint", "auth_ref",
        "session_binding", "timeout_ms", "retry_count",
    ]);
    const ADAPTER_FIELDS = {
        codex: ["home"],
        dsh: ["home", "sessions_dir", "workspace_storage", "bridge_url", "token_file"],
        claude: ["home", "projects_dir", "bin", "session_registry"],
        claude_desktop: ["home", "sessions_root", "app_name", "timeout_ms"],
        gemini: ["home", "sessions_dir", "bin"],
        devin: ["organization_id"],
        copilot: ["repo", "api_version"],
    };

    function bridgeChildPathFields(source, bridge = {}) {
        return [...(CHILD_PATHS[String(bridge.adapter || source).trim()] || [])];
    }

    function visibleBridgeFieldKeys(source, bridge = {}) {
        const keys = new Set(COMMON_FIELDS);
        const adapter = String(bridge.adapter || source).trim();
        const surface = String(bridge.surface || "");
        for (const key of ADAPTER_FIELDS[adapter] || []) keys.add(key);
        if (adapter === "workbuddy" && surface === "local") {
            ["home", "db_path", "projects_dir", "bridge_url", "token_file"]
                .forEach((key) => keys.add(key));
        }
        if (adapter === "workbuddy" && surface === "cloud_task") {
            ["endpoint", "auth_ref"].forEach((key) => keys.add(key));
        }
        return keys;
    }

    function modelSelectionConfig(bridge = {}) {
        const value = bridge.model_selection && typeof bridge.model_selection === "object"
            ? bridge.model_selection
            : {};
        return {
            mode: value.mode === "explicit" ? "explicit" : "bridge_default",
            model_id: String(value.model_id || ""),
        };
    }

    function bridgePayload(bridges, fieldDefinitions) {
        const fields = Array.isArray(fieldDefinitions) ? fieldDefinitions : [];
        const payload = {};
        Object.entries(bridges || {}).forEach(([source, bridge]) => {
            const current = bridge && typeof bridge === "object" ? bridge : {};
            const childPaths = new Set(bridgeChildPathFields(source, current));
            const entry = {
                enabled: current.enabled !== false,
                read_only: current.read_only === true,
            };
            fields.forEach(({ key }) => {
                if (current[key] === undefined) return;
                if (current[key] !== "" || childPaths.has(key)) entry[key] = current[key];
            });
            if (current.model_selection && typeof current.model_selection === "object") {
                entry.model_selection = modelSelectionConfig(current);
            }
            if (current.auth_ref === "") entry.auth_ref = "";
            payload[source] = entry;
        });
        return payload;
    }

    class SettingsModel {
        constructor() {
            this.bridges = {};
            this.configReady = false;
            this.generation = 0;
            this.renderPending = false;
        }

        beginLoad(render = false) {
            this.generation += 1;
            this.renderPending ||= Boolean(render);
            this.configReady = false;
            return this.generation;
        }

        isCurrent(generation) {
            return generation === this.generation;
        }

        applyConfig(data) {
            if (!data || !data.bridges || typeof data.bridges !== "object") return false;
            this.bridges = data.bridges;
            this.configReady = true;
            return true;
        }

        finishLoad(generation) {
            if (!this.isCurrent(generation)) return null;
            const render = this.renderPending;
            this.renderPending = false;
            return render;
        }

        payload(fieldDefinitions) {
            return bridgePayload(this.bridges, fieldDefinitions);
        }
    }

    return {
        SettingsModel,
        bridgeChildPathFields,
        bridgePayload,
        modelSelectionConfig,
        visibleBridgeFieldKeys,
    };
});
