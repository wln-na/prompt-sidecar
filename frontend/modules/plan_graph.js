(function initPlanGraph(root, factory) {
    const api = factory();
    if (typeof module === "object" && module.exports) module.exports = api;
    else root.PromptSidecarPlanGraph = api;
})(typeof globalThis === "object" ? globalThis : this, function createPlanGraphModule() {
    "use strict";

    const STAGE_LABELS = {
        analysis: "分析", design: "设计",
        pre_implementation_verification: "实施前验证",
        implementation: "实施", verification: "实施后验证",
        unassigned: "未归类",
    };
    const STATUS_LABELS = {
        pending: "待处理", ready: "可执行", blocked: "卡点", terminal: "已结束",
        suggested: "建议", future: "未来", in_progress: "进行中",
        awaiting_acceptance: "待验收", completed: "已完成", skipped: "已跳过",
        failed: "失败", rejected: "已拒绝", planning: "规划中",
        awaiting_approval: "待批准", approved: "已批准",
    };

    function escapeXml(value) {
        return String(value ?? "").replace(/[<>&"']/g, (character) => ({
            "<": "&lt;", ">": "&gt;", "&": "&amp;", "\"": "&quot;", "'": "&apos;",
        }[character]));
    }

    function truncate(value, limit = 18) {
        const text = String(value ?? "").replace(/\s+/g, " ").trim();
        return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
    }

    function nodeById(graph) {
        return new Map((graph?.nodes || []).map((node) => [node.id, node]));
    }

    function laneNodes(graph, lane) {
        const indexed = nodeById(graph);
        return (lane.item_ids || []).map((id) => indexed.get(id)).filter(Boolean);
    }

    function layoutPlanGraph(graph) {
        const lanes = Array.isArray(graph?.lanes) ? graph.lanes : [];
        const laneWidth = 196;
        const left = 76;
        const top = 34;
        const maxItems = Math.max(1, ...lanes.map((lane) => lane.item_ids?.length || 0));
        const height = Math.max(320, 150 + maxItems * 68);
        const width = Math.max(680, left + lanes.length * laneWidth + 72);
        const positions = new Map();
        lanes.forEach((lane, index) => {
            const laneX = left + index * laneWidth;
            positions.set(`stage:${lane.id}`, {
                x: laneX + 24, y: top + 18, width: 148, height: 32,
            });
            laneNodes(graph, lane).forEach((node, itemIndex) => {
                positions.set(node.id, {
                    x: laneX + 20, y: top + 80 + itemIndex * 68,
                    width: 156, height: 48,
                });
            });
            positions.set(`gate:${lane.id}`, {
                x: laneX + 69, y: height - 58, width: 58, height: 34,
            });
        });
        positions.set("start", { x: 12, y: top + 18, width: 42, height: 32 });
        positions.set("end", { x: width - 54, y: height - 54, width: 42, height: 32 });
        return { width, height, lanes, positions, laneWidth, left, top };
    }

    function center(position) {
        return {
            x: position.x + position.width / 2,
            y: position.y + position.height / 2,
        };
    }

    function edgePath(source, target) {
        const from = center(source);
        const to = center(target);
        const bend = Math.max(24, Math.abs(to.x - from.x) / 2);
        if (Math.abs(to.y - from.y) < 4) {
            return `M ${from.x} ${from.y} C ${from.x + bend} ${from.y}, `
                + `${to.x - bend} ${to.y}, ${to.x} ${to.y}`;
        }
        return `M ${from.x} ${from.y} C ${from.x + bend} ${from.y}, `
            + `${to.x - bend} ${to.y}, ${to.x} ${to.y}`;
    }

    function stateClass(value) {
        return String(value || "pending").replace(/[^a-z0-9_-]/gi, "-");
    }

    function renderNode(node, position) {
        if (!position) return "";
        // The lane heading already names the stage. Keep the stage position for edges,
        // but do not draw a second stage card underneath its own heading.
        if (node.type === "stage") return "";
        const className = `plan-graph-node type-${stateClass(node.type)} state-${stateClass(node.state)}`;
        if (node.type === "start" || node.type === "end") {
            return `<g class="${className}" data-node-id="${escapeXml(node.id)}">`
                + `<circle cx="${position.x + position.width / 2}" `
                + `cy="${position.y + position.height / 2}" r="18"></circle>`
                + `<text x="${position.x + position.width / 2}" `
                + `y="${position.y + position.height / 2 + 3}" text-anchor="middle">`
                + `${escapeXml(node.label || (node.type === "start" ? "开始" : "结束"))}</text></g>`;
        }
        if (node.type === "gate") {
            const x = position.x + position.width / 2;
            const y = position.y + position.height / 2;
            const half = 25;
            return `<g class="${className}" data-node-id="${escapeXml(node.id)}">`
                + `<polygon points="${x},${y - half} ${x + half},${y} `
                + `${x},${y + half} ${x - half},${y}"></polygon>`
                + `<text x="${x}" y="${y + 3}" text-anchor="middle">`
                + `${escapeXml(node.state === "pending" ? "闸门" : STATUS_LABELS[node.state] || "闸门")}`
                + `</text></g>`;
        }
        const stage = STAGE_LABELS[node.stage] || node.stage || "";
        const revision = node.added_plan_revision ? `R${node.added_plan_revision}` : "";
        const status = STATUS_LABELS[node.state] || node.state || "";
        const concurrency = node.parallel ? "可并行" : "";
        const title = node.type === "stage"
            ? `${stage}阶段`
            : truncate(node.label, node.type === "stage" ? 12 : 18);
        const detail = node.blocker
            ? `卡点：${node.blocker}`
            : `${stage} · ${status}${revision ? ` · ${revision}` : ""}`;
        return `<g class="${className}" data-node-id="${escapeXml(node.id)}">`
            + `<title>${escapeXml(detail)}</title>`
            + `<rect x="${position.x}" y="${position.y}" width="${position.width}" `
            + `height="${position.height}" rx="${node.type === "stage" ? 7 : 10}"></rect>`
            + `<text class="plan-graph-title" x="${position.x + 9}" `
            + `y="${position.y + 19}">${escapeXml(title)}</text>`
            + `<text class="plan-graph-meta" x="${position.x + 9}" `
            + `y="${position.y + 35}">${escapeXml(
                node.type === "stage"
                    ? stage
                    : `${stage} · ${status}${revision ? ` · ${revision}` : ""}`
                        + `${concurrency ? ` · ${concurrency}` : ""}`,
            )}</text></g>`;
    }

    function renderPlanGraph(graph, { title = "目标计划图" } = {}) {
        if (!graph || !Array.isArray(graph.nodes) || !graph.nodes.length) {
            return '<p class="plan-graph-empty">暂无计划流程数据</p>';
        }
        const layout = layoutPlanGraph(graph);
        const indexed = nodeById(graph);
        const edges = (graph.edges || []).map((edge) => {
            const source = layout.positions.get(edge.from);
            const target = layout.positions.get(edge.to);
            if (!source || !target) return "";
            return `<path class="plan-graph-edge state-${stateClass(edge.state)} `
                + `type-${stateClass(edge.type)}" data-edge-id="${escapeXml(edge.id)}" `
                + `marker-end="url(#plan-graph-arrow)" d="${edgePath(source, target)}"></path>`;
        }).join("");
        const lanes = layout.lanes.map((lane, index) => {
            const laneX = layout.left + index * layout.laneWidth;
            return `<g class="plan-graph-lane state-${stateClass(lane.state)}">`
                + `<rect x="${laneX}" y="${layout.top}" width="${layout.laneWidth - 8}" `
                + `height="${layout.height - layout.top - 16}" rx="14"></rect>`
                + `<text class="plan-graph-lane-title" x="${laneX + 12}" `
                + `y="${layout.top + 16}">${escapeXml(STAGE_LABELS[lane.id] || lane.id)}${lane.state === "skipped" ? " · 已跳过" : ""}</text>`
                + `</g>`;
        }).join("");
        const nodes = (graph.nodes || []).map((node) => (
            renderNode(node, layout.positions.get(node.id))
        )).join("");
        const ready = (graph.meta?.ready_item_ids || []).length;
        const revisions = (graph.meta?.revisions || []).length;
        return `<svg class="plan-graph-svg" viewBox="0 0 ${layout.width} ${layout.height}" `
            + `role="img" aria-label="${escapeXml(title)}" width="${layout.width}" `
            + `height="${layout.height}">`
            + `<style>`
            + `.plan-graph-lane>rect{fill:#f7f8fb;stroke:#d7dcea;stroke-dasharray:3 4}`
            + `.plan-graph-lane.state-in_progress>rect{fill:#edf1ff;stroke:#9bacdf}`
            + `.plan-graph-lane-title{fill:#667085;font:700 10px sans-serif}`
            + `.plan-graph-edge{fill:none;stroke:#9aa4b8;stroke-width:1.4;opacity:.7}`
            + `.plan-graph-node rect,.plan-graph-node circle{fill:#fff;stroke:#aeb7c8}`
            + `.plan-graph-node.type-gate polygon{fill:#fff;stroke:#9aa4b8}`
            + `.plan-graph-node text{fill:#263044;font-family:sans-serif}`
            + `.plan-graph-title{font-size:10px;font-weight:700}`
            + `.plan-graph-meta{fill:#667085;font-size:9px}`
            + `.plan-graph-node.state-ready rect{stroke:#3157d5;stroke-width:2}`
            + `.plan-graph-node.state-blocked rect,.plan-graph-node.state-blocked polygon`
            + `{stroke:#b37519;stroke-width:2}.plan-graph-node.state-terminal{opacity:.58}`
            + `.plan-graph-node.state-suggested{opacity:.72}`
            + `.plan-graph-node.state-future{opacity:.5}`
            + `.plan-graph-svg marker path{fill:#9aa4b8}</style>`
            + `<defs><marker id="plan-graph-arrow" viewBox="0 0 8 8" refX="7" refY="4" `
            + `markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L8,4 L0,8 z"></path>`
            + `</marker></defs><title>${escapeXml(title)}</title>`
            + `<desc>固定阶段泳道、事项依赖、阶段闸门和卡点。`
            + `当前可执行 ${ready} 项，计划修订 ${revisions} 次。</desc>`
            + `${lanes}${edges}${nodes}</svg>`;
    }

    return {
        STAGE_LABELS,
        STATUS_LABELS,
        escapeXml,
        layoutPlanGraph,
        renderPlanGraph,
    };
});
