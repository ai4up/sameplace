/* ==========================================================================
   sameplace — Places UI Controller
   Copy-button invoker commands, popover fallback, kappa colors,
   Horizontal / Vertical layout switch, draggable workspace splitter,
   and URL query-parameter state persistence.
   ========================================================================== */

(function () {
  'use strict';

  const STORAGE_LAYOUT_KEY = 'sameplace.places.layoutMode';
  const STORAGE_SPLIT_H_KEY = 'sameplace.places.splitHorizontalPct';
  const STORAGE_SPLIT_V_KEY = 'sameplace.places.splitVerticalPct';
  const URL_STATE_KEYS = ['view', 'style', 'split'];
  const DEFAULT_GUIDE_URL = 'https://docs.overturemaps.org/guides/places/labeling-guide/';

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
      window.SameplaceUI?.syncNameActions?.();
      requestAnimationFrame(() => {
        window.SameplaceMap?.resize();
        window.SameplaceUI?.syncNameActions?.();
      });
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
        window.SameplaceUI?.syncNameActions?.();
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
        window.SameplaceUI?.syncNameActions?.();
      });
    }
  }

  /* ---------- Symmetrical Name-Cell Action Placement ---------- */
  // Keep lookup icons below the name by default so the Name column never claims extra
  // horizontal space; move them to the right only when BOTH A and B have plenty of spare width.
  const MIN_INLINE_ACTION_GAP = 28;
  let syncNameActionsImpl = () => {};

  function measureSingleLineWidth(el) {
    const range = document.createRange();
    range.selectNodeContents(el);
    const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0 && r.height > 0);
    if (!rects.length) return 0;
    const firstTop = rects[0].top;
    const lineThreshold = Math.max(4, rects[0].height * 0.5);
    if (rects.some((r) => Math.abs(r.top - firstTop) > lineThreshold)) {
      return Infinity;
    }
    const minLeft = Math.min(...rects.map((r) => r.left));
    const maxRight = Math.max(...rects.map((r) => r.right));
    return maxRight - minLeft;
  }

  function initNameCellActions() {
    const tables = Array.from(document.querySelectorAll('.sp-comp-table'));
    if (!tables.length) return;

    function syncTable(table) {
      if (!table.isConnected || table.getBoundingClientRect().width === 0) return;
      const cells = Array.from(table.querySelectorAll('td.sp-cell-name'));
      if (!cells.length) return;

      const allFitInline = cells.every((td) => {
        const nameEl = td.querySelector('.sp-name-text');
        const actionsEl = td.querySelector('.sp-name-actions');
        if (!nameEl || !actionsEl) return false;

        const cs = getComputedStyle(td);
        const availW = td.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
        const nameW = measureSingleLineWidth(nameEl);
        const actionsW = actionsEl.getBoundingClientRect().width;
        return Number.isFinite(nameW) && availW >= nameW + actionsW + MIN_INLINE_ACTION_GAP;
      });

      const isInline = table.dataset.nameActions === 'inline';
      if (allFitInline && !isInline) {
        table.dataset.nameActions = 'inline';
      } else if (!allFitInline && isInline) {
        delete table.dataset.nameActions;
      }
    }

    syncNameActionsImpl = () => tables.forEach(syncTable);

    if ('ResizeObserver' in window) {
      const ro = new ResizeObserver(syncNameActionsImpl);
      document.querySelectorAll('.sp-table-scroll').forEach((wrap) => ro.observe(wrap));
      tables.forEach((table) => ro.observe(table));
    }
    window.addEventListener('resize', syncNameActionsImpl);
    document.fonts?.ready?.then(syncNameActionsImpl);
    syncNameActionsImpl();
  }

  function initPinHoverSync() {
    document.querySelectorAll('[data-pin-hover]').forEach((el) => {
      const pin = el.dataset.pinHover;
      el.addEventListener('mouseenter', () => window.SameplaceMap?.highlightPin(pin));
      el.addEventListener('mouseleave', () => window.SameplaceMap?.highlightPin(null));
    });
  }

  window.SameplaceUI = {
    openGuide() {
      const link = document.querySelector('[data-guide-link]');
      window.open(link?.href || DEFAULT_GUIDE_URL, '_blank', 'noopener,noreferrer');
    },
    toggleSatellite() {
      window.SameplaceMap?.toggleSatellite();
    },
    recenterMap() {
      window.SameplaceMap?.recenter();
    },
    openMapsFor(recordIndex) {
      const link = document.querySelector(`[data-gmaps-record="${recordIndex}"]`);
      if (link?.href) window.open(link.href, '_blank', 'noopener,noreferrer');
    },
    focusNotes() {
      const notes = document.getElementById('label-notes');
      if (notes) notes.focus();
    },
    syncNameActions() {
      syncNameActionsImpl();
    },
  };

  document.addEventListener('DOMContentLoaded', () => {
    initCopyButtons();
    initPopoverFallback();
    initKappaColors();
    initNameCellActions();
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
