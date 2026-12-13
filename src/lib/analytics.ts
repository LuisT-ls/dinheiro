import type {
  BankAccount,
  CardInvoice,
  CardPurchase,
  CategoryBudget,
  CreditCard,
  Currency,
  DebtItem,
  Investment,
  LedgerEntry,
  PlanSeries,
  TaxCategory,
} from './api';
import {
  DEFAULT_FX_RATES,
  expandEntryCategoryAmounts,
  monthLabel,
  personalExpenseAmount,
  shiftIsoMonth,
  toBrlCents,
} from './finance';

const SANKEY_COLORS = [
  '#4f46e5', '#0ea5e9', '#10b981', '#f59e0b', '#ec4899',
  '#8b5cf6', '#14b8a6', '#f97316', '#ef4444', '#64748b',
];

// ---- 1. Sankey Cash Flow ----

export interface SankeyNode {
  id: string;
  label: string;
  amount: number;
  color: string;
  x: number;
  y: number;
  h: number;
  side: 'left' | 'center' | 'right';
}

export interface SankeyLink {
  path: string;
  color: string;
  amount: number;
  label: string;
}

export function buildSankey(items: LedgerEntry[]) {
  const incMap = new Map<string, number>();
  const expMap = new Map<string, number>();

  for (const e of items) {
    if (e.invoice || e.kind === 'transferência') continue;
    if (e.kind === 'entrada') {
      const cat = e.category || 'Outras entradas';
      incMap.set(cat, (incMap.get(cat) ?? 0) + e.amount);
    } else {
      for (const s of expandEntryCategoryAmounts(e)) {
        expMap.set(s.category, (expMap.get(s.category) ?? 0) + s.amount);
      }
    }
  }

  const totalIncome = [...incMap.values()].reduce((a, b) => a + b, 0);
  const totalExpenses = [...expMap.values()].reduce((a, b) => a + b, 0);
  const savings = Math.max(0, totalIncome - totalExpenses);
  const deficit = Math.max(0, totalExpenses - totalIncome);
  const totalFlow = Math.max(totalIncome, totalExpenses);

  if (totalFlow <= 0) {
    return { nodes: [] as SankeyNode[], links: [] as SankeyLink[], totalIncome: 0, totalExpenses: 0, savings: 0, deficit: 0, height: 280 };
  }

  const leftRaw = [...incMap.entries()].sort((a, b) => b[1] - a[1]).slice(0, 7);
  if (deficit > 0) leftRaw.push(['Uso de reserva / Crédito', deficit]);

  const rightSorted = [...expMap.entries()].sort((a, b) => b[1] - a[1]);
  const rightRaw: [string, number][] = rightSorted.slice(0, 7);
  const otherExp = rightSorted.slice(7).reduce((s, [, v]) => s + v, 0);
  if (otherExp > 0) rightRaw.push(['Outras categorias', otherExp]);
  if (savings > 0) rightRaw.unshift(['Economia / Sobra', savings]);

  const width = 760;
  const padY = 20;
  const gap = 10;
  const maxNodes = Math.max(leftRaw.length, rightRaw.length, 2);
  const usableH = Math.max(240, maxNodes * 34);
  const height = usableH + padY * 2;
  const scale = (usableH - gap * Math.max(0, maxNodes - 1)) / totalFlow;

  const nodes: SankeyNode[] = [];
  const links: SankeyLink[] = [];

  const centerX = width / 2 - 8;
  const centerH = Math.max(18, totalFlow * scale);
  const centerY = (height - centerH) / 2;
  nodes.push({
    id: 'center',
    label: 'Fluxo total',
    amount: totalFlow,
    color: '#4940bb',
    x: centerX,
    y: centerY,
    h: centerH,
    side: 'center',
  });

  const leftX = 165;
  const leftTotalH = leftRaw.reduce((s, [, v]) => s + Math.max(10, v * scale), 0) + gap * Math.max(0, leftRaw.length - 1);
  let ly = Math.max(padY, (height - leftTotalH) / 2);
  let cLeftOffset = centerY;

  leftRaw.forEach(([label, amount], idx) => {
    const h = Math.max(10, amount * scale);
    const ch = (amount / totalFlow) * centerH;
    const color = label === 'Uso de reserva / Crédito' ? '#ef4444' : '#2563eb';
    nodes.push({ id: `l-${idx}`, label, amount, color, x: leftX, y: ly, h, side: 'left' });
    const x0 = leftX + 14;
    const x1 = centerX;
    const xm = (x0 + x1) / 2;
    const path = `M ${x0} ${ly} C ${xm} ${ly}, ${xm} ${cLeftOffset}, ${x1} ${cLeftOffset} L ${x1} ${cLeftOffset + ch} C ${xm} ${cLeftOffset + ch}, ${xm} ${ly + h}, ${x0} ${ly + h} Z`;
    links.push({ path, color, amount, label });
    ly += h + gap;
    cLeftOffset += ch;
  });

  const rightX = width - 179;
  const rightTotalH = rightRaw.reduce((s, [, v]) => s + Math.max(10, v * scale), 0) + gap * Math.max(0, rightRaw.length - 1);
  let ry = Math.max(padY, (height - rightTotalH) / 2);
  let cRightOffset = centerY;

  rightRaw.forEach(([label, amount], idx) => {
    const h = Math.max(10, amount * scale);
    const ch = (amount / totalFlow) * centerH;
    const color = label === 'Economia / Sobra' ? '#10b981' : SANKEY_COLORS[idx % SANKEY_COLORS.length];
    nodes.push({ id: `r-${idx}`, label, amount, color, x: rightX, y: ry, h, side: 'right' });
    const x0 = centerX + 16;
    const x1 = rightX;
    const xm = (x0 + x1) / 2;
    const path = `M ${x0} ${cRightOffset} C ${xm} ${cRightOffset}, ${xm} ${ry}, ${x1} ${ry} L ${x1} ${ry + h} C ${xm} ${ry + h}, ${xm} ${cRightOffset + ch}, ${x0} ${cRightOffset + ch} Z`;
    links.push({ path, color, amount, label });
    ry += h + gap;
    cRightOffset += ch;
  });

  return { nodes, links, totalIncome, totalExpenses, savings, deficit, height, width };
}

