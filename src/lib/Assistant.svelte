<script lang="ts">
  import { browser } from '$app/environment';
  import { onMount } from 'svelte';
  import {
    applyAssistantActions,
    getMasterPlan,
    saveAssistantProfile,
    sendAssistantMessage,
    type AssistantProfile,
    type MasterPlan,
    type ProposedAction,
  } from './api';
  import { hideValues, money } from './finance';
  import { currencyInput } from './currencyInput';

  export let load: () => Promise<void>;
  export let goTo: (section: string, subtab?: string) => void;

  interface ChatMessage {
    id: string;
    role: 'user' | 'assistant';
    text: string;
    source?: 'gemini' | 'local';
    actions?: (ProposedAction & { selected: boolean })[];
    applied?: boolean;
  }

  let plan: MasterPlan | null = null;
  let loadingPlan = true;
  let error = '', notice = '';

  // Profile editor state
  let showProfile = false;
  let profIncome: number | undefined = 0;
  let profFocus: AssistantProfile['primary_focus'] = 'quitar_dividas';
  let profStrategy: AssistantProfile['strategy'] = 'avalanche';
  let profRisk: AssistantProfile['risk_profile'] = 'moderado';
  let profNotes = '';
  let savingProfile = false;

  // Chat state
  let input = '', sending = false, applyingId = '';
  let messages: ChatMessage[] = [];

  const STORAGE_KEY = 'dinheiro-assistant-chat-v1';

  const templates = [
    {
      label: '📋 Contar minha vida financeira',
      text: 'Ganho R$ 6.000 dia 5.\nTenho um empréstimo no Nubank de R$ 10.000 pagando R$ 620 a 3,2% em 24x já paguei 6 dia 12.\nPago aluguel de R$ 1.500 dia 10 e quero quitar meus empréstimos rápido e guardar dinheiro.',
      prefillOnly: true,
    },
    {
      label: '🎯 Plano para quitar empréstimos',
      text: 'Monte uma estratégia passo a passo para quitar meus empréstimos o mais rápido possível e economizar juros.',
      prefillOnly: false,
    },
    {
      label: '💰 Como dividir meu salário',
      text: 'Como devo dividir meu próximo salário entre contas fixas, empréstimos, reserva de emergência e investimentos?',
      prefillOnly: false,
    },
    {
      label: '⚖ Investir ou amortizar agora?',
      text: 'No meu momento atual, vale mais a pena investir ou usar minha sobra para amortizar meus empréstimos?',
      prefillOnly: false,
    },
  ];

  const actionTypeLabels: Record<ProposedAction['type'], string> = {
    create_debt: 'Empréstimo',
    create_plan: 'Agenda',
    create_entry: 'Lançamento',
    create_goal: 'Meta',
    set_budget: 'Limite',
    create_investment: 'Investimento',
    create_sinking_fund: 'Sazonal',
    update_profile: 'Perfil',
  };

  function persistMessages() {
    if (!browser) return;
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(messages.slice(-24)));
    } catch {
      // ignore
    }
  }

  async function refreshPlan() {
    loadingPlan = true;
    error = '';
    try {
      plan = await getMasterPlan();
      profIncome = plan.profile.monthly_net_income ? plan.profile.monthly_net_income / 100 : undefined;
      profFocus = plan.profile.primary_focus;
      profStrategy = plan.profile.strategy;
      profRisk = plan.profile.risk_profile;
      profNotes = plan.profile.notes || '';
    } catch (e) {
      error = e instanceof Error ? e.message : 'Não foi possível carregar o plano da Assistente.';
    } finally {
      loadingPlan = false;
    }
  }

  onMount(() => {
    if (browser) {
      try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) messages = JSON.parse(saved);
      } catch {
        messages = [];
      }
    }
    void refreshPlan();
  });

  async function saveProfile() {
    if (savingProfile) return;
    savingProfile = true;
    error = '';
    try {
      await saveAssistantProfile({
        monthly_net_income: Math.round((profIncome || 0) * 100),
        salary_days: plan?.profile.salary_days || [5],
        primary_focus: profFocus,
        risk_profile: profRisk,
        strategy: profStrategy,
        notes: profNotes.trim() || undefined,
      });
      showProfile = false;
      notice = 'Perfil financeiro atualizado! Seu plano foi recalculado.';
      await refreshPlan();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao salvar perfil.';
    } finally {
      savingProfile = false;
    }
  }

  async function send(customText?: string) {
    const text = (customText ?? input).trim();
    if (!text || sending) return;
    sending = true;
    error = '';
    const historySnapshot = messages.slice(-8).map((m) => ({ role: m.role, text: m.text }));
    messages = [...messages, { id: crypto.randomUUID(), role: 'user', text }];
    if (!customText) input = '';
    persistMessages();

    try {
      const res = await sendAssistantMessage(text, historySnapshot);
      messages = [
        ...messages,
        {
          id: crypto.randomUUID(),
          role: 'assistant',
          text: res.reply,
          source: res.source,
          actions: (res.actions || []).map((a) => ({ ...a, selected: true })),
          applied: false,
        },
      ];
      persistMessages();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Erro ao conversar com a Assistente IA.';
    } finally {
      sending = false;
    }
  }

  async function applyMessageActions(msg: ChatMessage) {
    const chosen = (msg.actions || []).filter((a) => a.selected).map(({ selected: _s, ...rest }) => rest);
    if (!chosen.length || applyingId) return;
    applyingId = msg.id;
    error = '';
    try {
      const res = await applyAssistantActions(chosen);
      messages = messages.map((m) => (m.id === msg.id ? { ...m, applied: true } : m));
      persistMessages();
      await load();
      await refreshPlan();
      notice = `✓ ${res.applied} ação(ões) aplicada(s) no seu financeiro! Seu plano foi recalculado automaticamente.`;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Não foi possível aplicar as ações.';
    } finally {
      applyingId = '';
    }
  }

  function clearChat() {
    messages = [];
    persistMessages();
  }

  $: allocTotal = plan ? Math.max(1, plan.salary_allocation.reduce((s, a) => s + a.amount, 0)) : 1;
