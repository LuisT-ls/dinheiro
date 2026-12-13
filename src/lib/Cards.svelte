<script lang="ts">
  import { tick } from 'svelte';
  import {
    deleteCardPurchase,
    financeAction,
    type BankAccount,
    type CreditCard,
    type CardInvoice,
    type CardPurchase,
    type EntryScope,
  } from './api';
  import { buildCardCommitments, hideValues, money, parseTagsInput } from './finance';
  import { currencyInput } from './currencyInput';
  import { lightDismiss } from './lightDismiss';
  import { toast } from './toast';

  export let cards: CreditCard[], purchases: CardPurchase[], invoices: CardInvoice[], accounts: BankAccount[];
  export let selectedAccount = '';
  export let selectedCard = '';
  export let today: string, load: () => Promise<void>;
  export let editPurchase: ((purchase: CardPurchase) => void) | undefined = undefined;

  let dialog: HTMLDialogElement;
  let mode: 'card' | 'edit_card' | 'delete_card' | 'purchase' | 'pay' | 'unpay' | 'link' | 'delete_purchase' = 'card';
  let name = '', category = '', day = '', amount: number | undefined, closing = 25, due: number | undefined, installments = 1;
  let kind: 'fixo' | 'variável' = 'variável', account = '', requestId = '';
  let scope: EntryScope = 'pessoal', tagsInput = '', notes = '';
  let target: CardInvoice | undefined;
  let targetPurchase: CardPurchase | undefined;
  let commitmentScope: 'card' | 'all' = 'card';
  let busy = false, error = '', notice = '';

  $: if (notice) {
    toast.success(notice);
    notice = '';
  }

  $: visibleCards = selectedAccount ? cards.filter((c) => c.account === selectedAccount) : cards;
  $: card = visibleCards.find((c) => c.id === selectedCard) ?? visibleCards[0];
  $: linked = accounts.find((a) => a.id === card?.account);
  $: linkOptions = accounts.filter((a) => !a.archived || a.id === card?.account);
  $: bills = invoices.filter((i) => i.card === card?.id).sort((a, b) => a.closing.localeCompare(b.closing));
  $: active = accounts.filter((a) => !a.archived);
  $: commitments = buildCardCommitments(purchases, invoices, cards, today, commitmentScope === 'card' && card ? card.id : '');
  $: commitmentPeak = Math.max(1, ...commitments.timeline.map((m) => m.amount));
  $: totalFutureCommitted = commitments.timeline.reduce((s, m) => s + m.amount, 0);

  const dateLabel = (d: string) => d.split('-').reverse().join('/');
  function suggestDueDay(closingDay: number) {
    if (!Number.isInteger(closingDay) || closingDay < 1 || closingDay > 31) return;
    const [year, month] = today.split('-').map(Number);
    const lastDay = new Date(year, month, 0).getDate();
    due = new Date(year, month - 1, Math.min(closingDay, lastDay) + 7).getDate();
  }
  function installment(p: CardPurchase, invoice: CardInvoice) {
    const months = (d: string) => Number(d.slice(0, 4)) * 12 + Number(d.slice(5, 7));
    const offset = months(invoice.closing) - months(p.first_closing);
    if (p.card !== invoice.card || offset < 0 || offset >= p.installments) return [];
    return [{ purchase: p, number: offset + 1, amount: Math.floor(p.amount / p.installments) + Number(offset < p.amount % p.installments) }];
  }

  async function open(next: typeof mode, invoice?: CardInvoice, purchase?: CardPurchase) {
    mode = next;
    target = invoice;
    targetPurchase = purchase;
    name = '';
    category = '';
    amount = undefined;
    day = today;
    installments = 1;
    closing = 25;
    suggestDueDay(closing);
    kind = 'variável';
    scope = 'pessoal';
    tagsInput = '';
    notes = '';
    account = active[0]?.id || '';
    error = '';
    notice = '';

    if (next === 'purchase') requestId = crypto.randomUUID();
    if (next === 'card') account = active.find((a) => a.id === selectedAccount)?.id || '';
    if (next === 'edit_card' && card) {
      name = card.name;
      amount = card.limit / 100;
      closing = card.closing;
      due = card.due;
      account = card.account || '';
    }
    if (next === 'link' && card) account = card.account || '';
    if (next === 'pay' && card) account = active.find((a) => a.id === card.account)?.id || active[0]?.id || '';
    await tick();
    dialog.showModal();
  }

  export async function registerPayment(invoice: CardInvoice) {
    selectedAccount = '';
    selectedCard = invoice.card;
    await tick();
    await open('pay', invoice);
  }

  async function save() {
    if (busy) return;
    busy = true;
    error = '';
    const cents = Math.round((amount ?? 0) * 100);
    try {
      if (mode === 'card') {
        const result = await financeAction<{ id: string }>('cards', { name, limit: cents, closing, due, account: account || null });
        selectedCard = result.id;
        notice = 'Cartão cadastrado.';
      } else if (mode === 'edit_card' && card) {
        await financeAction('cards/' + card.id, { name, limit: cents, closing, due, account: account || null }, 'PUT');
        notice = 'Cartão atualizado.';
      } else if (mode === 'delete_card' && card) {
        await financeAction('cards/' + card.id, undefined, 'DELETE');
        selectedCard = '';
        notice = 'Cartão excluído.';
      } else if (mode === 'link' && card) {
        await financeAction('cards/' + card.id + '/account', { account: account || null }, 'PUT');
        if (selectedAccount && account !== selectedAccount) selectedAccount = '';
        notice = 'Vínculo atualizado.';
      } else if (mode === 'purchase' && card) {
        await financeAction('cards/' + card.id + '/purchases', {
          request_id: requestId,
          day,
          description: name,
          category: category.trim() || 'Sem categoria',
          kind,
          amount: cents,
          installments,
          scope,
          tags: parseTagsInput(tagsInput),
          notes: notes.trim() || null,
        });
        notice = 'Compra registrada. As parcelas já estão nas faturas.';
      } else if (mode === 'delete_purchase' && targetPurchase) {
        await deleteCardPurchase(targetPurchase.id);
        notice = 'Compra removida e limite liberado.';
      } else if (mode === 'pay' && target && card) {
        await financeAction('cards/' + card.id + '/invoices/' + target.id + '/pay', { account, day, amount: target.amount });
        notice = 'Fatura paga. O saldo da conta e o limite foram atualizados.';
      } else if (mode === 'unpay' && target && card) {
        await financeAction('cards/' + card.id + '/invoices/' + target.id + '/unpay', {});
        notice = 'Pagamento da fatura estornado. Saldo bancário e limite foram restaurados.';
      }
      dialog.close();
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao salvar.';
    } finally {
      busy = false;
    }
  }