// ---- 2. Net Worth History (12 months) ----

export interface NetWorthPoint {
  month: string;
  label: string;
  assets: number;
  liabilities: number;
  netWorth: number;
}

export function buildNetWorthHistory(params: {
  accounts: BankAccount[];
  entries: LedgerEntry[];
  invoices: CardInvoice[];
  investments: Investment[];
  debts: DebtItem[];
  endMonth: string;
  fxRates?: Record<Currency, number>;
}): NetWorthPoint[] {
  const { accounts, entries, invoices, investments, debts, endMonth, fxRates = DEFAULT_FX_RATES } = params;
  const months = Array.from({ length: 12 }, (_, i) => shiftIsoMonth(endMonth, i - 11));
  const active = accounts.filter((a) => !a.archived);
  const investedTotal = investments.reduce(
    (s, inv) => s + toBrlCents(Math.round(inv.quantity * inv.current_price), inv.currency, fxRates),
    0,
  );
  const currentDebts = debts.reduce((s, d) => s + d.balance, 0);

  return months.map((m) => {
    const endDate = `${m}-31`;
    let cashTotal = 0;
    for (const acc of active) {
      let bal = acc.opening;
      for (const e of entries) {
        if (e.day > endDate) continue;
        if (e.account === acc.id) bal += e.kind === 'entrada' ? e.amount : -e.amount;
        if (e.kind === 'transferência' && e.destination === acc.id) bal += e.amount;
      }
      cashTotal += toBrlCents(bal, acc.currency, fxRates);
    }
    // Open invoices as of end of month m: created/closing <= m and not paid before end of m
    const openInv = invoices
      .filter((inv) => inv.closing.slice(0, 7) <= m && (!inv.paid || inv.paid > endDate))
      .reduce((s, inv) => s + inv.amount, 0);

    const assets = cashTotal + investedTotal;
    const liabilities = openInv + currentDebts;
    return {
      month: m,
      label: monthLabel(m),
      assets,
      liabilities,
      netWorth: assets - liabilities,
    };
  });
}

// ---- 3. Daily Cash-Flow Projection (30 / 90 / 365 days) & Runway ----

export interface ProjectionPoint {
  day: string;
  balance: number;
  delta: number;
  events: string[];
}

export function buildDailyProjection(
  startLiquidBalance: number,
  plans: PlanSeries[],
  invoices: CardInvoice[],
  cards: CreditCard[],
  today: string,
  horizonDays: number,
) {
  const [ty, tm, td] = today.split('-').map(Number);
  const cardNames = new Map(cards.map((c) => [c.id, c.name]));
  const eventsByDay = new Map<string, { delta: number; labels: string[] }>();

  const pushEvent = (day: string, delta: number, label: string) => {
    const bucket = eventsByDay.get(day) ?? { delta: 0, labels: [] };
    bucket.delta += delta;
    bucket.labels.push(label);
    eventsByDay.set(day, bucket);
  };

  for (const series of plans) {
    for (const row of series.rows) {
      if (row.settled || row.method === 'credit') continue;
      const targetDay = row.day < today ? today : row.day;
      pushEvent(targetDay, row.kind === 'entrada' ? row.amount : -row.amount, row.description);
    }
  }
  for (const inv of invoices) {
    if (inv.paid) continue;
    const targetDay = inv.due < today ? today : inv.due;
    pushEvent(targetDay, -inv.amount, `Fatura ${cardNames.get(inv.card) || 'Cartão'}`);
  }

  let running = startLiquidBalance;
  let minPoint: ProjectionPoint | null = null;
  let firstNegativeDay: string | null = null;
  const points: ProjectionPoint[] = [];

  for (let i = 0; i <= horizonDays; i++) {
    const dt = new Date(ty, tm - 1, td + i);
    const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
    const bucket = eventsByDay.get(iso);
    const delta = bucket?.delta ?? 0;
    running += delta;
    const pt: ProjectionPoint = { day: iso, balance: running, delta, events: bucket?.labels ?? [] };
    points.push(pt);
    if (!minPoint || pt.balance < minPoint.balance) minPoint = pt;
    if (firstNegativeDay === null && pt.balance < 0) firstNegativeDay = iso;
  }

  return {
    points,
    minPoint: minPoint ?? { day: today, balance: startLiquidBalance, delta: 0, events: [] },
    endBalance: running,
    firstNegativeDay,
  };
}

