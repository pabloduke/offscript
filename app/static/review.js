(() => {
  const panel = document.querySelector("[data-queue]");
  const jobs = panel.querySelector("#jobs");
  const submit = panel.querySelector("[data-submit]");
  const cancelAll = panel.querySelector("[data-cancel-all]");
  const notice = panel.querySelector("[data-notice]");
  const offline = panel.querySelector("[data-offline]");
  const base = "/api/v1/cuts/" + panel.dataset.cut + "/revision-requests";
  const storageKey = "submission:" + base;
  let busy = false;

  // Plain HTTP on a LAN provides getRandomValues but may omit randomUUID.
  function submissionKey() {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return Array.from(bytes, n => n.toString(16).padStart(2, "0")).join("");
  }

  function controls() {
    if (!busy) submit.textContent = sessionStorage.getItem(storageKey) ? "Retry submission" : "Submit notes";
    cancelAll.disabled = busy || !jobs.querySelector('[data-status="queued"], [data-status="running"]');
    panel.querySelectorAll("[data-submit], [data-action]").forEach(button => {
      button.disabled = busy;
    });
  }

  // Leave focus and text selection intact while a poll returns unchanged HTML.
  let previous;
  jobs.addEventListener("htmx:beforeSwap", event => {
    if (event.detail.isError) return;
    const html = event.detail.serverResponse;
    if (html === previous) event.detail.shouldSwap = false;
    previous = html;
  });
  jobs.addEventListener("htmx:afterRequest", event => {
    offline.hidden = event.detail.successful;
    controls();
  });
  controls();

  panel.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button || busy) return;
    const row = button.closest("[data-request-id]");
    const headers = {};
    let url = base;
    if (button === submit) {
      // A lost response may already have committed. Keep its key through reloads.
      const key = sessionStorage.getItem(storageKey) || submissionKey();
      sessionStorage.setItem(storageKey, key);
      headers["Idempotency-Key"] = key;
    } else if (button === cancelAll) {
      url += "/cancel-all";
    } else {
      url = "/api/v1/revision-requests/" + row.dataset.requestId + "/" + button.dataset.action;
    }
    busy = true;
    controls();
    notice.textContent = "";
    try {
      const response = await fetch(url, { method: "POST", headers });
      const data = await response.json();
      if (button === submit && response.status < 500) sessionStorage.removeItem(storageKey);
      if (!response.ok) {
        notice.textContent = data.detail;
      } else if (button === submit) {
        notice.textContent = "Submitted request #" + data.id + ".";
      }
    } catch {
      notice.textContent = "Couldn’t confirm the request. Try again.";
    } finally {
      busy = false;
      controls();
      htmx.trigger(jobs, "refresh");
    }
  });
})();
