import type { CardInvoice } from './api';

export function financeToday(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Bahia', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(now);
  const value = (type: string) => parts.find(part => part.type === type)?.value;
  return value('year') + '-' + value('month') + '-' + value('day');
}

export function closedUnpaidInvoices(invoices: CardInvoice[], today: string) {
  return invoices.filter(invoice => !invoice.paid && invoice.amount > 0 && invoice.closing <= today)
    .sort((a, b) => a.due.localeCompare(b.due) || a.id.localeCompare(b.id));
}

export function invoiceReminder(invoice: CardInvoice, today: string) {
  if (invoice.due < today) return 'Fatura em atraso';
  if (invoice.due === today) return 'Fatura vence hoje';
  if (invoice.closing === today) return 'Fatura fechou hoje';
  return 'Fatura fechada';
}
