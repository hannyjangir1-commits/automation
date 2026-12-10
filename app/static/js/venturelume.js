/* Venturelume minimal accessible client helpers (CSP-safe, zero external scripts) */
(function () {
  "use strict";

  // 1. Scroll-reveal animations
  const reveals = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && reveals.length > 0) {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.12 }
    );
    reveals.forEach((el) => observer.observe(el));
  } else {
    reveals.forEach((el) => el.classList.add("is-visible"));
  }

  // 2. Attach CSRF header to HTMX requests
  document.body.addEventListener("htmx:configRequest", (event) => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) {
      event.detail.headers["X-CSRF-Token"] = meta.getAttribute("content") || "";
    }
  });

  // 3. Clickable quick-answer option chips in chat
  document.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-fill-message]");
    if (chip) {
      const textarea = document.getElementById("chat-message-input");
      if (textarea) {
        textarea.value = chip.getAttribute("data-fill-message") || "";
        textarea.focus();
      }
    }
  });

  // 4. "Fill it yourself" AI draft button
  const draftBtn = document.getElementById("fill-it-yourself-btn");
  if (draftBtn) {
    draftBtn.addEventListener("click", async () => {
      const url = draftBtn.getAttribute("data-draft-url");
      const meta = document.querySelector('meta[name="csrf-token"]');
      const csrf = meta ? meta.getAttribute("content") || "" : "";
      const textarea = document.getElementById("chat-message-input");
      const draftFlag = document.getElementById("chat-is-draft-fill");
      const noteEl = document.getElementById("draft-validation-note");
      if (!url || !textarea) return;

      draftBtn.disabled = true;
      const originalText = draftBtn.textContent;
      draftBtn.textContent = "Drafting...";
      try {
        const resp = await fetch(url, {
          method: "POST",
          headers: { "X-CSRF-Token": csrf },
        });
        if (resp.ok) {
          const data = await resp.json();
          textarea.value = data.drafted_answer || "";
          if (draftFlag) draftFlag.value = "true";
          if (noteEl && data.validation_note) {
            noteEl.textContent = data.validation_note;
            noteEl.hidden = false;
          }
          textarea.focus();
        }
      } finally {
        draftBtn.disabled = false;
        draftBtn.textContent = originalText;
      }
    });
  }
})();
