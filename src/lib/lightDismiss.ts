import type { Action } from 'svelte/action';

/**
 * Enables light-dismiss (closing a modal <dialog> when clicking its backdrop)
 * using the standard `closedby="any"` attribute, plus a pointer-bounds fallback
 * for browsers without native `HTMLDialogElement.prototype.closedBy` support (e.g. Safari).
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

  if (supportsNative) {
    return {
      update(nextDisabled = false) {
        isDisabled = Boolean(nextDisabled);
        syncAttribute();
      },
    };
  }

  const isOutside = (e: PointerEvent) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };

  let pressedOutside = false;

  const onPointerDown = (e: PointerEvent) => {
    if (isDisabled || !dialog.open) {
      pressedOutside = false;
      return;
    }
    pressedOutside = isOutside(e);
  };

  const onPointerUp = (e: PointerEvent) => {
    if (!pressedOutside) return;
    pressedOutside = false;
    if (isDisabled || !dialog.open || !isOutside(e)) return;
    const cancelEvent = new Event('cancel', { cancelable: true });
    if (dialog.dispatchEvent(cancelEvent)) {
      dialog.close();
    }
  };

  dialog.addEventListener('pointerdown', onPointerDown);
  dialog.addEventListener('pointerup', onPointerUp);

  return {
    update(nextDisabled = false) {
      isDisabled = Boolean(nextDisabled);
      syncAttribute();
    },
    destroy() {
      dialog.removeEventListener('pointerdown', onPointerDown);
      dialog.removeEventListener('pointerup', onPointerUp);
    },
  };
};

