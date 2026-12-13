<script lang="ts">
  import { tick } from 'svelte';
  import { financeAction, type BankAccount, type CreditCard, type CardInvoice, type Currency } from './api';
  import { accountTypeLabels, DEFAULT_FX_RATES, hideValues, isReserveType, money, toBrlCents } from './finance';
  import { currencyInput } from './currencyInput';
  import { lightDismiss } from './lightDismiss';
  import { toast } from './toast';

  export let accounts: BankAccount[], cards: CreditCard[], invoices: CardInvoice[];
  export let balances: Map<string, number>, busy: boolean, today: string;
  export let fxRates: Record<Currency, number> = DEFAULT_FX_RATES;
  export let load: () => Promise<void>;
  export let create: () => void, transfer: () => void;
  export let manage: (action: 'edit' | 'clear' | 'delete' | 'archive', account: BankAccount) => void;
  export let statement: (account: BankAccount) => void, spend: (account: BankAccount) => void;
  export let credit: (account: BankAccount, card: CreditCard) => void;

  let archived = false, search = '';
  let reconcileDialog: HTMLDialogElement;
  let reconciling: BankAccount | undefined;
  let targetBalance: number | undefined;
  let reconcileDay = '', reconcileDesc = 'Ajuste de conciliação', reconcileError = '', reconcileNotice = '', saving = false;

  $: if (reconcileNotice) {
    toast.success(reconcileNotice);
    reconcileNotice = '';
  }

  function dismissMenu(node: HTMLDetailsElement) {
    const outside = (event: PointerEvent) => {
      if (!node.contains(event.target as Node)) node.open = false;
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && node.open) {
        node.open = false;
        node.querySelector('summary')?.focus();
      }
    };
    document.addEventListener('pointerdown', outside);
    node.addEventListener('keydown', escape);
    return {
      destroy() {
        document.removeEventListener('pointerdown', outside);
        node.removeEventListener('keydown', escape);
      },
    };
  }

  async function openReconcile(acc: BankAccount) {
    reconciling = acc;
    targetBalance = (balances.get(acc.id) ?? 0) / 100;
    reconcileDay = today;
    reconcileDesc = 'Ajuste de conciliação';
    reconcileError = '';
    reconcileNotice = '';
    await tick();
    reconcileDialog.showModal();
  }

  async function saveReconcile() {
    if (!reconciling || saving) return;
    saving = true;
    reconcileError = '';
    try {
      const targetCents = Math.round((targetBalance ?? 0) * 100);
      const res = await financeAction<{ adjusted: boolean; diff: number }>(
        `accounts/${encodeURIComponent(reconciling.id)}/reconcile`,
        { target_balance: targetCents, day: reconcileDay || today, description: reconcileDesc.trim() || 'Ajuste de conciliação' },
      );
      reconcileDialog.close();
      if (res.adjusted) {
        await load();
        reconcileNotice = `Saldo de ${reconciling.name} ajustado (${res.diff > 0 ? '+' : '−'}${money(Math.abs(res.diff))}).`;
      } else {
        reconcileNotice = `O saldo de ${reconciling.name} já está batendo com o banco.`;
      }
    } catch (e) {
      reconcileError = e instanceof Error ? e.message : 'Falha ao conciliar saldo.';
    } finally {
      saving = false;
    }
  }

  $: active = accounts.filter((a) => !a.archived);
  $: archivedCount = accounts.length - active.length;
  $: visible = accounts.filter(
    (a) => Boolean(a.archived) === archived && a.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
  );
  $: liquidTotal = active.filter((a) => !isReserveType(a.type)).reduce((sum, a) => sum + toBrlCents(balances.get(a.id) || 0, a.currency, fxRates), 0);
  $: reserveTotal = active.filter((a) => isReserveType(a.type)).reduce((sum, a) => sum + toBrlCents(balances.get(a.id) || 0, a.currency, fxRates), 0);
  $: openDebt = invoices.filter((i) => !i.paid).reduce((sum, i) => sum + i.amount, 0);
  $: netWorth = liquidTotal + reserveTotal - openDebt;
  $: reconcileDiff = reconciling ? Math.round((targetBalance ?? 0) * 100) - (balances.get(reconciling.id) ?? 0) : 0;

  const icons = {
    edit: 'm4 16-1 5 5-1L20 8l-4-4zm9-9 4 4',
    archive: 'M3 3h18v5H3zM5 8v12h14V8m-10 4h6',
    clear: 'm3 14 11-11 7 7-11 11H8zm5-5 7 7m-5 5h11',
    delete: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  };
  const actionLabels = { edit: 'Editar conta', archive: 'Arquivar conta', clear: 'Limpar extrato', delete: 'Excluir conta' };
</script>

