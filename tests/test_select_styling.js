const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.join(__dirname, "..");
const css = fs.readFileSync(path.join(root, "frontend", "styles.css"), "utf8");
const app = fs.readFileSync(path.join(root, "frontend", "app.js"), "utf8");

test("all native selects share styled closed and option states", () => {
    assert.match(css, /select:not\(\[multiple\]\)\s*\{[\s\S]*?appearance:\s*none/);
    assert.match(css, /select:not\(\[multiple\]\):hover:not\(:disabled\)/);
    assert.match(css, /select:not\(\[multiple\]\):focus-visible/);
    assert.match(css, /select:not\(\[multiple\]\)\[data-menu-open="true"\]/);
    assert.match(css, /select:not\(\[multiple\]\):disabled/);
    assert.match(css, /select:not\(\[multiple\]\) option:hover/);
    assert.match(css, /select:not\(\[multiple\]\) option:checked/);
    assert.match(css, /select:not\(\[multiple\]\) option:disabled/);
});

test("Chromium customizable select picker preserves narrow-sidebar layout", () => {
    assert.match(css, /@supports \(appearance: base-select\)/);
    assert.match(css, /select::picker\(select\)/);
    assert.match(css, /max-width:\s*calc\(100vw - 32px\)/);
    assert.match(css, /select:open::picker-icon/);
    assert.match(app, /SELECT_OPEN_KEYS/);
    assert.match(app, /data-menu-open="true"/);
});

test("draft editing actions share the page button component", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    for (const id of ["draft-undo", "draft-redo", "sample-button"]) {
        const button = html.match(new RegExp(`<button\\b[^>]*id="${id}"[^>]*>`));
        assert.ok(button, `${id} remains available`);
        assert.match(button[0], /class="[^"]*\bsmall-button\b/);
    }
});

test("new-session model and Claude channels retain the page control styling", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    assert.match(html, /id="new-session-model" class="model-select"/);
    assert.match(css, /\.new-session-controls \.model-select\s*\{[^}]*width:\s*0/);
    assert.match(css, /\.session-channels\s*\{[^}]*display:\s*flex/);
    assert.match(css, /\.session-channel\s*\{[^}]*border-radius:\s*7px/);
    assert.match(css, /\.session-channel\.active\s*\{[^}]*background:\s*var\(--accent-soft\)/);
});

test("session project cards keep controls inside the picker", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    assert.doesNotMatch(html, /id="project-space"/);
    assert.match(html, /id="session-project-config" class="session-project-config hidden"/);
    assert.match(app, /data-project-action="toggle"/);
    assert.match(app, /data-project-action="config"/);
    assert.match(app, /session-project-chevron/);
    assert.match(app, /session-project-settings/);
    assert.match(css, /\.session-project-action\s*\{/);
    assert.match(css, /\.session-project-head\s*\{[\s\S]*?grid-template-columns:\s*48px minmax\(0, 1fr\)/);
    assert.match(css, /\.session-project-actions\s*\{[\s\S]*?border-right:\s*1px solid var\(--line\)/);
    assert.match(css, /\.session-project-action \+ \.session-project-action\s*\{[\s\S]*?border-top:\s*1px solid var\(--line\)/);
    assert.match(css, /\.session-project-chevron\.expanded/);
    assert.match(css, /\.session-project-settings svg/);
    assert.match(css, /\.session-project-action:active:not\(:disabled\)/);
    assert.match(css, /\.session-project-action:hover:not\(:disabled\)/);
    assert.match(css, /\.session-project-config \.project-fields input,[\s\S]*?border-radius:\s*9px/);
    assert.match(css, /\.session-project-summary \.muted\s*\{[\s\S]*?min-width:\s*0/);
});

test("current session metadata keeps model and context controls in their status rows", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    assert.match(html, /class="session-title-row"[\s\S]*?id="binding-summary"[\s\S]*?id="target-model-label"/);
    assert.match(html, /class="context-preview-details"[\s\S]*?id="context-preview"/);
    assert.match(html, /class="context-preview-toggle"[^>]*aria-expanded="false"/);
    assert.match(html, /class="context-preview-icon-button"[\s\S]*?class="session-project-chevron"/);
    assert.match(html, /id="context-meta"[\s\S]*?id="refresh-context"/);
    assert.match(html, /id="refresh-context"[^>]*aria-label="刷新上下文"/);
    assert.match(html, /class="toggle-row context-toggle"[\s\S]*?id="use-context"/);
    assert.match(css, /\.session-title-row \.session-model::before[\s\S]*?content:\s*"·"/);
    assert.match(css, /\.session-context-status\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0, 1fr\) auto auto[\s\S]*?align-items:\s*start/);
    assert.match(css, /\.context-preview-details\s*\{[\s\S]*?grid-column:\s*1/);
    assert.match(css, /\.context-preview-icon-button[\s\S]*?\.session-project-chevron/);
    assert.match(css, /\.context-preview-details\[open\]\s+\.session-project-chevron/);
    assert.match(css, /\.context-refresh\s*\{[\s\S]*?align-self:\s*start/);
    assert.match(css, /\.context-toggle\s*\{[\s\S]*?align-self:\s*start/);
    assert.match(css, /\.context-preview-details:not\(\[open\]\) #context-preview\s*\{\s*display:\s*none/);
    assert.match(app, /chevron\?\.classList\.toggle\("expanded", expanded\)/);
    assert.match(app, /contextPreviewDetails\?\.addEventListener\("toggle"/);
});

test("polish model panels honor hidden state and start in follow mode", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    const hiddenRule = css.match(/\.polish-model-panel\.hidden\s*\{([^}]*)\}/);
    assert.ok(hiddenRule, "inactive polish model panels have a scoped hidden rule");
    assert.match(hiddenRule[1], /\bdisplay:\s*none\s*(?:;|$)/);

    for (const [id, hidden] of [
        ["polish-model-follow-panel", false],
        ["polish-model-explicit-panel", true],
    ]) {
        const panel = html.match(new RegExp(`<section\\b[^>]*id="${id}"[^>]*>`));
        assert.ok(panel, `${id} retains its native section`);
        const classes = panel[0].match(/\bclass="([^"]*)"/)[1].split(/\s+/);
        assert.ok(classes.includes("polish-model-panel"));
        assert.equal(classes.includes("hidden"), hidden, `${id} has correct initial visibility`);
    }
});
