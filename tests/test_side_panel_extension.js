const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..", "extension");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "manifest.json"), "utf8"));
const background = fs.readFileSync(path.join(root, "background.js"), "utf8");
const sidepanel = fs.readFileSync(path.join(root, "sidepanel.html"), "utf8");
const sidepanelScript = fs.readFileSync(path.join(root, "sidepanel.js"), "utf8");

test("side panel extension is a Manifest V3 Chromium package", () => {
    assert.equal(manifest.manifest_version, 3);
    assert.equal(manifest.version, "0.1.1");
    assert.equal(manifest.side_panel.default_path, "sidepanel.html");
    assert.ok(manifest.permissions.includes("sidePanel"));
    assert.equal(manifest.background.service_worker, "background.js");
    assert.match(manifest.content_security_policy.extension_pages, /frame-src https:\/\/app\.promptsidecar\.com/);
});

test("extension action opens the hosted sidecar panel", () => {
    assert.match(background, /setPanelBehavior/);
    assert.match(background, /openPanelOnActionClick:\s*true/);
    assert.match(sidepanel, /id="sidecar-frame"/);
    assert.match(sidepanel, /https:\/\/app\.promptsidecar\.com\/\?panel=sidepanel/);
    assert.match(sidepanel, /clipboard-read/);
    assert.match(sidepanelScript, /frame\.src/);
});

test("extension has an explicit packaging command", () => {
    const script = fs.readFileSync(path.join(__dirname, "..", "scripts", "package_extension.sh"), "utf8");
    assert.match(script, /manifest_version/);
    assert.match(script, /prompt-sidecar-side-panel\.zip/);
    assert.match(script, /zip -q/);
});

test("retry preserves the configured panel URL and replaces its timer", () => {
    const elements = new Map();
    const timers = new Map();
    let nextTimer = 0;
    for (const id of ["sidecar-frame", "loading", "load-error", "retry"]) {
        elements.set(id, {
            src: "https://panel.example/custom/?panel=sidepanel&api=local#anchor",
            listeners: {},
            classList: { add() {}, remove() {} },
            addEventListener(event, callback) { this.listeners[event] = callback; },
        });
    }
    vm.runInNewContext(sidepanelScript, {
        document: { getElementById: (id) => elements.get(id) },
        URL,
        window: {
            setTimeout(callback) { timers.set(++nextTimer, callback); return nextTimer; },
            clearTimeout(id) { timers.delete(id); },
        },
    });
    for (let attempt = 0; attempt < 2; attempt += 1) {
        elements.get("retry").listeners.click();
        const url = new URL(elements.get("sidecar-frame").src);
        assert.equal(url.origin, "https://panel.example");
        assert.equal(url.pathname, "/custom/");
        assert.equal(url.searchParams.get("panel"), "sidepanel");
        assert.equal(url.searchParams.get("api"), "local");
        assert.equal(url.searchParams.getAll("retry").length, 1);
        assert.equal(url.hash, "#anchor");
        assert.equal(timers.size, 1);
    }
    elements.get("sidecar-frame").listeners.load();
    assert.equal(timers.size, 0);
});
