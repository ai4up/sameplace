/* ==========================================================================
   sameplace — Places UI Controller
   Accessible dialogs + light-dismiss & top-layer exit fallbacks,
   searchable guide tabs (hidden="until-found"), copy-button invoker commands,
   Horizontal / Vertical layout switch, and draggable workspace splitter.
   ========================================================================== */

(function () {
  'use strict';

  const STORAGE_LAYOUT_KEY = 'sameplace.places.layoutMode';
  const STORAGE_SPLIT_H_KEY = 'sameplace.places.splitHorizontalPct';
  const STORAGE_SPLIT_V_KEY = 'sameplace.places.splitVerticalPct';
  const URL_STATE_KEYS = ['view', 'style', 'split'];

  /* ---------- URL Query Param State Sync ---------- */
  function syncStateLinks() {
    const qs = getStateQueryString();
    document.querySelectorAll('a[data-preserve-state]').forEach((link) => {
      const base = link.dataset.baseHref || link.getAttribute('href').split('?')[0];
      link.dataset.baseHref = base;
      link.setAttribute('href', qs ? `${base}?${qs}` : base);
    });
  }

  function getStateQueryString() {
    const current = new URLSearchParams(window.location.search);
    const filtered = new URLSearchParams();
    URL_STATE_KEYS.forEach((k) => {
      const v = current.get(k);
      if (v) filtered.set(k, v);
    });
    return filtered.toString();
  }

  const SameplaceState = {
    getParam(name) {
      return new URLSearchParams(window.location.search).get(name);
    },
    setParams(updates) {
      const url = new URL(window.location.href);
      Object.entries(updates).forEach(([k, v]) => {
        if (!URL_STATE_KEYS.includes(k)) return;
        if (v === null || v === undefined || v === '') url.searchParams.delete(k);
        else url.searchParams.set(k, String(v));
      });
      const nextHref = `${url.pathname}${url.search}${url.hash}`;
      if (nextHref !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
        window.history.replaceState(null, '', nextHref);
      }
      syncStateLinks();
    },
    getQueryString: getStateQueryString,
    withState(rawUrl) {
      const qs = getStateQueryString();
      if (!qs) return rawUrl;
      const sep = rawUrl.includes('?') ? '&' : '?';
      return `${rawUrl}${sep}${qs}`;
    },
  };
  window.SameplaceState = SameplaceState;

  let supportsDisplayTransition;
  function canTransitionDisplay() {
    if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
    if (!window.CSS?.supports?.('transition-behavior', 'allow-discrete') || !document.body) {
      return false;
    }
    const probe = document.createElement('div');
    probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;';
    document.body.appendChild(probe);
    getComputedStyle(probe).display;
    probe.style.display = 'none';
    supportsDisplayTransition = getComputedStyle(probe).display === 'block';
    probe.remove();
    return supportsDisplayTransition;
  }

  function supportsTopLayerExit() {
    return Boolean(window.CSS?.supports?.('overlay', 'auto') && canTransitionDisplay());
  }

  async function closeDialog(dialog) {
    if (!dialog || !dialog.open) return;
    if (!supportsTopLayerExit()) {
      dialog.setAttribute('data-closing', '');
      const animations = dialog.getAnimations({ subtree: true });
      if (animations.length > 0) {
        await Promise.race([
          Promise.allSettled(animations.map((a) => a.finished)),
          new Promise((r) => setTimeout(r, 350)),
        ]);
      }
      if (!dialog.hasAttribute('data-closing')) return;
      dialog.removeAttribute('data-closing');
    }
    dialog.close();
  }

  function openDialog(id) {
    const dialog = document.getElementById(id);
    if (!dialog) return;
    if (dialog.open) {
      closeDialog(dialog);
    } else {
      dialog.removeAttribute('data-closing');
      dialog.showModal();
    }
  }

  function initDialogs() {
    const dialogs = document.querySelectorAll('dialog.sp-dialog');
    const supportsClosedBy = 'closedBy' in HTMLDialogElement.prototype;

    dialogs.forEach((dialog) => {
      dialog.addEventListener('close', () => {
        dialog.returnValue = '';
      });

      dialog.addEventListener('cancel', (event) => {
        if (!supportsTopLayerExit()) {
          event.preventDefault();
          closeDialog(dialog);
        }
      });

      dialog.querySelectorAll('[data-close-dialog]').forEach((btn) => {
        btn.addEventListener('click', () => closeDialog(dialog));
      });

      if (!supportsClosedBy && dialog.getAttribute('closedby') === 'any') {
        const outside = (e) => {
          const r = dialog.getBoundingClientRect();
          return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        };
        let pressedOutside = false;
        dialog.addEventListener('pointerdown', (e) => {
          pressedOutside = outside(e);
        });
        dialog.addEventListener('pointerup', (e) => {
          if (pressedOutside && outside(e)) closeDialog(dialog);
          pressedOutside = false;
        });
      }
    });

    document.querySelectorAll('[data-open-dialog]').forEach((btn) => {
      btn.addEventListener('click', () => openDialog(btn.dataset.openDialog));
    });
  }

  function initTabs() {
    document.querySelectorAll('.sp-tabs').forEach((root) => {
      const tablist = root.querySelector('.sp-tablist');
      const tabs = Array.from(root.querySelectorAll('.sp-tab'));
      const panels = Array.from(root.querySelectorAll('.sp-tabpanel'));
      if (!tablist || !tabs.length) return;

      function selectTab(tab, moveFocus) {
        const targetId = tab.dataset.tabPanel;
        tabs.forEach((t) => {
          const active = t === tab;
          t.setAttribute('aria-selected', String(active));
          t.toggleAttribute('focusgroupstart', active);
          t.tabIndex = active ? 0 : -1;
        });
        panels.forEach((panel) => {
          const active = panel.id === targetId;
          if (active) {
            panel.hidden = false;
            panel.tabIndex = 0;
          } else {
            panel.setAttribute('hidden', 'until-found');
            panel.removeAttribute('tabindex');
          }
        });
        tab.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' });
        if (moveFocus) tab.focus();
      }

      tabs.forEach((tab, idx) => {
        tab.addEventListener('click', () => selectTab(tab, false));
        tab.addEventListener('keydown', (e) => {
          let nextIdx = null;
          if (e.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
          else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
          else if (e.key === 'Home') nextIdx = 0;
          else if (e.key === 'End') nextIdx = tabs.length - 1;
          if (nextIdx !== null) {
            e.preventDefault();
            e.stopPropagation();
            selectTab(tabs[nextIdx], true);
          }
        });
      });

      panels.forEach((panel) => {
        panel.addEventListener('beforematch', () => {
          const matchingTab = tabs.find((t) => t.dataset.tabPanel === panel.id);
          if (matchingTab) selectTab(matchingTab, false);
        });
      });
    });
  }

  const copyTimers = new WeakMap();
  let lastCopyAnnouncement = '';

  function legacyCopy(text) {
    const previousFocus = document.activeElement;
    const field = Object.assign(document.createElement('textarea'), { value: text });
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0';
    document.body.append(field);
    field.select();
    try {
      return document.execCommand('copy');
    } finally {
      field.remove();
      previousFocus?.focus?.({ preventScroll: true });
    }
  }

  function reportCopy(button, ok) {
    const tip = button.nextElementSibling;
    clearTimeout(copyTimers.get(button));
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');
    let message = ok ? 'Copied' : 'Copy failed';
    if (message === lastCopyAnnouncement) message += '\u00A0';
    lastCopyAnnouncement = message;
    if (tip) tip.textContent = '';
    void button.offsetWidth;
    button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
    requestAnimationFrame(() => {
      if (tip) tip.textContent = message;
    });
    copyTimers.set(
      button,
      setTimeout(() => {
        button.removeAttribute('data-copied');
        button.removeAttribute('data-failed');
        if (tip) tip.textContent = '';
      }, 1800)
    );
  }

  async function runCopy(button, target) {
    if (!target) return;
    const text = target.matches('input, textarea') ? target.value : target.innerText.trim();
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else if (!legacyCopy(text)) {
        throw new Error('Copy failed');
      }
      reportCopy(button, true);
    } catch {
      try {
        if (legacyCopy(text)) {
          reportCopy(button, true);
          return;
        }
      } catch {
        // ignore
      }
      reportCopy(button, false);
    }
  }

  function initCopyButtons() {
    if ('CommandEvent' in window) {
      document.addEventListener(
        'command',
        (event) => {
          if (event.command === '--copy') runCopy(event.source, event.target);
        },
        true
      );
    } else {
      document.addEventListener('click', (event) => {
        if (event.defaultPrevented) return;
        const button = event.target.closest('button[command="--copy"]');
        if (!button) return;
        const target = document.getElementById(button.getAttribute('commandfor'));
        if (target) runCopy(button, target);
      });
    }
  }

  function initPopoverFallback() {
    if (Object.hasOwn(HTMLElement.prototype, 'popover')) return;
    document.querySelectorAll('[popovertarget]').forEach((trigger) => {
      const target = document.getElementById(trigger.getAttribute('popovertarget'));
      if (!target) return;
      trigger.addEventListener('click', (e) => {
        e.stopPropagation();
        target.classList.toggle(':popover-open');
      });
      document.addEventListener('click', (e) => {
        if (!target.contains(e.target) && e.target !== trigger) {
          target.classList.remove(':popover-open');
        }
      });
    });
  }

  function initKappaColors() {
    document.querySelectorAll('.sp-kappa[data-kappa]').forEach((el) => {
      const kappa = parseFloat(el.dataset.kappa);
      if (Number.isNaN(kappa)) return;
      if (kappa >= 0.8) el.classList.add('kappa-excellent');
      else if (kappa >= 0.6) el.classList.add('kappa-high');
      else if (kappa >= 0.4) el.classList.add('kappa-medium');
      else el.classList.add('kappa-low');
    });
  }

  function initWorkspaceLayout() {
    const workspace = document.getElementById('sp-workspace');
    const splitter = document.getElementById('sp-splitter');
    const buttons = Array.from(document.querySelectorAll('[data-layout-mode]'));
    if (!workspace) return;

    function defaultSplit(mode) {
      return mode === 'vertical' ? 52 : 58;
    }

    function getSavedSplit(mode, allowUrl) {
      if (allowUrl) {
        const urlSplit = parseFloat(SameplaceState.getParam('split'));
        if (!Number.isNaN(urlSplit) && urlSplit >= 20 && urlSplit <= 82) return urlSplit;
      }
      try {
        const raw = localStorage.getItem(mode === 'vertical' ? STORAGE_SPLIT_V_KEY : STORAGE_SPLIT_H_KEY);
        const val = parseFloat(raw);
        if (!Number.isNaN(val) && val >= 20 && val <= 82) return val;
      } catch {
        // ignore
      }
      return defaultSplit(mode);
    }

    function applyLayout(mode, persist, allowUrlSplit) {
      const clean = mode === 'vertical' ? 'vertical' : 'horizontal';
      const splitVal = getSavedSplit(clean, allowUrlSplit);
      workspace.dataset.layout = clean;
      workspace.style.setProperty('--sp-split-size', `${splitVal}%`);
      buttons.forEach((btn) => {
        btn.setAttribute('aria-pressed', String(btn.dataset.layoutMode === clean));
      });
      if (persist) {
        try {
          localStorage.setItem(STORAGE_LAYOUT_KEY, clean);
        } catch {
          // ignore
        }
      }
      const isDefaultSplit = Math.abs(splitVal - defaultSplit(clean)) < 0.5;
      SameplaceState.setParams({ view: clean, split: isDefaultSplit ? null : Math.round(splitVal) });
      requestAnimationFrame(() => window.SameplaceMap?.resize());
    }

    const urlView = SameplaceState.getParam('view');
    let initial = 'horizontal';
    if (urlView === 'vertical' || urlView === 'horizontal') {
      initial = urlView;
    } else {
      try {
        const stored = localStorage.getItem(STORAGE_LAYOUT_KEY);
        if (stored === 'vertical' || stored === 'horizontal') initial = stored;
      } catch {
        // ignore
      }
    }
    applyLayout(initial, false, true);

    buttons.forEach((btn) => {
      btn.addEventListener('click', () => applyLayout(btn.dataset.layoutMode, true, false));
    });

    if (splitter) {
      let dragging = false;

      splitter.addEventListener('pointerdown', (e) => {
        dragging = true;
        splitter.classList.add('is-dragging');
        splitter.setPointerCapture(e.pointerId);
        e.preventDefault();
      });

      splitter.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        const rect = workspace.getBoundingClientRect();
        const isVertical = workspace.dataset.layout === 'vertical' && window.innerWidth > 860;
        const ratio = isVertical
          ? ((e.clientX - rect.left) / rect.width) * 100
          : ((e.clientY - rect.top) / rect.height) * 100;
        const clamped = Math.max(20, Math.min(82, ratio));
        workspace.style.setProperty('--sp-split-size', `${clamped.toFixed(1)}%`);
        window.SameplaceMap?.resize();
      });

      function stopDrag(e) {
        if (!dragging) return;
        dragging = false;
        splitter.classList.remove('is-dragging');
        if (e?.pointerId != null && splitter.hasPointerCapture(e.pointerId)) {
          splitter.releasePointerCapture(e.pointerId);
        }
        const current = parseFloat(workspace.style.getPropertyValue('--sp-split-size'));
        if (!Number.isNaN(current)) {
          const mode = workspace.dataset.layout === 'vertical' ? 'vertical' : 'horizontal';
          const key = mode === 'vertical' ? STORAGE_SPLIT_V_KEY : STORAGE_SPLIT_H_KEY;
          try {
            localStorage.setItem(key, current.toFixed(1));
          } catch {
            // ignore
          }
          SameplaceState.setParams({ split: Math.round(current) });
        }
        window.SameplaceMap?.resize();
      }

      splitter.addEventListener('pointerup', stopDrag);
      splitter.addEventListener('pointercancel', stopDrag);
      splitter.addEventListener('dblclick', () => {
        const mode = workspace.dataset.layout === 'vertical' ? 'vertical' : 'horizontal';
        const fallback = defaultSplit(mode);
        workspace.style.setProperty('--sp-split-size', `${fallback}%`);
        try {
          localStorage.setItem(mode === 'vertical' ? STORAGE_SPLIT_V_KEY : STORAGE_SPLIT_H_KEY, String(fallback));
        } catch {
          // ignore
        }
        SameplaceState.setParams({ split: null });
        window.SameplaceMap?.resize();
      });
    }
  }

  function initPinHoverSync() {
    document.querySelectorAll('[data-pin-hover]').forEach((el) => {
      const pin = el.dataset.pinHover;
      el.addEventListener('mouseenter', () => window.SameplaceMap?.highlightPin(pin));
      el.addEventListener('mouseleave', () => window.SameplaceMap?.highlightPin(null));
    });
  }

  window.SameplaceUI = {
    openDialog,
    closeDialog,
    hasOpenModal() {
      return Boolean(document.querySelector('dialog.sp-dialog[open]'));
    },
    toggleSatellite() {
      window.SameplaceMap?.toggleSatellite();
    },
    recenterMap() {
      window.SameplaceMap?.recenter();
    },
    openMapsFor(recordIndex) {
      const link = document.querySelector(`[data-gmaps-record="${recordIndex}"]`);
      if (link?.href) window.open(link.href, '_blank', 'noopener');
    },
    focusNotes() {
      const notes = document.getElementById('label-notes');
      if (notes) notes.focus();
    },
  };

  document.addEventListener('DOMContentLoaded', () => {
    initDialogs();
    initTabs();
    initCopyButtons();
    initPopoverFallback();
    initKappaColors();
    initWorkspaceLayout();
    initPinHoverSync();

    const notes = document.getElementById('label-notes');
    if (notes) {
      notes.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          notes.blur();
        }
      });
    }
  });
})();
