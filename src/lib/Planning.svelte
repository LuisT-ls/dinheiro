<script lang="ts">
  import { currencyInput } from '$lib/currencyInput';
  import { lightDismiss } from './lightDismiss';
  import { haptic } from './haptics';
  import { swipeRow } from './swipeRow';
  import { toast } from './toast';
  import { tick } from 'svelte';
  import {
    financeAction,
    type BankAccount,
    type CardPurchase,
    type CategoryBudget,
    type CategoryRule,
    type CreditCard,
    type EntryScope,
    type FinancialGoal,
    type LedgerEntry,
    type PlanRow,
    type PlanSeries,
  } from './api';
  import { expandEntryCategoryAmounts, hideValues, matchCategoryRule, money, parseTagsInput, shiftIsoMonth } from './finance';
  import { computeBudgetRollover } from './analytics';
  import { estimateBrazilCltSalary, distributeNetSalary } from './brazilSalary';

  export let accounts: BankAccount[], entries: LedgerEntry[], plans: PlanSeries[], budgets: CategoryBudget[];
  export let cards: CreditCard[], purchases: CardPurchase[] = [];
  export let goals: FinancialGoal[] = [], rules: CategoryRule[] = [];
  export let budgetEntries: LedgerEntry[];
  export let period: string, today: string, balance: number, load: () => Promise<void>, inspect: (category: string) => void;
  export let initialTab: 'Agenda' | 'Limites' | 'Metas' | 'Regras' | 'Conciliação' = 'Agenda';

  type PlanningTab = 'Agenda' | 'Limites' | 'Metas' | 'Regras' | 'Conciliação';
  const tabs: PlanningTab[] = ['Agenda', 'Limites', 'Metas', 'Regras', 'Conciliação'];
  let tab: PlanningTab = initialTab;
  $: if (initialTab) tab = initialTab;

  type DialogMode =
    | 'plan'
    | 'delete_plan'
    | 'settle'
    | 'unsettle'
    | 'budget'
    | 'import'
    | 'goal'
    | 'contribute'
    | 'rule';

  let dialog: HTMLDialogElement;
  let mode: DialogMode = 'plan';
  let error = '', notice = '', busy = false;

  $: if (notice) {
    toast.success(notice);
    notice = '';
  }

  // Plan & settle state
  let key = '', index = 0, following = false, description = '', category = '', amount: number | undefined;
  let method: 'debit' | 'credit' = 'debit', card = '';
  let twoReceipts = false, estimated = false, secondDay = '', secondAmount: number | undefined, receiptRequest = '';
  let effectiveAmount: number | undefined, calculateNet = true;
  let months = 1, day = '', account = '', kind: PlanRow['kind'] = 'fixo';
  let scope: EntryScope = 'pessoal', tagsInput = '', notes = '';
  let budgetRollover = false;

  // Goal state
  let editingGoal: FinancialGoal | undefined;
  let goalName = '', goalTarget: number | undefined, goalCurrent: number | undefined, goalDeadline = '', goalAccount = '', goalNotes = '';
  let contribDirection: 'add' | 'withdraw' = 'add', contribAmount: number | undefined, contribFrom = '', contribTransfer = false;

  // Rule state
  let editingRule: CategoryRule | undefined;
  let rulePattern = '', ruleCategory = '', ruleKind: '' | 'entrada' | 'fixo' | 'variável' = '', ruleScope: '' | EntryScope = '', ruleTags = '';

  // Import state
  type Preview = {
    amount: number;
    day: string;
    description: string;
    kind: 'entrada' | 'fixo' | 'variável';
    category: string;
    reference: string;
    selected: boolean;
    status: string;
    matches?: string;
    scope?: EntryScope;
    tags?: string[];
  };
  let importTarget: 'bank' | 'card' = 'bank';
  let preview: Preview[] = [];
  let fileInput: HTMLInputElement;

  $: salaryEstimate = estimateBrazilCltSalary(Math.round(((amount || 0) + (secondAmount || 0)) * 100));
  $: salaryAmounts = calculateNet
    ? distributeNetSalary(salaryEstimate.net, Math.round((amount || 0) * 100), Math.round((secondAmount || 0) * 100))
    : [Math.round((amount || 0) * 100), Math.round((secondAmount || 0) * 100)];
  $: active = accounts.filter((a) => !a.archived);
  $: rows = plans.flatMap((s) => s.rows.map((r, i) => ({ ...r, key: s.id, index: i }))).sort((a, b) => a.day.localeCompare(b.day));
  $: agenda = forecast(rows, period, balance);
  $: limits = budgets
    .filter((b) => b.month === period)
    .map((b) => {
      const spent = budgetEntries
        .filter((e) => !e.invoice && e.day.startsWith(period) && (e.kind === 'fixo' || e.kind === 'variável'))
        .reduce((sum, e) => {
          const hit = expandEntryCategoryAmounts(e)
            .filter((s) => s.category.toLowerCase() === b.category.toLowerCase())
            .reduce((cs, s) => cs + s.amount, 0);
          return sum + hit;
        }, 0);
      const rolloverDelta = b.rollover ? computeBudgetRollover(budgets, budgetEntries, period, b.category) : 0;
      const effectiveLimit = Math.max(1, b.amount + rolloverDelta);
      const pct = Math.round((spent / effectiveLimit) * 100);
      return { ...b, spent, rolloverDelta, effectiveLimit, pct };
    })
    .sort((a, b) => b.pct - a.pct);

  $: prevMonth = shiftIsoMonth(period, -1);
  $: prevMonthBudgetCount = budgets.filter((b) => b.month === prevMonth).length;
  $: activeGoals = goals.filter((g) => !g.archived);
  $: totalGoalsSaved = activeGoals.reduce((s, g) => s + g.current, 0);
  $: totalGoalsTarget = activeGoals.reduce((s, g) => s + g.target, 0);
  $: monthlyFixedAvg = Math.max(
    0,
    budgetEntries
      .filter((e) => e.day.startsWith(period) && e.kind === 'fixo')
      .reduce((s, e) => s + e.amount, 0),
  );
  $: hasReserveGoal = activeGoals.some((g) => g.name.toLocaleLowerCase('pt-BR').includes('reserva'));

  function forecast(items: (PlanRow & { key: string; index: number })[], month: string, start: number) {
    let projected = start;
    return items
      .filter((r) => r.day.slice(0, 7) <= month)
      .map((r) => {
        if (!r.settled && r.method !== 'credit') projected += r.kind === 'entrada' ? r.amount : -r.amount;
        return { ...r, projected };
      })
      .filter((r) => r.day.startsWith(month) || !r.settled);
  }

  function monthsUntil(deadline?: string | null): number {
    if (!deadline) return 0;
    const [ty, tm] = today.split('-').map(Number);
    const [dy, dm] = deadline.split('-').map(Number);
    return Math.max(1, (dy - ty) * 12 + (dm - tm));
  }

  async function open(next: DialogMode | 'receipts', series = '', position = 0, extra?: { budget?: CategoryBudget; goal?: FinancialGoal; rule?: CategoryRule; presetRulePattern?: string }) {
    mode = next === 'receipts' ? 'plan' : next;
    key = series;
    index = position;
    error = '';
    notice = '';
    amount = undefined;
    months = 1;
    description = '';
    category = '';
    day = period === today.slice(0, 7) ? today : period + '-01';
    following = false;
    kind = 'fixo';
    scope = 'pessoal';
    tagsInput = '';
    notes = '';
    twoReceipts = false;
    calculateNet = true;
    estimated = false;
    secondDay = period + '-20';
    secondAmount = undefined;
    effectiveAmount = undefined;
    receiptRequest = crypto.randomUUID();
    account = active[0]?.id || '';
    method = 'debit';
    card = cards[0]?.id || '';
    preview = [];

    if (next === 'receipts') {
      kind = 'entrada';
      method = 'debit';
      twoReceipts = true;
      estimated = true;
      months = 12;
      day = period + '-05';
      description = 'Salário';
      category = 'Salário';
      calculateNet = true;
    }

    const row = plans.find((p) => p.id === series)?.rows[position];
    if (row) {
      estimated = row.estimated || false;
      effectiveAmount = row.amount / 100;
      kind = row.kind;
      method = row.method || 'debit';
      card = row.card || cards[0]?.id || '';
      account = active.find((a) => a.id === row.account)?.id || active[0]?.id || '';
      scope = row.scope || 'pessoal';
      tagsInput = (row.tags || []).join(', ');
      notes = row.notes || '';
      if (mode === 'plan' || mode === 'delete_plan' || mode === 'unsettle') {
        ({ description, category, day, kind } = row);
        amount = row.amount / 100;
      }
    }
    if (mode === 'settle') day = today;

    budgetRollover = false;
    if (mode === 'budget' && extra?.budget) {
      category = extra.budget.category;
      amount = extra.budget.amount / 100;
      budgetRollover = Boolean(extra.budget.rollover);
    }

    if (mode === 'goal') {
      editingGoal = extra?.goal;
      goalName = editingGoal?.name || '';
      goalTarget = editingGoal ? editingGoal.target / 100 : undefined;
      goalCurrent = editingGoal ? editingGoal.current / 100 : 0;
      goalDeadline = editingGoal?.deadline || '';
      goalAccount = editingGoal?.account || '';
      goalNotes = editingGoal?.notes || '';
    }

    if (mode === 'contribute' && extra?.goal) {
      editingGoal = extra.goal;
      contribDirection = 'add';
      contribAmount = undefined;
      day = today;
      contribFrom = active.find((a) => a.id !== extra.goal?.account)?.id || active[0]?.id || '';
      contribTransfer = Boolean(extra.goal.account && contribFrom && contribFrom !== extra.goal.account);
    }

    if (mode === 'rule') {
      editingRule = extra?.rule;
      rulePattern = editingRule?.pattern || extra?.presetRulePattern || '';
      ruleCategory = editingRule?.category || '';
      ruleKind = editingRule?.kind || '';
      ruleScope = editingRule?.scope || '';
      ruleTags = (editingRule?.tags || []).join(', ');
    }

    await tick();
    dialog.showModal();
  }

  async function createEmergencyGoal() {
    if (busy || !monthlyFixedAvg) return;
    busy = true;
    error = '';
    try {
      await financeAction('goals', {
        name: 'Reserva de emergência (6 meses)',
        target: monthlyFixedAvg * 6,
        current: 0,
        notes: 'Calculada com base em 6x seus gastos fixos mensais.',
      });
      await load();
      notice = 'Meta de reserva de emergência criada!';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao criar meta.';
    } finally {
      busy = false;
    }
  }

  async function deleteGoal(g: FinancialGoal) {
    if (busy || !window.confirm(`Excluir a meta "${g.name}"?`)) return;
    busy = true;
    try {
      await financeAction('goals/' + encodeURIComponent(g.id), undefined, 'DELETE');
      await load();
      notice = 'Meta excluída.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao excluir meta.';
    } finally {
      busy = false;
    }
  }

  async function deleteBudgetItem(b: CategoryBudget) {
    if (busy) return;
    busy = true;
    try {
      await financeAction('budgets/' + encodeURIComponent(b.id), undefined, 'DELETE');
      await load();
      notice = `Limite de ${b.category} removido.`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao remover limite.';
    } finally {
      busy = false;
    }
  }

  async function copyFromPreviousMonth() {
    if (busy) return;
    busy = true;
    try {
      const res = await financeAction<{ count: number }>('budgets/copy', {
        source_month: prevMonth,
        target_month: period,
        overwrite: false,
      });
      await load();
      notice = res.count > 0
        ? `${res.count} limite(s) copiado(s) de ${prevMonth.split('-').reverse().join('/')}.`
        : 'Todos os limites do mês anterior já estavam definidos neste mês.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao copiar limites.';
    } finally {
      busy = false;
    }
  }

  async function deleteRuleItem(r: CategoryRule) {
    if (busy) return;
    busy = true;
    try {
      await financeAction('rules/' + encodeURIComponent(r.id), undefined, 'DELETE');
      await load();
      notice = 'Regra excluída.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao excluir regra.';
    } finally {
      busy = false;
    }
  }

  async function applyRulesNow() {
    if (busy) return;
    busy = true;
    try {
      const res = await financeAction<{ updated: number }>('rules/apply', {});
      await load();
      notice = res.updated > 0
        ? `${res.updated} lançamento(s) sem categoria foram categorizados automaticamente.`
        : 'Nenhum lançamento sem categoria correspondeu às regras cadastradas.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao aplicar regras.';
    } finally {
      busy = false;
    }
  }

  async function parseFile() {
    const file = fileInput.files?.[0];
    preview = [];
    error = '';
    if (!file) return;
    busy = true;
    try {
      if (file.size > 2000000) throw new Error('Selecione um arquivo de até 2 MB.');
      const bytes = await file.arrayBuffer();
      let text: string;
      try {
        text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      } catch {
        text = new TextDecoder('windows-1252').decode(bytes);
      }
      const data = await financeAction<Preview[]>('imports/preview', {
        text,
        format: file.name.toLowerCase().endsWith('.ofx') ? 'ofx' : 'csv',
        target: importTarget,
      });
      const seen = new Set<string>();
      preview = data.map((row) => {
        const rule = matchCategoryRule(row.description, rules);
        const autoCat = rule?.category || row.category || 'Sem categoria';
        const autoKind = (rule?.kind && !(importTarget === 'card' && rule.kind === 'entrada')) ? rule.kind : row.kind;
        if (importTarget === 'card') {
          const imported = seen.has(row.reference) || purchases.some((p) => p.card === card && p.reference === row.reference);
          seen.add(row.reference);
          const related = purchases.filter((p) => p.card === card && p.day === row.day && p.amount === row.amount);
          const status = imported ? 'Já importado' : related.length ? 'Possível correspondência' : 'Novo';
          return {
            ...row,
            category: autoCat,
            kind: autoKind === 'entrada' ? 'variável' : autoKind,
            scope: rule?.scope || 'pessoal',
            tags: rule?.tags || [],
            status,
            selected: status === 'Novo',
            matches: related.map((p) => p.description + ' · ' + money(p.amount)).join(', '),
          };
        }
        const related = entries.filter(
          (e) =>
            (e.account === account || e.destination === account) &&
            e.day === row.day &&
            e.amount === row.amount &&
            (row.kind === 'entrada') === (e.kind === 'entrada' || e.destination === account),
        );
        const imported = seen.has(row.reference) || entries.some((e) => e.account === account && e.reference === row.reference);
        seen.add(row.reference);
        const candidates = entries.filter(
          (e) => e.account === account && e.day === row.day && e.description.trim().toLowerCase() === row.description.trim().toLowerCase(),
        );
        const status = imported
          ? 'Já importado'
          : related.length
            ? 'Possível correspondência'
            : candidates.length
              ? 'Conferir diferença de valor'
              : 'Novo';
        return {
          ...row,
          category: autoCat,
          kind: autoKind,
          scope: rule?.scope || 'pessoal',
          tags: rule?.tags || [],
          status,
          selected: status === 'Novo',
          matches: (related.length ? related : candidates).map((e) => e.description + ' · ' + money(e.amount)).join(', '),
        };
      });
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao ler o arquivo.';
    } finally {
      busy = false;
    }
  }

  async function quickSaveRule(row: Preview) {
    if (!row.category || row.category === 'Sem categoria') return;
    const token = row.description.split(/\s+/).slice(0, 2).join(' ');
    try {
      await financeAction('rules', { pattern: token, category: row.category, kind: row.kind });
      await load();
      notice = `Regra criada: "${token}" → ${row.category}`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao criar regra.';
    }
  }

  async function submit() {
    if (busy) return;
    error = '';
    busy = true;
    try {
      const cents = Math.round((amount || 0) * 100);
      if (mode === 'plan' && twoReceipts && kind === 'entrada' && !key) {
        const common = { kind, description, category: category.trim() || 'Salário', method: 'debit', account: account || null, months, estimated };
        await financeAction('plans/receipts', {
          request_id: receiptRequest,
          first: { ...common, description: description.trim() + ' · 1º recebimento', day, amount: salaryAmounts[0] },
          second: { ...common, description: description.trim() + ' · 2º recebimento', day: secondDay, amount: salaryAmounts[1] },
        });
        notice = 'Previsões de salário cadastradas.';
      } else if (mode === 'plan') {
        await financeAction(
          key ? 'plans/' + key + '/' + index + '?following=' + following : 'plans',
          {
            estimated,
            method: kind === 'entrada' ? 'debit' : method,
            account: method === 'debit' ? account || null : null,
            card: method === 'credit' ? card : null,
            description,
            category: category.trim() || 'Sem categoria',
            day,
            amount: cents,
            kind,
            months,
            scope,
            tags: parseTagsInput(tagsInput),
            notes: notes.trim() || null,
          },
          key ? 'PUT' : 'POST',
        );
        notice = 'Agenda atualizada.';
      } else if (mode === 'delete_plan') {
        await financeAction('plans/' + key + '/' + index + '?following=' + following, undefined, 'DELETE');
        notice = following ? 'Agendamento e parcelas seguintes cancelados.' : 'Agendamento cancelado.';
      } else if (mode === 'settle') {
        await financeAction('plans/' + key + '/' + index + '/settle', {
          amount: Math.round((effectiveAmount || 0) * 100),
          method: kind === 'entrada' ? 'debit' : method,
          account: method === 'debit' ? account : null,
          card: method === 'credit' ? card : null,
          day,
        });
        notice = method === 'credit' ? 'Gasto lançado na fatura do cartão.' : 'Baixa registrada no extrato.';
      } else if (mode === 'unsettle') {
        await financeAction('plans/' + key + '/' + index + '/unsettle', {});
        notice = 'Baixa estornada. O item voltou a ficar pendente na agenda.';
      } else if (mode === 'budget') {
        await financeAction('budgets', { month: period, category, amount: cents, rollover: budgetRollover }, 'PUT');
        notice = 'Limite mensal atualizado.';
      } else if (mode === 'goal') {
        const payload = {
          name: goalName.trim(),
          target: Math.round((goalTarget || 0) * 100),
          current: Math.round((goalCurrent || 0) * 100),
          deadline: goalDeadline || null,
          account: goalAccount || null,
          notes: goalNotes.trim() || null,
        };
        await financeAction(editingGoal ? 'goals/' + editingGoal.id : 'goals', payload, editingGoal ? 'PUT' : 'POST');
        notice = editingGoal ? 'Meta atualizada.' : 'Meta criada.';
      } else if (mode === 'contribute' && editingGoal) {
        const rawCents = Math.round((contribAmount || 0) * 100);
        const signed = contribDirection === 'withdraw' ? -rawCents : rawCents;
        await financeAction('goals/' + editingGoal.id + '/contribute', {
          amount: signed,
          day,
          from_account: contribFrom || null,
          record_transfer: contribTransfer,
        });
        notice = contribDirection === 'add' ? 'Aporte registrado na meta.' : 'Resgate registrado na meta.';
      } else if (mode === 'rule') {
        const payload = {
          pattern: rulePattern.trim(),
          category: ruleCategory.trim(),
          kind: ruleKind || null,
          scope: ruleScope || null,
          tags: parseTagsInput(ruleTags),
        };
        await financeAction(editingRule ? 'rules/' + editingRule.id : 'rules', payload, editingRule ? 'PUT' : 'POST');
        notice = editingRule ? 'Regra atualizada.' : 'Regra criada.';
      } else if (mode === 'import') {
        const chosen = preview.filter((r) => r.selected);
        if (importTarget === 'card') {
          const rowsPayload = chosen.map(({ status, selected, matches, ...r }) => ({
            ...r,
            kind: r.kind === 'entrada' ? 'variável' : r.kind,
            installments: 1,
          }));
          const result = await financeAction<{ count: number }>(`cards/${encodeURIComponent(card)}/imports`, rowsPayload);
          notice = result.count + ' compra(s) importada(s) na fatura do cartão.';
        } else {
          const rowsPayload = chosen.map(({ status, selected, matches, ...r }) => ({ ...r, account }));
          const result = await financeAction<{ count: number }>('imports', rowsPayload);
          notice = result.count + ' movimentação(ões) importada(s) na conta.';
        }
      }
      dialog.close();
      haptic('success');
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao salvar.';
    } finally {
      busy = false;
    }
  }
