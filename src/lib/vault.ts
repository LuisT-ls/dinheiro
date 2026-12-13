import { browser } from '$app/environment';
import { get, writable } from 'svelte/store';
import { hideValues } from './finance';

export interface VaultSettings {
  autoPrivacyOnOpen: boolean;
  lockEnabled: boolean;
  pinHash: string;
  timeoutMinutes: number;
}

const STORAGE_KEY = 'dinheiro-vault-v1';

const defaultSettings: VaultSettings = {
  autoPrivacyOnOpen: false,
  lockEnabled: false,
  pinHash: '',
  timeoutMinutes: 5,
};

function readSettings(): VaultSettings {
  if (!browser) return { ...defaultSettings };
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...defaultSettings };
    const parsed = JSON.parse(raw);
    return {
      autoPrivacyOnOpen: Boolean(parsed.autoPrivacyOnOpen),
      lockEnabled: Boolean(parsed.lockEnabled && parsed.pinHash),
      pinHash: typeof parsed.pinHash === 'string' ? parsed.pinHash : '',
      timeoutMinutes: typeof parsed.timeoutMinutes === 'number' ? parsed.timeoutMinutes : 5,
    };
  } catch {
    return { ...defaultSettings };
  }
}

export const vaultSettings = writable<VaultSettings>(readSettings());
export const vaultLocked = writable(false);

function persist(next: VaultSettings) {
  vaultSettings.set(next);
  if (browser) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore quota errors
    }
  }
}

export async function hashPin(pin: string): Promise<string> {
  const salted = `dinheiro-vault:${pin}`;
  if (typeof crypto !== 'undefined' && crypto.subtle) {
    const buf = new TextEncoder().encode(salted);
    const digest = await crypto.subtle.digest('SHA-256', buf);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');
  }
  // Deterministic fallback for non-HTTPS local dev
  let h = 2166136261;
  for (let i = 0; i < salted.length; i++) {
    h ^= salted.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return `fb-${(h >>> 0).toString(16)}`;
}

export function setAutoPrivacy(enabled: boolean) {
  const cur = get(vaultSettings);
  persist({ ...cur, autoPrivacyOnOpen: enabled });
  if (enabled) hideValues.set(true);
}

export async function configureVaultLock(pin: string, timeoutMinutes: number) {
  const clean = pin.replace(/\D/g, '').slice(0, 4);
  if (clean.length !== 4) throw new Error('Informe um PIN de 4 dígitos.');
  const pinHash = await hashPin(clean);
  const cur = get(vaultSettings);
  persist({ ...cur, lockEnabled: true, pinHash, timeoutMinutes });
}

export function updateVaultTimeout(timeoutMinutes: number) {
  const cur = get(vaultSettings);
  persist({ ...cur, timeoutMinutes });
}

export function disableVaultLock() {
  const cur = get(vaultSettings);
  persist({ ...cur, lockEnabled: false, pinHash: '' });
  vaultLocked.set(false);
}

export async function verifyVaultPin(pin: string): Promise<boolean> {
  const cur = get(vaultSettings);
  if (!cur.lockEnabled || !cur.pinHash) {
    vaultLocked.set(false);
    return true;
  }
  const hashed = await hashPin(pin);
  if (hashed === cur.pinHash) {
    vaultLocked.set(false);
    return true;
  }
  return false;
}

export function lockVaultNow() {
  const cur = get(vaultSettings);
  if (cur.lockEnabled && cur.pinHash) {
    if (cur.autoPrivacyOnOpen) hideValues.set(true);
    vaultLocked.set(true);
  }
}

export function initVault(): () => void {
  if (!browser) return () => {};
  const settings = readSettings();
  vaultSettings.set(settings);

  if (settings.autoPrivacyOnOpen) {
    hideValues.set(true);
  }
  if (settings.lockEnabled && settings.pinHash) {
    vaultLocked.set(true);
  }

  let hiddenAt = 0;
  const onVisibility = () => {
    const cur = get(vaultSettings);
    if (document.hidden) {
      hiddenAt = Date.now();
    } else if (hiddenAt > 0) {
      const elapsedMin = (Date.now() - hiddenAt) / 60_000;
      hiddenAt = 0;
      if (cur.autoPrivacyOnOpen && elapsedMin >= Math.max(0.5, cur.timeoutMinutes)) {
        hideValues.set(true);
      }
      if (cur.lockEnabled && cur.pinHash && elapsedMin >= cur.timeoutMinutes) {
        vaultLocked.set(true);
      }
    }
  };

  document.addEventListener('visibilitychange', onVisibility);
  return () => document.removeEventListener('visibilitychange', onVisibility);
}