</script>

<section class="wallet" id="credit" tabindex="-1">
  <header>
    <div>
      <small>CRÉDITO</small>
      <h2>Cartões, faturas e parcelas futuras</h2>
    </div>
    <button type="button" class="primary" on:click={() => open('card')}>＋ Novo cartão</button>
  </header>
  {#if notice}<p role="status" class="notice">{notice}</p>{/if}
  {#if selectedAccount}<button type="button" on:click={() => (selectedAccount = '')}>Mostrar todos os cartões</button>{/if}

  {#if card}
    <nav aria-label="Selecionar cartão">
      {#each visibleCards as c}
        <button type="button" aria-pressed={card.id === c.id} on:click={() => (selectedCard = c.id)}>{c.name}</button>
      {/each}
    </nav>

    <div class="connection">
      <span>{linked ? 'Conta vinculada · ' + linked.name + (linked.archived ? ' (arquivada)' : '') : 'Cartão independente'}</span>
      <div class="card-tools">
        <button type="button" title="Vincular conta bancária" on:click={() => open('link')}>🔗 Conta</button>
        <button type="button" title="Editar limite e datas do cartão" on:click={() => open('edit_card')}>✎ Editar</button>
        <button type="button" class="danger-ghost" title="Excluir cartão" on:click={() => open('delete_card')}>🗑 Excluir</button>
      </div>
    </div>

    <div class="overview">
      <div>
        <small>Limite disponível</small>
        <strong>{money(card.limit - card.used, $hideValues)}</strong>
        <small>{money(card.used, $hideValues)} utilizados de {money(card.limit, $hideValues)} ({card.limit > 0 ? Math.round((card.used / card.limit) * 100) : 0}%)</small>
        <progress max={card.limit} value={card.used} aria-label={'Uso do limite de ' + card.name}></progress>
      </div>
      <div>
        <small>Fechamento · dia {card.closing}</small>
        <small>Vencimento · dia {card.due}</small>
      </div>
      <button type="button" class="expense-action" on:click={() => open('purchase')}>＋ Registrar compra</button>
    </div>

    <h3>Faturas</h3>
    {#each bills as bill (bill.id)}
      <article class="bill">
        <details>
          <summary>
            <b>Vence em {dateLabel(bill.due)}</b> · <strong data-flow={bill.paid ? 'neutral' : 'expense'}>{money(bill.amount, $hideValues)}</strong> ·
            <span class="status-tag" class:paid={Boolean(bill.paid)} class:overdue={!bill.paid && bill.due < today}>
              {bill.paid ? 'Paga' : bill.due < today ? 'Em atraso' : bill.closing <= today ? 'Fechada' : 'Aberta'}
            </span>
          </summary>
          <small>Fechamento em {dateLabel(bill.closing)}{bill.paid ? ' · Paga em ' + dateLabel(bill.paid) : ''}</small>
          {#each purchases.flatMap((p) => installment(p, bill)) as line (line.purchase.id + '-' + line.number)}
            <div class="line">
              <div>
                <span>{line.purchase.description}</span>
                <small>
                  {dateLabel(line.purchase.day)} · Parcela {line.number}/{line.purchase.installments} · {line.purchase.category || 'Sem categoria'}
                  {#if line.purchase.scope === 'profissional'} · Profissional{/if}
                </small>
              </div>
              <div class="line-right">
                <b data-flow="expense">{money(line.amount, $hideValues)}</b>
                {#if !bill.paid}
                  {#if editPurchase}
                    <button type="button" class="mini" title="Editar compra" on:click={() => editPurchase?.(line.purchase)}>✎</button>
                  {/if}
                  <button type="button" class="mini danger-ghost" title="Excluir compra" aria-label={'Excluir ' + line.purchase.description} on:click={() => open('delete_purchase', bill, line.purchase)}>✕</button>
                {/if}
              </div>
            </div>
          {/each}
        </details>
        <div class="bill-actions">
          {#if bill.paid}
            <button type="button" class="mini" on:click={() => open('unpay', bill)}>↶ Estornar pagamento</button>
          {:else if bill.closing <= today}
            {#if active.length}
              <button type="button" class="primary" on:click={() => open('pay', bill)}>Registrar pagamento</button>
            {:else}
              <small>Cadastre uma conta bancária para pagar.</small>
            {/if}
          {/if}
        </div>
      </article>
    {:else}
      <p>Registre uma compra para abrir a primeira fatura.</p>
    {/each}

    <section class="commitments" aria-labelledby="commitments-title">
      <header>
        <div>
          <small>PREVISIBILIDADE</small>
          <h3 id="commitments-title">Comprometimento futuro de faturas</h3>
          <small>Total já comprometido nos próximos 8 meses: <b>{money(totalFutureCommitted, $hideValues)}</b></small>
        </div>
        {#if cards.length > 1}
          <div class="scope-switch">
            <button type="button" aria-pressed={commitmentScope === 'card'} on:click={() => (commitmentScope = 'card')}>{card.name}</button>
            <button type="button" aria-pressed={commitmentScope === 'all'} on:click={() => (commitmentScope = 'all')}>Todos os cartões</button>
          </div>
        {/if}
      </header>

      <div class="future-bars">
        {#each commitments.timeline as item}
          <div class="f-col" title={item.label + ': ' + money(item.amount, $hideValues)}>
            <small class="f-val">{item.amount > 0 ? ($hideValues ? '••' : Math.round(item.amount / 100)) : ''}</small>
            <div class="f-track"><i style:height={(item.amount / commitmentPeak) * 100 + '%'}></i></div>
            <b>{item.label}</b>
          </div>
        {/each}
      </div>

      {#if commitments.activeInstallments.length}
        <h4 class="sub-head">Parcelamentos em andamento ({commitments.activeInstallments.length})</h4>
        {#each commitments.activeInstallments as plan (plan.id)}
          <div class="line">
            <div>
              <b>{plan.description}</b>
              <small>
                {plan.cardName} · {plan.category} · Faltam {plan.remainingInstallments} de {plan.totalInstallments} parcelas · termina em {plan.endsMonth.split('-').reverse().join('/')}
              </small>
            </div>
            <div class="right-col">
              <b data-flow="expense">{money(plan.monthlyAmount, $hideValues)}/mês</b>
              <small>Restante: {money(plan.remainingAmount, $hideValues)}</small>
            </div>
          </div>
        {/each}
      {:else}
        <p class="muted">Nenhum parcelamento futuro em aberto.</p>
      {/if}
    </section>
  {:else}
    <p>Cadastre um cartão com seu limite e os dias de fechamento e vencimento.</p>
  {/if}
</section>

<dialog bind:this={dialog} use:lightDismiss={busy} class:wide={mode === 'purchase' || mode === 'card' || mode === 'edit_card'} aria-labelledby="credit-title" on:cancel={(e) => { if (busy) e.preventDefault(); }}>
  <form on:submit|preventDefault={save}>
    <div class="dialog-header">
      <h2 id="credit-title">
        {{
          card: 'Novo cartão',
          edit_card: 'Editar cartão',
          delete_card: 'Excluir cartão',
          purchase: 'Registrar compra',
          delete_purchase: 'Excluir compra no cartão',
          link: 'Conta vinculada',
          pay: 'Registrar pagamento da fatura',
          unpay: 'Estornar pagamento da fatura',
        }[mode]}
      </h2>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={busy} on:click={() => dialog.close()}>&times;</button>
    </div>
    <fieldset disabled={busy}>
      {#if mode === 'delete_card' && card}
        <p>Excluir <strong>{card.name}</strong>?</p>
        <small>Todas as compras e faturas deste cartão serão removidas. Pagamentos de faturas já realizados no extrato bancário permanecem preservados para manter o saldo das contas intacto.</small>
      {:else if mode === 'delete_purchase' && targetPurchase}
        <p>Excluir a compra <strong>{targetPurchase.description}</strong> ({money(targetPurchase.amount)})?</p>
        <small>Todas as {targetPurchase.installments} parcela(s) serão removidas das faturas abertas e o limite será restaurado imediatamente.</small>
      {:else if mode === 'unpay' && target && card}
        <p>Estornar o pagamento da fatura de <strong>{card.name}</strong> ({money(target.amount)})?</p>
        <small>O lançamento de pagamento será removido do extrato bancário, o saldo da conta voltará ao valor anterior e a fatura reabrirá como pendente.</small>
      {:else if mode === 'link' || mode === 'card' || mode === 'edit_card'}
        {#if mode !== 'link'}
          <div class="two-col">
            <label>Nome do cartão<input maxlength="80" required bind:value={name} /></label>
            <label>Limite de crédito (R$)<input inputmode="numeric" required placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: (v) => (amount = v), min: .01, max: 999999999.99 }} /></label>
          </div>
          <div class="three-col">
            <label>Dia do fechamento<input type="number" min="1" max="31" required bind:value={closing} on:input={(event) => { if (mode === 'card') suggestDueDay(event.currentTarget.valueAsNumber); }} /></label>
            <label>Dia do vencimento<input type="number" min="1" max="31" required bind:value={due} aria-describedby="due-day-hint" /></label>
            <label>
              Conta bancária
              <select bind:value={account}>
                <option value="">Cartão independente</option>
                {#each (mode === 'edit_card' ? linkOptions : active) as a}
                  <option value={a.id}>{a.name}{a.archived ? ' · Arquivada' : ''}</option>
                {/each}
              </select>
            </label>
          </div>
          <small id="due-day-hint">Ao alterar o fechamento de um cartão novo, sugerimos sete dias depois. A conta vinculada será sugerida no pagamento da fatura.</small>
        {:else}
          <label>
            Conta bancária
            <select bind:value={account}>
              <option value="">Cartão independente</option>
              {#each linkOptions as a}
                <option value={a.id}>{a.name}{a.archived ? ' · Arquivada' : ''}</option>
              {/each}
            </select>
          </label>
          <small>A conta vinculada reúne as funções débito e crédito e será sugerida no pagamento da fatura.</small>
        {/if}
      {:else if mode === 'pay' && target && card}
        <small>Informe o pagamento realizado no banco para atualizar sua conta e liberar o limite.</small>
        <p>{card.name} · <b>{money(target.amount)}</b> · vencimento em {dateLabel(target.due)}</p>
        <div class="two-col">
          <label>Conta para débito<select required bind:value={account}>{#each active as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
          <label>Data do pagamento<input type="date" required min={target.closing} max={today} bind:value={day} /></label>
        </div>
      {:else if mode === 'purchase'}
        <div class="three-col">
          <label>Valor total (R$)<input inputmode="numeric" required placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: (v) => (amount = v), min: .01, max: 999999999.99 }} /></label>
          <label>Data da compra<input type="date" max={today} required bind:value={day} /></label>
          <label>Parcelas<input type="number" min="1" max="48" required bind:value={installments} /></label>
        </div>
        <div class="two-col">
          <label>Descrição da compra<input maxlength="160" required bind:value={name} /></label>
          <label>Categoria<input list="finance-categories" maxlength="60" bind:value={category} placeholder="Ex. Alimentação" /></label>
        </div>
        <div class="three-col">
          <label>Tipo de gasto<select bind:value={kind}><option value="variável">Variável</option><option value="fixo">Fixo</option></select></label>
          <label>Escopo<select bind:value={scope}><option value="pessoal">Pessoal</option><option value="profissional">Profissional</option></select></label>
          <label>Tags (vírgula)<input maxlength="120" bind:value={tagsInput} placeholder="viagem, trabalho" /></label>
        </div>
        <label>Observações (opcional)<input maxlength="500" bind:value={notes} /></label>
      {/if}
      {#if error}<p role="alert">{error}</p>{/if}
      <footer>
        <!-- svelte-ignore a11y_autofocus -->
        <button type="button" autofocus={mode === 'delete_card' || mode === 'delete_purchase' || mode === 'unpay'} on:click={() => dialog.close()}>Cancelar</button>
        <button type="submit" class="primary" class:danger={mode === 'delete_card' || mode === 'delete_purchase' || mode === 'unpay'}>
          {busy ? 'Processando…' : mode === 'pay' ? 'Confirmar pagamento' : mode === 'unpay' ? 'Estornar' : mode === 'delete_card' || mode === 'delete_purchase' ? 'Excluir' : 'Salvar'}
        </button>
      </footer>
    </fieldset>
  </form>
</dialog>

<style>
  .notice { background: var(--soft, #f6f7fb); border-left: 3px solid #368b70; border-radius: 8px; padding: .85rem 1rem; margin: .75rem 0; }
  .expense-action { color: var(--finance-expense); background: var(--finance-expense-soft); }
  .connection { margin: .75rem 0; }
  .card-tools, .bill-actions, .line-right, .scope-switch { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }
  .wallet, dialog { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.55rem); margin-top: 1rem; }
  header, footer, .overview, .line, nav, .bill, .connection { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  nav { justify-content: flex-start; margin: 1rem 0; }
  .overview { background: var(--soft, #f4f4fc); border-radius: 12px; padding: 1rem; margin-bottom: 1rem; }
  .overview strong { display: block; font-size: 1.6rem; }
  .overview progress { width: 220px; max-width: 100%; height: 6px; accent-color: #6b5bd2; margin-top: .4rem; display: block; }
  small { display: block; color: var(--muted, #56647c); font-size: .8rem; }
  h2 { font-size: 1.3rem; font-weight: 750; }
  h3 { font-weight: 700; margin-top: .5rem; }
  .sub-head { font-size: .85rem; font-weight: 700; margin: 1.1rem 0 .4rem; }
  .bill, .line { border-top: 1px solid var(--line, #e0e3eb); padding: .75rem 0; }
  details { flex: 1; min-width: min(100%, 240px); }
  summary { cursor: pointer; }
  .status-tag { display: inline-block; padding: .1rem .45rem; border-radius: 99px; font-size: .72rem; font-weight: 700; background: var(--soft); color: var(--muted); }
  .status-tag.paid { background: var(--finance-income-soft); color: var(--finance-income); }
  .status-tag.overdue { background: var(--finance-expense-soft); color: var(--finance-expense); }
  button, input, select { color: inherit; background: var(--card, #fff); border: 1px solid var(--line, #cbd3df); border-radius: 9px; padding: .52rem .75rem; font-size: .84rem; font-weight: 600; cursor: pointer; }
  .mini { padding: .3rem .55rem; font-size: .76rem; }
  .primary, button[aria-pressed=true] { background: #4940bb; color: white; border-color: #4940bb; }
  button.danger { background: #a42137; color: white; border-color: #a42137; }
  .danger-ghost { color: var(--finance-expense); }
  .commitments { margin-top: 1.5rem; padding-top: 1.25rem; border-top: 1px solid var(--line, #dce1ec); }
  .future-bars { display: grid; grid-template-columns: repeat(8, minmax(0, 1fr)); gap: .5rem; margin-top: 1rem; height: 130px; align-items: end; }
  .f-col { display: flex; flex-direction: column; align-items: center; height: 100%; justify-content: flex-end; gap: .25rem; }
  .f-track { width: 100%; max-width: 28px; flex: 1; display: flex; align-items: flex-end; background: var(--soft, #f3f4f8); border-radius: 6px; overflow: hidden; }
  .f-track i { width: 100%; background: var(--finance-expense-chart); border-radius: 6px 6px 0 0; min-height: 2px; }
  .f-col b { font-size: .7rem; color: var(--muted); }
  .f-val { font-size: .68rem; }
  .right-col { text-align: right; }
  .muted { color: var(--muted); font-size: .85rem; margin-top: .75rem; }
  dialog { margin: auto; width: min(94vw, 460px); max-height: 92vh; color: inherit; }
  dialog.wide { width: min(95vw, 700px); }
  dialog:modal { overscroll-behavior: contain; }
  dialog::backdrop { overflow: hidden; overscroll-behavior: contain; }
  fieldset, label { display: grid; gap: .32rem; min-width: 0; }
  fieldset { gap: .7rem; margin-top: .85rem; border: 0; padding: 0; }
  label { font-size: .82rem; font-weight: 650; }
  .two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .7rem; }
  .three-col { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .7rem; }
  @media (max-width: 640px) { .future-bars { grid-template-columns: repeat(4, minmax(0, 1fr)); height: auto; } .f-col { height: 95px; } .two-col, .three-col { grid-template-columns: 1fr; } }
</style>