<section aria-labelledby="accounts-title">
  <header>
    <div>
      <h2 id="accounts-title">Suas contas e patrimônio</h2>
      <p>Separe dinheiro livre, reservas e investimentos, e bata o saldo real com seu banco.</p>
    </div>
    <div class="actions">
      <button type="button" disabled={active.length < 2 || busy} on:click={transfer} title={active.length < 2 ? 'Cadastre duas contas ativas para transferir' : undefined}>⇄ Transferir</button>
      <button type="button" class="primary" disabled={busy} on:click={create}>＋ Adicionar conta</button>
    </div>
  </header>

  {#if reconcileNotice}<p role="status" class="notice">{reconcileNotice}</p>{/if}

  {#if accounts.length}
    <div class="summary-grid">
      <article class="summary-card">
        <small>Livre para uso (corrente / carteira / benefícios)</small>
        <strong class:negative={liquidTotal < 0}>{money(liquidTotal, $hideValues)}</strong>
        <small>{active.filter((a) => !isReserveType(a.type)).length} conta(s) líquida(s)</small>
      </article>
      <article class="summary-card">
        <small>Reservas e investimentos</small>
        <strong data-flow="income">{money(reserveTotal, $hideValues)}</strong>
        <small>{active.filter((a) => isReserveType(a.type)).length} conta(s) de patrimônio</small>
      </article>
      <article class="summary-card highlight">
        <small>Patrimônio líquido (contas − faturas em aberto)</small>
        <strong class:negative={netWorth < 0}>{money(netWorth, $hideValues)}</strong>
        <small>{openDebt > 0 ? `Descontando ${money(openDebt, $hideValues)} em faturas abertas` : 'Sem faturas pendentes'}</small>
      </article>
    </div>

    <div class="tools">
      <div class="switch" aria-label="Situação das contas">
        <button type="button" aria-pressed={!archived} on:click={() => (archived = false)}>Ativas <span>{active.length}</span></button>
        <button type="button" aria-pressed={archived} on:click={() => (archived = true)}>Arquivadas <span>{archivedCount}</span></button>
      </div>
      {#if accounts.length > 4 || search}
        <input type="search" placeholder="Buscar conta" aria-label="Buscar conta pelo nome" bind:value={search} />
      {/if}
    </div>

    <div class="grid">
      {#each visible as account (account.id)}
        {@const linked = cards.filter((c) => c.account === account.id)}
        {@const accType = account.type || 'checking'}
        <article class="account-card">
          <div class="card-heading">
            <span class="avatar" class:reserve={isReserveType(accType)} aria-hidden="true">{account.name.trim().slice(0, 2).toLocaleUpperCase()}</span>
            <div class="title-wrap">
              <h3>{account.name}</h3>
              <span class="type-pill" class:reserve-pill={isReserveType(accType)}>{accountTypeLabels[accType]}</span>
              {#if account.currency && account.currency !== 'BRL'}<span class="type-pill">{account.currency}</span>{/if}
            </div>
            <details class="options" use:dismissMenu>
              <summary aria-label={'Gerenciar ' + account.name} title="Gerenciar conta">•••</summary>
              <div class="icon-actions">
                {#each Object.entries(icons) as [action, path]}
                  <button
                    type="button"
                    disabled={busy}
                    title={action === 'archive' && account.archived ? 'Reativar conta' : actionLabels[action as keyof typeof actionLabels]}
                    aria-label={(action === 'archive' && account.archived ? 'Reativar conta' : actionLabels[action as keyof typeof actionLabels]) + ' ' + account.name}
                    class:destructive={action === 'delete' || action === 'clear'}
                    on:click={() => manage(action as 'edit' | 'clear' | 'delete' | 'archive', account)}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
                  </button>
                {/each}
              </div>
            </details>
          </div>

          <div class="bank-balance">
            <small>Saldo em conta</small>
            <strong class:negative={(balances.get(account.id) || 0) < 0}>{money(balances.get(account.id) || 0, $hideValues, account.currency || 'BRL')}</strong>
            {#if account.currency && account.currency !== 'BRL'}
              <small>≈ {money(toBrlCents(balances.get(account.id) || 0, account.currency, fxRates), $hideValues)} em BRL</small>
            {/if}
          </div>

          <div class="card-actions">
            <button type="button" on:click={() => statement(account)}>Extrato →</button>
            {#if !account.archived}
              <button type="button" class="spend" disabled={busy} on:click={() => spend(account)}>＋ Gasto</button>
              <button type="button" class="reconcile-btn" disabled={busy} on:click={() => openReconcile(account)} title="Informar o saldo real do banco e ajustar diferença">⚖ Ajustar saldo</button>
            {/if}
          </div>

          {#if linked.length}
            <div class="credit">
              <h4>Crédito vinculado</h4>
              {#each linked as card}
                {@const outstanding = invoices.filter((i) => i.card === card.id && !i.paid).sort((a, b) => a.due.localeCompare(b.due))[0]}
                <button type="button" class="credit-link" on:click={() => credit(account, card)}>
                  <div><b>{card.name}</b><span aria-hidden="true">↗</span></div>
                  <div><small>Limite disponível</small><strong>{money(card.limit - card.used, $hideValues)}</strong></div>
                  <progress max={card.limit} value={card.used} aria-label={'Limite utilizado de ' + card.name}></progress>
                  <small data-flow={outstanding ? 'expense' : undefined}>
                    {outstanding ? 'Próxima fatura · ' + money(outstanding.amount, $hideValues) + ' · ' + outstanding.due.split('-').reverse().join('/') : 'Nenhuma fatura pendente'}
                  </small>
                </button>
              {/each}
            </div>
          {/if}
        </article>
      {:else}
        <div class="empty">
          <h3>{search ? 'Nenhuma conta encontrada' : archived ? 'Nenhuma conta arquivada' : 'Todas as contas estão arquivadas'}</h3>
          <p>{search ? 'Tente outro nome.' : archived ? 'As contas arquivadas ficam disponíveis aqui para consulta.' : 'Abra Arquivadas para reativar uma conta ou cadastre uma nova.'}</p>
          {#if search}<button type="button" on:click={() => (search = '')}>Limpar busca</button>{/if}
        </div>
      {/each}
    </div>
  {:else}
    <div class="empty">
      <h3>Adicione sua primeira conta</h3>
      <p>Informe o nome, o tipo (corrente, reserva, investimentos…) e o saldo atual para começar.</p>
      <button type="button" class="primary" on:click={create}>Adicionar conta</button>
    </div>
  {/if}
</section>

<dialog bind:this={reconcileDialog} use:lightDismiss={saving} aria-labelledby="reconcile-title" on:cancel={(e) => { if (saving) e.preventDefault(); }}>
  <form on:submit|preventDefault={saveReconcile}>
    <div class="dialog-header">
      <h2 id="reconcile-title">Bater saldo com o banco</h2>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={saving} on:click={() => reconcileDialog.close()}>&times;</button>
    </div>
    <fieldset disabled={saving}>
      {#if reconciling}
        <p><strong>{reconciling.name}</strong> · Saldo atual no app: <b>{money(balances.get(reconciling.id) ?? 0, $hideValues)}</b></p>
        <label>
          Saldo real no banco (R$)
          <input required type="text" inputmode="decimal" placeholder="R$ 0,00" use:currencyInput={{ value: targetBalance, change: (v) => (targetBalance = v), min: -999999999.99, max: 999999999.99 }} />
        </label>
        <div class="diff-box">
          <small>Diferença calculada</small>
          {#if reconcileDiff === 0}
            <b>Sem diferença — o saldo já está conciliado.</b>
          {:else}
            <strong data-flow={reconcileDiff > 0 ? 'income' : 'expense'}>
              {reconcileDiff > 0 ? '+' : '−'} {money(Math.abs(reconcileDiff))}
            </strong>
            <small>Será criado um lançamento de {reconcileDiff > 0 ? 'entrada' : 'saída'} na categoria Ajuste.</small>
          {/if}
        </div>
        <label>Data do ajuste<input type="date" required bind:value={reconcileDay} /></label>
        <label>Descrição<input required maxlength="160" bind:value={reconcileDesc} /></label>
      {/if}
      {#if reconcileError}<p role="alert">{reconcileError}</p>{/if}
      <div class="actions">
        <button type="button" on:click={() => reconcileDialog.close()}>Cancelar</button>
        <button type="submit" class="primary" disabled={reconcileDiff === 0}>{saving ? 'Ajustando…' : 'Aplicar ajuste'}</button>
      </div>
    </fieldset>
  </form>
</dialog>

<style>
  header, .actions, .tools, .card-heading, .card-actions, .credit-link > div { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
  header, .tools { flex-wrap: wrap; }
  header { margin-bottom: 1.5rem; }
  h2 { font-size: 1.65rem; font-weight: 750; letter-spacing: -.04em; }
  p, small { color: var(--muted, #56647c); }
  p { font-size: .9rem; margin-top: .35rem; }
  small { display: block; font-size: .78rem; }
  .notice { background: var(--soft, #f6f7fb); border-left: 3px solid #368b70; border-radius: 8px; padding: .9rem 1rem; margin-bottom: 1rem; color: inherit; }
  button, input, summary { font: inherit; color: inherit; }
  button, input { border: 1px solid var(--line, #dce1ec); background: var(--card, #fff); border-radius: 10px; padding: .6rem .85rem; font-size: .85rem; }
  button { cursor: pointer; font-weight: 600; min-height: 44px; }
  button:hover:not(:disabled) { border-color: #8775d5; background: var(--soft, #f5f4fc); }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .primary { background: #5544bd; color: white; border-color: #5544bd; }
  .primary:hover:not(:disabled) { background: #47369f; }
  .summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap: 1rem; margin-bottom: 1.5rem; }
  .summary-card { padding: 1.25rem 1.4rem; border: 1px solid var(--line, #dce1ec); border-radius: 16px; background: var(--card, #fff); display: grid; gap: .4rem; }
  .summary-card strong { font-size: 1.65rem; letter-spacing: -.04em; }
  .summary-card.highlight { background: linear-gradient(125deg, #272557, #463da1); color: white; border: 0; }
  .summary-card.highlight small { color: #dbdafa; }
  .tools { margin-bottom: 1rem; }
  .switch { display: flex; gap: .25rem; }
  .switch button { background: transparent; border-color: transparent; }
  .switch button[aria-pressed=true] { background: var(--soft, #eeeaf9); border-color: var(--line, #dce1ec); }
  .switch span { font-size: .75rem; margin-left: .5rem; color: var(--muted, #56647c); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 310px), 1fr)); gap: 1.25rem; align-items: start; }
  .account-card { border: 1px solid var(--line, #dce1ec); border-radius: 18px; background: var(--card, #fff); overflow: visible; padding: 1.25rem; }
  .avatar { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 12px; background: var(--soft, #efecfa); font-size: .8rem; font-weight: 750; flex-shrink: 0; }
  .avatar.reserve { background: var(--finance-income-soft); color: var(--finance-income); }
  .title-wrap { flex: 1; min-width: 0; }
  h3 { font-weight: 700; font-size: 1rem; overflow-wrap: anywhere; }
  .type-pill { display: inline-block; margin-top: .2rem; font-size: .7rem; font-weight: 650; padding: .12rem .5rem; border-radius: 99px; background: var(--soft, #f3f4f8); color: var(--muted, #56647c); }
  .reserve-pill { background: var(--finance-income-soft); color: var(--finance-income); }
  .bank-balance { margin: 1.3rem 0 1.1rem; }
  .bank-balance strong { display: block; font-size: 1.8rem; letter-spacing: -.04em; font-weight: 700; }
  .negative { color: var(--finance-expense); }
  .card-actions { flex-wrap: wrap; gap: .5rem; }
  .card-actions button { flex: 1; min-width: max-content; padding: .55rem .7rem; font-size: .8rem; }
  .spend { color: var(--finance-expense); background: var(--finance-expense-soft); }
  .reconcile-btn { flex-basis: 100%; }
  .credit { border-top: 1px solid var(--line, #dce1ec); margin-top: 1.25rem; padding-top: 1rem; }
  h4 { font-size: .72rem; font-weight: 600; color: var(--muted, #56647c); margin-bottom: .6rem; }
  .credit-link { width: 100%; text-align: left; background: var(--soft, #f7f8fc); border: 0; margin-top: .5rem; padding: 1rem; }
  .credit-link > div + div { margin-top: .7rem; }
  .credit-link strong { font-size: .95rem; }
  progress { width: 100%; height: 5px; accent-color: #8775d5; display: block; margin: .65rem 0; }
  .credit-link > small { font-size: .72rem; }
  .options { position: relative; }
  .options summary { list-style: none; cursor: pointer; padding: .6rem; min-width: 44px; min-height: 44px; text-align: center; border-radius: 8px; }
  .options summary::-webkit-details-marker { display: none; }
  .options[open] summary { background: var(--soft, #f5f4fc); }
  .icon-actions { position: absolute; right: 0; top: 100%; z-index: 5; display: flex; gap: .25rem; padding: .5rem; background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 12px; box-shadow: 0 8px 24px #0002; }
  .icon-actions button { padding: .6rem; width: 44px; }
  .icon-actions svg { width: 20px; height: 20px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
  .destructive { color: var(--finance-expense); }
  .empty { grid-column: 1 / -1; text-align: center; border: 1px dashed var(--line, #dce1ec); border-radius: 16px; padding: 3rem 1.5rem; }
  .empty p { max-width: 30rem; margin: .7rem auto 1rem; }
  dialog { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.55rem); width: min(94vw, 440px); max-height: 90vh; margin: auto; color: inherit; }
  dialog:modal { overscroll-behavior: contain; }
  dialog::backdrop { overflow: hidden; overscroll-behavior: contain; }
  fieldset, label { display: grid; gap: .4rem; }
  fieldset { gap: .85rem; margin-top: 1rem; border: 0; padding: 0; }
  label { font-size: .85rem; font-weight: 650; }
  .diff-box { background: var(--soft, #f5f6fa); border-radius: 10px; padding: .85rem; display: grid; gap: .25rem; }
  @media (min-width: 1100px) { .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
  @media (max-width: 480px) { .actions { width: 100%; } .actions button { flex: 1; } .account-card { padding: 1rem; } }
</style>
