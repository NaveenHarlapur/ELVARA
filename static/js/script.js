/**
 * ELVARA — Phase 1 Frontend Interactions
 * Minimal, accessible, dependency-free behavior:
 *  - Sticky header scrolled elevation
 *  - Active navigation link tracking by section
 *  - Connected Return Journey interactive stage selector
 *  - Accessible mobile navigation drawer
 *  - Accessible Phase 1 preview dialogs for "Start a Return" and "Login"
 */

(function () {
  "use strict";

  const header = document.getElementById("site-header");
  const navToggle = document.querySelector("[data-nav-toggle]");
  const mobileMenu = document.getElementById("mobile-menu");
  const mobileLinks = document.querySelectorAll("[data-mobile-link]");
  const navLinks = document.querySelectorAll("[data-nav-link]");
  const modalTriggers = document.querySelectorAll("[data-open-modal]");

  let activeModal = null;
  let lastFocusedElement = null;

  /* 1. Sticky Header Scroll State */
  function updateHeaderState() {
    if (!header) return;
    header.classList.toggle("is-scrolled", window.scrollY > 12);
  }

  updateHeaderState();
  window.addEventListener("scroll", updateHeaderState, { passive: true });

  /* 2. Mobile Navigation Drawer */
  function setMobileMenuOpen(isOpen) {
    if (!navToggle || !mobileMenu) return;
    navToggle.setAttribute("aria-expanded", String(isOpen));
    mobileMenu.hidden = !isOpen;
  }

  if (navToggle && mobileMenu) {
    navToggle.addEventListener("click", function () {
      const expanded = navToggle.getAttribute("aria-expanded") === "true";
      setMobileMenuOpen(!expanded);
    });

    mobileLinks.forEach(function (link) {
      link.addEventListener("click", function () {
        setMobileMenuOpen(false);
      });
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth > 760) {
        setMobileMenuOpen(false);
      }
    });
  }

  /* 3. Active Section Highlighting in Primary Nav */
  const trackedSections = Array.from(document.querySelectorAll("main section[id]"))
    .filter(function (section) {
      return ["home", "problem", "how-it-works", "about"].includes(section.id);
    });

  if (trackedSections.length > 0 && "IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          const id = entry.target.id;
          navLinks.forEach(function (link) {
            const href = link.getAttribute("href") || "";
            link.classList.toggle("is-active", href.endsWith("#" + id));
          });
        });
      },
      {
        rootMargin: "-28% 0px -55% 0px",
        threshold: 0,
      }
    );

    trackedSections.forEach(function (section) {
      observer.observe(section);
    });
  }

  /* 4. Connected Return Journey Interactive Stage Selector */
  const JOURNEY_COPY = {
    "01": {
      status: "Stage 01 · Capture",
      caption:
        "<strong>Step 01 — Capture:</strong> Frame the outer medicine box or blister foil clearly to surface printed name, strength, and batch labels.",
    },
    "02": {
      status: "Stage 02 · Verify",
      caption:
        "<strong>Step 02 — Verify:</strong> Confirm the printed batch number and EXP date directly against your physical packaging before moving ahead.",
    },
    "03": {
      status: "Stage 03 · Docket",
      caption:
        "<strong>Step 03 — Submit:</strong> Once manually confirmed, your entry forms a structured return docket ready for authorized safe disposal.",
    },
  };

  const journeySteps = document.querySelectorAll("[data-journey-step]");
  const stepButtons = document.querySelectorAll("[data-step-btn]");
  const previewCaption = document.getElementById("preview-caption");
  const previewStatus = document.getElementById("preview-status-tag");

  function setActiveStep(stepNum) {
    const info = JOURNEY_COPY[stepNum];
    if (!info) return;

    journeySteps.forEach(function (item) {
      item.classList.toggle("is-active", item.getAttribute("data-journey-step") === stepNum);
    });

    stepButtons.forEach(function (btn) {
      btn.setAttribute("aria-pressed", String(btn.getAttribute("data-step-btn") === stepNum));
      if (btn.classList.contains("stage-pill")) {
        btn.classList.toggle("is-active", btn.getAttribute("data-step-btn") === stepNum);
      }
    });

    if (previewStatus) {
      previewStatus.textContent = info.status;
    }

    if (previewCaption) {
      previewCaption.style.opacity = "0.25";
      window.setTimeout(function () {
        previewCaption.innerHTML = info.caption;
        previewCaption.style.opacity = "1";
      }, 90);
    }
  }

  stepButtons.forEach(function (btn) {
    const stepNum = btn.getAttribute("data-step-btn");
    btn.addEventListener("click", function () {
      setActiveStep(stepNum);
    });
  });

  /* 5. Accessible Phase 1 Preview Modals */
  function openModal(modalId) {
    const modal = document.getElementById(modalId);
    if (!modal) return;

    if (activeModal && activeModal !== modal) {
      closeModal(activeModal, false);
    }

    lastFocusedElement = document.activeElement;
    activeModal = modal;
    modal.hidden = false;
    document.body.classList.add("has-modal");
    setMobileMenuOpen(false);

    const closeBtn = modal.querySelector(".modal__close") || modal.querySelector("button, a");
    if (closeBtn) {
      closeBtn.focus();
    }
  }

  function closeModal(modal, restoreFocus) {
    if (!modal) return;
    modal.hidden = true;
    document.body.classList.remove("has-modal");
    activeModal = null;

    if (restoreFocus !== false && lastFocusedElement && typeof lastFocusedElement.focus === "function") {
      lastFocusedElement.focus();
      lastFocusedElement = null;
    }
  }

  modalTriggers.forEach(function (trigger) {
    trigger.addEventListener("click", function () {
      const targetId = trigger.getAttribute("data-open-modal");
      if (targetId) openModal(targetId);
    });
  });

  document.querySelectorAll(".modal").forEach(function (modal) {
    modal.querySelectorAll("[data-close-modal]").forEach(function (closer) {
      closer.addEventListener("click", function () {
        closeModal(modal, true);
      });
    });
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (activeModal) {
        closeModal(activeModal, true);
      } else if (navToggle && navToggle.getAttribute("aria-expanded") === "true") {
        setMobileMenuOpen(false);
        navToggle.focus();
      }
    }
  });
})();

