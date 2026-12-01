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

    function activeItems(task) {
        return (task?.items || []).filter((item) => !isTerminal(item));
    }

    function verificationCommands(task) {
        const commands = new Map();
        activeItems(task).forEach((item) => {
            const proposed = Array.isArray(item.verification_commands)
                ? item.verification_commands
                : [];
            proposed.forEach((command) => {
                const valid = Array.isArray(command) && command.length
                    && command.every((part) => (
                        typeof part === "string" && part && !part.includes("\0")
                    ));
                if (valid) commands.set(JSON.stringify(command), [...command]);
            });
        });
        return [...commands.values()];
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
        verificationCommands,
    };
});
