<script lang="ts">
  import { tick } from 'svelte';
  import { financeAction, type BankAccount, type CreditCard, type CardInvoice, type CardPurchase } from './api';
  import { money } from './finance';
  import { currencyInput } from './currencyInput';

  export let cards: CreditCard[], purchases: CardPurchase[], invoices: CardInvoice[], accounts: BankAccount[];
  export let selectedAccount = '';
  export let selectedCard = '';
  export let today: string, load: () => Promise<void>;
  let dialog: HTMLDialogElement, mode: 'card'|'purchase'|'pay'|'link'='card';
  let name='', category='', day='', amount: number | undefined, closing=25, due: number | undefined, installments=1;
  let kind: 'fixo'|'variável'='variável', account='', requestId='', target: CardInvoice | undefined;
  let busy=false, error='', notice='';
  $: visibleCards = selectedAccount ? cards.filter(c => c.account === selectedAccount) : cards;
  $: card = visibleCards.find(c=>c.id===selectedCard) ?? visibleCards[0];
  $: linked = accounts.find(a => a.id === card?.account);
  $: linkOptions = accounts.filter(a => !a.archived || a.id === card?.account);
  $: bills = invoices.filter(i=>i.card===card?.id).sort((a,b)=>a.closing.localeCompare(b.closing));
  $: active = accounts.filter(a=>!a.archived);

  const dateLabel = (d:string) => d.split('-').reverse().join('/');
  function suggestDueDay(closingDay: number) {
    if (!Number.isInteger(closingDay) || closingDay < 1 || closingDay > 31) return;
    const [year, month] = today.split('-').map(Number);
    const lastDay = new Date(year, month, 0).getDate();
    due = new Date(year, month - 1, Math.min(closingDay, lastDay) + 7).getDate();
  }
  function installment(p: CardPurchase, invoice: CardInvoice) {
    const months = (d:string) => Number(d.slice(0,4))*12+Number(d.slice(5,7));
    const offset=months(invoice.closing)-months(p.first_closing);
    if (p.card!==invoice.card || offset<0 || offset>=p.installments) return [];
    return [{purchase:p, number:offset+1, amount:Math.floor(p.amount/p.installments)+Number(offset<p.amount%p.installments)}];
  }
  async function open(next: typeof mode, invoice?: CardInvoice) {
    mode=next; target=invoice; name=''; category=''; amount=undefined; day=today; installments=1;
    closing=25; suggestDueDay(closing); kind='variável'; account=active[0]?.id || ''; error=''; notice='';
    if (next==='purchase') requestId=crypto.randomUUID();
    if (next==='card') account = active.find(a => a.id === selectedAccount)?.id || '';
    if (next==='link') account = card.account || '';
    if (next==='pay') account = active.find(a => a.id === card.account)?.id || active[0]?.id || '';
    await tick(); dialog.showModal();
  }
  export async function registerPayment(invoice: CardInvoice) {
    selectedAccount = '';
    selectedCard = invoice.card;
    await tick();
    await open('pay', invoice);
  }

  async function save() {
    if(busy) return;
    busy=true; error='';
    const cents=Math.round((amount ?? 0)*100);
    try {
      if(mode==='card') {
        const result=await financeAction<{id:string}>('cards',{name,limit:cents,closing,due,account:account || null});
        selectedCard=result.id; notice='Cartão cadastrado.';
      } else if(mode==='link') {
        await financeAction('cards/'+card.id+'/account',{account:account || null},'PUT');
        if (selectedAccount && account !== selectedAccount) selectedAccount = '';
        notice='Vínculo atualizado.';
      } else if(mode==='purchase') {
        await financeAction('cards/'+card.id+'/purchases',{request_id:requestId,day,description:name,
          category:category.trim()||'Sem categoria',kind,amount:cents,installments});
        notice='Compra registrada. As parcelas já estão nas faturas.';
      } else if(target) {
        await financeAction('cards/'+card.id+'/invoices/'+target.id+'/pay',{account,day,amount:target.amount});
        notice='Fatura paga. O saldo da conta e o limite foram atualizados.';
      }
      dialog.close(); await load();
    } catch(e) {error=e instanceof Error?e.message:'Falha ao salvar.';}
    finally {busy=false;}
  }