/* ==========================================================================
   Phase 2: Password Visibility Toggle & Flash Banner Dismissal
   ========================================================================== */
(function () {
  "use strict";

  document.querySelectorAll("[data-toggle-password]").forEach(function (button) {
    button.addEventListener("click", function () {
      const targetId = button.getAttribute("data-toggle-password");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;

      const isHidden = input.type === "password";
      input.type = isHidden ? "text" : "password";
      button.textContent = isHidden ? "Hide" : "Show";
      button.setAttribute("aria-pressed", String(isHidden));
      button.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
    });
  });

  document.querySelectorAll("[data-dismiss-flash]").forEach(function (button) {
    button.addEventListener("click", function () {
      const banner = button.closest(".flash-banner");
      if (banner) {
        banner.remove();
      }
    });
  });
})();

/* ==========================================================================
   Phase 4: Packaging Image Upload Preview & Drag-and-Drop
   ========================================================================== */
(function () {
  "use strict";

  const uploadZone = document.querySelector("[data-upload-zone]");
  const fileInput = document.querySelector("[data-image-input]");
  const placeholder = document.querySelector("[data-upload-placeholder]");
  const preview = document.querySelector("[data-upload-preview]");
  const previewImg = document.querySelector("[data-preview-img]");
  const previewName = document.querySelector("[data-preview-name]");
  const previewSize = document.querySelector("[data-preview-size]");
  const clearBtn = document.querySelector("[data-clear-image]");

  if (!uploadZone || !fileInput) return;

  function formatBytes(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function resetPreview() {
    fileInput.value = "";
    if (previewImg) previewImg.removeAttribute("src");
    if (preview) preview.hidden = true;
    if (placeholder) placeholder.hidden = false;
  }

  function showPreview(file) {
    if (!file || !file.type.startsWith("image/")) {
      resetPreview();
      return;
    }
    const reader = new FileReader();
    reader.onload = function (event) {
      if (previewImg && event.target) {
        previewImg.src = String(event.target.result);
      }
      if (previewName) previewName.textContent = file.name;
      if (previewSize) previewSize.textContent = formatBytes(file.size);
      if (placeholder) placeholder.hidden = true;
      if (preview) preview.hidden = false;
    };
    reader.readAsDataURL(file);
  }

  fileInput.addEventListener("change", function () {
    const file = fileInput.files && fileInput.files[0];
    if (file) {
      showPreview(file);
    } else {
      resetPreview();
    }
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      resetPreview();
    });
  }

  ["dragenter", "dragover"].forEach(function (evtName) {
    uploadZone.addEventListener(evtName, function () {
      uploadZone.classList.add("is-dragover");
    });
  });

  ["dragleave", "drop"].forEach(function (evtName) {
    uploadZone.addEventListener(evtName, function () {
      uploadZone.classList.remove("is-dragover");
    });
  });
})();

