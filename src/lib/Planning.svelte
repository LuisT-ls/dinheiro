<script lang="ts">
  import { currencyInput } from "$lib/currencyInput";
  import { tick } from 'svelte';
  import { financeAction, type CreditCard, type BankAccount, type LedgerEntry, type PlanSeries, type PlanRow, type CategoryBudget } from './api';
  import { money } from './finance';
  import { estimateBrazilCltSalary, distributeNetSalary } from './brazilSalary';

  export let accounts: BankAccount[], entries: LedgerEntry[], plans: PlanSeries[], budgets: CategoryBudget[];
  export let cards: CreditCard[];
  export let budgetEntries: LedgerEntry[];
  export let period: string, today: string, balance: number, load: () => Promise<void>, inspect: (category: string) => void;
  let tab = 'Agenda', dialog: HTMLDialogElement, mode = '', error = '', notice = '', busy = false;
  let key = '', index = 0, following = false, description = '', category = '', amount: number | undefined;
  let method: 'debit' | 'credit' = 'debit', card = '';
  let twoReceipts = false, estimated = false, secondDay = '', secondAmount: number | undefined, receiptRequest = '';
  let receivedAmount: number | undefined, calculateNet = true;
  let months = 1, day = '', account = '', kind: PlanRow['kind'] = 'fixo';
  type Preview = Pick<LedgerEntry,'amount'|'day'|'description'|'kind'> & {reference: string; selected: boolean; status: string; matches?: string};
  let preview: Preview[] = [];
  let fileInput: HTMLInputElement;
  $: salaryEstimate = estimateBrazilCltSalary(Math.round(((amount || 0)+(secondAmount || 0))*100));
  $: salaryAmounts = calculateNet
    ? distributeNetSalary(salaryEstimate.net, Math.round((amount || 0)*100), Math.round((secondAmount || 0)*100))
    : [Math.round((amount || 0)*100), Math.round((secondAmount || 0)*100)];
  $: active = accounts.filter(a => !a.archived);
  $: rows = plans.flatMap(s => s.rows.map((r,i) => ({...r,key:s.id,index:i}))).sort((a,b)=>a.day.localeCompare(b.day));
  $: agenda = forecast(rows,period,balance);
  $: limits = budgets.filter(b => b.month === period).map(b => ({...b, spent: budgetEntries.filter(e => e.day.startsWith(period)
    && (e.kind === 'fixo' || e.kind === 'variável') && (e.category || 'Sem categoria').toLowerCase() === b.category.toLowerCase()).reduce((sum,e)=>sum+e.amount,0)}));
  function forecast(items: (PlanRow & {key:string;index:number})[], month: string, start: number) {
    let projected = start;
    return items.filter(r => r.day.slice(0,7) <= month).map(r => {
      if (!r.settled && r.method !== 'credit') projected += r.kind === 'entrada' ? r.amount : -r.amount;
      return {...r, projected};
    }).filter(r => r.day.startsWith(month) || !r.settled);
  }

  async function open(next:string, series='', position=0) {
    mode=next; key=series; index=position; error=''; notice=''; amount=undefined; months=1; description=''; category='';
    day=period === today.slice(0,7) ? today : period+'-01'; following=false; kind='fixo';
    twoReceipts=false; calculateNet=true; estimated=false; secondDay=period+'-20'; secondAmount=undefined; receivedAmount=undefined;
    receiptRequest=crypto.randomUUID();
    if (next==='receipts') {
      mode='plan'; kind='entrada'; method='debit'; twoReceipts=true; estimated=true; months=12;
      day=period+'-05'; description='Salário'; category='Salário'; calculateNet=true;
    }
    account=active[0]?.id || ''; method='debit'; card=cards[0]?.id || ''; preview=[];
    const row=plans.find(p=>p.id===series)?.rows[position];
    if (row) {
      estimated=row.estimated || false; receivedAmount=row.amount/100; kind=row.kind; method=row.method || 'debit'; card=row.card || cards[0]?.id || '';
      account=active.find(a => a.id === row.account)?.id || active[0]?.id || '';
    }
    if (row && mode==='plan') { ({description,category,day,kind}=row); amount=row.amount/100; }
    if (mode==='settle') day=today;
    await tick(); dialog.showModal();
  }

  async function parseFile() {
    const file=fileInput.files?.[0];
    preview=[]; error='';
    if (!file) return;
    busy=true;
    try {
      if (file.size>2000000) throw new Error('Selecione um arquivo de até 2 MB.');
      const bytes=await file.arrayBuffer();
      let text: string;
      try {text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);} catch {text=new TextDecoder('windows-1252').decode(bytes);}
      const data=await financeAction<Preview[]>('imports/preview',{text,format:file.name.toLowerCase().endsWith('.ofx')?'ofx':'csv'});
      const seen=new Set<string>();
      preview=data.map(row=>{
        const related=entries.filter(e=>(e.account===account || e.destination===account) && e.day===row.day && e.amount===row.amount
          && (row.kind==='entrada') === (e.kind==='entrada' || e.destination===account));
        const imported=seen.has(row.reference) || entries.some(e=>e.account===account && e.reference===row.reference);
        seen.add(row.reference);
        const candidates=entries.filter(e=>e.account===account && e.day===row.day && e.description.trim().toLowerCase()===row.description.trim().toLowerCase());
        const status=imported?'Já importado':related.length?'Possível correspondência':candidates.length?'Conferir diferença de valor':'Novo';
        return {...row,status,selected:status==='Novo', matches:(related.length?related:candidates).map(e=>e.description+' · '+money(e.amount)).join(', ')};
      });
    } catch(e) { error=e instanceof Error?e.message:'Falha ao ler o arquivo.'; }
    finally {busy=false;}
  }

  async function submit() {
    if(busy) return;
    error='';busy=true;
    try {
      const cents=Math.round((amount || 0)*100);
      if(mode==='plan' && twoReceipts && kind==='entrada' && !key) {
        const common={kind,description,category:category.trim()||'Salário',method:'debit',account:account||null,months,estimated};
        await financeAction('plans/receipts',{request_id:receiptRequest,
          first:{...common,description:description.trim()+' · 1º recebimento',day,amount:salaryAmounts[0]},
          second:{...common,description:description.trim()+' · 2º recebimento',day:secondDay,amount:salaryAmounts[1]}});
        notice='Previsões de salário cadastradas.';
      } else if(mode==='plan') {
        await financeAction(key?'plans/'+key+'/'+index+'?following='+following:'plans',
          {estimated,method:kind==='entrada'?'debit':method,account:method==='debit'?account || null:null,card:method==='credit'?card:null,description,category:category.trim()||'Sem categoria',day,amount:cents,kind,months},key?'PUT':'POST');
        notice='Agenda atualizada.';
      } else if(mode==='settle') {
        await financeAction('plans/'+key+'/'+index+'/settle',{...(kind==='entrada'?{amount:Math.round((receivedAmount||0)*100)}:{}),method:kind==='entrada'?'debit':method,account:method==='debit'?account:null,card:method==='credit'?card:null,day});notice=method==='credit'?'Gasto lançado na fatura do cartão.':'Baixa registrada no extrato.';
      } else if(mode==='budget') {
        await financeAction('budgets',{month:period,category,amount:cents},'PUT'); notice='Limite mensal atualizado.';
      } else {
        const chosen=preview.filter(r=>r.selected).map(({status,selected,matches,...r})=>({...r,account}));
        const result=await financeAction<{count:number}>('imports',chosen);
        notice=result.count+' movimentação(ões) importada(s).';
      }
      dialog.close(); await load();
    } catch(e) {error=e instanceof Error?e.message:'Falha ao salvar.';}
    finally {busy=false;}
  }
