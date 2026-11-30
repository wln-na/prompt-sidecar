(() => {
    const storageKey = "prompt-sidecar-theme-v1";
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    const normalize = (value) => ["light", "dark"].includes(value) ? value : "system";
    let preference = "system";
    try {
        preference = normalize(window.localStorage.getItem(storageKey));
    } catch {
        // Theme switching remains available when browser storage is restricted.
    }

    function renderTheme() {
        document.documentElement.dataset.theme = preference === "system"
            ? (systemTheme.matches ? "dark" : "light")
            : preference;
        document.querySelectorAll("[data-theme-choice]").forEach((button) => {
            button.setAttribute("aria-pressed", String(button.dataset.themeChoice === preference));
        });
    }

    // Resolve the theme before the stylesheet loads to avoid a light first frame.
    renderTheme();
    systemTheme.addEventListener("change", renderTheme);
    window.addEventListener("storage", (event) => {
        if (event.key !== storageKey && event.key !== null) return;
        preference = normalize(event.newValue);
        renderTheme();
    });
    document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll("[data-theme-choice]").forEach((button) => {
            button.addEventListener("click", () => {
                preference = normalize(button.dataset.themeChoice);
                try {
                    window.localStorage.setItem(storageKey, preference);
                } catch {
                    // Keep this page's choice even when persistence is unavailable.
                }
                renderTheme();
            });
        });
        renderTheme();
    }, { once: true });
})();
