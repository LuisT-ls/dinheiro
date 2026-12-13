<script lang="ts">
  import { onMount, tick } from 'svelte';
  import {
    addEntry,
    deleteQuote,
    financeAction,
    getLedger,
    getQuoteHistory,
    getQuotes,
    restoreQuote,
    updateQuoteStatus,
    type BankAccount,
    type QuoteResponse,
    type QuoteRevision,
    type QuoteStatus,
  } from '$lib/api';
  import { financeToday } from '$lib/invoiceAlerts';
  import { lightDismiss } from '$lib/lightDismiss';
  import { gerarOrcamentoPDF } from '$lib/pdfGenerator';
  import Seo from '$lib/Seo.svelte';

  function handleGlobalKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape') closeDeleteDialog();
  }

  type FilterStatus = QuoteStatus | 'todos';

  const statuses: { value: QuoteStatus; label: string }[] = [
    { value: 'rascunho', label: 'Rascunho' },
    { value: 'enviado', label: 'Enviado' },
    { value: 'negociacao', label: 'Negociação' },
    { value: 'aprovado', label: 'Aprovado' },
    { value: 'recusado', label: 'Recusado' },
    { value: 'concluido', label: 'Concluído' },
  ];

  let quotes: QuoteResponse[] = [];
  let revisions: QuoteRevision[] = [];
  let loading = true;
  let error = '';
  let query = '';
  let filterStatus: FilterStatus = 'todos';
  let updatingId = '';
  let deletingId = '';
  let toast = '';
  let lastUpdated = '';
  let expandedHistoryId = '';
  let restoringRevisionId = '';
  let quotePendingDeletion: QuoteResponse | null = null;

  // Financeiro integration state
  let financeAccounts: BankAccount[] = [];
  let linkedQuoteIds = new Set<string>();
  let financeDialog: HTMLDialogElement;
  let quoteForFinance: QuoteResponse | null = null;
  let financeMode: 'entry' | 'plan' = 'entry';
  let financeAccountId = '';
  let financeDay = financeToday();
  let includePartsExpense = false;
  let financeBusy = false;
  let financeError = '';

  $: normalizedQuery = query.trim().toLocaleLowerCase('pt-BR');
  $: filteredQuotes = quotes.filter((quote) => {
    const matchesStatus = filterStatus === 'todos' || quote.status === filterStatus;
    if (!matchesStatus) return false;
    if (!normalizedQuery) return true;
    const searchable = [
      quote.id,
      quote.cliente.nome,
      quote.cliente.telefone,
      quote.cliente.identificador_aparelho,
      ...quote.itens.map((item) => item.nome),
    ]
      .filter(Boolean)
      .join(' ')
      .toLocaleLowerCase('pt-BR');
    return searchable.includes(normalizedQuery);
  });
  $: totalValue = quotes.reduce((sum, quote) => sum + quote.valor_total, 0);
  $: approvedValue = quotes
    .filter((quote) => quote.status === 'aprovado' || quote.status === 'concluido')
    .reduce((sum, quote) => sum + quote.valor_total, 0);
  $: attentionCount = quotes.filter((quote) => quote.status === 'rascunho' || quote.status === 'enviado' || quote.status === 'negociacao').length;
  $: hasFilters = Boolean(normalizedQuery) || filterStatus !== 'todos';
  $: deletedRevisions = revisions
    .filter((revision) => revision.acao === 'exclusao' && !quotes.some((quote) => quote.id === revision.quote_id))
    .filter((revision, index, all) => all.findIndex((item) => item.quote_id === revision.quote_id) === index);

  onMount(() => {
    const requestedStatus = new URLSearchParams(window.location.search).get('status') as QuoteStatus | null;
    if (requestedStatus && statuses.some((status) => status.value === requestedStatus)) {
      filterStatus = requestedStatus;
    }
    loadQuotes();
    void loadFinanceState();
  });

  async function loadFinanceState() {
    try {
      const ledger = await getLedger();
      financeAccounts = (ledger.accounts || []).filter((a) => !a.archived);
      linkedQuoteIds = new Set([
        ...(ledger.entries || []).map((e) => e.quote_id).filter(Boolean) as string[],
        ...(ledger.plans || []).flatMap((p) => p.rows.map((r) => r.quote_id).filter(Boolean) as string[]),
      ]);
    } catch {
      financeAccounts = [];
    }
  }

  async function openFinanceBridge(quote: QuoteResponse) {
    quoteForFinance = quote;
    financeMode = quote.status === 'concluido' ? 'entry' : 'plan';
    financeAccountId = financeAccounts[0]?.id || '';
    financeDay = financeToday();
    includePartsExpense = (quote.total_pecas || 0) > 0;
    financeError = '';
    await tick();
    financeDialog.showModal();
  }

  async function submitFinanceBridge() {
    if (!quoteForFinance || financeBusy) return;
    if (!financeAccountId && financeMode === 'entry') {
      financeError = 'Cadastre uma conta ativa na aba Financeiro antes de lançar.';
      return;
    }
    financeBusy = true;
    financeError = '';
    try {
      const q = quoteForFinance;
      const revenueCents = Math.round(q.valor_total * 100);
      const partsCents = Math.round((q.total_pecas || 0) * 100);
      const desc = `Orçamento ${shortId(q.id)} · ${q.cliente.nome}`;
      if (financeMode === 'entry') {
        await addEntry({
          account: financeAccountId,
          description: desc,
          category: 'Serviços',
          kind: 'entrada',
          day: financeDay,
          amount: revenueCents,
          scope: 'profissional',
          tags: ['orcamento'],
          quote_id: q.id,
        });
        if (includePartsExpense && partsCents > 0) {
          await addEntry({
            account: financeAccountId,
            description: `Peças · ${desc}`,
            category: 'Peças e insumos',
            kind: 'variável',
            day: financeDay,
            amount: partsCents,
            scope: 'profissional',
            tags: ['orcamento', 'pecas'],
            quote_id: q.id,
          });
        }
        toast = 'Orçamento lançado no Financeiro!';
      } else {
        await financeAction('plans', {
          description: desc,
          category: 'Serviços',
          kind: 'entrada',
          day: financeDay,
          amount: revenueCents,
          months: 1,
          method: 'debit',
          account: financeAccountId || null,
          scope: 'profissional',
          tags: ['orcamento'],
          quote_id: q.id,
        });
        if (includePartsExpense && partsCents > 0) {
          await financeAction('plans', {
            description: `Peças · ${desc}`,
            category: 'Peças e insumos',
            kind: 'variável',
            day: financeDay,
            amount: partsCents,
            months: 1,
            method: 'debit',
            account: financeAccountId || null,
            scope: 'profissional',
            tags: ['orcamento', 'pecas'],
            quote_id: q.id,
          });
        }
        toast = 'Recebimento agendado no Financeiro!';
      }
      financeDialog.close();
      await loadFinanceState();
      window.setTimeout(() => (toast = ''), 3500);
    } catch (reason) {
      financeError = reason instanceof Error ? reason.message : 'Não foi possível enviar para o Financeiro.';
    } finally {
      financeBusy = false;
    }
  }

  async function loadQuotes() {
    loading = true;
    error = '';
    try {
      const [loadedQuotes, loadedRevisions] = await Promise.all([getQuotes(), getQuoteHistory()]);
      quotes = loadedQuotes;
      revisions = loadedRevisions;
      lastUpdated = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' }).format(new Date());
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Não foi possível carregar o histórico.';
    } finally {
      loading = false;
    }
  }

  function formatDate(value: string) {
    return new Intl.DateTimeFormat('pt-BR', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(value));
  }

  function money(value: number) {
    return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(value || 0);
  }

  function statusLabel(status: QuoteStatus) {
    return statuses.find((item) => item.value === status)?.label ?? status;
  }

  function statusClass(status: QuoteStatus) {
    return {
      rascunho: 'bg-slate-100 text-slate-600 ring-slate-200',
      enviado: 'bg-sky-50 text-sky-700 ring-sky-200',
      negociacao: 'bg-amber-50 text-amber-700 ring-amber-200',
      aprovado: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
      recusado: 'bg-rose-50 text-rose-700 ring-rose-200',
      concluido: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
    }[status];
  }

  function statusDotClass(status: QuoteStatus) {
    return {
      rascunho: 'bg-slate-400',
      enviado: 'bg-sky-500',
      negociacao: 'bg-amber-500',
      aprovado: 'bg-emerald-500',
      recusado: 'bg-rose-500',
      concluido: 'bg-indigo-500',
    }[status];
  }

  function revisionLabel(action: QuoteRevision['acao']) {
    return {
      edicao: 'Edição salva',
      status: 'Status alterado',
      exclusao: 'Orçamento excluído',
      restauracao: 'Orçamento restaurado',
    }[action];
  }

  function revisionDotClass(action: QuoteRevision['acao']) {
    return {
      edicao: 'bg-indigo-500',
      status: 'bg-amber-500',
      exclusao: 'bg-rose-500',
      restauracao: 'bg-emerald-500',
    }[action];
  }

  function countFor(status: FilterStatus) {
    return status === 'todos' ? quotes.length : quotes.filter((quote) => quote.status === status).length;
  }

  function initials(name: string) {
    const parts = name.trim().split(/\s+/).filter(Boolean);
    return (parts[0]?.[0] ?? '?') + (parts.length > 1 ? parts[parts.length - 1][0] : '');
  }

  function shortId(id: string) {
    return `#${id.slice(0, 8).toUpperCase()}`;
  }

  function clearFilters() {
    query = '';
    filterStatus = 'todos';
  }

  async function changeStatus(quote: QuoteResponse, status: QuoteStatus) {
    if (quote.status === status) return;
    updatingId = quote.id;
    error = '';
    try {
      const updated = await updateQuoteStatus(quote.id, status);
      quotes = quotes.map((item) => (item.id === updated.id ? updated : item));
      toast = 'Status atualizado.';
      window.setTimeout(() => (toast = ''), 2500);
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Não foi possível atualizar o status.';
    } finally {
      updatingId = '';
    }
  }

  function requestDelete(quote: QuoteResponse) {
    quotePendingDeletion = quote;
  }

  function closeDeleteDialog() {
    if (!deletingId) quotePendingDeletion = null;
  }

  async function confirmDelete() {
    const quote = quotePendingDeletion;
    if (!quote) return;

    quotePendingDeletion = null;
    deletingId = quote.id;
    error = '';
    try {
      await deleteQuote(quote.id);
      quotes = quotes.filter((item) => item.id !== quote.id);
      revisions = await getQuoteHistory();
      toast = 'Orçamento removido com sucesso.';
      window.setTimeout(() => (toast = ''), 3500);
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Não foi possível excluir o orçamento.';
    } finally {
      deletingId = '';
    }
  }

  function historyFor(quoteId: string) {
    return revisions.filter((revision) => revision.quote_id === quoteId).slice(0, 6);
  }

  async function restoreRevision(revision: QuoteRevision) {
    if (!window.confirm(`Restaurar a versão de ${revision.cliente.nome} de ${formatDate(revision.alterado_em)}?`)) return;

    restoringRevisionId = revision.id;
    error = '';
    try {
      const restored = await restoreQuote(revision.quote_id, revision.id);
      quotes = [restored, ...quotes.filter((quote) => quote.id !== restored.id)];
      revisions = await getQuoteHistory();
      expandedHistoryId = restored.id;
      toast = 'Versão restaurada com sucesso.';
      window.setTimeout(() => (toast = ''), 3500);
    } catch (reason) {
      error = reason instanceof Error ? reason.message : 'Não foi possível restaurar a versão.';
    } finally {
      restoringRevisionId = '';
    }
  }

  function whatsappUrl(quote: QuoteResponse) {
    const digits = (quote.cliente.telefone || '').replace(/\D/g, '');
    const phone = digits ? (digits.startsWith('55') ? digits : `55${digits}`) : '';
    return `https://wa.me/${phone}?text=${encodeURIComponent(quote.mensagem_whatsapp)}`;
  }

  function resendWhatsApp(quote: QuoteResponse) {
    if (quote.cliente.telefone) {
      window.open(whatsappUrl(quote), '_blank', 'noopener,noreferrer');
    }
  }

  async function copyShareLink(quote: QuoteResponse) {
    if (!quote.share_token) {
      toast = 'Não foi possível gerar um link seguro para este orçamento.';
      window.setTimeout(() => (toast = ''), 3000);
      return;
    }
    const link = `${window.location.origin}/compartilhar/${encodeURIComponent(quote.id)}?token=${encodeURIComponent(quote.share_token)}`;
    try {
      await navigator.clipboard.writeText(link);
      toast = 'Link público copiado.';
    } catch {
      toast = 'Não foi possível copiar o link automaticamente.';
    }
    window.setTimeout(() => (toast = ''), 3000);
  }
