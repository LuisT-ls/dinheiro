/**
 * Subtle multimodal haptic feedback for mobile PWA moments (Android Vibration API).
 * Silently no-ops on desktop or browsers without vibration support.
 */
export type HapticKind = 'light' | 'success' | 'warning' | 'error';

const PATTERNS: Record<HapticKind, number | number[]> = {
  light: 10,
  success: [12, 35, 18],
  warning: [18, 45, 18],
  error: [30, 40, 30],
};

export function haptic(kind: HapticKind = 'light'): void {
  if (typeof navigator === 'undefined' || typeof navigator.vibrate !== 'function') return;
  try {
    navigator.vibrate(PATTERNS[kind]);
  } catch {
    // ignore permission or browser restrictions
  }
}

