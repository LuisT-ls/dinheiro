<script lang="ts">
  import { createEventDispatcher, onDestroy } from 'svelte';

  export let label = 'Segure para confirmar';
  export let holdingLabel = 'Segurando…';
  export let duration = 1400;
  export let disabled = false;

  const dispatch = createEventDispatcher<{ confirm: void }>();

  let holding = false;
  let completed = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  function startHold() {
    if (disabled || holding) return;
    holding = true;
    completed = false;
    timer = setTimeout(() => {
      holding = false;
      completed = true;
      timer = null;
      if (typeof navigator !== 'undefined' && 'vibrate' in navigator) {
        try {
          navigator.vibrate(15);
        } catch {
          // ignore
        }
      }
      dispatch('confirm');
    }, duration);
  }

  function cancelHold() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    holding = false;
  }

  function onKeyDown(e: KeyboardEvent) {
    if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) {
      e.preventDefault();
      startHold();
    }
  }

  function onKeyUp(e: KeyboardEvent) {
    if (e.key === 'Enter' || e.key === ' ') {
      cancelHold();
    }
  }

  onDestroy(cancelHold);
</script>

<button
  type="button"
  class="hold-btn"
  class:is-holding={holding}
  class:is-done={completed}
  style:--hold-ms={`${duration}ms`}
  {disabled}
  aria-label={`${label} (segure por ${(duration / 1000).toFixed(1)} segundos)`}
  on:pointerdown={startHold}
  on:pointerup={cancelHold}
  on:pointerleave={cancelHold}
  on:pointercancel={cancelHold}
  on:keydown={onKeyDown}
  on:keyup={onKeyUp}
  on:blur={cancelHold}
>
  <span class="hold-base">{holding ? holdingLabel : label}</span>
  <span class="hold-fill" aria-hidden="true">{holding ? holdingLabel : label}</span>
</button>

<style>
  .hold-btn {
    position: relative;
    overflow: hidden;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 9px;
    border: 1px solid #dc2626;
    background: var(--finance-expense-soft, #fef2f2);
    color: var(--finance-expense, #b91c1c);
    padding: 0.54rem 0.9rem;
    font-size: 0.84rem;
    font-weight: 700;
    cursor: pointer;
    user-select: none;
    -webkit-user-select: none;
    touch-action: manipulation;
    transition: transform 140ms var(--ease-out, cubic-bezier(0.23, 1, 0.32, 1));
  }

  .hold-btn.is-holding {
    transform: scale(0.97);
  }

  .hold-btn:disabled {
    opacity: 0.48;
    cursor: not-allowed;
  }

  .hold-base {
    position: relative;
    z-index: 1;
  }

  /* Asymmetric timing: slow linear fill on hold, snappy 180ms ease-out snap-back on release */
  .hold-fill {
    position: absolute;
    inset: 0;
    z-index: 2;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: #dc2626;
    color: #ffffff;
    clip-path: inset(0 100% 0 0);
    transition: clip-path 180ms var(--ease-out, cubic-bezier(0.23, 1, 0.32, 1));
    pointer-events: none;
  }

  .hold-btn.is-holding .hold-fill {
    clip-path: inset(0 0 0 0);
    transition: clip-path var(--hold-ms, 1400ms) linear;
  }

  @media (prefers-reduced-motion: reduce) {
    .hold-btn.is-holding {
      transform: none;
    }
  }
</style>

