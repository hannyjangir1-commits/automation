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

  // 5. Landing module browser: every tab and arrow updates the preview.
  const preview = document.getElementById("module-preview");
  const moduleTabs = Array.from(document.querySelectorAll("[data-module-key]"));
  if (preview && moduleTabs.length) {
    const moduleData = {
      idea: { title: "Startup Idea", description: "Define and refine your startup concept with clarity.", input: "A platform that helps students prepare for technical interviews with personalized practice.", output: "✓ Clear problem and target users<br>✓ Refined solution and key value<br>✓ Initial positioning for the market" },
      market: { title: "Market Analysis", description: "Understand the market, segments, timing, and evidence before you build.", input: "Technical students need a practical path from course project to validated opportunity.", output: "✓ TAM / SAM / SOM framing<br>✓ Segment and trend signals<br>✓ Entry risks and research sources" },
      mvp: { title: "MVP Scope", description: "Turn a promising idea into the smallest testable product.", input: "A focused first release that proves students will complete a validation workflow.", output: "✓ Core user workflow<br>✓ Must / Should / Could priorities<br>✓ Acceptance criteria and success metrics" },
      tech: { title: "Technology Stack", description: "Choose an understandable, secure architecture that can grow with the product.", input: "A Python-first web product with authentication, research, structured modules, and version history.", output: "✓ System context and containers<br>✓ Technology trade-offs<br>✓ Security and deployment shape" },
      roadmap: { title: "Execution Roadmap", description: "See dependencies, milestones, gates, and the next practical move.", input: "A validated startup plan that needs a sequence from discovery to a first launch.", output: "✓ Dependency-aware phases<br>✓ Clickable milestones and resources<br>✓ Progress, owners, and decision gates" }
    };
    const keys = Object.keys(moduleData);
    function selectModule(key) {
      const item = moduleData[key] || moduleData.idea;
      const index = Math.max(0, keys.indexOf(key));
      preview.dataset.moduleKey = key;
      const title = preview.querySelector("[data-preview-title]");
      const description = preview.querySelector("[data-preview-description]");
      const input = preview.querySelector("[data-preview-input]");
      const output = preview.querySelector("[data-preview-output]");
      const count = preview.querySelector("[data-preview-count]");
      if (title) title.textContent = item.title;
      if (description) description.textContent = item.description;
      if (input) input.textContent = item.input;
      if (output) output.innerHTML = item.output;
      if (count) count.textContent = `Module ${index + 1} / ${keys.length}`;
      moduleTabs.forEach((tab) => {
        const active = tab.dataset.moduleKey === key;
        tab.classList.toggle("active", active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
      });
      preview.querySelectorAll(".carousel-dots span").forEach((dot, dotIndex) => dot.classList.toggle("active", dotIndex === index));
    }
    moduleTabs.forEach((tab) => tab.addEventListener("click", () => selectModule(tab.dataset.moduleKey)));
    const prev = preview.querySelector("[data-module-prev]");
    const next = preview.querySelector("[data-module-next]");
    if (prev) prev.addEventListener("click", () => selectModule(keys[(keys.indexOf(preview.dataset.moduleKey) + keys.length - 1) % keys.length]));
    if (next) next.addEventListener("click", () => selectModule(keys[(keys.indexOf(preview.dataset.moduleKey) + 1) % keys.length]));
  }

  // 6. Module-specific guide: answer first, then offer an explicit new version.
  const moduleChat = document.querySelector("[data-module-chat]");
  if (moduleChat) {
    const form = moduleChat.querySelector("[data-module-chat-form]");
    const input = moduleChat.querySelector("[data-chat-input]");
    const submit = moduleChat.querySelector("[data-chat-submit]");
    const messages = moduleChat.querySelector("[data-chat-messages]");
    const apply = moduleChat.querySelector("[data-chat-apply]");
    const briefLabel = moduleChat.querySelector("[data-chat-brief-label]");
    const applyButton = moduleChat.querySelector("[data-chat-apply-button]");
    let proposedBrief = "";
    const addBubble = (text, kind) => { const bubble = document.createElement("div"); bubble.className = `module-chat-bubble is-${kind}`; bubble.textContent = text; messages.appendChild(bubble); messages.scrollTop = messages.scrollHeight; };
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = input.value.trim();
      if (!message) return;
      addBubble(message, "user"); input.value = ""; submit.disabled = true; submit.textContent = "Thinking...";
      try {
        const response = await fetch(moduleChat.dataset.chatUrl, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": moduleChat.dataset.csrfToken }, body: new URLSearchParams({ message, csrf_token: moduleChat.dataset.csrfToken }) });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Unable to answer right now.");
        addBubble(data.assistant_message, "assistant");
        proposedBrief = data.suggested_instruction || "";
        if (data.can_apply && proposedBrief) { briefLabel.textContent = "Ready to use this focused brief for a new version."; apply.hidden = false; }
      } catch (error) { addBubble(error.message || "Unable to answer right now.", "assistant"); }
      finally { submit.disabled = false; submit.textContent = "Ask about this module"; input.focus(); }
    });
    if (applyButton) applyButton.addEventListener("click", () => { const briefInput = document.getElementById("module-regeneration-brief"); if (briefInput) briefInput.value = proposedBrief; const regenForm = briefInput && briefInput.closest("form"); if (regenForm && window.confirm("Create a new module version using this brief?")) regenForm.submit(); });
  }
})();
