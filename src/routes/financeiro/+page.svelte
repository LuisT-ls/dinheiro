<script lang="ts">
  import { currencyInput } from "$lib/currencyInput";
  import { financeToday, closedUnpaidInvoices, invoiceReminder } from "$lib/invoiceAlerts";
  import Accounts from "$lib/Accounts.svelte";
  import Cards from "$lib/Cards.svelte";
  import type { CreditCard, CardPurchase, CardInvoice } from "$lib/api";
  import Planning from "$lib/Planning.svelte";
  import { financeAction, type CategoryBudget, type PlanSeries } from "$lib/api";
  import { onMount, tick } from 'svelte';
  import { getLedger, addAccount, addEntry, editAccount, removeAccountData, type BankAccount, type LedgerEntry } from '$lib/api';
  import { accountBalances, history, labels, money, summary } from '$lib/finance';

  const sections = ['Visão geral', 'Movimentações', 'Contas', 'Cartões', 'Planejamento'];
  let section = 'Visão geral';
  async function navigate(next: string, target?: string) {
    section = next;
    await tick();
    document.getElementById(target || 'finance-content')?.focus();
  }
  async function quickEntry(type: LedgerEntry['kind']) {
    await openForm(active.length || cards.length ? 'entry' : 'account');
    kind = type;
  }
  function shiftMonth(offset: number) {
    const [year, number] = period.split('-').map(Number);
    const next = new Date(year, number - 1 + offset, 1);
    month = next.getFullYear() + '-' + String(next.getMonth()+1).padStart(2,'0');
  }
  $: categoryOptions = [...new Set(['Alimentação','Moradia','Transporte','Saúde','Lazer',...budgets.map(b=>b.category),...activity.map(e=>e.category || 'Sem categoria')])].sort();
  $: upcoming = [
    ...plans.flatMap(p => p.rows.filter(r => !r.settled).map(r => ({day:r.day, name:r.description, amount:r.amount, estimated:r.estimated, target:'Planejamento',flow:r.kind==='entrada'?'income':'expense'}))),
    ...invoices.filter(i => !i.paid).map(i => ({day:i.due, name:'Fatura · '+(cards.find(c=>c.id===i.card)?.name || 'Cartão'),amount:i.amount,estimated:false, target:'Cartões',flow:'expense'}))
  ].sort((a,b)=>a.day.localeCompare(b.day)).slice(0,4);
  let accounts: BankAccount[] = [], entries: LedgerEntry[] = [];
  let ready = false, busy = false, error = '', feedback = '', storage: string | undefined;
  let filterAccount = '', filterKind = '', search = '';
  let today = financeToday();
  let cardsPanel: Cards;
  $: closingAlerts = closedUnpaidInvoices(invoices, today);
  let month = today.slice(0,7), day = today, account = '', destination = '', description = '', name = '';
  let opening: number | undefined = 0, amount: number | undefined;
  let kind: LedgerEntry['kind'] = 'entrada';
  type Form = 'account' | 'entry' | 'transfer' | 'edit' | 'clear' | 'delete';
  let cards: CreditCard[] = [], purchases: CardPurchase[] = [], invoices: CardInvoice[] = [];
  let plans: PlanSeries[] = [], budgets: CategoryBudget[] = [];
  let creditAccount = '', selectedCard = '';
  let paymentMethod: 'debit' | 'credit' = 'debit', expenseCard = '', purchaseRequest = '';
  let expenseInstallments = 1;
  let category = '', filterCategory = '', editing: LedgerEntry | undefined;
  $: active = accounts.filter(a => !a.archived);
  $: eligible = accounts.filter(a => !a.archived || editing?.account === a.id || editing?.destination === a.id);
  let selected: BankAccount | undefined;
  $: affected = selected ? entries.filter(e => e.account === selected?.id || e.destination === selected?.id) : [];
  let form: Form = 'entry', dialog: HTMLDialogElement, formError = '';

  $: period = month || today.slice(0,7);
  $: purchasesAsEntries = purchases.map(p => ({...p, account:p.card}));
  let activity: LedgerEntry[];
  $: activity = [...entries, ...purchasesAsEntries];
  $: monthly = activity.filter(e => e.day.startsWith(period)).sort((a,b) => b.day.localeCompare(a.day));
  $: statement = monthly.filter(e => (!filterAccount || e.account === filterAccount || e.destination === filterAccount || (e.card && cards.find(c => c.id === e.card)?.account === filterAccount))
    && (!filterCategory || (!e.invoice && (e.kind === 'fixo' || e.kind === 'variável') && (e.category || 'Sem categoria').toLowerCase() === filterCategory.toLowerCase())) && (!filterKind || e.kind === filterKind) && e.description.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  $: totals = summary(monthly.filter(e => !e.invoice));
  $: expenses = totals.fixo + totals.variável;
  $: balances = accountBalances(accounts, entries);
  $: chart = history(entries, period);
  $: peak = Math.max(1, ...chart.flatMap(m => [m.income, m.expenses]));
  $: names = new Map([...accounts,...cards].map(a => [a.id, a.name]));
  $: if (destination === account || !destination) destination = eligible.find(a => a.id !== account)?.id ?? '';

  async function load() {
    busy = true; error = '';
    try {
      ({ accounts, entries, storage, plans, budgets, cards, purchases, invoices } = await getLedger());
      ready = true;
    } catch (reason) { error = reason instanceof Error ? reason.message : 'Falha ao carregar o financeiro.'; }
    finally { busy = false; }
  }
  onMount(() => {
    void load();
    const refresh = () => {
      today = financeToday();
      if (document.visibilityState === 'visible' && !busy && !document.querySelector('dialog[open]')) {
        void load();
      }
    };
    const timer = window.setInterval(refresh, 60_000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  });

  async function payFromAlert(invoice: CardInvoice) {
    creditAccount = '';
    selectedCard = invoice.card;
    await navigate('Cartões', 'credit');
    if (active.length) await cardsPanel.registerPayment(invoice);
  }

  async function openForm(next: Form, target?: BankAccount, entry?: LedgerEntry) {
    form = next; formError = ''; feedback = ''; name = ''; description = ''; opening = 0;
    amount = undefined; kind = 'entrada'; day = today; account = filterAccount || accounts[0]?.id || '';
    expenseInstallments=1; paymentMethod='debit'; expenseCard=cards.find(c=>c.account===account)?.id || cards[0]?.id || ''; purchaseRequest=crypto.randomUUID();
    editing = entry; category = ''; selected = target;
    account = active.find(a => a.id === filterAccount)?.id || active[0]?.id || '';
    if (entry) {
      paymentMethod=entry.card?'credit':'debit';
      expenseCard=entry.card || expenseCard;
      expenseInstallments=purchases.find(p=>p.id===entry.id)?.installments || 1;
      account = entry.card ? active.find(a=>a.id===cards.find(c=>c.id===entry.card)?.account)?.id || active[0]?.id || '' : entry.account;
      day = entry.day; kind = entry.kind; description = entry.description;
      destination = entry.destination || ''; amount = entry.amount / 100; category = entry.category || '';
    }
    if (target) { name = target.name; opening = target.opening / 100; }
    await tick();
    dialog.showModal();
  }

  async function save() {
    if (busy) return;
    busy = true; formError = '';
    try {
      if (form === 'edit' && selected) {
        const updated = { ...selected, name: name.trim(), opening: Math.round((opening ?? 0) * 100) };
        await editAccount(selected.id, { name: updated.name, opening: updated.opening, archived: updated.archived });
        accounts = accounts.map(a => a.id === updated.id ? updated : a);
        feedback = 'Conta atualizada.';
      } else if ((form === 'clear' || form === 'delete') && selected) {
        const id = selected.id;
        await removeAccountData(id, form === 'clear');
        entries = entries.filter(e => e.account !== id && e.destination !== id);
        if (form === 'delete') {
          accounts = accounts.filter(a => a.id !== id);
          cards = cards.map(c => c.account === id ? {...c, account:null} : c);
          if (creditAccount === id) creditAccount = '';
          if (filterAccount === id) filterAccount = '';
        }
        feedback = form === 'clear' ? 'Movimentações removidas.' : 'Conta excluída.';
      } else if (form === 'account') {
        const created = await addAccount({ name: name.trim(), opening: Math.round((opening ?? 0) * 100) });
        accounts = [...accounts, created];
        feedback = 'Conta cadastrada.';
      } else if (form==='entry' && editing && (kind==='fixo' || kind==='variável')) {
        await financeAction('cards/expenses/'+editing.id, {
          source:editing.card?'purchases':'entries', method:paymentMethod,
          account:paymentMethod==='debit'?account:null, card:paymentMethod==='credit'?expenseCard:null,
          description:description.trim(), category:category.trim() || 'Sem categoria', day,kind,
          amount:Math.round((amount ?? 0)*100), installments:expenseInstallments
        }, 'PUT');
        await load(); month=day.slice(0,7); filterAccount=''; filterKind=''; filterCategory=''; search='';
        feedback='Lançamento atualizado.';
      } else if (form==='entry' && !editing && kind!=='entrada' && paymentMethod==='credit') {
        await financeAction('cards/'+expenseCard+'/purchases', {
          request_id:purchaseRequest, description:description.trim(), category:category.trim() || 'Sem categoria',
          day, kind, amount:Math.round((amount ?? 0)*100), installments:1
        });
        await load(); month=day.slice(0,7); filterAccount=''; filterKind=''; filterCategory=''; search='';
        feedback='Gasto registrado na fatura do cartão.';
      } else {
        const transfer = form === 'transfer';
        const payload = { category: category.trim() || "Sem categoria", account, day, description: description.trim() || 'Transferência entre contas',
          kind: transfer ? 'transferência' as const : kind, amount: Math.round((amount ?? 0) * 100),
          ...(transfer ? { destination } : {}) };
        const created = editing ? await financeAction<LedgerEntry>('entries/' + editing.id, payload, 'PUT') : await addEntry(payload);
        entries = editing ? entries.map(e => e.id === created.id ? created : e) : [...entries, created]; month = created.day.slice(0,7);
        filterKind = ''; search = ''; filterAccount = '';
        filterCategory = ''; feedback = editing ? 'Lançamento atualizado.' : transfer ? 'Transferência registrada nas duas contas.' : 'Lançamento registrado.';
      }
      dialog.close();
      if (form==='entry' || form==='transfer') void navigate('Movimentações','statement');
    } catch (reason) { formError = reason instanceof Error ? reason.message : 'Falha ao salvar.'; }
    finally { busy = false; }
  }
  async function archive(a: BankAccount) {
    busy = true; error = '';
    try {
      await editAccount(a.id, {...a, archived: !a.archived});
      accounts = accounts.map(item => item.id === a.id ? {...a, archived: !a.archived} : item);
      feedback = a.archived ? 'Conta reativada.' : 'Conta arquivada.';
    } catch (e) { error = e instanceof Error ? e.message : 'Falha ao atualizar.'; }
    finally { busy = false; }
  }
</script>

<datalist id="finance-categories">{#each categoryOptions as option}<option value={option}></option>{/each}</datalist>
<svelte:head><title>Dashboard financeiro | Dinheiro</title></svelte:head>
<div class="finance-app"><div class="head page-heading">
  <div><p class="over">Seu dinheiro, em dia</p><h1>Financeiro</h1></div>
  {#if ready}<div class="actions"><label class="sr-only" for="month">Mês do dashboard</label><button aria-label="Mês anterior" on:click={()=>shiftMonth(-1)}>‹</button><input id="month" type="month" bind:value={month} on:blur={() => month ||= today.slice(0,7)} /><button aria-label="Próximo mês" on:click={()=>shiftMonth(1)}>›</button>
    <button class="primary" on:click={() => openForm(active.length || cards.length ? 'entry' : 'account')}>＋ {active.length || cards.length ? 'Novo lançamento' : 'Cadastrar primeira conta'}</button></div>{/if}
</div>
<nav class="section-nav" aria-label="Seções do financeiro">{#each sections as item}<button aria-current={section===item?'page':undefined} on:click={()=>navigate(item)}>{item}{#if item==='Cartões' && closingAlerts.length}<span class="alert-count" aria-label={closingAlerts.length+' faturas aguardando pagamento'}>{closingAlerts.length}</span>{/if}</button>{/each}</nav>
<div id="finance-content" tabindex="-1">
{#if feedback}<p role="status" class="notice">{feedback}</p>{/if}
{#if error}<p role="alert">{error}</p><button on:click={load}>Tentar novamente</button>{/if}
{#if !ready && busy}<p>Carregando dashboard…</p>{/if}
{#if ready}
{#if closingAlerts.length}
<section class="invoice-alerts" aria-labelledby="invoice-alert-title">
  <h2 id="invoice-alert-title">Faturas para pagar <span class="alert-count">{closingAlerts.length}</span></h2>
  <p role="status">{closingAlerts.length===1?'Uma fatura fechada aguarda pagamento.':closingAlerts.length+' faturas fechadas aguardam pagamento.'}</p>
  {#each closingAlerts as invoice (invoice.id)}
    <div class="invoice-alert">
      <div><strong>{cards.find(card=>card.id===invoice.card)?.name || 'Cartão de crédito'} · {invoiceReminder(invoice,today)}</strong>
        <small>Fechamento {invoice.closing.split('-').reverse().join('/')} · Vencimento {invoice.due.split('-').reverse().join('/')}</small>
      </div>
      <strong data-flow="expense">{money(invoice.amount)}</strong>
      <button disabled={busy} on:click={()=>payFromAlert(invoice)}>{active.length?'Registrar pagamento':'Ver fatura'}</button>
    </div>
  {/each}
</section>
{/if}
{#if section==='Visão geral'}
{#if !accounts.length && !cards.length}<section class="welcome"><div><h2>Seu controle financeiro começa aqui</h2><p>Cadastre sua conta e informe o saldo atual para acompanhar as próximas movimentações.</p></div><button class="primary" on:click={()=>openForm('account')}>Adicionar minha conta</button></section>{/if}
<div class="metrics">
  <article class="balance"><p>Saldo consolidado</p><strong>{money([...balances.values()].reduce((s,v) => s+v,0))}</strong><small>{accounts.length} {accounts.length === 1 ? 'conta cadastrada' : 'contas cadastradas'}</small></article>
  <article><p><i class="income-icon">↙</i> Entradas</p><strong data-flow="income">{money(totals.entrada)}</strong><small>Recebimentos do mês</small></article>
  <article><p><i class="expense-icon">↗</i> Gastos</p><strong data-flow="expense">{money(expenses)}</strong><small>Inclui compras no crédito</small></article>
  <article><p><i class="purple">≈</i> Resultado mensal</p><strong data-flow={totals.entrada-expenses<0?'expense':totals.entrada-expenses>0?'income':'neutral'}>{money(totals.entrada-expenses)}</strong><small>Entradas menos gastos</small></article>
</div>
<div class="quick-actions"><button data-flow="expense" on:click={()=>quickEntry('variável')}><span>↗</span> Registrar gasto</button><button data-flow="income" on:click={()=>quickEntry('entrada')}><span>↙</span> Registrar entrada</button><button disabled={active.length<2} on:click={()=>openForm('transfer')}><span>⇄</span> Transferir</button><button on:click={()=>navigate('Planejamento')}><span>◷</span> Planejar o mês</button></div>
<div class="analysis-grid">
<section class="panel"><div class="head"><div><p class="over">Últimos seis meses</p><h2>Fluxo de caixa</h2></div>
<div class="legend"><span>● Entradas</span><span>● Saídas</span></div></div>
<div class="chart">{#each chart as m}
  <button class="column" aria-label={m.key + ', entradas ' + money(m.income) + ', saídas ' + money(m.expenses)} aria-pressed={month === m.key} title={money(m.income) + ' em entradas · ' + money(m.expenses) + ' em saídas'} on:click={() => month = m.key}>
    <span class="bars"><i style:height={m.income / peak * 100 + '%'}></i><i style:height={m.expenses / peak * 100 + '%'}></i></span><b>{m.label}</b>
  </button>{/each}</div>
{#if !chart.some(m => m.income || m.expenses)}<small>Os lançamentos aparecerão no gráfico assim que forem registrados.</small>{/if}
</section>
<section class="panel"><p class="over">Despesas do mês</p><h2>Composição dos gastos</h2>
  {#each ['fixo','variável'] as k}
    {@const value = k === 'fixo' ? totals.fixo : totals.variável}
    <div class="split"><span>{k === 'fixo' ? 'Fixos' : 'Variáveis'}</span><b data-flow="expense">{money(value)}</b></div>
    <div class="track"><i class:variable={k === 'variável'} style:width={(expenses ? value / expenses * 100 : 0) + '%'}></i></div>
  {/each}
</section>
</div>
<section class="panel upcoming"><div class="head"><div><p class="over">Acompanhe de perto</p><h2>Próximos compromissos</h2></div><button on:click={()=>navigate('Planejamento')}>Abrir agenda →</button></div>
{#each upcoming as item}<button class="due-row" on:click={()=>navigate(item.target)}><span><b>{item.name}</b><small>{item.day.split('-').reverse().join('/')} · {item.estimated && item.flow==='income'?'Recebimento previsto':item.day<today?'Em atraso':'Pendente'}</small></span><strong data-flow={item.flow}>{item.flow==='income'?'+':'−'} {money(item.amount)} →</strong></button>{:else}<div class="empty">Tudo em dia. Seus próximos agendamentos e faturas aparecerão aqui.</div>{/each}
</section>
{/if}
{#if section==='Contas'}
<Accounts {accounts} {cards} {invoices} {balances} {busy}
  create={()=>openForm('account')} transfer={()=>openForm('transfer')}
  manage={(action,a)=>action==='archive'?archive(a):openForm(action,a)}
  statement={a=>{filterAccount=a.id;filterKind='';filterCategory='';search='';void navigate('Movimentações','statement');}}
  spend={async a=>{await openForm('entry');account=a.id;kind='variável';}}
  credit={(a,c)=>{creditAccount=a.id;selectedCard=c.id;void navigate('Cartões','credit');}} />
{/if}
{#if section==='Cartões'}
<Cards bind:this={cardsPanel} bind:selectedAccount={creditAccount} bind:selectedCard {cards} {purchases} {invoices} {accounts} {load} {today} />
{/if}
{#if section==='Planejamento'}
<Planning {cards} {accounts} {entries} budgetEntries={activity.filter(e => !e.invoice)} {plans} {budgets} {period} {today} {load} balance={[...balances.values()].reduce((a,b) => a+b,0)} inspect={(c) => {filterCategory=c; filterAccount=''; filterKind=''; search=''; void navigate('Movimentações','statement');}} />
{/if}
{#if section==='Movimentações'}
<section class="panel" id="statement" tabindex="-1"><div class="head"><div><p class="over">Movimentações</p><h2>Extrato mensal</h2></div><small>{statement.length} {statement.length === 1 ? 'registro' : 'registros'}</small></div>
{#if filterCategory}<button on:click={() => filterCategory = ''}>{filterCategory} ×</button>{/if}
<div class="filters"><input aria-label="Buscar por descrição" placeholder="Buscar por descrição" type="search" bind:value={search} />
<select aria-label="Filtrar por conta" bind:value={filterAccount}><option value="">Todas as contas</option>{#each accounts as a}<option value={a.id}>{a.name}</option>{/each}</select>
<select aria-label="Filtrar por tipo" bind:value={filterKind}><option value="">Todos os tipos</option>{#each Object.entries(labels) as [key,label]}<option value={key}>{label}</option>{/each}</select></div>
{#each statement as e}<div class="row"><div>{#if e.invoice}<b>{e.description}</b>{:else}<button aria-label={'Editar ' + e.description} on:click={() => openForm(e.kind === 'transferência' ? 'transfer' : 'entry', undefined, e)}>{e.description} ✎</button>{/if}<small>{e.day.split('-').reverse().join('/')} · {names.get(e.account)}{e.destination ? ' → ' + names.get(e.destination) : ''} · {e.card ? "Compra no crédito" : e.invoice ? "Pagamento de fatura" : labels[e.kind]} · {e.category || "Sem categoria"}</small></div>
<strong data-flow={e.kind==='transferência'?'neutral':e.kind==='entrada'?'income':'expense'}>{e.kind === 'transferência' ? (filterAccount ? (filterAccount === e.account ? '−' : '+') : '⇄') : e.kind === 'entrada' ? '+' : '−'} {money(e.amount)}</strong></div>
{:else}<div class="empty">{monthly.length ? 'Nenhuma movimentação corresponde aos filtros.' : 'Nenhuma movimentação neste mês.'}
{#if search || filterAccount || filterKind}<button on:click={() => {search = ''; filterAccount = ''; filterKind = '';}}>Limpar filtros</button>{/if}</div>{/each}
</section>
{/if}
{/if}

</div></div>
<dialog bind:this={dialog} aria-labelledby="dialog-title" on:cancel={(event) => {if (busy) event.preventDefault();}}>
<form on:submit|preventDefault={save}><h2 id="dialog-title">{editing ? 'Editar lançamento' : { account: 'Nova conta', entry: 'Novo lançamento', transfer: 'Transferir entre contas', edit: 'Editar conta', clear: 'Limpar extrato', delete: 'Excluir conta' }[form]}</h2>
<fieldset disabled={busy}>
{#if (form === 'clear' || form === 'delete') && selected}
<p><strong>{selected.name}</strong> · {affected.length} movimentação(ões) em todos os meses.</p>
<p>{form === 'clear' ? 'O saldo da conta voltará ao valor inicial de ' + money(selected.opening) + '.' : 'A conta, seu saldo inicial e suas movimentações serão excluídos.'}</p>
{#if affected.some(e => e.destination)}<p>As transferências vinculadas também sairão do extrato das outras contas e seus saldos serão recalculados.</p>{/if}
{#if form === 'delete' && cards.some(c => c.account === selected?.id)}<p>Os cartões vinculados passarão a ser independentes e manterão as compras e faturas.</p>{/if}
<p>Esta ação é permanente.</p>
{:else if form === 'account' || form === 'edit'}
<label>Nome da conta<input required maxlength="80" bind:value={name} placeholder="Ex. Conta corrente" /></label>
<label>Saldo inicial (R$)<input required type="text" inputmode="decimal" placeholder="R$ 0,00" use:currencyInput={{ value: opening, change: v => opening = v, min: -999999999.99, max: 999999999.99 }} /></label>
{:else}
{#if form === 'entry'}<label>Tipo<select bind:value={kind}>{#each Object.entries(labels).filter(([key]) => key !== 'transferência' && !(editing && (editing.kind==='fixo' || editing.kind==='variável') && key==='entrada')) as [key,label]}<option value={key}>{label}</option>{/each}</select></label>{/if}
{#if form==='entry' && kind!=='entrada'}
<label>Forma de pagamento<select bind:value={paymentMethod}><option value="debit">Conta corrente · débito</option><option value="credit">Crédito · fatura do cartão</option></select></label>
{/if}
{#if form==='entry' && kind!=='entrada' && paymentMethod==='credit'}
<label>Cartão de crédito<select required bind:value={expenseCard}><option disabled value="">Selecione um cartão</option>{#each cards as c}<option value={c.id}>{c.name}</option>{/each}</select></label>
{#if !cards.length}<small>Cadastre um cartão na seção Cartões e faturas.</small>{/if}
{:else}<label>{form === 'transfer' ? 'Conta de origem' : 'Conta'}<select bind:value={account}>{#each eligible as a}<option value={a.id}>{a.name}</option>{/each}</select></label>{/if}
{#if form === 'transfer'}<label>Conta de destino<select bind:value={destination}>{#each eligible.filter(a => a.id !== account) as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
{/if}
{#if form==='entry' && paymentMethod==='credit' && kind!=='entrada' && editing}<label>Parcelas<input type="number" required min="1" max="48" bind:value={expenseInstallments}/></label>{/if}
{#if editing && ((editing.kind==='fixo' || editing.kind==='variável') || editing.card)}<small>A alteração recalcula o débito na conta e as parcelas do cartão. No débito, o valor total será lançado na data informada.</small>{/if}
{#if form !== 'transfer'}<label>Categoria<input maxlength="60" list="finance-categories" bind:value={category} placeholder="Ex. Alimentação" /></label>{/if}
<label>Valor (R$)<input required type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: v => amount = v, min: .01, max: 999999999.99 }} /></label>
<label>Data<input type="date" max={paymentMethod==='credit'?today:undefined} required bind:value={day} /></label>
<label>Descrição {form === 'transfer' ? '(opcional)' : ''}<input required={form !== 'transfer'} maxlength="160" bind:value={description} /></label>
{#if form === 'transfer' && amount && amount > 0}<div class="preview"><b>Saldos após a transferência</b><small>{names.get(account)} · {money((balances.get(account) ?? 0) - Math.round(amount * 100))}</small><small>{names.get(destination)} · {money((balances.get(destination) ?? 0) + Math.round(amount * 100))}</small></div>{/if}
{/if}
{#if formError}<p role="alert">{formError}</p>{/if}
<div class="actions"><button type="button" on:click={() => dialog.close()}>Cancelar</button><button class="primary" class:danger={form === 'clear' || form === 'delete'}>{busy ? 'Salvando…' : form === 'clear' ? 'Limpar extrato' : form === 'delete' ? 'Excluir conta' : form === 'transfer' ? 'Confirmar transferência' : 'Salvar'}</button></div>
</fieldset></form></dialog>
<style>
  .alert-count {display:inline-grid;place-items:center;min-width:1.35rem;padding:.1rem .35rem;margin-left:.4rem;border-radius:99px;font-size:.75rem;background:var(--finance-expense-soft);color:var(--finance-expense)}
  .invoice-alerts {border:1px solid var(--line);border-left:4px solid var(--finance-expense-chart);background:var(--card);border-radius:14px;padding:1.25rem;margin-bottom:1.5rem}
  .invoice-alerts h2 {font-size:1rem}.invoice-alerts>p {font-size:.85rem;color:var(--muted);margin:.3rem 0 .8rem}
  .invoice-alert {display:flex;align-items:center;gap:1rem;flex-wrap:wrap;border-top:1px solid var(--line);padding:.85rem 0}.invoice-alert>div {flex:1;min-width:min(100%,240px)}.invoice-alert>div>strong {font-size:.9rem}.invoice-alert small {margin-top:.3rem}

  .finance-app {--card:#fff;--line:#e0e5ed;--soft:#f6f7fb;--muted:#5e6b80}
  .page-heading {padding-bottom:1.5rem}
  .section-nav {display:flex;gap:.3rem;overflow:auto;border-bottom:1px solid var(--line);margin-bottom:1.5rem}
  .section-nav button {white-space:nowrap;border:0;border-radius:0;padding:1rem;background:transparent;color:var(--muted)}
  .section-nav button[aria-current=page] {color:#6250c9;border-bottom:3px solid #7560db}
  .notice {background:var(--soft);border-left:3px solid #368b70;border-radius:8px;padding:1rem;margin-bottom:1rem}
  .welcome {display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap;padding:1.5rem;background:var(--soft);border-radius:16px}
  .welcome p {max-width:38rem;margin-top:.5rem;color:var(--muted)}
  .quick-actions {display:grid;grid-template-columns:repeat(4,1fr);gap:.75rem;margin:1.5rem 0}
  .quick-actions button {display:flex;align-items:center;gap:.75rem;padding:1rem;text-align:left}
  .quick-actions span {display:grid;place-items:center;border-radius:10px;background:var(--soft);width:2rem;height:2rem;font-size:1.2rem}
  .due-row {display:flex;align-items:center;justify-content:space-between;gap:1rem;width:100%;text-align:left;border:0;border-top:1px solid var(--line);border-radius:0;padding:1rem 0}
  .upcoming .head {margin-bottom:1rem}
  .row>div>button {border:0;background:transparent;text-align:left;padding:.25rem 0;font-size:1rem}
  :global(html.dark) .finance-app {--card:#172032;--line:#354158;--soft:#202b40;--muted:#b6c3d9}
  @media(max-width:640px) {.quick-actions {grid-template-columns:1fr 1fr}.page-heading .actions {width:100%}.section-nav {margin-inline:-1rem;padding-inline:.5rem}.section-nav button {padding:.85rem .65rem}.metrics {gap:.6rem}}


  button.danger {background:#a42137;color:white;border-color:#a42137}
  .head,.actions,.split,.row,.legend {display:flex;align-items:center;justify-content:space-between;gap:.75rem;flex-wrap:wrap}
  h1 {font-size:clamp(2rem,4vw,3rem);font-weight:800;letter-spacing:-.055em;line-height:1.15}
  h2 {font-weight:750;font-size:1.3rem;letter-spacing:-.035em}
  .over {color:#616697;font-size:.68rem;font-weight:750;text-transform:uppercase;letter-spacing:.13em;margin-bottom:.35rem}
  .metrics,.analysis-grid,.filters {display:grid;gap:1rem;margin-top:1.25rem}
  .metrics {grid-template-columns:repeat(auto-fit,minmax(min(100%,215px),1fr))}
  .metrics article,.panel,dialog {background:var(--card,#fff);border:1px solid var(--line,#dce1ec);border-radius:18px;padding:clamp(1rem,2vw,1.55rem)}
  .metrics article {display:grid;gap:.65rem;align-content:space-between;min-height:145px}
  .metrics p {font-weight:650;font-size:.9rem}.metrics strong {font-size:clamp(1.4rem,2.2vw,2rem);letter-spacing:-.05em}
  .metrics .balance {background:linear-gradient(120deg,#272557,#463da1);color:white;border:0}.balance small {color:#dbdafa}
  small {display:block;color:var(--muted,#56647c);font-size:.78rem}
  .panel {margin-top:1rem;min-width:0}.analysis-grid .panel {margin:0}
  .income-icon,.expense-icon,.purple {display:inline-grid;place-items:center;width:1.6rem;height:1.6rem;border-radius:.6rem;font-style:normal;margin-right:.25rem}
  .income-icon {background:var(--finance-income-soft);color:var(--finance-income)}.expense-icon {background:var(--finance-expense-soft);color:var(--finance-expense)}.purple {background:#ece8ff;color:#523b91}
  button,input,select {background:var(--card,#fff);color:inherit;border:1px solid var(--line,#cbd3df);border-radius:9px;padding:.57rem .8rem;font-size:.85rem}
  button {font-weight:650}button:hover:not(:disabled),button[aria-pressed=true] {border-color:#7771d9}button:disabled {opacity:.48;cursor:not-allowed}
  .primary {background:#4940bb;color:white;border-color:#4940bb}
  .chart {display:flex;height:132px;gap:6px;margin:1rem 0 .5rem;background:repeating-linear-gradient(to top,transparent 0 31px,var(--line,#e5e8ef) 32px)}
  .column {display:flex;flex:1;min-width:0;flex-direction:column;align-items:center;background:transparent;padding:0;border:1px solid transparent}
  .column b {font-size:.72rem}.bars {display:flex;align-items:flex-end;justify-content:center;flex:1;width:100%;gap:3px}.bars i {width:23%;max-width:16px;background:var(--finance-income-chart);border-radius:4px 4px 0 0}.bars i+i {background:var(--finance-expense-chart)}
  .legend {font-size:.75rem}.legend span:first-child {color:var(--finance-income)}.legend span+span {color:var(--finance-expense)}
  .split {margin-top:1.2rem}.track {height:8px;background:var(--line,#edf0f5);border-radius:8px;margin-top:.5rem;overflow:hidden}.track i {display:block;background:var(--finance-expense-chart);height:100%}.track .variable {background:var(--finance-expense-chart);opacity:.55}
  .panel>small {margin-top:1rem}.filters {grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));margin-bottom:1rem}.empty,.preview {background:var(--soft,#f5f6fa);padding:1rem;border-radius:10px;font-size:.88rem}.empty button {margin-left:.5rem}
  .row {border-top:1px solid var(--line,#e3e6ee);padding:.85rem 0;overflow-wrap:anywhere}
  dialog {width:min(94vw,440px);max-height:90vh;margin:auto;color:inherit} dialog::backdrop {background:#10163088}fieldset,label {display:grid;gap:.4rem}fieldset {gap:.85rem;margin-top:1rem}label {font-size:.85rem;font-weight:650}
  :global(html.dark) {--card:#172032;--line:#354158;--soft:#202b40;--muted:#b6c3d9;--income:#91ddc6;--out:#ffb898}
  :global(html.dark) .over {color:#b9b8ed}
  @media(min-width:850px){.analysis-grid {grid-template-columns:1.65fr 1fr}}
</style>
