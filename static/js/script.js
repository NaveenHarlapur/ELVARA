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