</script>

<section class="assistant-shell">
  <header class="hero">
    <div>
      <p class="over">✨ SUA ASSISTENTE FINANCEIRA PESSOAL</p>
      <h2>Central Inteligente · Empréstimos, Salário e Plano de Vida</h2>
      <p class="sub">Conte sua situação financeira em texto livre — eu calculo, organizo empréstimos, agendo contas, monto sua estratégia de quitação e acompanho seu dinheiro.</p>
    </div>
    <div class="hero-actions">
      <button type="button" on:click={() => (showProfile = !showProfile)}>⚙ {showProfile ? 'Fechar perfil' : 'Meu perfil'}</button>
      <button type="button" class="primary" on:click={() => goTo('Patrimônio', 'Dívidas')}>＋ Cadastrar empréstimo</button>
    </div>
  </header>

  {#if notice}<p role="status" class="notice">{notice}</p>{/if}
  {#if error}<p role="alert" class="error-box">{error}</p>{/if}

  {#if showProfile}
    <form class="profile-panel" on:submit|preventDefault={saveProfile}>
      <div class="four-col">
        <label>
          Renda mensal líquida (R$)
          <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: profIncome, change: (v) => (profIncome = v), min: 0, max: 999999999.99 }} />
        </label>
        <label>
          Foco principal agora
          <select bind:value={profFocus}>
            <option value="quitar_dividas">Quitar empréstimos rápido</option>
            <option value="reserva">Montar reserva de emergência</option>
            <option value="investir">Investir e multiplicar patrimônio</option>
            <option value="equilibrado">Equilibrado</option>
          </select>
        </label>
        <label>
          Estratégia de quitação
          <select bind:value={profStrategy}>
            <option value="avalanche">Avalanche (menor juros total)</option>
            <option value="snowball">Bola de Neve (vitórias rápidas)</option>
          </select>
        </label>
        <label>
          Perfil de investidor
          <select bind:value={profRisk}>
            <option value="conservador">Conservador</option>
            <option value="moderado">Moderado</option>
            <option value="arrojado">Arrojado</option>
          </select>
        </label>
      </div>
      <div class="profile-foot">
        <label style="flex:1">
          Contexto da sua vida financeira (a IA sempre lembra disso)
          <input maxlength="1200" bind:value={profNotes} placeholder="Ex.: Tenho 2 empréstimos, quero quitar até o fim do ano e começar a investir no Tesouro…" />
        </label>
        <button type="submit" class="primary" disabled={savingProfile}>{savingProfile ? 'Salvando…' : 'Salvar perfil'}</button>
      </div>
    </form>
  {/if}

  <div class="cockpit-grid">
    <!-- LEFT COLUMN: CONVERSATIONAL AI + 1-CLICK ACTION EXECUTOR -->
    <div class="panel chat-panel">
      <div class="panel-head">
        <div>
          <h3>💬 Converse e deixe a IA fazer por você</h3>
          <small>Informe salários, empréstimos, contas ou objetivos — eu gero as ações prontas para confirmar em 1 clique.</small>
        </div>
        {#if messages.length}
          <button type="button" class="mini" on:click={clearChat}>Limpar</button>
        {/if}
      </div>

      <div class="chip-row">
        {#each templates as tpl}
          <button
            type="button"
            class="chip"
            disabled={sending}
            on:click={() => {
              if (tpl.prefillOnly) input = tpl.text;
              else void send(tpl.text);
            }}
          >
            {tpl.label}
          </button>
        {/each}
      </div>

      <div class="chat-feed" aria-live="polite">
        {#each messages as msg (msg.id)}
          <div class="msg" class:user={msg.role === 'user'}>
            <div class="msg-text">{msg.text}</div>
            {#if msg.source}<small class="msg-meta">via {msg.source === 'gemini' ? 'Gemini IA' : 'motor financeiro local'}</small>{/if}

            {#if msg.actions && msg.actions.length > 0}
              <div class="actions-card">
                <div class="actions-card-head">
                  <b>Ações sugeridas pela IA ({msg.actions.length})</b>
                  {#if msg.applied}
                    <span class="badge-ok">✓ Aplicado no financeiro</span>
                  {/if}
                </div>
                {#each msg.actions as act (act.id)}
                  <label class="act-row">
                    <input type="checkbox" bind:checked={act.selected} disabled={msg.applied || Boolean(applyingId)} />
                    <span class="act-type">{actionTypeLabels[act.type]}</span>
                    <span class="act-label">{act.label}</span>
                  </label>
                {/each}
                {#if !msg.applied}
                  <button
                    type="button"
                    class="primary apply-btn"
                    disabled={Boolean(applyingId) || !msg.actions.some((a) => a.selected)}
                    on:click={() => applyMessageActions(msg)}
                  >
                    {applyingId === msg.id ? 'Aplicando tudo…' : `✓ Aplicar ${msg.actions.filter((a) => a.selected).length} ação(ões) no financeiro`}
                  </button>
                {/if}
              </div>
            {/if}
          </div>
        {:else}
          <div class="chat-empty">
            <b>Me conte sua vida financeira!</b>
            <p>Exemplo: <i>“Ganho R$ 6.200 dia 5. Tenho um empréstimo no Nubank de R$ 12.000 pagando R$ 680 a 3,2% em 24x (já paguei 6) e pago R$ 1.800 de aluguel dia 10. Me ajude a quitar tudo e guardar dinheiro.”</i></p>
            <small>Eu vou calcular sua estratégia, cadastrar empréstimos, agendar contas/salário e montar metas — sempre pedindo sua confirmação antes de salvar.</small>
          </div>
        {/each}
        {#if sending}<div class="msg"><small>✨ Analisando seus números e montando o plano…</small></div>{/if}
      </div>

      <form class="chat-composer" on:submit|preventDefault={() => send()}>
        <textarea
          rows="2"
          bind:value={input}
          disabled={sending}
          placeholder="Conte seus empréstimos, salário, contas, ou pergunte qualquer coisa sobre seu dinheiro… (Ctrl+Enter para enviar)"
          on:keydown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
        ></textarea>
        <button type="submit" class="primary" disabled={sending || input.trim().length < 2}>
          {sending ? 'Pensando…' : '✨ Enviar'}
        </button>
      </form>
    </div>

    <!-- RIGHT COLUMN: LIVE AUTOMATIC MASTER PLAN -->
    <div class="plan-col">
      {#if loadingPlan && !plan}
        <div class="panel"><p>Calculando seu plano financeiro personalizado…</p></div>
      {:else if plan}
        <!-- Health Score -->
        <div class="panel health-card">
          <div class="health-top">
            <div>
              <p class="over">SAÚDE FINANCEIRA</p>
              <h3>{plan.health.grade} · {plan.health.score}/100</h3>
              <small>Runway: <b>{plan.health.runway_months} meses</b> · Dívidas/Renda: <b>{plan.health.debt_to_income_pct}%</b> · Poupança: <b>{plan.health.savings_rate_pct}%</b></small>
            </div>
            <div class="score-ring" style:--pct={`${plan.health.score}%`}>
              <span>{plan.health.score}</span>
            </div>
          </div>
        </div>

        <!-- Loan Payoff Plan -->
        <div class="panel loan-plan-card">
          <div class="panel-head">
            <div>
              <p class="over">PLANO DE QUITAÇÃO DE EMPRÉSTIMOS ({plan.loan_plan.strategy.toUpperCase()})</p>
              <h3>{plan.snapshot.active_loans_count > 0 ? `${plan.snapshot.active_loans_count} empréstimo(s) ativo(s) · ${money(plan.snapshot.total_debt, $hideValues)}` : 'Nenhum empréstimo ativo'}</h3>
            </div>
            <button type="button" class="mini" on:click={() => goTo('Patrimônio', 'Dívidas')}>Gerenciar →</button>
          </div>

          {#if plan.loan_plan.priority_loan}
            {@const pl = plan.loan_plan.priority_loan}
            <div class="priority-box">
              <div>
                <small>🎯 PRIORIDADE #1 PARA ATACAR AGORA</small>
                <strong>{pl.name} · {pl.interest_rate_monthly}% a.m. ({pl.interest_rate_annual}% a.a.)</strong>
                <small>Saldo: {money(pl.balance, $hideValues)} · Parcela mínima: {money(pl.min_payment, $hideValues)}/mês</small>
              </div>
              <div class="priority-metric">
                <small>Amortização extra sugerida</small>
                <strong data-flow="income">+{money(plan.loan_plan.recommended_extra_monthly, $hideValues)}/mês</strong>
              </div>
            </div>

            <div class="savings-grid">
              <div><small>Livre de dívidas em</small><b>{plan.loan_plan.ai_months} meses ({plan.loan_plan.debt_free_label})</b></div>
              <div><small>Tempo economizado</small><b data-flow="income">{plan.loan_plan.months_saved} mês(es)</b></div>
              <div><small>Juros economizados</small><b data-flow="income">{money(plan.loan_plan.interest_saved, $hideValues)}</b></div>
            </div>
          {/if}

          <p class="verdict">{plan.loan_plan.verdict}</p>
        </div>

        <!-- Smart Salary Allocation -->
        <div class="panel">
          <div class="panel-head">
            <div>
              <p class="over">DISTRIBUIÇÃO INTELIGENTE DO PRÓXIMO SALÁRIO</p>
              <h3>Base: {money(plan.snapshot.expected_income, $hideValues)}/mês</h3>
            </div>
          </div>
          {#if plan.salary_allocation.length}
            <div class="alloc-list">
              {#each plan.salary_allocation as item}
                {@const pct = Math.round((item.amount / allocTotal) * 100)}
                <div class="alloc-row">
                  <div class="alloc-head">
                    <span>{item.label} <small class="inline">({pct}%)</small></span>
                    <b>{money(item.amount, $hideValues)}</b>
                  </div>
                  <div class="track"><i class={`bar-${item.kind}`} style:width={`${pct}%`}></i></div>
                </div>
              {/each}
            </div>
          {:else}
            <small>Informe seu salário no chat ao lado ou em "Meu perfil" para eu distribuir automaticamente suas contas, empréstimos, reserva e investimentos.</small>
          {/if}
        </div>

        <!-- Action Checklist -->
        <div class="panel">
          <p class="over">PRÓXIMOS PASSOS RECOMENDADOS</p>
          {#each plan.checklist as item}
            <button
              type="button"
              class="check-row"
              on:click={() => {
                if (item.target === 'Patrimônio') goTo('Patrimônio', 'Dívidas');
                else if (item.target !== 'Assistente') goTo(item.target);
              }}
            >
              <span class="prio" class:high={item.priority === 'high'} class:med={item.priority === 'medium'}></span>
              <span class="check-body">
                <b>{item.title}</b>
                <small>{item.detail}</small>
              </span>
              <span aria-hidden="true">→</span>
            </button>
          {:else}
            <small>Tudo em dia no momento!</small>
          {/each}
        </div>
      {/if}
    </div>
  </div>
</section>

<style>
  .assistant-shell { display: grid; gap: 1rem; margin-top: .5rem; }
  .hero { background: linear-gradient(125deg, #272557, #463da1); color: white; border-radius: 18px; padding: clamp(1.1rem, 2vw, 1.5rem); display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
  .hero .over { color: #c7d2fe; font-size: .7rem; font-weight: 750; letter-spacing: .12em; text-transform: uppercase; margin-bottom: .3rem; }
  .hero h2 { font-size: 1.35rem; font-weight: 800; letter-spacing: -.03em; }
  .hero .sub { font-size: .86rem; color: #e0e7ff; max-width: 44rem; margin-top: .3rem; }
  .hero-actions { display: flex; gap: .5rem; flex-wrap: wrap; }
  .hero-actions button { background: rgba(255, 255, 255, .14); color: white; border: 1px solid rgba(255, 255, 255, .28); }
  .hero-actions button.primary { background: white; color: #312e81; border-color: white; }

  .notice { background: var(--soft); border-left: 3px solid #368b70; border-radius: 10px; padding: .85rem 1rem; }
  .error-box { background: var(--finance-expense-soft); color: var(--finance-expense); border-radius: 10px; padding: .85rem 1rem; }

  .profile-panel { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 1.1rem; display: grid; gap: .8rem; }
  .four-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr)); gap: .75rem; }
  .profile-foot { display: flex; gap: .75rem; align-items: end; flex-wrap: wrap; }

  .cockpit-grid { display: grid; gap: 1rem; align-items: start; }
  .plan-col { display: grid; gap: 1rem; min-width: 0; }
  .panel { background: var(--card); border: 1px solid var(--line); border-radius: 18px; padding: 1.2rem; min-width: 0; }
  .panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .6rem; flex-wrap: wrap; margin-bottom: .75rem; }
  .over { color: #616697; font-size: .68rem; font-weight: 750; text-transform: uppercase; letter-spacing: .12em; margin-bottom: .25rem; }
  :global(html.dark) .over { color: #b9b8ed; }
  h3 { font-size: 1.05rem; font-weight: 750; }
  small { display: block; color: var(--muted); font-size: .78rem; }
  small.inline { display: inline; }

  button, input, select, textarea { color: inherit; background: var(--card); border: 1px solid var(--line); border-radius: 9px; padding: .52rem .75rem; font-size: .84rem; }
  button { font-weight: 650; cursor: pointer; }
  button.primary { background: #4940bb; color: white; border-color: #4940bb; }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .mini { padding: .3rem .6rem; font-size: .76rem; }
  label { display: grid; gap: .3rem; font-size: .8rem; font-weight: 650; }

  /* Chat panel */
  .chat-panel { display: grid; gap: .8rem; }
  .chip-row { display: flex; gap: .4rem; flex-wrap: wrap; }
  .chip { background: var(--soft); font-size: .76rem; padding: .38rem .65rem; }
  .chat-feed { display: grid; gap: .75rem; max-height: 460px; overflow-y: auto; padding: .85rem; background: var(--soft); border: 1px solid var(--line); border-radius: 14px; }
  .chat-empty { display: grid; gap: .45rem; font-size: .85rem; color: var(--muted); padding: .5rem; }
  .chat-empty b { color: inherit; }
  .msg { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: .85rem 1rem; max-width: 95%; justify-self: start; display: grid; gap: .45rem; }
  .msg.user { background: #4940bb; color: white; border-color: #4940bb; justify-self: end; }
  .msg-text { white-space: pre-wrap; font-size: .86rem; line-height: 1.5; }
  .msg-meta { font-size: .7rem; opacity: .75; }

  .actions-card { margin-top: .35rem; padding: .8rem; border-radius: 12px; background: var(--soft); border: 1px solid #4940bb; display: grid; gap: .45rem; color: inherit; }
  .actions-card-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; font-size: .82rem; }
  .badge-ok { background: var(--finance-income-soft); color: var(--finance-income); font-size: .72rem; font-weight: 700; padding: .15rem .5rem; border-radius: 99px; }
  .act-row { display: flex; align-items: flex-start; gap: .45rem; font-weight: 500; font-size: .8rem; cursor: pointer; }
  .act-type { background: var(--card); border: 1px solid var(--line); border-radius: 6px; padding: .08rem .4rem; font-size: .68rem; font-weight: 700; white-space: nowrap; }
  .act-label { flex: 1; }
  .apply-btn { margin-top: .25rem; }

  .chat-composer { display: flex; gap: .55rem; align-items: stretch; }
  .chat-composer textarea { flex: 1; resize: vertical; min-height: 56px; }

  /* Health & Plan cards */
  .health-top { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
  .score-ring { width: 58px; height: 58px; border-radius: 99px; display: grid; place-items: center; font-weight: 800; font-size: 1.15rem; background: radial-gradient(closest-side, var(--card) 74%, transparent 75% 100%), conic-gradient(#4940bb var(--pct), var(--line) 0); flex-shrink: 0; }
  .priority-box { background: var(--soft); border: 1px solid var(--line); border-left: 4px solid var(--finance-expense-chart); border-radius: 12px; padding: .85rem; display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  .priority-metric { text-align: right; }
  .priority-metric strong { font-size: 1.15rem; }
  .savings-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .6rem; margin-top: .75rem; padding: .7rem; background: var(--soft); border-radius: 10px; font-size: .84rem; }
  .verdict { margin-top: .75rem; font-size: .82rem; color: var(--muted); line-height: 1.45; }

  .alloc-list { display: grid; gap: .65rem; }
  .alloc-head { display: flex; justify-content: space-between; font-size: .82rem; margin-bottom: .25rem; }
  .track { height: 7px; background: var(--line); border-radius: 99px; overflow: hidden; }
  .track i { display: block; height: 100%; border-radius: 99px; }
  .bar-essential { background: #64748b; }
  .bar-debt { background: #ef4444; }
  .bar-debt_attack { background: #4940bb; }
  .bar-sinking { background: #f59e0b; }
  .bar-reserve { background: #10b981; }
  .bar-invest { background: #0ea5e9; }
  .bar-lifestyle { background: #8b5cf6; }

  .check-row { width: 100%; display: flex; align-items: center; gap: .65rem; text-align: left; border: 0; border-top: 1px solid var(--line); border-radius: 0; padding: .65rem 0; background: transparent; }
  .check-body { flex: 1; min-width: 0; }
  .prio { width: 9px; height: 9px; border-radius: 99px; background: #10b981; flex-shrink: 0; }
  .prio.high { background: #ef4444; }
  .prio.med { background: #f59e0b; }

  @media (min-width: 960px) {
    .cockpit-grid { grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); }
  }
  @media (max-width: 600px) {
    .savings-grid { grid-template-columns: 1fr; }
  }
</style>

