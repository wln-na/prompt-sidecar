const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
const app = fs.readFileSync(path.join(root, "frontend", "app.js"), "utf8");
const css = fs.readFileSync(path.join(root, "frontend", "styles.css"), "utf8");

test("orchestrator status is a collapsible plan-column section with explicit controls", () => {
    assert.match(html, /id="orchestrator-panel"[^>]*class="next-step-panel orchestrator-panel"[^>]*hidden/);
    assert.match(html, /id="orchestrator-status"/);
    assert.match(html, /id="orchestrator-auto-accept-l1"[^>]*type="checkbox"/);
    assert.match(html, /L1 自动验收/);
    assert.match(html, /id="orchestrator-start"/);
    assert.match(html, /id="orchestrator-pause"/);
    assert.match(html, /id="orchestrator-resume"/);
    assert.match(html, /id="orchestrator-recover"/);
    assert.match(html, /id="skill-recommendations"/);
    assert.ok(html.indexOf('id="next-step-plan"') < html.indexOf('id="orchestrator-panel"'));
    assert.ok(html.indexOf('id="orchestrator-panel"') < html.indexOf('id="skill-recommendations"'));
});

test("frontend uses persisted run identity and the documented orchestrator routes", () => {
    assert.match(app, /prompt-sidecar-orchestrator-run/);
    assert.match(app, /\/api\/orchestrator\/plans/);
    assert.match(app, /\/api\/orchestrator\/runs\/\$\{encodeURIComponent\(run\.run_id\)\}\/policy/);
    assert.match(app, /\/api\/orchestrator\/runs\/\$\{encodeURIComponent\(run\.run_id\)\}\/recover/);
    assert.match(app, /\/api\/orchestrator\/runs\/\$\{encodeURIComponent\(run\.run_id\)\}/);
    assert.match(app, /\/api\/orchestrator\/runs\/\$\{encodeURIComponent\(runId\)\}/);
    assert.match(app, /auto_accept_l1:\s*autoAcceptL1/);
    assert.doesNotMatch(app, /auto_accept_l1:\s*false/);
    assert.match(app, /scheduleOrchestratorRefresh/);
});

test("orchestrator summary shows attempts, worktrees, acceptance and approval boundaries", () => {
    assert.match(app, /运行中派发/);
    assert.match(app, /验收方式/);
    assert.match(app, /L1 人工/);
    assert.match(app, /L1 自动/);
    assert.match(app, /恢复异常运行/);
    assert.match(app, /结果待核对/);
    assert.match(app, /重新提交并核对/);
    assert.match(app, /验收未通过/);
    assert.match(app, /验收失败：Worker 已返回结果/);
    assert.match(app, /重新执行验证/);
    assert.match(app, /capturePlanDetailsState/);
    assert.match(app, /restorePlanDetailsState/);
    assert.match(app, /data-plan-details/);
    assert.match(app, /当前选择/);
    assert.match(app, /手动标记完成/);
    assert.match(app, /确认验收/);
    assert.doesNotMatch(app, /用户已选择/);
    assert.doesNotMatch(app, /验收完成/);
    assert.match(app, /Worktree/);
    assert.match(app, /approval_required/);
    assert.match(app, /L2\/L3/);
});

test("orchestrator panel stays inside the scrollable right column without fixed width", () => {
    assert.match(css, /\.orchestrator-panel\s*\{[\s\S]*?border-radius:\s*12px/);
    assert.match(css, /\.orchestrator-summary\s*\{[\s\S]*?display:\s*grid/);
    assert.match(css, /\.orchestrator-item\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0, 1fr\) auto/);
    assert.match(css, /\.plan-body\s*\{[\s\S]*?overflow:\s*auto/);
    assert.doesNotMatch(css, /\.orchestrator-panel\s*\{[^}]*width:\s*\d+px/);
});
