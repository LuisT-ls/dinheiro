import { writable } from 'svelte/store';
import { toast } from './toast';

interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed'; platform: string }>;
}

export const canInstall = writable(false);
export const isStandalone = writable(false);
export const swUpdateReady = writable(false);

let deferredPrompt: BeforeInstallPromptEvent | null = null;
let waitingWorker: ServiceWorker | null = null;
let initialized = false;

export function applyPwaUpdate() {
  if (!waitingWorker) return;
  waitingWorker.postMessage({ type: 'SKIP_WAITING' });
}

export async function promptPwaInstall(): Promise<'accepted' | 'dismissed' | 'unavailable'> {
  if (!deferredPrompt) return 'unavailable';
  try {
    await deferredPrompt.prompt();
    const { outcome } = await deferredPrompt.userChoice;
    deferredPrompt = null;
    canInstall.set(false);
    return outcome;
  } catch {
    return 'unavailable';
  }
}

export function initPwa(): () => void {
  if (typeof window === 'undefined' || initialized) return () => {};
  initialized = true;

  const standaloneMq = window.matchMedia('(display-mode: standalone)');
  const syncStandalone = () => {
    const nav = navigator as Navigator & { standalone?: boolean };
    isStandalone.set(standaloneMq.matches || Boolean(nav.standalone));
  };
  syncStandalone();

  const onBeforeInstall = (e: Event) => {
    e.preventDefault();
    deferredPrompt = e as BeforeInstallPromptEvent;
    canInstall.set(true);
  };

  const onInstalled = () => {
    deferredPrompt = null;
    canInstall.set(false);
    isStandalone.set(true);
    toast.success('App Dinheiro instalado! Agora você pode abrir direto pela tela inicial.');
  };

  window.addEventListener('beforeinstallprompt', onBeforeInstall);
  window.addEventListener('appinstalled', onInstalled);
  standaloneMq.addEventListener?.('change', syncStandalone);

  // Listen for Service Worker updates so new Vercel deploys notify cleanly
  let refreshing = false;
  const onControllerChange = () => {
    if (refreshing) return;
    refreshing = true;
    window.location.reload();
  };

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('controllerchange', onControllerChange);
    void navigator.serviceWorker.getRegistration().then((reg) => {
      if (!reg) return;
      const announceUpdate = (worker: ServiceWorker | null) => {
        if (!worker) return;
        waitingWorker = worker;
        swUpdateReady.set(true);
        toast.info('Nova versão do Dinheiro disponível.', {
          duration: 12000,
          action: {
            label: 'Atualizar',
            onClick: () => applyPwaUpdate(),
          },
        });
      };

      if (reg.waiting) announceUpdate(reg.waiting);
      reg.addEventListener('updatefound', () => {
        const next = reg.installing;
        if (!next) return;
        next.addEventListener('statechange', () => {
          if (next.state === 'installed' && navigator.serviceWorker.controller) {
            announceUpdate(next);
          }
        });
      });
    });
  }

  return () => {
    window.removeEventListener('beforeinstallprompt', onBeforeInstall);
    window.removeEventListener('appinstalled', onInstalled);
    standaloneMq.removeEventListener?.('change', syncStandalone);
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.removeEventListener('controllerchange', onControllerChange);
    }
    initialized = false;
  };
}

