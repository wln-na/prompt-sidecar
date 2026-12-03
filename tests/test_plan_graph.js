const assert = require("node:assert/strict");
const { test } = require("node:test");

const graphApi = require("../frontend/modules/plan_graph.js");

function graphFixture() {
    return {
        version: 1,
        task_id: "task-one",
        plan_revision: 2,
        lanes: [
            { id: "analysis", state: "completed", item_ids: ["item:a"] },
            { id: "design", state: "in_progress", item_ids: ["item:b", "item:c"] },
            { id: "implementation", state: "future", item_ids: [] },
            { id: "verification", state: "future", item_ids: [] },
        ],
        nodes: [
            { id: "start", type: "start", label: "开始", state: "start" },
            { id: "stage:analysis", type: "stage", label: "analysis", stage: "analysis",
                state: "completed" },
            { id: "gate:analysis", type: "gate", label: "闸门", stage: "analysis",
                state: "approved" },
            { id: "item:a", type: "item", item_id: "a", label: "完成<分析>", stage: "analysis",
                scope: "in_scope", status: "completed", state: "terminal",
                added_plan_revision: 1, last_plan_revision: 1 },
            { id: "stage:design", type: "stage", label: "design", stage: "design",
                state: "in_progress" },
            { id: "gate:design", type: "gate", label: "闸门", stage: "design",
                state: "pending" },
            { id: "item:b", type: "item", item_id: "b", label: "设计方案", stage: "design",
                scope: "in_scope", status: "pending", state: "ready",
                added_plan_revision: 2, last_plan_revision: 2 },
            { id: "item:c", type: "item", item_id: "c", label: "补充建议", stage: "design",
                scope: "suggested", status: "pending", state: "suggested",
                added_plan_revision: 2, last_plan_revision: 2 },
            { id: "stage:implementation", type: "stage", label: "implementation",
                stage: "implementation", state: "future" },
            { id: "gate:implementation", type: "gate", label: "闸门", stage: "implementation",
                state: "pending" },
            { id: "stage:verification", type: "stage", label: "verification",
                stage: "verification", state: "future" },
            { id: "gate:verification", type: "gate", label: "闸门", stage: "verification",
                state: "pending" },
            { id: "end", type: "end", label: "结束", state: "end" },
        ],
        edges: [
            { id: "edge:start:stage:analysis", type: "stage_flow", from: "start",
                to: "stage:analysis", state: "completed" },
            { id: "edge:item:a:item:b:depends_on", type: "depends_on", from: "item:a",
                to: "item:b", state: "completed" },
        ],
        meta: { ready_item_ids: ["b"], revisions: [{}, {}] },
    };
}

test("plan graph renders an escaped native SVG with lanes and endpoints", () => {
    const svg = graphApi.renderPlanGraph(graphFixture());
    assert.match(svg, /^<svg class="plan-graph-svg"/);
    assert.match(svg, /data-node-id="start"/);
    assert.match(svg, /data-node-id="end"/);
    assert.match(svg, /plan-graph-lane/);
    assert.match(svg, /完成&lt;分析&gt;/);
    assert.doesNotMatch(svg, /完成<分析>/);
    assert.match(svg, /data-edge-id="edge:item:a:item:b:depends_on"/);
    assert.match(svg, /R2/);
});

test("plan graph layout keeps same-stage items in one lane", () => {
    const layout = graphApi.layoutPlanGraph(graphFixture());
    const design = layout.lanes.find((lane) => lane.id === "design");
    assert.deepEqual(design.item_ids, ["item:b", "item:c"]);
    assert.ok(layout.positions.get("item:b").y < layout.positions.get("item:c").y);
});

test("lane headings are not repeated by duplicate stage cards", () => {
    const svg = graphApi.renderPlanGraph(graphFixture());
    assert.equal((svg.match(/>设计<\/text>/g) || []).length, 1);
    assert.doesNotMatch(svg, /data-node-id="stage:design"/);
    assert.match(svg, /data-node-id="gate:design"/);
});

test("empty and malformed graphs fall back without throwing", () => {
    assert.match(graphApi.renderPlanGraph(null), /暂无计划流程数据/);
    assert.match(graphApi.renderPlanGraph({ nodes: [] }), /暂无计划流程数据/);
});
