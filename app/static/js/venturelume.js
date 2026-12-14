/* Venturelume minimal accessible client helpers (CSP-safe, zero external scripts) */
(function () {
  "use strict";

  const PENDING_IDEA_KEY = "venturelume_pending_idea_v1";
  const PENDING_IDEA_TTL_MS = 2 * 60 * 60 * 1000; // 2 hours

  function readPendingIdea() {
    try {
      const raw = window.sessionStorage.getItem(PENDING_IDEA_KEY);
      if (!raw) return "";
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.idea !== "string" || typeof parsed.expiresAt !== "number") {
        window.sessionStorage.removeItem(PENDING_IDEA_KEY);
        return "";
      }
      if (Date.now() > parsed.expiresAt) {
        window.sessionStorage.removeItem(PENDING_IDEA_KEY);
        return "";
      }
      return parsed.idea.trim();
    } catch (_err) {
      return "";
    }
  }

  function writePendingIdea(text) {
    try {
      const cleaned = (text || "").trim().slice(0, 2000);
      if (!cleaned) {
        window.sessionStorage.removeItem(PENDING_IDEA_KEY);
        return;
      }
      window.sessionStorage.setItem(
        PENDING_IDEA_KEY,
        JSON.stringify({ idea: cleaned, expiresAt: Date.now() + PENDING_IDEA_TTL_MS })
      );
    } catch (_err) {
      // Ignore storage quota / private mode failures
    }
  }

  function clearPendingIdeaAndDrafts() {
    try {
      window.sessionStorage.removeItem(PENDING_IDEA_KEY);
      const toDelete = [];
      for (let i = 0; i < window.sessionStorage.length; i += 1) {
        const key = window.sessionStorage.key(i);
        if (
          key &&
          (key.startsWith("venturelume_chat_draft_") ||
            key.startsWith("venturelume_module_draft_") ||
            key.startsWith("venturelume_mod_chat_draft_"))
        ) {
          toDelete.push(key);
        }
      }
      toDelete.forEach((k) => window.sessionStorage.removeItem(k));
    } catch (_err) {
      // Ignore storage failures
    }
  }

  const prefersReducedMotion =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Fail-open scroll reveals for landing showcases and subtle restrained tilt
  const revealSections = Array.from(document.querySelectorAll(".reveal-section"));
  if (revealSections.length) {
    if (!prefersReducedMotion && "IntersectionObserver" in window) {
      document.documentElement.classList.add("vl-js-motion");
      const vh = window.innerHeight || 900;
      const pending = [];
      revealSections.forEach((sec) => {
        const rect = sec.getBoundingClientRect();
        if (rect.top <= vh * 0.92) {
          sec.classList.add("is-revealed");
        } else {
          sec.classList.add("vl-will-reveal");
          pending.push(sec);
        }
      });

      const revealEl = (el) => {
        el.classList.add("is-revealed");
        el.classList.remove("vl-will-reveal");
      };

      const observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting || entry.boundingClientRect.top <= (window.innerHeight || 900)) {
              revealEl(entry.target);
              observer.unobserve(entry.target);
            }
          });
        },
        { rootMargin: "0px 0px 140px 0px", threshold: 0.01 }
      );

      pending.forEach((sec) => observer.observe(sec));

      const revealVisibleOnScroll = () => {
        const viewBottom = (window.innerHeight || 900) + 120;
        pending.forEach((sec) => {
          if (!sec.classList.contains("is-revealed") && sec.getBoundingClientRect().top <= viewBottom) {
            revealEl(sec);
            observer.unobserve(sec);
          }
        });
      };
      window.addEventListener("scroll", revealVisibleOnScroll, { passive: true });
      window.setTimeout(() => {
        revealSections.forEach(revealEl);
      }, 1800);
    } else {
      revealSections.forEach((sec) => sec.classList.add("is-revealed"));
    }
  }

  if (!prefersReducedMotion) {
    document.querySelectorAll("[data-scroll-tilt]").forEach((frame) => {
      if (!(frame instanceof HTMLElement)) return;
      frame.addEventListener("pointermove", (event) => {
        const rect = frame.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const px = (event.clientX - rect.left) / rect.width - 0.5;
        const py = (event.clientY - rect.top) / rect.height - 0.5;
        frame.style.setProperty("--vl-tilt-x", `${(-py * 2.4).toFixed(2)}deg`);
        frame.style.setProperty("--vl-tilt-y", `${(px * 2.4).toFixed(2)}deg`);
      });
      frame.addEventListener("pointerleave", () => {
        frame.style.removeProperty("--vl-tilt-x");
        frame.style.removeProperty("--vl-tilt-y");
      });
    });
  }

  // Clear saved ideas/drafts on signout or logout-all
  document.querySelectorAll("form[action='/auth/signout'], form[action='/profile/logout-all']").forEach((form) => {
    form.addEventListener("submit", clearPendingIdeaAndDrafts);
  });

  // Shared App Shell: collapsible sidebar, mobile drawer, Ctrl/Cmd+K quick search, templates form
  const appShell = document.querySelector("[data-app-shell]");
  if (appShell instanceof HTMLElement) {
    const sidebarToggle = appShell.querySelector("[data-app-sidebar-toggle]");
    const mobileToggles = Array.from(document.querySelectorAll("[data-app-mobile-toggle]"));
    const mobileBackdrop = appShell.querySelector("[data-app-mobile-backdrop]");
    const SIDEBAR_KEY = "venturelume_sidebar_collapsed";

    try {
      if (window.localStorage.getItem(SIDEBAR_KEY) === "1" && window.innerWidth > 860) {
        appShell.classList.add("is-sidebar-collapsed");
        if (sidebarToggle) sidebarToggle.setAttribute("aria-expanded", "false");
      }
    } catch (_err) {
      // Ignore storage errors
    }

    if (sidebarToggle) {
      sidebarToggle.addEventListener("click", () => {
        const collapsed = appShell.classList.toggle("is-sidebar-collapsed");
        sidebarToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
        try {
          window.localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
        } catch (_err) {
          // Ignore storage errors
        }
      });
    }

    const setMobileNav = (open) => {
      appShell.classList.toggle("is-mobile-nav-open", open);
      if (mobileBackdrop instanceof HTMLElement) mobileBackdrop.hidden = !open;
    };
    mobileToggles.forEach((btn) => {
      btn.addEventListener("click", () => {
        setMobileNav(!appShell.classList.contains("is-mobile-nav-open"));
      });
    });
    if (mobileBackdrop) {
      mobileBackdrop.addEventListener("click", () => setMobileNav(false));
    }

    const searchDialog = document.getElementById("app-search-dialog");
    const searchInput = document.querySelector("[data-app-search-input]");
    const searchRows = Array.from(document.querySelectorAll("[data-search-row]"));
    const kbdHint = document.querySelector("[data-app-shortcut-kbd]");
    if (kbdHint && /Mac|iPhone|iPad/i.test(navigator.platform || "")) {
      kbdHint.textContent = "⌘K";
    }
    const toggleSearchModal = (open) => {
      if (!(searchDialog instanceof HTMLElement)) return;
      searchDialog.hidden = !open;
      if (open && searchInput instanceof HTMLInputElement) {
        searchInput.value = "";
        searchRows.forEach((r) => {
          r.hidden = false;
        });
        searchInput.focus();
      }
    };
    document.querySelectorAll("[data-app-search-open]").forEach((btn) => {
      btn.addEventListener("click", () => toggleSearchModal(true));
    });
    document.querySelectorAll("[data-app-search-close]").forEach((btn) => {
      btn.addEventListener("click", () => toggleSearchModal(false));
    });
    if (searchInput instanceof HTMLInputElement) {
      searchInput.addEventListener("input", () => {
        const q = searchInput.value.trim().toLowerCase();
        searchRows.forEach((row) => {
          const text = (row.getAttribute("data-search-label") || "").toLowerCase();
          row.hidden = Boolean(q) && !text.includes(q);
        });
      });
    }
    document.addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        toggleSearchModal(Boolean(searchDialog && searchDialog.hidden));
      } else if (event.key === "Escape") {
        if (searchDialog && !searchDialog.hidden) toggleSearchModal(false);
        if (appShell.classList.contains("is-mobile-nav-open")) setMobileNav(false);
      }
    });
  }

  document.querySelectorAll("[data-preset-apply-form]").forEach((form) => {
    const sel = form.querySelector("[data-preset-target-select]");
    if (sel instanceof HTMLSelectElement) {
      const syncAction = () => {
        if (sel.value) form.setAttribute("action", sel.value);
      };
      sel.addEventListener("change", syncAction);
      form.addEventListener("submit", syncAction);
    }
  });

  // 1. Scroll-reveal animations (preserved for existing pages)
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

  // 3. Clickable quick-answer / starter option chips in chat
  document.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-fill-message]");
    if (chip) {
      const textarea = document.getElementById("chat-message-input");
      if (textarea) {
        textarea.value = chip.getAttribute("data-fill-message") || "";
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
        textarea.focus();
      }
    }
  });

  // 4. "Fill it yourself" / "Draft an answer" button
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
          textarea.dispatchEvent(new Event("input", { bubbles: true }));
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

  // 5. Landing idea persistence, auto-expanding composer, example chips, and interactive preview
  const isTextInputControl = (el) =>
    el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement;

  const autoResizeTextarea = (el) => {
    if (!(el instanceof HTMLTextAreaElement)) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(220, Math.max(64, el.scrollHeight))}px`;
  };

  document.querySelectorAll("[data-autogrow-textarea='true']").forEach((el) => {
    autoResizeTextarea(el);
    el.addEventListener("input", () => autoResizeTextarea(el));
  });

  const landingIdeaInput = document.querySelector("[data-landing-idea-input='true']");
  if (isTextInputControl(landingIdeaInput)) {
    const savedLandingIdea = readPendingIdea();
    if (savedLandingIdea && !landingIdeaInput.value.trim()) {
      landingIdeaInput.value = savedLandingIdea;
      autoResizeTextarea(landingIdeaInput);
    }
    landingIdeaInput.addEventListener("input", () => {
      writePendingIdea(landingIdeaInput.value);
    });
  }

  document.querySelectorAll("[data-save-landing-idea='true']").forEach((el) => {
    el.addEventListener("click", () => {
      if (isTextInputControl(landingIdeaInput)) {
        writePendingIdea(landingIdeaInput.value);
      }
    });
  });

  const exampleButtons = Array.from(document.querySelectorAll("[data-landing-example]"));
  const ideaInput = document.getElementById("landing-idea-input");
  const exTitle = document.querySelector("[data-example-title]");
  const exSub = document.querySelector("[data-example-subtitle]");
  const exBadge = document.querySelector("[data-example-badge]");
  const exCustTitle = document.querySelector("[data-example-customer-title]");
  const exCustBody = document.querySelector("[data-example-customer-body]");
  const exMvpTitle = document.querySelector("[data-example-mvp-title]");
  const exMvpBody = document.querySelector("[data-example-mvp-body]");
  const exActTitle = document.querySelector("[data-example-action-title]");
  const exActBody = document.querySelector("[data-example-action-body]");
  const exAssumptions = document.querySelector("[data-example-assumptions]");

  if (exampleButtons.length) {
    const examples = {
      seatscout: {
        promptValue: "SeatScout — a campus library seat finder helping students spot quiet powered desks.",
        title: "SeatScout",
        subtitle: "Campus library seat finder helping students spot quiet powered desks.",
        badge: "Library example",
        custTitle: "Regular library users",
        custBody: "Students who frequently study on campus and want to quickly locate an available quiet or powered desk.",
        mvpTitle: "One library, QR check-ins",
        mvpBody: "A lightweight web board for one campus library where students check in via QR cards without physical sensors.",
        actTitle: "Interview 15 students",
        actBody: "Talk to 15 library regulars about past seat-finding friction before building check-in workflows.",
        assumptions: [
          "~300 daily library users (illustrative)",
          ">=60% check-in freshness target",
          "0 physical sensors required",
        ],
        wsChatUser: "I want to build SeatScout—a campus library seat finder so students don’t walk across campus for full rooms.",
        wsChatAi: "Clear starting point. Which campus library would you pilot first, and how would students check seat availability without hardware sensors?",
        wsMarketBeachhead: "Main campus engineering library",
        wsMarketAlt: "Group chats & manual floor loops",
        wsModelBuild: "Lightweight web app + QR desk tags",
        wsModelValue: "Live open-seat visibility before walking",
        wsModelServe: "Daily library regulars & study groups",
        wsValE1Title: "Interview 15 library users",
        wsMvpNow: ["One target library pilot", "QR seat availability reports", "Quiet & power-outlet filters"],
        wsRoadmapM2: "Launch 2-week single-library QR trial",
        wsLaunchP2: "Focused single-library QR rollout",
      },
      labqueue: {
        promptValue: "LabQueue — a dev & campus hardware lab queue tool for shared GPUs, lab rigs, and TA office hours.",
        title: "LabQueue",
        subtitle: "Developer and campus lab queue workflow for shared machines and TA help.",
        badge: "DevTool example",
        custTitle: "Engineering labs & TAs",
        custBody: "CS and hardware teams coordinating limited GPU nodes, oscilloscope benches, and debugging office hours.",
        mvpTitle: "Single-course ticket & rig queue",
        mvpBody: "Lightweight Python queue board tracking machine occupancy, active branch owner, and office-hour wait order.",
        actTitle: "Interview 10 lab TAs & students",
        actBody: "Compare ad-hoc Discord threads against real bench bottlenecks in one programming or robotics course.",
        assumptions: [
          "1 pilot lab course (~60 students)",
          "<2 min setup per bench",
          "Past bottlenecks untested",
        ],
        wsChatUser: "I want to build LabQueue so engineering students and TAs stop fighting over shared GPU rigs and lab benches.",
        wsChatAi: "Practical pain point. Which single lab course or cluster faces the longest wait times right now, and how do teams coordinate turns today?",
        wsMarketBeachhead: "Upper-division robotics & ML lab course",
        wsMarketAlt: "Pinned spreadsheets & Slack messages",
        wsModelBuild: "FastAPI web queue + CLI check-in token",
        wsModelValue: "Fair queue order & clear machine status",
        wsModelServe: "Student lab cohorts & course TAs",
        wsValE1Title: "Interview 10 lab TAs and students",
        wsMvpNow: ["Single lab bench queue board", "Turn timeout & Slack reminder", "Active session owner tag"],
        wsRoadmapM2: "Pilot LabQueue across 1 course lab section",
        wsLaunchP2: "Single-department TA onboarding",
      },
      splitlease: {
        promptValue: "SplitLease — a student semester sublet checklist and roommate utility-split planner for campus co-ops.",
        title: "SplitLease",
        subtitle: "Transparent student housing sublet & utility-split organizer for co-op terms.",
        badge: "Housing example",
        custTitle: "Co-op & summer interns",
        custBody: "Students subletting apartments between terms who lose track of deposit rules, move-in notes, and shared utilities.",
        mvpTitle: "Shared sublet brief & split ledger",
        mvpBody: "Single-campus web checklist covering lease rules, meter photos, and recurring bill splits without payment middlemen.",
        actTitle: "Interview 12 student subletters",
        actBody: "Verify past sublet disputes and spreadsheet workarounds before adding automated reminders.",
        assumptions: [
          "1 semester co-op cohort (illustrative)",
          "Checklist before payments",
          "No unverified landlord deals",
        ],
        wsChatUser: "I want to build SplitLease so students doing semester sublets don’t argue over deposits and split utilities.",
        wsChatAi: "Clear user group. What part of a semester sublet fails most often in practice—the handoff terms, utility bills, or lease approvals?",
        wsMarketBeachhead: "Co-op & summer internship subletters",
        wsMarketAlt: "Shared Google Sheets & Venmo notes",
        wsModelBuild: "Structured move-in checklist & ledger",
        wsModelValue: "Transparent written expectations before move-in",
        wsModelServe: "Incoming & outgoing student roommates",
        wsValE1Title: "Interview 12 past student subletters",
        wsMvpNow: ["Move-in condition checklist", "Monthly utility split calculator", "Printable handoff summary"],
        wsRoadmapM2: "Test checklist with 10 summer subletters",
        wsLaunchP2: "Campus co-op housing board launch",
      },
    };

    const setTextAll = (sel, val) => {
      document.querySelectorAll(sel).forEach((el) => {
        el.textContent = val;
      });
    };

    exampleButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-landing-example");
        const data = examples[key] || examples.seatscout;
        exampleButtons.forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        if (isTextInputControl(ideaInput)) {
          ideaInput.value = data.promptValue;
          autoResizeTextarea(ideaInput);
          writePendingIdea(data.promptValue);
        }
        if (exTitle) exTitle.textContent = data.title;
        if (exSub) exSub.textContent = data.subtitle;
        if (exBadge) exBadge.textContent = data.badge;
        if (exCustTitle) exCustTitle.textContent = data.custTitle;
        if (exCustBody) exCustBody.textContent = data.custBody;
        if (exMvpTitle) exMvpTitle.textContent = data.mvpTitle;
        if (exMvpBody) exMvpBody.textContent = data.mvpBody;
        if (exActTitle) exActTitle.textContent = data.actTitle;
        if (exActBody) exActBody.textContent = data.actBody;
        if (exAssumptions) {
          exAssumptions.textContent = "";
          data.assumptions.forEach((pillText) => {
            const span = document.createElement("span");
            span.className = "p1-assumption-pill";
            span.textContent = pillText;
            exAssumptions.appendChild(span);
          });
        }
        // Sync interactive workspace preview to match selected example
        setTextAll("[data-ws-project-name]", data.title);
        setTextAll("[data-ws-chat-heading]", `${data.title} Discovery Chat`);
        setTextAll("[data-ws-mvp-heading]", `MVP Scope — ${data.title}`);
        setTextAll("[data-ws-chat-user]", data.wsChatUser);
        setTextAll("[data-ws-chat-ai]", data.wsChatAi);
        setTextAll("[data-ws-market-beachhead]", data.wsMarketBeachhead);
        setTextAll("[data-ws-market-alt]", data.wsMarketAlt);
        setTextAll("[data-ws-model-build]", data.wsModelBuild);
        setTextAll("[data-ws-model-value]", data.wsModelValue);
        setTextAll("[data-ws-model-serve]", data.wsModelServe);
        setTextAll("[data-ws-val-e1-title]", data.wsValE1Title);
        setTextAll("[data-ws-roadmap-m2]", data.wsRoadmapM2);
        setTextAll("[data-ws-launch-p2]", data.wsLaunchP2);
        const nowList = document.querySelector("[data-ws-mvp-now]");
        if (nowList) {
          nowList.textContent = "";
          data.wsMvpNow.forEach((item) => {
            const li = document.createElement("li");
            li.textContent = item;
            nowList.appendChild(li);
          });
        }
      });
    });
  }

  const wsTabs = Array.from(document.querySelectorAll("[data-ws-key][role='tab']"));
  const wsPanel = document.getElementById("ws-panel");
  const wsViews = Array.from(document.querySelectorAll("[data-ws-view]"));
  const wsNavItems = Array.from(document.querySelectorAll("[data-ws-nav]"));
  const wsCrumb = document.querySelector("[data-ws-crumb]");
  if (wsPanel && (wsTabs.length || wsNavItems.length)) {
    const wsCrumbs = {
      chat: "01 Idea & Customer",
      market: "02 Market & Competitors",
      model: "03 Business Model",
      validation: "04 Validation & Interviews",
      mvp: "05 MVP & Tech Stack",
      roadmap: "06 Execution Roadmap",
      launch: "07 Launch Plan",
    };

    function selectWorkspaceView(key, focusTab) {
      wsTabs.forEach((tab) => {
        const tabKey = tab.getAttribute("data-ws-key");
        const active =
          tabKey === key ||
          (tabKey === "chat" && (key === "market" || key === "model")) ||
          (tabKey === "validation" && (key === "roadmap" || key === "launch"));
        tab.classList.toggle("is-active", tabKey === key || active);
        tab.setAttribute("aria-selected", tabKey === key ? "true" : "false");
        tab.setAttribute("tabindex", tabKey === key || active ? "0" : "-1");
        if (tabKey === key && focusTab) tab.focus();
      });
      wsViews.forEach((view) => {
        view.hidden = view.getAttribute("data-ws-view") !== key;
      });
      wsNavItems.forEach((item) => {
        item.classList.toggle("is-highlighted", item.getAttribute("data-ws-nav") === key);
      });
      if (wsCrumb) wsCrumb.textContent = wsCrumbs[key] || "Workspace";
    }

    wsNavItems.forEach((navBtn) => {
      navBtn.addEventListener("click", () => {
        selectWorkspaceView(navBtn.getAttribute("data-ws-nav") || "chat", false);
      });
    });

    wsTabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => {
        selectWorkspaceView(tab.getAttribute("data-ws-key"), false);
      });
      tab.addEventListener("keydown", (event) => {
        let nextIdx = null;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") {
          nextIdx = (idx + 1) % wsTabs.length;
        } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
          nextIdx = (idx - 1 + wsTabs.length) % wsTabs.length;
        } else if (event.key === "Home") {
          nextIdx = 0;
        } else if (event.key === "End") {
          nextIdx = wsTabs.length - 1;
        } else if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectWorkspaceView(tab.getAttribute("data-ws-key"), false);
          return;
        }
        if (nextIdx !== null) {
          event.preventDefault();
          selectWorkspaceView(wsTabs[nextIdx].getAttribute("data-ws-key"), true);
        }
      });
    });
  }

  // 6. Module-specific guide: answer first, preserve on failure + retry, open change impact before regen.
  const moduleChat = document.querySelector("[data-module-chat]");
  if (moduleChat) {
    const form = moduleChat.querySelector("[data-module-chat-form]");
    const input = moduleChat.querySelector("[data-chat-input]");
    const submit = moduleChat.querySelector("[data-chat-submit]");
    const messages = moduleChat.querySelector("[data-chat-messages]");
    const apply = moduleChat.querySelector("[data-chat-apply]");
    const briefLabel = moduleChat.querySelector("[data-chat-brief-label]");
    const applyButton = moduleChat.querySelector("[data-chat-apply-button]");
    const errBox = moduleChat.querySelector("[data-chat-error-box]");
    const errText = moduleChat.querySelector("[data-chat-error-text]");
    const retryBtn = moduleChat.querySelector("[data-chat-retry-btn]");
    if (errBox) errBox.hidden = true;
    if (apply) apply.hidden = true;
    let proposedBrief = "";
    let lastFailedMessage = "";

    const addBubble = (text, kind) => {
      const bubble = document.createElement("div");
      bubble.className = `module-chat-bubble is-${kind}`;
      bubble.textContent = text;
      messages.appendChild(bubble);
      messages.scrollTop = messages.scrollHeight;
      return bubble;
    };

    const modChatUrl = moduleChat.dataset.chatUrl || "default";
    const modChatDraftKey = `venturelume_mod_chat_draft_${modChatUrl}`;
    try {
      const savedModChat = window.sessionStorage.getItem(modChatDraftKey);
      if (savedModChat && !input.value.trim()) {
        input.value = savedModChat;
      }
    } catch (_err) {
      // Ignore storage errors
    }

    input.addEventListener("input", () => {
      try {
        if (input.value.trim()) {
          window.sessionStorage.setItem(modChatDraftKey, input.value);
        } else {
          window.sessionStorage.removeItem(modChatDraftKey);
        }
      } catch (_err) {
        // Ignore storage errors
      }
    });

    async function sendModuleQuestion(messageText, appendUserBubble) {
      if (!messageText) return;
      if (errBox) errBox.hidden = true;
      let pendingBubble = null;
      if (appendUserBubble) {
        pendingBubble = addBubble(messageText, "user");
      }
      submit.disabled = true;
      submit.textContent = "Thinking...";
      try {
        const response = await fetch(moduleChat.dataset.chatUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-CSRF-Token": moduleChat.dataset.csrfToken,
          },
          body: new URLSearchParams({
            message: messageText,
            csrf_token: moduleChat.dataset.csrfToken,
          }),
        });
        if (response.redirected && response.url.includes("/auth/signin")) {
          throw new Error("Your login session expired. Sign in again — your question draft is preserved.");
        }
        const contentType = response.headers.get("content-type") || "";
        if (!contentType.includes("application/json")) {
          throw new Error("Unexpected response. Please retry or sign in again; your draft was kept.");
        }
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Unable to answer right now.");
        lastFailedMessage = "";
        input.value = "";
        try {
          window.sessionStorage.removeItem(modChatDraftKey);
        } catch (_err) {
          // Ignore storage errors
        }
        addBubble(data.assistant_message, "assistant");
        proposedBrief = data.suggested_instruction || "";
        if (data.can_apply && proposedBrief && apply && briefLabel) {
          briefLabel.textContent = "Proposed brief ready — review change impact before generating a new version.";
          apply.hidden = false;
        }
      } catch (error) {
        lastFailedMessage = messageText;
        try {
          window.sessionStorage.setItem(modChatDraftKey, messageText);
        } catch (_err) {
          // Ignore storage errors
        }
        if (pendingBubble && !input.value.trim()) {
          input.value = messageText;
        }
        if (errBox && errText) {
          errText.textContent = error.message || "Unable to answer right now. Your message was kept.";
          errBox.hidden = false;
        } else {
          addBubble(error.message || "Unable to answer right now.", "assistant");
        }
      } finally {
        submit.disabled = false;
        submit.textContent = "Ask about this module";
        input.focus();
      }
    }

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const message = input.value.trim();
      if (!message) return;
      sendModuleQuestion(message, true);
    });

    if (retryBtn) {
      retryBtn.addEventListener("click", () => {
        const msg = lastFailedMessage || input.value.trim();
        if (!msg) return;
        sendModuleQuestion(msg, false);
      });
    }

    if (applyButton) {
      applyButton.addEventListener("click", () => {
        const briefInput = document.getElementById("module-regeneration-brief");
        const regenDisclosure = document.getElementById("p3-regen-disclosure");
        if (briefInput instanceof HTMLTextAreaElement) {
          briefInput.value = proposedBrief;
        }
        if (regenDisclosure instanceof HTMLDetailsElement) {
          regenDisclosure.open = true;
          regenDisclosure.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
        if (briefInput instanceof HTMLElement) {
          briefInput.focus();
        }
      });
    }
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

  // 8. Auth & Profile helpers: SVG password toggle, live checklist, confirm-match, loading states, focus error
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!(input instanceof HTMLInputElement)) return;
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      btn.setAttribute("aria-pressed", reveal ? "true" : "false");
      btn.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
      const showIcon = btn.querySelector("[data-pw-icon-show]");
      const hideIcon = btn.querySelector("[data-pw-icon-hide]");
      if (showIcon instanceof HTMLElement && hideIcon instanceof HTMLElement) {
        showIcon.hidden = reveal;
        hideIcon.hidden = !reveal;
      }
    });
  });

  document.querySelectorAll("[data-pw-checklist]").forEach((input) => {
    const listId = input.getAttribute("data-pw-checklist");
    const list = listId ? document.getElementById(listId) : null;
    if (!(input instanceof HTMLInputElement) || !list) return;
    const fieldGroup = input.closest(".form-group") || input.parentElement?.parentElement;
    const meter = fieldGroup ? fieldGroup.querySelector("[data-pw-strength-meter]") : null;
    const meterBars = meter ? Array.from(meter.querySelectorAll("[data-pw-bar]")) : [];
    const meterLabel = meter ? meter.querySelector("[data-pw-strength-label]") : null;

    const updateChecklist = () => {
      const val = input.value;
      const checks = {
        len: val.length >= 8,
        upper: /[A-Z]/.test(val),
        lower: /[a-z]/.test(val),
        digit: /[0-9]/.test(val),
        symbol: /[^A-Za-z0-9\s]/.test(val),
      };
      list.querySelectorAll("[data-pw-rule]").forEach((item) => {
        const rule = item.getAttribute("data-pw-rule");
        if (rule && rule in checks) {
          item.classList.toggle("is-met", checks[rule]);
        }
      });
      const passedCount = Object.values(checks).filter(Boolean).length;
      let level = 0;
      let labelText = "Min 8 chars, upper, lower, number, symbol";
      if (val.length > 0) {
        if (passedCount <= 2) {
          level = 1;
          labelText = "Weak password · keep adding requirements";
        } else if (passedCount === 3) {
          level = 2;
          labelText = "Fair password · almost there";
        } else if (passedCount === 4) {
          level = 3;
          labelText = "Good password · 1 requirement left";
        } else {
          level = 4;
          labelText = "Strong password · 8+ chars, number & symbol";
        }
      }
      meterBars.forEach((bar) => {
        const idx = Number(bar.getAttribute("data-pw-bar") || "0");
        bar.classList.toggle("is-active", idx > 0 && idx <= level);
      });
      if (meterLabel) {
        meterLabel.textContent = labelText;
      }
    };
    input.addEventListener("input", updateChecklist);
    updateChecklist();
  });

  document.querySelectorAll("[data-confirm-match]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const spec = form.getAttribute("data-confirm-match") || "";
      const [firstId, secondId, errId] = spec.split(":");
      const first = document.getElementById(firstId);
      const second = document.getElementById(secondId);
      const errBox = document.getElementById(errId);
      if (first instanceof HTMLInputElement && second instanceof HTMLInputElement) {
        if (first.value !== second.value) {
          event.preventDefault();
          if (errBox) {
            errBox.textContent = "Passwords do not match. Please re-enter both fields.";
            errBox.hidden = false;
            errBox.focus();
          }
        } else if (errBox) {
          errBox.hidden = true;
        }
      }
    });
  });

  document.querySelectorAll("[data-loading-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (event.defaultPrevented) return;
      const submitter = event.submitter instanceof HTMLButtonElement ? event.submitter : null;
      const submitBtn =
        submitter && submitter.hasAttribute("data-submit-loading")
          ? submitter
          : !submitter
            ? form.querySelector("[data-submit-loading]")
            : null;
      if (submitBtn instanceof HTMLButtonElement) {
        if (!submitBtn.dataset.originalLabel) {
          submitBtn.dataset.originalLabel = submitBtn.textContent || "";
        }
        submitBtn.disabled = true;
        submitBtn.textContent = submitBtn.getAttribute("data-submit-loading") || "Working...";
      }
    });
  });

  window.addEventListener("pageshow", () => {
    document.querySelectorAll("[data-submit-loading]").forEach((btn) => {
      if (btn instanceof HTMLButtonElement && btn.disabled) {
        btn.disabled = false;
        if (btn.dataset.originalLabel) {
          btn.textContent = btn.dataset.originalLabel;
        }
      }
    });
  });

  document.querySelectorAll("[data-close-details]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-close-details");
      const details = targetId ? document.getElementById(targetId) : null;
      if (details instanceof HTMLDetailsElement) {
        details.open = false;
      }
    });
  });

  // 9. Dashboard: Guided Chat vs Blank Project toggle, resume saved landing idea, search & status filter
  const starterBtns = Array.from(document.querySelectorAll("[data-starter-mode-btn]"));
  const starterPanels = Array.from(document.querySelectorAll("[data-starter-mode-panel]"));
  starterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-starter-mode-btn");
      starterBtns.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      starterPanels.forEach((panel) => {
        panel.hidden = panel.getAttribute("data-starter-mode-panel") !== mode;
      });
    });
  });

  const resumeBanner = document.getElementById("dashboard-resume-banner");
  const resumeText = document.getElementById("dashboard-resume-text");
  const resumeDismiss = document.getElementById("dashboard-resume-dismiss");
  const dashIdeaInput = document.getElementById("dashboard-idea-input");
  const dashStarterForm = document.querySelector("[data-dashboard-chat-form]");

  const syncDashboardPendingIdea = () => {
    if (!resumeBanner || !resumeText) return;
    const pendingOnDash = readPendingIdea();
    if (pendingOnDash) {
      resumeText.textContent = pendingOnDash;
      resumeBanner.hidden = false;
      if (dashIdeaInput instanceof HTMLInputElement && !dashIdeaInput.value.trim()) {
        dashIdeaInput.value = pendingOnDash;
      }
    } else {
      resumeBanner.hidden = true;
    }
  };
  syncDashboardPendingIdea();
  window.addEventListener("pageshow", syncDashboardPendingIdea);
  if (resumeDismiss && resumeBanner) {
    resumeDismiss.addEventListener("click", () => {
      clearPendingIdeaAndDrafts();
      resumeBanner.hidden = true;
      if (dashIdeaInput instanceof HTMLInputElement) dashIdeaInput.value = "";
    });
  }
  if (dashStarterForm && dashIdeaInput instanceof HTMLInputElement) {
    dashStarterForm.addEventListener("submit", () => {
      if (dashIdeaInput.value.trim()) {
        writePendingIdea(dashIdeaInput.value);
      }
    });
  }

  const projSearchInput =
    document.getElementById("project-search-input") ||
    document.getElementById("dashboard-project-search");
  const projFilterTabs = Array.from(document.querySelectorAll("[data-proj-filter]"));
  const projCards = Array.from(document.querySelectorAll("[data-project-card]"));
  const workingSection = document.querySelector("[data-proj-section='working']");
  const archivedSection = document.querySelector("[data-proj-section='archived']");
  const searchEmptyBanner = document.getElementById("dashboard-search-empty");

  if (projFilterTabs.length || projSearchInput) {
    let activeFilter = "all";

    function applyProjectFilters() {
      const q = projSearchInput instanceof HTMLInputElement ? projSearchInput.value.trim().toLowerCase() : "";
      let visibleCount = 0;

      projCards.forEach((card) => {
        const status = card.getAttribute("data-project-status") || "working";
        const haystack = card.getAttribute("data-project-search") || "";
        const matchesTab = activeFilter === "all" || activeFilter === status;
        const matchesSearch = !q || haystack.includes(q);
        const show = matchesTab && matchesSearch;
        card.hidden = !show;
        if (show) visibleCount += 1;
      });

      if (workingSection) {
        workingSection.hidden = activeFilter === "archived";
      }
      if (archivedSection) {
        archivedSection.hidden = activeFilter === "working";
      }
      if (searchEmptyBanner) {
        searchEmptyBanner.hidden = !(q && visibleCount === 0);
      }
    }

    projFilterTabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        activeFilter = tab.getAttribute("data-proj-filter") || "all";
        projFilterTabs.forEach((t) => {
          const active = t === tab;
          t.classList.toggle("is-active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        applyProjectFilters();
      });
    });

    if (projSearchInput) {
      projSearchInput.addEventListener("input", applyProjectFilters);
    }
  }

  // 10. Discovery Chat: prefill without auto-send, one question at a time, Skip / I don't know, preserve on error + retry
  const chatShell = document.querySelector("[data-thread-id][data-has-user-messages]");
  const composerForm = document.getElementById("chat-composer-form");
  const composerInput = document.getElementById("chat-message-input");
  const composerSendBtn = document.getElementById("chat-send-btn");
  const sendErrorBox = document.getElementById("chat-send-error");
  const retryBtn = document.getElementById("chat-retry-btn");
  const prefillNote = document.getElementById("chat-prefill-note");

  function initQuestionSteppers(root) {
    (root || document).querySelectorAll("[data-question-stepper]").forEach((stepper) => {
      if (stepper.getAttribute("data-q-bound") === "true") return;
      stepper.setAttribute("data-q-bound", "true");

      const items = Array.from(stepper.querySelectorAll("[data-q-item]"));
      const counter = stepper.querySelector("[data-q-counter]");
      const prevBtn = stepper.querySelector("[data-q-prev]");
      const nextBtn = stepper.querySelector("[data-q-next]");
      const skipBtn = stepper.querySelector("[data-q-skip]");
      const idkBtn = stepper.querySelector("[data-q-idk]");
      let currentIdx = 0;

      function renderQuestionStep() {
        items.forEach((el, idx) => {
          el.hidden = idx !== currentIdx;
        });
        if (counter) {
          counter.textContent = `Question ${currentIdx + 1} of ${items.length}`;
        }
        if (prevBtn instanceof HTMLButtonElement) prevBtn.disabled = currentIdx === 0;
        if (nextBtn instanceof HTMLButtonElement) nextBtn.disabled = currentIdx >= items.length - 1;
      }

      if (prevBtn) {
        prevBtn.addEventListener("click", () => {
          if (currentIdx > 0) {
            currentIdx -= 1;
            renderQuestionStep();
          }
        });
      }
      if (nextBtn) {
        nextBtn.addEventListener("click", () => {
          if (currentIdx < items.length - 1) {
            currentIdx += 1;
            renderQuestionStep();
          }
        });
      }
      if (skipBtn) {
        skipBtn.addEventListener("click", () => {
          if (currentIdx < items.length - 1) {
            currentIdx += 1;
            renderQuestionStep();
            return;
          }
          if (composerInput instanceof HTMLTextAreaElement && composerForm instanceof HTMLFormElement) {
            composerInput.value = "Skip this question and move to the next discovery focus.";
            composerForm.requestSubmit();
          }
        });
      }
      if (idkBtn) {
        idkBtn.addEventListener("click", () => {
          if (composerInput instanceof HTMLTextAreaElement && composerForm instanceof HTMLFormElement) {
            composerInput.value = "I'm not sure yet—can you suggest 2–3 likely options?";
            composerForm.requestSubmit();
          }
        });
      }
      renderQuestionStep();
    });
  }

  initQuestionSteppers(document);

  if (chatShell && composerForm instanceof HTMLFormElement && composerInput instanceof HTMLTextAreaElement) {
    const threadId = chatShell.getAttribute("data-thread-id") || "default";
    const draftKey = `venturelume_chat_draft_${threadId}`;

    const hasUserMessages = chatShell.getAttribute("data-has-user-messages") === "true";

    // Clear landing idea once this thread already sent a discovery message; otherwise restore unsent draft/prefill
    try {
      if (hasUserMessages) {
        window.sessionStorage.removeItem(PENDING_IDEA_KEY);
      }
      const savedDraft = window.sessionStorage.getItem(draftKey);
      if (savedDraft && !composerInput.value.trim()) {
        composerInput.value = savedDraft;
      } else if (!hasUserMessages) {
        const pendingLanding = readPendingIdea();
        if (pendingLanding && !composerInput.value.trim()) {
          composerInput.value = pendingLanding;
          if (prefillNote) prefillNote.hidden = false;
        }
      }
    } catch (_err) {
      // Ignore storage failures
    }

    composerInput.addEventListener("input", () => {
      try {
        if (composerInput.value.trim()) {
          window.sessionStorage.setItem(draftKey, composerInput.value);
        } else {
          window.sessionStorage.removeItem(draftKey);
        }
      } catch (_err) {
        // Ignore storage failures
      }
    });

    if (sendErrorBox) sendErrorBox.hidden = true;

    const briefFields = Array.from(document.querySelectorAll("[data-brief-field]"));
    const briefSyncNote = document.getElementById("chat-brief-sync-note");
    const briefForm = document.querySelector(".p2-brief-form");
    briefFields.forEach((field) => {
      field.addEventListener("input", () => {
        const initialVal = field.dataset.briefInitial || "";
        field.dataset.briefDirty = field.value !== initialVal ? "true" : "false";
      });
    });
    if (briefForm) {
      briefForm.addEventListener("submit", () => {
        briefFields.forEach((field) => {
          field.dataset.briefDirty = "false";
          field.dataset.briefInitial = field.value;
        });
      });
    }

    function syncBriefFromOob() {
      const syncEl = document.getElementById("chat-brief-sync");
      if (!syncEl) return;
      const map = {
        title: syncEl.getAttribute("data-sync-title"),
        idea: syncEl.getAttribute("data-sync-idea"),
        problem: syncEl.getAttribute("data-sync-problem"),
        customer: syncEl.getAttribute("data-sync-customer"),
        assumption: syncEl.getAttribute("data-sync-assumption"),
      };
      let skippedDirty = false;
      briefFields.forEach((field) => {
        const key = field.getAttribute("data-brief-field");
        if (!key || map[key] === null || map[key] === undefined) return;
        if (field.dataset.briefDirty === "true" || document.activeElement === field) {
          if (field.value !== map[key]) skippedDirty = true;
          return;
        }
        field.value = map[key];
        field.dataset.briefInitial = map[key];
        field.dataset.briefDirty = "false";
      });
      if (briefSyncNote) {
        if (skippedDirty) {
          briefSyncNote.textContent = "Conversation updated — your unsaved brief edits were preserved.";
          briefSyncNote.hidden = false;
        } else {
          briefSyncNote.hidden = true;
        }
      }
    }

    let savedScrollX = 0;
    let savedScrollY = 0;

    composerForm.addEventListener("submit", () => {
      savedScrollX = window.scrollX;
      savedScrollY = window.scrollY;
      if (sendErrorBox) sendErrorBox.hidden = true;
      if (composerSendBtn instanceof HTMLButtonElement) {
        composerSendBtn.disabled = true;
        composerSendBtn.textContent = "Sending...";
      }
    });

    document.body.addEventListener("htmx:beforeRequest", (event) => {
      if (event.target === composerForm) {
        savedScrollX = window.scrollX;
        savedScrollY = window.scrollY;
        if (sendErrorBox) sendErrorBox.hidden = true;
      }
    });

    document.body.addEventListener("htmx:beforeSwap", (event) => {
      const target = event.target;
      const xhr = event.detail && event.detail.xhr;
      if (target && target.id === "chat-messages-box" && xhr) {
        const respUrl = xhr.responseURL || "";
        const bodyText = xhr.responseText || "";
        const isHttpError = xhr.status >= 400 || xhr.status === 0;
        if (isHttpError || respUrl.includes("/auth/signin") || !bodyText.includes("chat-messages-box")) {
          event.detail.shouldSwap = false;
          if (sendErrorBox) {
            const errText = document.getElementById("chat-send-error-text");
            if (errText) {
              errText.textContent = respUrl.includes("/auth/signin")
                ? "Your login session expired. Sign in again to keep your conversation — your unsent draft is saved."
                : "Unable to send right now. Your draft is preserved below.";
            }
            sendErrorBox.hidden = false;
            sendErrorBox.focus({ preventScroll: true });
          }
        }
      }
    });

    document.body.addEventListener("htmx:afterRequest", (event) => {
      if (event.target !== composerForm) return;
      if (composerSendBtn instanceof HTMLButtonElement) {
        composerSendBtn.disabled = false;
        composerSendBtn.textContent = "Send";
      }
      const xhr = event.detail && event.detail.xhr;
      const respUrl = (xhr && xhr.responseURL) || "";
      const bodyText = (xhr && xhr.responseText) || "";
      const httpOk = Boolean(xhr && xhr.status >= 200 && xhr.status < 300);
      const authExpired = respUrl.includes("/auth/signin") || (bodyText && !bodyText.includes("chat-messages-box"));
      if (httpOk && !authExpired && !(event.detail && event.detail.failed)) {
        composerInput.value = "";
        const draftFlag = document.getElementById("chat-is-draft-fill");
        if (draftFlag instanceof HTMLInputElement) draftFlag.value = "false";
        if (prefillNote) prefillNote.hidden = true;
        if (sendErrorBox) sendErrorBox.hidden = true;
        try {
          window.sessionStorage.removeItem(draftKey);
        } catch (_err) {
          // Ignore
        }
        try {
          window.sessionStorage.removeItem(PENDING_IDEA_KEY);
        } catch (_err) {
          // Ignore
        }
        window.scrollTo(savedScrollX, savedScrollY);
        composerInput.focus({ preventScroll: true });
      } else if (sendErrorBox) {
        sendErrorBox.hidden = false;
        sendErrorBox.focus({ preventScroll: true });
      }
    });

    document.body.addEventListener("htmx:oobAfterSwap", () => {
      syncBriefFromOob();
    });

    document.body.addEventListener("htmx:afterSwap", (event) => {
      const box = document.getElementById("chat-messages-box");
      if (box && event.target === box) {
        try {
          window.sessionStorage.removeItem(PENDING_IDEA_KEY);
        } catch (_err) {
          // Ignore storage errors
        }
        initQuestionSteppers(box);
        box.scrollTop = box.scrollHeight;
        syncBriefFromOob();
        window.scrollTo(savedScrollX, savedScrollY);
        composerInput.focus({ preventScroll: true });
      }
    });

    if (retryBtn) {
      retryBtn.addEventListener("click", () => {
        if (sendErrorBox) sendErrorBox.hidden = true;
        composerForm.requestSubmit();
      });
    }

    // Mobile Conversation / Idea Brief switcher
    const paneTabs = Array.from(document.querySelectorAll("[data-chat-pane-tab]"));
    const panes = Array.from(document.querySelectorAll("[data-chat-pane]"));
    paneTabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        const selected = tab.getAttribute("data-chat-pane-tab");
        paneTabs.forEach((t) => {
          const active = t === tab;
          t.classList.toggle("is-active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        panes.forEach((p) => {
          p.classList.toggle("is-pane-hidden", p.getAttribute("data-chat-pane") !== selected);
        });
      });
    });
  }

  // Project Workspace: sidebar search, resizable split, mobile tabs, undo/unsaved editor, calculators
  const p3Workspace = document.querySelector("[data-p3-workspace]");
  if (p3Workspace) {
    // Sidebar search modules & content
    const searchRoot = document.querySelector("[data-app-shell]") || p3Workspace;
    const modSearchInput = searchRoot.querySelector("[data-p3-module-search]");
    const modSearchClear = searchRoot.querySelector("[data-p3-search-clear]");
    const modSearchStatus = document.getElementById("p3-search-status");
    const modItems = Array.from(searchRoot.querySelectorAll("[data-p3-mod-item]"));
    const stageGroups = Array.from(searchRoot.querySelectorAll("[data-p3-stage-group]"));

    if (modSearchInput instanceof HTMLInputElement) {
      const applyModuleFilter = () => {
        const q = modSearchInput.value.trim().toLowerCase();
        if (modSearchClear) modSearchClear.hidden = !q;
        let visibleCount = 0;
        modItems.forEach((item) => {
          const haystack = (item.getAttribute("data-p3-search-text") || "").toLowerCase();
          const matches = !q || haystack.includes(q);
          item.hidden = !matches;
          if (matches) visibleCount += 1;
        });
        stageGroups.forEach((group) => {
          const hasVisible = Boolean(group.querySelector("[data-p3-mod-item]:not([hidden])"));
          group.hidden = !hasVisible;
          if (q && hasVisible && group instanceof HTMLDetailsElement) {
            group.open = true;
          }
        });
        if (modSearchStatus) {
          if (!q) {
            modSearchStatus.hidden = true;
            modSearchStatus.textContent = "";
          } else {
            modSearchStatus.hidden = false;
            modSearchStatus.textContent =
              visibleCount === 0
                ? "No modules match your search."
                : `Showing ${visibleCount} of ${modItems.length} modules`;
          }
        }
      };

      modSearchInput.addEventListener("input", applyModuleFilter);
      modSearchInput.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && modSearchInput.value) {
          modSearchInput.value = "";
          applyModuleFilter();
        }
      });
      if (modSearchClear) {
        modSearchClear.addEventListener("click", () => {
          modSearchInput.value = "";
          applyModuleFilter();
          modSearchInput.focus();
        });
      }
    }

    // Saved custom templates prefill
    searchRoot.querySelectorAll("[data-use-custom-template]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const titleInput = document.getElementById("custom_title");
        const promptInput = document.getElementById("custom_prompt");
        if (titleInput instanceof HTMLInputElement) {
          titleInput.value = btn.getAttribute("data-template-title") || "";
          titleInput.focus();
        }
        if (promptInput instanceof HTMLTextAreaElement) {
          promptInput.value = btn.getAttribute("data-template-prompt") || "";
        }
      });
    });

    // Resizable desktop split + collapse toggle (collapsed by default on <= 1100px viewports)
    const splitGrid = p3Workspace.querySelector("[data-p3-split-grid]");
    const resizer = p3Workspace.querySelector("[data-p3-split-resizer]");
    const contextToggle = p3Workspace.querySelector("[data-p3-toggle-context]");
    const setContextWidth = (px) => {
      if (!(splitGrid instanceof HTMLElement)) return;
      const clamped = Math.min(560, Math.max(280, Math.round(px)));
      splitGrid.style.setProperty("--p3-context-width", `${clamped}px`);
      if (resizer) resizer.setAttribute("aria-valuenow", String(clamped));
    };

    if (contextToggle && splitGrid) {
      const updateContextLabel = (collapsed) => {
        contextToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
        const labelSpan = contextToggle.querySelector("span");
        if (labelSpan) labelSpan.textContent = collapsed ? "Ask AI" : "Hide Ask AI";
      };
      if (window.innerWidth <= 1100) {
        splitGrid.classList.add("is-context-collapsed");
        updateContextLabel(true);
      }
      contextToggle.addEventListener("click", () => {
        const collapsed = splitGrid.classList.toggle("is-context-collapsed");
        updateContextLabel(collapsed);
      });
    }

    // 10c-2. Preview / Edit segmented view switcher (Preview default)
    const modeButtons = Array.from(p3Workspace.querySelectorAll("[data-p3-mode-btn]"));
    const previewPanel = p3Workspace.querySelector("[data-p3-mode-panel='preview']");
    const editPanel = p3Workspace.querySelector("[data-p3-mode-panel='edit']");
    const setWorkspaceMode = (mode, focusEditor) => {
      const isEdit = mode === "edit";
      if (previewPanel instanceof HTMLElement) previewPanel.hidden = isEdit;
      if (editPanel instanceof HTMLElement) editPanel.hidden = !isEdit;
      modeButtons.forEach((btn) => {
        const active = btn.getAttribute("data-p3-mode-btn") === mode;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
      if (isEdit && focusEditor) {
        const editorEl = document.getElementById("module_editor");
        if (editorEl instanceof HTMLElement) editorEl.focus();
      }
    };
    if (previewPanel || editPanel) {
      setWorkspaceMode("preview", false);
      modeButtons.forEach((btn) => {
        btn.addEventListener("click", () => {
          const targetMode = btn.getAttribute("data-p3-mode-btn") || "preview";
          setWorkspaceMode(targetMode, targetMode === "edit");
        });
      });
    }

    if (resizer && splitGrid) {
      let dragging = false;
      const onPointerMove = (event) => {
        if (!dragging) return;
        const rect = splitGrid.getBoundingClientRect();
        const widthFromRight = rect.right - event.clientX;
        setContextWidth(widthFromRight);
      };
      const stopDrag = () => {
        if (!dragging) return;
        dragging = false;
        document.body.classList.remove("p3-resizing");
        window.removeEventListener("pointermove", onPointerMove);
        window.removeEventListener("pointerup", stopDrag);
      };
      resizer.addEventListener("pointerdown", (event) => {
        dragging = true;
        document.body.classList.add("p3-resizing");
        window.addEventListener("pointermove", onPointerMove);
        window.addEventListener("pointerup", stopDrag);
        event.preventDefault();
      });
      resizer.addEventListener("keydown", (event) => {
        const current = Number(resizer.getAttribute("aria-valuenow") || 360);
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          setContextWidth(current + 24);
        } else if (event.key === "ArrowRight") {
          event.preventDefault();
          setContextWidth(current - 24);
        }
      });
    }

    // 10d. Mobile tabs (Modules | Plan | Context)
    const mobileTabs = Array.from(p3Workspace.querySelectorAll("[data-p3-mobile-tab]"));
    const workspacePanes = Array.from(p3Workspace.querySelectorAll("[data-workspace-pane]"));
    const selectMobilePane = (key) => {
      mobileTabs.forEach((tab) => {
        const active = tab.getAttribute("data-p3-mobile-tab") === key;
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
      });
      workspacePanes.forEach((pane) => {
        pane.classList.toggle("is-mobile-active", pane.getAttribute("data-workspace-pane") === key);
      });
    };
    if (mobileTabs.length) {
      selectMobilePane("plan");
      mobileTabs.forEach((tab, idx) => {
        tab.addEventListener("click", () => {
          selectMobilePane(tab.getAttribute("data-p3-mobile-tab") || "plan");
        });
        tab.addEventListener("keydown", (event) => {
          let nextIdx = null;
          if (event.key === "ArrowRight") nextIdx = (idx + 1) % mobileTabs.length;
          else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + mobileTabs.length) % mobileTabs.length;
          else if (event.key === "Home") nextIdx = 0;
          else if (event.key === "End") nextIdx = mobileTabs.length - 1;
          if (nextIdx !== null) {
            event.preventDefault();
            const target = mobileTabs[nextIdx];
            selectMobilePane(target.getAttribute("data-p3-mobile-tab") || "plan");
            target.focus();
          }
        });
      });
    }

    // Manual Markdown editor: Undo history, Restore saved, Cancel, login-expiry draft recovery & Unsaved warning
    const editor = p3Workspace.querySelector("[data-p3-markdown-editor]");
    const editorForm = p3Workspace.querySelector("[data-p3-editor-form]");
    const undoBtn = p3Workspace.querySelector("[data-p3-editor-undo]");
    const revertBtn = p3Workspace.querySelector("[data-p3-editor-revert]");
    const cancelEditBtn = p3Workspace.querySelector("[data-p3-editor-cancel]");
    const dirtyBadge = p3Workspace.querySelector("[data-p3-dirty-badge]");
    let isEditorDirty = false;

    if (editor instanceof HTMLTextAreaElement && editorForm instanceof HTMLFormElement) {
      const normalizeLf = (val) => (val || "").replace(/\r\n/g, "\n");
      const savedContent = normalizeLf(editor.value);
      const editAction = editorForm.getAttribute("action") || "module";
      const verInput = editorForm.querySelector("input[name='version_number']");
      const verTag = verInput instanceof HTMLInputElement ? verInput.value : "1";
      const moduleDraftKey = `venturelume_module_draft_${editAction}_v${verTag}`;
      const undoStack = [savedContent];
      let undoTimer = null;

      const persistModuleDraft = () => {
        try {
          if (normalizeLf(editor.value) !== savedContent) {
            window.sessionStorage.setItem(moduleDraftKey, editor.value);
          } else {
            window.sessionStorage.removeItem(moduleDraftKey);
          }
        } catch (_err) {
          // Ignore storage failures
        }
      };

      const syncEditorUi = () => {
        isEditorDirty = normalizeLf(editor.value) !== savedContent;
        if (dirtyBadge) dirtyBadge.hidden = !isEditorDirty;
        if (revertBtn instanceof HTMLButtonElement) revertBtn.disabled = !isEditorDirty;
        if (undoBtn instanceof HTMLButtonElement) undoBtn.disabled = undoStack.length <= 1;
        persistModuleDraft();
      };

      // Recover unsaved Markdown draft across reload or login-session re-auth
      try {
        const recovered = window.sessionStorage.getItem(moduleDraftKey);
        if (recovered && normalizeLf(recovered) !== savedContent) {
          editor.value = recovered;
          undoStack.push(recovered);
          if (typeof setWorkspaceMode === "function") {
            setWorkspaceMode("edit", false);
          }
          if (dirtyBadge) {
            dirtyBadge.textContent = "Unsaved draft recovered";
            dirtyBadge.hidden = false;
          }
        }
      } catch (_err) {
        // Ignore storage errors
      }
      syncEditorUi();

      const recordSnapshot = () => {
        const current = editor.value;
        if (undoStack[undoStack.length - 1] !== current) {
          undoStack.push(current);
          if (undoStack.length > 40) undoStack.shift();
        }
        syncEditorUi();
      };

      editor.addEventListener("input", () => {
        if (dirtyBadge) dirtyBadge.textContent = "Unsaved edits";
        syncEditorUi();
        if (undoTimer) clearTimeout(undoTimer);
        undoTimer = setTimeout(recordSnapshot, 350);
      });

      if (undoBtn) {
        undoBtn.addEventListener("click", () => {
          if (undoTimer) {
            clearTimeout(undoTimer);
            undoTimer = null;
          }
          if (undoStack[undoStack.length - 1] === editor.value && undoStack.length > 1) {
            undoStack.pop();
          }
          if (undoStack.length >= 1) {
            editor.value = undoStack[undoStack.length - 1];
            syncEditorUi();
            editor.focus();
          }
        });
      }

      if (revertBtn) {
        revertBtn.addEventListener("click", () => {
          if (!window.confirm("Discard unsaved edits and restore the last saved Markdown?")) return;
          editor.value = savedContent;
          undoStack.length = 0;
          undoStack.push(savedContent);
          syncEditorUi();
          editor.focus();
        });
      }

      if (cancelEditBtn) {
        cancelEditBtn.addEventListener("click", () => {
          if (
            isEditorDirty &&
            !window.confirm("Discard unsaved edits and return to Preview?")
          ) {
            return;
          }
          editor.value = savedContent;
          undoStack.length = 0;
          undoStack.push(savedContent);
          syncEditorUi();
          if (typeof setWorkspaceMode === "function") {
            setWorkspaceMode("preview", false);
          }
        });
      }

      editorForm.addEventListener("submit", () => {
        isEditorDirty = false;
        try {
          window.sessionStorage.removeItem(moduleDraftKey);
        } catch (_err) {
          // Ignore storage errors
        }
      });

      window.addEventListener("beforeunload", (event) => {
        if (isEditorDirty) {
          event.preventDefault();
          event.returnValue = "";
        }
      });

      document.querySelectorAll("[data-p3-check-dirty]").forEach((target) => {
        target.addEventListener("click", (event) => {
          if (
            isEditorDirty &&
            !window.confirm("You have unsaved Markdown edits in the editor. Leave without saving?")
          ) {
            event.preventDefault();
          }
        });
      });

      // Anonymized interview notes quick snippet inserter
      p3Workspace.querySelectorAll("[data-p3-insert-snippet]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const snippet = btn.getAttribute("data-p3-insert-snippet") || "";
          if (!snippet) return;
          if (typeof setWorkspaceMode === "function") {
            setWorkspaceMode("edit", false);
          }
          const prefix = editor.value.trim() ? `${editor.value.trim()}\n\n` : "";
          editor.value = `${prefix}${snippet}\n`;
          recordSnapshot();
          editor.scrollIntoView({ behavior: "smooth", block: "center" });
          editor.focus();
        });
      });
    }

    // 10f. MVP & Tech Stack tabs
    const mvpContainer = p3Workspace.querySelector("[data-p3-mvp-tabs]");
    if (mvpContainer) {
      const mvpBtns = Array.from(mvpContainer.querySelectorAll("[data-mvp-tab-btn]"));
      const mvpPanels = Array.from(mvpContainer.querySelectorAll("[data-mvp-tab-panel]"));
      mvpBtns.forEach((btn) => {
        btn.addEventListener("click", () => {
          const chosen = btn.getAttribute("data-mvp-tab-btn");
          mvpBtns.forEach((b) => {
            const active = b === btn;
            b.classList.toggle("is-active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
          });
          mvpPanels.forEach((p) => {
            p.hidden = p.getAttribute("data-mvp-tab-panel") !== chosen;
          });
        });
      });
    }

    // 10f-2. Execution Roadmap Graph / Timeline toggle & interactive Node Inspector
    const roadmapShell = p3Workspace.querySelector("[data-p3-roadmap-shell]");
    if (roadmapShell) {
      const rmBtns = Array.from(roadmapShell.querySelectorAll("[data-roadmap-view-btn]"));
      const rmPanels = Array.from(roadmapShell.querySelectorAll("[data-roadmap-panel]"));
      rmBtns.forEach((btn) => {
        btn.addEventListener("click", () => {
          const chosen = btn.getAttribute("data-roadmap-view-btn");
          rmBtns.forEach((b) => {
            const active = b === btn;
            b.classList.toggle("is-active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
          });
          rmPanels.forEach((p) => {
            p.hidden = p.getAttribute("data-roadmap-panel") !== chosen;
          });
        });
      });

      const nodes = Array.from(roadmapShell.querySelectorAll("[data-roadmap-node]"));
      const inspector = roadmapShell.querySelector("[data-roadmap-inspector]");
      const zoomStage = roadmapShell.querySelector("[data-roadmap-zoom-stage]");
      const zoomLabel = roadmapShell.querySelector("[data-rm-zoom-label]");
      if (zoomStage instanceof HTMLElement) {
        let rmScale = 1;
        const applyZoom = (nextScale) => {
          rmScale = Math.min(1.25, Math.max(0.7, Math.round(nextScale * 100) / 100));
          zoomStage.style.transform = `scale(${rmScale})`;
          if (zoomLabel) zoomLabel.textContent = `${Math.round(rmScale * 100)}%`;
        };
        roadmapShell.querySelectorAll("[data-rm-zoom]").forEach((zBtn) => {
          zBtn.addEventListener("click", () => {
            const action = zBtn.getAttribute("data-rm-zoom");
            if (action === "in") applyZoom(rmScale + 0.1);
            else if (action === "out") applyZoom(rmScale - 0.1);
            else applyZoom(1);
          });
        });
      }

      if (nodes.length && inspector) {
        const idxInput = inspector.querySelector("[data-inspector-index-input]");
        const targetInput = inspector.querySelector("[data-inspector-target-input]");
        const statusInput = inspector.querySelector("[data-inspector-status-input]");
        const priorityInput = inspector.querySelector("[data-inspector-priority-input]");

        const setInspector = (nodeEl) => {
          nodes.forEach((n) => {
            const sel = n === nodeEl;
            n.classList.toggle("is-selected", sel);
            n.setAttribute("aria-pressed", sel ? "true" : "false");
          });
          const fields = {
            "[data-inspector-title]": nodeEl.getAttribute("data-node-title") || "",
            "[data-inspector-status]": nodeEl.getAttribute("data-node-status") || "",
            "[data-inspector-owner]": nodeEl.getAttribute("data-node-owner") || "",
            "[data-inspector-target]": nodeEl.getAttribute("data-node-target") || "",
            "[data-inspector-priority]": nodeEl.getAttribute("data-node-priority") || "",
            "[data-inspector-depends]": nodeEl.getAttribute("data-node-depends") || "",
            "[data-inspector-summary]": nodeEl.getAttribute("data-node-summary") || "",
          };
          Object.entries(fields).forEach(([sel, val]) => {
            const target = inspector.querySelector(sel);
            if (target) target.textContent = val;
          });
          if (idxInput instanceof HTMLInputElement) idxInput.value = nodeEl.getAttribute("data-node-index") || "0";
          if (targetInput instanceof HTMLInputElement) targetInput.value = nodeEl.getAttribute("data-node-target") || "";
          if (statusInput instanceof HTMLSelectElement) statusInput.value = nodeEl.getAttribute("data-node-status") || "Planned";
          if (priorityInput instanceof HTMLSelectElement) priorityInput.value = nodeEl.getAttribute("data-node-priority") || "Medium";
        };
        nodes.forEach((node) => {
          node.addEventListener("click", () => setInspector(node));
        });
      }
    }

    // 10f-3. Persistent Markdown-in-place actions for Modules 02, 03, 04, 06, 07
    const submitMarkdownTransform = (transformFn) => {
      const form = p3Workspace.querySelector("[data-p3-editor-form]");
      const ta = p3Workspace.querySelector("[data-p3-markdown-editor]");
      if (!(form instanceof HTMLFormElement) || !(ta instanceof HTMLTextAreaElement)) return;
      const nextMd = transformFn(ta.value);
      if (typeof nextMd !== "string") return;
      ta.value = nextMd;
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      window.setTimeout(() => {
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
        } else {
          form.submit();
        }
      }, 10);
    };

    const appendUnderHeading = (mdText, headingRegex, headingTitle, lineToAppend) => {
      const lines = mdText.replace(/\r\n/g, "\n").split("\n");
      const hIdx = lines.findIndex((ln) => headingRegex.test(ln.trim()));
      if (hIdx === -1) {
        const trimmed = mdText.trimEnd();
        return `${trimmed}${trimmed ? "\n\n" : ""}${headingTitle}\n${lineToAppend}\n`;
      }
      let insertAt = lines.length;
      for (let i = hIdx + 1; i < lines.length; i += 1) {
        if (/^#{1,4}\s+/.test(lines[i].trim())) {
          insertAt = i;
          break;
        }
      }
      while (insertAt > hIdx + 1 && !lines[insertAt - 1].trim()) {
        insertAt -= 1;
      }
      lines.splice(insertAt, 0, lineToAppend);
      return lines.join("\n");
    };

    p3Workspace.querySelectorAll("[data-p3-toggle-box]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const boxId = btn.getAttribute("data-p3-toggle-box");
        const box = boxId ? document.getElementById(boxId) : null;
        if (!(box instanceof HTMLElement)) return;
        box.hidden = !box.hidden;
        if (!box.hidden) {
          const firstField = box.querySelector("input, textarea, select");
          if (firstField instanceof HTMLElement) firstField.focus();
        }
      });
    });

    p3Workspace.querySelectorAll("[data-p3-print-view]").forEach((btn) => {
      btn.addEventListener("click", () => window.print());
    });

    p3Workspace.querySelectorAll("[data-p3-export-csv]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const table = document.getElementById("p3-competitor-table");
        if (!(table instanceof HTMLTableElement)) return;
        const rows = Array.from(table.querySelectorAll("tr")).map((tr) =>
          Array.from(tr.querySelectorAll("th, td"))
            .map((cell) => `"${(cell.textContent || "").trim().replace(/"/g, '""')}"`)
            .join(",")
        );
        const blob = new Blob([rows.join("\n")], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = btn.getAttribute("data-csv-filename") || "competitors.csv";
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
      });
    });

    const addCompForm = p3Workspace.querySelector("[data-p3-add-competitor-form]");
    if (addCompForm instanceof HTMLFormElement) {
      addCompForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const nameEl = document.getElementById("p3-comp-name");
        const notesEl = document.getElementById("p3-comp-notes");
        const compName = nameEl instanceof HTMLInputElement ? nameEl.value.trim().replace(/\|/g, "/") : "";
        const compNotes = notesEl instanceof HTMLInputElement ? notesEl.value.trim().replace(/\|/g, "/") : "";
        if (!compName || !compNotes) return;
        const isColMatrix = addCompForm.getAttribute("data-is-col-matrix") === "true";

        submitMarkdownTransform((md) => {
          const lines = md.replace(/\r\n/g, "\n").split("\n");
          const tblStart = lines.findIndex((ln) => ln.trim().startsWith("|"));
          if (tblStart !== -1 && lines[tblStart + 1] && lines[tblStart + 1].includes("---")) {
            let tblEnd = tblStart + 2;
            while (tblEnd < lines.length && lines[tblEnd].trim().startsWith("|")) tblEnd += 1;
            if (isColMatrix) {
              const appendCol = (lineStr, cellText) => {
                const trimmed = lineStr.trimEnd();
                return trimmed.endsWith("|") ? `${trimmed} ${cellText} |` : `${trimmed} | ${cellText} |`;
              };
              lines[tblStart] = appendCol(lines[tblStart], compName);
              lines[tblStart + 1] = appendCol(lines[tblStart + 1], "---");
              for (let r = tblStart + 2; r < tblEnd; r += 1) {
                const cellVal = r === tblStart + 2 ? compNotes : "To compare";
                lines[r] = appendCol(lines[r], cellVal);
              }
              return lines.join("\n");
            }
            lines.splice(tblEnd, 0, `| ${compName} | ${compNotes} | Pending verification |`);
            return lines.join("\n");
          }
          return appendUnderHeading(
            md,
            /^#{2,4}\s*Competitor/i,
            "### Competitor Comparison Matrix",
            `| Alternative | Summary | Notes |\n| --- | --- | --- |\n| ${compName} | ${compNotes} | Pending comparison |`
          );
        });
      });
    }

    const logInterviewForm = p3Workspace.querySelector("[data-p3-log-interview-form]");
    if (logInterviewForm instanceof HTMLFormElement) {
      logInterviewForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const labelEl = document.getElementById("p3-int-label");
        const sumEl = document.getElementById("p3-int-summary");
        const label = labelEl instanceof HTMLInputElement ? labelEl.value.trim() : "";
        const summary = sumEl instanceof HTMLTextAreaElement ? sumEl.value.trim().replace(/\n+/g, " ") : "";
        if (!label || !summary) return;
        submitMarkdownTransform((md) =>
          appendUnderHeading(md, /^#{2,4}\s*Findings/i, "### Findings (Anonymized)", `- **${label}:** ${summary}`)
        );
      });
    }

    const saveMilestoneForm = p3Workspace.querySelector("[data-p3-save-milestone-form]");
    if (saveMilestoneForm instanceof HTMLFormElement) {
      saveMilestoneForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const idxInput = saveMilestoneForm.querySelector("[data-inspector-index-input]");
        const targetInput = saveMilestoneForm.querySelector("[data-inspector-target-input]");
        const statusInput = saveMilestoneForm.querySelector("[data-inspector-status-input]");
        const priorityInput = saveMilestoneForm.querySelector("[data-inspector-priority-input]");
        const targetIdx = idxInput instanceof HTMLInputElement ? Number(idxInput.value || "0") : 0;
        const nextTarget = targetInput instanceof HTMLInputElement ? targetInput.value.trim().replace(/\|/g, "/") : "";
        const nextStatus = statusInput instanceof HTMLSelectElement ? statusInput.value : "Planned";
        const nextPriority = priorityInput instanceof HTMLSelectElement ? priorityInput.value : "Medium";

        submitMarkdownTransform((md) => {
          const lines = md.replace(/\r\n/g, "\n").split("\n");
          let seen = 0;
          for (let i = 0; i < lines.length; i += 1) {
            const m = lines[i].match(/^(\s*[-*]\s+)\[([ xX])\](\s+.*)$/);
            if (!m) continue;
            if (seen === targetIdx) {
              const mark = nextStatus === "Completed" ? "x" : " ";
              let body = m[3];
              if (nextTarget) {
                body = /\|\s*Target:/i.test(body)
                  ? body.replace(/\|\s*Target:[^|]*/i, `| Target: ${nextTarget} `)
                  : `${body.trimEnd()} | Target: ${nextTarget}`;
              }
              if (nextPriority) {
                body = /\|\s*Priority:/i.test(body)
                  ? body.replace(/\|\s*Priority:[^|]*/i, `| Priority: ${nextPriority} `)
                  : `${body.trimEnd()} | Priority: ${nextPriority}`;
              }
              lines[i] = `${m[1]}[${mark}]${body.replace(/\s+\|\s*/g, " | ").replace(/\s+$/g, "")}`;
              break;
            }
            seen += 1;
          }
          return lines.join("\n");
        });
      });
    }

    p3Workspace.querySelectorAll("[data-p3-checklist-toggle]").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (!(cb instanceof HTMLInputElement)) return;
        const targetIdx = Number(cb.getAttribute("data-p3-checklist-toggle") || "-1");
        if (targetIdx < 0) return;
        const shouldCheck = cb.checked;
        submitMarkdownTransform((md) => {
          const lines = md.replace(/\r\n/g, "\n").split("\n");
          let seen = 0;
          for (let i = 0; i < lines.length; i += 1) {
            const m = lines[i].match(/^(\s*[-*]\s+)\[([ xX])\](\s+.*)$/);
            if (!m) continue;
            if (seen === targetIdx) {
              lines[i] = `${m[1]}[${shouldCheck ? "x" : " "}]${m[3]}`;
              break;
            }
            seen += 1;
          }
          return lines.join("\n");
        });
      });
    });

    const addTaskForm = p3Workspace.querySelector("[data-p3-add-task-form]");
    if (addTaskForm instanceof HTMLFormElement) {
      addTaskForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const inputEl = document.getElementById("p3-new-task-input");
        const taskText = inputEl instanceof HTMLInputElement ? inputEl.value.trim() : "";
        if (!taskText) return;
        submitMarkdownTransform((md) =>
          appendUnderHeading(md, /^#{2,4}\s*Launch Checklist/i, "### Launch Checklist", `- [ ] ${taskText}`)
        );
      });
    }

    const addChannelForm = p3Workspace.querySelector("[data-p3-add-channel-form]");
    if (addChannelForm instanceof HTMLFormElement) {
      addChannelForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const nameEl = addChannelForm.querySelector("[data-ch-name]");
        const actionEl = addChannelForm.querySelector("[data-ch-action]");
        const metricEl = addChannelForm.querySelector("[data-ch-metric]");
        const cName = nameEl instanceof HTMLInputElement ? nameEl.value.trim().replace(/\|/g, "/") : "";
        const cAction = actionEl instanceof HTMLInputElement ? actionEl.value.trim().replace(/\|/g, "/") : "";
        const cMetric = metricEl instanceof HTMLInputElement ? metricEl.value.trim().replace(/\|/g, "/") : "";
        if (!cName || !cAction || !cMetric) return;
        submitMarkdownTransform((md) =>
          appendUnderHeading(
            md,
            /^#{2,4}\s*Acquisition Channels/i,
            "### Acquisition Channels",
            `| ${cName} | ${cAction} | ${cMetric} |`
          )
        );
      });
    }

    // 10f. Customer Interviews subtabs
    const intContainer = p3Workspace.querySelector("[data-p3-interview-tabs]");
    if (intContainer) {
      const subBtns = Array.from(intContainer.querySelectorAll("[data-subtab-btn]"));
      const subPanels = Array.from(intContainer.querySelectorAll("[data-subtab-panel]"));
      subBtns.forEach((btn) => {
        btn.addEventListener("click", () => {
          const chosen = btn.getAttribute("data-subtab-btn");
          subBtns.forEach((b) => {
            const active = b === btn;
            b.classList.toggle("is-active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
          });
          subPanels.forEach((p) => {
            p.classList.toggle("is-subtab-hidden", p.getAttribute("data-subtab-panel") !== chosen);
          });
        });
      });
    }

    // 10g. Market Reach & Pilot Budget non-destructive calculators
    const marketCalc = p3Workspace.querySelector("[data-p3-market-calc]");
    if (marketCalc) {
      const poolEl = marketCalc.querySelector("[data-market-pool]");
      const pctEl = marketCalc.querySelector("[data-market-pct]");
      const outEl = marketCalc.querySelector("[data-market-output]");
      const updateMarket = () => {
        const pool = Math.max(0, Number(poolEl && poolEl.value) || 0);
        const pct = Math.min(100, Math.max(0, Number(pctEl && pctEl.value) || 0));
        if (outEl) outEl.textContent = Math.round((pool * pct) / 100).toLocaleString();
      };
      if (poolEl) poolEl.addEventListener("input", updateMarket);
      if (pctEl) pctEl.addEventListener("input", updateMarket);
      updateMarket();
    }

    const budgetCalc = p3Workspace.querySelector("[data-p3-budget-calc]");
    if (budgetCalc) {
      const infraEl = budgetCalc.querySelector("[data-budget-infra]");
      const matEl = budgetCalc.querySelector("[data-budget-materials]");
      const monEl = budgetCalc.querySelector("[data-budget-months]");
      const totEl = budgetCalc.querySelector("[data-budget-total]");
      const currency = (totEl && totEl.getAttribute("data-budget-currency")) || "$";
      const updateBudget = () => {
        const infra = Math.max(0, Number(infraEl && infraEl.value) || 0);
        const mat = Math.max(0, Number(matEl && matEl.value) || 0);
        const months = Math.max(1, Number(monEl && monEl.value) || 1);
        const total = infra * months + mat;
        if (totEl) totEl.textContent = `${currency}${Math.round(total).toLocaleString()}`;
      };
      [infraEl, matEl, monEl].forEach((el) => el && el.addEventListener("input", updateBudget));
      updateBudget();
    }
  }

  const errorBanner = document.querySelector("[data-autofocus-error='true']");
  if (errorBanner instanceof HTMLElement) {
    errorBanner.focus({ preventScroll: false });
  }
})();
