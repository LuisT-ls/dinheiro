<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { haptic } from './haptics';
  import { vaultLocked, verifyVaultPin } from './vault';

  let pin = '';
  let wrong = false;
  let checking = false;

  const digits = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];

  async function pushDigit(d: string) {
    if (checking || pin.length >= 4) return;
    haptic('light');
    wrong = false;
    pin += d;
    if (pin.length === 4) {
      checking = true;
      const ok = await verifyVaultPin(pin);
      checking = false;
      if (ok) {
        haptic('success');
        pin = '';
      } else {
        haptic('error');
        wrong = true;
        setTimeout(() => {
          pin = '';
        }, 380);
      }
    }
  }

  function backspace() {
    if (checking || !pin.length) return;
    haptic('light');
    wrong = false;
    pin = pin.slice(0, -1);
  }

  function onKeydown(e: KeyboardEvent) {
    if (!$vaultLocked) return;
    if (/^[0-9]$/.test(e.key)) {
      e.preventDefault();
      void pushDigit(e.key);
    } else if (e.key === 'Backspace') {
      e.preventDefault();
      backspace();
    }
  }

  onMount(() => {
    window.addEventListener('keydown', onKeydown);
  });

  onDestroy(() => {
    if (typeof window !== 'undefined') window.removeEventListener('keydown', onKeydown);
  });
</script>

{#if $vaultLocked}
  <div class="vault-overlay" role="dialog" aria-modal="true" aria-labelledby="vault-lock-title">
    <div class="vault-card">
      <img src="/icons/icon-192.png" alt="Dinheiro" width="64" height="64" class="vault-logo" />
      <p class="vault-over">MODO COFRE ATIVO</p>
      <h1 id="vault-lock-title">Desbloquear Dinheiro</h1>
      <p class="vault-sub">Digite seu PIN de 4 dígitos para continuar.</p>

      <div class="pin-dots" class:shake={wrong} aria-label={`${pin.length} de 4 dígitos inseridos`}>
        {#each [0, 1, 2, 3] as idx}
          <span class="pin-dot" class:filled={idx < pin.length} class:error={wrong}></span>
        {/each}
      </div>

      {#if wrong}
        <p class="vault-error" role="alert">PIN incorreto. Tente novamente.</p>
      {/if}

      <div class="keypad">
        {#each digits as d}
          <button type="button" class="key" disabled={checking} on:click={() => void pushDigit(d)}>{d}</button>
        {/each}
        <span aria-hidden="true"></span>
        <button type="button" class="key" disabled={checking} on:click={() => void pushDigit('0')}>0</button>
        <button type="button" class="key key-del" disabled={checking || !pin.length} aria-label="Apagar dígito" on:click={backspace}>⌫</button>
      </div>
    </div>
  </div>
{/if}

<style>
  .vault-overlay {
    position: fixed;
    inset: 0;
    z-index: 120;
    display: grid;
    place-items: center;
    padding: 1.25rem;
    background: rgba(11, 17, 32, 0.88);
    backdrop-filter: blur(26px) saturate(160%);
    color: #f8fafc;
  }

  .vault-card {
    width: min(100%, 340px);
    display: grid;
    justify-items: center;
    text-align: center;
    gap: 0.45rem;
  }

  .vault-logo {
    width: 64px;
    height: 64px;
    border-radius: 18px;
    box-shadow: 0 16px 36px -8px rgba(79, 70, 229, 0.55);
    margin-bottom: 0.35rem;
  }

  .vault-over {
    font-size: 0.7rem;
    font-weight: 800;
    letter-spacing: 0.16em;
    color: #a5b4fc;
  }

  h1 {
    font-size: 1.45rem;
    font-weight: 800;
    letter-spacing: -0.04em;
    margin: 0;
  }

  .vault-sub {
    font-size: 0.84rem;
    color: #94a3b8;
    margin: 0;
  }

  .pin-dots {
    display: flex;
    gap: 0.85rem;
    margin: 1rem 0 0.5rem;
  }

  .pin-dot {
    width: 14px;
    height: 14px;
    border-radius: 999px;
    border: 2px solid #475569;
    background: transparent;
    transition: transform 140ms var(--ease-out, ease-out), background-color 140ms ease, border-color 140ms ease;
  }

  .pin-dot.filled {
    background: #6366f1;
    border-color: #818cf8;
    transform: scale(1.12);
  }

  .pin-dot.error {
    background: #ef4444;
    border-color: #f87171;
  }

  .pin-dots.shake {
    animation: vault-shake 320ms var(--ease-out, ease-out);
  }

  @keyframes vault-shake {
    0%, 100% { transform: translateX(0); }
    25% { transform: translateX(-8px); }
    50% { transform: translateX(8px); }
    75% { transform: translateX(-5px); }
  }

  .vault-error {
    font-size: 0.78rem;
    font-weight: 700;
    color: #fca5a5;
    margin: 0;
  }

  .keypad {
    display: grid;
    grid-template-columns: repeat(3, 74px);
    gap: 0.75rem;
    margin-top: 0.9rem;
  }

  .key {
    height: 64px;
    border-radius: 999px;
    border: 1px solid rgba(148, 163, 184, 0.22);
    background: rgba(30, 41, 59, 0.72);
    color: #f8fafc;
    font-size: 1.4rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    cursor: pointer;
    display: grid;
    place-items: center;
  }

  .key:hover:not(:disabled) {
    background: rgba(51, 65, 85, 0.85);
    border-color: rgba(129, 140, 248, 0.55);
  }

  .key-del {
    font-size: 1.15rem;
    background: transparent;
    border-color: transparent;
  }

  @media (prefers-reduced-motion: reduce) {
    .pin-dots.shake {
      animation: none;
    }
  }

  @media (prefers-reduced-transparency: reduce) {
    .vault-overlay {
      backdrop-filter: none;
      background: #0b1120;
    }
  }
</style>

