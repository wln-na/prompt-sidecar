const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const root = path.join(__dirname, "..");
const script = fs.readFileSync(path.join(root, "frontend", "theme.js"), "utf8");

function harness({ stored = null, dark = false, blocked = false } = {}) {
    const storage = new Map(stored === null ? [] : [["prompt-sidecar-theme-v1", stored]]);
    const listeners = {};
    const buttons = ["system", "light", "dark"].map((choice) => ({
        dataset: { themeChoice: choice },
        attributes: {},
        setAttribute(key, value) { this.attributes[key] = value; },
        addEventListener(_type, listener) { this.click = listener; },
    }));
    const document = {
        documentElement: { dataset: {} },
        querySelectorAll: () => buttons,
        addEventListener(type, listener) { listeners[type] = listener; },
    };
    const media = {
        matches: dark,
        addEventListener(_type, listener) { listeners.systemChange = listener; },
    };
    const window = {
        matchMedia: () => media,
        addEventListener(type, listener) { listeners[type] = listener; },
        localStorage: {
            getItem(key) {
                if (blocked) throw new Error("Storage blocked");
                return storage.get(key) ?? null;
            },
            setItem(key, value) {
                if (blocked) throw new Error("Storage blocked");
                storage.set(key, value);
            },
        },
    };
    vm.runInNewContext(script, { window, document });
    const initialTheme = document.documentElement.dataset.theme;
    listeners.DOMContentLoaded();
    return {
        initialTheme, storage,
        theme: () => document.documentElement.dataset.theme,
        selected: () => buttons.filter((button) => button.attributes["aria-pressed"] === "true")
            .map((button) => button.dataset.themeChoice),
        click: (choice) => buttons.find((button) => button.dataset.themeChoice === choice).click(),
        systemChange(value) { media.matches = value; listeners.systemChange(); },
        storageChange(key, newValue) { listeners.storage({ key, newValue }); },
    };
}

test("theme initializes before paint and follows system changes by default", () => {
    const h = harness({ dark: true });
    assert.equal(h.initialTheme, "dark");
    assert.deepEqual(h.selected(), ["system"]);
    h.systemChange(false);
    assert.equal(h.theme(), "light");
});

test("explicit choices override the system and persist across page loads", () => {
    const h = harness({ dark: true });
    h.click("light");
    h.systemChange(true);
    assert.equal(h.theme(), "light");
    assert.deepEqual(h.selected(), ["light"]);
    const stored = h.storage.get("prompt-sidecar-theme-v1");
    assert.equal(harness({ stored, dark: true }).initialTheme, "light");
    h.click("dark");
    h.systemChange(false);
    assert.equal(h.theme(), "dark");
    assert.equal(h.storage.get("prompt-sidecar-theme-v1"), "dark");
});

test("returning to system mode restores automatic updates", () => {
    const h = harness();
    h.click("dark");
    h.click("system");
    assert.equal(h.theme(), "light");
    assert.deepEqual(h.selected(), ["system"]);
    h.systemChange(true);
    assert.equal(h.theme(), "dark");
});

test("unknown preferences and unavailable storage do not break theme switching", () => {
    assert.equal(harness({ stored: "invalid", dark: true }).theme(), "dark");
    const h = harness({ blocked: true });
    h.click("dark");
    assert.equal(h.theme(), "dark");
    h.systemChange(false);
    assert.equal(h.theme(), "dark");
});

test("theme choices synchronize across tabs and reset when storage is cleared", () => {
    const h = harness();
    h.storageChange("unrelated", "dark");
    assert.equal(h.theme(), "light");
    h.storageChange("prompt-sidecar-theme-v1", "dark");
    assert.equal(h.theme(), "dark");
    assert.deepEqual(h.selected(), ["dark"]);
    h.storageChange(null, null);
    assert.equal(h.theme(), "light");
    assert.deepEqual(h.selected(), ["system"]);
});

test("theme bootstrap loads before styles and exposes all three choices", () => {
    const html = fs.readFileSync(path.join(root, "frontend", "index.html"), "utf8");
    assert.ok(html.indexOf('src="./theme.js"') < html.indexOf('href="./styles.css"'));
    for (const choice of ["system", "light", "dark"]) {
        assert.ok(html.includes(`data-theme-choice="${choice}"`));
    }
});