/* ==========================================================================
   Phase 5: OCR Scanner Upload Preview, Drag-and-Drop & JSON Fetch Workflow
   ========================================================================== */
(function () {
  "use strict";

  const form = document.querySelector("[data-ocr-form]");
  const dropzone = document.querySelector("[data-ocr-dropzone]");
  const input = document.querySelector("[data-ocr-input]");
  const placeholder = document.querySelector("[data-ocr-placeholder]");
  const preview = document.querySelector("[data-ocr-preview]");
  const previewImg = document.querySelector("[data-ocr-preview-img]");
  const previewName = document.querySelector("[data-ocr-preview-name]");
  const previewSize = document.querySelector("[data-ocr-preview-size]");
  const replaceBtn = document.querySelector("[data-ocr-replace]");
  const clearBtn = document.querySelector("[data-ocr-clear]");
  const progress = document.querySelector("[data-ocr-progress]");
  const submitBtn = document.querySelector("[data-ocr-submit]");

  const errorBox = document.querySelector("[data-ocr-error]");
  const errorList = document.querySelector("[data-ocr-error-list]");
  const statusBox = document.querySelector("[data-ocr-status]");

  const resultsCard = document.querySelector("[data-ocr-results]");
  const confBadge = document.querySelector("[data-ocr-conf-badge]");
  const meter = document.querySelector("[data-ocr-meter]");
  const meterBar = document.querySelector("[data-ocr-meter-bar]");
  const warningsWrap = document.querySelector("[data-ocr-warnings]");
  const warningsList = document.querySelector("[data-ocr-warnings-list]");
  const fieldName = document.querySelector("[data-ocr-field-name]");
  const fieldExpiry = document.querySelector("[data-ocr-field-expiry]");
  const fieldMfg = document.querySelector("[data-ocr-field-mfg]");
  const fieldBatch = document.querySelector("[data-ocr-field-batch]");
  const expiryHint = document.querySelector("[data-ocr-expiry-hint]");
  const mfgHint = document.querySelector("[data-ocr-mfg-hint]");
  const rawWrap = document.querySelector("[data-ocr-raw-wrap]");
  const rawSummary = document.querySelector("[data-ocr-raw-summary]");
  const rawPre = document.querySelector("[data-ocr-raw-pre]");

  if (!form || !dropzone || !input) return;

  const ALLOWED_EXT_RE = /\.(jpe?g|png)$/i;
  const ALLOWED_MIMES = new Set(["image/jpeg", "image/pjpeg", "image/png", "image/x-png"]);
  const MAX_BYTES = 5 * 1024 * 1024;
  const DEFAULT_BTN_HTML = submitBtn ? submitBtn.innerHTML : "Scan Medicine";

  function formatBytes(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function isSupportedImageFile(file) {
    if (!file) return false;
    // Allow fallback by file extension because Windows sometimes reports empty file.type.
    const mimeOk = !file.type || ALLOWED_MIMES.has(file.type.toLowerCase());
    const extOk = ALLOWED_EXT_RE.test(file.name || "");
    return extOk && mimeOk;
  }

  function showError(message) {
    if (statusBox) statusBox.hidden = true;
    if (errorBox && errorList) {
      errorList.innerHTML = "";
      const li = document.createElement("li");
      li.textContent = message;
      errorList.appendChild(li);
      errorBox.hidden = false;
      errorBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function clearMessages() {
    if (errorBox) errorBox.hidden = true;
    if (errorList) errorList.innerHTML = "";
    if (statusBox) {
      statusBox.hidden = true;
      statusBox.textContent = "";
    }
  }

  function showStatus(message, isWarning) {
    if (!statusBox) return;
    statusBox.innerHTML = "";
    const strong = document.createElement("strong");
    strong.textContent = isWarning ? "Scan finished with notes" : "Scan complete";
    const span = document.createElement("span");
    span.textContent = message;
    statusBox.appendChild(strong);
    statusBox.appendChild(span);
    statusBox.hidden = false;
  }

  function resetOcrPreview() {
    input.value = "";
    if (previewImg) previewImg.removeAttribute("src");
    if (preview) preview.hidden = true;
    if (placeholder) placeholder.hidden = false;
  }

  function showOcrPreview(file) {
    if (!isSupportedImageFile(file)) {
      resetOcrPreview();
      showError("Unsupported file type. Please select a JPG, JPEG, or PNG packaging image.");
      return;
    }
    if (file.size > MAX_BYTES) {
      resetOcrPreview();
      showError("Image size must be 5 MB or smaller.");
      return;
    }

    clearMessages();
    const reader = new FileReader();
    reader.onload = function (event) {
      if (previewImg && event.target) {
        previewImg.src = String(event.target.result);
      }
      if (previewName) previewName.textContent = file.name;
      if (previewSize) previewSize.textContent = formatBytes(file.size);
      if (placeholder) placeholder.hidden = true;
      if (preview) preview.hidden = false;
    };
    reader.readAsDataURL(file);
  }

  function populateResults(result) {
    if (!resultsCard || !result) return;

    if (fieldName) fieldName.value = result.medicine_name || "";
    if (fieldExpiry) fieldExpiry.value = result.expiry_date || "";
    if (fieldMfg) fieldMfg.value = result.mfg_date || "";
    if (fieldBatch) fieldBatch.value = result.batch_number || "";

    if (expiryHint) {
      expiryHint.textContent = result.expiry_date_display
        ? "Detected label: " + result.expiry_date_display
        : "Left blank if not confidently found — enter manually.";
    }
    if (mfgHint) {
      mfgHint.textContent = result.mfg_date_display
        ? "Detected MFG: " + result.mfg_date_display
        : "Optional — kept strictly separate from Expiry Date.";
    }

    if (confBadge) {
      if (result.confidence !== null && result.confidence !== undefined) {
        const label = result.quality_label || "Low";
        confBadge.className = "ocr-conf-badge ocr-conf-badge--" + label.toLowerCase();
        confBadge.textContent = label + " Confidence · " + Math.round(Number(result.confidence)) + "%";
      } else {
        confBadge.className = "ocr-conf-badge ocr-conf-badge--manual";
        confBadge.textContent = "Manual Entry";
      }
    }

    if (meter && meterBar) {
      if (result.confidence !== null && result.confidence !== undefined) {
        meter.hidden = false;
        meterBar.style.width = Math.max(0, Math.min(100, Number(result.confidence))) + "%";
      } else {
        meter.hidden = true;
      }
    }

    if (warningsWrap && warningsList) {
      warningsList.innerHTML = "";
      const notes = Array.isArray(result.warnings) ? result.warnings : [];
      if (notes.length > 0) {
        notes.forEach(function (note) {
          const li = document.createElement("li");
          li.textContent = note;
          warningsList.appendChild(li);
        });
        warningsWrap.hidden = false;
      } else {
        warningsWrap.hidden = true;
      }
    }

    if (rawWrap && rawPre && rawSummary) {
      const raw = result.raw_text || "";
      if (raw.trim()) {
        const lineCount = raw.split(/\r?\n/).length;
        rawSummary.textContent = "View raw OCR text (" + lineCount + " lines)";
        rawPre.textContent = raw;
        rawWrap.hidden = false;
        rawWrap.open = false;
      } else {
        rawPre.textContent = "";
        rawWrap.hidden = true;
      }
    }

    resultsCard.hidden = false;
    resultsCard.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  input.addEventListener("change", function () {
    const file = input.files && input.files[0];
    if (file) {
      showOcrPreview(file);
    } else {
      resetOcrPreview();
    }
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      resetOcrPreview();
      clearMessages();
    });
  }

  if (replaceBtn) {
    replaceBtn.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      input.click();
    });
  }

  ["dragenter", "dragover"].forEach(function (evtName) {
    dropzone.addEventListener(evtName, function (event) {
      event.preventDefault();
      dropzone.classList.add("is-dragover");
    });
  });

  dropzone.addEventListener("dragleave", function () {
    dropzone.classList.remove("is-dragover");
  });

  dropzone.addEventListener("drop", function (event) {
    event.preventDefault();
    dropzone.classList.remove("is-dragover");
    const files = event.dataTransfer && event.dataTransfer.files;
    if (!files || !files.length) return;
    try {
      const dt = new DataTransfer();
      dt.items.add(files[0]);
      input.files = dt.files;
    } catch (err) {
      console.warn("DataTransfer unavailable; falling back to native drop.", err);
    }
    showOcrPreview(files[0]);
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    clearMessages();

    const file = input.files && input.files[0];
    if (!file) {
      showError("Please choose a JPG, JPEG, or PNG medicine packaging image before clicking Scan Medicine.");
      return;
    }
    if (!isSupportedImageFile(file)) {
      showError("Only JPG, JPEG, and PNG images are accepted for OCR scanning.");
      return;
    }
    if (file.size > MAX_BYTES) {
      showError("Image size must be 5 MB or smaller.");
      return;
    }

    const csrfInput = form.querySelector('input[name="csrf_token"]');
    const formData = new FormData();
    if (csrfInput) {
      formData.append("csrf_token", csrfInput.value);
    }
    formData.append("ocr_image", file);

    if (progress) progress.hidden = false;
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Scanning…";
    }

    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: formData,
        headers: {
          "Accept": "application/json",
          "X-Requested-With": "XMLHttpRequest",
        },
        credentials: "same-origin",
      });

      const contentType = response.headers.get("content-type") || "";
      let payload = null;
      if (contentType.includes("application/json")) {
        payload = await response.json();
      } else {
        const text = await response.text();
        console.error("Unexpected non-JSON OCR response:", response.status, text.slice(0, 300));
        showError("Unexpected server response (HTTP " + response.status + "). Please refresh the page and check Flask terminal logs.");
        return;
      }

      if (!response.ok || !payload.ok) {
        const message = (payload && payload.error) || ("OCR scan failed (HTTP " + response.status + ").");
        console.error("OCR scan failed:", response.status, payload);
        showError(message);
        if (response.status === 503 || response.status === 422) {
          populateResults({
            medicine_name: "",
            expiry_date: "",
            mfg_date: "",
            batch_number: "",
            raw_text: "",
            confidence: null,
            quality_label: "Manual Entry",
            warnings: [message],
          });
        }
        return;
      }

      showStatus(payload.message || "Scan complete.", payload.level === "warning");
      populateResults(payload.result);
    } catch (err) {
      console.error("OCR network/request error:", err);
      showError("Could not reach the OCR server. Make sure Flask is running and try again.");
    } finally {
      if (progress) progress.hidden = true;
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = DEFAULT_BTN_HTML;
      }
    }
  });
})();