</script>

<svelte:window on:keydown={handleGlobalKeydown} />

<Seo title="Histórico de orçamentos | Dinheiro" description="Acompanhe propostas, negociações, status e próximos passos em um só lugar." />

<div class="space-y-7 pb-4">
  <section class="flex flex-col justify-between gap-5 lg:flex-row lg:items-end">
    <div>
      <div class="flex items-center gap-2">
        <p class="eyebrow">Central de acompanhamento</p>
        {#if lastUpdated}<span class="hidden text-[11px] text-slate-400 sm:inline">Atualizado às {lastUpdated}</span>{/if}
      </div>
      <h1 class="mt-2 text-3xl font-extrabold tracking-[-0.055em] text-slate-950 sm:text-4xl">Histórico de orçamentos</h1>
      <p class="mt-2 max-w-2xl text-sm leading-6 text-slate-500">Encontre rapidamente uma proposta, acompanhe a negociação e retome o próximo passo.</p>
    </div>
    <a href="/" class="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-3 text-xs font-bold text-white transition hover:-translate-y-0.5 hover:bg-indigo-700"> <span class="text-base leading-none">+</span> Novo orçamento</a>
  </section>

  {#if error}<div class="flex items-start gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-medium text-rose-700"><span class="mt-0.5">!</span><span>{error}</span></div>{/if}
  {#if toast}<div class="fixed bottom-5 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-xl bg-slate-950 px-4 py-3 text-sm font-semibold text-white shadow-xl"><span class="grid h-5 w-5 place-items-center rounded-full bg-emerald-400 text-[11px] text-slate-950">✓</span>{toast}</div>{/if}

  {#if quotePendingDeletion}
    <!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
    <div class="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/60 px-4 py-6 backdrop-blur-sm" role="presentation" on:click={(e) => { if (e.target === e.currentTarget) closeDeleteDialog(); }}>
      <div class="relative w-full max-w-md rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl sm:p-6" role="dialog" aria-modal="true" aria-labelledby="delete-dialog-title" aria-describedby="delete-dialog-description">
        <button type="button" class="absolute right-3.5 top-3.5 grid h-8 w-8 place-items-center rounded-full text-xl leading-none text-slate-400 transition hover:bg-slate-100 hover:text-slate-700" aria-label="Fechar" title="Fechar" on:click={closeDeleteDialog}>&times;</button>
        <div class="flex items-start gap-3 pr-7">
          <span class="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-rose-100 text-xl text-rose-600" aria-hidden="true">!</span>
          <div class="min-w-0">
            <h2 id="delete-dialog-title" class="text-lg font-extrabold tracking-tight text-slate-950">Excluir este orçamento?</h2>
            <p id="delete-dialog-description" class="mt-1 text-sm leading-6 text-slate-500">Você está prestes a remover esta proposta da lista principal.</p>
          </div>
        </div>

        <div class="mt-5 rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div class="flex items-center justify-between gap-3">
            <div class="min-w-0"><p class="truncate text-sm font-bold text-slate-800">{quotePendingDeletion.cliente.nome}</p><p class="mt-1 text-xs text-slate-500">{shortId(quotePendingDeletion.id)} · {quotePendingDeletion.itens.length} serviço{quotePendingDeletion.itens.length === 1 ? '' : 's'}</p></div>
            <p class="shrink-0 text-sm font-extrabold text-slate-900">{money(quotePendingDeletion.valor_total)}</p>
          </div>
          <p class="mt-3 border-t border-slate-200 pt-3 text-xs leading-5 text-slate-500">A versão atual ficará guardada no histórico de alterações e poderá ser restaurada depois.</p>
        </div>

        <div class="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button type="button" class="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-bold text-slate-600 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900" on:click={closeDeleteDialog}>Cancelar</button>
          <button type="button" class="rounded-xl bg-rose-600 px-4 py-2.5 text-sm font-bold text-white transition hover:bg-rose-700" on:click={confirmDelete}>Excluir orçamento</button>
        </div>
      </div>
    </div>
  {/if}

  <section class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
    <div class="surface flex items-start justify-between p-4 sm:p-5">
      <div><p class="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">Propostas</p><p class="mt-2 text-2xl font-black tracking-tight text-slate-950">{quotes.length}</p><p class="mt-1 text-xs text-slate-500">no histórico</p></div>
      <span class="grid h-10 w-10 place-items-center rounded-xl bg-indigo-50 text-lg text-indigo-600">▤</span>
    </div>
    <div class="surface flex items-start justify-between p-4 sm:p-5">
      <div><p class="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">Valor em carteira</p><p class="mt-2 text-xl font-black tracking-tight text-slate-950">{money(totalValue)}</p><p class="mt-1 text-xs text-slate-500">soma das propostas</p></div>
      <span class="grid h-10 w-10 place-items-center rounded-xl bg-sky-50 text-lg text-sky-600">↗</span>
    </div>
    <div class="surface flex items-start justify-between p-4 sm:p-5">
      <div><p class="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">Aguardando ação</p><p class="mt-2 text-2xl font-black tracking-tight text-slate-950">{attentionCount}</p><p class="mt-1 text-xs text-slate-500">em aberto ou negociação</p></div>
      <span class="grid h-10 w-10 place-items-center rounded-xl bg-amber-50 text-lg text-amber-600">◷</span>
    </div>
    <div class="surface flex items-start justify-between p-4 sm:p-5">
      <div><p class="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">Aprovado / concluído</p><p class="mt-2 text-xl font-black tracking-tight text-slate-950">{money(approvedValue)}</p><p class="mt-1 text-xs text-slate-500">valor convertido</p></div>
      <span class="grid h-10 w-10 place-items-center rounded-xl bg-emerald-50 text-lg text-emerald-600">✓</span>
    </div>
  </section>

  {#if deletedRevisions.length > 0}
    <section class="surface border-rose-200/80 bg-rose-50/40 p-4 sm:p-5">
      <div class="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <p class="eyebrow text-rose-600">Recuperação</p>
          <h2 class="mt-1 text-base font-bold text-slate-900">Orçamentos excluídos recentemente</h2>
          <p class="mt-1 text-xs leading-5 text-slate-500">As versões ficam guardadas para você desfazer uma exclusão por engano.</p>
        </div>
        <span class="text-xs font-semibold text-rose-600">{deletedRevisions.length} recuperável{deletedRevisions.length === 1 ? '' : 'eis'}</span>
      </div>
      <div class="mt-4 grid gap-2 lg:grid-cols-2">
        {#each deletedRevisions as revision}
          <div class="flex flex-col gap-3 rounded-xl border border-rose-200 bg-white/80 p-3 sm:flex-row sm:items-center sm:justify-between">
            <div class="min-w-0">
              <p class="truncate text-sm font-bold text-slate-800">{revision.cliente.nome}</p>
              <p class="mt-1 text-xs text-slate-500">{revision.quantidade_itens} serviço{revision.quantidade_itens === 1 ? '' : 's'} · {money(revision.valor_total)} · excluído em {formatDate(revision.alterado_em)}</p>
            </div>
            <button type="button" class="action-button action-restore shrink-0" on:click={() => restoreRevision(revision)} disabled={restoringRevisionId === revision.id}>{restoringRevisionId === revision.id ? 'Restaurando...' : '↶ Restaurar'}</button>
          </div>
        {/each}
      </div>
    </section>
  {/if}

  <section class="surface p-4 sm:p-5">
    <div class="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
      <div><p class="eyebrow">Pipeline comercial</p><h2 class="mt-1 text-base font-bold text-slate-900">Veja onde cada proposta está</h2></div>
      <span class="text-xs font-semibold text-slate-400">{attentionCount} em andamento</span>
    </div>
    <div class="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
      {#each statuses.filter((status) => status.value !== 'recusado') as status}
        <button type="button" class:filter-active={filterStatus === status.value} class="pipeline-stage" on:click={() => (filterStatus = status.value)} aria-pressed={filterStatus === status.value}>
          <span class={`h-2 w-2 rounded-full ${statusDotClass(status.value)}`}></span>
          <span class="min-w-0 flex-1 truncate text-left">{status.label}</span>
          <strong>{countFor(status.value)}</strong>
        </button>
      {/each}
    </div>
  </section>

  <section class="surface overflow-hidden">
    <div class="border-b border-slate-100 px-4 py-4 sm:px-5">
      <div class="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <label class="relative block min-w-0 flex-1 lg:max-w-md">
          <span class="sr-only">Buscar orçamento</span>
          <span class="pointer-events-none absolute inset-y-0 left-3.5 flex items-center text-slate-400">⌕</span>
          <input class="field pl-10 pr-10" type="search" bind:value={query} placeholder="Buscar por cliente, projeto ou serviço..." />
          {#if query}<button type="button" class="absolute inset-y-0 right-3 flex items-center text-sm font-bold text-slate-400 hover:text-slate-700" on:click={() => (query = '')} aria-label="Limpar busca">×</button>{/if}
        </label>
        <div class="flex items-center gap-2">
          <span class="hidden text-xs font-semibold text-slate-400 sm:inline">{filteredQuotes.length} resultado{filteredQuotes.length === 1 ? '' : 's'}</span>
          <button type="button" class="inline-flex items-center gap-2 rounded-xl border border-slate-200 px-3 py-2.5 text-xs font-bold text-slate-600 transition hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700" on:click={loadQuotes} disabled={loading}><span class:animate-spin={loading}>↻</span> Atualizar</button>
        </div>
      </div>
      <div class="mt-4 -mx-1 flex gap-1 overflow-x-auto pb-1" role="tablist" aria-label="Filtrar por status">
        <button type="button" role="tab" class:filter-active={filterStatus === 'todos'} class="filter-pill" on:click={() => (filterStatus = 'todos')} aria-selected={filterStatus === 'todos'}>Todos <span>{countFor('todos')}</span></button>
        {#each statuses as status}
          <button type="button" role="tab" class:filter-active={filterStatus === status.value} class="filter-pill" on:click={() => (filterStatus = status.value)} aria-selected={filterStatus === status.value}><span class={`h-1.5 w-1.5 rounded-full ${statusDotClass(status.value)}`}></span>{status.label} <span>{countFor(status.value)}</span></button>
        {/each}
      </div>
    </div>

    {#if loading}
      <div class="divide-y divide-slate-100">
        {#each [1, 2, 3] as item}
          <div class="animate-pulse px-4 py-5 sm:px-5"><div class="flex gap-3"><div class="h-10 w-10 rounded-xl bg-slate-100"></div><div class="flex-1 space-y-2"><div class="h-4 w-48 rounded bg-slate-100"></div><div class="h-3 w-72 max-w-full rounded bg-slate-100"></div></div><div class="hidden h-10 w-28 rounded bg-slate-100 sm:block"></div></div></div>
        {/each}
      </div>
    {:else if quotes.length === 0}
      <div class="flex min-h-72 flex-col items-center justify-center px-6 py-12 text-center"><span class="grid h-14 w-14 place-items-center rounded-2xl bg-indigo-50 text-2xl text-indigo-500">▤</span><p class="mt-4 font-bold text-slate-800">Seu histórico está pronto para começar</p><p class="mt-1 max-w-sm text-sm leading-6 text-slate-500">Crie o primeiro orçamento e acompanhe tudo por aqui.</p><a href="/" class="mt-5 inline-flex items-center rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-bold text-white hover:bg-indigo-700">Criar primeiro orçamento</a></div>
    {:else if filteredQuotes.length === 0}
      <div class="flex min-h-60 flex-col items-center justify-center px-6 py-12 text-center"><span class="grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-xl text-slate-400">⌕</span><p class="mt-4 font-bold text-slate-800">Nenhum orçamento encontrado</p><p class="mt-1 max-w-sm text-sm leading-6 text-slate-500">Tente outro termo de busca ou remova o filtro de status.</p><button type="button" class="mt-4 text-xs font-bold text-indigo-600 hover:text-indigo-800" on:click={clearFilters}>Limpar filtros</button></div>
    {:else}
      <div class="divide-y divide-slate-100">
        {#each filteredQuotes as quote}
          <article class="group px-4 py-4 transition hover:bg-slate-50/70 sm:px-5 sm:py-5">
            <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
              <div class="flex min-w-0 items-start gap-3">
                <span class="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-slate-900 text-xs font-black tracking-wide text-white shadow-sm">{initials(quote.cliente.nome)}</span>
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <h2 class="truncate font-bold text-slate-900">{quote.cliente.nome}</h2>
                    <span class={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wider ring-1 ring-inset ${statusClass(quote.status)}`}><span class={`h-1.5 w-1.5 rounded-full ${statusDotClass(quote.status)}`}></span>{statusLabel(quote.status)}</span>
                    <span class="text-[11px] font-semibold text-slate-400">{shortId(quote.id)}</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
                    <span class="truncate">{quote.cliente.identificador_aparelho || 'Projeto não informado'}</span><span class="text-slate-300">·</span><span>{formatDate(quote.criado_em)}</span>
                  </div>
                  <div class="mt-2 flex flex-wrap items-center gap-2 text-[11px] font-medium text-slate-400">
                    <span class="rounded-md bg-slate-100 px-2 py-1 text-slate-500">{quote.itens.length} serviço{quote.itens.length === 1 ? '' : 's'}</span>
                    {#if quote.cliente.telefone}<span>{quote.cliente.telefone}</span>{:else}<span>Sem telefone</span>{/if}
                    {#if quote.observacoes}<span class="max-w-xs truncate text-indigo-500" title={quote.observacoes}>Com observações</span>{/if}
                    {#if quote.margem_percentual != null}<span class="text-emerald-600">Margem {quote.margem_percentual.toFixed(0)}%</span>{/if}
                    {#if linkedQuoteIds.has(quote.id)}<span class="rounded-md bg-emerald-50 px-2 py-0.5 font-bold text-emerald-700">No financeiro ✓</span>{/if}
                  </div>
                </div>
              </div>

              <div class="flex items-center justify-between gap-4 border-t border-slate-100 pt-3 lg:border-0 lg:pt-0">
                <div class="lg:text-right"><p class="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">Valor total</p><p class="mt-0.5 text-xl font-black tracking-tight text-slate-950">{money(quote.valor_total)}</p></div>
                <label class="min-w-36"><span class="sr-only">Status de {quote.cliente.nome}</span><select class="field py-2 text-xs font-bold" value={quote.status} on:change={(event) => changeStatus(quote, event.currentTarget.value as QuoteStatus)} disabled={updatingId === quote.id}><option disabled>{updatingId === quote.id ? 'Salvando...' : 'Alterar status'}</option>{#each statuses as status}<option value={status.value}>{status.label}</option>{/each}</select></label>
              </div>
            </div>

            <div class="mt-4 flex flex-col gap-3 border-t border-slate-100 pt-3 sm:flex-row sm:items-center sm:justify-between">
              <p class="hidden text-xs text-slate-400 sm:block">Última referência: {quote.observacoes ? 'há observações salvas' : 'sem observações adicionais'}</p>
              <div class="flex flex-wrap gap-2 sm:justify-end">
                <a href={`/?edit=${encodeURIComponent(quote.id)}`} class="action-button action-primary" title="Editar orçamento">✎ <span>Editar</span></a>
                {#if (quote.status === 'aprovado' || quote.status === 'concluido') && !linkedQuoteIds.has(quote.id)}
                  <button type="button" class="action-button action-whatsapp" on:click={() => openFinanceBridge(quote)} title="Enviar valor deste orçamento para o Financeiro">
                    $ <span>{quote.status === 'concluido' ? 'Lançar no financeiro' : 'Agendar no financeiro'}</span>
                  </button>
                {/if}
                <a href={`/?clone=${encodeURIComponent(quote.id)}`} class="action-button" title="Duplicar orçamento">⧉ <span>Duplicar</span></a>
                <button type="button" class="action-button action-pdf" on:click={() => gerarOrcamentoPDF(quote)} title="Baixar PDF">↓ <span>PDF</span></button>
                <button type="button" class="action-button" on:click={() => copyShareLink(quote)} title="Copiar link público">⌁ <span>Link</span></button>
                <button type="button" class="action-button action-whatsapp disabled:cursor-not-allowed disabled:opacity-40" on:click={() => resendWhatsApp(quote)} disabled={!quote.cliente.telefone} title={quote.cliente.telefone ? 'Reenviar pelo WhatsApp' : 'Telefone não informado'}>↗ <span>WhatsApp</span></button>
                <button type="button" class="action-button action-delete disabled:cursor-not-allowed disabled:opacity-50" on:click={() => requestDelete(quote)} disabled={deletingId === quote.id} title="Excluir orçamento">⌫ <span>{deletingId === quote.id ? 'Excluindo...' : 'Excluir'}</span></button>
                {#if historyFor(quote.id).length > 0}<button type="button" class="action-button action-history" on:click={() => (expandedHistoryId = expandedHistoryId === quote.id ? '' : quote.id)} title="Ver histórico de alterações">◷ <span>{expandedHistoryId === quote.id ? 'Fechar histórico' : 'Histórico'}</span></button>{/if}
              </div>
            </div>

            {#if expandedHistoryId === quote.id && historyFor(quote.id).length > 0}
              <div class="mt-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                <div class="flex items-center justify-between gap-3">
                  <div><p class="text-xs font-bold uppercase tracking-[0.12em] text-slate-500">Linha do tempo</p><p class="mt-1 text-xs text-slate-400">Restaure uma versão anterior se precisar desfazer uma alteração.</p></div>
                  <span class="text-[11px] font-semibold text-slate-400">{historyFor(quote.id).length} registros</span>
                </div>
                <div class="mt-4 space-y-3">
                  {#each historyFor(quote.id) as revision}
                    <div class="flex gap-3">
                      <span class={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${revisionDotClass(revision.acao)}`}></span>
                      <div class="min-w-0 flex-1 sm:flex sm:items-center sm:justify-between sm:gap-4">
                        <div><p class="text-xs font-bold text-slate-700">{revisionLabel(revision.acao)}</p><p class="mt-0.5 text-[11px] text-slate-500">{formatDate(revision.alterado_em)} · {statusLabel(revision.status)} · {money(revision.valor_total)}</p></div>
                        <button type="button" class="mt-2 text-[11px] font-bold text-indigo-600 hover:text-indigo-800 disabled:opacity-50 sm:mt-0" on:click={() => restoreRevision(revision)} disabled={restoringRevisionId === revision.id}>{restoringRevisionId === revision.id ? 'Restaurando...' : 'Restaurar esta versão'}</button>
                      </div>
                    </div>
                  {/each}
                </div>
              </div>
            {/if}
          </article>
        {/each}
      </div>
    {/if}
  </section>
</div>

<dialog bind:this={financeDialog} use:lightDismiss={financeBusy} class="finance-bridge-dialog" aria-labelledby="bridge-dialog-title" on:cancel={(e) => { if (financeBusy) e.preventDefault(); }}>
  <form on:submit|preventDefault={submitFinanceBridge} class="space-y-4">
    <div class="dialog-header">
      <h2 id="bridge-dialog-title" class="text-lg font-extrabold text-slate-950">Enviar orçamento ao Financeiro</h2>
      <button type="button" class="dialog-close" aria-label="Fechar" title="Fechar" disabled={financeBusy} on:click={() => financeDialog.close()}>&times;</button>
    </div>
    {#if quoteForFinance}
      <div class="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm">
        <p class="font-bold text-slate-800">{quoteForFinance.cliente.nome} · {shortId(quoteForFinance.id)}</p>
        <p class="mt-1 text-xs text-slate-500">Valor total: <b>{money(quoteForFinance.valor_total)}</b>{#if quoteForFinance.total_pecas > 0} · Peças: {money(quoteForFinance.total_pecas)}{/if}</p>
      </div>
      <fieldset disabled={financeBusy} class="space-y-3">
        <label class="block text-xs font-bold text-slate-600">
          Como registrar
          <select class="field mt-1" bind:value={financeMode}>
            <option value="entry">Lançar entrada imediatamente no extrato</option>
            <option value="plan">Agendar recebimento futuro na agenda</option>
          </select>
        </label>
        <label class="block text-xs font-bold text-slate-600">
          Conta bancária
          <select class="field mt-1" required={financeMode === 'entry'} bind:value={financeAccountId}>
            {#if financeMode === 'plan'}<option value="">Definir conta na baixa</option>{/if}
            {#each financeAccounts as acc}<option value={acc.id}>{acc.name}</option>{/each}
          </select>
        </label>
        {#if !financeAccounts.length}
          <p class="text-xs text-amber-700">Você ainda não possui contas ativas no <a href="/financeiro" class="underline font-bold">Financeiro</a>.</p>
        {/if}
        <label class="block text-xs font-bold text-slate-600">
          {financeMode === 'entry' ? 'Data do recebimento' : 'Data prevista'}
          <input type="date" class="field mt-1" required bind:value={financeDay} />
        </label>
        {#if quoteForFinance.total_pecas > 0}
          <label class="flex items-center gap-2 text-xs font-semibold text-slate-700">
            <input type="checkbox" bind:checked={includePartsExpense} />
            Também registrar custo de peças ({money(quoteForFinance.total_pecas)}) como despesa profissional
          </label>
        {/if}
        {#if financeError}<p role="alert" class="text-xs font-semibold text-rose-600">{financeError}</p>{/if}
        <div class="flex justify-end gap-2 pt-2">
          <button type="button" class="action-button" on:click={() => financeDialog.close()}>Cancelar</button>
          <button type="submit" class="action-button action-primary" disabled={financeBusy || (financeMode === 'entry' && !financeAccounts.length)}>
            {financeBusy ? 'Enviando…' : financeMode === 'entry' ? 'Lançar no financeiro' : 'Agendar recebimento'}
          </button>
        </div>
      </fieldset>
    {/if}
  </form>
</dialog>

<style lang="postcss">
  .filter-pill {
    @apply inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-xs font-bold text-slate-500 transition hover:bg-slate-100 hover:text-slate-800;
  }

  .filter-pill span:last-child {
    @apply rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-400;
  }

  .filter-active {
    @apply bg-slate-900 text-white hover:bg-slate-900 hover:text-white;
  }

  .filter-active span:last-child {
    @apply bg-white/15 text-white;
  }

  .action-button {
    @apply inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-[11px] font-bold text-slate-600 transition hover:-translate-y-px hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700;
  }

  .action-primary {
    @apply border-indigo-600 bg-indigo-600 text-white hover:border-indigo-700 hover:bg-indigo-700 hover:text-white;
  }

  .action-pdf {
    @apply border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100;
  }

  .action-whatsapp {
    @apply border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100;
  }

  .action-delete {
    @apply border-rose-200 bg-rose-50 text-rose-600 hover:bg-rose-100;
  }

  .action-history {
    @apply border-slate-300 bg-slate-50 text-slate-600 hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700;
  }

  .action-restore {
    @apply border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100;
  }

  .pipeline-stage {
    @apply inline-flex min-w-0 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-3 text-xs font-bold text-slate-600 transition hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700;
  }

  .pipeline-stage strong {
    @apply ml-auto rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500;
  }

  .pipeline-stage.filter-active {
    @apply border-slate-900 bg-slate-900 text-white hover:bg-slate-900;
  }

  .pipeline-stage.filter-active strong {
    @apply bg-white/15 text-white;
  }

  .finance-bridge-dialog {
    @apply m-auto w-[min(94vw,460px)] rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl;
  }

  .finance-bridge-dialog:modal {
    overscroll-behavior: contain;
  }

  .finance-bridge-dialog::backdrop {
    background: rgba(15, 23, 42, 0.55);
    overflow: hidden;
    overscroll-behavior: contain;
  }
</style>
