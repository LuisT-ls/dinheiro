<script lang="ts">
  import type { BankAccount, CreditCard, CardInvoice } from './api';
  import { money } from './finance';
  export let accounts: BankAccount[], cards: CreditCard[], invoices: CardInvoice[];
  export let balances: Map<string,number>, busy: boolean;
  export let create: () => void, transfer: () => void;
  export let manage: (action:'edit'|'clear'|'delete'|'archive', account:BankAccount) => void;
  export let statement: (account:BankAccount) => void, spend: (account:BankAccount) => void;
  export let credit: (account:BankAccount, card:CreditCard) => void;
  let archived=false, search='';
  function dismissMenu(node: HTMLDetailsElement) {
    const outside = (event: PointerEvent) => {
      if (!node.contains(event.target as Node)) node.open=false;
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key==='Escape' && node.open) {
        node.open=false;
        node.querySelector('summary')?.focus();
      }
    };
    document.addEventListener('pointerdown',outside);
    node.addEventListener('keydown',escape);
    return {destroy() {
      document.removeEventListener('pointerdown',outside);
      node.removeEventListener('keydown',escape);
    }};
  }
  $: active=accounts.filter(a=>!a.archived);
  $: archivedCount=accounts.length-active.length;
  $: visible=accounts.filter(a=>Boolean(a.archived)===archived && a.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  $: total=active.reduce((sum,a)=>sum+(balances.get(a.id)||0),0);
  const icons={
    edit:'m4 16-1 5 5-1L20 8l-4-4zm9-9 4 4',
    archive:'M3 3h18v5H3zM5 8v12h14V8m-10 4h6',
    clear:'m3 14 11-11 7 7-11 11H8zm5-5 7 7m-5 5h11',
    delete:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'
  };
  const labels={edit:'Editar conta',archive:'Arquivar conta',clear:'Limpar extrato',delete:'Excluir conta'};
</script>

<section aria-labelledby="accounts-title">
  <header>
    <div><h2 id="accounts-title">Suas contas</h2><p>Saldo disponível e cartões vinculados, no mesmo lugar.</p></div>
    <div class="actions"><button disabled={active.length<2 || busy} on:click={transfer} title={active.length<2?'Cadastre duas contas ativas para transferir':undefined}>⇄ Transferir</button><button class="primary" disabled={busy} on:click={create}>＋ Adicionar conta</button></div>
  </header>
  {#if accounts.length}
  <div class="summary"><div><small>Disponível nas contas ativas</small><strong class:negative={total<0}>{money(total)}</strong></div><span>{active.length} {active.length===1?'conta ativa':'contas ativas'}</span></div>
  <div class="tools">
    <div class="switch" aria-label="Situação das contas"><button aria-pressed={!archived} on:click={()=>archived=false}>Ativas <span>{active.length}</span></button><button aria-pressed={archived} on:click={()=>archived=true}>Arquivadas <span>{archivedCount}</span></button></div>
    {#if accounts.length>4 || search}<input type="search" placeholder="Buscar conta" aria-label="Buscar conta pelo nome" bind:value={search}/>{/if}
  </div>
  <div class="grid">
    {#each visible as account (account.id)}
    {@const linked=cards.filter(c=>c.account===account.id)}
    <article>
      <div class="card-heading"><span class="avatar" aria-hidden="true">{account.name.trim().slice(0,2).toLocaleUpperCase()}</span><h3>{account.name}</h3>
        <details class="options" use:dismissMenu><summary aria-label={'Gerenciar '+account.name} title="Gerenciar conta">•••</summary>
          <div class="icon-actions">{#each Object.entries(icons) as [action,path]}
            <button disabled={busy} title={action==='archive' && account.archived?'Reativar conta':labels[action]} aria-label={(action==='archive' && account.archived?'Reativar conta':labels[action])+' '+account.name}
              class:destructive={action==='delete' || action==='clear'} on:click={()=>manage(action as 'edit'|'clear'|'delete'|'archive',account)}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path}/></svg>
            </button>{/each}</div>
        </details>
      </div>
      <div class="bank-balance"><small>Saldo em conta</small><strong class:negative={(balances.get(account.id)||0)<0}>{money(balances.get(account.id)||0)}</strong></div>
      <div class="card-actions"><button on:click={()=>statement(account)}>Ver extrato →</button>{#if !account.archived}<button class="spend" disabled={busy} on:click={()=>spend(account)}>Registrar gasto</button>{/if}</div>
      {#if linked.length}
      <div class="credit"><h4>Crédito vinculado</h4>
      {#each linked as card}
      {@const outstanding=invoices.filter(i=>i.card===card.id && !i.paid).sort((a,b)=>a.due.localeCompare(b.due))[0]}
      <button class="credit-link" on:click={()=>credit(account,card)}>
        <div><b>{card.name}</b><span aria-hidden="true">↗</span></div>
        <div><small>Limite disponível</small><strong>{money(card.limit-card.used)}</strong></div>
        <progress max={card.limit} value={card.used} aria-label={'Limite utilizado de '+card.name}></progress>
        <small data-flow={outstanding?'expense':undefined}>{outstanding?'Próxima fatura · '+money(outstanding.amount)+' · '+outstanding.due.split('-').reverse().join('/'):'Nenhuma fatura pendente'}</small>
      </button>
      {/each}</div>
      {/if}
    </article>
    {:else}<div class="empty"><h3>{search?'Nenhuma conta encontrada':archived?'Nenhuma conta arquivada':'Todas as contas estão arquivadas'}</h3><p>{search?'Tente outro nome.':archived?'As contas arquivadas ficam disponíveis aqui para consulta.':'Abra Arquivadas para reativar uma conta ou cadastre uma nova.'}</p>{#if search}<button on:click={()=>search=''}>Limpar busca</button>{/if}</div>{/each}
  </div>
  {:else}<div class="empty"><h3>Adicione sua primeira conta</h3><p>Informe o nome e o saldo atual para começar a registrar entradas e gastos.</p><button class="primary" on:click={create}>Adicionar conta</button></div>{/if}
</section>

<style>
header,.actions,.tools,.summary,.card-heading,.card-actions,.credit-link>div{display:flex;align-items:center;justify-content:space-between;gap:.75rem}
header,.tools{flex-wrap:wrap}header{margin-bottom:1.5rem}h2{font-size:1.65rem;font-weight:750;letter-spacing:-.04em}p,small{color:var(--muted,#56647c)}p{font-size:.9rem;margin-top:.35rem}small{display:block;font-size:.78rem}
button,input,summary{font:inherit;color:inherit}button,input{border:1px solid var(--line,#dce1ec);background:var(--card,#fff);border-radius:10px;padding:.65rem .9rem;font-size:.85rem}
button{cursor:pointer;font-weight:600;min-height:44px}button:hover:not(:disabled){border-color:#8775d5;background:var(--soft,#f5f4fc)}button:disabled{opacity:.5;cursor:not-allowed}.primary{background:#5544bd;color:white;border-color:#5544bd}.primary:hover:not(:disabled){background:#47369f}
.summary{padding:1.4rem 1.6rem;border:1px solid var(--line,#dce1ec);border-radius:16px;background:var(--card,#fff);margin-bottom:1.5rem;flex-wrap:wrap}.summary strong{display:block;font-size:2rem;letter-spacing:-.04em}.summary>span{color:var(--muted,#56647c);font-size:.85rem}
.tools{margin-bottom:1rem}.switch{display:flex;gap:.25rem}.switch button{background:transparent;border-color:transparent}.switch button[aria-pressed=true]{background:var(--soft,#eeeaf9);border-color:var(--line,#dce1ec)}.switch span{font-size:.75rem;margin-left:.5rem;color:var(--muted,#56647c)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr));gap:1.25rem;align-items:start}
article{border:1px solid var(--line,#dce1ec);border-radius:18px;background:var(--card,#fff);overflow:visible;padding:1.25rem}
.avatar{display:grid;place-items:center;width:40px;height:40px;border-radius:12px;background:var(--soft,#efecfa);font-size:.8rem;font-weight:750;flex-shrink:0}h3{font-weight:700;font-size:1rem;overflow-wrap:anywhere}.card-heading h3{flex:1}
.bank-balance{margin:1.6rem 0 1.25rem}.bank-balance strong{display:block;font-size:1.8rem;letter-spacing:-.04em;font-weight:700}.negative{color:var(--finance-expense)}
.card-actions{flex-wrap:wrap}.card-actions button{flex:1}.spend{color:var(--finance-expense);background:var(--finance-expense-soft)}
.credit{border-top:1px solid var(--line,#dce1ec);margin-top:1.25rem;padding-top:1rem}h4{font-size:.72rem;font-weight:600;color:var(--muted,#56647c);margin-bottom:.6rem}
.credit-link{width:100%;text-align:left;background:var(--soft,#f7f8fc);border:0;margin-top:.5rem;padding:1rem}.credit-link>div+div{margin-top:.7rem}.credit-link strong{font-size:.95rem}progress{width:100%;height:5px;accent-color:#8775d5;display:block;margin:.65rem 0}.credit-link>small{font-size:.72rem}
.options{position:relative}.options summary{list-style:none;cursor:pointer;padding:.6rem;min-width:44px;min-height:44px;text-align:center;border-radius:8px}.options summary::-webkit-details-marker{display:none}.options[open] summary{background:var(--soft,#f5f4fc)}
.icon-actions{position:absolute;right:0;top:100%;z-index:5;display:flex;gap:.25rem;padding:.5rem;background:var(--card,#fff);border:1px solid var(--line,#dce1ec);border-radius:12px;box-shadow:0 8px 24px #0002}
.icon-actions button{padding:.6rem;width:44px}.icon-actions svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}.destructive{color:var(--finance-expense)}
.empty{grid-column:1/-1;text-align:center;border:1px dashed var(--line,#dce1ec);border-radius:16px;padding:3rem 1.5rem}.empty p{max-width:30rem;margin:.7rem auto 1rem}
@media(min-width:1100px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:480px){.actions{width:100%}.actions button{flex:1}.summary{padding:1.2rem}article{padding:1rem}}
</style>