</script>
<section class="wallet" id="credit" tabindex="-1"><header><div><small>CRÉDITO</small><h2>Cartões e faturas</h2></div><button on:click={()=>open('card')}>＋ Novo cartão</button></header>
<p role="status">{notice}</p>
{#if selectedAccount}<button on:click={()=>selectedAccount=''}>Mostrar todos os cartões</button>{/if}
{#if card}
<nav aria-label="Selecionar cartão">{#each visibleCards as c}<button aria-pressed={card.id===c.id} on:click={()=>selectedCard=c.id}>{c.name}</button>{/each}</nav>
<div class="connection"><span>{linked ? 'Conta · '+linked.name+(linked.archived?' (arquivada)':'') : 'Cartão independente'}</span>
<button title="Vincular conta bancária" aria-label={'Alterar conta vinculada a '+card.name} on:click={()=>open('link')}><svg aria-hidden="true" viewBox="0 0 24 24"><path d="m10 13 4-4m-5 7-2 2a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0m2 0 2-2a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0"/></svg></button></div>
<div class="overview"><div><small>Limite disponível</small><strong>{money(card.limit-card.used)}</strong><small>{money(card.used)} utilizados de {money(card.limit)}</small></div>
<div><small>Fechamento · dia {card.closing}</small><small>Vencimento · dia {card.due}</small></div>
<button class="expense-action" on:click={()=>open('purchase')}>＋ Registrar compra</button></div>
<h3>Faturas</h3>
{#each bills as bill}<article><details><summary><b>Vence em {dateLabel(bill.due)}</b> · <strong data-flow={bill.paid?'neutral':'expense'}>{money(bill.amount)}</strong> · {bill.paid?'Paga':bill.due<today?'Em atraso':bill.closing<=today?'Fechada':'Aberta'}</summary>
<small>Fechamento em {dateLabel(bill.closing)}{bill.paid?' · Paga em '+dateLabel(bill.paid):''}</small>
{#each purchases.flatMap(p=>installment(p,bill)) as line}<div class="line"><span>{line.purchase.description}<small>{dateLabel(line.purchase.day)} · Parcela {line.number}/{line.purchase.installments}</small></span><b data-flow="expense">{money(line.amount)}</b></div>{/each}
</details>
{#if !bill.paid && bill.closing<=today}{#if active.length}<button on:click={()=>open('pay',bill)}>Registrar pagamento</button>{:else}<small>Cadastre uma conta bancária para pagar.</small>{/if}{/if}</article>
{:else}<p>Registre uma compra para abrir a primeira fatura.</p>{/each}
{:else}<p>Cadastre um cartão com seu limite e os dias de fechamento e vencimento.</p>{/if}
</section>
<dialog bind:this={dialog} aria-labelledby="credit-title" on:cancel={e=>{if(busy)e.preventDefault();}}>
<form on:submit|preventDefault={save}><h2 id="credit-title">{mode==='card'?'Novo cartão':mode==='purchase'?'Registrar compra':mode==='link'?'Conta vinculada':'Registrar pagamento da fatura'}</h2>
<fieldset disabled={busy}>
{#if mode==='link' || mode==='card'}
<label>Conta bancária<select bind:value={account}><option value="">Cartão independente</option>{#each (mode==='link'?linkOptions:active) as a}<option value={a.id}>{a.name}{a.archived?' · Arquivada':''}</option>{/each}</select></label>
<small>A conta vinculada reúne as funções débito e crédito e será sugerida no pagamento da fatura.</small>
{/if}
{#if mode==='pay' && target}
<small>Informe o pagamento realizado no banco para atualizar sua conta e liberar o limite.</small>
<p>{card.name} · {money(target.amount)} · vencimento em {dateLabel(target.due)}</p>
<label>Conta para débito<select required bind:value={account}>{#each active as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
<label>Data do pagamento<input type="date" required min={target.closing} max={today} bind:value={day}/></label>
{:else if mode!=='link'}
<label>{mode==='card'?'Nome do cartão':'Descrição da compra'}<input maxlength={mode==='card'?80:160} required bind:value={name}/></label>
<label>{mode==='card'?'Limite de crédito':'Valor total da compra'}<input inputmode="numeric" required placeholder="R$ 0,00" use:currencyInput={{value:amount,change:v=>amount=v,min:.01,max:999999999.99}}/></label>
{#if mode==='card'}
<label>Dia do fechamento<input type="number" min="1" max="31" required bind:value={closing} on:input={event => suggestDueDay(event.currentTarget.valueAsNumber)}/></label>
<label>Dia do vencimento<input type="number" min="1" max="31" required bind:value={due} aria-describedby="due-day-hint"/></label>
<small id="due-day-hint">Ao alterar o fechamento, sugerimos sete dias depois, usando o mês atual como referência. Você pode ajustar o vencimento.</small>
{:else}
<label>Data da compra<input type="date" max={today} required bind:value={day}/></label>
<label>Parcelas mensais<input type="number" min="1" max="48" required bind:value={installments}/></label>
<label>Tipo de gasto<select bind:value={kind}><option value="variável">Variável</option><option value="fixo">Fixo</option></select></label>
<label>Categoria<input list="finance-categories" maxlength="60" bind:value={category}/></label>
{/if}{/if}
{#if error}<p role="alert">{error}</p>{/if}
<footer><button type="button" on:click={()=>dialog.close()}>Cancelar</button><button class="primary">{busy?'Salvando…':mode==='pay'?'Confirmar pagamento':'Salvar'}</button></footer>
</fieldset></form></dialog>
<style>
.expense-action {color:var(--finance-expense);background:var(--finance-expense-soft)}
.connection {margin:.75rem 0}.connection svg {width:1rem;height:1rem;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round}

.wallet,dialog {background:var(--card,#fff);border:1px solid var(--line,#dce1ec);border-radius:18px;padding:clamp(1rem,2vw,1.55rem);margin-top:1rem}
header,footer,.overview,.line,nav,article,.connection {display:flex;align-items:center;justify-content:space-between;gap:.75rem;flex-wrap:wrap}
nav {justify-content:flex-start;margin:1rem 0}.overview {background:var(--soft,#f4f4fc);border-radius:12px;padding:1rem;margin-bottom:1rem}
.overview strong {display:block;font-size:1.6rem}small {display:block;color:var(--muted,#56647c);font-size:.8rem}h2 {font-size:1.3rem;font-weight:750}h3 {font-weight:700}
article,.line {border-top:1px solid var(--line,#e0e3eb);padding:.7rem 0}details {flex:1;min-width:min(100%,240px)}summary {cursor:pointer}
button,input,select {color:inherit;background:var(--card,#fff);border:1px solid var(--line,#cbd3df);border-radius:9px;padding:.55rem .75rem}
.primary,button[aria-pressed=true] {background:#4940bb;color:white}p:not(:empty){margin:.75rem 0}
dialog {margin:auto;width:min(94vw,440px);max-height:90vh;color:inherit}dialog::backdrop {background:#10163088}fieldset,label {display:grid;gap:.4rem}fieldset {gap:.8rem;margin-top:1rem}
</style>