/* ==========================================================================
   Step 6: Admin Mobile Sidebar Drawer & Live Overview Refresh
   ========================================================================== */
(function () {
  "use strict";

  const sidebar = document.getElementById("admin-sidebar");
  const openBtn = document.querySelector("[data-admin-nav-open]");
  const closeBtn = document.querySelector("[data-admin-nav-close]");
  const backdrop = document.querySelector("[data-admin-backdrop]");

  if (sidebar && openBtn) {
    function setSidebarOpen(open) {
      sidebar.classList.toggle("is-open", open);
      openBtn.setAttribute("aria-expanded", String(open));
      if (backdrop) backdrop.hidden = !open;
    }

    openBtn.addEventListener("click", function () {
      setSidebarOpen(!sidebar.classList.contains("is-open"));
    });
    if (closeBtn) {
      closeBtn.addEventListener("click", function () {
        setSidebarOpen(false);
      });
    }
    if (backdrop) {
      backdrop.addEventListener("click", function () {
        setSidebarOpen(false);
      });
    }
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
        setSidebarOpen(false);
      }
    });
  }

  const root = document.querySelector("[data-admin-dashboard]");
  if (!root) return;

  // Refresh button lives in the top header bar (outside [data-admin-dashboard])
  const refreshBtn = document.querySelector("[data-admin-refresh]");
  const retryBtn = root.querySelector("[data-admin-retry]");
  const loadingBox = root.querySelector("[data-admin-loading]");
  const errorBox = root.querySelector("[data-admin-error]");
  const errorMsg = root.querySelector("[data-admin-error-msg]");
  const kpiGrid = root.querySelector("[data-admin-kpis]");
  const syncDot = root.querySelector("[data-admin-sync-dot]");
  const syncLabel = root.querySelector("[data-admin-sync-label]");
  const refreshedEl = root.querySelector("[data-admin-refreshed]");
  const unitsEl = root.querySelector("[data-kpi-units]");
  const emptyWrap = root.querySelector("[data-admin-returns-empty]");
  const tableWrap = root.querySelector("[data-admin-returns-table-wrap]");
  const tbody = root.querySelector("[data-admin-returns-tbody]");

  if (!refreshBtn) return;

  const overviewUrl = refreshBtn.getAttribute("data-overview-url");
  if (!overviewUrl) return;

  function setLoading(isLoading) {
    if (loadingBox) loadingBox.hidden = !isLoading;
    if (kpiGrid) kpiGrid.classList.toggle("is-loading", isLoading);
    refreshBtn.disabled = isLoading;
    refreshBtn.textContent = isLoading ? "Refreshing…" : "Refresh Overview";
  }

  function renderOverview(data) {
    const stats = data.return_stats || {};
    ["total", "pending", "approved", "rejected", "collected"].forEach(function (key) {
      const el = root.querySelector('[data-kpi="' + key + '"]');
      if (el && stats[key] !== undefined) {
        el.textContent = String(stats[key]);
      }
    });

    if (unitsEl) {
      const units = Number(data.collected_units || 0);
      unitsEl.textContent = units > 0 ? units + " units disposed" : "Completed handoffs";
    }

    if (syncDot) {
      syncDot.classList.toggle("is-live", Boolean(data.connected));
      syncDot.classList.toggle("is-offline", !data.connected);
    }
    if (syncLabel) {
      syncLabel.textContent = data.connected ? "Supabase Live Sync" : "Supabase Unavailable";
    }
    if (refreshedEl && data.refreshed_at) {
      refreshedEl.textContent = "Last synced: " + data.refreshed_at;
    }

    if (data.error) {
      if (errorMsg) errorMsg.textContent = data.error;
      if (errorBox) errorBox.hidden = false;
    } else if (errorBox) {
      errorBox.hidden = true;
    }

    const rows = Array.isArray(data.recent_returns) ? data.recent_returns : [];
    if (tbody && emptyWrap && tableWrap) {
      tbody.innerHTML = "";
      if (rows.length === 0) {
        emptyWrap.hidden = false;
        tableWrap.hidden = true;
      } else {
        rows.forEach(function (item) {
          const tr = document.createElement("tr");

          const tdMed = document.createElement("td");
          tdMed.className = "cell-strong";
          tdMed.textContent = item.medicine_name || "—";

          const tdCat = document.createElement("td");
          const catTag = document.createElement("span");
          catTag.className = "category-tag";
          catTag.textContent = item.category || "Other";
          tdCat.appendChild(catTag);

          const tdQty = document.createElement("td");
          tdQty.className = "mono-num";
          tdQty.textContent = String(item.quantity ?? "—");

          const tdExp = document.createElement("td");
          tdExp.className = "mono-num";
          tdExp.textContent = item.expiry_date_display || "—";

          const tdBy = document.createElement("td");
          const byName = document.createElement("div");
          byName.textContent = item.submitted_by || "Registered User";
          const byEmail = document.createElement("div");
          byEmail.className = "cell-muted";
          byEmail.textContent = item.submitted_email || "—";
          tdBy.appendChild(byName);
          tdBy.appendChild(byEmail);

          const tdSub = document.createElement("td");
          tdSub.className = "mono-num cell-muted";
          tdSub.textContent = item.created_at_display || "—";

          const tdStatus = document.createElement("td");
          const pill = document.createElement("span");
          const status = item.status || "Pending";
          pill.className = "status-pill status-pill--" + status.toLowerCase();
          pill.textContent = status;
          tdStatus.appendChild(pill);

          const tdAction = document.createElement("td");
          const link = document.createElement("a");
          link.className = "table-link";
          link.href = "/admin/requests/" + encodeURIComponent(item.id || "");
          link.textContent = "Review →";
          tdAction.appendChild(link);

          tr.append(tdMed, tdCat, tdQty, tdExp, tdBy, tdSub, tdStatus, tdAction);
          tbody.appendChild(tr);
        });
        emptyWrap.hidden = true;
        tableWrap.hidden = false;
      }
    }
  }

  async function refreshOverview() {
    setLoading(true);
    try {
      const response = await fetch(overviewUrl, {
        method: "GET",
        headers: { "Accept": "application/json" },
        credentials: "same-origin",
      });
      const payload = await response.json();
      if (!response.ok && !payload.return_stats) {
        if (errorMsg) {
          errorMsg.textContent = payload.error || ("Refresh failed (HTTP " + response.status + ").");
        }
        if (errorBox) errorBox.hidden = false;
        return;
      }
      renderOverview(payload);
    } catch (err) {
      console.error("Admin overview refresh failed:", err);
      if (errorMsg) {
        errorMsg.textContent = "Could not reach the server to refresh overview statistics.";
      }
      if (errorBox) errorBox.hidden = false;
    } finally {
      setLoading(false);
    }
  }

  refreshBtn.addEventListener("click", refreshOverview);
  if (retryBtn) {
    retryBtn.addEventListener("click", refreshOverview);
  }
})();

