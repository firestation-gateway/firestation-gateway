// Log page: follow the newest entries while the view is scrolled to the
// bottom; pause the periodic refresh while the user reads older entries.
// Kept in a static file because the CSP forbids inline scripts and eval.
(function () {
  "use strict";

  const view = document.getElementById("log-view");
  const paused = document.getElementById("log-paused");
  if (!view) {
    return;
  }

  // Tolerance in pixels for "at the bottom" (rounding, zoom).
  const SLACK = 8;

  function pre() {
    return view.querySelector("pre.log");
  }

  function atBottom() {
    const el = pre();
    return !el || el.scrollHeight - el.scrollTop - el.clientHeight <= SLACK;
  }

  function scrollToBottom() {
    const el = pre();
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }

  function updateHint() {
    if (paused) {
      paused.hidden = atBottom();
    }
  }

  // Skip the refresh while the user is not at the bottom.
  view.addEventListener("htmx:beforeRequest", function (evt) {
    if (!atBottom()) {
      evt.preventDefault();
    }
  });

  // The user scrolled away while a request was running: keep the view.
  view.addEventListener("htmx:beforeSwap", function (evt) {
    if (!atBottom()) {
      evt.detail.shouldSwap = false;
    }
  });

  view.addEventListener("htmx:afterSwap", function () {
    scrollToBottom();
    updateHint();
  });

  // scroll does not bubble: listen in the capture phase, the <pre> is
  // replaced on every refresh.
  let wasAtBottom = true;
  view.addEventListener(
    "scroll",
    function () {
      const bottom = atBottom();
      if (bottom && !wasAtBottom) {
        // Back at the bottom: refresh at once instead of waiting.
        view.dispatchEvent(new Event("log-resume"));
      }
      wasAtBottom = bottom;
      updateHint();
    },
    true
  );

  scrollToBottom();
  updateHint();
})();
