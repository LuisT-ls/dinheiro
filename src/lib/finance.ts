import { writable } from 'svelte/store';
import { browser } from '$app/environment';
import type {
  AccountType,
  BankAccount,
  CardInvoice,
  CardPurchase,
  CategoryRule,
  CreditCard,
  LedgerEntry,
  PlanSeries,
} from './api';

export const labels: Record<LedgerEntry['kind'], string> = {
  entrada: 'Entrada',
  fixo: 'Gasto fixo',
  variável: 'Gasto variável',
  transferência: 'Transferência',
};

export const accountTypeLabels: Record<AccountType, string> = {
  checking: 'Conta corrente',
  wallet: 'Carteira / Dinheiro',
  savings: 'Reserva / Poupança',
  investment: 'Investimentos',
  benefits: 'Benefícios (VR/VA)',
};

export const isReserveType = (type?: AccountType) => type === 'savings' || type === 'investment';
export const isLiquidType = (type?: AccountType) => !isReserveType(type);

const initialPrivacy = browser ? localStorage.getItem('dinheiro-privacy') === '1' : false;
export const hideValues = writable<boolean>(initialPrivacy);
if (browser) {
  hideValues.subscribe((val) => {
    try {
      localStorage.setItem('dinheiro-privacy', val ? '1' : '0');
    } catch {
      // ignore storage errors
    }
  });
}

const currency = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
export const money = (cents: number, masked = false) => (masked ? 'R$ •••••' : currency.format((cents || 0) / 100));

export type ExpenseBasis = 'installments' | 'purchase';

