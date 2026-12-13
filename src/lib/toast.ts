import { writable } from 'svelte/store';

export type ToastKind = 'success' | 'error' | 'info' | 'warning';

export interface ToastAction {
  label: string;
  onClick: () => void | Promise<void>;
}

export interface ToastItem {
  id: string;
  kind: ToastKind;
  message: string;
  description?: string;
  duration: number;
  remaining: number;
  action?: ToastAction;
  closing?: boolean;
}

export interface ToastOptions {
  description?: string;
  duration?: number;
  action?: ToastAction;
}

const DEFAULT_DURATION = 4200;
const MAX_TOASTS = 4;

const store = writable<ToastItem[]>([]);

function makeId() {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function push(kind: ToastKind, message: string, options: ToastOptions = {}): string {
  const clean = message.trim();
  if (!clean) return '';
  const id = makeId();
  const duration = options.duration ?? (kind === 'error' ? 6000 : DEFAULT_DURATION);
  const item: ToastItem = {
    id,
    kind,
    message: clean,
    description: options.description,
    duration,
    remaining: duration,
    action: options.action,
  };
  store.update((items) => [...items.filter((t) => !t.closing).slice(-(MAX_TOASTS - 1)), item]);
  return id;
}

function dismiss(id: string) {
  store.update((items) => items.map((t) => (t.id === id ? { ...t, closing: true } : t)));
  setTimeout(() => {
    store.update((items) => items.filter((t) => t.id !== id));
  }, 210);
}

function clear() {
  store.set([]);
}

export const toasts = {
  subscribe: store.subscribe,
};

export const toast = {
  success: (message: string, options?: ToastOptions) => push('success', message, options),
  error: (message: string, options?: ToastOptions) => push('error', message, options),
  info: (message: string, options?: ToastOptions) => push('info', message, options),
  warning: (message: string, options?: ToastOptions) => push('warning', message, options),
  dismiss,
  clear,
};

