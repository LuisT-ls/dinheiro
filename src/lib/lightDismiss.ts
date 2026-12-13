import type { Action } from 'svelte/action';

/**
 * Enables two native-grade dismissal behaviors on every modal <dialog>:
 * 1. Light-dismiss (click outside backdrop) using native `closedby="any"` + Safari pointer-bounds fallback.
 * 2. Mobile Bottom Sheet drag-to-dismiss (< 640px): 1:1 vertical tracking from the top handle area
 *    with Apple rubber-banding upward and momentum flick dismissal (`velocity > 0.11`).
 *
 * Pass `disabled` (e.g. `use:lightDismiss={busy}`) to prevent dismissal while saving.
 */
export const lightDismiss: Action<HTMLDialogElement, boolean | undefined> = (dialog, disabled = false) => {
  let isDisabled = Boolean(disabled);

  const syncAttribute = () => {
    dialog.setAttribute('closedby', isDisabled ? 'none' : 'any');
  };
  syncAttribute();

  const supportsNative =
    typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;

  const isOutside = (e: PointerEvent) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };

  const requestClose = () => {
    const cancelEvent = new Event('cancel', { cancelable: true });
    if (dialog.dispatchEvent(cancelEvent)) {
      dialog.close();
    }
  };

  // --- Desktop/Safari backdrop click state ---
  let pressedOutside = false;

  // --- Mobile bottom-sheet drag-to-dismiss state ---
  let sheetDragging = false;
  let sheetStartY = 0;
  let sheetDeltaY = 0;
  let sheetStartTime = 0;

  const isMobileSheet = () =>
    typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches;

  const rubberband = (overshoot: number, dim = 240) =>
    (overshoot * dim * 0.55) / (dim + 0.55 * Math.abs(overshoot));

  const onPointerDown = (e: PointerEvent) => {
    if (isDisabled || !dialog.open) {
      pressedOutside = false;
      sheetDragging = false;
      return;
    }

    if (!supportsNative) {
      pressedOutside = isOutside(e);
    }

    // Mobile bottom-sheet drag from top 64px handle zone (or when scrolled to top on touch)
    if (isMobileSheet() && e.pointerType !== 'mouse' && !isOutside(e)) {
      const target = e.target as HTMLElement | null;
      if (target?.closest('input, select, textarea, button, a')) return;
      const rect = dialog.getBoundingClientRect();
      const offsetFromTop = e.clientY - rect.top;
      if (offsetFromTop <= 72 || dialog.scrollTop <= 0) {
        sheetDragging = true;
        sheetStartY = e.clientY;
        sheetDeltaY = 0;
        sheetStartTime = performance.now();
        dialog.style.transition = 'none';
      }
    }
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!sheetDragging) return;
    const rawDy = e.clientY - sheetStartY;
    // If user is trying to scroll content downward while dialog can scroll, abort sheet drag
    if (rawDy < -8 && dialog.scrollHeight > dialog.clientHeight + 4) {
      sheetDragging = false;
      dialog.style.transition = '';
      dialog.style.transform = '';
      return;
    }
    const offset = rawDy < 0 ? rubberband(rawDy, 180) : rawDy;
    sheetDeltaY = offset;
    dialog.style.transform = `translateY(${offset}px)`;
  };

  const onPointerUp = (e: PointerEvent) => {
    if (sheetDragging) {
      sheetDragging = false;
      const dy = sheetDeltaY;
      const elapsed = Math.max(1, performance.now() - sheetStartTime);
      const velocity = Math.abs(dy) / elapsed;
      dialog.style.transition = '';
      if (dy >= 90 || (dy > 28 && velocity > 0.11)) {
        dialog.style.transform = '';
        requestClose();
      } else {
        dialog.style.transform = '';
      }
      sheetDeltaY = 0;
      return;
    }

    if (!supportsNative && pressedOutside) {
      pressedOutside = false;
      if (!isDisabled && dialog.open && isOutside(e)) {
        requestClose();
      }
    }
  };

  const onPointerCancel = () => {
    pressedOutside = false;
    if (sheetDragging) {
      sheetDragging = false;
      sheetDeltaY = 0;
      dialog.style.transition = '';
      dialog.style.transform = '';
    }
  };

  dialog.addEventListener('pointerdown', onPointerDown);
  dialog.addEventListener('pointermove', onPointerMove);
  dialog.addEventListener('pointerup', onPointerUp);
  dialog.addEventListener('pointercancel', onPointerCancel);

  return {
    update(nextDisabled = false) {
      isDisabled = Boolean(nextDisabled);
      syncAttribute();
    },
    destroy() {
      dialog.removeEventListener('pointerdown', onPointerDown);
      dialog.removeEventListener('pointermove', onPointerMove);
      dialog.removeEventListener('pointerup', onPointerUp);
      dialog.removeEventListener('pointercancel', onPointerCancel);
    },
  };
};