</script>


<section class="work">
<header><div><small>PLANEJAMENTO</small><h2>Agenda e controle</h2></div>
<nav aria-label="Controle financeiro">{#each ['Agenda','Limites','Conciliação'] as t}<button aria-pressed={t===tab} on:click={()=>{tab=t;notice='';}}>{t}</button>{/each}</nav></header>
<p role="status">{notice}</p>
{#if tab==='Agenda'}
<header><h3>Agenda até {period.split('-').reverse().join('/')}</h3><div><button on:click={()=>open('receipts')}>Planejar salário</button> <button on:click={()=>open('plan')}>＋ Agendar</button></div></header>
{#each agenda as r}<div class="line"><div><b>{r.description}</b><small>{(r.settled_day || r.day).split('-').reverse().join('/')} {r.estimated && !r.settled?'(aproximada)':''} · {r.kind==='entrada'?'A receber':'A pagar'} · {r.settled?(r.method==='credit'?'Lançado na fatura':(r.kind==='entrada'?'Recebido':'Liquidado')):r.kind==='entrada' && r.estimated?'Aguardando recebimento':r.day<today?'Em atraso':'Pendente'} · {r.method==='credit'?'Crédito · '+(cards.find(c=>c.id===r.card)?.name || 'Cartão indisponível'):'Conta · '+(accounts.find(a=>a.id===r.account)?.name || 'Definir na baixa')}</small></div>
<div><b data-flow={r.kind==='entrada'?'income':'expense'}>{r.kind==='entrada'?'+':'−'} {money(r.settled_amount ?? r.amount)}</b>{#if !r.settled}<small>{r.method==='credit'?'Cobrança na fatura ao registrar baixa':'Saldo previsto '+money(r.projected)}</small>{/if}</div>
{#if !r.settled}<div><button on:click={()=>open('plan',r.key,r.index)}>Editar</button> <button disabled={!active.length && !cards.length} on:click={()=>open('settle',r.key,r.index)}>{r.kind==='entrada'?'Confirmar recebimento':'Registrar baixa'}</button></div>{/if}</div>
{:else}<p>Nenhum vencimento até o fim do período. Agende um pagamento ou recebimento para projetar seu saldo.</p>{/each}
{:else if tab==='Limites'}
<header><h3>Orçamento por categoria · {period.split('-').reverse().join('/')}</h3><button on:click={()=>open('budget')}>Definir limite</button></header>
{#each limits as b}<div class="line"><div><b>{b.category}</b><small>{money(b.spent)} utilizados de {money(b.amount)}</small>
<progress value={b.spent} max={b.amount} aria-label={'Consumo de '+b.category}></progress></div><strong data-flow={b.spent>b.amount?'expense':'neutral'}>{money(Math.abs(b.amount-b.spent))} {b.spent>b.amount?'acima do limite':'disponíveis'}</strong>
<button on:click={()=>inspect(b.category)}>Ver gastos</button></div>{:else}<p>Defina quanto pretende gastar em cada categoria neste mês.</p>{/each}
{:else}
<header><h3>Conciliação bancária</h3><button disabled={!active.length} on:click={()=>open('import')}>Importar extrato</button></header>
<p>{active.length?'Compare um arquivo OFX ou CSV com os registros de uma conta e selecione as movimentações para importar.':'Cadastre uma conta ativa para importar um extrato.'}</p>
{/if}
</section>

<dialog bind:this={dialog} on:cancel={e=>{if(busy)e.preventDefault();}} aria-labelledby="planning-title">
<form on:submit|preventDefault={submit}><h2 id="planning-title">{mode==='plan' && twoReceipts?'Planejar salário':{plan:key?'Editar vencimento':'Agendar movimentação',settle:'Registrar baixa',budget:'Limite mensal',import:'Revisar extrato'}[mode]}</h2>
<fieldset disabled={busy}>
{#if mode==='plan' && twoReceipts}<p>Informe os valores brutos previstos. A estimativa aplica INSS progressivo e IRRF mensal de 2026 ao total do salário e distribui o líquido entre os dois recebimentos.</p>
<label class="choice"><input type="checkbox" bind:checked={calculateNet}/> Estimar salário líquido CLT</label>
{#if calculateNet}
<div class="tax-preview"><div><small>Bruto mensal</small><b>{money(salaryEstimate.gross)}</b></div><div><small>INSS estimado</small><b data-flow="expense">− {money(salaryEstimate.inss)}</b></div><div><small>IRRF estimado</small><b data-flow="expense">− {money(salaryEstimate.irrf)}</b></div><div><small>Líquido estimado</small><b data-flow="income">{money(salaryEstimate.net)}</b></div></div>
<p class="tax-note">Estimativa CLT sem dependentes, pensão ou outros descontos. Confira o contracheque para os valores efetivos.</p>
{/if}{/if}
{#if mode==='plan'}
<label>Descrição<input required maxlength="160" bind:value={description}/></label>
{#if !twoReceipts}<label>Tipo<select bind:value={kind} on:change={e=>{if(e.currentTarget.value==='entrada')method='debit';}}><option value="fixo">Pagamento fixo</option><option value="variável">Pagamento variável</option><option value="entrada">Recebimento</option></select></label>{/if}
<label>{twoReceipts?'Primeira data prevista':kind==='entrada'?'Data prevista':'Vencimento'}<input type="date" required bind:value={day}/></label>
{#if kind==='entrada'}<label class="choice"><input type="checkbox" bind:checked={estimated}/> Data aproximada</label><small>O saldo será atualizado ao confirmar o recebimento com a data e o valor reais.</small>{/if}
{#if key}<label>Aplicar alteração<select bind:value={following}><option value={false}>Somente esta parcela</option><option value={true}>Esta e as próximas pendentes</option></select></label>
{:else}<label>{kind==='entrada'?'Repetir por quantos meses':'Quantidade de parcelas mensais'}<input type="number" min="1" max="120" step="1" required bind:value={months}/></label>{/if}
{/if}
{#if mode==='plan' || mode==='budget'}
<label>Categoria<input list="finance-categories" required={mode==='budget'} maxlength="60" bind:value={category}/></label>
<label>{mode==='budget'?'Limite':twoReceipts?'Valor previsto do primeiro recebimento':kind==='entrada'?'Valor previsto do recebimento':'Valor por parcela'} (R$)<input required type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: amount, change: v => amount = v, min: .01, max: 999999999.99 }}/></label>
{#if twoReceipts && calculateNet}<small>Líquido previsto no primeiro recebimento: {money(salaryAmounts[0])}</small>{/if}
{/if}
{#if mode==='plan' && twoReceipts && kind==='entrada' && !key}
<label>Segunda data prevista<input type="date" required bind:value={secondDay}/></label>
<label>Valor bruto do segundo recebimento (R$)<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{value:secondAmount,change:v=>secondAmount=v,min:.01,max:999999999.99}}/></label>{#if calculateNet}<small>Líquido previsto: {money(salaryAmounts[1])}</small>{/if}
{/if}
{#if mode==='settle' && kind==='entrada'}
<label>Valor recebido<input required inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{value:receivedAmount,change:v=>receivedAmount=v,min:.01,max:999999999.99}}/></label>
{/if}
{#if (mode==='plan' || mode==='settle') && kind!=='entrada'}
<label>Forma de pagamento<select bind:value={method}><option value="debit">Débito · conta bancária</option><option value="credit">Crédito · fatura do cartão</option></select></label>
{/if}
{#if (mode==='plan' || mode==='settle') && method==='credit' && kind!=='entrada'}
<label>Cartão de crédito<select required bind:value={card}><option value="" disabled>Selecione um cartão</option>{#each cards as c}<option value={c.id}>{c.name}</option>{/each}</select></label>
{#if !cards.length}<small>Cadastre um cartão na seção Cartões e faturas.</small>{/if}
{:else if mode==='plan' || mode==='settle' || mode==='import'}
<label>Conta<select required bind:value={account} on:change={()=>{preview=[];if(fileInput)fileInput.value='';}}>{#each active as a}<option value={a.id}>{a.name}</option>{/each}</select></label>
{/if}
{#if mode==='settle'}<label>{method==='credit'?'Data da cobrança no cartão':'Data do pagamento ou recebimento'}<input type="date" max={method==='credit' || kind==='entrada'?today:undefined} required bind:value={day}/></label>{/if}
{#if mode==='import'}
<label>Arquivo OFX ou CSV<input type="file" accept=".csv,.ofx" required bind:this={fileInput} on:change={parseFile}/></label>
<small>CSV com cabeçalho data, descrição e valor. Use valores negativos para saídas. Até 400 movimentos por arquivo.</small>
{#each preview as r}<label class="choice"><input type="checkbox" disabled={r.status==='Já importado'} bind:checked={r.selected}/><span>{r.description} · {r.day} · <b data-flow={r.kind==='entrada'?'income':'expense'}>{r.kind==='entrada'?'+':'−'} {money(r.amount)}</b><small>{r.status}{r.matches ? " · No extrato: " + r.matches : ""}</small></span></label>{/each}
{/if}
{#if error}<p role="alert">{error}</p>{/if}
<footer><button type="button" on:click={()=>dialog.close()}>Cancelar</button><button class="primary" disabled={mode==='import' && !preview.some(r=>r.selected)}>{busy?'Processando…':mode==='import'?'Importar selecionados':'Confirmar'}</button></footer>
</fieldset></form></dialog>

<style>
.work,dialog{background:var(--card,#fff);border:1px solid var(--line,#dce1ec);border-radius:18px;padding:clamp(1rem,2vw,1.55rem);margin-top:1rem}
header,.line,footer,nav{display:flex;align-items:center;justify-content:space-between;gap:.6rem;flex-wrap:wrap}
header+header,header~header,.line{margin-top:1rem;border-top:1px solid var(--line,#e1e4ed);padding-top:1rem}
h2{font-size:1.3rem;font-weight:750}h3,b{font-weight:650}small{display:block;color:var(--muted,#56647c);font-size:.78rem}
button,input,select{color:inherit;background:var(--card,#fff);border:1px solid var(--line,#cbd3df);border-radius:9px;padding:.52rem .72rem;font-size:.86rem}
button[aria-pressed=true],.primary{background:#4940bb;color:white}button:disabled{opacity:.5}p:not(:empty){margin-top:.8rem}
dialog{width:min(95vw,510px);max-height:90vh;margin:auto;color:inherit}dialog::backdrop{background:#10163088}
fieldset,label{display:grid;gap:.4rem}fieldset{margin-top:1rem;gap:.85rem}label{font-size:.88rem}.choice{display:flex;align-items:center}.tax-preview{display:grid;grid-template-columns:1fr 1fr;gap:.75rem;padding:1rem;border-radius:12px;background:var(--soft,#f5f6fa)}.tax-note{font-size:.78rem;color:var(--muted,#56647c)}
progress{accent-color:var(--finance-expense-chart)}
</style>