export function computeRunway(liquidPlusReserve: number, activity: LedgerEntry[], today: string) {
  const m0 = today.slice(0, 7);
  const recentMonths = [shiftIsoMonth(m0, -2), shiftIsoMonth(m0, -1), m0];
  let totalBurn = 0;
  let activeMonths = 0;
  for (const m of recentMonths) {
    const spent = activity
      .filter((e) => !e.invoice && (e.kind === 'fixo' || e.kind === 'variável') && e.day.startsWith(m))
      .reduce((s, e) => s + personalExpenseAmount(e), 0);
    if (spent > 0) {
      totalBurn += spent;
      activeMonths += 1;
    }
  }
  const avgMonthlyBurn = activeMonths > 0 ? Math.round(totalBurn / activeMonths) : 0;
  const months = avgMonthlyBurn > 0 ? Math.max(0, liquidPlusReserve / avgMonthlyBurn) : null;
  return { avgMonthlyBurn, months };
}

// ---- 4. Subscription & Recurring Detector ----

export interface DetectedSubscription {
  key: string;
  name: string;
  category: string;
  count: number;
  lastAmount: number;
  previousAmount: number;
  annualized: number;
  lastDay: string;
  priceHikePct: number | null;
}

export function detectSubscriptions(entries: LedgerEntry[], purchases: CardPurchase[]): DetectedSubscription[] {
  const all = [
    ...entries.filter((e) => !e.invoice && (e.kind === 'fixo' || e.kind === 'variável')),
    ...purchases.map((p) => ({ ...p, account: p.card })),
  ];

  const groups = new Map<string, LedgerEntry[]>();
  for (const item of all) {
    const base = (item.merchant || item.description)
      .toLocaleLowerCase('pt-BR')
      .replace(/\d+\/\d+/g, '')
      .replace(/[^a-zà-ÿ\s]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .split(' ')
      .slice(0, 3)
      .join(' ');
    if (base.length < 3) continue;
    const list = groups.get(base) ?? [];
    list.push(item);
    groups.set(base, list);
  }

  const found: DetectedSubscription[] = [];
  for (const [key, list] of groups.entries()) {
    // Group distinct months
    const sorted = [...list].sort((a, b) => a.day.localeCompare(b.day));
    const distinctMonths = new Set(sorted.map((x) => x.day.slice(0, 7)));
    const isSubCategory = sorted.some((x) => (x.category || '').toLocaleLowerCase('pt-BR').includes('assinatura'));
    if (distinctMonths.size < 2 && !isSubCategory) continue;

    // Check if charges are roughly consistent (max <= 2.2x min) or flagged as Assinaturas/fixo
    const amounts = sorted.map((x) => x.amount);
    const minAmt = Math.min(...amounts);
    const maxAmt = Math.max(...amounts);
    const looksRecurring = isSubCategory || sorted.every((x) => x.kind === 'fixo') || (distinctMonths.size >= 2 && maxAmt <= minAmt * 1.6);
    if (!looksRecurring) continue;

    const latest = sorted[sorted.length - 1];
    const prev = sorted.length >= 2 ? sorted[sorted.length - 2] : latest;
    const priceHikePct =
      sorted.length >= 2 && prev.amount > 0 && latest.amount > prev.amount
        ? Math.round(((latest.amount - prev.amount) / prev.amount) * 100)
        : null;

    found.push({
      key,
      name: latest.merchant || latest.description,
      category: latest.category || 'Assinaturas',
      count: distinctMonths.size,
      lastAmount: latest.amount,
      previousAmount: prev.amount,
      annualized: latest.amount * 12,
      lastDay: latest.day,
      priceHikePct,
    });
  }

  return found.sort((a, b) => b.lastAmount - a.lastAmount);
}

// ---- 5. Monthly Visual Calendar ----

export interface CalendarCell {
  iso: string;
  dayNumber: number;
  inMonth: boolean;
  income: number;
  expense: number;
  items: { label: string; amount: number; flow: 'income' | 'expense'; status: string }[];
}

export function buildMonthlyCalendar(
  period: string,
  entries: LedgerEntry[],
  plans: PlanSeries[],
  invoices: CardInvoice[],
  cards: CreditCard[],
): CalendarCell[] {
  const [y, m] = period.split('-').map(Number);
  const firstDow = new Date(y, m - 1, 1).getDay(); // 0=Sun
  const daysInMonth = new Date(y, m, 0).getDate();
  const cardNames = new Map(cards.map((c) => [c.id, c.name]));

  const byDay = new Map<string, CalendarCell>();
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    byDay.set(iso, { iso, dayNumber: d, inMonth: true, income: 0, expense: 0, items: [] });
  }

  for (const e of entries) {
    if (e.invoice || e.kind === 'transferência') continue;
    const cell = byDay.get(e.day);
    if (!cell) continue;
    const flow = e.kind === 'entrada' ? 'income' : 'expense';
    if (flow === 'income') cell.income += e.amount;
    else cell.expense += e.amount;
    cell.items.push({ label: e.description, amount: e.amount, flow, status: 'Realizado' });
  }

  for (const s of plans) {
    for (const r of s.rows) {
      if (r.settled) continue;
      const cell = byDay.get(r.day);
      if (!cell) continue;
      const flow = r.kind === 'entrada' ? 'income' : 'expense';
      if (flow === 'income') cell.income += r.amount;
      else cell.expense += r.amount;
      cell.items.push({ label: r.description, amount: r.amount, flow, status: 'Agendado' });
    }
  }

  for (const inv of invoices) {
    const cell = byDay.get(inv.due);
    if (!cell) continue;
    cell.expense += inv.amount;
    cell.items.push({
      label: `Fatura ${cardNames.get(inv.card) || 'Cartão'}`,
      amount: inv.amount,
      flow: 'expense',
      status: inv.paid ? 'Paga' : 'Vencimento',
    });
  }

  const cells: CalendarCell[] = [];
  for (let i = 0; i < firstDow; i++) {
    cells.push({ iso: `pad-start-${i}`, dayNumber: 0, inMonth: false, income: 0, expense: 0, items: [] });
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    cells.push(byDay.get(iso)!);
  }
  return cells;
}

