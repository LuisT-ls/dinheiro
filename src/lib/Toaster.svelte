<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { toast, toasts, type ToastItem } from './toast';

  let paused = false;
  let tabHidden = false;
  let ticker: ReturnType<typeof setInterval> | null = null;
  let lastTick = 0;

  // Per-toast remaining timer map so we never mutate store on every tick
  const remainingMap = new Map<string, number>();

  $: {
    const activeIds = new Set($toasts.map((t) => t.id));
    for (const key of remainingMap.keys()) {
      if (!activeIds.has(key)) remainingMap.delete(key);
    }
    for (const item of $toasts) {
      if (!remainingMap.has(item.id)) {
        remainingMap.set(item.id, item.duration);
      }
    }
  }

  onMount(() => {
    lastTick = performance.now();
    const onVisibility = () => {
      tabHidden = document.hidden;
      lastTick = performance.now();
    };
    document.addEventListener('visibilitychange', onVisibility);

    ticker = setInterval(() => {
      const now = performance.now();
      const dt = now - lastTick;
      lastTick = now;
      if (paused || tabHidden || $toasts.length === 0) return;

      for (const item of $toasts) {
        if (item.closing || item.duration <= 0) continue;
        const left = (remainingMap.get(item.id) ?? item.duration) - dt;
        remainingMap.set(item.id, left);
        if (left <= 0) {
          toast.dismiss(item.id);
        }
      }
    }, 100);

    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
    };
  });

  onDestroy(() => {
    if (ticker) clearInterval(ticker);
  });

  // 1:1 Pointer capture + Apple/Sonner momentum swipe-to-dismiss
  function swipeDismiss(node: HTMLElement, id: string) {
    let dragging = false;
    let startX = 0;
    let lastX = 0;
    let startTime = 0;

    const onPointerDown = (e: PointerEvent) => {
      if ((e.target as HTMLElement)?.closest('button')) return;
      if (dragging) return;
      dragging = true;
      startX = e.clientX;
      lastX = e.clientX;
      startTime = performance.now();
      node.setPointerCapture(e.pointerId);
      node.style.transition = 'none';
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!dragging) return;
      lastX = e.clientX;
      const dx = lastX - startX;
      // Soft resistance on left swipe; 1:1 follow on right swipe
      const offset = dx < 0 ? dx * 0.28 : dx;
      node.style.transform = `translateX(${offset}px)`;
      node.style.opacity = String(Math.max(0.25, 1 - Math.abs(offset) / 220));
    };

    const finishDrag = (e: PointerEvent) => {
      if (!dragging) return;
      dragging = false;
      try {
        node.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
      const dx = lastX - startX;
      const elapsed = Math.max(1, performance.now() - startTime);
      const velocity = Math.abs(dx) / elapsed;
      node.style.transition = '';

      if (dx >= 75 || (dx > 20 && velocity > 0.11)) {
        node.style.transform = 'translateX(115%)';
        node.style.opacity = '0';
        toast.dismiss(id);
      } else {
        node.style.transform = '';
        node.style.opacity = '';
      }
    };

    node.addEventListener('pointerdown', onPointerDown);
    node.addEventListener('pointermove', onPointerMove);
    node.addEventListener('pointerup', finishDrag);
    node.addEventListener('pointercancel', finishDrag);

    return {
      destroy() {
        node.removeEventListener('pointerdown', onPointerDown);
        node.removeEventListener('pointermove', onPointerMove);
        node.removeEventListener('pointerup', finishDrag);
        node.removeEventListener('pointercancel', finishDrag);
      },
    };
  }

  function iconFor(kind: ToastItem['kind']) {
    if (kind === 'success') return '✓';
    if (kind === 'error') return '!';
    if (kind === 'warning') return '⚠';
    return 'i';
  }
</script>

