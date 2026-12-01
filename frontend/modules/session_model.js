(function initSessionModel(root, factory) {
    const api = factory();
    if (typeof module === "object" && module.exports) module.exports = api;
    else root.PromptSidecarSessionModel = api;
})(typeof globalThis === "object" ? globalThis : this, function createSessionModelModule() {
    "use strict";

    const SOURCE_PLATFORMS = { claude_desktop: "claude" };
    const PLATFORM_LABELS = { claude: "Claude" };
    const CHANNEL_LABELS = { claude: "CLI", claude_desktop: "桌面 App" };
    const PLATFORM_ORDER = ["codex", "claude", "gemini", "cursor", "openhands", "openclaw"];

    function normalizedSource(source) {
        return String(source || "").trim().toLowerCase();
    }

    function sourceKey(source) {
        const key = (normalizedSource(source) || "generic")
            .replace(/[^a-z0-9_-]+/g, "-")
            .replace(/^-+|-+$/g, "");
        return key || "generic";
    }

    function sessionPlatform(source) {
        const key = String(source || "").trim();
        return SOURCE_PLATFORMS[key] || key;
    }

    function platformLabel(platform, fallback) {
        return PLATFORM_LABELS[platform] || (typeof fallback === "function"
            ? fallback(platform)
            : String(platform || ""));
    }

    function channelLabel(source) {
        return CHANNEL_LABELS[source] || "";
    }

    function projectName(cwd) {
        const parts = String(cwd || "").split(/[\\/]/).filter(Boolean);
        return parts.at(-1) || "未识别项目";
    }

    function sessionProjectPath(session) {
        const cwd = String(session?.cwd || "").trim().replaceAll("\\", "/");
        const path = cwd.replace(/\/+$/, "") || (cwd.startsWith("/") ? "/" : "");
        return ["/", "/var/empty", "/private/var/empty"].includes(path) ? "" : path;
    }

    function sortByRecency(sessions) {
        return [...sessions].sort(
            (left, right) => Number(right?.recency_at || 0) - Number(left?.recency_at || 0),
        );
    }

    class SessionModel {
        constructor(initialSessions = []) {
            this.sessions = [];
            this.sourceFilter = "all";
            this.channelFilters = new Map();
            this.projectExpansion = new Map();
            this.replace(initialSessions);
        }

        replace(sessions) {
            this.sessions = sortByRecency(Array.isArray(sessions) ? sessions : []);
            return this.sessions;
        }

        setSourceFilter(platform) {
            this.sourceFilter = String(platform || "all") || "all";
            const channels = this.channels(this.sourceFilter);
            const selected = this.activeChannel(this.sourceFilter);
            if (selected && channels.size && !channels.has(selected)) {
                this.channelFilters.delete(this.sourceFilter);
            }
        }

        activeChannel(platform = this.sourceFilter) {
            return this.channelFilters.get(platform) || null;
        }

        setChannelFilter(platform, channel) {
            if (channel) this.channelFilters.set(platform, String(channel));
            else this.channelFilters.delete(platform);
        }

        resetFilters() {
            this.channelFilters.clear();
            this.projectExpansion.clear();
            this.sourceFilter = "all";
        }

        matches(session, platform = this.sourceFilter, channel = this.activeChannel(platform)) {
            if (platform !== "all" && sessionPlatform(session?.source) !== platform) return false;
            if (channel && (session?.source || "") !== channel) return false;
            return true;
        }

        filtered() {
            return this.sessions.filter((session) => this.matches(session));
        }

        channels(platform) {
            const channels = new Map();
            this.sessions.forEach((session) => {
                const source = session?.source || "";
                if (!source || sessionPlatform(source) !== platform) return;
                channels.set(source, (channels.get(source) || 0) + 1);
            });
            return channels.size > 1 ? channels : new Map();
        }

        platformSources() {
            const platforms = new Map();
            this.sessions.forEach((session) => {
                const platform = sessionPlatform(session?.source);
                if (!platform) return;
                platforms.set(platform, (platforms.get(platform) || 0) + 1);
            });
            return [...platforms.entries()].sort((left, right) => {
                const leftIndex = PLATFORM_ORDER.indexOf(left[0]);
                const rightIndex = PLATFORM_ORDER.indexOf(right[0]);
                if (leftIndex !== -1 || rightIndex !== -1) {
                    return (leftIndex === -1 ? 99 : leftIndex)
                        - (rightIndex === -1 ? 99 : rightIndex);
                }
                return String(left[0]).localeCompare(String(right[0]));
            });
        }

        projectGroups(sessions = this.sessions) {
            const projects = new Map();
            sessions.forEach((session) => {
                const path = sessionProjectPath(session);
                if (!projects.has(path)) {
                    projects.set(path, { path, name: projectName(path), sessions: [] });
                }
                projects.get(path).sessions.push(session);
            });
            return [...projects.values()];
        }

        recent(sessions, limit = 3) {
            return sessions.slice(0, Math.max(1, Number(limit) || 3));
        }

        latestForSource(source) {
            return this.sessions.find((session) => (
                session?.source === source && Boolean(session?.session_id)
            )) || null;
        }

        find(source, sessionId) {
            return this.sessions.find((session) => (
                session?.source === source && session?.session_id === sessionId
            )) || null;
        }

        isProjectExpanded(path) {
            return this.projectExpansion.get(path) !== false;
        }

        setProjectExpanded(path, expanded) {
            this.projectExpansion.set(path, Boolean(expanded));
        }
    }

    return {
        CHANNEL_LABELS,
        PLATFORM_LABELS,
        SOURCE_PLATFORMS,
        SessionModel,
        channelLabel,
        platformLabel,
        projectName,
        sessionPlatform,
        sessionProjectPath,
        sourceKey,
        sortByRecency,
    };
});