export function shiftIsoMonth(ym: string, offset: number): string {
  const [year, month] = ym.split('-').map(Number);
  const next = new Date(year, month - 1 + offset, 1);
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`;
}

export function monthLabel(ym: string): string {
  const [year, month] = ym.split('-').map(Number);
  const d = new Date(year, month - 1, 1);
  const short = d.toLocaleDateString('pt-BR', { month: 'short' }).replace('.', '');
  return `${short}/${String(year).slice(2)}`;
}

function addMonthsClamped(isoDate: string, offset: number): string {
  const [y, m, d] = isoDate.split('-').map(Number);
  const total = y * 12 + (m - 1) + offset;
  const ny = Math.floor(total / 12);
  const nm = total % 12;
  const maxDay = new Date(ny, nm + 1, 0).getDate();
  return `${ny}-${String(nm + 1).padStart(2, '0')}-${String(Math.min(d, maxDay)).padStart(2, '0')}`;
}

/**
 * Expand card purchases into LedgerEntry records according to the selected accounting basis:
 * - 'installments': each installment is placed in its invoice closing month with its monthly slice amount
 * - 'purchase': full purchase amount on purchase.day
 */
export function purchasesToActivity(purchases: CardPurchase[], basis: ExpenseBasis): LedgerEntry[] {
  if (basis === 'purchase') {
    return purchases.map((p) => ({
      ...p,
      account: p.card,
      originalAmount: p.amount,
    }));
  }
  const expanded: LedgerEntry[] = [];
  for (const p of purchases) {
    const count = Math.max(1, p.installments || 1);
    const part = Math.floor(p.amount / count);
    const extra = p.amount % count;
    for (let i = 0; i < count; i++) {
      const sliceDay = i === 0 && p.first_closing.slice(0, 7) === p.day.slice(0, 7)
        ? p.day
        : addMonthsClamped(p.first_closing, i);
      expanded.push({
        ...p,
        account: p.card,
        day: sliceDay,
        amount: part + (i < extra ? 1 : 0),
        installmentNumber: i + 1,
        originalAmount: p.amount,
      });
    }
  }
  return expanded;
}

export function accountBalances(accounts: BankAccount[], entries: LedgerEntry[]) {
  const totals = new Map(accounts.map((a) => [a.id, a.opening]));
  for (const e of entries) {
    totals.set(e.account, (totals.get(e.account) ?? 0) + (e.kind === 'entrada' ? e.amount : -e.amount));
    if (e.kind === 'transferência' && e.destination) {
      totals.set(e.destination, (totals.get(e.destination) ?? 0) + e.amount);
    }
  }
  return totals;
}

export function summary(entries: LedgerEntry[]) {
  const totals = { entrada: 0, fixo: 0, variável: 0 };
  for (const entry of entries) {
    if (entry.invoice || entry.kind === 'transferência') continue;
    totals[entry.kind] += entry.amount;
  }
  return totals;
}

export function history(entries: LedgerEntry[], purchases: CardPurchase[], month: string, basis: ExpenseBasis = 'installments') {
  const activity = [...entries.filter((e) => !e.invoice), ...purchasesToActivity(purchases, basis)];
  const [year, number] = month.split('-').map(Number);
  return Array.from({ length: 6 }, (_, index) => {
    const date = new Date(year, number - 6 + index, 1);
    const key = date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0');
    const totals = summary(activity.filter((e) => e.day.startsWith(key)));
    return {
      key,
      label: date.toLocaleDateString('pt-BR', { month: 'short' }).replace('.', ''),
      income: totals.entrada,
      expenses: totals.fixo + totals.variável,
    };
  });
}

const PALETTE = [
  '#4f46e5', '#0ea5e9', '#10b981', '#f59e0b', '#ec4899',
  '#8b5cf6', '#14b8a6', '#f97316', '#ef4444', '#64748b',
];

export interface CategorySlice {
  category: string;
  amount: number;
  previous: number;
  share: number;
  deltaPct: number | null;
  color: string;
}

export function categoryBreakdown(currentItems: LedgerEntry[], previousItems: LedgerEntry[]): CategorySlice[] {
  const curMap = new Map<string, number>();
  const prevMap = new Map<string, number>();
  for (const e of currentItems) {
    if (e.invoice || (e.kind !== 'fixo' && e.kind !== 'variável')) continue;
    const cat = e.category || 'Sem categoria';
    curMap.set(cat, (curMap.get(cat) ?? 0) + e.amount);
  }
  for (const e of previousItems) {
    if (e.invoice || (e.kind !== 'fixo' && e.kind !== 'variável')) continue;
    const cat = e.category || 'Sem categoria';
    prevMap.set(cat, (prevMap.get(cat) ?? 0) + e.amount);
  }
  const total = [...curMap.values()].reduce((s, v) => s + v, 0);
  return [...curMap.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([category, amount], index) => {
      const previous = prevMap.get(category) ?? 0;
      const deltaPct = previous > 0 ? Math.round(((amount - previous) / previous) * 100) : null;
      return {
        category,
        amount,
        previous,
        share: total > 0 ? (amount / total) * 100 : 0,
        deltaPct,
        color: PALETTE[index % PALETTE.length],
      };
    });
}

export interface FinancialPosition {
  liquidBalance: number;
  reserveBalance: number;
  totalActiveBalance: number;
  openInvoicesTotal: number;
  netWorth: number;
  pendingIncomeMonth: number;
  pendingDebitExpensesMonth: number;
  unpaidInvoicesMonth: number;
  projectedFreeBalance: number;
}

export function computePosition(params: {
  accounts: BankAccount[];
  balances: Map<string, number>;
  plans: PlanSeries[];
  invoices: CardInvoice[];
  period: string;
}): FinancialPosition {
  const { accounts, balances, plans, invoices, period } = params;
  const active = accounts.filter((a) => !a.archived);
  let liquidBalance = 0;
  let reserveBalance = 0;
  for (const a of active) {
    const bal = balances.get(a.id) ?? 0;
    if (isReserveType(a.type)) reserveBalance += bal;
    else liquidBalance += bal;
  }
  const totalActiveBalance = liquidBalance + reserveBalance;
  const openInvoicesTotal = invoices.filter((i) => !i.paid).reduce((s, i) => s + i.amount, 0);
  const netWorth = totalActiveBalance - openInvoicesTotal;

  let pendingIncomeMonth = 0;
  let pendingDebitExpensesMonth = 0;
  for (const series of plans) {
    for (const row of series.rows) {
      if (row.settled) continue;
      if (row.day.slice(0, 7) > period) continue;
      if (row.kind === 'entrada') {
        pendingIncomeMonth += row.amount;
      } else if (row.method !== 'credit') {
        pendingDebitExpensesMonth += row.amount;
      }
    }
  }
  const unpaidInvoicesMonth = invoices
    .filter((i) => !i.paid && i.due.slice(0, 7) <= period)
    .reduce((s, i) => s + i.amount, 0);

  const projectedFreeBalance = liquidBalance + pendingIncomeMonth - pendingDebitExpensesMonth - unpaidInvoicesMonth;

  return {
    liquidBalance,
    reserveBalance,
    totalActiveBalance,
    openInvoicesTotal,
    netWorth,
    pendingIncomeMonth,
    pendingDebitExpensesMonth,
    unpaidInvoicesMonth,
    projectedFreeBalance,
  };
}

export interface FutureCommitmentMonth {
  month: string;
  label: string;
  amount: number;
}

export interface ActiveInstallmentPlan {
  id: string;
  cardId: string;
  cardName: string;
  description: string;
  category: string;
  totalInstallments: number;
  remainingInstallments: number;
  monthlyAmount: number;
  remainingAmount: number;
  endsMonth: string;
}

export function buildCardCommitments(
  purchases: CardPurchase[],
  invoices: CardInvoice[],
  cards: CreditCard[],
  today: string,
  cardFilterId = '',
) {
  const currentMonth = today.slice(0, 7);
  const months = Array.from({ length: 8 }, (_, idx) => shiftIsoMonth(currentMonth, idx));
  const byMonth = new Map<string, number>(months.map((m) => [m, 0]));

  for (const inv of invoices) {
    if (inv.paid) continue;
    if (cardFilterId && inv.card !== cardFilterId) continue;
    const dueMonth = inv.due.slice(0, 7);
    if (byMonth.has(dueMonth)) {
      byMonth.set(dueMonth, (byMonth.get(dueMonth) ?? 0) + inv.amount);
    }
  }

  const timeline: FutureCommitmentMonth[] = months.map((m) => ({
    month: m,
    label: monthLabel(m),
    amount: byMonth.get(m) ?? 0,
  }));

  const cardNames = new Map(cards.map((c) => [c.id, c.name]));
  const paidSet = new Set(invoices.filter((i) => i.paid).map((i) => i.id));
  const activeInstallments: ActiveInstallmentPlan[] = [];

  for (const p of purchases) {
    if (p.installments <= 1) continue;
    if (cardFilterId && p.card !== cardFilterId) continue;
    const part = Math.floor(p.amount / p.installments);
    const extra = p.amount % p.installments;
    let remainingInstallments = 0;
    let remainingAmount = 0;
    let endsMonth = '';
    for (let i = 0; i < p.installments; i++) {
      const closing = addMonthsClamped(p.first_closing, i);
      const invId = `${p.card}-${closing.slice(0, 7)}`;
      if (!paidSet.has(invId)) {
        remainingInstallments += 1;
        remainingAmount += part + (i < extra ? 1 : 0);
        endsMonth = closing.slice(0, 7);
      }
    }
    if (remainingInstallments > 0) {
      activeInstallments.push({
        id: p.id,
        cardId: p.card,
        cardName: cardNames.get(p.card) || 'Cartão',
        description: p.description,
        category: p.category,
        totalInstallments: p.installments,
        remainingInstallments,
        monthlyAmount: Math.round(p.amount / p.installments),
        remainingAmount,
        endsMonth,
      });
    }
  }
  activeInstallments.sort((a, b) => b.remainingAmount - a.remainingAmount);
  return { timeline, activeInstallments };
}

export function matchCategoryRule(description: string, rules: CategoryRule[]): CategoryRule | undefined {
  const needle = description.toLocaleLowerCase('pt-BR');
  return rules.find((r) => {
    const pat = r.pattern.trim().toLocaleLowerCase('pt-BR');
    return pat && needle.includes(pat);
  });
}

export function parseTagsInput(raw: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const piece of raw.split(/[,;]+/)) {
    const clean = piece.trim().replace(/^#+/, '').slice(0, 30);
    const key = clean.toLocaleLowerCase('pt-BR');
    if (clean && !seen.has(key)) {
      seen.add(key);
      out.push(clean);
    }
  }
  return out.slice(0, 10);
}
