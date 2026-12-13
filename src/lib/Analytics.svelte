<script lang="ts">
  import {
    chatWithCopilot,
    type BankAccount,
    type CardInvoice,
    type CardPurchase,
    type CreditCard,
    type Currency,
    type DebtItem,
    type Investment,
    type LedgerEntry,
    type PlanSeries,
  } from './api';
  import {
    buildAnnualDre,
    buildDailyProjection,
    buildIrpfReport,
    buildMonthlyCalendar,
    buildNetWorthHistory,
    buildSankey,
    buildTopMerchants,
    buildWeekdayHeatmap,
    computeRunway,
    detectSubscriptions,
    type CalendarCell,
  } from './analytics';
  import { DEFAULT_FX_RATES, hideValues, money, shiftIsoMonth, taxCategoryLabels } from './finance';
  import { exportDreCsv, exportIrpfCsv } from './financeExport';

  export let accounts: BankAccount[], entries: LedgerEntry[], purchases: CardPurchase[];
  export let activity: LedgerEntry[], plans: PlanSeries[], invoices: CardInvoice[], cards: CreditCard[];
  export let investments: Investment[] = [], debts: DebtItem[] = [];
  export let fxRates: Record<Currency, number> = DEFAULT_FX_RATES;
  export let liquidBalance: number, reserveBalance: number;
  export let period: string, today: string;
  export let initialTab: 'Sankey' | 'Projeção' | 'DRE' | 'Assinaturas' | 'IRPF' | 'Copiloto' = 'Sankey';

  type AnalyticsTab = 'Sankey' | 'Projeção' | 'DRE' | 'Assinaturas' | 'IRPF' | 'Copiloto';
  const tabs: { id: AnalyticsTab; label: string }[] = [
    { id: 'Sankey', label: 'Fluxo & Sankey' },
    { id: 'Projeção', label: 'Projeção & Patrimônio' },
    { id: 'DRE', label: 'DRE & Comportamento' },
    { id: 'Assinaturas', label: 'Assinaturas & Calendário' },
    { id: 'IRPF', label: 'IRPF Brasil' },
    { id: 'Copiloto', label: '✨ Copiloto IA' },
  ];
  let tab: AnalyticsTab = initialTab;
  $: if (initialTab) tab = initialTab;

  // Sankey controls
  let sankeyRange: 'month' | 'quarter' | 'year' = 'month';
  $: sankeyItems = activity.filter((e) => {
    if (sankeyRange === 'month') return e.day.startsWith(period);
    if (sankeyRange === 'quarter') {
      const m1 = shiftIsoMonth(period, -2);
      return e.day.slice(0, 7) >= m1 && e.day.slice(0, 7) <= period;
    }
    return e.day.startsWith(period.slice(0, 4));
  });
  $: sankey = buildSankey(sankeyItems);

  // Projection & Net Worth History
  let horizonDays: 30 | 90 | 365 = 90;
  $: projection = buildDailyProjection(liquidBalance, plans, invoices, cards, today, horizonDays);
  $: nwHistory = buildNetWorthHistory({ accounts, entries, invoices, investments, debts, endMonth: period, fxRates });
  $: runway = computeRunway(liquidBalance + reserveBalance, activity, today);

  function linePoints(values: number[], width: number, height: number, padX = 24, padY = 18) {
    if (!values.length) return { polyline: '', zeroY: height - padY, min: 0, max: 1 };
    const min = Math.min(0, ...values);
    const max = Math.max(1, ...values);
    const span = Math.max(1, max - min);
    const step = values.length > 1 ? (width - padX * 2) / (values.length - 1) : 0;
    const pts = values.map((v, i) => {
      const x = padX + i * step;
      const y = height - padY - ((v - min) / span) * (height - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const zeroY = height - padY - ((0 - min) / span) * (height - padY * 2);
    return { polyline: pts.join(' '), zeroY, min, max };
  }

  $: projChart = linePoints(projection.points.map((p) => p.balance), 680, 190);
  $: nwChart = linePoints(nwHistory.map((p) => p.netWorth), 680, 190);

  // DRE & Behavioral
  let reportYear = period.slice(0, 4);
  $: availableYears = [...new Set([today.slice(0, 4), period.slice(0, 4), ...activity.map((e) => e.day.slice(0, 4))])].sort().reverse();
  $: dre = buildAnnualDre(activity, reportYear);
  $: yearItems = activity.filter((e) => e.day.startsWith(reportYear));
  $: topMerchants = buildTopMerchants(yearItems);
  $: weekdayHeat = buildWeekdayHeatmap(yearItems);

  // Subscriptions & Calendar
  $: subscriptions = detectSubscriptions(entries, purchases);
  $: totalSubMonthly = subscriptions.reduce((s, sub) => s + sub.lastAmount, 0);
  $: totalSubYearly = totalSubMonthly * 12;
  $: calendarCells = buildMonthlyCalendar(period, entries, plans, invoices, cards);
  let selectedDayCell: CalendarCell | null = null;

  // IRPF Brasil
  let irpfYear = period.slice(0, 4);
  $: irpf = buildIrpfReport({ year: irpfYear, accounts, entries, purchases, investments, fxRates });

  // AI Financial Copilot Chat
  let chatInput = '', chatBusy = false, chatError = '';
  let messages: { role: 'user' | 'assistant'; text: string; source?: string }[] = [];
  const quickQuestions = [
    'Faça um diagnóstico completo da minha saúde financeira atual',
    'Posso parcelar uma compra de R$ 2.500 em 5x sem apertar meu caixa?',
    'Onde meus gastos estão mais concentrados e onde posso economizar?',
    'Quanto gastei com alimentação?',
  ];

  async function askCopilot(promptText?: string) {
    const q = (promptText ?? chatInput).trim();
    if (!q || chatBusy) return;
    chatBusy = true;
    chatError = '';
    const historySnapshot = messages.slice(-6).map((m) => ({ role: m.role, text: m.text }));
    messages = [...messages, { role: 'user', text: q }];
    if (!promptText) chatInput = '';
    try {
      const res = await chatWithCopilot(q, historySnapshot);
      messages = [...messages, { role: 'assistant', text: res.answer, source: res.source }];
    } catch (e) {
      chatError = e instanceof Error ? e.message : 'Falha ao consultar o Copiloto.';
    } finally {
      chatBusy = false;
    }
  }

  function downloadDre() {
    exportDreCsv(reportYear, [
      ...dre.incomeRows.map((r) => ({ ...r, section: 'Entradas' })),
      ...dre.fixedRows.map((r) => ({ ...r, section: 'Gastos fixos' })),
      ...dre.variableRows.map((r) => ({ ...r, section: 'Gastos variáveis' })),
    ]);
  }

  function downloadIrpf() {
    const flat = irpf.byTaxCategory.flatMap(([tc, bucket]) =>
      bucket.items.map((item) => ({
        taxCategory: taxCategoryLabels[tc],
        day: item.day.split('-').reverse().join('/'),
        description: item.description,
        providerDoc: item.provider_doc || '',
        amount: item.amount,
      })),
    );
    exportIrpfCsv(irpfYear, flat, irpf.dec31Accounts);
  }
</script>

<section class="analytics-wrap">
  <header class="top-head">
    <div>
      <small>INTELIGÊNCIA FINANCEIRA</small>
      <h2>Análises, projeções e copiloto</h2>
    </div>
    <nav class="sub-tabs" aria-label="Relatórios e análises">
      {#each tabs as item}
        <button type="button" aria-pressed={tab === item.id} on:click={() => (tab = item.id)}>{item.label}</button>
      {/each}
    </nav>
  </header>

  {#if tab === 'Sankey'}
    <div class="sub-head">
      <div>
        <h3>Diagrama de Sankey · De onde vem e para onde vai seu dinheiro</h3>
        <small>Entradas {money(sankey.totalIncome, $hideValues)} · Saídas {money(sankey.totalExpenses, $hideValues)} · {sankey.savings > 0 ? `Sobra ${money(sankey.savings, $hideValues)}` : sankey.deficit > 0 ? `Déficit ${money(sankey.deficit, $hideValues)}` : 'Equilibrado'}</small>
      </div>
      <div class="pill-group">
        <button type="button" aria-pressed={sankeyRange === 'month'} on:click={() => (sankeyRange = 'month')}>Mês ({period.split('-').reverse().join('/')})</button>
        <button type="button" aria-pressed={sankeyRange === 'quarter'} on:click={() => (sankeyRange = 'quarter')}>Trimestre</button>
        <button type="button" aria-pressed={sankeyRange === 'year'} on:click={() => (sankeyRange = 'year')}>Ano {period.slice(0, 4)}</button>
      </div>
    </div>

    {#if sankey.nodes.length}
      <div class="svg-scroll">
        <svg viewBox={`0 0 ${sankey.width} ${sankey.height}`} class="sankey-svg" role="img" aria-label="Diagrama de fluxo de caixa Sankey">
          {#each sankey.links as link}
            <path d={link.path} fill={link.color} fill-opacity="0.28">
              <title>{link.label}: {money(link.amount, $hideValues)}</title>
            </path>
          {/each}
          {#each sankey.nodes as node}
            <rect x={node.x} y={node.y} width={node.side === 'center' ? 16 : 14} height={node.h} rx="4" fill={node.color} />
            {#if node.side === 'left'}
              <text x={node.x - 8} y={node.y + node.h / 2 - 2} text-anchor="end" class="svg-label">{node.label.slice(0, 22)}</text>
              <text x={node.x - 8} y={node.y + node.h / 2 + 11} text-anchor="end" class="svg-val">{money(node.amount, $hideValues)}</text>
            {:else if node.side === 'right'}
              <text x={node.x + 22} y={node.y + node.h / 2 - 2} text-anchor="start" class="svg-label">{node.label.slice(0, 22)}</text>
              <text x={node.x + 22} y={node.y + node.h / 2 + 11} text-anchor="start" class="svg-val">{money(node.amount, $hideValues)}</text>
            {/if}
          {/each}
        </svg>
      </div>
    {:else}
      <p class="empty">Registre entradas e despesas no período para visualizar o diagrama de fluxo de caixa.</p>
    {/if}

  {:else if tab === 'Projeção'}
    <div class="kpi-row">
      <article class="mini-kpi">
        <small>Runway (autonomia financeira)</small>
        <strong data-flow="income">{runway.months !== null ? `${runway.months.toFixed(1)} meses` : '—'}</strong>
        <small>Custo médio mensal (3m): {money(runway.avgMonthlyBurn, $hideValues)}</small>
      </article>
      <article class="mini-kpi">
        <small>Menor saldo projetado ({horizonDays}d)</small>
        <strong data-flow={projection.minPoint.balance < 0 ? 'expense' : 'income'}>{money(projection.minPoint.balance, $hideValues)}</strong>
        <small>Em {projection.minPoint.day.split('-').reverse().join('/')}</small>
      </article>
      <article class="mini-kpi">
        <small>Saldo previsto ao final de {horizonDays} dias</small>
        <strong data-flow={projection.endBalance < 0 ? 'expense' : 'income'}>{money(projection.endBalance, $hideValues)}</strong>
        <small>Considerando agenda e faturas abertas</small>
      </article>
    </div>

    {#if projection.firstNegativeDay}
      <div class="alert-box" role="alert">
        ⚠ <b>Alerta de vale de caixa:</b> pela sua agenda e faturas atuais, o saldo líquido fica negativo em <b>{projection.firstNegativeDay.split('-').reverse().join('/')}</b> (mínimo de {money(projection.minPoint.balance, $hideValues)}).
      </div>
    {/if}

    <div class="sub-head">
      <div>
        <h3>Curva de saldo projetado dia a dia</h3>
        <small>Acompanhe entradas futuras, contas fixas e vencimentos de faturas.</small>
      </div>
      <div class="pill-group">
        {#each [30, 90, 365] as days}
          <button type="button" aria-pressed={horizonDays === days} on:click={() => (horizonDays = days as 30 | 90 | 365)}>{days} dias</button>
        {/each}
      </div>
    </div>

    <div class="svg-scroll">
      <svg viewBox="0 0 680 190" class="line-svg" role="img" aria-label="Curva de saldo projetado">
        <line x1="24" y1={projChart.zeroY} x2="656" y2={projChart.zeroY} stroke="var(--line)" stroke-dasharray="4 4" />
        <polyline fill="none" stroke="#4940bb" stroke-width="2.5" points={projChart.polyline} />
        <text x="24" y="14" class="svg-val">Máx: {money(projChart.max, $hideValues)}</text>
        <text x="24" y="184" class="svg-val">Mín: {money(projChart.min, $hideValues)}</text>
      </svg>
    </div>

    <div class="sub-head">
      <div>
        <h3>Evolução do Patrimônio Líquido (12 meses)</h3>
        <small>Contas + investimentos descontando faturas em aberto e dívidas.</small>
      </div>
    </div>
    <div class="svg-scroll">
      <svg viewBox="0 0 680 190" class="line-svg" role="img" aria-label="Histórico de patrimônio líquido">
        <line x1="24" y1={nwChart.zeroY} x2="656" y2={nwChart.zeroY} stroke="var(--line)" stroke-dasharray="4 4" />
        <polyline fill="none" stroke="#10b981" stroke-width="2.75" points={nwChart.polyline} />
        <text x="24" y="14" class="svg-val">Topo: {money(nwChart.max, $hideValues)}</text>
        <text x="24" y="184" class="svg-val">Base: {money(nwChart.min, $hideValues)}</text>
      </svg>
    </div>
    <div class="nw-strip">
      {#each nwHistory as pt}
        <div class="nw-cell">
          <small>{pt.label}</small>
          <b data-flow={pt.netWorth < 0 ? 'expense' : 'income'}>{$hideValues ? '•••' : Math.round(pt.netWorth / 100).toLocaleString('pt-BR')}</b>
        </div>
      {/each}
    </div>

  {:else if tab === 'DRE'}
    <div class="sub-head">
      <div>
        <h3>DRE Pessoal Anual · {reportYear}</h3>
        <small>Entradas {money(dre.totalIncome, $hideValues)} · Saídas {money(dre.totalExpenses, $hideValues)} · Resultado {money(dre.totalNet, $hideValues)}</small>
      </div>
      <div class="pill-group">
        <select aria-label="Ano do relatório" bind:value={reportYear}>
          {#each availableYears as yr}<option value={yr}>{yr}</option>{/each}
        </select>
        <button type="button" on:click={downloadDre}>⬇ Exportar DRE (CSV)</button>
      </div>
    </div>

    <div class="table-wrap">
      <table class="dre-table">
        <thead>
          <tr>
            <th>Categoria</th>
            {#each ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'] as m}<th>{m}</th>{/each}
            <th>Total</th>
            <th>Média</th>
          </tr>
        </thead>
        <tbody>
          <tr class="group-row"><td colspan="15">Entradas</td></tr>
          {#each dre.incomeRows as r}
            <tr>
              <td>{r.category}</td>
              {#each r.months as val}<td>{val ? ($hideValues ? '••' : (val / 100).toLocaleString('pt-BR', { maximumFractionDigits: 0 })) : '—'}</td>{/each}
              <td data-flow="income"><b>{money(r.total, $hideValues)}</b></td>
              <td>{money(r.average, $hideValues)}</td>
            </tr>
          {/each}
          <tr class="group-row"><td colspan="15">Gastos fixos</td></tr>
          {#each dre.fixedRows as r}
            <tr>
              <td>{r.category}</td>
              {#each r.months as val}<td>{val ? ($hideValues ? '••' : (val / 100).toLocaleString('pt-BR', { maximumFractionDigits: 0 })) : '—'}</td>{/each}
              <td data-flow="expense"><b>{money(r.total, $hideValues)}</b></td>
              <td>{money(r.average, $hideValues)}</td>
            </tr>
          {/each}
          <tr class="group-row"><td colspan="15">Gastos variáveis</td></tr>
          {#each dre.variableRows as r}
            <tr>
              <td>{r.category}</td>
              {#each r.months as val}<td>{val ? ($hideValues ? '••' : (val / 100).toLocaleString('pt-BR', { maximumFractionDigits: 0 })) : '—'}</td>{/each}
              <td data-flow="expense"><b>{money(r.total, $hideValues)}</b></td>
              <td>{money(r.average, $hideValues)}</td>
            </tr>
          {/each}
          <tr class="total-row">
            <td><b>Resultado líquido</b></td>
            {#each dre.netTotals as val}<td data-flow={val < 0 ? 'expense' : 'income'}><b>{val ? ($hideValues ? '••' : (val / 100).toLocaleString('pt-BR', { maximumFractionDigits: 0 })) : '0'}</b></td>{/each}
            <td data-flow={dre.totalNet < 0 ? 'expense' : 'income'}><b>{money(dre.totalNet, $hideValues)}</b></td>
            <td>{money(Math.round(dre.totalNet / 12), $hideValues)}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="two-col-panels">
      <div class="inner-panel">
        <h4>Top 10 Estabelecimentos / Favorecidos ({reportYear})</h4>
        {#each topMerchants as m, idx}
          <div class="line">
            <span><b>{idx + 1}. {m.name}</b><small>{m.count} lançamento(s)</small></span>
            <strong data-flow="expense">{money(m.total, $hideValues)}</strong>
          </div>
        {:else}
          <p class="empty">Sem despesas neste ano.</p>
        {/each}
      </div>

      <div class="inner-panel">
        <h4>Mapa de calor por dia da semana ({reportYear})</h4>
        <small>Descubra em quais dias da semana seus gastos se concentram.</small>
        <div class="heatmap">
          {#each weekdayHeat as w}
            <div class="heat-cell" style:background={`rgba(220, 38, 38, ${0.08 + w.intensity * 0.55})`}>
              <b>{w.label}</b>
              <span>{money(w.total, $hideValues)}</span>
              <small>{w.count}x</small>
            </div>
          {/each}
        </div>
      </div>
    </div>

  {:else if tab === 'Assinaturas'}
    <div class="two-col-panels">
      <div class="inner-panel">
        <div class="sub-head compact">
          <div>
            <h3>Radar de assinaturas e recorrências</h3>
            <small>Custo mensal detectado: <b>{money(totalSubMonthly, $hideValues)}</b> · Anualizado: <b data-flow="expense">{money(totalSubYearly, $hideValues)}/ano</b></small>
          </div>
        </div>
        {#each subscriptions as sub (sub.key)}
          <div class="line">
            <div>
              <b>{sub.name}</b>
              {#if sub.priceHikePct}
                <span class="hike-badge">⚠ +{sub.priceHikePct}% vs. anterior</span>
              {/if}
              <small>{sub.category} · {sub.count} mês(es) · último em {sub.lastDay.split('-').reverse().join('/')}</small>
            </div>
            <div class="right-col">
              <strong data-flow="expense">{money(sub.lastAmount, $hideValues)}/mês</strong>
              <small>{money(sub.annualized, $hideValues)}/ano</small>
            </div>
          </div>
        {:else}
          <p class="empty">Assim que houver cobranças recorrentes em 2+ meses (ou categoria Assinaturas), o radar listará todas aqui com alertas de aumento.</p>
        {/each}
      </div>

      <div class="inner-panel">
        <h3>Calendário financeiro · {period.split('-').reverse().join('/')}</h3>
        <small>Clique em um dia para ver entradas, vencimentos e faturas.</small>
        <div class="cal-grid">
          {#each ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'] as wd}
            <div class="cal-head">{wd}</div>
          {/each}
          {#each calendarCells as cell (cell.iso)}
            {#if !cell.inMonth}
              <div class="cal-pad"></div>
            {:else}
              <button
                type="button"
                class="cal-day"
                class:today={cell.iso === today}
                class:selected={selectedDayCell?.iso === cell.iso}
                on:click={() => (selectedDayCell = cell)}
              >
                <span class="day-num">{cell.dayNumber}</span>
                {#if cell.income > 0}<span class="dot-in" title={'Entradas ' + money(cell.income, $hideValues)}>+{Math.round(cell.income / 100)}</span>{/if}
                {#if cell.expense > 0}<span class="dot-out" title={'Saídas ' + money(cell.expense, $hideValues)}>−{Math.round(cell.expense / 100)}</span>{/if}
              </button>
            {/if}
          {/each}
        </div>
        {#if selectedDayCell}
          <div class="day-detail">
            <b>Dia {selectedDayCell.iso.split('-').reverse().join('/')}</b>
            {#each selectedDayCell.items as it}
              <div class="line">
                <span>{it.label} <small>({it.status})</small></span>
                <b data-flow={it.flow}>{it.flow === 'income' ? '+' : '−'} {money(it.amount, $hideValues)}</b>
              </div>
            {:else}
              <small>Nenhuma movimentação ou vencimento neste dia.</small>
            {/each}
          </div>
        {/if}
      </div>
    </div>

  {:else if tab === 'IRPF'}
    <div class="sub-head">
      <div>
        <h3>Relatório auxiliar para IRPF Brasil · Ano-calendário {irpfYear}</h3>
        <small>Despesas dedutíveis marcadas, posição de Bens e Direitos em 31/12 e resumo Profissional/Livro-Caixa.</small>
      </div>
      <div class="pill-group">
        <select aria-label="Ano-calendário IRPF" bind:value={irpfYear}>
          {#each availableYears as yr}<option value={yr}>{yr}</option>{/each}
        </select>
        <button type="button" class="primary" on:click={downloadIrpf}>⬇ Exportar CSV IRPF</button>
      </div>
    </div>

    <div class="kpi-row">
      <article class="mini-kpi">
        <small>Total dedutível marcado ({irpfYear})</small>
        <strong data-flow="income">{money(irpf.deductiblesTotal, $hideValues)}</strong>
        <small>Saúde, educação, PGBL e livro-caixa</small>
      </article>
      <article class="mini-kpi">
        <small>Resultado Profissional / Serviços ({irpfYear})</small>
        <strong data-flow={irpf.proNet < 0 ? 'expense' : 'income'}>{money(irpf.proNet, $hideValues)}</strong>
        <small>Receitas {money(irpf.proIncome, $hideValues)} − Despesas {money(irpf.proExpenses, $hideValues)}</small>
      </article>
      <article class="mini-kpi">
        <small>Proventos / Rendimentos no ano</small>
        <strong data-flow="income">{money(irpf.yearDividends, $hideValues)}</strong>
        <small>Registrados na carteira de investimentos</small>
      </article>
    </div>

    <div class="two-col-panels">
      <div class="inner-panel">
        <h4>Despesas dedutíveis por ficha</h4>
        {#each irpf.byTaxCategory as [tc, bucket]}
          <div class="line">
            <div>
              <b>{taxCategoryLabels[tc]}</b>
              <small>{bucket.items.length} comprovante(s)</small>
            </div>
            <strong>{money(bucket.total, $hideValues)}</strong>
          </div>
        {:else}
          <p class="empty">Marque a opção "Dedutível no IRPF" nos seus lançamentos de saúde, educação ou previdência para consolidá-los aqui.</p>
        {/each}
      </div>

      <div class="inner-panel">
        <h4>Bens e Direitos · Saldos em 31/12/{irpfYear}</h4>
        {#each irpf.dec31Accounts as acc}
          <div class="line">
            <div><b>{acc.name}</b><small>{acc.currency}</small></div>
            <strong>{money(acc.balanceBrl, $hideValues)}</strong>
          </div>
        {:else}
          <p class="empty">Nenhuma conta ativa cadastrada.</p>
        {/each}
      </div>
    </div>

  {:else}
    <div class="copilot-box">
      <div class="sub-head compact">
        <div>
          <h3>✨ Copiloto Financeiro IA</h3>
          <small>Faça perguntas em português sobre seus gastos, saldo livre, compras parceladas ou saúde financeira.</small>
        </div>
      </div>

      <div class="quick-prompts">
        {#each quickQuestions as q}
          <button type="button" disabled={chatBusy} on:click={() => askCopilot(q)}>{q}</button>
        {/each}
      </div>

      <div class="chat-feed" aria-live="polite">
        {#each messages as msg}
          <div class="bubble" class:user={msg.role === 'user'}>
            <div class="bubble-text">{msg.text}</div>
            {#if msg.source}<small>via {msg.source === 'gemini' ? 'Gemini IA' : 'análise local dos seus dados'}</small>{/if}
          </div>
        {:else}
          <p class="empty">Escolha uma pergunta acima ou escreva qualquer dúvida sobre seu dinheiro abaixo.</p>
        {/each}
        {#if chatBusy}<div class="bubble"><small>Analisando seus dados financeiros…</small></div>{/if}
      </div>

      {#if chatError}<p role="alert" class="error-text">{chatError}</p>{/if}
      <form class="chat-form" on:submit|preventDefault={() => askCopilot()}>
        <label class="sr-only" for="copilot-q">Pergunte ao Copiloto Financeiro</label>
        <input id="copilot-q" type="text" bind:value={chatInput} placeholder="Ex.: Posso viajar gastando R$ 3.000 no próximo mês?" disabled={chatBusy} />
        <button type="submit" class="primary" disabled={chatBusy || chatInput.trim().length < 2}>Enviar</button>
      </form>
    </div>
  {/if}
</section>

<style>
  .analytics-wrap { background: var(--card, #fff); border: 1px solid var(--line, #dce1ec); border-radius: 18px; padding: clamp(1rem, 2vw, 1.55rem); margin-top: 1rem; }
  .top-head, .sub-head, .line { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  .sub-head { margin-top: 1.15rem; padding-top: 1rem; border-top: 1px solid var(--line); }
  .sub-head.compact { margin-top: 0; padding-top: 0; border-top: 0; }
  .sub-tabs, .pill-group { display: flex; gap: .4rem; flex-wrap: wrap; }
  h2 { font-size: 1.3rem; font-weight: 750; }
  h3 { font-size: 1.05rem; font-weight: 700; }
  h4 { font-size: .92rem; font-weight: 700; margin-bottom: .5rem; }
  small { display: block; color: var(--muted, #56647c); font-size: .78rem; }
  button, input, select { color: inherit; background: var(--card, #fff); border: 1px solid var(--line, #cbd3df); border-radius: 9px; padding: .48rem .75rem; font-size: .82rem; font-weight: 600; cursor: pointer; }
  button[aria-pressed=true], .primary { background: #4940bb; color: white; border-color: #4940bb; }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .svg-scroll { overflow-x: auto; margin-top: 1rem; }
  .sankey-svg { width: 100%; min-width: 640px; height: auto; display: block; }
  .line-svg { width: 100%; min-width: 520px; height: 195px; display: block; background: var(--soft); border-radius: 12px; }
  .svg-label { font-size: 11px; font-weight: 700; fill: currentColor; }
  .svg-val { font-size: 10px; fill: var(--muted, #56647c); }
  .kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: .85rem; margin-top: 1rem; }
  .mini-kpi { background: var(--soft); border: 1px solid var(--line); border-radius: 14px; padding: 1rem; display: grid; gap: .3rem; }
  .mini-kpi strong { font-size: 1.4rem; letter-spacing: -.03em; }
  .alert-box { margin-top: 1rem; padding: .9rem 1rem; border-radius: 12px; background: var(--finance-expense-soft); color: var(--finance-expense); font-size: .86rem; }
  .nw-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); gap: .4rem; margin-top: .75rem; }
  .nw-cell { background: var(--soft); border-radius: 8px; padding: .45rem; text-align: center; font-size: .78rem; }
  .table-wrap { overflow-x: auto; margin-top: 1rem; border: 1px solid var(--line); border-radius: 12px; }
  .dre-table { width: 100%; border-collapse: collapse; font-size: .78rem; white-space: nowrap; }
  .dre-table th, .dre-table td { padding: .5rem .55rem; border-bottom: 1px solid var(--line); text-align: right; }
  .dre-table th:first-child, .dre-table td:first-child { text-align: left; position: sticky; left: 0; background: var(--card); z-index: 1; }
  .dre-table .group-row td { background: var(--soft); font-weight: 700; text-transform: uppercase; font-size: .7rem; letter-spacing: .06em; color: var(--muted); }
  .dre-table .total-row td { background: var(--soft); }
  .two-col-panels { display: grid; gap: 1rem; margin-top: 1.25rem; }
  .inner-panel { border: 1px solid var(--line); border-radius: 14px; padding: 1rem; background: var(--card); min-width: 0; }
  .line { border-top: 1px solid var(--line); padding: .65rem 0; }
  .right-col { text-align: right; }
  .heatmap { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: .45rem; margin-top: .85rem; }
  .heat-cell { border-radius: 10px; padding: .65rem .35rem; text-align: center; display: grid; gap: .2rem; font-size: .72rem; }
  .hike-badge { display: inline-block; margin-left: .4rem; padding: .1rem .45rem; border-radius: 99px; font-size: .7rem; font-weight: 700; background: var(--finance-expense-soft); color: var(--finance-expense); }
  .cal-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: .3rem; margin-top: .75rem; }
  .cal-head { text-align: center; font-size: .72rem; font-weight: 700; color: var(--muted); padding: .25rem 0; }
  .cal-day { min-height: 58px; padding: .3rem; display: flex; flex-direction: column; align-items: flex-start; gap: .15rem; border-radius: 8px; font-size: .72rem; overflow: hidden; }
  .cal-day.today { border-color: #4940bb; background: var(--soft); }
  .cal-day.selected { outline: 2px solid #4940bb; }
  .day-num { font-weight: 700; }
  .dot-in { color: var(--finance-income); font-size: .66rem; font-weight: 700; }
  .dot-out { color: var(--finance-expense); font-size: .66rem; font-weight: 700; }
  .day-detail { margin-top: .9rem; padding-top: .8rem; border-top: 1px solid var(--line); }
  .copilot-box { display: grid; gap: 1rem; margin-top: 1rem; }
  .quick-prompts { display: flex; flex-wrap: wrap; gap: .45rem; }
  .quick-prompts button { font-size: .78rem; background: var(--soft); }
  .chat-feed { display: grid; gap: .65rem; max-height: 380px; overflow-y: auto; padding: .85rem; border-radius: 14px; background: var(--soft); border: 1px solid var(--line); }
  .bubble { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: .8rem 1rem; max-width: 90%; justify-self: start; }
  .bubble.user { background: #4940bb; color: white; border-color: #4940bb; justify-self: end; }
  .bubble-text { white-space: pre-wrap; font-size: .86rem; line-height: 1.5; }
  .chat-form { display: flex; gap: .6rem; }
  .chat-form input { flex: 1; }
  .empty { color: var(--muted); font-size: .86rem; margin-top: .75rem; }
  .error-text { color: var(--finance-expense); font-size: .82rem; }
  @media (min-width: 900px) { .two-col-panels { grid-template-columns: 1fr 1fr; } }
  @media (max-width: 600px) { .heatmap { grid-template-columns: repeat(2, 1fr); } }
</style>

