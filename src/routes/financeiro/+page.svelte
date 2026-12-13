<script lang="ts">
  import { browser } from '$app/environment';
  import { currencyInput } from '$lib/currencyInput';
  import { lightDismiss } from '$lib/lightDismiss';
  import { financeToday, closedUnpaidInvoices, invoiceReminder } from '$lib/invoiceAlerts';
  import Accounts from '$lib/Accounts.svelte';
  import Analytics from '$lib/Analytics.svelte';
  import Assistant from '$lib/Assistant.svelte';
  import Cards from '$lib/Cards.svelte';
  import Planning from '$lib/Planning.svelte';
  import Wealth from '$lib/Wealth.svelte';
  import HoldButton from '$lib/HoldButton.svelte';
  import { toast } from '$lib/toast';
  import { onDestroy, onMount, tick } from 'svelte';
  import {
    addAccount,
    addEntry,
    deleteCardPurchase,
    deleteEntry,
    editAccount,
    exportFinanceBackup,
    financeAction,
    getAiAlerts,
    getFxRates,
    getLedger,
    getQuotes,
    parseReceiptOcr,
    parseSmartEntry,
    removeAccountData,
    type AccountType,
    type AssistantBriefing,
    type BankAccount,
    type CardInvoice,
    type CardPurchase,
    type CategoryBudget,
    type CategoryRule,
    type CreditCard,
    type Currency,
    type DebtItem,
    type EntryScope,
    type FinancialGoal,
    type FxRatesResponse,
    type Investment,
    type LedgerEntry,
    type PlanSeries,
    type ProactiveAlert,
    type QuoteResponse,
    type SinkingFund,
    type SmartEntrySuggestion,
    type TaxCategory,
  } from '$lib/api';
  import {
    accountBalances,
    accountTypeLabels,
    categoryBreakdown,
    computePosition,
    DEFAULT_FX_RATES,
    hideValues,
    history,
    labels,
    money,
    parseTagsInput,
    purchasesToActivity,
    shiftIsoMonth,
    summary,
    taxCategoryLabels,
    type ExpenseBasis,
  } from '$lib/finance';
  import { computeDailyBudget, computeRunway, simulatePurchaseImpact } from '$lib/analytics';
  import { isVoiceSupported, startVoiceRecognition, type VoiceSession } from '$lib/voiceInput';
  import { haptic } from '$lib/haptics';
  import { swipeRow } from '$lib/swipeRow';
  import { exportJsonBackup, exportStatementCsv, exportStatementPdf } from '$lib/financeExport';

  const sections = ['Visão geral', '✨ Assistente IA', 'Análises', 'Movimentações', 'Contas', 'Cartões', 'Patrimônio', 'Planejamento'] as const;
  let section: (typeof sections)[number] = 'Visão geral';
  let planningTab: 'Agenda' | 'Limites' | 'Metas' | 'Regras' | 'Conciliação' = 'Agenda';
  let analyticsTab: 'Sankey' | 'Projeção' | 'DRE' | 'Assinaturas' | 'IRPF' | 'Copiloto' = 'Sankey';
  let wealthTab: 'Investimentos' | 'Dívidas' | 'FIRE' | 'Sazonais' | 'Conexões' = 'Dívidas';

  let accounts: BankAccount[] = [], entries: LedgerEntry[] = [];
  let cards: CreditCard[] = [], purchases: CardPurchase[] = [], invoices: CardInvoice[] = [];
  let plans: PlanSeries[] = [], budgets: CategoryBudget[] = [];
  let goals: FinancialGoal[] = [], rules: CategoryRule[] = [];
  let investments: Investment[] = [], debts: DebtItem[] = [], sinkingFunds: SinkingFund[] = [];
  let fx: FxRatesResponse | null = null;
  let quotes: QuoteResponse[] = [];
  let proactiveAlerts: ProactiveAlert[] = [];
  let aiBriefing: AssistantBriefing | null = null;
  let dismissedAlertIds = new Set<string>();
  let showAllAlerts = false;

  $: visibleProactiveAlerts = proactiveAlerts.filter((a) => !dismissedAlertIds.has(a.id));

  function dismissAlert(id: string) {
    const next = new Set(dismissedAlertIds);
    next.add(id);
    dismissedAlertIds = next;
  }

  function handleAlertAction(alert: ProactiveAlert) {
    if (alert.target === 'Patrimônio' && alert.subtab) {
      wealthTab = alert.subtab as typeof wealthTab;
    } else if (alert.target === 'Planejamento' && alert.subtab) {
      planningTab = alert.subtab as typeof planningTab;
    }
    const targetSection = sections.find((s) => s === alert.target) || '✨ Assistente IA';
    void navigate(targetSection);
  }

  let ready = false, busy = false, error = '', feedback = '', storage: string | undefined;
  let lastLoadedAt = 0;

  let today = financeToday();
  let month = today.slice(0, 7);
  let expenseBasis: ExpenseBasis = browser && localStorage.getItem('dinheiro-basis') === 'purchase' ? 'purchase' : 'installments';
  function setBasis(next: ExpenseBasis) {
    expenseBasis = next;
    if (browser) localStorage.setItem('dinheiro-basis', next);
  }

  // Statement filters
  type RangePreset = 'month' | '30d' | '90d' | 'year' | 'all' | 'custom';
  let rangePreset: RangePreset = 'month';
  let customStart = '', customEnd = '';
  let filterAccount = '', filterKind = '', filterCategory = '', filterMethod = '', filterScope = '', filterTag = '', search = '';

  // Batch selection in statement
  let selectedKeys = new Set<string>();
  let bulkCategory = '', bulkScope: '' | EntryScope = '', bulkKind: '' | 'fixo' | 'variável' = '', bulkTag = '';

  // Smart AI quick entry, Voice Input & Receipt OCR
  let smartText = '', smartBusy = false, smartError = '';
  let smartPreview: SmartEntrySuggestion | null = null;
  let ocrInput: HTMLInputElement;
  let ocrBusy = false;
  let smartVoiceSupported = false;
  let smartListening = false;
  let smartVoiceSession: VoiceSession | null = null;

  // "Can I buy this?" Simulator dialog state
  let buyDialog: HTMLDialogElement;
  let buyAmount: number | undefined = 500;
  let buyInstallments = 1;
  let buyMethod: 'credit' | 'debit' = 'credit';
  let buyCategory = '';

  // Salary Day Ritual dialog state
  let ritualDialog: HTMLDialogElement;
  let ritualSalary: number | undefined = 0;
  let ritualSourceAcc = '';
  let ritualReserveAcc = '';
  let ritualRecordIncome = false;
  let ritualDoReserve = true;
  let ritualDoAmortize = true;
  let ritualBusy = false;
  let ritualError = '';

  // Mobile "Mais" bottom sheet + Pull-to-Refresh state
  let moreDialog: HTMLDialogElement;
  let pullDistance = 0;
  let pullRefreshing = false;

  $: if (feedback) {
    haptic('success');
    toast.success(feedback);
    feedback = '';
  }

  // Dialog & form state
  let cardsPanel: Cards;
  let creditAccount = '', selectedCard = '';
  let day = today, account = '', destination = '', description = '', name = '';
  let accountType: AccountType = 'checking';
  let accountCurrency: Currency = 'BRL';
  let opening: number | undefined = 0, amount: number | undefined;
  let kind: LedgerEntry['kind'] = 'entrada';
  let paymentMethod: 'debit' | 'credit' = 'debit', expenseCard = '', purchaseRequest = '';
  let expenseInstallments = 1;
  let category = '', scope: EntryScope = 'pessoal', tagsInput = '', notes = '';
  let merchant = '', entryCurrency: Currency = 'BRL';
  let useSplits = false;
  let splitRows: { category: string; amount: number | undefined; description: string }[] = [];
  let reimbursableAmount: number | undefined, reimbursed = false, reimbursedBy = '';
  let taxDeductible = false, taxCategory: TaxCategory = 'saude', providerDoc = '';
  let editing: LedgerEntry | undefined;
  let selected: BankAccount | undefined;
  let deletingEntry: LedgerEntry | undefined;
  type Form = 'account' | 'entry' | 'transfer' | 'edit' | 'clear' | 'delete' | 'delete_entry';
  let form: Form = 'entry', dialog: HTMLDialogElement, formError = '';

  async function navigate(next: (typeof sections)[number], target?: string) {
    section = next;
    await tick();
    document.getElementById(target || 'finance-content')?.focus();
  }

  async function quickEntry(type: LedgerEntry['kind']) {
    await openForm(active.length || cards.length ? 'entry' : 'account');
    kind = type;
  }

  function shiftMonth(offset: number) {
    month = shiftIsoMonth(period, offset);
  }

  function dateDaysAgo(days: number): string {
    const [y, m, d] = today.split('-').map(Number);
    const dt = new Date(y, m - 1, d - days);
    return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
  }

  $: period = month || today.slice(0, 7);
  $: prevPeriod = shiftIsoMonth(period, -1);
  $: active = accounts.filter((a) => !a.archived);
  $: eligible = accounts.filter((a) => !a.archived || editing?.account === a.id || editing?.destination === a.id);
  $: affected = selected ? entries.filter((e) => e.account === selected?.id || e.destination === selected?.id) : [];
  $: closingAlerts = closedUnpaidInvoices(invoices, today);

  $: purchasesActivity = purchasesToActivity(purchases, expenseBasis);
  $: activity = [...entries, ...purchasesActivity];
  $: monthly = activity.filter((e) => e.day.startsWith(period)).sort((a, b) => b.day.localeCompare(a.day));
  $: prevMonthly = activity.filter((e) => e.day.startsWith(prevPeriod));

  $: totals = summary(monthly);
  $: expenses = totals.fixo + totals.variável;
  $: netResult = totals.entrada - expenses;
  $: savingsRate = totals.entrada > 0 ? Math.round((netResult / totals.entrada) * 100) : null;

  $: fxRates = fx?.rates ?? DEFAULT_FX_RATES;
  $: balances = accountBalances(accounts, entries);
  $: position = computePosition({ accounts, balances, plans, invoices, period, investments, debts, entries, purchases, fxRates });
  $: runwayInfo = computeRunway(position.liquidBalance + position.reserveBalance, activity, today);
  $: splitAllocatedCents = splitRows.reduce((s, r) => s + Math.round((r.amount || 0) * 100), 0);
  $: splitRemainingCents = Math.round((amount || 0) * 100) - splitAllocatedCents;
  $: chart = history(entries, purchases, period, expenseBasis);
  $: peak = Math.max(1, ...chart.flatMap((m) => [m.income, m.expenses]));
  $: categories = categoryBreakdown(monthly, prevMonthly);
  $: names = new Map([...accounts, ...cards].map((a) => [a.id, a.name]));

  $: categoryOptions = [
    ...new Set([
      'Alimentação', 'Moradia', 'Transporte', 'Saúde', 'Lazer', 'Assinaturas',
      'Educação', 'Compras', 'Salário', 'Serviços', 'Investimentos',
      ...budgets.map((b) => b.category),
      ...activity.map((e) => e.category || 'Sem categoria'),
    ]),
  ].sort();

  $: allTags = [...new Set(activity.flatMap((e) => e.tags || []))].sort();

  $: budgetAlerts = budgets
    .filter((b) => b.month === period)
    .map((b) => {
      const spent = monthly
        .filter((e) => !e.invoice && (e.kind === 'fixo' || e.kind === 'variável') && (e.category || 'Sem categoria').toLowerCase() === b.category.toLowerCase())
        .reduce((s, e) => s + e.amount, 0);
      const pct = b.amount > 0 ? Math.round((spent / b.amount) * 100) : 0;
      return { ...b, spent, pct };
    })
    .filter((b) => b.pct >= 80)
    .sort((a, b) => b.pct - a.pct);

  $: upcoming = [
    ...plans.flatMap((p) =>
      p.rows
        .filter((r) => !r.settled)
        .map((r) => ({ day: r.day, name: r.description, amount: r.amount, estimated: r.estimated, target: 'Planejamento' as const, flow: r.kind === 'entrada' ? 'income' : 'expense' })),
    ),
    ...invoices
      .filter((i) => !i.paid)
      .map((i) => ({ day: i.due, name: 'Fatura · ' + (cards.find((c) => c.id === i.card)?.name || 'Cartão'), amount: i.amount, estimated: false, target: 'Cartões' as const, flow: 'expense' })),
  ]
    .sort((a, b) => a.day.localeCompare(b.day))
    .slice(0, 5);

  $: linkedQuoteIds = new Set([
    ...entries.map((e) => e.quote_id).filter(Boolean),
    ...plans.flatMap((p) => p.rows.map((r) => r.quote_id).filter(Boolean)),
  ]);
  $: pendingQuotes = quotes.filter((q) => (q.status === 'aprovado' || q.status === 'concluido') && !linkedQuoteIds.has(q.id));

  // Statement flexible period + filters
  $: statementBase = activity
    .filter((e) => {
      if (rangePreset === 'month') return e.day.startsWith(period);
      if (rangePreset === '30d') return e.day >= dateDaysAgo(30) && e.day <= today;
      if (rangePreset === '90d') return e.day >= dateDaysAgo(90) && e.day <= today;
      if (rangePreset === 'year') return e.day.startsWith(today.slice(0, 4));
      if (rangePreset === 'custom') {
        if (customStart && e.day < customStart) return false;
        if (customEnd && e.day > customEnd) return false;
        return true;
      }
      return true;
    })
    .sort((a, b) => b.day.localeCompare(a.day));

  $: statement = statementBase.filter((e) => {
    if (filterAccount && e.account !== filterAccount && e.destination !== filterAccount && !(e.card && cards.find((c) => c.id === e.card)?.account === filterAccount)) return false;
    if (filterCategory && (e.category || 'Sem categoria').toLowerCase() !== filterCategory.toLowerCase()) return false;
    if (filterKind && e.kind !== filterKind) return false;
    if (filterMethod === 'debit' && (e.card || e.invoice)) return false;
    if (filterMethod === 'credit' && !e.card) return false;
    if (filterMethod === 'invoice' && !e.invoice) return false;
    if (filterScope && (e.scope || 'pessoal') !== filterScope) return false;
    if (filterTag && !(e.tags || []).some((t) => t.toLowerCase() === filterTag.toLowerCase())) return false;
    if (search.trim()) {
      const q = search.trim().toLocaleLowerCase('pt-BR');
      const hay = [e.description, e.category || '', e.notes || '', ...(e.tags || [])].join(' ').toLocaleLowerCase('pt-BR');
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  $: statementTotals = (() => {
    let income = 0, out = 0;
    for (const e of statement) {
      if (e.invoice || e.kind === 'transferência') continue;
      if (e.kind === 'entrada') income += e.amount;
      else out += e.amount;
    }
    return { income, expenses: out, net: income - out };
  })();

  $: groupedStatement = (() => {
    const groups: { day: string; net: number; items: LedgerEntry[] }[] = [];
    const map = new Map<string, { day: string; net: number; items: LedgerEntry[] }>();
    for (const e of statement) {
      let g = map.get(e.day);
      if (!g) {
        g = { day: e.day, net: 0, items: [] };
        map.set(e.day, g);
        groups.push(g);
      }
      g.items.push(e);
      if (!e.invoice && e.kind !== 'transferência') {
        g.net += e.kind === 'entrada' ? e.amount : -e.amount;
      }
    }
    return groups;
  })();

  // SVG Donut chart segments
  $: donutSegments = (() => {
    const R = 52;
    const C = 2 * Math.PI * R;
    let offset = 0;
    return categories.slice(0, 8).map((item) => {
      const length = (item.share / 100) * C;
      const seg = { ...item, dasharray: `${length} ${C - length}`, dashoffset: -offset };
      offset += length;
      return seg;
    });
  })();

  $: if (destination === account || !destination) destination = eligible.find((a) => a.id !== account)?.id ?? '';

  function entryUniqueKey(e: LedgerEntry) {
    return `${e.card ? 'p' : 'e'}:${e.id}`;
  }

  function toggleSelect(e: LedgerEntry) {
    const k = entryUniqueKey(e);
    const next = new Set(selectedKeys);
    if (next.has(k)) next.delete(k);
    else next.add(k);
    selectedKeys = next;
  }

  function toggleSelectAll() {
    const selectable = statement.filter((e) => !e.invoice);
    const allSelected = selectable.length > 0 && selectable.every((e) => selectedKeys.has(entryUniqueKey(e)));
    if (allSelected) {
      selectedKeys = new Set();
    } else {
      selectedKeys = new Set(selectable.map(entryUniqueKey));
    }
  }

  async function runBulk(action: 'update' | 'delete') {
    if (busy || !selectedKeys.size) return;
    if (action === 'delete' && !window.confirm(`Excluir ${selectedKeys.size} lançamento(s) selecionado(s)? Compras em faturas já pagas serão preservadas.`)) return;
    busy = true;
    error = '';
    try {
      const ids: string[] = [];
      const sources: Record<string, 'entries' | 'purchases'> = {};
      for (const key of selectedKeys) {
        const [prefix, id] = key.split(':');
        ids.push(id);
        sources[id] = prefix === 'p' ? 'purchases' : 'entries';
      }
      const res = await financeAction<{ count: number; skipped: number }>('entries/bulk', {
        ids,
        sources,
        action,
        ...(action === 'update'
          ? {
              ...(bulkCategory.trim() ? { category: bulkCategory.trim() } : {}),
              ...(bulkKind ? { kind: bulkKind } : {}),
              ...(bulkScope ? { scope: bulkScope } : {}),
              ...(bulkTag.trim() ? { add_tags: parseTagsInput(bulkTag) } : {}),
            }
          : {}),
      });
      selectedKeys = new Set();
      bulkCategory = '';
      bulkScope = '';
      bulkKind = '';
      bulkTag = '';
      await load();
      feedback = action === 'delete'
        ? `${res.count} lançamento(s) excluído(s)${res.skipped ? ` (${res.skipped} protegido(s))` : ''}.`
        : `${res.count} lançamento(s) atualizado(s) em lote.`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha na ação em lote.';
    } finally {
      busy = false;
    }
  }

  async function load() {
    busy = true;
    error = '';
    try {
      const data = await getLedger();
      accounts = data.accounts || [];
      entries = data.entries || [];
      storage = data.storage;
      plans = data.plans || [];
      budgets = data.budgets || [];
      cards = data.cards || [];
      purchases = data.purchases || [];
      invoices = data.invoices || [];
      goals = data.goals || [];
      rules = data.rules || [];
      investments = data.investments || [];
      debts = data.debts || [];
      sinkingFunds = data.sinking_funds || [];
      ready = true;
      lastLoadedAt = Date.now();
      void loadAiAlertsQuietly();
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Falha ao carregar o financeiro.';
    } finally {
      busy = false;
    }
  }

  async function loadAiAlertsQuietly() {
    try {
      const res = await getAiAlerts();
      proactiveAlerts = res.alerts || [];
      aiBriefing = res.briefing || null;
    } catch {
      // ignore quietly so Overview always loads cleanly
    }
  }

  async function loadQuotesQuietly() {
    try {
      quotes = await getQuotes();
    } catch {
      quotes = [];
    }
  }

  async function loadFxQuietly() {
    try {
      fx = await getFxRates();
    } catch {
      fx = null;
    }
  }

  onMount(() => {
    smartVoiceSupported = isVoiceSupported();
    const params = new URLSearchParams(window.location.search);
    const shortcutTab = params.get('tab');
    const shortcutAction = params.get('action');
    const hasSharedPayload = params.get('shared') === '1';
    if (shortcutTab === 'assistente') {
      section = '✨ Assistente IA';
    } else if (shortcutTab === 'emprestimos') {
      wealthTab = 'Dívidas';
      section = 'Patrimônio';
    }

    void load().then(() => {
      if (shortcutAction === 'new-entry') {
        openForm(active.length || cards.length ? 'entry' : 'account');
      }
      if (hasSharedPayload) {
        void consumeSharedReceipt();
      }
    });
    void loadQuotesQuietly();
    void loadFxQuietly();
    // Smart refresh: only reload on tab return if stale (> 5 minutes) instead of polling every 60s.
    const onVisibility = () => {
      today = financeToday();
      const stale = Date.now() - lastLoadedAt > 5 * 60_000;
      if (document.visibilityState === 'visible' && stale && !busy && !document.querySelector('dialog[open]')) {
        void load();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    // Elastic Pull-to-Refresh on mobile touch screens when at top of page
    let ptrStartY = 0;
    let ptrActive = false;
    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length !== 1 || window.scrollY > 2 || pullRefreshing || document.querySelector('dialog[open]')) return;
      ptrStartY = e.touches[0].clientY;
      ptrActive = true;
    };
    const onTouchMove = (e: TouchEvent) => {
      if (!ptrActive) return;
      const dy = e.touches[0].clientY - ptrStartY;
      if (dy <= 0 || window.scrollY > 2) {
        pullDistance = 0;
        return;
      }
      // Apple rubber-band curve for pull-down resistance
      pullDistance = Math.min(104, (dy * 160 * 0.55) / (160 + 0.55 * dy));
    };
    const onTouchEnd = () => {
      if (!ptrActive) return;
      ptrActive = false;
      if (pullDistance >= 64 && !pullRefreshing) {
        pullRefreshing = true;
        haptic('light');
        void load().finally(() => {
          pullRefreshing = false;
          pullDistance = 0;
        });
      } else {
        pullDistance = 0;
      }
    };
    window.addEventListener('touchstart', onTouchStart, { passive: true });
    window.addEventListener('touchmove', onTouchMove, { passive: true });
    window.addEventListener('touchend', onTouchEnd, { passive: true });
    window.addEventListener('touchcancel', onTouchEnd, { passive: true });

    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('touchstart', onTouchStart);
      window.removeEventListener('touchmove', onTouchMove);
      window.removeEventListener('touchend', onTouchEnd);
      window.removeEventListener('touchcancel', onTouchEnd);
    };
  });

  onDestroy(() => {
    smartVoiceSession?.stop();
  });

  function toggleSmartVoice() {
    if (smartListening) {
      smartVoiceSession?.stop();
      smartListening = false;
      return;
    }
    smartError = '';
    smartListening = true;
    smartVoiceSession = startVoiceRecognition({
      onTranscript(text, isFinal) {
        smartText = text;
        if (isFinal && text.trim().length >= 2) {
          void interpretSmart();
        }
      },
      onError(msg) {
        smartError = msg;
      },
      onEnd() {
        smartListening = false;
        smartVoiceSession = null;
      },
    });
  }

  // Daily / weekly safe-to-spend budget recalculated live
  $: spentVariableToday = [
    ...entries.filter((e) => !e.invoice && e.kind === 'variável' && e.day === today),
    ...purchases.filter((p) => p.kind === 'variável' && p.day === today),
  ].reduce((s, t) => s + Math.max(0, t.amount - (t.reimbursable || 0)), 0);

  $: dailyBudget = computeDailyBudget({
    projectedFreeMonth: position.projectedFreeBalance,
    spentVariableToday,
    todayIso: today,
  });

  // Live "Can I buy this?" calculation
  $: activeDebtsOnly = debts.filter((d) => d.balance > 0);
  $: priorityLoanForSim = [...activeDebtsOnly].sort(
    (a, b) => b.interest_rate_monthly - a.interest_rate_monthly || a.balance - b.balance,
  )[0] || null;
  $: buyBudgetMatch = buyCategory
    ? (() => {
        const b = budgets.find((item) => item.month === period && item.category.toLowerCase() === buyCategory.toLowerCase());
        if (!b) return null;
        const spent = categories.find((c) => c.category.toLowerCase() === b.category.toLowerCase())?.amount ?? 0;
        return { category: b.category, limit: b.amount, spent };
      })()
    : null;
  $: monthlySurplusEstimate = Math.max(0, totals.entrada - expenses);
  $: buyImpact = simulatePurchaseImpact({
    amountCents: Math.round((buyAmount || 0) * 100),
    installments: buyInstallments,
    paymentMethod: buyMethod,
    category: buyCategory || undefined,
    projectedFreeMonth: position.projectedFreeBalance,
    monthlySurplusForDebt: Math.max(monthlySurplusEstimate, Math.round(position.projectedFreeBalance * 0.4)),
    categoryBudget: buyBudgetMatch,
    activeDebts: activeDebtsOnly,
  });

  function openBuySimulator() {
    buyAmount = 500;
    buyInstallments = 1;
    buyMethod = cards.length ? 'credit' : 'debit';
    buyCategory = '';
    buyDialog?.showModal();
  }

  // Salary Day Ritual calculations & 1-click executor
  $: checkingAccounts = active.filter((a) => !['savings', 'investment'].includes(a.type || 'checking'));
  $: reserveAccounts = active.filter((a) => ['savings', 'investment'].includes(a.type || 'checking'));
  $: ritualSalaryCents = Math.round((ritualSalary || 0) * 100);
  $: ritualFixedBills = (() => {
    const planned = plans
      .flatMap((p) => p.rows)
      .filter((r) => r.kind === 'fixo' && r.day.startsWith(period) && !(r.tags || []).includes('emprestimo'))
      .reduce((s, r) => s + r.amount, 0);
    return Math.max(planned, totals.fixo);
  })();
  $: ritualDebtMin = activeDebtsOnly.reduce((s, d) => s + d.min_payment, 0);
  $: ritualSinking = sinkingFunds.reduce((s, sf) => {
    const rem = Math.max(0, sf.target_amount - sf.saved_amount);
    const [dy, dm] = sf.due_date.split('-').map(Number);
    const [ty, tm] = today.split('-').map(Number);
    const mLeft = Math.max(1, (dy - ty) * 12 + (dm - tm));
    return s + Math.ceil(rem / mLeft);
  }, 0);
  $: ritualLifestyle = Math.round(ritualSalaryCents * 0.22);
  $: ritualFreeAfter = Math.max(0, ritualSalaryCents - ritualFixedBills - ritualDebtMin - ritualSinking - ritualLifestyle);
  $: ritualExtraDebt = activeDebtsOnly.length ? Math.round(ritualFreeAfter * 0.70) : 0;
  $: ritualReserve = activeDebtsOnly.length ? ritualFreeAfter - ritualExtraDebt : Math.round(ritualFreeAfter * 0.60);
  $: ritualFreeFinal = Math.max(0, ritualSalaryCents - ritualFixedBills - ritualDebtMin - ritualSinking - ritualExtraDebt - ritualReserve);

  function openSalaryRitual() {
    const plannedInc = plans
      .flatMap((p) => p.rows)
      .filter((r) => r.kind === 'entrada' && r.day.startsWith(period))
      .reduce((s, r) => s + r.amount, 0);
    const baseSal = Math.max(plannedInc, totals.entrada);
    ritualSalary = baseSal > 0 ? baseSal / 100 : 5000;
    ritualSourceAcc = checkingAccounts[0]?.id || active[0]?.id || '';
    ritualReserveAcc = reserveAccounts[0]?.id || '';
    ritualRecordIncome = totals.entrada === 0;
    ritualDoReserve = Boolean(ritualReserveAcc);
    ritualDoAmortize = Boolean(priorityLoanForSim);
    ritualError = '';
    ritualDialog?.showModal();
  }

  async function runSalaryRitual() {
    if (ritualBusy || ritualSalaryCents <= 0) return;
    if (!ritualSourceAcc) {
      ritualError = 'Selecione a conta corrente onde o salário cai.';
      return;
    }
    ritualBusy = true;
    ritualError = '';
    const doneSteps: string[] = [];
    try {
      if (ritualRecordIncome) {
        await addEntry({
          account: ritualSourceAcc,
          description: 'Salário mensal (Ritual do Dia do Salário)',
          category: 'Salário',
          kind: 'entrada',
          amount: ritualSalaryCents,
          day: today,
        });
        doneSteps.push(`Entrada de ${money(ritualSalaryCents)}`);
      }
      if (ritualDoReserve && ritualReserve > 0 && ritualReserveAcc && ritualReserveAcc !== ritualSourceAcc) {
        await addEntry({
          account: ritualSourceAcc,
          destination: ritualReserveAcc,
          description: 'Reserva automática · Ritual do Salário',
          category: 'Transferência',
          kind: 'transferência',
          amount: ritualReserve,
          day: today,
        });
        doneSteps.push(`Reserva de ${money(ritualReserve)}`);
      }
      if (ritualDoAmortize && ritualExtraDebt > 0 && priorityLoanForSim) {
        await financeAction(`debts/${priorityLoanForSim.id}/pay`, {
          amount: ritualExtraDebt,
          day: today,
          payment_kind: 'extra',
          account: ritualSourceAcc,
          record_entry: true,
        });
        doneSteps.push(`Amortização extra de ${money(ritualExtraDebt)} em ${priorityLoanForSim.name}`);
      }
      ritualDialog.close();
      await load();
      feedback = doneSteps.length
        ? `💰 Ritual do Salário executado: ${doneSteps.join(' · ')}.`
        : 'Envelopes conferidos! Nenhuma movimentação marcada para execução automática.';
    } catch (e) {
      ritualError = e instanceof Error ? e.message : 'Falha ao executar o Ritual do Salário.';
    } finally {
      ritualBusy = false;
    }
  }

  async function interpretSmart() {
    if (!smartText.trim() || smartBusy) return;
    smartBusy = true;
    smartError = '';
    smartPreview = null;
    try {
      smartPreview = await parseSmartEntry(smartText.trim());
    } catch (e) {
      smartError = e instanceof Error ? e.message : 'Não foi possível interpretar o lançamento.';
    } finally {
      smartBusy = false;
    }
  }

  async function confirmSmartPreview() {
    if (!smartPreview || !smartPreview.amount || busy) return;
    busy = true;
    smartError = '';
    try {
      if (smartPreview.method === 'credit' && smartPreview.kind !== 'entrada') {
        const cardId = smartPreview.card || cards[0]?.id;
        if (!cardId) throw new Error('Cadastre um cartão de crédito primeiro.');
        await financeAction('cards/' + cardId + '/purchases', {
          request_id: crypto.randomUUID(),
          description: smartPreview.description,
          category: smartPreview.category || 'Sem categoria',
          day: smartPreview.day,
          kind: smartPreview.kind,
          amount: smartPreview.amount,
          installments: smartPreview.installments || 1,
          scope: smartPreview.scope || 'pessoal',
          tags: smartPreview.tags || [],
        });
      } else {
        const accId = smartPreview.account || active[0]?.id;
        if (!accId) throw new Error('Cadastre uma conta ativa primeiro.');
        await addEntry({
          account: accId,
          description: smartPreview.description,
          category: smartPreview.category || 'Sem categoria',
          day: smartPreview.day,
          kind: smartPreview.kind,
          amount: smartPreview.amount,
          scope: smartPreview.scope || 'pessoal',
          tags: smartPreview.tags || [],
        });
      }
      month = smartPreview.day.slice(0, 7);
      smartPreview = null;
      smartText = '';
      await load();
      feedback = 'Lançamento inteligente salvo!';
    } catch (e) {
      smartError = e instanceof Error ? e.message : 'Falha ao salvar lançamento.';
    } finally {
      busy = false;
    }
  }

  async function editSmartInModal() {
    if (!smartPreview) return;
    const p = smartPreview;
    await openForm('entry');
    kind = p.kind;
    paymentMethod = p.kind === 'entrada' ? 'debit' : p.method;
    account = p.account || active[0]?.id || '';
    expenseCard = p.card || cards[0]?.id || '';
    expenseInstallments = p.installments || 1;
    category = p.category || '';
    amount = p.amount ? p.amount / 100 : undefined;
    day = p.day || today;
    description = p.description || '';
    scope = p.scope || 'pessoal';
    tagsInput = (p.tags || []).join(', ');
    smartPreview = null;
  }

  async function downloadBackup() {
    try {
      const data = await exportFinanceBackup();
      exportJsonBackup(data);
      feedback = 'Backup JSON baixado com sucesso.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao gerar backup.';
    }
  }

  async function payFromAlert(invoice: CardInvoice) {
    creditAccount = '';
    selectedCard = invoice.card;
    await navigate('Cartões', 'credit');
    if (active.length) await cardsPanel.registerPayment(invoice);
  }

  async function processReceiptBlob(blob: Blob, mimeType: string, filename: string, sharedFromAndroid = false) {
    if (ocrBusy) return;
    ocrBusy = true;
    smartError = '';
    try {
      if (blob.size > 4_000_000) throw new Error('Envie imagem ou PDF de até 4 MB.');
      const buffer = await blob.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = '';
      for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
      const data_base64 = btoa(binary);
      const extracted = await parseReceiptOcr({ mime_type: mimeType || 'image/jpeg', data_base64, filename });
      await openForm('entry');
      kind = extracted.kind;
      paymentMethod = extracted.kind === 'entrada' ? 'debit' : extracted.method;
      account = extracted.account || active[0]?.id || '';
      expenseCard = extracted.card || cards[0]?.id || '';
      expenseInstallments = extracted.installments || 1;
      category = extracted.category || '';
      amount = extracted.amount ? extracted.amount / 100 : undefined;
      day = extracted.day || today;
      description = extracted.description || '';
      merchant = extracted.merchant || '';
      notes = extracted.notes || '';
      taxDeductible = Boolean(extracted.tax_deductible);
      if (extracted.tax_category) taxCategory = extracted.tax_category;
      providerDoc = extracted.provider_doc || '';
      feedback = sharedFromAndroid
        ? '📷 Comprovante recebido do Android! Confira os campos e salve.'
        : 'Comprovante lido! Confira os campos e salve.';
    } catch (e) {
      const msg = e instanceof Error ? e.message : 'Falha ao ler comprovante.';
      smartError = msg;
      toast.error(msg);
    } finally {
      ocrBusy = false;
      if (ocrInput) ocrInput.value = '';
    }
  }

  async function handleReceiptOcr() {
    const file = ocrInput?.files?.[0];
    if (!file) return;
    await processReceiptBlob(file, file.type || 'image/jpeg', file.name || 'comprovante');
  }

  async function consumeSharedReceipt() {
    if (!browser || !('caches' in window)) return;
    try {
      window.history.replaceState({}, '', '/financeiro');
      const cache = await caches.open('dinheiro-share-v1');
      const metaRes = await cache.match('/_shared/meta.json');
      if (!metaRes) return;
      const meta = await metaRes.json();
      const fileRes = meta.hasFile ? await cache.match('/_shared/receipt') : null;
      await cache.delete('/_shared/meta.json');
      await cache.delete('/_shared/receipt');

      if (fileRes) {
        const blob = await fileRes.blob();
        await processReceiptBlob(blob, meta.mimeType || blob.type || 'image/jpeg', meta.filename || 'comprovante-pix', true);
      } else {
        const sharedText = [meta.title, meta.text].filter(Boolean).join(' ').trim();
        if (sharedText) {
          smartText = sharedText;
          toast.info('Texto compartilhado recebido — interpretando…');
          await interpretSmart();
        }
      }
    } catch {
      // ignore if share cache unavailable
    }
  }

  function addSplitRow() {
    const rem = Math.max(0, splitRemainingCents) / 100;
    splitRows = [...splitRows, { category: category || 'Alimentação', amount: rem > 0 ? rem : undefined, description: '' }];
  }

  function removeSplitRow(idx: number) {
    splitRows = splitRows.filter((_, i) => i !== idx);
  }

  async function openForm(next: Form, target?: BankAccount, entry?: LedgerEntry) {
    form = next;
    formError = '';
    feedback = '';
    name = '';
    accountType = 'checking';
    accountCurrency = 'BRL';
    description = '';
    merchant = '';
    entryCurrency = 'BRL';
    opening = 0;
    amount = undefined;
    kind = 'entrada';
    day = today;
    expenseInstallments = 1;
    paymentMethod = 'debit';
    expenseCard = cards.find((c) => c.account === filterAccount)?.id || cards[0]?.id || '';
    purchaseRequest = crypto.randomUUID();
    editing = entry;
    deletingEntry = next === 'delete_entry' ? entry : undefined;
    category = '';
    scope = 'pessoal';
    tagsInput = '';
    notes = '';
    useSplits = false;
    splitRows = [];
    reimbursableAmount = undefined;
    reimbursed = false;
    reimbursedBy = '';
    taxDeductible = false;
    taxCategory = 'saude';
    providerDoc = '';
    selected = target;
    account = active.find((a) => a.id === filterAccount)?.id || active[0]?.id || '';

    if (entry && next !== 'delete_entry') {
      const originalPurchase = entry.card ? purchases.find((p) => p.id === entry.id) : undefined;
      const src = originalPurchase || entry;
      paymentMethod = entry.card ? 'credit' : 'debit';
      expenseCard = entry.card || expenseCard;
      expenseInstallments = originalPurchase?.installments || 1;
      account = entry.card
        ? active.find((a) => a.id === cards.find((c) => c.id === entry.card)?.account)?.id || active[0]?.id || ''
        : entry.account;
      day = originalPurchase?.day || entry.day;
      kind = entry.kind;
      description = entry.description;
      merchant = src.merchant || '';
      entryCurrency = src.currency || 'BRL';
      destination = entry.destination || '';
      amount = (originalPurchase?.amount ?? entry.originalAmount ?? entry.amount) / 100;
      category = entry.category || '';
      scope = entry.scope || 'pessoal';
      tagsInput = (entry.tags || []).join(', ');
      notes = entry.notes || '';
      if (src.splits && src.splits.length > 0) {
        useSplits = true;
        splitRows = src.splits.map((s) => ({ category: s.category, amount: s.amount / 100, description: s.description || '' }));
      }
      reimbursableAmount = src.reimbursable ? src.reimbursable / 100 : undefined;
      reimbursed = Boolean(src.reimbursed);
      reimbursedBy = src.reimbursed_by || '';
      taxDeductible = Boolean(src.tax_deductible);
      taxCategory = src.tax_category || 'saude';
      providerDoc = src.provider_doc || '';
    }
    if (target) {
      name = target.name;
      opening = target.opening / 100;
      accountType = target.type || 'checking';
      accountCurrency = target.currency || 'BRL';
    }
    await tick();
    dialog.showModal();
  }

  function buildAdvancedPayload(totalCents: number) {
    const cleanSplits = useSplits
      ? splitRows
          .filter((r) => r.category.trim() && r.amount && r.amount > 0)
          .map((r) => ({ category: r.category.trim(), amount: Math.round((r.amount || 0) * 100), ...(r.description.trim() ? { description: r.description.trim() } : {}) }))
      : [];
    if (useSplits && cleanSplits.length > 0) {
      const sum = cleanSplits.reduce((s, r) => s + r.amount, 0);
      if (sum !== totalCents) {
        throw new Error(`A soma da divisão (${money(sum)}) precisa ser igual ao valor total (${money(totalCents)}).`);
      }
    }
    const reimbCents = reimbursableAmount && reimbursableAmount > 0 ? Math.round(reimbursableAmount * 100) : null;
    const isForeign = entryCurrency !== 'BRL';
    const fxRate = isForeign ? fxRates[entryCurrency] : null;
    return {
      merchant: merchant.trim() || null,
      splits: cleanSplits,
      reimbursable: reimbCents,
      reimbursed: reimbCents ? reimbursed : false,
      reimbursed_by: reimbCents && reimbursedBy.trim() ? reimbursedBy.trim() : null,
      tax_deductible: taxDeductible,
      tax_category: taxDeductible ? taxCategory : null,
      provider_doc: taxDeductible && providerDoc.trim() ? providerDoc.trim() : null,
      currency: entryCurrency,
      original_currency_amount: isForeign ? totalCents : null,
      fx_rate: fxRate,
    };
  }

  async function save() {
    if (busy) return;
    busy = true;
    formError = '';
    try {
      if (form === 'delete_entry' && deletingEntry) {
        if (deletingEntry.card) {
          await deleteCardPurchase(deletingEntry.id);
          feedback = 'Compra removida e limite restaurado.';
        } else {
          await deleteEntry(deletingEntry.id);
          feedback = 'Lançamento excluído.';
        }
        await load();
      } else if (form === 'edit' && selected) {
        const updated = { ...selected, name: name.trim(), opening: Math.round((opening ?? 0) * 100), type: accountType, currency: accountCurrency };
        await editAccount(selected.id, { name: updated.name, opening: updated.opening, archived: updated.archived, type: updated.type, currency: updated.currency });
        accounts = accounts.map((a) => (a.id === updated.id ? updated : a));
        feedback = 'Conta atualizada.';
      } else if ((form === 'clear' || form === 'delete') && selected) {
        const id = selected.id;
        await removeAccountData(id, form === 'clear');
        entries = entries.filter((e) => e.account !== id && e.destination !== id);
        if (form === 'delete') {
          accounts = accounts.filter((a) => a.id !== id);
          cards = cards.map((c) => (c.account === id ? { ...c, account: null } : c));
          if (creditAccount === id) creditAccount = '';
          if (filterAccount === id) filterAccount = '';
        }
        feedback = form === 'clear' ? 'Movimentações removidas.' : 'Conta excluída.';
      } else if (form === 'account') {
        const created = await addAccount({ name: name.trim(), opening: Math.round((opening ?? 0) * 100), type: accountType, currency: accountCurrency });
        accounts = [...accounts, created];
        feedback = 'Conta cadastrada.';
      } else if (form === 'entry' && editing && (kind === 'fixo' || kind === 'variável')) {
        const totalCents = Math.round((amount ?? 0) * 100);
        const adv = buildAdvancedPayload(totalCents);
        const finalCents = entryCurrency !== 'BRL' ? Math.round(totalCents * fxRates[entryCurrency]) : totalCents;
        await financeAction(
          'cards/expenses/' + editing.id,
          {
            source: editing.card ? 'purchases' : 'entries',
            method: paymentMethod,
            account: paymentMethod === 'debit' ? account : null,
            card: paymentMethod === 'credit' ? expenseCard : null,
            description: description.trim(),
            category: category.trim() || 'Sem categoria',
            day,
            kind,
            amount: finalCents,
            installments: expenseInstallments,
            scope,
            tags: parseTagsInput(tagsInput),
            notes: notes.trim() || null,
            ...adv,
            ...(entryCurrency !== 'BRL' ? { splits: [] } : {}),
          },
          'PUT',
        );
        await load();
        month = day.slice(0, 7);
        feedback = 'Lançamento atualizado.';
      } else if (form === 'entry' && !editing && kind !== 'entrada' && paymentMethod === 'credit') {
        const totalCents = Math.round((amount ?? 0) * 100);
        const adv = buildAdvancedPayload(totalCents);
        const finalCents = entryCurrency !== 'BRL' ? Math.round(totalCents * fxRates[entryCurrency]) : totalCents;
        await financeAction('cards/' + expenseCard + '/purchases', {
          request_id: purchaseRequest,
          description: description.trim(),
          category: category.trim() || 'Sem categoria',
          day,
          kind,
          amount: finalCents,
          installments: expenseInstallments,
          scope,
          tags: parseTagsInput(tagsInput),
          notes: notes.trim() || null,
          ...adv,
          ...(entryCurrency !== 'BRL' ? { splits: [] } : {}),
        });
        await load();
        month = day.slice(0, 7);
        feedback = expenseInstallments > 1 ? `Compra em ${expenseInstallments}x registrada nas faturas.` : 'Gasto registrado na fatura do cartão.';
      } else {
        const transfer = form === 'transfer';
        const totalCents = Math.round((amount ?? 0) * 100);
        const adv = transfer ? {} : buildAdvancedPayload(totalCents);
        const payload = {
          category: category.trim() || 'Sem categoria',
          account,
          day,
          description: description.trim() || 'Transferência entre contas',
          kind: transfer ? ('transferência' as const) : kind,
          amount: totalCents,
          scope,
          tags: parseTagsInput(tagsInput),
          notes: notes.trim() || null,
          ...adv,
          ...(transfer ? { destination } : {}),
        };
        const created = editing ? await financeAction<LedgerEntry>('entries/' + editing.id, payload, 'PUT') : await addEntry(payload);
        entries = editing ? entries.map((e) => (e.id === created.id ? created : e)) : [...entries, created];
        month = created.day.slice(0, 7);
        feedback = editing ? 'Lançamento atualizado.' : transfer ? 'Transferência registrada nas duas contas.' : 'Lançamento registrado.';
      }
      dialog.close();
      if (form === 'entry' || form === 'transfer') {
        void navigate('Movimentações', 'statement');
      }
    } catch (reason) {
      formError = reason instanceof Error ? reason.message : 'Falha ao salvar.';
    } finally {
      busy = false;
    }
  }

  async function archive(a: BankAccount) {
    busy = true;
    error = '';
    try {
      await editAccount(a.id, { ...a, type: a.type || 'checking', archived: !a.archived });
      accounts = accounts.map((item) => (item.id === a.id ? { ...a, archived: !a.archived } : item));
      feedback = a.archived ? 'Conta reativada.' : 'Conta arquivada.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao atualizar.';
    } finally {
      busy = false;
    }
  }

  function clearStatementFilters() {
    search = '';
    filterAccount = '';
    filterCategory = '';
    filterKind = '';
    filterMethod = '';
    filterScope = '';
    filterTag = '';
    rangePreset = 'month';
    customStart = '';
    customEnd = '';
    selectedKeys = new Set();
  }

  function statementPeriodTitle() {
    if (rangePreset === 'month') return `Mês ${period.split('-').reverse().join('/')}`;
    if (rangePreset === '30d') return 'Últimos 30 dias';
    if (rangePreset === '90d') return 'Últimos 90 dias';
    if (rangePreset === 'year') return `Ano ${today.slice(0, 4)}`;
    if (rangePreset === 'custom') return `Período ${customStart || 'início'} a ${customEnd || 'hoje'}`;
    return 'Histórico completo';
  }
</script>

<datalist id="finance-categories">
  {#each categoryOptions as option}<option value={option}></option>{/each}
</datalist>
<svelte:head><title>Gestor financeiro | Dinheiro</title></svelte:head>

<div class="finance-app">
  <div class="head page-heading" class:is-assistant={section === '✨ Assistente IA'}>
    <div class="heading-title">
      <p class="over">Controle total do seu dinheiro</p>
      <h1>Financeiro</h1>
    </div>
    {#if ready}
      <div class="actions">
        <div class="month-nav">
          <label class="sr-only" for="month">Mês de referência</label>
          <button type="button" aria-label="Mês anterior" on:click={() => shiftMonth(-1)}>‹</button>
          <input id="month" type="month" bind:value={month} on:blur={() => (month ||= today.slice(0, 7))} />
          <button type="button" aria-label="Próximo mês" on:click={() => shiftMonth(1)}>›</button>
        </div>
        <button
          type="button"
          class="hide-btn"
          aria-pressed={$hideValues}
          aria-label={$hideValues ? 'Mostrar valores' : 'Ocultar valores'}
          title={$hideValues ? 'Mostrar valores' : 'Modo privacidade (ocultar valores)'}
          on:click={() => { haptic('light'); hideValues.update((v) => !v); }}
        >
          <span>{$hideValues ? '👁' : '🙈'}</span><span class="desktop-only">{$hideValues ? ' Mostrar' : ' Ocultar'}</span>
        </button>
        <button type="button" class="desktop-only" title="Baixar backup completo em JSON" on:click={downloadBackup}>⬇ Backup</button>
        <button type="button" class="refresh-btn" aria-label="Atualizar dados" title="Atualizar dados" disabled={busy} on:click={() => { haptic('light'); void load(); }}>↻</button>
        <button type="button" class="primary desktop-only" on:click={() => openForm(active.length || cards.length ? 'entry' : 'account')}>
          ＋ {active.length || cards.length ? 'Novo lançamento' : 'Cadastrar conta'}
        </button>
      </div>
    {/if}
  </div>

  {#if ready && section !== 'Visão geral' && section !== '✨ Assistente IA'}
    <div class="mobile-section-pill">
      <button type="button" class="back-chip" on:click={() => { haptic('light'); void navigate('Visão geral'); }}>← Início</button>
      <strong>{section}</strong>
    </div>
  {/if}

  <nav class="section-nav" aria-label="Seções do financeiro">
    {#each sections as item}
      <button type="button" aria-current={section === item ? 'page' : undefined} on:click={() => navigate(item)}>
        {item}
        {#if item === 'Cartões' && closingAlerts.length}
          <span class="alert-count" aria-label={closingAlerts.length + ' faturas aguardando pagamento'}>{closingAlerts.length}</span>
        {/if}
        {#if item === 'Planejamento' && budgetAlerts.length}
          <span class="alert-count warn" aria-label={budgetAlerts.length + ' limites em alerta'}>{budgetAlerts.length}</span>
        {/if}
      </button>
    {/each}
  </nav>

  <div id="finance-content" tabindex="-1">
    {#if pullDistance > 8 || pullRefreshing}
      <div class="ptr-indicator" style:transform={`translateY(${Math.min(52, pullDistance * 0.6)}px)`} aria-live="polite">
        <span class="ptr-spinner" class:spinning={pullRefreshing}>↻</span>
        <span>{pullRefreshing ? 'Atualizando saldos…' : pullDistance >= 64 ? 'Solte para atualizar' : 'Puxe para atualizar'}</span>
      </div>
    {/if}

    {#if feedback}<p role="status" class="notice">{feedback}</p>{/if}
    {#if error}<p role="alert" class="error-banner">{error} <button type="button" on:click={load}>Tentar novamente</button></p>{/if}
    {#if !ready && busy}
      <div class="skeleton-shell" aria-busy="true" aria-label="Carregando painel financeiro">
        <div class="skeleton-grid">
          <div class="sk-card sk-hero"></div>
          <div class="sk-card"></div>
          <div class="sk-card"></div>
          <div class="sk-card"></div>
        </div>
        <div class="sk-wide"></div>
        <div class="sk-two">
          <div class="sk-tall"></div>
          <div class="sk-tall"></div>
        </div>
      </div>
    {/if}

    {#if ready}
      {#if (section === 'Visão geral' || section === 'Movimentações') && (active.length || cards.length)}
        <section class="smart-bar" aria-label="Lançamento rápido inteligente">
          <form class="smart-form" on:submit|preventDefault={interpretSmart}>
            <label class="sr-only" for="smart-entry">Lançamento rápido em linguagem natural</label>
            <input
              id="smart-entry"
              type="text"
              bind:value={smartText}
              placeholder={smartListening ? '🎤 Ouvindo em português… fale ex. "gastei 62 reais no mercado no débito"' : 'Lançamento inteligente: ex. "ifood 68,50 crédito" ou "mercado 320 em 2x" ou "freela 1500 ontem"'}
              disabled={smartBusy}
            />
            {#if smartVoiceSupported}
              <button
                type="button"
                class="voice-btn"
                class:is-listening={smartListening}
                aria-pressed={smartListening}
                aria-label={smartListening ? 'Parar gravação de voz' : 'Lançar por voz (microfone)'}
                title={smartListening ? 'Parar gravação' : 'Falar lançamento pelo microfone (PT-BR)'}
                disabled={smartBusy}
                on:click={toggleSmartVoice}
              >
                {smartListening ? '⏹' : '🎤'}
              </button>
            {/if}
            <button type="submit" class="primary" disabled={smartBusy || smartText.trim().length < 2}>
              {smartBusy ? 'Interpretando…' : '✨ Interpretar'}
            </button>
            <label class="ocr-btn" title="Ler comprovante Pix, cupom fiscal ou boleto (imagem ou PDF)">
              <span>{ocrBusy ? 'Lendo…' : '📷 Comprovante/PDF'}</span>
              <input type="file" accept="image/jpeg,image/png,image/webp,application/pdf" bind:this={ocrInput} on:change={handleReceiptOcr} disabled={ocrBusy} class="sr-only" />
            </label>
          </form>
          {#if smartError}<small class="error-text" role="alert">{smartError}</small>{/if}
          {#if smartPreview}
            <div class="smart-preview">
              <div>
                <div class="smart-tags">
                  <b>{smartPreview.description}</b>
                  <span class="pill">{smartPreview.category}</span>
                  <span class="pill">{smartPreview.method === 'credit' ? `Crédito${smartPreview.installments > 1 ? ` · ${smartPreview.installments}x` : ''}` : labels[smartPreview.kind]}</span>
                  {#if smartPreview.scope === 'profissional'}<span class="pill">Profissional</span>{/if}
                  {#each smartPreview.tags as t}<span class="pill">#{t}</span>{/each}
                </div>
                <small>
                  Data {smartPreview.day.split('-').reverse().join('/')} ·
                  {smartPreview.method === 'credit'
                    ? 'Cartão: ' + (cards.find((c) => c.id === smartPreview?.card)?.name || cards[0]?.name || '—')
                    : 'Conta: ' + (accounts.find((a) => a.id === smartPreview?.account)?.name || active[0]?.name || '—')}
                  · via {smartPreview.source === 'gemini' ? 'IA Gemini' : 'interpretador local'}
                </small>
              </div>
              <div class="smart-actions">
                <strong data-flow={smartPreview.kind === 'entrada' ? 'income' : 'expense'}>
                  {smartPreview.amount ? money(smartPreview.amount, $hideValues) : 'Valor não detectado'}
                </strong>
                {#if smartPreview.amount}
                  <button type="button" class="primary" disabled={busy} on:click={confirmSmartPreview}>✓ Confirmar</button>
                {/if}
                <button type="button" on:click={editSmartInModal}>✎ Ajustar</button>
                <button type="button" on:click={() => (smartPreview = null)}>✕</button>
              </div>
            </div>
          {/if}
        </section>
      {/if}

      {#if closingAlerts.length}
        <section class="invoice-alerts" aria-labelledby="invoice-alert-title">
          <h2 id="invoice-alert-title">Faturas para pagar <span class="alert-count">{closingAlerts.length}</span></h2>
          <p role="status">{closingAlerts.length === 1 ? 'Uma fatura fechada aguarda pagamento.' : closingAlerts.length + ' faturas fechadas aguardam pagamento.'}</p>
          {#each closingAlerts as invoice (invoice.id)}
            <div class="invoice-alert">
              <div>
                <strong>{cards.find((card) => card.id === invoice.card)?.name || 'Cartão de crédito'} · {invoiceReminder(invoice, today)}</strong>
                <small>Fechamento {invoice.closing.split('-').reverse().join('/')} · Vencimento {invoice.due.split('-').reverse().join('/')}</small>
              </div>
              <strong data-flow="expense">{money(invoice.amount, $hideValues)}</strong>
              <button type="button" disabled={busy} on:click={() => payFromAlert(invoice)}>{active.length ? 'Registrar pagamento' : 'Ver fatura'}</button>
            </div>
          {/each}
        </section>
      {/if}

      {#if section === 'Visão geral'}
        {#if !accounts.length && !cards.length}
          <section class="welcome">
            <div>
              <h2>Seu controle financeiro começa aqui</h2>
              <p>Cadastre suas contas (corrente, reserva, investimentos) e informe o saldo atual para acompanhar seu patrimônio e fluxo de caixa.</p>
            </div>
            <button type="button" class="primary" on:click={() => openForm('account')}>Adicionar minha conta</button>
          </section>
        {/if}

        {#if pendingQuotes.length > 0}
          <section class="bridge-banner">
            <div>
              <b>{pendingQuotes.length} orçamento(s) aprovados/concluídos aguardando lançamento no financeiro</b>
              <small>Total em propostas comerciais ainda não vinculadas ao seu fluxo: {money(pendingQuotes.reduce((s, q) => s + Math.round(q.valor_total * 100), 0), $hideValues)}.</small>
            </div>
            <a href="/historico?status=aprovado" class="bridge-link">Abrir orçamentos →</a>
          </section>
        {/if}

        {#if visibleProactiveAlerts.length > 0}
          <section class="proactive-center" aria-label="Alertas inteligentes da Assistente IA">
            <div class="proactive-head">
              <div>
                <p class="over">✨ RADAR PROATIVO DA ASSISTENTE IA</p>
                <h3>
                  {visibleProactiveAlerts.length === 1
                    ? '1 alerta inteligente precisa da sua atenção'
                    : `${visibleProactiveAlerts.length} alertas inteligentes no seu financeiro`}
                </h3>
                {#if aiBriefing}
                  <small>{aiBriefing.period_label} · {aiBriefing.headline}</small>
                {/if}
              </div>
              <div class="proactive-head-actions">
                {#if visibleProactiveAlerts.length > 3}
                  <button type="button" class="mini" on:click={() => (showAllAlerts = !showAllAlerts)}>
                    {showAllAlerts ? 'Mostrar menos' : `Ver todos (${visibleProactiveAlerts.length})`}
                  </button>
                {/if}
                <button type="button" class="mini primary" on:click={() => void navigate('✨ Assistente IA')}>Abrir Assistente →</button>
              </div>
            </div>
            <div class="proactive-list">
              {#each (showAllAlerts ? visibleProactiveAlerts : visibleProactiveAlerts.slice(0, 3)) as alert (alert.id)}
                <div class={`proactive-item sev-${alert.severity}`}>
                  <span class="proactive-icon" aria-hidden="true">
                    {alert.kind === 'overdue' ? '🚨'
                      : alert.kind === 'due_soon' ? '⏰'
                      : alert.kind === 'invoice_due' ? '💳'
                      : alert.kind === 'budget_pace' ? '📊'
                      : alert.kind === 'bill_increase' ? '📈'
                      : '💡'}
                  </span>
                  <div class="proactive-body">
                    <strong>{alert.title}</strong>
                    <small>{alert.detail}</small>
                  </div>
                  <div class="proactive-actions">
                    <button type="button" class="mini" on:click={() => handleAlertAction(alert)}>{alert.cta_label}</button>
                    <button type="button" class="alert-dismiss" aria-label="Dispensar alerta" title="Dispensar" on:click={() => dismissAlert(alert.id)}>&times;</button>
                  </div>
                </div>
              {/each}
            </div>
          </section>
        {/if}

        {#if budgetAlerts.length > 0}
          <section class="budget-alerts" aria-label="Alertas de orçamento">
            {#each budgetAlerts as b (b.id)}
              <button type="button" class="budget-pill" class:over={b.pct >= 100} on:click={() => { filterCategory = b.category; rangePreset = 'month'; void navigate('Movimentações', 'statement'); }}>
                <span>{b.pct >= 100 ? '⚠ Limite estourado' : '⚡ Atenção'}: <b>{b.category}</b></span>
                <span>{b.pct}% ({money(b.spent, $hideValues)} / {money(b.amount, $hideValues)}) →</span>
              </button>
            {/each}
          </section>
        {/if}

        <div class="basis-bar">
          <small>Critério de gastos no cartão:</small>
          <div class="segmented" role="group" aria-label="Critério de contabilização de compras no cartão">
            <button type="button" aria-pressed={expenseBasis === 'installments'} on:click={() => setBasis('installments')}>Parcelas no mês</button>
            <button type="button" aria-pressed={expenseBasis === 'purchase'} on:click={() => setBasis('purchase')}>Data da compra</button>
          </div>
        </div>

        <div class="metrics">
          <article class="balance">
            <p>Saldo em contas ativas</p>
            <strong>{money(position.totalActiveBalance, $hideValues)}</strong>
            <small>
              Livre: {money(position.liquidBalance, $hideValues)}
              {#if position.reserveBalance + position.investmentsTotal > 0} · Investido/Reserva: {money(position.reserveBalance + position.investmentsTotal, $hideValues)}{/if}
            </small>
            <small class="networth-line">
              Patrimônio líquido: <b>{money(position.netWorth, $hideValues)}</b>
              {#if runwayInfo.months !== null} · Runway: <b>{runwayInfo.months.toFixed(1)}m</b>{/if}
            </small>
          </article>
          <article class="kpi-in">
            <p><i class="income-icon">↙</i> Entradas</p>
            <strong data-flow="income">{money(totals.entrada, $hideValues)}</strong>
            <small>Recebimentos de {period.split('-').reverse().join('/')}</small>
          </article>
          <article class="kpi-out">
            <p><i class="expense-icon">↗</i> Gastos</p>
            <strong data-flow="expense">{money(expenses, $hideValues)}</strong>
            <small>{expenseBasis === 'installments' ? 'Por competência da parcela' : 'Pela data total da compra'}</small>
          </article>
          <article class="kpi-net">
            <div class="kpi-net-head">
              <p><i class="purple">≈</i> Resultado mensal</p>
              <small>{savingsRate !== null ? `Poupança: ${savingsRate}% da renda` : 'Entradas menos gastos'}</small>
            </div>
            <strong data-flow={netResult < 0 ? 'expense' : netResult > 0 ? 'income' : 'neutral'}>{money(netResult, $hideValues)}</strong>
          </article>
        </div>

        <!-- Mobile-only Nubank-style Circular Quick Action Rail -->
        <div class="mobile-action-rail" role="navigation" aria-label="Ações rápidas">
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); quickEntry('variável'); }}>
            <span class="rail-circle is-expense">↗</span>
            <small>Gasto</small>
          </button>
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); quickEntry('entrada'); }}>
            <span class="rail-circle is-income">↙</span>
            <small>Entrada</small>
          </button>
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); void navigate('✨ Assistente IA'); }}>
            <span class="rail-circle is-ai">✨</span>
            <small>Bot IA</small>
          </button>
          {#if smartVoiceSupported}
            <button type="button" class="rail-btn" on:click={() => { haptic('light'); toggleSmartVoice(); }}>
              <span class="rail-circle" class:is-live={smartListening}>{smartListening ? '⏹' : '🎤'}</span>
              <small>{smartListening ? 'Parar' : 'Voz'}</small>
            </button>
          {/if}
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); openBuySimulator(); }}>
            <span class="rail-circle">🛍</span>
            <small>Comprar?</small>
          </button>
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); openSalaryRitual(); }}>
            <span class="rail-circle">💰</span>
            <small>Salário</small>
          </button>
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); wealthTab = 'Dívidas'; void navigate('Patrimônio'); }}>
            <span class="rail-circle">🏦</span>
            <small>Dívidas</small>
          </button>
          <button type="button" class="rail-btn" on:click={() => { haptic('light'); void navigate('Cartões'); }}>
            <span class="rail-circle">💳</span>
            <small>Cartões</small>
          </button>
        </div>

        <section class="panel free-cash" aria-labelledby="free-cash-title">
          <div class="head">
            <div>
              <p class="over">Decisão rápida · quanto posso gastar?</p>
              <h2 id="free-cash-title">Saldo livre projetado até o fim de {period.split('-').reverse().join('/')}</h2>
            </div>
            <strong class="free-total" data-flow={position.projectedFreeBalance < 0 ? 'expense' : 'income'}>
              {money(position.projectedFreeBalance, $hideValues)}
            </strong>
          </div>
          <div class="formula-grid">
            <div><small>Contas líquidas</small><b>{money(position.liquidBalance, $hideValues)}</b></div>
            <div><small>+ A receber no mês</small><b data-flow="income">{money(position.pendingIncomeMonth, $hideValues)}</b></div>
            <div><small>− A pagar (débito)</small><b data-flow="expense">{money(position.pendingDebitExpensesMonth, $hideValues)}</b></div>
            <div><small>− Faturas do mês</small><b data-flow="expense">{money(position.unpaidInvoicesMonth, $hideValues)}</b></div>
            {#if position.pendingReimbursements > 0}
              <div><small>Reembolsos a receber</small><b data-flow="income">{money(position.pendingReimbursements, $hideValues)}</b></div>
            {/if}
          </div>

          <div class={`daily-strip status-${dailyBudget.status}`}>
            <div class="daily-metrics">
              <div>
                <small>Hoje você pode gastar</small>
                <strong data-flow={dailyBudget.remainingToday < 0 ? 'expense' : 'income'}>
                  {money(dailyBudget.remainingToday, $hideValues)}
                </strong>
                <small>
                  {dailyBudget.spentToday > 0
                    ? `Já gastou ${money(dailyBudget.spentToday, $hideValues)} hoje (cota ${money(dailyBudget.dailyAllowance, $hideValues)}/dia)`
                    : `Cota segura para os próximos ${dailyBudget.daysLeftInMonth} dia(s)`}
                </small>
              </div>
              <div>
                <small>Orçamento desta semana</small>
                <b>{money(dailyBudget.weeklyRemaining, $hideValues)}</b>
                <small>recalculado em tempo real</small>
              </div>
            </div>
            <div class="daily-actions">
              <button type="button" class="mini" on:click={openBuySimulator}>🛍 Posso comprar isso?</button>
              <button type="button" class="mini primary" on:click={openSalaryRitual}>💰 Ritual do Salário</button>
            </div>
          </div>
        </section>

        <div class="quick-actions">
          <button type="button" data-flow="expense" on:click={() => quickEntry('variável')}><span>↗</span> Registrar gasto</button>
          <button type="button" data-flow="income" on:click={() => quickEntry('entrada')}><span>↙</span> Registrar entrada</button>
          <button type="button" on:click={() => { wealthTab = 'Dívidas'; void navigate('Patrimônio'); }}><span>🏦</span> Empréstimos</button>
          <button type="button" on:click={() => void navigate('✨ Assistente IA')}><span>✨</span> Assistente IA</button>
        </div>

        {#if position.debtsTotal > 0}
          <section class="bridge-banner" style="border-left-color:var(--finance-expense-chart)">
            <div>
              <b>Empréstimos ativos: {money(position.debtsTotal, $hideValues)}</b>
              <small>A Assistente IA montou sua estratégia de quitação com economia de juros e distribuição do salário.</small>
            </div>
            <div class="actions">
              <button type="button" on:click={() => { wealthTab = 'Dívidas'; void navigate('Patrimônio'); }}>Ver empréstimos</button>
              <button type="button" class="primary" on:click={() => void navigate('✨ Assistente IA')}>✨ Ver plano da IA →</button>
            </div>
          </section>
        {/if}

        <div class="analysis-grid">
          <section class="panel">
            <div class="head">
              <div><p class="over">Últimos seis meses (mesmo critério dos cards)</p><h2>Fluxo de caixa</h2></div>
              <div class="legend"><span>● Entradas</span><span>● Saídas</span></div>
            </div>
            <div class="chart">
              {#each chart as m}
                <button
                  type="button"
                  class="column"
                  aria-label={m.key + ', entradas ' + money(m.income) + ', saídas ' + money(m.expenses)}
                  aria-pressed={month === m.key}
                  title={money(m.income, $hideValues) + ' em entradas · ' + money(m.expenses, $hideValues) + ' em saídas'}
                  on:click={() => (month = m.key)}
                >
                  <span class="bars"><i style:height={(m.income / peak) * 100 + '%'}></i><i style:height={(m.expenses / peak) * 100 + '%'}></i></span>
                  <b>{m.label}</b>
                </button>
              {/each}
            </div>
            {#if !chart.some((m) => m.income || m.expenses)}
              <small>Os lançamentos aparecerão no gráfico assim que forem registrados.</small>
            {/if}

            <div class="fixed-var-box">
              <p class="over">Estrutura dos gastos</p>
              {#each ['fixo', 'variável'] as k}
                {@const value = k === 'fixo' ? totals.fixo : totals.variável}
                {@const pct = expenses ? Math.round((value / expenses) * 100) : 0}
                <div class="split"><span>{k === 'fixo' ? 'Fixos' : 'Variáveis'} ({pct}%)</span><b data-flow="expense">{money(value, $hideValues)}</b></div>
                <div class="track"><i class:variable={k === 'variável'} style:width={(expenses ? (value / expenses) * 100 : 0) + '%'}></i></div>
              {/each}
            </div>
          </section>

          <section class="panel">
            <div class="head">
              <div><p class="over">Raio-X do mês vs. mês anterior</p><h2>Gastos por categoria</h2></div>
            </div>
            {#if categories.length}
              <div class="donut-layout">
                <svg class="donut" viewBox="0 0 140 140" role="img" aria-label="Distribuição de gastos por categoria">
                  <circle cx="70" cy="70" r="52" fill="none" stroke="var(--line)" stroke-width="18" />
                  {#each donutSegments as seg}
                    <circle
                      cx="70"
                      cy="70"
                      r="52"
                      fill="none"
                      stroke={seg.color}
                      stroke-width="18"
                      stroke-dasharray={seg.dasharray}
                      stroke-dashoffset={seg.dashoffset}
                      transform="rotate(-90 70 70)"
                    />
                  {/each}
                  <text x="70" y="67" text-anchor="middle" class="donut-label">Total</text>
                  <text x="70" y="83" text-anchor="middle" class="donut-val">{$hideValues ? '••••' : Math.round(expenses / 100).toLocaleString('pt-BR')}</text>
                </svg>
                <div class="cat-list">
                  {#each categories.slice(0, 7) as item (item.category)}
                    <button
                      type="button"
                      class="cat-row"
                      on:click={() => {
                        filterCategory = item.category;
                        rangePreset = 'month';
                        void navigate('Movimentações', 'statement');
                      }}
                    >
                      <span class="cat-name"><i class="dot" style:background={item.color}></i>{item.category} <small>({Math.round(item.share)}%)</small></span>
                      <span class="cat-right">
                        <b>{money(item.amount, $hideValues)}</b>
                        {#if item.deltaPct !== null}
                          <small class="delta" data-flow={item.deltaPct > 0 ? 'expense' : 'income'}>
                            {item.deltaPct > 0 ? `+${item.deltaPct}%` : `${item.deltaPct}%`}
                          </small>
                        {:else}
                          <small class="delta">Novo</small>
                        {/if}
                      </span>
                    </button>
                  {/each}
                </div>
              </div>
            {:else}
              <div class="empty">Nenhum gasto registrado neste mês para montar o raio-X.</div>
            {/if}
          </section>
        </div>

        <div class="bottom-grid">
          <section class="panel upcoming">
            <div class="head">
              <div><p class="over">Acompanhe de perto</p><h2>Próximos compromissos</h2></div>
              <button type="button" on:click={() => { planningTab = 'Agenda'; void navigate('Planejamento'); }}>Abrir agenda →</button>
            </div>
            {#each upcoming as item}
              <button type="button" class="due-row" on:click={() => { if (item.target === 'Planejamento') planningTab = 'Agenda'; void navigate(item.target); }}>
                <span>
                  <b>{item.name}</b>
                  <small>{item.day.split('-').reverse().join('/')} · {item.estimated && item.flow === 'income' ? 'Recebimento previsto' : item.day < today ? 'Em atraso' : 'Pendente'}</small>
                </span>
                <strong data-flow={item.flow}>{item.flow === 'income' ? '+' : '−'} {money(item.amount, $hideValues)} →</strong>
              </button>
            {:else}
              <div class="empty">Tudo em dia. Seus próximos agendamentos e faturas aparecerão aqui.</div>
            {/each}
          </section>

          <section class="panel">
            <div class="head">
              <div><p class="over">Construção de patrimônio</p><h2>Metas e caixinhas</h2></div>
              <button type="button" on:click={() => { planningTab = 'Metas'; void navigate('Planejamento'); }}>Gerenciar →</button>
            </div>
            {#each goals.filter((g) => !g.archived).slice(0, 4) as g (g.id)}
              {@const pct = g.target > 0 ? Math.min(100, Math.round((g.current / g.target) * 100)) : 0}
              <div class="goal-mini">
                <div class="split"><b>{g.name}</b><span>{pct}% · {money(g.current, $hideValues)} / {money(g.target, $hideValues)}</span></div>
                <div class="track"><i class="goal-bar" style:width={pct + '%'}></i></div>
              </div>
            {:else}
              <div class="empty">Crie sua reserva de emergência ou metas financeiras em Planejamento → Metas.</div>
            {/each}
          </section>
        </div>
      {/if}

      {#if section === '✨ Assistente IA'}
        <Assistant
          {load}
          goTo={(targetSection, subtab) => {
            if (targetSection === 'Patrimônio' && subtab === 'Dívidas') wealthTab = 'Dívidas';
            if (targetSection === 'Planejamento') planningTab = 'Agenda';
            void navigate(targetSection as (typeof sections)[number]);
          }}
        />
      {/if}

      {#if section === 'Análises'}
        <Analytics
          {accounts}
          {entries}
          {purchases}
          {activity}
          {plans}
          {invoices}
          {cards}
          {investments}
          {debts}
          {fxRates}
          liquidBalance={position.liquidBalance}
          reserveBalance={position.reserveBalance}
          {period}
          {today}
          initialTab={analyticsTab}
        />
      {/if}

      {#if section === 'Patrimônio'}
        <Wealth
          {accounts}
          {investments}
          {debts}
          {sinkingFunds}
          {fx}
          netWorth={position.netWorth}
          avgMonthlyBurn={runwayInfo.avgMonthlyBurn}
          {today}
          {load}
          initialTab={wealthTab}
          openAssistant={() => void navigate('✨ Assistente IA')}
        />
      {/if}

      {#if section === 'Contas'}
        <Accounts
          {accounts}
          {cards}
          {invoices}
          {balances}
          {fxRates}
          {busy}
          {today}
          {load}
          create={() => openForm('account')}
          transfer={() => openForm('transfer')}
          manage={(action, a) => (action === 'archive' ? archive(a) : openForm(action, a))}
          statement={(a) => {
            filterAccount = a.id;
            filterKind = '';
            filterCategory = '';
            search = '';
            void navigate('Movimentações', 'statement');
          }}
          spend={async (a) => {
            await openForm('entry');
            account = a.id;
            kind = 'variável';
          }}
          credit={(a, c) => {
            creditAccount = a.id;
            selectedCard = c.id;
            void navigate('Cartões', 'credit');
          }}
        />
      {/if}

      {#if section === 'Cartões'}
        <Cards
          bind:this={cardsPanel}
          bind:selectedAccount={creditAccount}
          bind:selectedCard
          {cards}
          {purchases}
          {invoices}
          {accounts}
          {load}
          {today}
          editPurchase={(p) => openForm('entry', undefined, { ...p, account: p.card })}
        />
      {/if}

      {#if section === 'Planejamento'}
        <Planning
          {cards}
          {accounts}
          {entries}
          {purchases}
          {goals}
          {rules}
          budgetEntries={activity.filter((e) => !e.invoice)}
          {plans}
          {budgets}
          {period}
          {today}
          {load}
          initialTab={planningTab}
          balance={position.liquidBalance}
          inspect={(c) => {
            filterCategory = c;
            filterAccount = '';
            filterKind = '';
            search = '';
            rangePreset = 'month';
            void navigate('Movimentações', 'statement');
          }}
        />
      {/if}

      {#if section === 'Movimentações'}
        <section class="panel" id="statement" tabindex="-1">
          <div class="head">
            <div>
              <p class="over">Extrato inteligente · {statementPeriodTitle()}</p>
              <h2>Movimentações</h2>
            </div>
            <div class="actions">
              <button type="button" disabled={!statement.length} on:click={() => exportStatementCsv(statement, names)}>⬇ CSV</button>
              <button type="button" disabled={!statement.length} on:click={() => exportStatementPdf(statement, names, statementPeriodTitle(), statementTotals)}>⬇ PDF</button>
            </div>
          </div>

          <search>
            <div class="range-pills" role="group" aria-label="Período do extrato">
              {#each [['month', 'Mês selecionado'], ['30d', '30 dias'], ['90d', '90 dias'], ['year', 'Este ano'], ['all', 'Tudo'], ['custom', 'Personalizado']] as [key, label]}
                <button type="button" aria-pressed={rangePreset === key} on:click={() => (rangePreset = key as RangePreset)}>{label}</button>
              {/each}
            </div>
            {#if rangePreset === 'custom'}
              <div class="custom-dates">
                <label>De<input type="date" bind:value={customStart} /></label>
                <label>Até<input type="date" bind:value={customEnd} /></label>
              </div>
            {/if}

            <div class="filters">
              <input aria-label="Buscar por descrição, categoria, tag ou nota" placeholder="Buscar descrição, nota ou tag…" type="search" bind:value={search} />
              <select aria-label="Filtrar por conta ou cartão" bind:value={filterAccount}>
                <option value="">Todas as contas/cartões</option>
                {#each accounts as a}<option value={a.id}>Conta · {a.name}</option>{/each}
                {#each cards as c}<option value={c.id}>Cartão · {c.name}</option>{/each}
              </select>
              <select aria-label="Filtrar por categoria" bind:value={filterCategory}>
                <option value="">Todas as categorias</option>
                {#each categoryOptions as c}<option value={c}>{c}</option>{/each}
              </select>
              <select aria-label="Filtrar por tipo" bind:value={filterKind}>
                <option value="">Todos os tipos</option>
                {#each Object.entries(labels) as [key, label]}<option value={key}>{label}</option>{/each}
              </select>
              <select aria-label="Filtrar por meio de pagamento" bind:value={filterMethod}>
                <option value="">Todos os meios</option>
                <option value="debit">Débito / Conta</option>
                <option value="credit">Crédito / Cartão</option>
                <option value="invoice">Pagamento de fatura</option>
              </select>
              <select aria-label="Filtrar por escopo" bind:value={filterScope}>
                <option value="">Pessoal e Profissional</option>
                <option value="pessoal">Pessoal</option>
                <option value="profissional">Profissional</option>
              </select>
              {#if allTags.length}
                <select aria-label="Filtrar por tag" bind:value={filterTag}>
                  <option value="">Todas as tags</option>
                  {#each allTags as t}<option value={t}>#{t}</option>{/each}
                </select>
              {/if}
            </div>
          </search>

          <div class="statement-summary">
            <div><small>Registros</small><b>{statement.length}</b></div>
            <div><small>Entradas filtradas</small><b data-flow="income">+ {money(statementTotals.income, $hideValues)}</b></div>
            <div><small>Saídas filtradas</small><b data-flow="expense">− {money(statementTotals.expenses, $hideValues)}</b></div>
            <div><small>Saldo do filtro</small><b data-flow={statementTotals.net < 0 ? 'expense' : 'income'}>{money(statementTotals.net, $hideValues)}</b></div>
            {#if statement.some((e) => !e.invoice)}
              <button type="button" class="mini" on:click={toggleSelectAll}>
                {selectedKeys.size > 0 && statement.filter((e) => !e.invoice).every((e) => selectedKeys.has(entryUniqueKey(e))) ? 'Desmarcar todos' : 'Selecionar todos'}
              </button>
            {/if}
          </div>

          {#if selectedKeys.size > 0}
            <div class="bulk-bar" role="region" aria-label="Ações em lote">
              <b>{selectedKeys.size} selecionado(s)</b>
              <input list="finance-categories" placeholder="Nova categoria" bind:value={bulkCategory} />
              <select bind:value={bulkKind}>
                <option value="">Manter tipo</option>
                <option value="variável">Variável</option>
                <option value="fixo">Fixo</option>
              </select>
              <select bind:value={bulkScope}>
                <option value="">Manter escopo</option>
                <option value="pessoal">Pessoal</option>
                <option value="profissional">Profissional</option>
              </select>
              <input placeholder="+ Tag" bind:value={bulkTag} />
              <button type="button" class="primary" disabled={busy || (!bulkCategory.trim() && !bulkKind && !bulkScope && !bulkTag.trim())} on:click={() => runBulk('update')}>Aplicar</button>
              <button type="button" class="danger" disabled={busy} on:click={() => runBulk('delete')}>🗑 Excluir</button>
              <button type="button" on:click={() => (selectedKeys = new Set())}>Cancelar</button>
            </div>
          {/if}

          {#each groupedStatement as group (group.day)}
            <div class="day-group">
              <div class="day-header">
                <b>{group.day.split('-').reverse().join('/')}</b>
                <small data-flow={group.net < 0 ? 'expense' : group.net > 0 ? 'income' : 'neutral'}>
                  Subtotal do dia: {group.net >= 0 ? '+' : '−'} {money(Math.abs(group.net), $hideValues)}
                </small>
              </div>
              {#each group.items as e (entryUniqueKey(e) + '-' + (e.installmentNumber || 0))}
                <div
                  class="row"
                  use:swipeRow={{
                    disabled: Boolean(e.invoice),
                    onSwipeLeft: !e.invoice ? () => openForm(e.kind === 'transferência' ? 'transfer' : 'entry', undefined, e) : undefined,
                    onSwipeRight: !e.invoice ? () => toggleSelect(e) : undefined,
                  }}
                >
                  <div class="row-left">
                    {#if !e.invoice}
                      <input
                        type="checkbox"
                        aria-label={'Selecionar ' + e.description}
                        checked={selectedKeys.has(entryUniqueKey(e))}
                        on:change={() => toggleSelect(e)}
                      />
                    {/if}
                    <div>
                      <div class="row-title">
                        {#if e.invoice}
                          <b>{e.description}</b>
                        {:else}
                          <button type="button" class="link-btn" aria-label={'Editar ' + e.description} on:click={() => openForm(e.kind === 'transferência' ? 'transfer' : 'entry', undefined, e)}>
                            {e.description}
                            {#if e.installments && e.installments > 1}
                              <span class="pill">{e.installmentNumber ? `${e.installmentNumber}/${e.installments}` : `${e.installments}x`}</span>
                            {/if}
                            ✎
                          </button>
                        {/if}
                        {#if e.scope === 'profissional'}<span class="pill scope-pro">Profissional</span>{/if}
                        {#if e.splits?.length}<span class="pill">Dividido ({e.splits.length}x)</span>{/if}
                        {#if e.reimbursable}<span class="pill">{e.reimbursed ? 'Reembolsado ✓' : `A reembolsar ${money(e.reimbursable, $hideValues)}`}</span>{/if}
                        {#if e.tax_deductible}<span class="pill scope-pro">IRPF</span>{/if}
                        {#each e.tags || [] as t}<span class="pill">#{t}</span>{/each}
                      </div>
                      <small>
                        {names.get(e.account)}{e.destination ? ' → ' + names.get(e.destination) : ''} ·
                        {e.card ? 'Crédito' : e.invoice ? 'Pagamento de fatura' : labels[e.kind]} ·
                        {e.category || 'Sem categoria'}
                        {#if e.notes} · “{e.notes}”{/if}
                      </small>
                    </div>
                  </div>
                  <div class="row-right">
                    <strong data-flow={e.kind === 'transferência' ? 'neutral' : e.kind === 'entrada' ? 'income' : 'expense'}>
                      {e.kind === 'transferência' ? (filterAccount ? (filterAccount === e.account ? '−' : '+') : '⇄') : e.kind === 'entrada' ? '+' : '−'}
                      {money(e.amount, $hideValues)}
                    </strong>
                    {#if !e.invoice}
                      <button type="button" class="mini danger-ghost" title="Excluir lançamento" aria-label={'Excluir ' + e.description} on:click={() => openForm('delete_entry', undefined, e)}>🗑</button>
                    {/if}
                  </div>
                </div>
              {/each}
            </div>
          {:else}
            <div class="empty">
              {activity.length ? 'Nenhuma movimentação corresponde aos filtros.' : 'Nenhuma movimentação registrada ainda.'}
              {#if search || filterAccount || filterKind || filterCategory || filterMethod || filterScope || filterTag || rangePreset !== 'month'}
                <button type="button" on:click={clearStatementFilters}>Limpar filtros</button>
              {/if}
            </div>
          {/each}
        </section>
      {/if}
    {/if}
  </div>
</div>

<dialog bind:this={dialog} use:lightDismiss={busy} class:wide={form === 'entry' || form === 'transfer' || form === 'account' || form === 'edit'} aria-labelledby="dialog-title" on:cancel={(event) => { if (busy) event.preventDefault(); }}>
  <form on:submit|preventDefault={save}>
    <div class="dialog-head dialog-header">
      <div class="dialog-header-main">
        <h2 id="dialog-title">
          {form === 'delete_entry'
            ? 'Excluir lançamento'
            : editing
              ? 'Editar lançamento'
              : {
                  account: 'Nova conta',
                  entry: 'Novo lançamento',
                  transfer: 'Transferir entre contas',
                  edit: 'Editar conta',
                  clear: 'Limpar extrato',
                  delete: 'Excluir conta',
                }[form]}
        </h2>
        {#if form === 'entry'}
          <div class="kind-pills" role="group" aria-label="Tipo do lançamento">
            {#each Object.entries(labels).filter(([key]) => key !== 'transferência' && !(editing && (editing.kind === 'fixo' || editing.kind === 'variável') && key === 'entrada')) as [key, label]}
              <button
                type="button"
                class="kind-pill"
                class:is-income={key === 'entrada'}
                class:is-expense={key !== 'entrada'}
                aria-pressed={kind === key}
                on:click={() => { kind = key as LedgerEntry['kind']; if (key === 'entrada') paymentMethod = 'debit'; }}
              >
                {key === 'entrada' ? '↙ ' : key === 'fixo' ? '◷ ' : '↗ '}{label}
              </button>
            {/each}
          </div>
        {/if}
      </div>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={busy} on:click={() => dialog.close()}>&times;</button>
    </div>
    <fieldset disabled={busy}>
      {#if form === 'delete_entry' && deletingEntry}
        <p>Excluir <strong>{deletingEntry.description}</strong> ({money(deletingEntry.originalAmount ?? deletingEntry.amount)})?</p>
        <small>
          {deletingEntry.card
            ? 'Todas as parcelas serão removidas das faturas abertas e o limite será liberado. Compras com fatura já paga não podem ser excluídas.'
            : 'O saldo da conta será recalculado automaticamente. Se veio de um agendamento, ele voltará para pendente.'}
        </small>
      {:else if (form === 'clear' || form === 'delete') && selected}
        <p><strong>{selected.name}</strong> · {affected.length} movimentação(ões) em todos os meses.</p>
        <p>{form === 'clear' ? 'O saldo da conta voltará ao valor inicial de ' + money(selected.opening) + '.' : 'A conta, seu saldo inicial e suas movimentações serão excluídos.'}</p>
        {#if affected.some((e) => e.destination)}<p>As transferências vinculadas também sairão do extrato das outras contas e seus saldos serão recalculados.</p>{/if}
        {#if form === 'delete' && cards.some((c) => c.account === selected?.id)}<p>Os cartões vinculados passarão a ser independentes e manterão as compras e faturas.</p>{/if}
        <p>Esta ação é permanente.</p>
      {:else if form === 'account' || form === 'edit'}
        <div class="two-col">
          <label>Nome da conta<input required maxlength="80" bind:value={name} placeholder="Ex. Nubank, Reserva, Carteira" /></label>
          <label>Saldo inicial ({accountCurrency})<input required type="text" inputmode="decimal" placeholder="0,00" use:currencyInput={{ value: opening, change: (v) => (opening = v), min: -999999999.99, max: 999999999.99 }} /></label>
        </div>
        <div class="two-col">
          <label>
            Tipo da conta
            <select bind:value={accountType}>
              {#each Object.entries(accountTypeLabels) as [key, label]}
                <option value={key}>{label}</option>
              {/each}
            </select>
          </label>
          <label>
            Moeda
            <select bind:value={accountCurrency}>
              <option value="BRL">BRL (R$)</option>
              <option value="USD">USD ($)</option>
              <option value="EUR">EUR (€)</option>
            </select>
          </label>
        </div>
        <small>Contas do tipo Reserva ou Investimentos entram no Patrimônio Líquido sem inflar o "saldo livre para gastar".</small>
      {:else if form === 'transfer'}
        <div class="two-col">
          <label>Conta de origem<select bind:value={account}>{#each eligible as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
          <label>Conta de destino<select bind:value={destination}>{#each eligible.filter((a) => a.id !== account) as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
        </div>
        <div class="three-col">
          <label>Valor (R$)<input required type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: (v) => (amount = v), min: .01, max: 999999999.99 }} /></label>
          <label>Data<input type="date" required bind:value={day} /></label>
          <label>Descrição (opcional)<input maxlength="160" bind:value={description} placeholder="Ex. Aporte reserva" /></label>
        </div>
        {#if amount && amount > 0}
          <div class="preview preview-row">
            <b>Saldos após a transferência:</b>
            <span>{names.get(account)} · <b>{money((balances.get(account) ?? 0) - Math.round(amount * 100))}</b></span>
            <span>{names.get(destination)} · <b>{money((balances.get(destination) ?? 0) + Math.round(amount * 100))}</b></span>
          </div>
        {/if}
      {:else}
        <!-- Horizontal UX layout for Novo / Editar lançamento -->
        <div class="three-col">
          <label>
            Valor ({entryCurrency})
            <input required type="text" inputmode="numeric" placeholder="0,00" use:currencyInput={{ value: amount, change: (v) => (amount = v), min: .01, max: 999999999.99 }} />
          </label>
          <label>
            Moeda
            <select bind:value={entryCurrency}>
              <option value="BRL">BRL (R$)</option>
              <option value="USD">USD ($ · R$ {fxRates.USD.toFixed(2)})</option>
              <option value="EUR">EUR (€ · R$ {fxRates.EUR.toFixed(2)})</option>
            </select>
          </label>
          <label>Data<input type="date" max={paymentMethod === 'credit' ? today : undefined} required bind:value={day} /></label>
        </div>
        {#if entryCurrency !== 'BRL' && amount && amount > 0}
          <small>Conversão estimada: <b>{money(Math.round(amount * 100 * fxRates[entryCurrency]))}</b></small>
        {/if}

        {#if kind !== 'entrada'}
          <div class={paymentMethod === 'credit' ? 'three-col' : 'two-col'}>
            <label>
              Forma de pagamento
              <select bind:value={paymentMethod}>
                <option value="debit">Conta corrente · débito / Pix</option>
                <option value="credit">Crédito · fatura do cartão</option>
              </select>
            </label>
            {#if paymentMethod === 'credit'}
              <label>
                Cartão de crédito
                <select required bind:value={expenseCard}>
                  <option disabled value="">Selecione um cartão</option>
                  {#each cards as c}<option value={c.id}>{c.name}</option>{/each}
                </select>
              </label>
              <label>Parcelas<input type="number" required min="1" max="48" bind:value={expenseInstallments} /></label>
            {:else}
              <label>Conta<select bind:value={account}>{#each eligible as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
            {/if}
          </div>
          {#if paymentMethod === 'credit' && !cards.length}<small>Cadastre um cartão na seção Cartões.</small>{/if}
        {:else}
          <div class="two-col">
            <label>Conta<select bind:value={account}>{#each eligible as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
            <label>Categoria<input maxlength="60" list="finance-categories" bind:value={category} placeholder="Ex. Salário, Serviços" /></label>
          </div>
        {/if}

        <div class={kind !== 'entrada' ? 'two-col-wide' : 'two-col'}>
          <label>Descrição<input required maxlength="160" bind:value={description} placeholder={kind === 'entrada' ? 'Ex. Salário, Freela cliente' : 'Ex. Supermercado, Aluguel'} /></label>
          {#if kind !== 'entrada'}
            <label>Categoria<input maxlength="60" list="finance-categories" bind:value={category} placeholder="Ex. Alimentação" /></label>
          {:else}
            <label>Pagador / Origem (opcional)<input maxlength="80" bind:value={merchant} placeholder="Ex. Empresa, Cliente" /></label>
          {/if}
        </div>

        <div class={kind !== 'entrada' ? 'three-col' : 'two-col'}>
          {#if kind !== 'entrada'}
            <label>Estabelecimento (opcional)<input maxlength="80" bind:value={merchant} placeholder="Ex. iFood, Mercado" /></label>
          {/if}
          <label>
            Escopo
            <select bind:value={scope}>
              <option value="pessoal">Pessoal</option>
              <option value="profissional">Profissional</option>
            </select>
          </label>
          <label>Tags (vírgula)<input maxlength="120" bind:value={tagsInput} placeholder="viagem, trabalho" /></label>
        </div>

        <label>Observações (opcional)<input maxlength="500" bind:value={notes} placeholder="Anotação, nº nota, cliente…" /></label>

        {#if editing && ((editing.kind === 'fixo' || editing.kind === 'variável') || editing.card)}
          <small>A alteração recalcula o débito na conta e as parcelas do cartão.</small>
        {/if}

        {#if kind !== 'entrada'}
          <details class="advanced-box">
            <summary>Opções avançadas · Divisão de categorias (Split), Reembolso e IRPF</summary>
            <div class="advanced-body">
              <label class="choice">
                <input type="checkbox" bind:checked={useSplits} on:change={() => { if (useSplits && !splitRows.length) addSplitRow(); }} />
                Dividir em múltiplas categorias (Split)
              </label>
              {#if useSplits}
                <div class="splits-editor">
                  {#each splitRows as sr, idx}
                    <div class="split-line">
                      <input list="finance-categories" placeholder="Categoria" bind:value={sr.category} />
                      <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: sr.amount, change: (v) => (sr.amount = v), min: .01, max: 999999999.99 }} />
                      <button type="button" class="mini danger-ghost" on:click={() => removeSplitRow(idx)}>✕</button>
                    </div>
                  {/each}
                  <div class="split-foot">
                    <button type="button" class="mini" on:click={addSplitRow}>＋ Categoria</button>
                    <small data-flow={splitRemainingCents === 0 ? 'income' : 'expense'}>
                      {splitRemainingCents === 0 ? 'Soma exata ✓' : `Diferença: ${money(splitRemainingCents)}`}
                    </small>
                  </div>
                </div>
              {/if}

              <div class="two-col">
                <label>Valor reembolsável por terceiros (R$)<input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: reimbursableAmount, change: (v) => (reimbursableAmount = v), min: 0, max: 999999999.99 }} /></label>
                <label>Quem vai reembolsar<input maxlength="80" bind:value={reimbursedBy} placeholder="Ex. Amigo, Empresa" /></label>
              </div>
              {#if reimbursableAmount && reimbursableAmount > 0}
                <label class="choice"><input type="checkbox" bind:checked={reimbursed} /> Reembolso já recebido</label>
              {/if}

              <label class="choice"><input type="checkbox" bind:checked={taxDeductible} /> Dedutível no IRPF Brasil</label>
              {#if taxDeductible}
                <div class="two-col">
                  <label>
                    Ficha IRPF
                    <select bind:value={taxCategory}>
                      {#each Object.entries(taxCategoryLabels) as [tk, tl]}<option value={tk}>{tl}</option>{/each}
                    </select>
                  </label>
                  <label>CPF / CNPJ do prestador<input maxlength="32" bind:value={providerDoc} placeholder="00.000.000/0001-00" /></label>
                </div>
              {/if}
            </div>
          </details>
        {/if}
      {/if}
      {#if formError}<p role="alert">{formError}</p>{/if}
      <div class="actions dialog-footer">
        {#if editing && form !== 'delete_entry'}
          <button type="button" class="danger-ghost" on:click={() => openForm('delete_entry', undefined, editing)}>🗑 Excluir</button>
        {/if}
        <div class="actions-right">
          <!-- svelte-ignore a11y_autofocus -->
          <button type="button" autofocus={form === 'clear' || form === 'delete' || form === 'delete_entry'} on:click={() => dialog.close()}>Cancelar</button>
          {#if form === 'clear' || form === 'delete'}
            <HoldButton
              label={form === 'clear' ? 'Segure para limpar extrato' : 'Segure para excluir conta'}
              holdingLabel={form === 'clear' ? 'Limpando…' : 'Excluindo…'}
              disabled={busy}
              on:confirm={() => void save()}
            />
          {:else}
            <button type="submit" class="primary" class:danger={form === 'delete_entry'}>
              {busy
                ? 'Salvando…'
                : form === 'delete_entry'
                  ? 'Confirmar exclusão'
                  : form === 'transfer'
                    ? 'Confirmar transferência'
                    : 'Salvar'}
            </button>
          {/if}
        </div>
      </div>
    </fieldset>
  </form>
</dialog>

<!-- Simulador "Posso comprar isso?" -->
<dialog bind:this={buyDialog} use:lightDismiss class="wide" aria-labelledby="buy-sim-title">
  <form on:submit|preventDefault={() => buyDialog.close()}>
    <div class="dialog-header">
      <div>
        <h2 id="buy-sim-title">🛍 Simulador “Posso comprar isso?”</h2>
        <small>Veja antes de passar o cartão o impacto no seu mês, no limite da categoria e na quitação dos seus empréstimos.</small>
      </div>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" on:click={() => buyDialog.close()}>&times;</button>
    </div>

    <fieldset>
      <div class="three-col">
        <label>
          Valor da compra (R$)
          <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: buyAmount, change: (v) => (buyAmount = v), min: .01, max: 999999999.99 }} />
        </label>
        <label>
          Forma de pagamento
          <select bind:value={buyMethod}>
            <option value="credit">Cartão de crédito (parcelado ou à vista)</option>
            <option value="debit">Débito / Pix à vista</option>
          </select>
        </label>
        <label>
          {buyMethod === 'credit' ? 'Parcelas (1x a 48x)' : 'Parcelas'}
          <input type="number" min="1" max="48" disabled={buyMethod === 'debit'} bind:value={buyInstallments} />
        </label>
      </div>

      <label>
        Categoria (opcional — verifica seu limite mensal)
        <input list="finance-categories" maxlength="60" bind:value={buyCategory} placeholder="Ex. Eletrônicos, Lazer, Vestuário" />
      </label>

      {#if (buyAmount || 0) > 0}
        <div class={`buy-verdict v-${buyImpact.verdict}`}>
          <div>
            <strong>
              {buyImpact.verdict === 'go'
                ? '✅ Cabe com folga no seu orçamento'
                : buyImpact.verdict === 'caution'
                  ? '⚠ Atenção antes de comprar'
                  : '🛑 Não recomendado neste momento'}
            </strong>
            <small>{buyImpact.summary}</small>
          </div>
          <div class="buy-verdict-num">
            <small>{buyMethod === 'credit' && buyInstallments > 1 ? `${buyInstallments}x de` : 'Impacto no mês'}</small>
            <b>{money(buyImpact.firstMonthHit, $hideValues)}</b>
          </div>
        </div>

        <div class="three-col sim-cards">
          <div class="sim-metric">
            <small>Saldo livre após compra</small>
            <strong data-flow={buyImpact.projectedFreeAfter < 0 ? 'expense' : 'income'}>
              {money(buyImpact.projectedFreeAfter, $hideValues)}
            </strong>
            <small>Antes: {money(position.projectedFreeBalance, $hideValues)}</small>
          </div>
          <div class="sim-metric">
            <small>Custo nos empréstimos</small>
            {#if buyImpact.debtImpact.hasDebts}
              <strong data-flow={buyImpact.debtImpact.monthsDelayed > 0 ? 'expense' : 'neutral'}>
                {buyImpact.debtImpact.monthsDelayed > 0
                  ? `+${buyImpact.debtImpact.monthsDelayed} mês(es) de dívida`
                  : 'Sem atraso relevante'}
              </strong>
              <small>
                {buyImpact.debtImpact.extraInterestCents > 0
                  ? `Custa ~${money(buyImpact.debtImpact.extraInterestCents, $hideValues)} em juros de oportunidade`
                  : 'Se amortizasse esse valor hoje'}
              </small>
            {:else}
              <strong data-flow="income">Livre de dívidas</strong>
              <small>Sem impacto em empréstimos</small>
            {/if}
          </div>
          <div class="sim-metric">
            <small>Limite da categoria</small>
            {#if buyImpact.budgetImpact}
              <strong data-flow={buyImpact.budgetImpact.exceeded ? 'expense' : 'income'}>
                {buyImpact.budgetImpact.pctAfter}% do teto
              </strong>
              <small>{money(buyImpact.budgetImpact.spentAfter, $hideValues)} / {money(buyImpact.budgetImpact.limit, $hideValues)}</small>
            {:else}
              <strong>Sem teto definido</strong>
              <small>{buyCategory ? `Crie limite para ${buyCategory} em Planejamento` : 'Informe a categoria acima'}</small>
            {/if}
          </div>
        </div>
      {/if}

      <div class="dialog-actions">
        <button type="button" on:click={() => buyDialog.close()}>Fechar</button>
        <button
          type="button"
          class="primary"
          on:click={() => {
            buyDialog.close();
            openForm('entry');
            kind = 'variável';
            paymentMethod = buyMethod;
            amount = buyAmount;
            expenseInstallments = buyMethod === 'credit' ? buyInstallments : 1;
            if (buyCategory) category = buyCategory;
          }}
        >
          Registrar essa compra →
        </button>
      </div>
    </fieldset>
  </form>
</dialog>

<!-- Ritual do Dia do Salário (1 clique) -->
<dialog bind:this={ritualDialog} use:lightDismiss={ritualBusy} class="wide" aria-labelledby="ritual-title" on:cancel={(e) => { if (ritualBusy) e.preventDefault(); }}>
  <form on:submit|preventDefault={runSalaryRitual}>
    <div class="dialog-header">
      <div>
        <h2 id="ritual-title">💰 Ritual do Dia do Salário</h2>
        <small>Separe seu salário automaticamente em envelopes inteligentes assim que ele cair na conta.</small>
      </div>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={ritualBusy} on:click={() => ritualDialog.close()}>&times;</button>
    </div>

    <fieldset disabled={ritualBusy}>
      <div class="three-col">
        <label>
          Salário líquido recebido (R$)
          <input required type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: ritualSalary, change: (v) => (ritualSalary = v), min: .01, max: 999999999.99 }} />
        </label>
        <label>
          Conta corrente principal
          <select required bind:value={ritualSourceAcc}>
            {#each active as a}<option value={a.id}>{a.name}</option>{/each}
          </select>
        </label>
        <label>
          Conta Reserva / Investimentos
          <select bind:value={ritualReserveAcc}>
            <option value="">Sem transferência automática</option>
            {#each active.filter((a) => a.id !== ritualSourceAcc) as a}<option value={a.id}>{a.name}</option>{/each}
          </select>
        </label>
      </div>

      <div class="envelopes-grid">
        <div class="env-card">
          <small>🏠 Contas fixas</small>
          <b>{money(ritualFixedBills, $hideValues)}</b>
          <small>Fica na conta corrente</small>
        </div>
        <div class="env-card">
          <small>🏦 Parcelas empréstimos</small>
          <b>{money(ritualDebtMin, $hideValues)}</b>
          <small>Parcelas mínimas do mês</small>
        </div>
        <div class="env-card accent">
          <small>⚡ Amortização extra</small>
          <b data-flow="income">{money(ritualExtraDebt, $hideValues)}</b>
          <small>{priorityLoanForSim ? priorityLoanForSim.name : 'Sem dívidas ativas'}</small>
        </div>
        <div class="env-card">
          <small>🛡 Reserva de emergência</small>
          <b data-flow="income">{money(ritualReserve, $hideValues)}</b>
          <small>Proteção + CDI</small>
        </div>
        <div class="env-card">
          <small>📅 Sazonais (IPVA/IPTU)</small>
          <b>{money(ritualSinking, $hideValues)}</b>
          <small>Provisão mensal</small>
        </div>
        <div class="env-card">
          <small>✨ Livre no mês</small>
          <b>{money(ritualFreeFinal, $hideValues)}</b>
          <small>≈ {money(Math.floor(ritualFreeFinal / 30), $hideValues)}/dia</small>
        </div>
      </div>

      <div class="ritual-checks">
        <label class="choice">
          <input type="checkbox" bind:checked={ritualRecordIncome} />
          Registrar entrada do salário ({money(ritualSalaryCents, $hideValues)}) hoje na conta principal
        </label>
        {#if ritualReserveAcc && ritualReserve > 0}
          <label class="choice">
            <input type="checkbox" bind:checked={ritualDoReserve} />
            Transferir {money(ritualReserve, $hideValues)} agora para a conta de Reserva/Investimentos
          </label>
        {/if}
        {#if priorityLoanForSim && ritualExtraDebt > 0}
          <label class="choice">
            <input type="checkbox" bind:checked={ritualDoAmortize} />
            Amortizar {money(ritualExtraDebt, $hideValues)} extra em {priorityLoanForSim.name} ({priorityLoanForSim.interest_rate_monthly}% a.m.)
          </label>
        {/if}
      </div>

      {#if ritualError}<p role="alert" class="error-text">{ritualError}</p>{/if}

      <div class="dialog-actions">
        <button type="button" on:click={() => ritualDialog.close()}>Cancelar</button>
        <button type="submit" class="primary" disabled={ritualBusy || ritualSalaryCents <= 0}>
          {ritualBusy ? 'Executando ritual…' : '✓ Executar Ritual do Salário'}
        </button>
      </div>
    </fieldset>
  </form>
</dialog>

{#if ready}
  <!-- Native Mobile Bottom Tab Bar (thumb-friendly 1-hand navigation) -->
  <nav class="mobile-tabbar" aria-label="Navegação rápida mobile">
    <button
      type="button"
      class="mtab"
      class:active={section === 'Visão geral'}
      on:click={() => { haptic('light'); void navigate('Visão geral'); }}
    >
      <span class="mtab-ic" aria-hidden="true">⌂</span>
      <span>Início</span>
    </button>
    <button
      type="button"
      class="mtab"
      class:active={section === 'Movimentações'}
      on:click={() => { haptic('light'); void navigate('Movimentações'); }}
    >
      <span class="mtab-ic" aria-hidden="true">≡</span>
      <span>Extrato</span>
    </button>
    <button
      type="button"
      class="mtab-plus"
      aria-label={active.length || cards.length ? 'Novo lançamento rápido' : 'Cadastrar conta'}
      on:click={() => { haptic('light'); openForm(active.length || cards.length ? 'entry' : 'account'); }}
    >
      ＋
    </button>
    <button
      type="button"
      class="mtab"
      class:active={section === '✨ Assistente IA'}
      on:click={() => { haptic('light'); void navigate('✨ Assistente IA'); }}
    >
      <span class="mtab-ic" aria-hidden="true">✨</span>
      <span>IA</span>
    </button>
    <button
      type="button"
      class="mtab"
      class:active={!['Visão geral', 'Movimentações', '✨ Assistente IA'].includes(section)}
      on:click={() => { haptic('light'); moreDialog?.showModal(); }}
    >
      <span class="mtab-ic" aria-hidden="true">⋯</span>
      <span>Mais</span>
    </button>
  </nav>
{/if}

<!-- Mobile "Mais" Navigation Bottom Sheet -->
<dialog bind:this={moreDialog} use:lightDismiss aria-labelledby="more-sheet-title">
  <div class="dialog-header">
    <div>
      <h2 id="more-sheet-title">Explorar Financeiro</h2>
      <small>Acesse todas as ferramentas e simuladores.</small>
    </div>
    <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" on:click={() => moreDialog.close()}>&times;</button>
  </div>
  <div class="more-grid">
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); wealthTab = 'Dívidas'; void navigate('Patrimônio'); }}>
      <span>🏦</span><b>Empréstimos & Dívidas</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); void navigate('Cartões'); }}>
      <span>💳</span><b>Cartões de crédito</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); void navigate('Contas'); }}>
      <span>🏛</span><b>Contas bancárias</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); void navigate('Planejamento'); }}>
      <span>📅</span><b>Agenda & Metas</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); void navigate('Análises'); }}>
      <span>📊</span><b>Análises & IRPF</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); openBuySimulator(); }}>
      <span>🛍</span><b>Posso comprar?</b>
    </button>
    <button type="button" class="more-tile" on:click={() => { moreDialog.close(); openSalaryRitual(); }}>
      <span>💰</span><b>Ritual do Salário</b>
    </button>
    <a href="/configuracoes" class="more-tile" on:click={() => moreDialog.close()}>
      <span>🔒</span><b>Modo Cofre & Ajustes</b>
    </a>
  </div>
  <div class="more-workspace">
    <small class="more-sublabel">Outras áreas & utilitários</small>
    <div class="more-links">
      <a href="/" on:click={() => moreDialog.close()}>🧾 Novo orçamento</a>
      <a href="/historico" on:click={() => moreDialog.close()}>🗂 Histórico</a>
      <a href="/dashboard" on:click={() => moreDialog.close()}>📈 Painel</a>
      <a href="/catalogo" on:click={() => moreDialog.close()}>📦 Catálogo</a>
      <button type="button" on:click={() => { moreDialog.close(); void downloadBackup(); }}>⬇ Backup JSON</button>
    </div>
  </div>
</dialog>

<style>
  .alert-count { display: inline-grid; place-items: center; min-width: 1.35rem; padding: .1rem .35rem; margin-left: .4rem; border-radius: 99px; font-size: .72rem; background: var(--finance-expense-soft); color: var(--finance-expense); }
  .alert-count.warn { background: var(--finance-warn-soft); color: var(--finance-warn); }
  .invoice-alerts { border: 1px solid var(--line); border-left: 4px solid var(--finance-expense-chart); background: var(--card); border-radius: 14px; padding: 1.2rem; margin-bottom: 1.25rem; }
  .invoice-alerts h2 { font-size: 1rem; }
  .invoice-alerts > p { font-size: .85rem; color: var(--muted); margin: .3rem 0 .8rem; }
  .invoice-alert { display: flex; align-items: center; gap: 1rem; flex-wrap: wrap; border-top: 1px solid var(--line); padding: .85rem 0; }
  .invoice-alert > div { flex: 1; min-width: min(100%, 240px); }

  .finance-app { --card: #fff; --line: #e0e5ed; --soft: #f6f7fb; --muted: #5e6b80; max-width: 100%; overflow-x: clip; }
  .page-heading { padding-bottom: 1.25rem; }
  .month-nav { display: inline-flex; align-items: center; gap: .3rem; }
  .section-nav { display: flex; gap: .3rem; overflow-x: auto; border-bottom: 1px solid var(--line); margin-bottom: 1.25rem; }
  .section-nav button { white-space: nowrap; border: 0; border-radius: 0; padding: .95rem 1rem; background: transparent; color: var(--muted); position: relative; }
  .section-nav button[aria-current=page] { color: #6250c9; }
  .section-nav button[aria-current=page]::after { content: ''; position: absolute; inset: auto 0 0; border-block-end: 3px solid #7560db; }

  .notice { background: var(--soft); border-left: 3px solid #368b70; border-radius: 8px; padding: .9rem 1rem; margin-bottom: 1rem; }
  .error-banner { background: var(--finance-expense-soft); color: var(--finance-expense); border-radius: 10px; padding: .9rem 1rem; margin-bottom: 1rem; display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
  .error-text { color: var(--finance-expense); margin-top: .4rem; }

  .smart-bar { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: .85rem 1rem; margin-bottom: 1.15rem; }
  .smart-form { display: flex; gap: .6rem; flex-wrap: wrap; align-items: center; }
  .smart-form > input[type="text"] { flex: 1; min-width: min(100%, 240px); }
  .ocr-btn { position: relative; overflow: hidden; display: inline-flex; align-items: center; gap: .35rem; padding: .54rem .78rem; border: 1px solid var(--line); border-radius: 9px; background: var(--soft); font-size: .82rem; font-weight: 650; cursor: pointer; }
  .ocr-btn input.sr-only { position: absolute; width: 1px; height: 1px; min-width: 0; padding: 0; margin: -1px; border: 0; overflow: hidden; clip-path: inset(50%); }
  .advanced-box { border: 1px solid var(--line); border-radius: 10px; padding: .65rem .8rem; background: var(--soft); }
  .advanced-box summary { cursor: pointer; font-size: .82rem; font-weight: 700; }
  .advanced-body { display: grid; gap: .7rem; margin-top: .75rem; }
  .choice { display: flex; align-items: center; gap: .5rem; font-weight: 600; font-size: .82rem; }
  .splits-editor { display: grid; gap: .45rem; }
  .split-line { display: grid; grid-template-columns: 1fr 120px auto; gap: .4rem; align-items: center; }
  .split-foot { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
  .smart-preview { margin-top: .85rem; padding-top: .85rem; border-top: 1px solid var(--line); display: flex; align-items: center; justify-content: space-between; gap: .8rem; flex-wrap: wrap; }
  .smart-tags, .smart-actions { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }

  .bridge-banner { background: var(--soft); border: 1px solid var(--line); border-left: 4px solid #4940bb; border-radius: 14px; padding: 1rem 1.2rem; margin-bottom: 1rem; display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
  .bridge-link { font-size: .85rem; font-weight: 700; color: #4940bb; text-decoration: none; }
  .proactive-center { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-left: 4px solid #4940bb; border-radius: 16px; padding: 1rem 1.15rem; margin-bottom: 1rem; display: grid; gap: .75rem; }
  .proactive-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  .proactive-head h3 { font-size: 1rem; font-weight: 750; }
  .proactive-head-actions { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }
  .proactive-list { display: grid; gap: .5rem; }
  .proactive-item { display: flex; align-items: center; gap: .7rem; padding: .65rem .8rem; border-radius: 11px; background: var(--soft, #f6f7fb); border: 1px solid var(--line, #dce1ec); border-left-width: 3px; flex-wrap: wrap; }
  .proactive-item.sev-high { border-left-color: #ef4444; background: var(--finance-expense-soft, #fef2f2); }
  .proactive-item.sev-medium { border-left-color: #f59e0b; background: var(--finance-warn-soft, #fef3c7); }
  .proactive-item.sev-info { border-left-color: #4940bb; }
  .proactive-icon { font-size: 1.05rem; flex-shrink: 0; }
  .proactive-body { flex: 1; min-width: 180px; }
  .proactive-body strong { display: block; font-size: .84rem; line-height: 1.3; }
  .proactive-actions { display: flex; align-items: center; gap: .35rem; flex-shrink: 0; }
  .alert-dismiss { border: 0; background: transparent; color: var(--muted); padding: .2rem .45rem; font-size: 1.15rem; line-height: 1; border-radius: 99px; }
  .alert-dismiss:hover { background: var(--card); color: inherit; }
  .mini { padding: .35rem .65rem; font-size: .78rem; }
  .voice-btn { position: relative; min-width: 44px; font-size: 1.05rem; display: inline-grid; place-items: center; }
  .voice-btn.is-listening { background: #ef4444; border-color: #ef4444; color: white; }
  @media (prefers-reduced-motion: no-preference) {
    .voice-btn.is-listening::after {
      content: '';
      position: absolute;
      inset: -3px;
      border-radius: inherit;
      border: 2px solid #ef4444;
      pointer-events: none;
      animation: voice-ring 1.1s var(--ease-out, ease-out) infinite;
    }
    @keyframes voice-ring {
      from { transform: scale(1); opacity: 0.7; }
      to { transform: scale(1.28); opacity: 0; }
    }
    .metrics > article {
      animation: kpi-stagger 220ms var(--ease-out, ease-out) both;
    }
    .metrics > article:nth-child(1) { animation-delay: 0ms; }
    .metrics > article:nth-child(2) { animation-delay: 40ms; }
    .metrics > article:nth-child(3) { animation-delay: 80ms; }
    .metrics > article:nth-child(4) { animation-delay: 120ms; }
    @keyframes kpi-stagger {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: translateY(0); }
    }
  }
  .daily-strip { margin-top: .85rem; padding: .85rem 1rem; border-radius: 12px; background: var(--soft, #f6f7fb); border: 1px solid var(--line, #dce1ec); border-left: 4px solid #10b981; display: flex; align-items: center; justify-content: space-between; gap: .85rem; flex-wrap: wrap; }
  .daily-strip.status-tight { border-left-color: #f59e0b; }
  .daily-strip.status-over { border-left-color: #ef4444; background: var(--finance-expense-soft, #fef2f2); }
  .daily-metrics { display: flex; align-items: center; gap: 1.4rem; flex-wrap: wrap; }
  .daily-metrics strong { display: block; font-size: 1.2rem; letter-spacing: -.03em; }
  .daily-metrics b { display: block; font-size: 1.02rem; }
  .daily-actions { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }
  .buy-verdict { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; padding: .8rem .95rem; border-radius: 12px; border: 1px solid var(--line); }
  .buy-verdict.v-go { background: var(--finance-income-soft); border-color: var(--finance-income); }
  .buy-verdict.v-caution { background: var(--finance-warn-soft); border-color: #f59e0b; }
  .buy-verdict.v-stop { background: var(--finance-expense-soft); border-color: var(--finance-expense); }
  .buy-verdict-num { text-align: right; }
  .buy-verdict-num b { font-size: 1.15rem; }
  .sim-cards { margin-top: .15rem; }
  .sim-metric { padding: .7rem .8rem; border-radius: 10px; background: var(--soft); border: 1px solid var(--line); }
  .sim-metric strong { display: block; font-size: .98rem; margin: .15rem 0; }
  .envelopes-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 160px), 1fr)); gap: .55rem; }
  .env-card { padding: .65rem .75rem; border-radius: 10px; background: var(--soft); border: 1px solid var(--line); }
  .env-card.accent { border-left: 3px solid #4940bb; }
  .env-card b { display: block; font-size: 1rem; margin: .15rem 0; }
  .ritual-checks { display: grid; gap: .4rem; padding: .7rem .85rem; background: var(--soft); border-radius: 10px; border: 1px solid var(--line); }
  .ritual-checks .choice { display: flex; align-items: center; gap: .5rem; font-weight: 600; font-size: .82rem; cursor: pointer; }

  .budget-alerts { display: flex; gap: .6rem; flex-wrap: wrap; margin-bottom: 1rem; }
  .budget-pill { display: flex; align-items: center; gap: .75rem; background: var(--finance-warn-soft); color: var(--finance-warn); border-color: var(--finance-warn); font-size: .8rem; }
  .budget-pill.over { background: var(--finance-expense-soft); color: var(--finance-expense); border-color: var(--finance-expense); }

  .basis-bar { display: flex; align-items: center; justify-content: flex-end; gap: .6rem; margin-bottom: .5rem; flex-wrap: wrap; }
  .segmented { display: inline-flex; gap: .25rem; background: var(--soft); padding: .2rem; border-radius: 10px; border: 1px solid var(--line); }
  .segmented button { border: 0; background: transparent; padding: .35rem .7rem; font-size: .78rem; }
  .segmented button[aria-pressed=true] { background: var(--card); color: #4940bb; box-shadow: 0 1px 2px #0001; }

  .welcome { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; padding: 1.5rem; background: var(--soft); border-radius: 16px; margin-bottom: 1rem; }
  .welcome p { max-width: 38rem; margin-top: .5rem; color: var(--muted); }
  .networth-line { margin-top: .25rem; opacity: .95; }

  .free-cash { margin-top: 1rem; }
  .free-total { font-size: clamp(1.35rem, 2.2vw, 1.85rem); letter-spacing: -.04em; }
  .formula-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 155px), 1fr)); gap: .75rem; margin-top: 1rem; padding-top: .9rem; border-top: 1px solid var(--line); }
  .formula-grid b { font-size: .98rem; }

  .quick-actions { display: grid; grid-template-columns: repeat(4, 1fr); gap: .75rem; margin: 1.25rem 0; }
  .quick-actions button { display: flex; align-items: center; gap: .75rem; padding: .95rem; text-align: left; }
  .quick-actions span { display: grid; place-items: center; border-radius: 10px; background: var(--soft); width: 2rem; height: 2rem; font-size: 1.15rem; }

  .fixed-var-box { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid var(--line); }
  .donut-layout { display: grid; grid-template-columns: 145px 1fr; gap: 1rem; align-items: center; margin-top: .9rem; }
  .donut { width: 140px; height: 140px; }
  .donut-label { font-size: 10px; fill: var(--muted); }
  .donut-val { font-size: 13px; font-weight: 800; fill: currentColor; }
  .cat-list { display: grid; gap: .35rem; min-width: 0; }
  .cat-row { display: flex; align-items: center; justify-content: space-between; gap: .5rem; border: 0; background: transparent; padding: .42rem .5rem; border-radius: 8px; text-align: left; width: 100%; }
  .cat-row:hover { background: var(--soft); }
  .cat-name { display: inline-flex; align-items: center; gap: .45rem; font-size: .83rem; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .cat-name small { display: inline; }
  .dot { width: 9px; height: 9px; border-radius: 99px; flex-shrink: 0; }
  .cat-right { display: flex; align-items: baseline; gap: .45rem; flex-shrink: 0; font-size: .82rem; }
  .delta { display: inline; font-size: .72rem; font-weight: 700; }

  .bottom-grid { display: grid; gap: 1rem; margin-top: 1rem; }
  .due-row { display: flex; align-items: center; justify-content: space-between; gap: 1rem; width: 100%; text-align: left; border: 0; border-top: 1px solid var(--line); border-radius: 0; padding: .95rem 0; background: transparent; }
  .upcoming .head { margin-bottom: .75rem; }
  .goal-mini { margin-top: .85rem; }
  .goal-bar { background: #4940bb !important; }

  /* Statement styles */
  .range-pills { display: flex; gap: .35rem; flex-wrap: wrap; margin-top: 1rem; }
  .range-pills button { padding: .4rem .7rem; font-size: .78rem; }
  .range-pills button[aria-pressed=true] { background: #4940bb; color: white; border-color: #4940bb; }
  .custom-dates { display: flex; gap: .75rem; flex-wrap: wrap; margin-top: .75rem; }
  .statement-summary { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; background: var(--soft); border-radius: 12px; padding: .85rem 1rem; margin-bottom: 1rem; }
  .bulk-bar { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; background: var(--soft); border: 1px solid #4940bb; border-radius: 12px; padding: .75rem 1rem; margin-bottom: 1rem; }
  .bulk-bar input, .bulk-bar select { padding: .4rem .6rem; font-size: .8rem; }
  .day-group { margin-top: .75rem; }
  .day-header { display: flex; align-items: center; justify-content: space-between; padding: .45rem .65rem; background: var(--soft); border-radius: 8px; font-size: .8rem; }
  .row-left, .row-right, .row-title { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; }
  .row-left { flex: 1; min-width: min(100%, 260px); align-items: flex-start; }
  .row-left input[type=checkbox] { margin-top: .3rem; width: 16px; height: 16px; accent-color: #4940bb; }
  .link-btn { border: 0; background: transparent; text-align: left; padding: .1rem 0; font-size: .95rem; font-weight: 700; display: inline-flex; align-items: center; gap: .4rem; }
  .pill { display: inline-block; font-size: .7rem; font-weight: 700; padding: .1rem .45rem; border-radius: 99px; background: var(--soft); color: var(--muted); }
  .scope-pro { background: #ede9fe; color: #5b21b6; }
  .mini { padding: .3rem .55rem; font-size: .76rem; }
  .danger-ghost { color: var(--finance-expense); }

  .two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .7rem; }
  .two-col-wide { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr); gap: .7rem; }
  .three-col { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .7rem; }
  .dialog-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .75rem; flex-wrap: nowrap; }
  .kind-pills { display: inline-flex; gap: .3rem; background: var(--soft); padding: .22rem; border-radius: 10px; border: 1px solid var(--line); }
  .kind-pill { border: 0; background: transparent; padding: .35rem .7rem; font-size: .78rem; border-radius: 7px; color: var(--muted); }
  .kind-pill[aria-pressed=true].is-income { background: var(--finance-income-soft); color: var(--finance-income); }
  .kind-pill[aria-pressed=true].is-expense { background: var(--finance-expense-soft); color: var(--finance-expense); }
  .preview-row { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  .dialog-footer { padding-top: .7rem; border-top: 1px solid var(--line); margin-top: .2rem; }
  .actions-right { display: flex; gap: .6rem; margin-left: auto; }

  :global(html.dark) .finance-app { --card: #172032; --line: #354158; --soft: #202b40; --muted: #b6c3d9; }
  :global(html.dark) .bridge-link { color: #a5b4fc; }
  :global(html.dark) .scope-pro { background: #312e81; color: #e0e7ff; }
  :global(html.dark) .segmented button[aria-pressed=true] { color: #c7d2fe; }

  button.danger { background: #a42137; color: white; border-color: #a42137; }
  .head, .actions, .split, .row, .legend { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  h1 { font-size: clamp(2rem, 4vw, 2.8rem); font-weight: 800; letter-spacing: -.055em; line-height: 1.15; }
  h2 { font-weight: 750; font-size: 1.25rem; letter-spacing: -.035em; }
  .over { color: #616697; font-size: .68rem; font-weight: 750; text-transform: uppercase; letter-spacing: .13em; margin-bottom: .35rem; }
  .metrics, .analysis-grid, .filters { display: grid; gap: 1rem; margin-top: 1rem; }
  .metrics { grid-template-columns: repeat(auto-fit, minmax(min(100%, 215px), 1fr)); }
  .metrics article, .panel, dialog { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.5rem); }
  .metrics article { display: grid; gap: .55rem; align-content: space-between; min-height: 145px; }
  .metrics p { font-weight: 650; font-size: .9rem; }
  .metrics strong { font-size: clamp(1.35rem, 2.2vw, 1.9rem); letter-spacing: -.05em; }
  .metrics .balance { background: linear-gradient(120deg, #272557, #463da1); color: white; border: 0; }
  .balance small { color: #dbdafa; }
  small { display: block; color: var(--muted, #56647c); font-size: .78rem; }
  .panel { margin-top: 1rem; min-width: 0; }
  .analysis-grid .panel, .bottom-grid .panel { margin: 0; }
  .income-icon, .expense-icon, .purple { display: inline-grid; place-items: center; width: 1.6rem; height: 1.6rem; border-radius: .6rem; font-style: normal; margin-right: .25rem; }
  .income-icon { background: var(--finance-income-soft); color: var(--finance-income); }
  .expense-icon { background: var(--finance-expense-soft); color: var(--finance-expense); }
  .purple { background: #ece8ff; color: #523b91; }
  button, input:not(.sr-only), select { background: var(--card, #fff); color: inherit; border: 1px solid var(--line, #cbd3df); border-radius: 9px; padding: .54rem .78rem; font-size: .84rem; }
  button { font-weight: 650; cursor: pointer; }
  button:hover:not(:disabled), button[aria-pressed=true] { border-color: #7771d9; }
  button:disabled { opacity: .48; cursor: not-allowed; }
  .primary { background: #4940bb; color: white; border-color: #4940bb; }
  .chart { display: flex; height: 132px; gap: 6px; margin: 1rem 0 .5rem; background: repeating-linear-gradient(to top, transparent 0 31px, var(--line, #e5e8ef) 32px); }
  .column { display: flex; flex: 1; min-width: 0; flex-direction: column; align-items: center; background: transparent; padding: 0; border: 1px solid transparent; }
  .column b { font-size: .72rem; }
  .bars { display: flex; align-items: flex-end; justify-content: center; flex: 1; width: 100%; gap: 3px; }
  .bars i { width: 23%; max-width: 16px; background: var(--finance-income-chart); border-radius: 4px 4px 0 0; }
  .bars i + i { background: var(--finance-expense-chart); }
  .legend { font-size: .75rem; }
  .legend span:first-child { color: var(--finance-income); }
  .legend span + span { color: var(--finance-expense); }
  .split { margin-top: .85rem; }
  .track { height: 8px; background: var(--line, #edf0f5); border-radius: 8px; margin-top: .45rem; overflow: hidden; }
  .track i { display: block; background: var(--finance-expense-chart); height: 100%; }
  .track .variable { background: var(--finance-expense-chart); opacity: .55; }
  .filters { grid-template-columns: repeat(auto-fit, minmax(min(100%, 165px), 1fr)); margin-bottom: 1rem; }
  .empty, .preview { background: var(--soft, #f5f6fa); padding: 1rem; border-radius: 10px; font-size: .88rem; }
  .empty button { margin-left: .5rem; }
  .row { border-top: 1px solid var(--line, #e3e6ee); padding: .8rem .35rem; overflow-wrap: anywhere; }
  dialog { width: min(94vw, 480px); max-height: 92vh; margin: auto; color: inherit; }
  dialog.wide { width: min(95vw, 760px); }
  dialog:modal { overscroll-behavior: contain; }
  dialog::backdrop { overflow: hidden; overscroll-behavior: contain; }
  fieldset, label:not(.ocr-btn):not(.choice):not(.sr-only) { display: grid; gap: .32rem; min-width: 0; }
  fieldset { gap: .68rem; margin-top: .85rem; border: 0; padding: 0; }
  label { font-size: .82rem; font-weight: 650; }
  :global(html.dark) .over { color: #b9b8ed; }
  @media (min-width: 900px) {
    .analysis-grid { grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); }
    .bottom-grid { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); }
  }
  .mobile-section-pill { display: none; }
  .mobile-action-rail { display: none; }
  .kpi-net-head { display: grid; gap: .2rem; }
  .more-workspace { margin-top: .85rem; padding-top: .75rem; border-top: 1px solid var(--line, #dce1ec); }
  .more-sublabel { font-size: .7rem; font-weight: 750; text-transform: uppercase; letter-spacing: .08em; margin-bottom: .45rem; }
  .more-links { display: flex; flex-wrap: wrap; gap: .4rem; }
  .more-links a, .more-links button {
    display: inline-flex;
    align-items: center;
    gap: .3rem;
    padding: .42rem .68rem;
    border-radius: 999px;
    border: 1px solid var(--line, #dce1ec);
    background: var(--soft, #f6f7fb);
    color: inherit;
    text-decoration: none;
    font-size: .76rem;
    font-weight: 650;
  }

  @media (max-width: 640px) {
    .heading-title, .desktop-only, .section-nav, .basis-bar, .quick-actions { display: none !important; }
    .page-heading { padding-bottom: .55rem; }
    .page-heading.is-assistant { display: none; }
    .page-heading .actions {
      width: 100%;
      flex-wrap: nowrap;
      gap: .4rem;
      justify-content: space-between;
    }
    .month-nav {
      flex: 1;
      min-width: 0;
      display: grid;
      grid-template-columns: 36px 1fr 36px;
      gap: 0;
      padding: .15rem;
      border-radius: 999px;
      background: var(--card, #fff);
      border: 1px solid var(--line, #dce1ec);
    }
    .month-nav button {
      border: 0;
      background: transparent;
      padding: .3rem 0;
      font-size: 1.05rem;
      border-radius: 999px;
    }
    .month-nav input[type="month"] {
      border: 0;
      background: transparent;
      padding: .32rem .2rem;
      text-align: center;
      font-size: .82rem;
      font-weight: 700;
      min-width: 0;
    }
    .hide-btn, .refresh-btn {
      width: 38px;
      height: 38px;
      padding: 0;
      display: grid;
      place-items: center;
      border-radius: 999px;
      flex-shrink: 0;
    }

    .mobile-section-pill {
      display: flex;
      align-items: center;
      gap: .65rem;
      margin-bottom: .65rem;
    }
    .mobile-section-pill strong {
      font-size: 1rem;
      font-weight: 800;
      letter-spacing: -.025em;
    }
    .back-chip {
      padding: .32rem .72rem;
      border-radius: 999px;
      font-size: .78rem;
      font-weight: 700;
      background: var(--soft, #f6f7fb);
    }

    .smart-bar {
      padding: .6rem .7rem;
      border-radius: 16px;
      margin-bottom: .75rem;
    }
    .smart-form { gap: .4rem; }
    .smart-form > input[type="text"] {
      font-size: .84rem;
      padding: .55rem .75rem;
      border-radius: 12px;
    }
    .smart-form > button.primary, .ocr-btn {
      padding: .48rem .65rem;
      font-size: .76rem;
      border-radius: 10px;
    }

    .metrics {
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: .6rem;
      margin-top: .35rem;
    }
    .metrics article {
      border-radius: 20px;
      padding: .9rem .95rem;
      min-height: 98px;
      gap: .35rem;
    }
    .metrics .balance {
      grid-column: 1 / -1;
      min-height: 132px;
      padding: 1.15rem 1.15rem;
      border-radius: 24px;
      background: linear-gradient(135deg, #1d1b4b 0%, #3730a3 58%, #0f766e 130%);
      box-shadow: 0 14px 30px -14px rgba(55, 48, 163, 0.55);
    }
    .metrics .balance strong {
      font-size: 1.95rem;
      line-height: 1.1;
    }
    .metrics .kpi-in strong, .metrics .kpi-out strong {
      font-size: 1.18rem;
    }
    .metrics .kpi-in small, .metrics .kpi-out small {
      font-size: .7rem;
      line-height: 1.25;
    }
    .metrics .kpi-net {
      grid-column: 1 / -1;
      min-height: auto;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: .75rem;
      padding: .78rem 1rem;
      border-radius: 16px;
    }
    .metrics .kpi-net strong {
      font-size: 1.12rem;
      flex-shrink: 0;
    }

    .mobile-action-rail {
      display: flex;
      gap: .65rem;
      overflow-x: auto;
      padding: .85rem .15rem .35rem;
      margin-inline: -.15rem;
      scrollbar-width: none;
    }
    .mobile-action-rail::-webkit-scrollbar { display: none; }
    .rail-btn {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: .35rem;
      border: 0;
      background: transparent;
      padding: 0;
      min-width: 60px;
      flex-shrink: 0;
    }
    .rail-btn small {
      font-size: .7rem;
      font-weight: 700;
      color: var(--muted, #5e6b80);
    }
    .rail-circle {
      width: 52px;
      height: 52px;
      border-radius: 999px;
      display: grid;
      place-items: center;
      font-size: 1.2rem;
      background: var(--card, #fff);
      border: 1px solid var(--line, #dce1ec);
      box-shadow: 0 4px 12px -6px rgba(15, 23, 42, 0.14);
      transition: transform 140ms ease;
    }
    .rail-btn:active .rail-circle { transform: scale(0.92); }
    .rail-circle.is-expense { background: var(--finance-expense-soft); color: var(--finance-expense); border-color: transparent; }
    .rail-circle.is-income { background: var(--finance-income-soft); color: var(--finance-income); border-color: transparent; }
    .rail-circle.is-ai { background: linear-gradient(135deg, #4f46e5, #0ea5e9); color: #fff; border: 0; }
    .rail-circle.is-live { background: #ef4444; color: #fff; border-color: #ef4444; }

    .panel {
      border-radius: 20px;
      padding: .95rem;
      margin-top: .75rem;
    }
    .donut-layout { grid-template-columns: 1fr; justify-items: center; }
    .cat-list { width: 100%; }
    .two-col, .two-col-wide, .three-col { grid-template-columns: 1fr; }
    .mobile-tabbar { display: grid; }
    .finance-app { padding-bottom: calc(5.4rem + env(safe-area-inset-bottom, 0px)); }
  }

  /* Skeleton Shimmer Loader */
  .skeleton-shell { display: grid; gap: 1rem; margin-top: .5rem; }
  .skeleton-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: .85rem; }
  .sk-two { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); gap: 1rem; }
  .sk-card, .sk-wide, .sk-tall {
    border-radius: 16px;
    background: linear-gradient(90deg, var(--soft, #eef1f6) 25%, var(--line, #e2e8f0) 50%, var(--soft, #eef1f6) 75%);
    background-size: 220% 100%;
    animation: sk-shimmer 1.35s linear infinite;
  }
  .sk-card { height: 118px; }
  .sk-hero { opacity: .88; }
  .sk-wide { height: 145px; }
  .sk-tall { height: 220px; }
  @keyframes sk-shimmer {
    from { background-position: 200% 0; }
    to { background-position: -20% 0; }
  }
  @media (prefers-reduced-motion: reduce) {
    .sk-card, .sk-wide, .sk-tall { animation: none; }
  }

  /* Pull-to-Refresh Indicator */
  .ptr-indicator {
    display: inline-flex;
    align-items: center;
    gap: .45rem;
    margin: 0 auto .65rem;
    padding: .42rem .9rem;
    border-radius: 999px;
    background: var(--card, #fff);
    border: 1px solid var(--line, #dce1ec);
    box-shadow: 0 8px 20px -6px rgba(15, 23, 42, 0.16);
    font-size: .78rem;
    font-weight: 700;
    color: var(--muted, #5e6b80);
    width: fit-content;
  }
  .ptr-spinner { display: inline-block; font-size: .95rem; }
  .ptr-spinner.spinning { animation: ptr-spin .75s linear infinite; }
  @keyframes ptr-spin { to { transform: rotate(360deg); } }

  /* Native Mobile Bottom Tab Bar */
  .mobile-tabbar {
    display: none;
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 60;
    grid-template-columns: repeat(5, 1fr);
    align-items: center;
    padding: .4rem .5rem calc(.45rem + env(safe-area-inset-bottom, 0px));
    background: rgba(255, 255, 255, 0.86);
    backdrop-filter: blur(20px) saturate(180%);
    border-top: 1px solid var(--line, #e0e5ed);
    box-shadow: 0 -8px 24px -10px rgba(15, 23, 42, 0.14);
  }
  :global(html.dark) .mobile-tabbar {
    background: rgba(15, 23, 42, 0.88);
    border-top-color: var(--line, #354158);
  }
  @media (prefers-reduced-transparency: reduce) {
    .mobile-tabbar {
      backdrop-filter: none;
      background: var(--card, #ffffff);
    }
  }
  .mtab {
    display: grid;
    justify-items: center;
    gap: .15rem;
    border: 0;
    background: transparent;
    padding: .3rem .2rem;
    font-size: .68rem;
    font-weight: 700;
    color: var(--muted, #5e6b80);
    border-radius: 10px;
  }
  .mtab.active {
    color: #4f46e5;
  }
  :global(html.dark) .mtab.active {
    color: #a5b4fc;
  }
  .mtab-ic {
    font-size: 1.15rem;
    line-height: 1.1;
  }
  .mtab-plus {
    justify-self: center;
    width: 48px;
    height: 48px;
    margin-top: -14px;
    padding: 0;
    display: grid;
    place-items: center;
    border: 0;
    border-radius: 999px;
    background: linear-gradient(135deg, #4f46e5, #6366f1);
    color: #ffffff;
    font-size: 1.45rem;
    font-weight: 700;
    line-height: 1;
    box-shadow: 0 10px 24px -6px rgba(79, 70, 229, 0.58);
  }

  /* "Mais" Bottom Sheet Grid */
  .more-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: .6rem;
    margin-top: .9rem;
  }
  .more-tile {
    display: flex;
    align-items: center;
    gap: .55rem;
    padding: .75rem .8rem;
    border-radius: 12px;
    border: 1px solid var(--line, #dce1ec);
    background: var(--soft, #f6f7fb);
    color: inherit;
    text-decoration: none;
    text-align: left;
    font-size: .82rem;
    font-weight: 650;
  }
  .more-tile span { font-size: 1.15rem; }
</style>