// ---- 6. Annual DRE (12-Month P&L Table), Top Merchants & Weekday Heatmap ----

export interface DreRow {
  category: string;
  section: 'entrada' | 'fixo' | 'variável';
  months: number[]; // length 12
  total: number;
  average: number;
}

export function buildAnnualDre(activity: LedgerEntry[], year: string) {
  const monthKeys = Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, '0')}`);
  const rowMap = new Map<string, DreRow>();

  const ensureRow = (section: 'entrada' | 'fixo' | 'variável', category: string) => {
    const k = `${section}:${category}`;
    let row = rowMap.get(k);
    if (!row) {
      row = { category, section, months: Array(12).fill(0), total: 0, average: 0 };
      rowMap.set(k, row);
    }
    return row;
  };

  for (const e of activity) {
    if (e.invoice || e.kind === 'transferência' || !e.day.startsWith(year)) continue;
    const mIdx = Number(e.day.slice(5, 7)) - 1;
    if (mIdx < 0 || mIdx > 11) continue;
    if (e.kind === 'entrada') {
      const r = ensureRow('entrada', e.category || 'Sem categoria');
      r.months[mIdx] += e.amount;
    } else {
      for (const s of expandEntryCategoryAmounts(e)) {
        const r = ensureRow(e.kind, s.category);
        r.months[mIdx] += s.amount;
      }
    }
  }

  const rows = [...rowMap.values()].map((r) => {
    const total = r.months.reduce((a, b) => a + b, 0);
    const activeCount = r.months.filter((v) => v > 0).length || 1;
    return { ...r, total, average: Math.round(total / activeCount) };
  });

  const incomeTotals = Array(12).fill(0);
  const expenseTotals = Array(12).fill(0);
  for (const r of rows) {
    r.months.forEach((v, idx) => {
      if (r.section === 'entrada') incomeTotals[idx] += v;
      else expenseTotals[idx] += v;
    });
  }
  const netTotals = incomeTotals.map((inc, idx) => inc - expenseTotals[idx]);
  const totalIncome = incomeTotals.reduce((a, b) => a + b, 0);
  const totalExpenses = expenseTotals.reduce((a, b) => a + b, 0);

  return {
    monthKeys,
    incomeRows: rows.filter((r) => r.section === 'entrada').sort((a, b) => b.total - a.total),
    fixedRows: rows.filter((r) => r.section === 'fixo').sort((a, b) => b.total - a.total),
    variableRows: rows.filter((r) => r.section === 'variável').sort((a, b) => b.total - a.total),
    incomeTotals,
    expenseTotals,
    netTotals,
    totalIncome,
    totalExpenses,
    totalNet: totalIncome - totalExpenses,
  };
}

export function buildTopMerchants(items: LedgerEntry[]) {
  const map = new Map<string, { name: string; count: number; total: number }>();
  for (const e of items) {
    if (e.invoice || (e.kind !== 'fixo' && e.kind !== 'variável')) continue;
    const raw = (e.merchant || e.description).trim();
    const key = raw.toLocaleLowerCase('pt-BR').slice(0, 32);
    const cur = map.get(key) ?? { name: raw.slice(0, 42), count: 0, total: 0 };
    cur.count += 1;
    cur.total += personalExpenseAmount(e);
    map.set(key, cur);
  }
  return [...map.values()].sort((a, b) => b.total - a.total).slice(0, 10);
}

export function buildWeekdayHeatmap(items: LedgerEntry[]) {
  const names = ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'];
  const totals = Array(7).fill(0);
  const counts = Array(7).fill(0);
  for (const e of items) {
    if (e.invoice || (e.kind !== 'fixo' && e.kind !== 'variável')) continue;
    const [y, m, d] = e.day.split('-').map(Number);
    const dow = new Date(y, m - 1, d).getDay();
    totals[dow] += personalExpenseAmount(e);
    counts[dow] += 1;
  }
  const max = Math.max(1, ...totals);
  return names.map((label, idx) => ({
    label,
    total: totals[idx],
    count: counts[idx],
    intensity: totals[idx] / max,
  }));
}

// ---- 7. Debt Payoff Simulator (Snowball vs Avalanche) ----

export interface DebtPayoffResult {
  months: number;
  totalInterest: number;
  totalPaid: number;
  payoffOrder: { name: string; month: number }[];
  capped: boolean;
}

export function simulateDebtPayoff(
  debts: DebtItem[],
  extraMonthlyCents: number,
  strategy: 'snowball' | 'avalanche',
): DebtPayoffResult {
  const active = debts
    .filter((d) => d.balance > 0)
    .map((d) => ({ ...d, remaining: d.balance, paidOffMonth: 0 }));

  if (!active.length) {
    return { months: 0, totalInterest: 0, totalPaid: 0, payoffOrder: [], capped: false };
  }

  let month = 0;
  let totalInterest = 0;
  let totalPaid = 0;
  const payoffOrder: { name: string; month: number }[] = [];
  const maxMonths = 360;

  while (active.some((d) => d.remaining > 0) && month < maxMonths) {
    month += 1;
    // 1. Accrue monthly interest
    for (const d of active) {
      if (d.remaining <= 0) continue;
      const interest = Math.round(d.remaining * (d.interest_rate_monthly / 100));
      d.remaining += interest;
      totalInterest += interest;
    }

    // 2. Pay minimum payments & collect freed budget
    let extraPool = Math.max(0, extraMonthlyCents);
    for (const d of active) {
      if (d.remaining <= 0) {
        extraPool += d.min_payment;
        continue;
      }
      const pay = Math.min(d.remaining, d.min_payment);
      d.remaining -= pay;
      totalPaid += pay;
      if (pay < d.min_payment) extraPool += d.min_payment - pay;
      if (d.remaining === 0 && !d.paidOffMonth) {
        d.paidOffMonth = month;
        payoffOrder.push({ name: d.name, month });
      }
    }

    // 3. Direct extra pool according to strategy
    const targets = active
      .filter((d) => d.remaining > 0)
      .sort((a, b) =>
        strategy === 'snowball'
          ? a.remaining - b.remaining
          : b.interest_rate_monthly - a.interest_rate_monthly || a.remaining - b.remaining,
      );

    for (const t of targets) {
      if (extraPool <= 0) break;
      const pay = Math.min(t.remaining, extraPool);
      t.remaining -= pay;
      extraPool -= pay;
      totalPaid += pay;
      if (t.remaining === 0 && !t.paidOffMonth) {
        t.paidOffMonth = month;
        payoffOrder.push({ name: t.name, month });
      }
    }
  }

  return {
    months: month,
    totalInterest,
    totalPaid,
    payoffOrder,
    capped: active.some((d) => d.remaining > 0),
  };
}

// ---- 8. FIRE / Financial Independence Simulator ----

export interface FirePoint {
  year: number;
  portfolio: number;
  passiveMonthly: number;
  targetCapital: number;
}

export function simulateFire(params: {
  currentPortfolio: number;
  monthlyContribution: number;
  annualRealReturnPct: number;
  targetMonthlySpend: number;
  withdrawalRatePct: number;
  startYear: number;
  horizonYears?: number;
}) {
  const {
    currentPortfolio,
    monthlyContribution,
    annualRealReturnPct,
    targetMonthlySpend,
    withdrawalRatePct,
    startYear,
    horizonYears = 30,
  } = params;

  const targetCapital = withdrawalRatePct > 0 ? Math.round((targetMonthlySpend * 12) / (withdrawalRatePct / 100)) : 0;
  const monthlyRate = Math.pow(1 + annualRealReturnPct / 100, 1 / 12) - 1;

  let portfolio = Math.max(0, currentPortfolio);
  let fireYear: number | null = portfolio >= targetCapital && targetCapital > 0 ? startYear : null;
  const points: FirePoint[] = [];

  for (let yr = 0; yr <= horizonYears; yr++) {
    const passiveMonthly = Math.round((portfolio * (withdrawalRatePct / 100)) / 12);
    points.push({ year: startYear + yr, portfolio: Math.round(portfolio), passiveMonthly, targetCapital });
    if (fireYear === null && targetCapital > 0 && portfolio >= targetCapital) {
      fireYear = startYear + yr;
    }
    for (let m = 0; m < 12; m++) {
      portfolio = portfolio * (1 + monthlyRate) + Math.max(0, monthlyContribution);
    }
  }

  return { targetCapital, fireYear, points };
}

// ---- 9. IRPF Brasil Annual Report ----

export function buildIrpfReport(params: {
  year: string;
  accounts: BankAccount[];
  entries: LedgerEntry[];
  purchases: CardPurchase[];
  investments: Investment[];
  fxRates?: Record<Currency, number>;
}) {
  const { year, accounts, entries, purchases, investments, fxRates = DEFAULT_FX_RATES } = params;
  const endDate = `${year}-12-31`;

  // Deductible expenses in the year
  const allYear = [
    ...entries.filter((e) => !e.invoice && e.day.startsWith(year)),
    ...purchases.filter((p) => p.day.startsWith(year)).map((p) => ({ ...p, account: p.card })),
  ];

  const deductibles = allYear.filter((e) => e.tax_deductible && (e.kind === 'fixo' || e.kind === 'variável'));
  const byTaxCategory = new Map<TaxCategory, { total: number; items: LedgerEntry[] }>();
  for (const item of deductibles) {
    const tc: TaxCategory = item.tax_category || 'outros';
    const bucket = byTaxCategory.get(tc) ?? { total: 0, items: [] };
    bucket.total += personalExpenseAmount(item);
    bucket.items.push(item);
    byTaxCategory.set(tc, bucket);
  }

  // Dec 31 balances (Bens e Direitos)
  const dec31Accounts = accounts
    .filter((a) => !a.archived)
    .map((acc) => {
      let bal = acc.opening;
      for (const e of entries) {
        if (e.day > endDate) continue;
        if (e.account === acc.id) bal += e.kind === 'entrada' ? e.amount : -e.amount;
        if (e.kind === 'transferência' && e.destination === acc.id) bal += e.amount;
      }
      return {
        id: acc.id,
        name: acc.name,
        type: acc.type || 'checking',
        currency: acc.currency || ('BRL' as Currency),
        balanceNative: bal,
        balanceBrl: toBrlCents(bal, acc.currency, fxRates),
      };
    });

  // Professional / Livro-Caixa summary
  const proIncome = allYear
    .filter((e) => e.scope === 'profissional' && e.kind === 'entrada')
    .reduce((s, e) => s + e.amount, 0);
  const proExpenses = allYear
    .filter((e) => e.scope === 'profissional' && (e.kind === 'fixo' || e.kind === 'variável'))
    .reduce((s, e) => s + personalExpenseAmount(e), 0);

  const yearDividends = investments.reduce(
    (s, inv) =>
      s +
      (inv.dividends || [])
        .filter((d) => d.day.startsWith(year))
        .reduce((ds, d) => ds + d.amount, 0),
    0,
  );

  return {
    year,
    deductiblesTotal: deductibles.reduce((s, e) => s + personalExpenseAmount(e), 0),
    byTaxCategory: [...byTaxCategory.entries()],
    dec31Accounts,
    investments,
    proIncome,
    proExpenses,
    proNet: proIncome - proExpenses,
    yearDividends,
  };
}

// ---- 10. Budget Rollover Calculator ----

export function computeBudgetRollover(
  budgets: CategoryBudget[],
  budgetEntries: LedgerEntry[],
  period: string,
  category: string,
): number {
  const prevMonth = shiftIsoMonth(period, -1);
  const prevBudget = budgets.find(
    (b) => b.month === prevMonth && b.category.toLowerCase() === category.toLowerCase(),
  );
  if (!prevBudget) return 0;
  const prevSpent = budgetEntries
    .filter((e) => !e.invoice && (e.kind === 'fixo' || e.kind === 'variável') && e.day.startsWith(prevMonth))
    .reduce((sum, e) => {
      const catHit = expandEntryCategoryAmounts(e)
        .filter((s) => s.category.toLowerCase() === category.toLowerCase())
        .reduce((cs, s) => cs + s.amount, 0);
      return sum + catHit;
    }, 0);
  return prevBudget.amount - prevSpent;
}

// ---- 11. Interactive Loan Amortization & Refinance Simulator ----

export function addMonthsLabel(todayIso: string, months: number): string {
  if (months <= 0) return 'Quitado';
  const [y, m] = todayIso.split('-').map(Number);
  const total = y * 12 + (m - 1) + months;
  const ny = Math.floor(total / 12);
  const nm = (total % 12) + 1;
  return `${String(nm).padStart(2, '0')}/${ny}`;
}

function runSingleLoanLoop(balance: number, monthlyRatePct: number, monthlyPayment: number) {
  let rem = Math.max(0, Math.round(balance));
  const rate = Math.max(0, monthlyRatePct) / 100;
  const pmt = Math.max(1, Math.round(monthlyPayment));
  let months = 0;
  let totalInterest = 0;
  let totalPaid = 0;
  const maxMonths = 360;
  while (rem > 0 && months < maxMonths) {
    months += 1;
    const interest = Math.round(rem * rate);
    rem += interest;
    totalInterest += interest;
    const pay = Math.min(rem, pmt);
    rem -= pay;
    totalPaid += pay;
  }
  return { months, totalInterest, totalPaid, capped: rem > 0 };
}

function pricePmt(principal: number, monthlyRatePct: number, months: number): number {
  const n = Math.max(1, Math.round(months));
  if (principal <= 0) return 0;
  const r = Math.max(0, monthlyRatePct) / 100;
  if (r === 0) return Math.ceil(principal / n);
  const factor = Math.pow(1 + r, n);
  return Math.round((principal * (r * factor)) / (factor - 1));
}

export interface LoanAmortizationResult {
  baseline: { months: number; totalInterest: number; payoffLabel: string; capped: boolean };
  reduceTerm: {
    months: number;
    monthsSaved: number;
    totalInterest: number;
    interestSaved: number;
    payoffLabel: string;
    capped: boolean;
  };
  reducePayment: {
    newMonthlyPayment: number;
    monthlyRelief: number;
    totalInterest: number;
    interestSaved: number;
  };
}

export function simulateLoanAmortization(
  debt: Pick<DebtItem, 'balance' | 'interest_rate_monthly' | 'min_payment'>,
  extraMonthlyCents: number,
  lumpSumCents: number,
  todayIso: string,
): LoanAmortizationResult {
  const base = runSingleLoanLoop(debt.balance, debt.interest_rate_monthly, debt.min_payment);
  const afterLump = Math.max(0, debt.balance - Math.max(0, lumpSumCents));
  const termSim = runSingleLoanLoop(afterLump, debt.interest_rate_monthly, debt.min_payment + Math.max(0, extraMonthlyCents));

  const newPmt = afterLump > 0 ? pricePmt(afterLump, debt.interest_rate_monthly, Math.max(1, base.months)) : 0;
  const paySim = afterLump > 0 ? runSingleLoanLoop(afterLump, debt.interest_rate_monthly, Math.max(1, newPmt)) : { months: 0, totalInterest: 0, totalPaid: 0, capped: false };

  return {
    baseline: {
      months: base.months,
      totalInterest: base.totalInterest,
      payoffLabel: addMonthsLabel(todayIso, base.months),
      capped: base.capped,
    },
    reduceTerm: {
      months: termSim.months,
      monthsSaved: Math.max(0, base.months - termSim.months),
      totalInterest: termSim.totalInterest,
      interestSaved: Math.max(0, base.totalInterest - termSim.totalInterest),
      payoffLabel: addMonthsLabel(todayIso, termSim.months),
      capped: termSim.capped,
    },
    reducePayment: {
      newMonthlyPayment: newPmt,
      monthlyRelief: Math.max(0, debt.min_payment - newPmt),
      totalInterest: paySim.totalInterest,
      interestSaved: Math.max(0, base.totalInterest - paySim.totalInterest),
    },
  };
}

export interface LoanRefinanceResult {
  currentMonths: number;
  currentInterest: number;
  newMonthlyPayment: number;
  monthlyDiff: number;
  newTotalCostOverPrincipal: number;
  netSavings: number;
  breakEvenMonths: number;
  worthIt: boolean;
}

export function simulateLoanRefinance(
  debt: Pick<DebtItem, 'balance' | 'interest_rate_monthly' | 'min_payment'>,
  newMonthlyRatePct: number,
  feesCents: number,
): LoanRefinanceResult {
  const base = runSingleLoanLoop(debt.balance, debt.interest_rate_monthly, debt.min_payment);
  const n = Math.max(1, base.months);
  const cleanFees = Math.max(0, Math.round(feesCents));
  const newPrincipal = debt.balance + cleanFees;
  const newPmt = pricePmt(newPrincipal, Math.max(0, newMonthlyRatePct), n);
  const newSim = runSingleLoanLoop(newPrincipal, Math.max(0, newMonthlyRatePct), Math.max(1, newPmt));
  const newTotalCostOverPrincipal = Math.max(0, newSim.totalPaid - debt.balance);
  const netSavings = base.totalInterest - newTotalCostOverPrincipal;
  const monthlyDiff = debt.min_payment - newPmt;
  const breakEvenMonths = cleanFees > 0 && monthlyDiff > 0 ? Math.ceil(cleanFees / monthlyDiff) : 0;

  return {
    currentMonths: n,
    currentInterest: base.totalInterest,
    newMonthlyPayment: newPmt,
    monthlyDiff,
    newTotalCostOverPrincipal,
    netSavings,
    breakEvenMonths,
    worthIt: netSavings > 0,
  };
}

// ---- 12. Daily / Weekly Safe-to-Spend Budget ----

export interface DailyBudgetSummary {
  dailyAllowance: number;
  remainingToday: number;
  spentToday: number;
  weeklyRemaining: number;
  daysLeftInMonth: number;
  status: 'comfortable' | 'tight' | 'over';
}

export function computeDailyBudget(params: {
  projectedFreeMonth: number;
  spentVariableToday: number;
  todayIso: string;
}): DailyBudgetSummary {
  const { projectedFreeMonth, spentVariableToday, todayIso } = params;
  const [y, m, d] = todayIso.split('-').map(Number);
  const daysInMonth = new Date(y, m, 0).getDate();
  const daysLeftInMonth = Math.max(1, daysInMonth - d + 1);
  const freeAtStartOfToday = projectedFreeMonth + Math.max(0, spentVariableToday);
  const dailyAllowance = freeAtStartOfToday > 0 ? Math.floor(freeAtStartOfToday / daysLeftInMonth) : 0;
  const remainingToday = dailyAllowance - Math.max(0, spentVariableToday);
  const weekDays = Math.min(7, daysLeftInMonth);
  const weeklyRemaining = projectedFreeMonth > 0 ? Math.min(projectedFreeMonth, dailyAllowance * weekDays) : 0;

  const status: DailyBudgetSummary['status'] =
    projectedFreeMonth <= 0 || remainingToday < 0
      ? 'over'
      : dailyAllowance < 3500
        ? 'tight'
        : 'comfortable';

  return {
    dailyAllowance,
    remainingToday,
    spentToday: Math.max(0, spentVariableToday),
    weeklyRemaining,
    daysLeftInMonth,
    status,
  };
}

// ---- 13. "Can I Buy This?" Purchase Impact Simulator ----

export interface PurchaseImpactResult {
  installmentAmount: number;
  firstMonthHit: number;
  projectedFreeAfter: number;
  budgetImpact: {
    category: string;
    limit: number;
    spentAfter: number;
    pctAfter: number;
    exceeded: boolean;
  } | null;
  debtImpact: {
    hasDebts: boolean;
    monthsDelayed: number;
    extraInterestCents: number;
  };
  verdict: 'go' | 'caution' | 'stop';
  summary: string;
}

export function simulatePurchaseImpact(params: {
  amountCents: number;
  installments: number;
  paymentMethod: 'credit' | 'debit';
  category?: string;
  projectedFreeMonth: number;
  monthlySurplusForDebt: number;
  categoryBudget?: { category: string; limit: number; spent: number } | null;
  activeDebts: DebtItem[];
  strategy?: 'avalanche' | 'snowball';
}): PurchaseImpactResult {
  const {
    amountCents,
    installments,
    paymentMethod,
    projectedFreeMonth,
    monthlySurplusForDebt,
    categoryBudget,
    activeDebts,
    strategy = 'avalanche',
  } = params;
  const inst = paymentMethod === 'credit' ? Math.max(1, Math.min(48, Math.round(installments))) : 1;
  const installmentAmount = Math.ceil(Math.max(0, amountCents) / inst);
  const firstMonthHit = paymentMethod === 'credit' ? installmentAmount : Math.max(0, amountCents);
  const projectedFreeAfter = projectedFreeMonth - firstMonthHit;

  const budgetImpact = categoryBudget
    ? (() => {
        const spentAfter = categoryBudget.spent + firstMonthHit;
        const pctAfter = categoryBudget.limit > 0 ? Math.round((spentAfter / categoryBudget.limit) * 100) : 0;
        return {
          category: categoryBudget.category,
          limit: categoryBudget.limit,
          spentAfter,
          pctAfter,
          exceeded: spentAfter > categoryBudget.limit,
        };
      })()
    : null;

  // Compute debt opportunity cost: compare putting this money into top debt vs spending it
  const validDebts = activeDebts.filter((d) => d.balance > 0);
  let monthsDelayed = 0;
  let extraInterestCents = 0;

  if (validDebts.length > 0 && amountCents > 0) {
    const baseExtra = Math.max(0, monthlySurplusForDebt);
    const simWithoutPurchase = simulateDebtPayoff(validDebts, baseExtra, strategy);

    // Opportunity cost: diverting `amountCents` from extra debt payoff (lump-sum equivalent on priority debt)
    const ranked = [...validDebts].sort((a, b) =>
      strategy === 'snowball'
        ? a.balance - b.balance
        : b.interest_rate_monthly - a.interest_rate_monthly || a.balance - b.balance,
    );
    const withAmortization = ranked.map((d, idx) =>
      idx === 0 ? { ...d, balance: Math.max(0, d.balance - amountCents) } : { ...d },
    );
    const simIfAmortizedInstead = simulateDebtPayoff(withAmortization, baseExtra, strategy);

    monthsDelayed = Math.max(0, simWithoutPurchase.months - simIfAmortizedInstead.months);
    extraInterestCents = Math.max(0, simWithoutPurchase.totalInterest - simIfAmortizedInstead.totalInterest);
  }

  let verdict: PurchaseImpactResult['verdict'] = 'go';
  let summary = 'Cabe no seu orçamento atual sem comprometer o saldo projetado do mês.';

  if (projectedFreeAfter < 0) {
    verdict = 'stop';
    summary = 'Essa compra deixa seu saldo projetado negativo até o fim do mês.';
  } else if (budgetImpact?.exceeded) {
    verdict = 'stop';
    summary = `Estoura o limite mensal de ${budgetImpact.category} (${budgetImpact.pctAfter}%).`;
  } else if (monthsDelayed >= 3) {
    verdict = 'stop';
    summary = `Se usar esse valor para amortizar empréstimos em vez de comprar agora, você corta ${monthsDelayed} meses de dívida.`;
  } else if (monthsDelayed >= 1 || projectedFreeAfter < 30000 || (inst >= 6 && validDebts.length > 0)) {
    verdict = 'caution';
    summary =
      monthsDelayed >= 1
        ? `Cabe no mês, mas atrasa a quitação dos seus empréstimos em ${monthsDelayed} mês(es) e custa juros extras.`
        : 'Cabe no caixa, mas reduz sua margem de segurança para imprevistos.';
  }

  return {
    installmentAmount,
    firstMonthHit,
    projectedFreeAfter,
    budgetImpact,
    debtImpact: {
      hasDebts: validDebts.length > 0,
      monthsDelayed,
      extraInterestCents,
    },
    verdict,
    summary,
  };
}


