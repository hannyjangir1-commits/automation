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

  // 7. Guided first-use dashboard tour: spotlight the actual controls users need.
  const dashboard = document.querySelector("[data-tour-active='true']");
  if (dashboard) {
    const steps = [
      { target: "[data-tour='start-chat']", title: "Start with your idea", text: "This is the fastest way to begin. Describe your technical idea, course project, or startup question and Venturelume will ask focused follow-up questions." },
      { target: "[data-tour='projects']", title: "Your projects live here", text: "When you convert a conversation, it appears here. Pinned projects stay at the top, and each project keeps its own modules and versions." },
      { target: "[data-tour='quick-create']", title: "Create directly when you are ready", text: "Use Quick Create if you already know the project name and one-liner. For most first-time users, the chat-first path gives better context." },
      { target: "[data-tour='account-menu']", title: "Your account and help", text: "Open this menu for profile settings or to reopen the product tour whenever you need a refresher." }
    ];
    let stepIndex = 0;
    const backdrop = document.createElement("div"); backdrop.className = "tour-backdrop";
    const tooltip = document.createElement("section"); tooltip.className = "tour-tooltip"; tooltip.setAttribute("role", "dialog"); tooltip.setAttribute("aria-live", "polite");
    document.body.append(backdrop, tooltip);
    let currentTarget = null;
    function closeTour() { currentTarget?.classList.remove("tour-focus-target"); backdrop.remove(); tooltip.remove(); document.removeEventListener("keydown", onKey); }
    function onKey(event) { if (event.key === "Escape") closeTour(); if (event.key === "ArrowRight") next(); if (event.key === "ArrowLeft") previous(); }
    function positionTooltip(rect) {
      const margin = 18; const width = Math.min(360, window.innerWidth - margin * 2);
      tooltip.style.width = `${width}px`;
      const left = Math.min(Math.max(margin, rect.left), window.innerWidth - width - margin);
      const below = rect.bottom + 16; const top = below + tooltip.offsetHeight < window.innerHeight - margin ? below : Math.max(margin, rect.top - tooltip.offsetHeight - 16);
      tooltip.style.left = `${left}px`; tooltip.style.top = `${top}px`;
    }
    function renderTour() {
      const step = steps[stepIndex]; currentTarget?.classList.remove("tour-focus-target"); currentTarget = document.querySelector(step.target);
      if (!currentTarget) { if (stepIndex < steps.length - 1) { stepIndex += 1; renderTour(); } else closeTour(); return; }
      currentTarget.classList.add("tour-focus-target"); currentTarget.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      tooltip.innerHTML = `<div class="tour-progress">${String(stepIndex + 1).padStart(2, "0")} / ${String(steps.length).padStart(2, "0")}</div><h2>${step.title}</h2><p>${step.text}</p><div class="tour-actions"><button type="button" class="btn btn-sm" data-tour-skip>Skip tour</button><span></span>${stepIndex ? '<button type="button" class="btn btn-sm" data-tour-back>Back</button>' : ''}<button type="button" class="btn btn-sm btn-primary" data-tour-next>${stepIndex === steps.length - 1 ? "Finish" : "Next"}</button></div>`;
      requestAnimationFrame(() => positionTooltip(currentTarget.getBoundingClientRect()));
      tooltip.querySelector("[data-tour-skip]").addEventListener("click", closeTour); tooltip.querySelector("[data-tour-next]").addEventListener("click", next); tooltip.querySelector("[data-tour-back]")?.addEventListener("click", previous);
    }
    function next() { if (stepIndex >= steps.length - 1) closeTour(); else { stepIndex += 1; renderTour(); } }
    function previous() { if (stepIndex > 0) { stepIndex -= 1; renderTour(); } }
    document.addEventListener("keydown", onKey); window.addEventListener("resize", () => { if (currentTarget) positionTooltip(currentTarget.getBoundingClientRect()); });
    setTimeout(renderTour, 250);
  }
})();