{#if $toasts.length > 0}
  <section
    class="toaster"
    aria-label="Notificações"
    aria-live="polite"
    on:mouseenter={() => (paused = true)}
    on:mouseleave={() => { paused = false; lastTick = performance.now(); }}
    on:focusin={() => (paused = true)}
    on:focusout={() => { paused = false; lastTick = performance.now(); }}
  >
    {#each $toasts as item (item.id)}
      <div
        class={`toast-card kind-${item.kind}`}
        class:is-closing={item.closing}
        role={item.kind === 'error' ? 'alert' : 'status'}
        use:swipeDismiss={item.id}
      >
        <span class="toast-icon" aria-hidden="true">{iconFor(item.kind)}</span>
        <div class="toast-body">
          <p class="toast-msg">{item.message}</p>
          {#if item.description}<small class="toast-desc">{item.description}</small>{/if}
        </div>
        {#if item.action}
          <button
            type="button"
            class="toast-action"
            on:click={() => {
              void item.action?.onClick();
              toast.dismiss(item.id);
            }}
          >
            {item.action.label}
          </button>
        {/if}
        <button type="button" class="toast-close" aria-label="Fechar notificação" on:click={() => toast.dismiss(item.id)}>&times;</button>
      </div>
    {/each}
  </section>
{/if}

<style>
  .toaster {
    position: fixed;
    right: 1.15rem;
    bottom: 1.15rem;
    z-index: 90;
    display: grid;
    gap: 0.55rem;
    width: min(calc(100vw - 2rem), 380px);
    pointer-events: none;
  }

  .toast-card {
    pointer-events: auto;
    display: flex;
    align-items: flex-start;
    gap: 0.65rem;
    padding: 0.8rem 0.9rem;
    border-radius: 14px;
    border: 1px solid var(--line, #e0e5ed);
    background: rgba(255, 255, 255, 0.92);
    backdrop-filter: blur(18px) saturate(160%);
    color: #0f172a;
    box-shadow: 0 12px 32px -8px rgba(15, 23, 42, 0.16), 0 2px 6px rgba(15, 23, 42, 0.06);
    touch-action: pan-y;
    cursor: grab;
    opacity: 1;
    transform: translateY(0) scale(1);
    transition: transform 240ms var(--ease-out, cubic-bezier(0.23, 1, 0.32, 1)), opacity 200ms var(--ease-out, ease-out);
  }

  .toast-card:active {
    cursor: grabbing;
  }

  :global(html.dark) .toast-card {
    background: rgba(23, 32, 50, 0.92);
    border-color: var(--line, #354158);
    color: #f1f5f9;
    box-shadow: 0 14px 36px -8px rgba(2, 6, 23, 0.55);
  }

  @starting-style {
    .toast-card {
      opacity: 0;
      transform: translateY(100%) scale(0.96);
    }
  }

  .toast-card.is-closing {
    opacity: 0;
    transform: translateY(20%) scale(0.96);
    transition-duration: 180ms;
  }

  .toast-icon {
    flex-shrink: 0;
    width: 1.45rem;
    height: 1.45rem;
    border-radius: 999px;
    display: grid;
    place-items: center;
    font-size: 0.78rem;
    font-weight: 800;
    margin-top: 0.05rem;
  }

  .kind-success .toast-icon { background: #dcfce7; color: #15803d; }
  .kind-error .toast-icon { background: #fee2e2; color: #b91c1c; }
  .kind-warning .toast-icon { background: #fef3c7; color: #b45309; }
  .kind-info .toast-icon { background: #e0e7ff; color: #4338ca; }

  :global(html.dark) .kind-success .toast-icon { background: rgba(16, 185, 129, 0.22); color: #6ee7b7; }
  :global(html.dark) .kind-error .toast-icon { background: rgba(239, 68, 68, 0.24); color: #fca5a5; }
  :global(html.dark) .kind-warning .toast-icon { background: rgba(245, 158, 11, 0.24); color: #fcd34d; }
  :global(html.dark) .kind-info .toast-icon { background: rgba(99, 102, 241, 0.26); color: #c7d2fe; }

  .toast-body {
    flex: 1;
    min-width: 0;
  }

  .toast-msg {
    margin: 0;
    font-size: 0.83rem;
    font-weight: 650;
    line-height: 1.35;
    overflow-wrap: anywhere;
  }

  .toast-desc {
    display: block;
    margin-top: 0.2rem;
    font-size: 0.75rem;
    color: var(--muted, #5e6b80);
    line-height: 1.35;
  }

  .toast-action {
    flex-shrink: 0;
    padding: 0.3rem 0.6rem;
    border-radius: 8px;
    border: 1px solid var(--line, #dce1ec);
    background: var(--soft, #f6f7fb);
    color: inherit;
    font-size: 0.74rem;
    font-weight: 700;
    cursor: pointer;
  }

  .toast-close {
    flex-shrink: 0;
    border: 0;
    background: transparent;
    color: var(--muted, #5e6b80);
    font-size: 1.15rem;
    line-height: 1;
    padding: 0.1rem 0.3rem;
    border-radius: 999px;
    cursor: pointer;
  }

  .toast-close:hover {
    background: var(--soft, #f1f5f9);
    color: inherit;
  }

  @media (max-width: 640px) {
    .toaster {
      right: 50%;
      transform: translateX(50%);
      bottom: calc(4.85rem + env(safe-area-inset-bottom, 0px));
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .toast-card {
      transform: none !important;
      transition: opacity 150ms ease;
    }

    @starting-style {
      .toast-card {
        opacity: 0;
        transform: none;
      }
    }
  }

  @media (prefers-reduced-transparency: reduce) {
    .toast-card {
      backdrop-filter: none;
      background: var(--card, #ffffff);
    }
  }
</style>