</script>

<section class="work">
  <header>
    <div>
      <small>PLANEJAMENTO</small>
      <h2>Agenda, limites, metas e automação</h2>
    </div>
    <nav aria-label="Controle financeiro">
      {#each tabs as t}
        <button type="button" aria-pressed={t === tab} on:click={() => { tab = t; notice = ''; }}>{t}</button>
      {/each}
    </nav>
  </header>

  {#if notice}<p role="status" class="notice">{notice}</p>{/if}

  {#if tab === 'Agenda'}
    <header class="sub-header">
      <h3>Agenda até {period.split('-').reverse().join('/')}</h3>
      <div class="btn-row">
        <button type="button" on:click={() => open('receipts')}>Planejar salário</button>
        <button type="button" class="primary" on:click={() => open('plan')}>＋ Agendar</button>
      </div>
    </header>
    {#each agenda as r (r.key + '-' + r.index)}
      <div
        class="line swipeable"
        use:swipeRow={{
          disabled: Boolean(r.settled) || (!active.length && !cards.length),
          onSwipeRight: !r.settled && (active.length || cards.length) ? () => open('settle', r.key, r.index) : undefined,
        }}
      >
        <div>
          <b>{r.description}</b>
          <small>
            {(r.settled_day || r.day).split('-').reverse().join('/')} {r.estimated && !r.settled ? '(aproximada)' : ''} ·
            {r.kind === 'entrada' ? 'A receber' : 'A pagar'} ·
            {r.settled ? (r.method === 'credit' ? 'Lançado na fatura' : r.kind === 'entrada' ? 'Recebido' : 'Liquidado') : r.kind === 'entrada' && r.estimated ? 'Aguardando recebimento' : r.day < today ? 'Em atraso' : 'Pendente'} ·
            {r.method === 'credit' ? 'Crédito · ' + (cards.find((c) => c.id === r.card)?.name || 'Cartão') : 'Conta · ' + (accounts.find((a) => a.id === r.account)?.name || 'Definir na baixa')}
            {#if r.scope === 'profissional'} · Profissional{/if}
          </small>
        </div>
        <div class="right-col">
          <b data-flow={r.kind === 'entrada' ? 'income' : 'expense'}>{r.kind === 'entrada' ? '+' : '−'} {money(r.settled_amount ?? r.amount, $hideValues)}</b>
          {#if !r.settled}
            <small>{r.method === 'credit' ? 'Cobrança na fatura na baixa' : 'Saldo previsto ' + money(r.projected, $hideValues)}</small>
          {/if}
        </div>
        <div class="btn-row">
          {#if !r.settled}
            <button type="button" on:click={() => open('plan', r.key, r.index)}>Editar</button>
            <button type="button" class="danger-ghost" on:click={() => open('delete_plan', r.key, r.index)}>Cancelar</button>
            <button type="button" class="primary" disabled={!active.length && !cards.length} on:click={() => open('settle', r.key, r.index)}>
              {r.kind === 'entrada' ? 'Confirmar recebimento' : 'Registrar baixa'}
            </button>
          {:else}
            <button type="button" on:click={() => open('unsettle', r.key, r.index)}>↶ Estornar</button>
          {/if}
        </div>
      </div>
    {:else}
      <p class="empty-note">Nenhum vencimento até o fim do período. Agende um pagamento ou recebimento para projetar seu saldo.</p>
    {/each}

  {:else if tab === 'Limites'}
    <header class="sub-header">
      <h3>Orçamento por categoria · {period.split('-').reverse().join('/')}</h3>
      <div class="btn-row">
        {#if prevMonthBudgetCount > 0}
          <button type="button" disabled={busy} on:click={copyFromPreviousMonth}>⧉ Copiar de {prevMonth.split('-').reverse().join('/')}</button>
        {/if}
        <button type="button" class="primary" on:click={() => open('budget')}>＋ Definir limite</button>
      </div>
    </header>
    {#each limits as b (b.id)}
      {@const status = b.spent > b.effectiveLimit ? 'over' : b.pct >= 80 ? 'warn' : 'ok'}
      <div class="line">
        <div class="limit-info">
          <div class="limit-head">
            <b>{b.category}</b>
            <span class="pill" class:pill-over={status === 'over'} class:pill-warn={status === 'warn'}>
              {status === 'over' ? 'Acima do limite' : status === 'warn' ? `Atenção (${b.pct}%)` : `${b.pct}% usado`}
            </span>
            {#if b.rollover}
              <span class="pill">Rollover {b.rolloverDelta >= 0 ? '+' : '−'}{money(Math.abs(b.rolloverDelta), $hideValues)}</span>
            {/if}
          </div>
          <small>{money(b.spent, $hideValues)} utilizados de {money(b.effectiveLimit, $hideValues)}{b.rollover && b.rolloverDelta !== 0 ? ` (base ${money(b.amount, $hideValues)})` : ''}</small>
          <progress class:warn={status === 'warn'} class:over={status === 'over'} value={b.spent} max={b.effectiveLimit} aria-label={'Consumo de ' + b.category}></progress>
        </div>
        <strong data-flow={b.spent > b.effectiveLimit ? 'expense' : 'neutral'}>
          {money(Math.abs(b.effectiveLimit - b.spent), $hideValues)} {b.spent > b.effectiveLimit ? 'acima' : 'disponíveis'}
        </strong>
        <div class="btn-row">
          <button type="button" on:click={() => inspect(b.category)}>Ver gastos</button>
          <button type="button" on:click={() => open('budget', '', 0, { budget: b })}>✎</button>
          <button type="button" class="danger-ghost" aria-label={'Remover limite de ' + b.category} on:click={() => deleteBudgetItem(b)}>✕</button>
        </div>
      </div>
    {:else}
      <p class="empty-note">Defina quanto pretende gastar em cada categoria neste mês{prevMonthBudgetCount > 0 ? ' ou copie os limites do mês anterior.' : '.'}</p>
    {/each}

  {:else if tab === 'Metas'}
    <header class="sub-header">
      <div>
        <h3>Metas e caixinhas</h3>
        <small>Acumulado: <b>{money(totalGoalsSaved, $hideValues)}</b> de {money(totalGoalsTarget, $hideValues)}</small>
      </div>
      <button type="button" class="primary" on:click={() => open('goal')}>＋ Nova meta</button>
    </header>

    {#if !hasReserveGoal && monthlyFixedAvg > 0}
      <div class="suggestion-box">
        <div>
          <b>Sugestão inteligente: Reserva de emergência</b>
          <small>Com base nos seus gastos fixos deste mês ({money(monthlyFixedAvg, $hideValues)}), uma reserva de 6 meses equivale a <b>{money(monthlyFixedAvg * 6, $hideValues)}</b>.</small>
        </div>
        <button type="button" class="primary" disabled={busy} on:click={createEmergencyGoal}>Criar meta de reserva</button>
      </div>
    {/if}

    <div class="goals-grid">
      {#each activeGoals as g (g.id)}
        {@const pct = g.target > 0 ? Math.min(100, Math.round((g.current / g.target) * 100)) : 0}
        {@const remaining = Math.max(0, g.target - g.current)}
        {@const monthsLeft = monthsUntil(g.deadline)}
        {@const linkedAcc = accounts.find((a) => a.id === g.account)}
        <article class="goal-card">
          <div class="limit-head">
            <b>{g.name}</b>
            <span class="pill" class:pill-done={pct >= 100}>{pct >= 100 ? 'Concluída ✓' : `${pct}%`}</span>
          </div>
          <div class="goal-nums">
            <strong data-flow="income">{money(g.current, $hideValues)}</strong>
            <small>de {money(g.target, $hideValues)}{remaining > 0 ? ` · faltam ${money(remaining, $hideValues)}` : ''}</small>
          </div>
          <progress value={g.current} max={g.target} aria-label={'Progresso de ' + g.name}></progress>
          <small>
            {#if g.deadline}Prazo: {g.deadline.split('-').reverse().join('/')} {remaining > 0 ? `· aporte sugerido ${money(Math.ceil(remaining / monthsLeft), $hideValues)}/mês` : ''}{:else}Sem prazo definido{/if}
            {#if linkedAcc} · Conta: {linkedAcc.name}{/if}
          </small>
          {#if g.notes}<small>{g.notes}</small>{/if}
          <div class="btn-row goal-actions">
            <button type="button" class="primary" on:click={() => open('contribute', '', 0, { goal: g })}>± Aportar / Resgatar</button>
            <button type="button" on:click={() => open('goal', '', 0, { goal: g })}>✎</button>
            <button type="button" class="danger-ghost" aria-label={'Excluir meta ' + g.name} on:click={() => deleteGoal(g)}>🗑</button>
          </div>
        </article>
      {:else}
        <p class="empty-note">Crie metas para reserva de emergência, viagens, equipamentos ou investimentos e acompanhe sua evolução.</p>
      {/each}
    </div>

  {:else if tab === 'Regras'}
    <header class="sub-header">
      <div>
        <h3>Regras de categorização automática</h3>
        <small>Aplicadas automaticamente na importação de extratos/faturas e no lançamento inteligente.</small>
      </div>
      <div class="btn-row">
        {#if rules.length > 0}
          <button type="button" disabled={busy} on:click={applyRulesNow}>⚡ Aplicar a "Sem categoria"</button>
        {/if}
        <button type="button" class="primary" on:click={() => open('rule')}>＋ Nova regra</button>
      </div>
    </header>
    {#each rules as r (r.id)}
      <div class="line">
        <div>
          <b>Contém "{r.pattern}" → {r.category}</b>
          <small>
            {r.kind ? `Tipo: ${r.kind}` : 'Mantém tipo original'}
            {r.scope ? ` · Escopo: ${r.scope}` : ''}
            {r.tags?.length ? ` · Tags: ${r.tags.map((t) => '#' + t).join(' ')}` : ''}
          </small>
        </div>
        <div class="btn-row">
          <button type="button" on:click={() => open('rule', '', 0, { rule: r })}>Editar</button>
          <button type="button" class="danger-ghost" on:click={() => deleteRuleItem(r)}>Excluir</button>
        </div>
      </div>
    {:else}
      <p class="empty-note">Crie regras como <b>"ifood" → Alimentação</b> ou <b>"uber" → Transporte</b> para nunca mais categorizar manualmente o que se repete.</p>
    {/each}

  {:else}
    <header class="sub-header">
      <div>
        <h3>Conciliação de extrato e fatura</h3>
        <small>Importe arquivos OFX ou CSV do banco (Nubank, Inter, Itaú, Bradesco, C6…) ou da fatura do cartão com categorização automática.</small>
      </div>
      <div class="btn-row">
        <button type="button" class="primary" disabled={!active.length} on:click={() => { importTarget = 'bank'; void open('import'); }}>＋ Importar extrato bancário</button>
        <button type="button" disabled={!cards.length} on:click={() => { importTarget = 'card'; void open('import'); }}>＋ Importar fatura de cartão</button>
      </div>
    </header>
    <p class="empty-note">
      Na prévia da importação, suas <b>{rules.length} regra(s)</b> são aplicadas automaticamente e você ainda pode ajustar categoria e tipo linha a linha antes de confirmar.
    </p>
  {/if}
</section>

<dialog bind:this={dialog} use:lightDismiss={busy} class:wide={mode === 'plan' || mode === 'goal' || mode === 'rule' || mode === 'import'} on:cancel={(e) => { if (busy) e.preventDefault(); }} aria-labelledby="planning-title">
  <form on:submit|preventDefault={submit}>
    <div class="dialog-header">
      <h2 id="planning-title">
        {mode === 'plan' && twoReceipts
          ? 'Planejar salário'
          : {
              plan: key ? 'Editar agendamento' : 'Agendar movimentação',
              delete_plan: 'Cancelar agendamento',
              settle: kind === 'entrada' ? 'Confirmar recebimento' : 'Registrar baixa',
              unsettle: 'Estornar baixa',
              budget: 'Limite mensal por categoria',
              goal: editingGoal ? 'Editar meta' : 'Nova meta financeira',
              contribute: editingGoal ? `Movimentar · ${editingGoal.name}` : 'Aportar na meta',
              rule: editingRule ? 'Editar regra automática' : 'Nova regra de categorização',
              import: importTarget === 'card' ? 'Importar fatura de cartão' : 'Importar extrato bancário',
            }[mode]}
      </h2>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={busy} on:click={() => dialog.close()}>&times;</button>
    </div>
    <fieldset disabled={busy}>
      {#if mode === 'delete_plan'}
        <p>Cancelar <strong>{description}</strong> ({day.split('-').reverse().join('/')})?</p>
        <label>
          Abrangência
          <select bind:value={following}>
            <option value={false}>Somente esta parcela</option>
            <option value={true}>Esta e todas as próximas pendentes</option>
          </select>
        </label>
      {:else if mode === 'unsettle'}
        <p>Estornar a baixa de <strong>{description}</strong>?</p>
        <small>O lançamento correspondente no extrato (ou compra não paga no cartão) será removido e o agendamento voltará a ficar pendente.</small>
      {:else if mode === 'goal'}
        <div class="two-col">
          <label>Nome da meta<input required maxlength="80" bind:value={goalName} placeholder="Ex. Reserva de emergência, Viagem" /></label>
          <label>Prazo desejado (opcional)<input type="date" bind:value={goalDeadline} /></label>
        </div>
        <div class="two-col">
          <label>Valor alvo (R$)<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: goalTarget, change: (v) => (goalTarget = v), min: .01, max: 999999999.99 }} /></label>
          <label>Valor já acumulado (R$)<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: goalCurrent, change: (v) => (goalCurrent = v), min: 0, max: 999999999.99 }} /></label>
        </div>
        <div class="two-col">
          <label>
            Conta de reserva vinculada (opcional)
            <select bind:value={goalAccount}>
              <option value="">Sem vínculo</option>
              {#each active as a}<option value={a.id}>{a.name}</option>{/each}
            </select>
          </label>
          <label>Observações (opcional)<input maxlength="300" bind:value={goalNotes} /></label>
        </div>
      {:else if mode === 'contribute' && editingGoal}
        <p>Saldo atual da meta: <b>{money(editingGoal.current)}</b> de {money(editingGoal.target)}</p>
        <label>
          Operação
          <select bind:value={contribDirection}>
            <option value="add">＋ Aportar na meta</option>
            <option value="withdraw">− Resgatar da meta</option>
          </select>
        </label>
        <label>Valor (R$)<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: contribAmount, change: (v) => (contribAmount = v), min: .01, max: 999999999.99 }} /></label>
        {#if editingGoal.account && active.length >= 2}
          <label class="choice"><input type="checkbox" bind:checked={contribTransfer} /> Registrar transferência automática entre contas</label>
          {#if contribTransfer}
            <label>
              {contribDirection === 'add' ? 'Conta de origem' : 'Conta de destino'}
              <select required bind:value={contribFrom}>
                {#each active.filter((a) => a.id !== editingGoal?.account) as a}
                  <option value={a.id}>{a.name}</option>
                {/each}
              </select>
            </label>
            <label>Data da transferência<input type="date" required bind:value={day} /></label>
          {/if}
        {/if}
      {:else if mode === 'rule'}
        <div class="two-col">
          <label>Quando a descrição contiver<input required maxlength="80" bind:value={rulePattern} placeholder="Ex. ifood, uber, netflix" /></label>
          <label>Aplicar categoria<input required list="finance-categories" maxlength="60" bind:value={ruleCategory} placeholder="Ex. Alimentação" /></label>
        </div>
        <div class="three-col">
          <label>
            Definir tipo (opcional)
            <select bind:value={ruleKind}>
              <option value="">Manter tipo original</option>
              <option value="variável">Gasto variável</option>
              <option value="fixo">Gasto fixo</option>
              <option value="entrada">Entrada</option>
            </select>
          </label>
          <label>
            Escopo (opcional)
            <select bind:value={ruleScope}>
              <option value="">Padrão (Pessoal)</option>
              <option value="pessoal">Pessoal</option>
              <option value="profissional">Profissional</option>
            </select>
          </label>
          <label>Tags automáticas<input maxlength="120" bind:value={ruleTags} placeholder="delivery, recorrente" /></label>
        </div>
      {:else}
        {#if mode === 'plan' && twoReceipts}
          <p>Informe os valores brutos previstos. A estimativa aplica INSS progressivo e IRRF mensal de 2026 ao total do salário e distribui o líquido entre os dois recebimentos.</p>
          <label class="choice"><input type="checkbox" bind:checked={calculateNet} /> Estimar salário líquido CLT</label>
          {#if calculateNet}
            <div class="tax-preview">
              <div><small>Bruto mensal</small><b>{money(salaryEstimate.gross)}</b></div>
              <div><small>INSS estimado</small><b data-flow="expense">− {money(salaryEstimate.inss)}</b></div>
              <div><small>IRRF estimado</small><b data-flow="expense">− {money(salaryEstimate.irrf)}</b></div>
              <div><small>Líquido estimado</small><b data-flow="income">{money(salaryEstimate.net)}</b></div>
            </div>
            <p class="tax-note">Estimativa CLT sem dependentes, pensão ou outros descontos.</p>
          {/if}
        {/if}
        {#if mode === 'plan'}
          <div class="two-col">
            <label>Descrição<input required maxlength="160" bind:value={description} /></label>
            {#if !twoReceipts}
              <label>
                Tipo
                <select bind:value={kind} on:change={(e) => { if (e.currentTarget.value === 'entrada') method = 'debit'; }}>
                  <option value="fixo">Pagamento fixo</option>
                  <option value="variável">Pagamento variável</option>
                  <option value="entrada">Recebimento</option>
                </select>
              </label>
            {:else}
              <label>Repetir por quantos meses<input type="number" min="1" max="120" step="1" required bind:value={months} /></label>
            {/if}
          </div>
          <div class="two-col">
            <label>{twoReceipts ? 'Primeira data prevista' : kind === 'entrada' ? 'Data prevista' : 'Vencimento'}<input type="date" required bind:value={day} /></label>
            {#if !twoReceipts}
              {#if key}
                <label>
                  Aplicar alteração
                  <select bind:value={following}>
                    <option value={false}>Somente esta parcela</option>
                    <option value={true}>Esta e as próximas pendentes</option>
                  </select>
                </label>
              {:else}
                <label>{kind === 'entrada' ? 'Repetir por quantos meses' : 'Parcelas mensais'}<input type="number" min="1" max="120" step="1" required bind:value={months} /></label>
              {/if}
            {:else}
              <label>Segunda data prevista<input type="date" required bind:value={secondDay} /></label>
            {/if}
          </div>
          {#if kind === 'entrada'}
            <label class="choice"><input type="checkbox" bind:checked={estimated} /> Data aproximada (o saldo atualiza ao confirmar o recebimento real)</label>
          {/if}
        {/if}
        {#if mode === 'plan' || mode === 'budget'}
          <div class="two-col">
            <label>Categoria<input list="finance-categories" required={mode === 'budget'} maxlength="60" bind:value={category} placeholder="Ex. Moradia" /></label>
            <label>
              {mode === 'budget' ? 'Limite' : twoReceipts ? 'Valor bruto 1º recebimento' : kind === 'entrada' ? 'Valor previsto' : 'Valor por parcela'} (R$)
              <input required type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: (v) => (amount = v), min: .01, max: 999999999.99 }} />
            </label>
          </div>
          {#if mode === 'plan' && twoReceipts && kind === 'entrada' && !key}
            <div class="two-col">
              <label>Valor bruto 2º recebimento (R$)<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: secondAmount, change: (v) => (secondAmount = v), min: .01, max: 999999999.99 }} /></label>
              {#if calculateNet}<small style="align-self:end">Líquidos previstos: 1º {money(salaryAmounts[0])} · 2º {money(salaryAmounts[1])}</small>{/if}
            </div>
          {/if}
          {#if mode === 'budget'}
            <label class="choice"><input type="checkbox" bind:checked={budgetRollover} /> Ativar Rollover (acumular sobra ou déficit do mês anterior)</label>
          {/if}
        {/if}
        {#if mode === 'plan' && !twoReceipts}
          <div class="two-col">
            <label>Escopo<select bind:value={scope}><option value="pessoal">Pessoal</option><option value="profissional">Profissional</option></select></label>
            <label>Tags (opcional)<input maxlength="120" bind:value={tagsInput} placeholder="Ex. casa, fixo" /></label>
          </div>
        {/if}
        {#if mode === 'settle'}
          <label>
            {kind === 'entrada' ? 'Valor efetivamente recebido (R$)' : 'Valor efetivamente pago (R$)'}
            <input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: effectiveAmount, change: (v) => (effectiveAmount = v), min: .01, max: 999999999.99 }} />
          </label>
          <small>Você pode ajustar o valor real caso a conta ou recebimento tenha variado este mês.</small>
        {/if}
        {#if (mode === 'plan' || mode === 'settle') && kind !== 'entrada'}
          <label>Forma de pagamento<select bind:value={method}><option value="debit">Débito · conta bancária</option><option value="credit">Crédito · fatura do cartão</option></select></label>
        {/if}
        {#if ((mode === 'plan' || mode === 'settle') && method === 'credit' && kind !== 'entrada') || (mode === 'import' && importTarget === 'card')}
          <label>
            Cartão de crédito
            <select required bind:value={card} on:change={() => { if (mode === 'import') { preview = []; if (fileInput) fileInput.value = ''; } }}>
              <option value="" disabled>Selecione um cartão</option>
              {#each cards as c}<option value={c.id}>{c.name}</option>{/each}
            </select>
          </label>
          {#if !cards.length}<small>Cadastre um cartão na seção Cartões.</small>{/if}
        {:else if mode === 'plan' || mode === 'settle' || (mode === 'import' && importTarget === 'bank')}
          <label>
            Conta
            <select required bind:value={account} on:change={() => { preview = []; if (fileInput) fileInput.value = ''; }}>
              {#each active as a}<option value={a.id}>{a.name}</option>{/each}
            </select>
          </label>
        {/if}
        {#if mode === 'settle'}
          <label>{method === 'credit' ? 'Data da cobrança no cartão' : 'Data do pagamento ou recebimento'}<input type="date" max={method === 'credit' || kind === 'entrada' ? today : undefined} required bind:value={day} /></label>
        {/if}
        {#if mode === 'import'}
          <label>Arquivo OFX ou CSV<input type="file" accept=".csv,.ofx" required bind:this={fileInput} on:change={parseFile} /></label>
          <small>
            {importTarget === 'card'
              ? 'Aceita CSV de fatura (ex.: Nubank date,title,amount) ou OFX. Créditos/pagamentos de fatura são ignorados automaticamente.'
              : 'Aceita OFX ou CSV de bancos brasileiros (data, descrição/histórico/title e valor). Até 400 linhas.'}
          </small>
          {#if preview.length}
            <div class="preview-list">
              {#each preview as r (r.reference)}
                <div class="preview-item">
                  <label class="choice">
                    <input type="checkbox" disabled={r.status === 'Já importado'} bind:checked={r.selected} />
                    <span>
                      <b>{r.description}</b> · {r.day.split('-').reverse().join('/')} ·
                      <b data-flow={r.kind === 'entrada' ? 'income' : 'expense'}>{r.kind === 'entrada' ? '+' : '−'} {money(r.amount)}</b>
                      <small>{r.status}{r.matches ? ' · No extrato: ' + r.matches : ''}</small>
                    </span>
                  </label>
                  {#if r.status !== 'Já importado'}
                    <div class="preview-edit">
                      <input aria-label={'Categoria de ' + r.description} list="finance-categories" bind:value={r.category} placeholder="Categoria" />
                      <select aria-label={'Tipo de ' + r.description} bind:value={r.kind}>
                        {#if importTarget === 'bank'}<option value="entrada">Entrada</option>{/if}
                        <option value="variável">Variável</option>
                        <option value="fixo">Fixo</option>
                      </select>
                      {#if r.category && r.category !== 'Sem categoria'}
                        <button type="button" class="mini" title="Salvar como regra automática" on:click={() => quickSaveRule(r)}>＋ Regra</button>
                      {/if}
                    </div>
                  {/if}
                </div>
              {/each}
            </div>
          {/if}
        {/if}
      {/if}
      {#if error}<p role="alert">{error}</p>{/if}
      <footer>
        <!-- svelte-ignore a11y_autofocus -->
        <button type="button" autofocus={mode === 'delete_plan' || mode === 'unsettle'} on:click={() => dialog.close()}>Cancelar</button>
        <button type="submit" class="primary" class:danger={mode === 'delete_plan' || mode === 'unsettle'} disabled={mode === 'import' && !preview.some((r) => r.selected)}>
          {busy ? 'Processando…' : mode === 'import' ? `Importar (${preview.filter((r) => r.selected).length})` : mode === 'delete_plan' ? 'Confirmar cancelamento' : mode === 'unsettle' ? 'Estornar baixa' : 'Confirmar'}
        </button>
      </footer>
    </fieldset>
  </form>
</dialog>

<style>
  .work, dialog { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.55rem); margin-top: 1rem; }
  header, .line, footer, nav, .btn-row, .limit-head { display: flex; align-items: center; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
  .sub-header, .line { margin-top: 1rem; border-top: 1px solid var(--line, #e1e4ed); padding-top: 1rem; }
  .notice { background: var(--soft, #f6f7fb); border-left: 3px solid #368b70; border-radius: 8px; padding: .85rem 1rem; margin-top: .85rem; }
  h2 { font-size: 1.3rem; font-weight: 750; }
  h3, b { font-weight: 650; }
  small { display: block; color: var(--muted, #56647c); font-size: .78rem; }
  button, input, select { color: inherit; background: var(--card, #fff); border: 1px solid var(--line, #cbd3df); border-radius: 9px; padding: .5rem .72rem; font-size: .84rem; font-weight: 600; cursor: pointer; }
  button[aria-pressed=true], .primary { background: #4940bb; color: white; border-color: #4940bb; }
  button.danger { background: #a42137; color: white; border-color: #a42137; }
  .danger-ghost { color: var(--finance-expense); }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .mini { padding: .3rem .55rem; font-size: .75rem; }
  .right-col { text-align: right; }
  .empty-note { margin-top: 1rem; color: var(--muted, #56647c); font-size: .88rem; }
  .limit-info { flex: 1; min-width: min(100%, 220px); }
  .limit-head { justify-content: flex-start; gap: .5rem; }
  .pill { font-size: .72rem; font-weight: 700; padding: .1rem .5rem; border-radius: 99px; background: var(--soft); color: var(--muted); }
  .pill-warn { background: var(--finance-warn-soft); color: var(--finance-warn); }
  .pill-over { background: var(--finance-expense-soft); color: var(--finance-expense); }
  .pill-done { background: var(--finance-income-soft); color: var(--finance-income); }
  progress { width: 100%; height: 6px; margin-top: .35rem; accent-color: #4940bb; }
  progress.warn { accent-color: #d97706; }
  progress.over { accent-color: var(--finance-expense-chart); }
  .suggestion-box { margin-top: 1rem; padding: 1rem; border-radius: 14px; background: var(--soft, #f5f6fa); border: 1px dashed var(--line); display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
  .goals-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); gap: 1rem; margin-top: 1rem; }
  .goal-card { border: 1px solid var(--line, #dce1ec); border-radius: 14px; padding: 1rem; display: grid; gap: .55rem; background: var(--card, #fff); }
  .goal-nums strong { font-size: 1.45rem; letter-spacing: -.03em; display: block; }
  .goal-actions { margin-top: .35rem; justify-content: flex-start; }
  .preview-list { max-height: 290px; overflow-y: auto; display: grid; gap: .6rem; border: 1px solid var(--line); border-radius: 10px; padding: .6rem; }
  .preview-item { border-bottom: 1px solid var(--line); padding-bottom: .55rem; display: grid; gap: .4rem; }
  .preview-item:last-child { border-bottom: 0; padding-bottom: 0; }
  .preview-edit { display: flex; gap: .4rem; flex-wrap: wrap; padding-left: 1.5rem; }
  .preview-edit input { flex: 1; min-width: 120px; padding: .32rem .55rem; font-size: .8rem; }
  .preview-edit select { padding: .32rem 2rem .32rem .55rem; font-size: .8rem; }
  dialog { width: min(95vw, 520px); max-height: 92vh; margin: auto; color: inherit; }
  dialog.wide { width: min(95vw, 720px); }
  dialog:modal { overscroll-behavior: contain; }
  dialog::backdrop { overflow: hidden; overscroll-behavior: contain; }
  fieldset, label:not(.choice) { display: grid; gap: .32rem; min-width: 0; }
  fieldset { margin-top: .85rem; gap: .68rem; border: 0; padding: 0; }
  label { font-size: .82rem; font-weight: 650; }
  .two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .7rem; }
  .three-col { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .7rem; }
  .choice { display: flex; align-items: flex-start; gap: .5rem; font-weight: 500; }
  .tax-preview { display: grid; grid-template-columns: repeat(4, 1fr); gap: .75rem; padding: .85rem; border-radius: 12px; background: var(--soft, #f5f6fa); }
  .tax-note { font-size: .78rem; color: var(--muted, #56647c); }
  @media (max-width: 640px) { .two-col, .three-col, .tax-preview { grid-template-columns: 1fr; } }
</style>
