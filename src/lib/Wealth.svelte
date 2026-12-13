<script lang="ts">
  import { onMount, tick } from 'svelte';
  import {
    exportFinanceBackup,
    financeAction,
    getOpenFinanceStatus,
    restoreFinanceBackup,
    type AssetClass,
    type BankAccount,
    type Currency,
    type DebtItem,
    type FxRatesResponse,
    type Investment,
    type LoanType,
    type OpenFinanceStatus,
    type SinkingFund,
  } from './api';
  import {
    simulateDebtPayoff,
    simulateFire,
    simulateLoanAmortization,
    simulateLoanRefinance,
  } from './analytics';
  import { assetClassLabels, DEFAULT_FX_RATES, hideValues, money, toBrlCents } from './finance';
  import { exportJsonBackup } from './financeExport';
  import { currencyInput } from './currencyInput';
  import { lightDismiss } from './lightDismiss';
  import HoldButton from './HoldButton.svelte';
  import { toast } from './toast';

  export let accounts: BankAccount[], investments: Investment[] = [], debts: DebtItem[] = [], sinkingFunds: SinkingFund[] = [];
  export let fx: FxRatesResponse | null = null;
  export let netWorth: number, avgMonthlyBurn: number, today: string;
  export let load: () => Promise<void>;
  export let initialTab: 'Investimentos' | 'Dívidas' | 'FIRE' | 'Sazonais' | 'Conexões' = 'Investimentos';
  export let openAssistant: (() => void) | undefined = undefined;

  type WealthTab = 'Investimentos' | 'Dívidas' | 'FIRE' | 'Sazonais' | 'Conexões';
  const tabs: { id: WealthTab; label: string }[] = [
    { id: 'Dívidas', label: 'Empréstimos & Dívidas' },
    { id: 'Investimentos', label: 'Investimentos' },
    { id: 'FIRE', label: 'Simulador FIRE' },
    { id: 'Sazonais', label: 'Despesas Sazonais' },
    { id: 'Conexões', label: 'Open Finance & Backup' },
  ];
  const loanTypeLabels: Record<LoanType, string> = {
    pessoal: 'Empréstimo pessoal',
    consignado: 'Consignado',
    financiamento: 'Financiamento',
    cartao: 'Parcelamento de cartão',
    familiar: 'Empréstimo familiar',
    outro: 'Outro',
  };
  let tab: WealthTab = initialTab;
  $: if (initialTab) tab = initialTab;
  let notice = '', error = '', busy = false;

  $: fxRates = fx?.rates ?? DEFAULT_FX_RATES;
  $: activeAccounts = accounts.filter((a) => !a.archived);

  // ---- Investments metrics ----
  $: invCostBrl = investments.reduce((s, i) => s + toBrlCents(Math.round(i.quantity * i.avg_price), i.currency, fxRates), 0);
  $: invValueBrl = investments.reduce((s, i) => s + toBrlCents(Math.round(i.quantity * i.current_price), i.currency, fxRates), 0);
  $: invGain = invValueBrl - invCostBrl;
  $: invGainPct = invCostBrl > 0 ? ((invGain / invCostBrl) * 100).toFixed(1) : '0.0';
  $: estimatedPassiveMonthly = investments.reduce((s, i) => {
    const val = toBrlCents(Math.round(i.quantity * i.current_price), i.currency, fxRates);
    return s + Math.round((val * ((i.annual_yield_pct || 0) / 100)) / 12);
  }, 0);
  $: totalDividends = investments.reduce((s, i) => s + (i.dividends || []).reduce((ds, d) => ds + d.amount, 0), 0);
  $: allocation = (() => {
    const map = new Map<AssetClass, number>();
    for (const i of investments) {
      const val = toBrlCents(Math.round(i.quantity * i.current_price), i.currency, fxRates);
      map.set(i.asset_class, (map.get(i.asset_class) ?? 0) + val);
    }
    return [...map.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([cls, val]) => ({ cls, val, pct: invValueBrl > 0 ? Math.round((val / invValueBrl) * 100) : 0 }));
  })();

  // ---- Debt Simulator ----
  let extraMonthly = 300;
  $: totalDebtBalance = debts.reduce((s, d) => s + d.balance, 0);
  $: totalMinPayments = debts.reduce((s, d) => s + d.min_payment, 0);
  $: snowball = simulateDebtPayoff(debts, Math.round(extraMonthly * 100), 'snowball');
  $: avalanche = simulateDebtPayoff(debts, Math.round(extraMonthly * 100), 'avalanche');

  // ---- FIRE Simulator ----
  let fireContribution = 1500;
  let fireRealReturn = 6.5;
  let fireMonthlyTarget = Math.max(3000, Math.round((avgMonthlyBurn || 400000) / 100));
  let fireSwr = 4.0;
  $: fireSim = simulateFire({
    currentPortfolio: Math.max(0, netWorth),
    monthlyContribution: Math.round(fireContribution * 100),
    annualRealReturnPct: fireRealReturn,
    targetMonthlySpend: Math.round(fireMonthlyTarget * 100),
    withdrawalRatePct: fireSwr,
    startYear: Number(today.slice(0, 4)),
    horizonYears: 30,
  });
  $: fireMaxVal = Math.max(1, fireSim.targetCapital, ...fireSim.points.map((p) => p.portfolio));
  $: firePolyline = fireSim.points
    .map((p, idx) => {
      const x = 24 + (idx / Math.max(1, fireSim.points.length - 1)) * 632;
      const y = 172 - (p.portfolio / fireMaxVal) * 150;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  $: fireTargetY = 172 - (fireSim.targetCapital / fireMaxVal) * 150;

  // ---- Sinking Funds ----
  function monthsToDue(dueDate: string): number {
    const [ty, tm] = today.split('-').map(Number);
    const [dy, dm] = dueDate.split('-').map(Number);
    return Math.max(1, (dy - ty) * 12 + (dm - tm));
  }
  $: monthlyInvisibleCost = sinkingFunds.reduce((s, f) => {
    const rem = Math.max(0, f.target_amount - f.saved_amount);
    return s + Math.ceil(rem / monthsToDue(f.due_date));
  }, 0);

  // ---- Interactive Single-Loan Amortization & Refinance Simulator ----
  let simDebtId = '';
  let simLumpSum: number | undefined = 0;
  let showRefi = false;
  let refiRatePct = 1.5;
  let refiFees: number | undefined = 0;

  $: activeDebtsList = debts.filter((d) => d.balance > 0);
  $: if (activeDebtsList.length && !activeDebtsList.some((d) => d.id === simDebtId)) {
    const top = [...activeDebtsList].sort((a, b) => b.interest_rate_monthly - a.interest_rate_monthly)[0];
    simDebtId = top?.id || '';
    refiRatePct = top ? Math.max(0.5, Number((top.interest_rate_monthly * 0.65).toFixed(2))) : 1.5;
  }
  $: simDebt = activeDebtsList.find((d) => d.id === simDebtId) || null;
  $: amortSim = simDebt
    ? simulateLoanAmortization(simDebt, Math.round(extraMonthly * 100), Math.round((simLumpSum || 0) * 100), today)
    : null;
  $: refiSim = simDebt
    ? simulateLoanRefinance(simDebt, refiRatePct, Math.round((refiFees || 0) * 100))
    : null;

  // ---- Open Finance & Backup Restore ----
  let openFinance: OpenFinanceStatus | null = null;
  let pluggyItemId = '', pluggyAccountId = '';
  let restoreMode: 'merge' | 'replace' = 'merge';
  let restoreInput: HTMLInputElement;
  let pendingReplaceData: Record<string, unknown> | null = null;
  let pendingReplaceFile = '';

  $: if (notice) {
    toast.success(notice);
    notice = '';
  }

  onMount(async () => {
    try {
      openFinance = await getOpenFinanceStatus();
      pluggyAccountId = activeAccounts[0]?.id || '';
    } catch {
      openFinance = null;
    }
  });

  async function syncPluggy() {
    if (!pluggyItemId.trim() || !pluggyAccountId || busy) return;
    busy = true;
    error = '';
    try {
      const res = await financeAction<{ imported: number; scanned: number }>('open-finance/sync', {
        item_id: pluggyItemId.trim(),
        account_id: pluggyAccountId,
      });
      await load();
      notice = `Sincronização concluída: ${res.imported} nova(s) transação(ões) importada(s) de ${res.scanned} lidas.`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao sincronizar com Open Finance.';
    } finally {
      busy = false;
    }
  }

  async function handleRestoreFile() {
    const file = restoreInput?.files?.[0];
    if (!file || busy) return;
    error = '';
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (restoreMode === 'replace') {
        pendingReplaceData = parsed;
        pendingReplaceFile = file.name;
        return;
      }
      await executeRestore(parsed, 'merge');
    } catch (e) {
      error = e instanceof Error ? e.message : 'Arquivo JSON de backup inválido.';
    } finally {
      if (restoreInput) restoreInput.value = '';
    }
  }

  async function executeRestore(parsed: Record<string, unknown>, mode: 'merge' | 'replace') {
    busy = true;
    error = '';
    try {
      const res = await restoreFinanceBackup(parsed, mode);
      pendingReplaceData = null;
      pendingReplaceFile = '';
      await load();
      notice = `Backup restaurado (${mode === 'replace' ? 'substituição total' : 'mesclagem'}): ${res.total} registro(s) processado(s).`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao restaurar backup.';
    } finally {
      busy = false;
    }
  }

  async function downloadBackupNow() {
    try {
      const data = await exportFinanceBackup();
      exportJsonBackup(data);
      notice = 'Backup completo JSON baixado.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao exportar backup.';
    }
  }

  // ---- Shared Modal for Investments, Dividends, Debts, Debt Pay, Sinking Funds ----
  type ModalMode = 'inv' | 'div' | 'debt' | 'debt_pay' | 'sinking' | 'sinking_add';
  let dialog: HTMLDialogElement;
  let modalMode: ModalMode = 'inv';
  let modalError = '';

  let editingInv: Investment | undefined;
  let invName = '', invTicker = '', invClass: AssetClass = 'renda_fixa', invInstitution = '', invQty = 1;
  let invAvg: number | undefined, invCur: number | undefined, invCurrency: Currency = 'BRL', invYield: number | undefined, invNotes = '';
  let divDay = today, divAmount: number | undefined, divKind: 'dividendo' | 'jcp' | 'rendimento' | 'aluguel' = 'rendimento', divAccount = '', divRecordEntry = true;

  let editingDebt: DebtItem | undefined;
  let debtName = '', debtType: LoanType = 'pessoal', debtBalance: number | undefined, debtOriginal: number | undefined;
  let debtRate = 2.5, debtMin: number | undefined, debtTotalInst: number | undefined, debtPaidInst = 0;
  let debtDue: number | undefined = 10, debtCreditor = '', debtNotes = '', debtSchedule = true, debtAccount = '';
  let debtPayAmount: number | undefined, debtPayDay = today, debtPayKind: 'installment' | 'extra' = 'installment', debtPayAccount = '', debtPayRecord = true;

  let editingSinking: SinkingFund | undefined;
  let sfName = '', sfTarget: number | undefined, sfSaved: number | undefined = 0, sfDue = '', sfRecurrence: 'annual' | 'semiannual' | 'once' = 'annual', sfCategory = 'Sazonais', sfNotes = '';
  let sfAddAmount: number | undefined;

  async function openModal(next: ModalMode, target?: { inv?: Investment; debt?: DebtItem; sf?: SinkingFund }) {
    modalMode = next;
    modalError = '';
    notice = '';

    if (next === 'inv') {
      editingInv = target?.inv;
      invName = editingInv?.name || '';
      invTicker = editingInv?.ticker || '';
      invClass = editingInv?.asset_class || 'renda_fixa';
      invInstitution = editingInv?.institution || '';
      invQty = editingInv?.quantity || 1;
      invAvg = editingInv ? editingInv.avg_price / 100 : undefined;
      invCur = editingInv ? editingInv.current_price / 100 : undefined;
      invCurrency = editingInv?.currency || 'BRL';
      invYield = editingInv?.annual_yield_pct ?? 10;
      invNotes = editingInv?.notes || '';
    } else if (next === 'div') {
      editingInv = target?.inv;
      divDay = today;
      divAmount = undefined;
      divKind = 'rendimento';
      divAccount = activeAccounts[0]?.id || '';
      divRecordEntry = Boolean(divAccount);
    } else if (next === 'debt') {
      editingDebt = target?.debt;
      debtName = editingDebt?.name || '';
      debtType = editingDebt?.loan_type || 'pessoal';
      debtBalance = editingDebt ? editingDebt.balance / 100 : undefined;
      debtOriginal = editingDebt?.original_amount ? editingDebt.original_amount / 100 : undefined;
      debtRate = editingDebt?.interest_rate_monthly ?? 2.5;
      debtMin = editingDebt ? editingDebt.min_payment / 100 : undefined;
      debtTotalInst = editingDebt?.total_installments;
      debtPaidInst = editingDebt?.paid_installments ?? 0;
      debtDue = editingDebt?.due_day ?? 10;
      debtCreditor = editingDebt?.creditor || '';
      debtNotes = editingDebt?.notes || '';
      debtSchedule = !editingDebt;
      debtAccount = activeAccounts[0]?.id || '';
    } else if (next === 'debt_pay') {
      editingDebt = target?.debt;
      debtPayAmount = editingDebt ? editingDebt.min_payment / 100 : undefined;
      debtPayDay = today;
      debtPayKind = 'installment';
      debtPayAccount = activeAccounts[0]?.id || '';
      debtPayRecord = Boolean(debtPayAccount);
    } else if (next === 'sinking') {
      editingSinking = target?.sf;
      sfName = editingSinking?.name || '';
      sfTarget = editingSinking ? editingSinking.target_amount / 100 : undefined;
      sfSaved = editingSinking ? editingSinking.saved_amount / 100 : 0;
      sfDue = editingSinking?.due_date || `${Number(today.slice(0, 4)) + 1}-01-15`;
      sfRecurrence = editingSinking?.recurrence || 'annual';
      sfCategory = editingSinking?.category || 'Sazonais';
      sfNotes = editingSinking?.notes || '';
    } else if (next === 'sinking_add') {
      editingSinking = target?.sf;
      sfAddAmount = editingSinking
        ? Math.ceil(Math.max(0, editingSinking.target_amount - editingSinking.saved_amount) / monthsToDue(editingSinking.due_date)) / 100
        : undefined;
    }

    await tick();
    dialog.showModal();
  }

  async function saveModal() {
    if (busy) return;
    busy = true;
    modalError = '';
    try {
      if (modalMode === 'inv') {
        const payload = {
          name: invName.trim(),
          ticker: invTicker.trim() || null,
          asset_class: invClass,
          institution: invInstitution.trim() || null,
          quantity: Number(invQty),
          avg_price: Math.round((invAvg || 0) * 100),
          current_price: Math.round((invCur || invAvg || 0) * 100),
          currency: invCurrency,
          annual_yield_pct: invYield ?? null,
          notes: invNotes.trim() || null,
        };
        await financeAction(editingInv ? 'investments/' + editingInv.id : 'investments', payload, editingInv ? 'PUT' : 'POST');
        notice = editingInv ? 'Ativo atualizado.' : 'Ativo adicionado à carteira.';
      } else if (modalMode === 'div' && editingInv) {
        await financeAction(`investments/${editingInv.id}/dividend`, {
          day: divDay,
          amount: Math.round((divAmount || 0) * 100),
          kind: divKind,
          account: divRecordEntry ? divAccount || null : null,
          record_entry: divRecordEntry,
        });
        notice = 'Provento registrado!';
      } else if (modalMode === 'debt') {
        const balCents = Math.round((debtBalance || 0) * 100);
        const payload = {
          name: debtName.trim(),
          loan_type: debtType,
          balance: balCents,
          original_amount: debtOriginal && debtOriginal > 0 ? Math.round(debtOriginal * 100) : balCents || undefined,
          interest_rate_monthly: Number(debtRate),
          min_payment: Math.round((debtMin || 0) * 100),
          total_installments: debtTotalInst ? Number(debtTotalInst) : null,
          paid_installments: Number(debtPaidInst || 0),
          due_day: debtDue || null,
          creditor: debtCreditor.trim() || null,
          notes: debtNotes.trim() || null,
          schedule_in_agenda: !editingDebt && debtSchedule,
          account: !editingDebt && debtSchedule ? debtAccount || null : null,
        };
        await financeAction(editingDebt ? 'debts/' + editingDebt.id : 'debts', payload, editingDebt ? 'PUT' : 'POST');
        notice = editingDebt ? 'Empréstimo atualizado.' : debtSchedule ? 'Empréstimo cadastrado e parcelas agendadas!' : 'Empréstimo cadastrado.';
      } else if (modalMode === 'debt_pay' && editingDebt) {
        await financeAction(`debts/${editingDebt.id}/pay`, {
          amount: Math.round((debtPayAmount || 0) * 100),
          day: debtPayDay,
          payment_kind: debtPayKind,
          account: debtPayRecord ? debtPayAccount || null : null,
          record_entry: debtPayRecord,
        });
        notice = debtPayKind === 'extra' ? 'Amortização extra registrada!' : 'Parcela do empréstimo registrada!';
      } else if (modalMode === 'sinking') {
        const payload = {
          name: sfName.trim(),
          target_amount: Math.round((sfTarget || 0) * 100),
          saved_amount: Math.round((sfSaved || 0) * 100),
          due_date: sfDue,
          recurrence: sfRecurrence,
          category: sfCategory.trim() || 'Sazonais',
          notes: sfNotes.trim() || null,
        };
        await financeAction(editingSinking ? 'sinking-funds/' + editingSinking.id : 'sinking-funds', payload, editingSinking ? 'PUT' : 'POST');
        notice = editingSinking ? 'Despesa sazonal atualizada.' : 'Despesa sazonal criada.';
      } else if (modalMode === 'sinking_add' && editingSinking) {
        await financeAction(`sinking-funds/${editingSinking.id}/contribute`, { amount: Math.round((sfAddAmount || 0) * 100) });
        notice = 'Reserva mensal adicionada!';
      }
      dialog.close();
      await load();
    } catch (e) {
      modalError = e instanceof Error ? e.message : 'Falha ao salvar.';
    } finally {
      busy = false;
    }
  }

  async function removeResource(path: string, label: string) {
    if (busy || !window.confirm(`Excluir ${label}?`)) return;
    busy = true;
    try {
      await financeAction(path, undefined, 'DELETE');
      await load();
      notice = `${label} excluído(a).`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao excluir.';
    } finally {
      busy = false;
    }
  }
</script>

<section class="wealth-wrap">
  <header class="top-head">
    <div>
      <small>CONSTRUÇÃO DE RIQUEZA</small>
      <h2>Patrimônio, investimentos e independência</h2>
    </div>
    <nav class="sub-tabs" aria-label="Gestão patrimonial">
      {#each tabs as item}
        <button type="button" aria-pressed={tab === item.id} on:click={() => { tab = item.id; notice = ''; }}>{item.label}</button>
      {/each}
    </nav>
  </header>

  {#if notice}<p role="status" class="notice">{notice}</p>{/if}
  {#if error}<p role="alert" class="error-box">{error}</p>{/if}

  {#if tab === 'Investimentos'}
    <div class="kpi-row">
      <article class="mini-kpi">
        <small>Valor atual da carteira</small>
        <strong data-flow="income">{money(invValueBrl, $hideValues)}</strong>
        <small>Custo de aquisição: {money(invCostBrl, $hideValues)}</small>
      </article>
      <article class="mini-kpi">
        <small>Resultado acumulado</small>
        <strong data-flow={invGain < 0 ? 'expense' : 'income'}>{invGain >= 0 ? '+' : '−'} {money(Math.abs(invGain), $hideValues)}</strong>
        <small>{invGain >= 0 ? '+' : ''}{invGainPct}% sobre o investido</small>
      </article>
      <article class="mini-kpi">
        <small>Renda passiva estimada</small>
        <strong data-flow="income">{money(estimatedPassiveMonthly, $hideValues)}/mês</strong>
        <small>Proventos recebidos: {money(totalDividends, $hideValues)}</small>
      </article>
    </div>

    <div class="sub-head">
      <h3>Seus ativos ({investments.length})</h3>
      <button type="button" class="primary" on:click={() => openModal('inv')}>＋ Novo ativo</button>
    </div>

    {#if allocation.length}
      <div class="alloc-chips">
        {#each allocation as a}
          <span class="alloc-chip"><b>{assetClassLabels[a.cls]}</b> · {a.pct}% ({money(a.val, $hideValues)})</span>
        {/each}
      </div>
    {/if}

    {#each investments as inv (inv.id)}
      {@const curTotal = toBrlCents(Math.round(inv.quantity * inv.current_price), inv.currency, fxRates)}
      {@const costTotal = toBrlCents(Math.round(inv.quantity * inv.avg_price), inv.currency, fxRates)}
      {@const diff = curTotal - costTotal}
      <div class="line">
        <div>
          <b>{inv.name} {#if inv.ticker}<span class="pill">{inv.ticker}</span>{/if}</b>
          <small>
            {assetClassLabels[inv.asset_class]}
            {#if inv.institution} · {inv.institution}{/if}
            · Qtd {inv.quantity} · Atual {money(inv.current_price, $hideValues, inv.currency || 'BRL')}
            {#if inv.annual_yield_pct} · {inv.annual_yield_pct}% a.a.{/if}
          </small>
        </div>
        <div class="right-col">
          <strong>{money(curTotal, $hideValues)}</strong>
          <small data-flow={diff < 0 ? 'expense' : 'income'}>{diff >= 0 ? '+' : '−'} {money(Math.abs(diff), $hideValues)}</small>
        </div>
        <div class="btn-row">
          <button type="button" on:click={() => openModal('div', { inv })}>＋ Provento</button>
          <button type="button" on:click={() => openModal('inv', { inv })}>✎</button>
          <button type="button" class="danger-ghost" on:click={() => removeResource('investments/' + inv.id, inv.name)}>🗑</button>
        </div>
      </div>
    {:else}
      <p class="empty">Cadastre seus CDBs, Tesouro Direto, Ações, FIIs, ETFs ou Cripto para acompanhar rentabilidade, alocação e proventos junto do seu Patrimônio Líquido.</p>
    {/each}

  {:else if tab === 'Dívidas'}
    <div class="sub-head">
      <div>
        <h3>Empréstimos e financiamentos · Simulador Bola de Neve vs. Avalanche</h3>
        <small>Saldo devedor total: <b data-flow="expense">{money(totalDebtBalance, $hideValues)}</b> · Parcelas mensais: {money(totalMinPayments, $hideValues)}/mês</small>
      </div>
      <div class="btn-row">
        {#if openAssistant}
          <button type="button" on:click={openAssistant}>✨ Plano IA de quitação</button>
        {/if}
        <button type="button" class="primary" on:click={() => openModal('debt')}>＋ Novo empréstimo</button>
      </div>
    </div>

    {#if debts.some((d) => d.balance > 0)}
      <div class="sim-box">
        <label class="slider-label">
          <span>Aporte extra mensal para acelerar quitação: <b>R$ {extraMonthly.toLocaleString('pt-BR')}/mês</b></span>
          <input type="range" min="0" max="5000" step="50" bind:value={extraMonthly} />
        </label>
        <div class="compare-grid">
          <article class="mini-kpi">
            <small>❄ Estratégia Bola de Neve (menor saldo primeiro)</small>
            <strong>{snowball.capped ? '360+ meses' : `${snowball.months} meses`}</strong>
            <small>Juros totais: <b data-flow="expense">{money(snowball.totalInterest, $hideValues)}</b></small>
          </article>
          <article class="mini-kpi highlight">
            <small>⚡ Estratégia Avalanche (maior juros primeiro)</small>
            <strong>{avalanche.capped ? '360+ meses' : `${avalanche.months} meses`}</strong>
            <small>
              Juros totais: <b>{money(avalanche.totalInterest, $hideValues)}</b>
              {#if snowball.totalInterest > avalanche.totalInterest}
                · Economiza {money(snowball.totalInterest - avalanche.totalInterest, $hideValues)}!
              {/if}
            </small>
          </article>
        </div>

        {#if simDebt && amortSim}
          <div class="amort-panel">
            <div class="amort-head">
              <div>
                <h4>🧮 Simulador “E se eu amortizar agora?” · Reduzir Prazo vs. Parcela</h4>
                <small>Teste um aporte pontual (13º, férias, freela) combinado com seu aporte extra mensal de <b>R$ {extraMonthly.toLocaleString('pt-BR')}/mês</b>.</small>
              </div>
              <button type="button" class="mini-btn" on:click={() => (showRefi = !showRefi)}>
                🔄 {showRefi ? 'Ocultar portabilidade' : 'Simular portabilidade / taxa menor'}
              </button>
            </div>

            <div class="two-col">
              <label>
                Empréstimo simulado
                <select bind:value={simDebtId} on:change={() => {
                  const found = activeDebtsList.find((d) => d.id === simDebtId);
                  if (found) refiRatePct = Math.max(0.5, Number((found.interest_rate_monthly * 0.65).toFixed(2)));
                }}>
                  {#each activeDebtsList as d}
                    <option value={d.id}>{d.name} ({d.interest_rate_monthly}% a.m. · {money(d.balance, $hideValues)})</option>
                  {/each}
                </select>
              </label>
              <label>
                Aporte pontual extra (13º / férias / freela — R$)
                <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: simLumpSum, change: (v) => (simLumpSum = v), min: 0, max: 999999999.99 }} />
              </label>
            </div>

            <div class="compare-grid">
              <article class="mini-kpi term-kpi">
                <small>🚀 Reduzir Prazo (mantém parcela, corta meses e juros)</small>
                <strong>
                  {amortSim.reduceTerm.capped ? '360+ meses' : `${amortSim.reduceTerm.months} meses`}
                  {#if !amortSim.reduceTerm.capped} · {amortSim.reduceTerm.payoffLabel}{/if}
                </strong>
                <small>
                  Corta <b data-flow="income">{amortSim.reduceTerm.monthsSaved} mês(es)</b> (antes {amortSim.baseline.payoffLabel})
                  · Economiza <b data-flow="income">{money(amortSim.reduceTerm.interestSaved, $hideValues)}</b> em juros
                </small>
              </article>
              <article class="mini-kpi">
                <small>🪶 Reduzir Parcela (alívio imediato no mês com o aporte pontual)</small>
                <strong>{money(amortSim.reducePayment.newMonthlyPayment, $hideValues)}/mês</strong>
                <small>
                  Alívio mensal de <b data-flow="income">{money(amortSim.reducePayment.monthlyRelief, $hideValues)}/mês</b>
                  · Economiza <b>{money(amortSim.reducePayment.interestSaved, $hideValues)}</b> em juros
                </small>
              </article>
            </div>

            {#if showRefi && refiSim}
              <div class="refi-box">
                <h5>🔄 Simulador de Portabilidade / Refinanciamento ({simDebt.name})</h5>
                <div class="two-col">
                  <label>
                    Nova taxa oferecida (% ao mês · atual {simDebt.interest_rate_monthly}%)
                    <input type="number" step="0.05" min="0" max="50" bind:value={refiRatePct} />
                  </label>
                  <label>
                    Custos / IOF / taxas da troca (R$, opcional)
                    <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: refiFees, change: (v) => (refiFees = v), min: 0, max: 999999999.99 }} />
                  </label>
                </div>
                <div class="refi-verdict" class:good={refiSim.worthIt}>
                  <div>
                    <strong>{refiSim.worthIt ? '✅ Vale a pena fazer portabilidade!' : '⚠ Não compensa com esses números'}</strong>
                    <small>
                      Nova parcela estimada: <b>{money(refiSim.newMonthlyPayment, $hideValues)}/mês</b>
                      ({refiSim.monthlyDiff >= 0 ? `−${money(refiSim.monthlyDiff, $hideValues)}` : `+${money(Math.abs(refiSim.monthlyDiff), $hideValues)}`}/mês)
                      {#if refiSim.breakEvenMonths > 0} · Paga o custo em {refiSim.breakEvenMonths} mês(es){/if}
                    </small>
                  </div>
                  <strong data-flow={refiSim.worthIt ? 'income' : 'expense'}>
                    {refiSim.netSavings >= 0 ? `Economia líquida ${money(refiSim.netSavings, $hideValues)}` : `Custo extra ${money(Math.abs(refiSim.netSavings), $hideValues)}`}
                  </strong>
                </div>
              </div>
            {/if}
          </div>
        {/if}
      </div>
    {/if}

    {#each debts as debt (debt.id)}
      {@const orig = Math.max(debt.original_amount || debt.balance, 1)}
      {@const paidPct = Math.min(100, Math.max(0, Math.round(((orig - debt.balance) / orig) * 100)))}
      {@const annualPct = ((Math.pow(1 + debt.interest_rate_monthly / 100, 12) - 1) * 100).toFixed(1)}
      <div class="line">
        <div style="flex:1;min-width:min(100%,240px)">
          <b>{debt.name} <span class="pill">{loanTypeLabels[debt.loan_type || 'pessoal']}</span></b>
          <small>
            Juros {debt.interest_rate_monthly}% a.m. ({annualPct}% a.a.) · Parcela {money(debt.min_payment, $hideValues)}/mês
            {#if debt.total_installments} · {debt.paid_installments || 0}/{debt.total_installments} pagas{/if}
            {#if debt.due_day} · Vence dia {debt.due_day}{/if}
            {#if debt.creditor} · {debt.creditor}{/if}
          </small>
          <progress value={paidPct} max="100" aria-label={`Progresso de quitação de ${debt.name}`}></progress>
          <small>{paidPct}% quitado{debt.original_amount ? ` de ${money(debt.original_amount, $hideValues)}` : ''}</small>
        </div>
        <strong data-flow={debt.balance > 0 ? 'expense' : 'income'}>
          {debt.balance > 0 ? money(debt.balance, $hideValues) : 'Quitado ✓'}
        </strong>
        <div class="btn-row">
          {#if debt.balance > 0}
            <button type="button" class="primary" on:click={() => openModal('debt_pay', { debt })}>Pagar / Amortizar</button>
          {/if}
          <button type="button" on:click={() => openModal('debt', { debt })}>✎</button>
          <button type="button" class="danger-ghost" on:click={() => removeResource('debts/' + debt.id, debt.name)}>🗑</button>
        </div>
      </div>
    {:else}
      <p class="empty">Nenhum empréstimo ou financiamento cadastrado. Cadastre aqui ou conte no chat da ✨ Assistente IA para ela cadastrar e montar seu plano de quitação!</p>
    {/each}

  {:else if tab === 'FIRE'}
    <div class="sub-head">
      <div>
        <h3>Simulador de Independência Financeira (FIRE & Juros Compostos)</h3>
        <small>Partindo do seu patrimônio líquido atual ({money(Math.max(0, netWorth), $hideValues)}), veja quando sua renda passiva cobre seu custo de vida.</small>
      </div>
    </div>

    <div class="fire-controls">
      <label>
        <span>Aporte mensal: <b>R$ {fireContribution.toLocaleString('pt-BR')}</b></span>
        <input type="range" min="0" max="20000" step="100" bind:value={fireContribution} />
      </label>
      <label>
        <span>Rentabilidade real (acima da inflação): <b>{fireRealReturn.toFixed(1)}% a.a.</b></span>
        <input type="range" min="1" max="15" step="0.5" bind:value={fireRealReturn} />
      </label>
      <label>
        <span>Custo de vida mensal alvo: <b>R$ {fireMonthlyTarget.toLocaleString('pt-BR')}</b></span>
        <input type="range" min="1500" max="30000" step="250" bind:value={fireMonthlyTarget} />
      </label>
      <label>
        <span>Taxa segura de retirada: <b>{fireSwr.toFixed(1)}% a.a.</b></span>
        <input type="range" min="2.5" max="6" step="0.5" bind:value={fireSwr} />
      </label>
    </div>

    <div class="kpi-row">
      <article class="mini-kpi">
        <small>Número FIRE (patrimônio alvo)</small>
        <strong>{money(fireSim.targetCapital, $hideValues)}</strong>
        <small>Gera {money(Math.round(fireMonthlyTarget * 100), $hideValues)}/mês a {fireSwr}% a.a.</small>
      </article>
      <article class="mini-kpi highlight">
        <small>Previsão de Independência Financeira</small>
        <strong>{fireSim.fireYear ? `Ano ${fireSim.fireYear}` : 'Mais de 30 anos'}</strong>
        <small>{fireSim.fireYear ? `Faltam ${Math.max(0, fireSim.fireYear - Number(today.slice(0, 4)))} ano(s)` : 'Aumente o aporte ou ajuste o custo alvo'}</small>
      </article>
      <article class="mini-kpi">
        <small>Patrimônio projetado em 10 anos</small>
        <strong data-flow="income">{money(fireSim.points[10]?.portfolio ?? 0, $hideValues)}</strong>
        <small>Renda passiva: {money(fireSim.points[10]?.passiveMonthly ?? 0, $hideValues)}/mês</small>
      </article>
    </div>

    <div class="svg-scroll">
      <svg viewBox="0 0 680 190" class="line-svg" role="img" aria-label="Projeção de crescimento patrimonial FIRE">
        <line x1="24" y1={fireTargetY} x2="656" y2={fireTargetY} stroke="#10b981" stroke-dasharray="6 4" />
        <text x="30" y={Math.max(14, fireTargetY - 5)} class="svg-val">Meta FIRE: {money(fireSim.targetCapital, $hideValues)}</text>
        <polyline fill="none" stroke="#4940bb" stroke-width="2.75" points={firePolyline} />
        <text x="24" y="185" class="svg-val">{fireSim.points[0]?.year}</text>
        <text x="630" y="185" class="svg-val">{fireSim.points[fireSim.points.length - 1]?.year}</text>
      </svg>
    </div>

  {:else if tab === 'Sazonais'}
    <div class="sub-head">
      <div>
        <h3>Despesas sazonais ("True Expenses" · IPVA, IPTU, Seguro, Natal)</h3>
        <small>Custo mensal invisível a reservar todo mês: <b data-flow="expense">{money(monthlyInvisibleCost, $hideValues)}/mês</b></small>
      </div>
      <button type="button" class="primary" on:click={() => openModal('sinking')}>＋ Nova despesa sazonal</button>
    </div>

    <div class="sinking-grid">
      {#each sinkingFunds as sf (sf.id)}
        {@const pct = sf.target_amount > 0 ? Math.min(100, Math.round((sf.saved_amount / sf.target_amount) * 100)) : 0}
        {@const rem = Math.max(0, sf.target_amount - sf.saved_amount)}
        {@const mLeft = monthsToDue(sf.due_date)}
        <article class="goal-card">
          <div class="top-head">
            <b>{sf.name}</b>
            <span class="pill">{pct}%</span>
          </div>
          <strong>{money(sf.saved_amount, $hideValues)} <small class="inline">de {money(sf.target_amount, $hideValues)}</small></strong>
          <progress value={sf.saved_amount} max={sf.target_amount} aria-label={'Progresso de ' + sf.name}></progress>
          <small>Vence em {sf.due_date.split('-').reverse().join('/')} ({mLeft} mês(es)) · Guardar <b>{money(Math.ceil(rem / mLeft), $hideValues)}/mês</b></small>
          <div class="btn-row">
            <button type="button" class="primary" on:click={() => openModal('sinking_add', { sf })}>＋ Reservar</button>
            <button type="button" on:click={() => openModal('sinking', { sf })}>✎</button>
            <button type="button" class="danger-ghost" on:click={() => removeResource('sinking-funds/' + sf.id, sf.name)}>🗑</button>
          </div>
        </article>
      {:else}
        <p class="empty">Cadastre despesas anuais como IPVA, IPTU, seguro do carro ou viagens para diluir o impacto mês a mês sem sustos.</p>
      {/each}
    </div>

  {:else}
    <div class="two-col">
      <div class="inner-panel">
        <h3>Cotações Multi-moeda (BRL)</h3>
        <small>Usadas para consolidar contas e investimentos em USD e EUR no seu Patrimônio Líquido.</small>
        <div class="line"><b>🇺🇸 Dólar (USD → BRL)</b><strong>R$ {fxRates.USD.toFixed(4)}</strong></div>
        <div class="line"><b>🇪🇺 Euro (EUR → BRL)</b><strong>R$ {fxRates.EUR.toFixed(4)}</strong></div>
        {#if fx}<small>Fonte: {fx.source} · Atualizado em {fx.updated_at.slice(0, 16).replace('T', ' ')}</small>{/if}
      </div>

      <div class="inner-panel">
        <h3>Backup & Restauração (Soberania dos dados)</h3>
        <small>Exporte todos os seus dados em JSON ou restaure um backup anterior a qualquer momento.</small>
        <div class="btn-row" style="margin-top:.85rem">
          <button type="button" class="primary" on:click={downloadBackupNow}>⬇ Exportar backup JSON</button>
        </div>
        <div class="restore-box">
          <label>
            Modo de restauração
            <select bind:value={restoreMode}>
              <option value="merge">Mesclar com dados atuais (seguro)</option>
              <option value="replace">Substituir tudo pelo backup</option>
            </select>
          </label>
          <label>
            Selecionar arquivo `.json`
            <input type="file" accept=".json,application/json" bind:this={restoreInput} on:change={handleRestoreFile} disabled={busy} />
          </label>
          {#if pendingReplaceData}
            <div class="replace-confirm">
              <small><b>⚠ Atenção:</b> restaurar <b>{pendingReplaceFile}</b> no modo Substituir apaga todos os dados atuais.</small>
              <div class="btn-row">
                <button type="button" on:click={() => { pendingReplaceData = null; pendingReplaceFile = ''; }}>Cancelar</button>
                <HoldButton
                  label="Segure para substituir tudo"
                  holdingLabel="Substituindo…"
                  disabled={busy}
                  on:confirm={() => pendingReplaceData && executeRestore(pendingReplaceData, 'replace')}
                />
              </div>
            </div>
          {/if}
        </div>
      </div>
    </div>

    <div class="inner-panel" style="margin-top:1rem">
      <div class="top-head">
        <div>
          <h3>Open Finance Brasil (Pluggy)</h3>
          <small>Conecte seus bancos brasileiros para puxar extratos automaticamente via Open Finance regulado pelo Banco Central.</small>
        </div>
        <span class="pill" class:pill-ok={openFinance?.configured}>{openFinance?.configured ? 'Conectado ✓' : 'Aguardando credenciais'}</span>
      </div>

      {#if openFinance?.configured}
        <div class="pluggy-form">
          <label>Pluggy Item ID<input bind:value={pluggyItemId} placeholder="Cole o itemId conectado no Pluggy" /></label>
          <label>
            Conta de destino no Dinheiro
            <select bind:value={pluggyAccountId}>
              {#each activeAccounts as acc}<option value={acc.id}>{acc.name}</option>{/each}
            </select>
          </label>
          <button type="button" class="primary" disabled={busy || !pluggyItemId.trim() || !pluggyAccountId} on:click={syncPluggy}>↻ Sincronizar agora</button>
        </div>
      {:else}
        <div class="setup-steps">
          <p>A integração já está implementada no backend ([`/api/finance/open-finance/*`]). Para ativar:</p>
          <ol>
            <li>Crie uma conta gratuita (sandbox) em <b>docs.pluggy.ai</b>.</li>
            <li>Defina as variáveis de ambiente <code>PLUGGY_CLIENT_ID</code> e <code>PLUGGY_CLIENT_SECRET</code> no servidor / Vercel.</li>
            <li>Reinicie o backend — o botão de sincronização automática aparecerá aqui imediatamente.</li>
          </ol>
        </div>
      {/if}
    </div>
  {/if}
</section>

<dialog bind:this={dialog} use:lightDismiss={busy} aria-labelledby="wealth-dialog-title" on:cancel={(e) => { if (busy) e.preventDefault(); }}>
  <form on:submit|preventDefault={saveModal}>
    <div class="dialog-header">
      <h2 id="wealth-dialog-title">
        {{
          inv: editingInv ? 'Editar ativo' : 'Novo investimento',
          div: editingInv ? `Registrar provento · ${editingInv.name}` : 'Registrar provento',
          debt: editingDebt ? 'Editar empréstimo' : 'Cadastrar empréstimo / financiamento',
          debt_pay: editingDebt ? `Pagar / Amortizar · ${editingDebt.name}` : 'Registrar pagamento',
          sinking: editingSinking ? 'Editar despesa sazonal' : 'Nova despesa sazonal',
          sinking_add: editingSinking ? `Reservar · ${editingSinking.name}` : 'Adicionar reserva',
        }[modalMode]}
      </h2>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={busy} on:click={() => dialog.close()}>&times;</button>
    </div>
    <fieldset disabled={busy}>
      {#if modalMode === 'inv'}
        <label>Nome do ativo<input required maxlength="100" bind:value={invName} placeholder="Ex. Tesouro Selic 2029, ITUB4, CDB 110% CDI" /></label>
        <div class="two-col">
          <label>Ticker (opcional)<input maxlength="20" bind:value={invTicker} placeholder="Ex. MXRF11" /></label>
          <label>
            Classe
            <select bind:value={invClass}>
              {#each Object.entries(assetClassLabels) as [k, l]}<option value={k}>{l}</option>{/each}
            </select>
          </label>
        </div>
        <div class="two-col">
          <label>Instituição / Corretora<input maxlength="80" bind:value={invInstitution} placeholder="Ex. XP, Inter, BTG" /></label>
          <label>
            Moeda
            <select bind:value={invCurrency}>
              <option value="BRL">BRL (R$)</option>
              <option value="USD">USD ($)</option>
              <option value="EUR">EUR (€)</option>
            </select>
          </label>
        </div>
        <div class="two-col">
          <label>Quantidade<input type="number" required step="any" min="0.000001" bind:value={invQty} /></label>
          <label>Rendimento estimado (% a.a.)<input type="number" step="0.1" min="0" max="500" bind:value={invYield} /></label>
        </div>
        <div class="two-col">
          <label>Preço médio unitário<input required inputmode="numeric" use:currencyInput={{ value: invAvg, change: (v) => (invAvg = v), min: .01, max: 999999999.99 }} /></label>
          <label>Preço atual unitário<input required inputmode="numeric" use:currencyInput={{ value: invCur, change: (v) => (invCur = v), min: .01, max: 999999999.99 }} /></label>
        </div>
        <label>Observações<input maxlength="400" bind:value={invNotes} /></label>

      {:else if modalMode === 'div'}
        <label>Valor do provento (R$)<input required inputmode="numeric" use:currencyInput={{ value: divAmount, change: (v) => (divAmount = v), min: .01, max: 999999999.99 }} /></label>
        <div class="two-col">
          <label>Data<input type="date" required bind:value={divDay} /></label>
          <label>
            Tipo
            <select bind:value={divKind}>
              <option value="rendimento">Rendimento</option>
              <option value="dividendo">Dividendo</option>
              <option value="jcp">JCP</option>
              <option value="aluguel">Aluguel / FII</option>
            </select>
          </label>
        </div>
        {#if activeAccounts.length}
          <label class="choice"><input type="checkbox" bind:checked={divRecordEntry} /> Lançar também como entrada na conta bancária</label>
          {#if divRecordEntry}
            <label>Conta<select required bind:value={divAccount}>{#each activeAccounts as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
          {/if}
        {/if}

      {:else if modalMode === 'debt'}
        <div class="two-col">
          <label>Nome do empréstimo<input required maxlength="100" bind:value={debtName} placeholder="Ex. Empréstimo Nubank, Financiamento" /></label>
          <label>
            Modalidade
            <select bind:value={debtType}>
              {#each Object.entries(loanTypeLabels) as [k, l]}<option value={k}>{l}</option>{/each}
            </select>
          </label>
        </div>
        <div class="two-col">
          <label>Saldo devedor atual (R$)<input required inputmode="numeric" use:currencyInput={{ value: debtBalance, change: (v) => (debtBalance = v), min: 0, max: 999999999.99 }} /></label>
          <label>Valor original contratado (R$, opcional)<input inputmode="numeric" use:currencyInput={{ value: debtOriginal, change: (v) => (debtOriginal = v), min: 0, max: 999999999.99 }} /></label>
        </div>
        <div class="three-col">
          <label>Parcela mensal (R$)<input required inputmode="numeric" use:currencyInput={{ value: debtMin, change: (v) => (debtMin = v), min: .01, max: 999999999.99 }} /></label>
          <label>Juros (% ao mês)<input type="number" required step="0.01" min="0" max="100" bind:value={debtRate} /></label>
          <label>Dia de vencimento<input type="number" min="1" max="31" bind:value={debtDue} /></label>
        </div>
        <div class="three-col">
          <label>Total de parcelas<input type="number" min="1" max="480" bind:value={debtTotalInst} placeholder="Ex. 24" /></label>
          <label>Parcelas já pagas<input type="number" min="0" max="480" bind:value={debtPaidInst} /></label>
          <label>Banco / Credor<input maxlength="80" bind:value={debtCreditor} placeholder="Ex. Nubank, Inter" /></label>
        </div>
        {#if !editingDebt}
          <label class="choice"><input type="checkbox" bind:checked={debtSchedule} /> Agendar automaticamente as parcelas restantes na Agenda de contas a pagar</label>
          {#if debtSchedule && activeAccounts.length}
            <label>Conta sugerida para débito<select bind:value={debtAccount}><option value="">Definir na baixa</option>{#each activeAccounts as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
          {/if}
        {/if}
        <label>Observações<input maxlength="400" bind:value={debtNotes} /></label>

      {:else if modalMode === 'debt_pay'}
        <div class="two-col">
          <label>
            Tipo de pagamento
            <select bind:value={debtPayKind}>
              <option value="installment">Parcela mensal (abate saldo e avança parcela)</option>
              <option value="extra">Amortização extra (abate direto no saldo devedor)</option>
            </select>
          </label>
          <label>Valor pago (R$)<input required inputmode="numeric" use:currencyInput={{ value: debtPayAmount, change: (v) => (debtPayAmount = v), min: .01, max: 999999999.99 }} /></label>
        </div>
        <div class="two-col">
          <label>Data do pagamento<input type="date" required bind:value={debtPayDay} /></label>
          {#if activeAccounts.length && debtPayRecord}
            <label>Conta<select required bind:value={debtPayAccount}>{#each activeAccounts as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
          {/if}
        </div>
        {#if activeAccounts.length}
          <label class="choice"><input type="checkbox" bind:checked={debtPayRecord} /> Registrar saída automaticamente no extrato da conta</label>
        {/if}

      {:else if modalMode === 'sinking'}
        <label>Nome da despesa sazonal<input required maxlength="100" bind:value={sfName} placeholder="Ex. IPVA 2027, Seguro Auto, IPTU, Natal" /></label>
        <div class="two-col">
          <label>Valor alvo (R$)<input required inputmode="numeric" use:currencyInput={{ value: sfTarget, change: (v) => (sfTarget = v), min: .01, max: 999999999.99 }} /></label>
          <label>Já reservado (R$)<input required inputmode="numeric" use:currencyInput={{ value: sfSaved, change: (v) => (sfSaved = v), min: 0, max: 999999999.99 }} /></label>
        </div>
        <div class="two-col">
          <label>Data prevista do gasto<input type="date" required bind:value={sfDue} /></label>
          <label>
            Recorrência
            <select bind:value={sfRecurrence}>
              <option value="annual">Anual</option>
              <option value="semiannual">Semestral</option>
              <option value="once">Única</option>
            </select>
          </label>
        </div>
        <label>Categoria<input list="finance-categories" maxlength="60" bind:value={sfCategory} /></label>
        <label>Observações<input maxlength="300" bind:value={sfNotes} /></label>

      {:else if modalMode === 'sinking_add'}
        <label>Valor a adicionar à reserva (R$)<input required inputmode="numeric" use:currencyInput={{ value: sfAddAmount, change: (v) => (sfAddAmount = v), min: .01, max: 999999999.99 }} /></label>
      {/if}

      {#if modalError}<p role="alert">{modalError}</p>{/if}
      <footer>
        <button type="button" on:click={() => dialog.close()}>Cancelar</button>
        <button type="submit" class="primary">{busy ? 'Salvando…' : 'Salvar'}</button>
      </footer>
    </fieldset>
  </form>
</dialog>

<style>
  .wealth-wrap, dialog { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.55rem); margin-top: 1rem; }
  .top-head, .sub-head, .line, footer, .btn-row { display: flex; align-items: center; justify-content: space-between; gap: .65rem; flex-wrap: wrap; }
  .sub-head { margin-top: 1.15rem; padding-top: 1rem; border-top: 1px solid var(--line); }
  .sub-tabs { display: flex; gap: .4rem; flex-wrap: wrap; }
  h2 { font-size: 1.3rem; font-weight: 750; }
  h3 { font-size: 1.05rem; font-weight: 700; }
  small { display: block; color: var(--muted, #56647c); font-size: .78rem; }
  small.inline { display: inline; font-weight: 500; }
  .notice { background: var(--soft); border-left: 3px solid #368b70; border-radius: 8px; padding: .85rem 1rem; margin-top: .85rem; }
  .error-box { background: var(--finance-expense-soft); color: var(--finance-expense); border-radius: 8px; padding: .85rem 1rem; margin-top: .85rem; }
  button, input, select { color: inherit; background: var(--card, #fff); border: 1px solid var(--line, #cbd3df); border-radius: 9px; padding: .48rem .75rem; font-size: .82rem; font-weight: 600; cursor: pointer; }
  button[aria-pressed=true], .primary { background: #4940bb; color: white; border-color: #4940bb; }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .danger-ghost { color: var(--finance-expense); }
  .kpi-row, .compare-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 215px), 1fr)); gap: .85rem; margin-top: 1rem; }
  .mini-kpi { background: var(--soft); border: 1px solid var(--line); border-radius: 14px; padding: 1rem; display: grid; gap: .3rem; }
  .mini-kpi strong { font-size: 1.4rem; letter-spacing: -.03em; }
  .mini-kpi.highlight { background: linear-gradient(125deg, #272557, #463da1); color: white; border: 0; }
  .mini-kpi.highlight small { color: #dbdafa; }
  .alloc-chips { display: flex; gap: .45rem; flex-wrap: wrap; margin-top: .85rem; }
  .alloc-chip { font-size: .76rem; background: var(--soft); border: 1px solid var(--line); padding: .28rem .65rem; border-radius: 99px; }
  .line { border-top: 1px solid var(--line); padding: .75rem 0; }
  .right-col { text-align: right; }
  .pill { display: inline-block; font-size: .7rem; font-weight: 700; padding: .1rem .5rem; border-radius: 99px; background: var(--soft); color: var(--muted); }
  .pill-ok { background: var(--finance-income-soft); color: var(--finance-income); }
  .sim-box { background: var(--soft); border: 1px solid var(--line); border-radius: 14px; padding: 1rem; margin: 1rem 0; display: grid; gap: .8rem; }
  .amort-panel { margin-top: .35rem; padding-top: .9rem; border-top: 1px dashed var(--line); display: grid; gap: .75rem; }
  .amort-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
  .amort-head h4 { font-size: .95rem; font-weight: 750; }
  .mini-btn { padding: .35rem .65rem; font-size: .76rem; }
  .term-kpi { border-left: 3px solid #4940bb; }
  .refi-box { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: .9rem; display: grid; gap: .65rem; }
  .refi-box h5 { font-size: .88rem; font-weight: 750; }
  .refi-verdict { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; padding: .7rem .85rem; border-radius: 10px; background: var(--finance-expense-soft); }
  .refi-verdict.good { background: var(--finance-income-soft); }
  .slider-label, .fire-controls label { display: grid; gap: .35rem; font-size: .84rem; }
  .fire-controls { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 1rem; margin-top: 1rem; background: var(--soft); padding: 1rem; border-radius: 14px; }
  .svg-scroll { overflow-x: auto; margin-top: 1rem; }
  .line-svg { width: 100%; min-width: 520px; height: 195px; display: block; background: var(--soft); border-radius: 12px; }
  .svg-val { font-size: 10px; fill: var(--muted, #56647c); }
  .sinking-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); gap: 1rem; margin-top: 1rem; }
  .goal-card { border: 1px solid var(--line); border-radius: 14px; padding: 1rem; display: grid; gap: .55rem; background: var(--card); }
  progress { width: 100%; height: 6px; accent-color: #4940bb; }
  .two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: .85rem; }
  .three-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 160px), 1fr)); gap: .75rem; }
  .inner-panel { border: 1px solid var(--line); border-radius: 14px; padding: 1rem; background: var(--card); }
  .restore-box { margin-top: .85rem; padding-top: .85rem; border-top: 1px solid var(--line); display: grid; gap: .65rem; }
  .replace-confirm { padding: .75rem; border-radius: 10px; background: var(--finance-expense-soft); border: 1px solid var(--finance-expense); display: grid; gap: .55rem; }
  .pluggy-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap: .75rem; margin-top: .85rem; align-items: end; }
  .setup-steps { margin-top: .75rem; font-size: .84rem; color: var(--muted); display: grid; gap: .4rem; }
  .setup-steps ol { padding-left: 1.25rem; display: grid; gap: .25rem; }
  .empty { color: var(--muted); font-size: .86rem; margin-top: .85rem; }
  dialog { width: min(95vw, 680px); max-height: 92vh; margin: auto; color: inherit; }
  dialog:modal { overscroll-behavior: contain; }
  dialog::backdrop { overflow: hidden; overscroll-behavior: contain; }
  fieldset, label:not(.choice) { display: grid; gap: .32rem; min-width: 0; }
  fieldset { gap: .68rem; margin-top: .85rem; border: 0; padding: 0; }
  .choice { display: flex; align-items: center; gap: .5rem; font-weight: 500; }
</style>

