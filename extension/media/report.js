// Webview script: posts action IDs only (FR-VSC-008). No eval, no inline handlers.
(function () {
  const vscode = acquireVsCodeApi();
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("button[data-action]") : null;
    if (!target) return;
    vscode.postMessage({
      action: target.getAttribute("data-action"),
      runId: target.getAttribute("data-run") || undefined,
      planRef: target.getAttribute("data-plan") || undefined,
      id: target.getAttribute("data-id") || undefined,
    });
  });
})();
