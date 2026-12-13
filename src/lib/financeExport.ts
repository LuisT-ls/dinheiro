import type { LedgerEntry } from './api';
import { labels, money } from './finance';

function csvEscape(value: string) {
  const clean = value.replace(/\r?\n/g, ' ');
  return /[;"\n,]/.test(clean) ? `"${clean.replace(/"/g, '""')}"` : clean;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function exportStatementCsv(
  rows: LedgerEntry[],
  names: Map<string, string>,
  filename = 'extrato-financeiro.csv',
) {
  const header = ['Data', 'Descrição', 'Tipo', 'Categoria', 'Conta / Cartão', 'Destino', 'Escopo', 'Tags', 'Observações', 'Valor (R$)'];
  const lines = [header.join(';')];
  for (const e of rows) {
    const signed = e.kind === 'entrada' ? e.amount : e.kind === 'transferência' ? e.amount : -e.amount;
    const val = (signed / 100).toFixed(2).replace('.', ',');
    lines.push([
      e.day.split('-').reverse().join('/'),
      e.description,
      e.card ? 'Crédito' : e.invoice ? 'Pagamento de fatura' : labels[e.kind],
      e.category || 'Sem categoria',
      names.get(e.account) || '',
      e.destination ? (names.get(e.destination) || '') : '',
      e.scope === 'profissional' ? 'Profissional' : 'Pessoal',
      (e.tags || []).join(', '),
      e.notes || '',
      val,
    ].map(csvEscape).join(';'));
  }
  const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  downloadBlob(blob, filename);
}

export async function exportStatementPdf(
  rows: LedgerEntry[],
  names: Map<string, string>,
  title: string,
  totals: { income: number; expenses: number; net: number },
  filename = 'extrato-financeiro.pdf',
) {
  const [{ jsPDF: JsPDFConstructor }, { autoTable }] = await Promise.all([
    import('jspdf'),
    import('jspdf-autotable'),
  ]);
  const doc = new JsPDFConstructor({ unit: 'mm', format: 'a4' });
  const pageWidth = doc.internal.pageSize.getWidth();

  doc.setFillColor(39, 37, 87);
  doc.rect(0, 0, pageWidth, 34, 'F');
  doc.setTextColor(255, 255, 255);
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(16);
  doc.text('Dinheiro · Extrato Financeiro', 14, 15);
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(9);
  doc.text(title, 14, 23);
  doc.text(`Gerado em ${new Date().toLocaleDateString('pt-BR')}`, pageWidth - 14, 23, { align: 'right' });

  doc.setTextColor(30, 41, 59);
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(10);
  doc.text(`Entradas: ${money(totals.income)}   |   Saídas: ${money(totals.expenses)}   |   Saldo: ${money(totals.net)}`, 14, 43);

  autoTable(doc, {
    startY: 49,
    head: [['Data', 'Descrição', 'Categoria', 'Conta / Cartão', 'Valor']],
    body: rows.map((e) => {
      const prefix = e.kind === 'transferência' ? '⇄ ' : e.kind === 'entrada' ? '+ ' : '- ';
      const accountLabel = (names.get(e.account) || '') + (e.destination ? ' -> ' + (names.get(e.destination) || '') : '');
      return [
        e.day.split('-').reverse().join('/'),
        e.description + (e.installments && e.installments > 1 && e.installmentNumber ? ` (${e.installmentNumber}/${e.installments})` : ''),
        e.category || 'Sem categoria',
        accountLabel,
        prefix + money(e.amount),
      ];
    }),
    styles: { fontSize: 8.2, cellPadding: 2.5 },
    headStyles: { fillColor: [73, 64, 187], textColor: [255, 255, 255] },
    columnStyles: { 4: { halign: 'right' } },
  });

  doc.save(filename);
}

export function exportJsonBackup(data: Record<string, unknown>, filename?: string) {
  const stamp = new Date().toISOString().slice(0, 10);
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' });
  downloadBlob(blob, filename || `dinheiro-backup-${stamp}.json`);
}

export function exportDreCsv(
  year: string,
  rows: { section: string; category: string; months: number[]; total: number; average: number }[],
) {
  const header = ['Grupo', 'Categoria', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez', 'Total', 'Média'];
  const fmt = (cents: number) => (cents / 100).toFixed(2).replace('.', ',');
  const lines = [header.join(';')];
  for (const r of rows) {
    lines.push([r.section, r.category, ...r.months.map(fmt), fmt(r.total), fmt(r.average)].map(csvEscape).join(';'));
  }
  const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  downloadBlob(blob, `dre-pessoal-${year}.csv`);
}

export function exportIrpfCsv(
  year: string,
  deductibles: { taxCategory: string; day: string; description: string; providerDoc: string; amount: number }[],
  dec31Accounts: { name: string; currency: string; balanceBrl: number }[],
) {
  const fmt = (cents: number) => (cents / 100).toFixed(2).replace('.', ',');
  const lines = [
    `RELATORIO AUXILIAR IRPF ${year}`,
    '',
    'DESPESAS DEDUTIVEIS',
    ['Tipo IRPF', 'Data', 'Descrição', 'CPF/CNPJ Prestador', 'Valor (R$)'].join(';'),
    ...deductibles.map((d) => [d.taxCategory, d.day, d.description, d.providerDoc, fmt(d.amount)].map(csvEscape).join(';')),
    '',
    `BENS E DIREITOS - SALDOS EM 31/12/${year}`,
    ['Conta', 'Moeda', 'Saldo em BRL (R$)'].join(';'),
    ...dec31Accounts.map((a) => [a.name, a.currency, fmt(a.balanceBrl)].map(csvEscape).join(';')),
  ];
  const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  downloadBlob(blob, `irpf-auxiliar-${year}.csv`);
}

