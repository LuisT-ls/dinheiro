import type { Action } from 'svelte/action';
import { haptic } from './haptics';

export interface SwipeRowOptions {
  disabled?: boolean;
  maxRight?: number;
  maxLeft?: number;
  onSwipeRight?: () => void;
  onSwipeLeft?: () => void;
}

/**
 * Horizontal swipe action for list items (Agenda quick settle & Extrato quick actions).
 * Uses 10px hysteresis so vertical page scrolling is never hijacked.
 * Updates transform directly on the element (GPU-only, no parent CSS variable recalcs).
 */
export const swipeRow: Action<HTMLElement, SwipeRowOptions | undefined> = (node, initialOpts = {}) => {
  let opts = initialOpts || {};
  let tracking = false;
  let locked: 'none' | 'x' | 'y' = 'none';
  let startX = 0;
  let startY = 0;
  let currentDx = 0;
  let startTime = 0;
  let thresholdHapticFired = false;

  const rubberband = (over: number, dim = 120) => (over * dim * 0.55) / (dim + 0.55 * Math.abs(over));

  const onPointerDown = (e: PointerEvent) => {
    if (opts.disabled || e.pointerType === 'mouse') return;
    if ((e.target as HTMLElement)?.closest('button, a, input, select')) return;
    tracking = true;
    locked = 'none';
    startX = e.clientX;
    startY = e.clientY;
    currentDx = 0;
    startTime = performance.now();
    thresholdHapticFired = false;
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!tracking) return;
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;

    if (locked === 'none') {
      if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) {
        locked = 'y';
        tracking = false;
        return;
      }
      if (Math.abs(dx) > 10) {
        locked = 'x';
        node.style.transition = 'none';
      } else {
        return;
      }
    }

    if (locked !== 'x') return;

    const allowRight = Boolean(opts.onSwipeRight);
    const allowLeft = Boolean(opts.onSwipeLeft);
    const maxR = opts.maxRight ?? 96;
    const maxL = opts.maxLeft ?? 96;

    let offset = 0;
    if (dx > 0) {
      offset = allowRight ? (dx <= maxR ? dx : maxR + rubberband(dx - maxR)) : rubberband(dx, 40) * 0.3;
    } else if (dx < 0) {
      offset = allowLeft ? (Math.abs(dx) <= maxL ? dx : -maxL - rubberband(Math.abs(dx) - maxL)) : -rubberband(Math.abs(dx), 40) * 0.3;
    }

    currentDx = offset;
    node.style.transform = `translateX(${offset}px)`;

    const pastTrigger = (allowRight && offset >= 68) || (allowLeft && offset <= -68);
    if (pastTrigger && !thresholdHapticFired) {
      thresholdHapticFired = true;
      haptic('light');
    } else if (!pastTrigger) {
      thresholdHapticFired = false;
    }
  };

  const endSwipe = () => {
    if (!tracking && locked !== 'x') return;
    const wasX = locked === 'x';
    const dx = currentDx;
    const elapsed = Math.max(1, performance.now() - startTime);
    const velocity = Math.abs(dx) / elapsed;

    tracking = false;
    locked = 'none';
    currentDx = 0;

    if (!wasX) return;

    node.style.transition = 'transform 200ms var(--ease-out, cubic-bezier(0.23, 1, 0.32, 1))';
    node.style.transform = '';

    if (opts.onSwipeRight && (dx >= 68 || (dx > 30 && velocity > 0.14))) {
      haptic('success');
      opts.onSwipeRight();
    } else if (opts.onSwipeLeft && (dx <= -68 || (dx < -30 && velocity > 0.14))) {
      haptic('light');
      opts.onSwipeLeft();
    }
  };

  node.addEventListener('pointerdown', onPointerDown, { passive: true });
  node.addEventListener('pointermove', onPointerMove, { passive: true });
  node.addEventListener('pointerup', endSwipe);
  node.addEventListener('pointercancel', endSwipe);

  return {
    update(nextOpts = {}) {
      opts = nextOpts || {};
    },
    destroy() {
      node.removeEventListener('pointerdown', onPointerDown);
      node.removeEventListener('pointermove', onPointerMove);
      node.removeEventListener('pointerup', endSwipe);
      node.removeEventListener('pointercancel', endSwipe);
    },
  };
};

