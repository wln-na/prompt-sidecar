const PANEL_BEHAVIOR = { openPanelOnActionClick: true };

async function enableSidePanelOnActionClick() {
    if (!chrome.sidePanel || !chrome.sidePanel.setPanelBehavior) return;
    try {
        await chrome.sidePanel.setPanelBehavior(PANEL_BEHAVIOR);
    } catch (error) {
        console.warn("Prompt Sidecar could not enable the side-panel action behavior.", error);
    }
}

chrome.runtime.onInstalled.addListener(enableSidePanelOnActionClick);
chrome.runtime.onStartup.addListener(enableSidePanelOnActionClick);
enableSidePanelOnActionClick();
