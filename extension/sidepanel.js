const frame = document.getElementById("sidecar-frame");
const loading = document.getElementById("loading");
const loadError = document.getElementById("load-error");
const retry = document.getElementById("retry");
const panelUrl = new URL(frame.src);
const LOAD_TIMEOUT_MS = 15000;
let loadTimer = window.setTimeout(showError, LOAD_TIMEOUT_MS);

frame.addEventListener("load", () => {
    window.clearTimeout(loadTimer);
    loading.classList.add("hidden");
    loadError.classList.add("hidden");
});

retry.addEventListener("click", () => {
    loadError.classList.add("hidden");
    loading.classList.remove("hidden");
    window.clearTimeout(loadTimer);
    loadTimer = window.setTimeout(showError, LOAD_TIMEOUT_MS);
    const retryUrl = new URL(panelUrl);
    retryUrl.searchParams.set("retry", String(Date.now()));
    frame.src = retryUrl.href;
});

function showError() {
    loading.classList.add("hidden");
    loadError.classList.remove("hidden");
}