/* ==========================================================================
   Frontend Form Validation (Auth Forms Only)
   - Validates on blur and on submit using alert() (no new UI components)
   - Does not interfere with OCR, medicine return, logout, or admin actions
   ========================================================================== */
(function () {
  "use strict";

  const NAME_REGEX = /^[A-Za-z][\s\S]*$/;
  const PHONE_REGEX = /^\d{10}$/;
  const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

  const authForms = document.querySelectorAll("form.auth-form");
  if (!authForms.length) return;

  let isHandlingValidation = false;

  function getFieldLabel(field, form) {
    if (field.id) {
      const label = form.querySelector('label[for="' + field.id + '"]');
      if (label && label.textContent) {
        return label.textContent.replace(/\*/g, "").trim();
      }
    }
    if (field.getAttribute("aria-label")) {
      return field.getAttribute("aria-label").trim();
    }
    return field.name ? field.name.replace(/_/g, " ") : "This field";
  }

  function validateField(field, form) {
    const rawValue = field.value || "";
    const value = rawValue.trim();
    const fieldName = (field.name || "").toLowerCase();
    const fieldType = (field.type || "").toLowerCase();

    if (field.hasAttribute("required") && !value) {
      return getFieldLabel(field, form) + " is required.";
    }

    if (!value) {
      return null;
    }

    if (fieldName === "full_name") {
      if (!NAME_REGEX.test(value)) {
        return "Name must start with a letter.";
      }
    } else if (fieldName === "phone" || fieldType === "tel") {
      if (!PHONE_REGEX.test(value)) {
        return "Phone number must contain exactly 10 digits.";
      }
    } else if (fieldName === "email" || fieldType === "email") {
      if (!EMAIL_REGEX.test(value)) {
        return "Please enter a valid email address.";
      }
    }

    return null;
  }

  function showPopupAndFocus(field, message) {
    isHandlingValidation = true;
    try {
      window.alert(message);
    } finally {
      window.setTimeout(function () {
        if (typeof field.focus === "function") {
          field.focus();
        }
        window.setTimeout(function () {
          isHandlingValidation = false;
        }, 0);
      }, 0);
    }
  }

  authForms.forEach(function (form) {
    const fields = Array.from(form.querySelectorAll("input, select, textarea")).filter(function (el) {
      const type = (el.type || "").toLowerCase();
      return type !== "hidden" && type !== "submit" && type !== "button" && !el.disabled;
    });

    let lastAlertedField = null;
    let lastAlertedValue = null;
    let lastAlertedMessage = null;
    let lastAlertTime = 0;

    fields.forEach(function (field) {
      field.addEventListener("input", function () {
        if (lastAlertedField === field) {
          lastAlertedField = null;
          lastAlertedValue = null;
          lastAlertedMessage = null;
        }
      });

      field.addEventListener("blur", function (event) {
        if (isHandlingValidation) return;

        // Avoid duplicate popups when focus moves directly to submit,
        // password toggle, or an external navigation link inside the card.
        const nextTarget = event.relatedTarget;
        if (nextTarget) {
          if (
            nextTarget.type === "submit" ||
            nextTarget.hasAttribute("data-toggle-password") ||
            nextTarget.tagName === "A"
          ) {
            return;
          }
          // Skip if leaving the form completely (e.g., clicking navbar links).
          if (!form.contains(nextTarget)) {
            return;
          }
        } else if (typeof document.hasFocus === "function" && !document.hasFocus()) {
          // Ignore browser tab/window blur.
          return;
        }

        const message = validateField(field, form);
        if (!message) return;

        const now = Date.now();
        if (
          lastAlertedField === field &&
          lastAlertedValue === field.value &&
          lastAlertedMessage === message
        ) {
          return;
        }
        if (now - lastAlertTime < 250) {
          return;
        }

        lastAlertedField = field;
        lastAlertedValue = field.value;
        lastAlertedMessage = message;
        lastAlertTime = now;

        showPopupAndFocus(field, message);
      });
    });

    form.addEventListener("submit", function (event) {
      if (isHandlingValidation) {
        event.preventDefault();
        return;
      }

      for (let i = 0; i < fields.length; i++) {
        const field = fields[i];
        const message = validateField(field, form);
        if (message) {
          event.preventDefault();
          lastAlertedField = field;
          lastAlertedValue = field.value;
          lastAlertedMessage = message;
          lastAlertTime = Date.now();
          showPopupAndFocus(field, message);
          return;
        }
      }
    });
  });
})();
