import type { BankAccount, LedgerEntry } from './api';

export const labels = { entrada: 'Entrada', fixo: 'Gasto fixo', variável: 'Gasto variável', transferência: 'Transferência' };
const currency = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
export const money = (cents: number) => currency.format(cents / 100);

export function accountBalances(accounts: BankAccount[], entries: LedgerEntry[]) {
  const totals = new Map(accounts.map(a => [a.id, a.opening]));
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
    if (entry.kind !== 'transferência') totals[entry.kind] += entry.amount;
  }
  return totals;
}

export function history(entries: LedgerEntry[], month: string) {
  const [year, number] = month.split('-').map(Number);
  return Array.from({ length: 6 }, (_, index) => {
    const date = new Date(year, number - 6 + index, 1);
    const key = date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0');
    const totals = summary(entries.filter(e => e.day.startsWith(key)));
    return { key, label: date.toLocaleDateString('pt-BR', { month: 'short' }).replace('.', ''),
      income: totals.entrada, expenses: totals.fixo + totals.variável };
  });
}
