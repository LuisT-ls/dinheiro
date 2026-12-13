<script lang="ts">
  import { browser } from '$app/environment';
  import { onDestroy, onMount } from 'svelte';
  import { simulateLoanAmortization } from './analytics';
  import { isVoiceSupported, startVoiceRecognition, type VoiceSession } from './voiceInput';
  import { toast } from './toast';
  import {
    applyAssistantActions,
    clearAssistantMessages,
    createAssistantNote,
    deleteAssistantNote,
    getAssistantMessages,
    getMasterPlan,
    saveAssistantProfile,
    sendAssistantMessage,
    type AssistantNote,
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

  // Profile & AI status setup tip
  let showProfile = false;
  let showAiHint = false;
  let profIncome: number | undefined = 0;
  let profFocus: AssistantProfile['primary_focus'] = 'quitar_dividas';
  let profStrategy: AssistantProfile['strategy'] = 'avalanche';
  let profRisk: AssistantProfile['risk_profile'] = 'moderado';
  let profNotes = '';
  let savingProfile = false;

  // Persistent Memory state
  let newMemoryText = '';
  let newMemoryCat: AssistantNote['category'] = 'lembrete';
  let savingMemory = false;

  // Cloud Chat state
  const AUTO_APPLY_KEY = 'dinheiro-assistant-auto-apply';
  let autoApply = browser ? localStorage.getItem(AUTO_APPLY_KEY) === '1' : false;
  let input = '', sending = false, applyingId = '', loadingChat = true;
  let messages: ChatMessage[] = [];

  // Voice input (PT-BR Web Speech API)
  let voiceSupported = false;
  let listening = false;
  let voiceSession: VoiceSession | null = null;

  // Interactive what-if amortization slider for priority loan
  let whatIfExtra = 0;
  let whatIfLump = 0;
  let whatIfInitialized = false;

  $: if (plan?.loan_plan.priority_loan && !whatIfInitialized) {
    whatIfExtra = Math.round((plan.loan_plan.recommended_extra_monthly || 0) / 100);
    whatIfInitialized = true;
  }

  $: priorityWhatIf = plan?.loan_plan.priority_loan
    ? simulateLoanAmortization(
        plan.loan_plan.priority_loan,
        Math.round(whatIfExtra * 100),
        Math.round(whatIfLump * 100),
        plan.today,
      )
    : null;

  function toggleVoice() {
    if (listening) {
      voiceSession?.stop();
      listening = false;
      return;
    }
    error = '';
    listening = true;
    const prefix = input.trim() ? input.trim() + ' ' : '';
    voiceSession = startVoiceRecognition({
      onTranscript(text) {
        input = prefix + text;
      },
      onError(msg) {
        error = msg;
      },
      onEnd() {
        listening = false;
        voiceSession = null;
      },
    });
  }

  function toggleAutoApply() {
    autoApply = !autoApply;
    if (browser) localStorage.setItem(AUTO_APPLY_KEY, autoApply ? '1' : '0');
    toast.info(
      autoApply
        ? 'Modo automático ativado: a IA aplicará ações direto no seu saldo.'
        : 'Modo de confirmação ativado: a IA pedirá 1 clique antes de salvar.',
    );
  }

  const templates = [
    {
      label: '💵 Recebi pagamento hoje',
      text: 'Recebi pagamento de R$ 2.500 hoje.',
      prefillOnly: true,
    },
    {
      label: '📋 Contar minha vida financeira',
      text: 'Ganho R$ 6.000 dia 5.\nTenho um empréstimo no Nubank de R$ 10.000 pagando R$ 620 a 3,2% em 24x já paguei 6 dia 12.\nPago aluguel de R$ 1.500 dia 10 e quero quitar meus empréstimos rápido e guardar dinheiro.',
      prefillOnly: true,
    },
    {
      label: '✅ Dar baixa / Amortizar',
      text: 'Já paguei o aluguel e amortizei R$ 500 no empréstimo do Nubank.',
      prefillOnly: true,
    },
    {
      label: '🧠 Salvar lembrete na IA',
      text: 'Lembre que em julho recebo férias e quero usar para quitar o empréstimo mais caro.',
      prefillOnly: true,
    },
  ];

  const actionTypeLabels: Record<ProposedAction['type'], string> = {
    create_debt: 'Empréstimo',
    pay_debt: 'Pagar/Amortizar',
    settle_plan: 'Baixa Agenda',
    contribute_goal: 'Aporte Meta',
    save_memory: 'Memória IA',
    create_plan: 'Agenda',
    create_entry: 'Lançamento',
    create_goal: 'Meta',
    set_budget: 'Limite',
    create_investment: 'Investimento',
    create_sinking_fund: 'Sazonal',
    update_profile: 'Perfil',
  };

  const memoryCategoryLabels: Record<AssistantNote['category'], string> = {
    meta: 'Meta',
    evento: 'Evento',
    preferencia: 'Preferência',
    lembrete: 'Lembrete',
  };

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

  async function loadCloudMessages() {
    loadingChat = true;
    try {
      const res = await getAssistantMessages();
      messages = (res.messages || []).map((m) => ({
        id: m.id,
        role: m.role,
        text: m.text,
        source: m.source,
        applied: Boolean(m.applied),
        actions: (m.actions || []).map((a) => ({ ...a, selected: true })),
      }));
    } catch {
      messages = [];
    } finally {
      loadingChat = false;
    }
  }

  onMount(() => {
    voiceSupported = isVoiceSupported();
    void refreshPlan();
    void loadCloudMessages();
  });

  onDestroy(() => {
    voiceSession?.stop();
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
      toast.success('Perfil financeiro atualizado e plano recalculado!');
      await refreshPlan();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao salvar perfil.';
    } finally {
      savingProfile = false;
    }
  }

  async function addMemory() {
    const txt = newMemoryText.trim();
    if (txt.length < 2 || savingMemory) return;
    savingMemory = true;
    error = '';
    try {
      await createAssistantNote(txt, newMemoryCat);
      newMemoryText = '';
      toast.success('Memória salva na IA!');
      await refreshPlan();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Não foi possível salvar a memória.';
    } finally {
      savingMemory = false;
    }
  }

  async function removeMemory(id: string) {
    error = '';
    try {
      await deleteAssistantNote(id);
      await refreshPlan();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Não foi possível remover a memória.';
    }
  }

  async function send(customText?: string) {
    const text = (customText ?? input).trim();
    if (!text || sending) return;
    sending = true;
    error = '';
    const historySnapshot = messages.slice(-8).map((m) => ({ role: m.role, text: m.text }));
    const tempUserId = crypto.randomUUID();
    messages = [...messages, { id: tempUserId, role: 'user', text }];
    if (!customText) input = '';

    try {
      const res = await sendAssistantMessage(text, historySnapshot);
      const newMsg: ChatMessage = {
        id: res.message_id || crypto.randomUUID(),
        role: 'assistant',
        text: res.reply,
        source: res.source,
        actions: (res.actions || []).map((a) => ({ ...a, selected: true })),
        applied: false,
      };
      messages = [...messages, newMsg];
      if (autoApply && newMsg.actions && newMsg.actions.length > 0) {
        await applyMessageActions(newMsg, true);
      }
    } catch (e) {
      error = e instanceof Error ? e.message : 'Erro ao conversar com a Assistente IA.';
    } finally {
      sending = false;
    }
  }

  async function applyMessageActions(msg: ChatMessage, automatic = false) {
    const chosen = (msg.actions || []).filter((a) => a.selected).map(({ selected: _s, ...rest }) => rest);
    if (!chosen.length || applyingId) return;
    applyingId = msg.id;
    error = '';
    try {
      const res = await applyAssistantActions(chosen, msg.id);
      messages = messages.map((m) => (m.id === msg.id ? { ...m, applied: true } : m));
      await load();
      await refreshPlan();
      toast.success(
        automatic
          ? `Modo automático: ${res.applied} ação(ões) lançada(s) no financeiro!`
          : `${res.applied} ação(ões) aplicada(s) no seu financeiro!`,
      );
    } catch (e) {
      error = e instanceof Error ? e.message : 'Não foi possível aplicar as ações.';
    } finally {
      applyingId = '';
    }
  }

  async function clearChat() {
    error = '';
    try {
      await clearAssistantMessages();
      messages = [];
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao limpar histórico.';
    }
  }

  $: allocTotal = plan ? Math.max(1, plan.salary_allocation.reduce((s, a) => s + a.amount, 0)) : 1;
</script>

<section class="assistant-shell">
  <header class="hero">
    <div>
      <div class="hero-top-line">
        <p class="over">✨ SUA ASSISTENTE FINANCEIRA PESSOAL</p>
        {#if plan?.ai_status}
          <button
            type="button"
            class="ai-status-pill"
            class:is-gemini={plan.ai_status.mode === 'gemini'}
            on:click={() => (showAiHint = !showAiHint)}
            title="Clique para ver detalhes do motor de IA"
          >
            <span class="dot"></span>
            {plan.ai_status.mode === 'gemini'
              ? `Gemini conectado · ${plan.ai_status.model}`
              : `Modo local (PT-BR) · configurar Gemini`}
          </button>
        {/if}
      </div>
      <h2>Central Inteligente · Empréstimos, Salário e Plano de Vida</h2>
      <p class="sub">Conversa sincronizada na nuvem com memória permanente. Conte sua rotina, dê baixa em contas, amortize empréstimos ou peça estratégias — tudo confirmado em 1 clique.</p>
    </div>
    <div class="hero-actions">
      <button type="button" on:click={() => (showProfile = !showProfile)}>⚙ {showProfile ? 'Fechar perfil' : 'Meu perfil'}</button>
      <button type="button" class="primary" on:click={() => goTo('Patrimônio', 'Dívidas')}>＋ Cadastrar empréstimo</button>
    </div>
  </header>

  {#if showAiHint && plan?.ai_status}
    <div class="ai-hint-box">
      <div>
        {#if plan.ai_status.mode === 'gemini'}
          <strong>Google Gemini ativo ({plan.ai_status.model})</strong>
          <small>Você pode trocar o modelo a qualquer momento definindo a variável de ambiente <code>GEMINI_MODEL</code> (ex.: <code>gemini-2.5-flash</code> ou <code>gemini-2.5-pro</code>).</small>
        {:else}
          <strong>Rodando no motor financeiro local (fallback PT-BR)</strong>
          <small>Todos os cálculos, plano de quitação, baixas, amortizações e memórias funcionam normalmente. Para habilitar conversas abertas com o Gemini e OCR de comprovantes, adicione <code>GEMINI_API_KEY</code> no <code>.env</code> (ou na Vercel) e opcionalmente <code>GEMINI_MODEL={plan.ai_status.model}</code>.</small>
        {/if}
      </div>
      <button type="button" class="mini" on:click={() => (showAiHint = false)}>Fechar</button>
    </div>
  {/if}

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
    <!-- LEFT COLUMN: CONVERSATIONAL AI + MEMORY -->
    <div class="left-col">
      <div class="panel chat-panel">
        <div class="panel-head">
          <div>
            <h3>💬 Converse e deixe a IA agir por você</h3>
            <small>Informe recebimentos, gastos, empréstimos ou baixas — {autoApply ? 'aplicando automaticamente no seu saldo.' : 'com confirmação em 1 clique.'}</small>
          </div>
          <div class="chat-head-actions">
            <button
              type="button"
              class="mini auto-pill"
              class:is-on={autoApply}
              aria-pressed={autoApply}
              title="Quando ativado, a IA aplica ações automaticamente no seu saldo sem pedir clique de confirmação"
              on:click={toggleAutoApply}
            >
              ⚡ Auto: {autoApply ? 'ON' : 'OFF'}
            </button>
            {#if messages.length}
              <button type="button" class="mini" on:click={clearChat}>Limpar</button>
            {/if}
          </div>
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
          {#if loadingChat}
            <div class="chat-empty"><small>Carregando histórico sincronizado…</small></div>
          {:else}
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
                <b>Me conte sua vida financeira ou atualize seu mês!</b>
                <p>Exemplos: <i>“Já paguei o aluguel e amortizei R$ 500 no empréstimo do Nubank”</i>, <i>“Guardei R$ 400 na reserva”</i> ou <i>“Lembre que em julho recebo férias”</i>.</p>
                <small>Tudo fica salvo no banco e sempre pede sua confirmação em 1 clique antes de alterar seu financeiro.</small>
              </div>
            {/each}
          {/if}
          {#if sending}<div class="msg"><small>✨ Analisando seus números e montando as ações…</small></div>{/if}
        </div>

        <form class="chat-composer" on:submit|preventDefault={() => send()}>
          <textarea
            rows="2"
            bind:value={input}
            disabled={sending}
            placeholder={listening ? '🎤 Ouvindo em português… fale seu lançamento ou pergunta!' : "Ex.: 'Já paguei a luz', 'Amortizei R$ 500 no Nubank', 'Lembre que em julho recebo férias'… (Ctrl+Enter)"}
            on:keydown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.isComposing) {
                e.preventDefault();
                void send();
              }
            }}
          ></textarea>
          {#if voiceSupported}
            <button
              type="button"
              class="voice-btn"
              class:is-listening={listening}
              aria-pressed={listening}
              aria-label={listening ? 'Parar gravação de voz' : 'Falar pelo microfone'}
              title={listening ? 'Parar gravação' : 'Falar pelo microfone (PT-BR)'}
              disabled={sending}
              on:click={toggleVoice}
            >
              {listening ? '⏹' : '🎤'}
            </button>
          {/if}
          <button type="submit" class="primary" disabled={sending || input.trim().length < 2}>
            {sending ? 'Pensando…' : '✨ Enviar'}
          </button>
        </form>
      </div>

      <!-- Persistent AI Memory Card -->
      <div class="panel memory-panel">
        <div class="panel-head">
          <div>
            <p class="over">🧠 MEMÓRIA PERMANENTE DA IA</p>
            <h3>Fatos, metas e eventos que a IA lembra sempre</h3>
          </div>
        </div>
        <form class="memory-form" on:submit|preventDefault={addMemory}>
          <select bind:value={newMemoryCat} aria-label="Categoria da memória">
            <option value="lembrete">Lembrete</option>
            <option value="meta">Meta</option>
            <option value="evento">Evento</option>
            <option value="preferencia">Preferência</option>
          </select>
          <input
            type="text"
            maxlength="500"
            bind:value={newMemoryText}
            placeholder="Ex.: Em julho recebo férias; quero quitar o Nubank antes de viajar…"
          />
          <button type="submit" class="mini primary" disabled={savingMemory || newMemoryText.trim().length < 2}>
            {savingMemory ? '…' : '＋ Salvar'}
          </button>
        </form>
        {#if plan?.memories?.length}
          <ul class="memory-list">
            {#each plan.memories as mem (mem.id)}
              <li>
                <span class="mem-tag">{memoryCategoryLabels[mem.category] || 'Lembrete'}</span>
                <span class="mem-text">{mem.text}</span>
                <button type="button" class="mem-del" aria-label="Remover memória" title="Remover memória" on:click={() => removeMemory(mem.id)}>&times;</button>
              </li>
            {/each}
          </ul>
        {:else}
          <small>Nenhuma memória salva ainda. Você pode adicionar aqui ou dizer no chat “Lembre que…”.</small>
        {/if}
      </div>
    </div>

    <!-- RIGHT COLUMN: BRIEFING + HEALTH + LOAN PLAN + ALLOCATION + CHECKLIST -->
    <div class="plan-col">
      {#if loadingPlan && !plan}
        <div class="panel"><p>Calculando seu plano financeiro personalizado…</p></div>
      {:else if plan}
        <!-- Automatic Weekly / Monthly Briefing -->
        {#if plan.briefing}
          <div class="panel briefing-card">
            <div class="panel-head">
              <div>
                <p class="over">📰 {plan.briefing.period_label.toUpperCase()}</p>
                <h3>{plan.briefing.headline}</h3>
              </div>
            </div>
            <div class="briefing-metrics">
              <div>
                <small>Gasto no mês</small>
                <b>{money(plan.briefing.spent_this_month, $hideValues)}</b>
                {#if plan.briefing.delta_pct !== null}
                  <small data-flow={plan.briefing.delta_pct > 0 ? 'expense' : 'income'}>
                    {plan.briefing.delta_pct > 0 ? '+' : ''}{plan.briefing.delta_pct}% vs mês anterior
                  </small>
                {/if}
              </div>
              <div>
                <small>Vence em 5 dias</small>
                <b>{plan.briefing.upcoming_5d_count} conta(s)</b>
                <small>{money(plan.briefing.upcoming_5d_total, $hideValues)}</small>
              </div>
              <div>
                <small>Amortização extra</small>
                <b data-flow="income">{money(plan.briefing.amortization_opportunity, $hideValues)}</b>
                <small>potencial no mês</small>
              </div>
            </div>
            <ul class="briefing-list">
              {#each plan.briefing.highlights as item}
                <li>{item}</li>
              {/each}
            </ul>
          </div>
        {/if}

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

            {#if priorityWhatIf}
              <div class="whatif-box">
                <small class="whatif-title">🎛 Simulador rápido: “E se eu amortizar mais em {pl.name}?”</small>
                <div class="whatif-sliders">
                  <label>
                    <span>Extra mensal: <b>R$ {whatIfExtra.toLocaleString('pt-BR')}/mês</b></span>
                    <input type="range" min="0" max="4000" step="50" bind:value={whatIfExtra} />
                  </label>
                  <label>
                    <span>Aporte pontual hoje: <b>R$ {whatIfLump.toLocaleString('pt-BR')}</b></span>
                    <input type="range" min="0" max="15000" step="100" bind:value={whatIfLump} />
                  </label>
                </div>
                <small>
                  Quita em <b>{priorityWhatIf.reduceTerm.months} meses ({priorityWhatIf.reduceTerm.payoffLabel})</b>
                  · Corta <b data-flow="income">{priorityWhatIf.reduceTerm.monthsSaved} mês(es)</b>
                  · Economiza <b data-flow="income">{money(priorityWhatIf.reduceTerm.interestSaved, $hideValues)}</b> em juros!
                </small>
              </div>
            {/if}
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
  .hero-top-line { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; margin-bottom: .3rem; }
  .hero .over { color: #c7d2fe; font-size: .7rem; font-weight: 750; letter-spacing: .12em; text-transform: uppercase; margin: 0; }
  .ai-status-pill { display: inline-flex; align-items: center; gap: .4rem; font-size: .72rem; font-weight: 700; padding: .22rem .6rem; border-radius: 99px; background: rgba(251, 191, 36, .18); color: #fde68a; border: 1px solid rgba(251, 191, 36, .42); cursor: pointer; }
  .ai-status-pill.is-gemini { background: rgba(16, 185, 129, .2); color: #a7f3d0; border-color: rgba(16, 185, 129, .45); }
  .ai-status-pill .dot { width: 7px; height: 7px; border-radius: 99px; background: currentColor; }
  .hero h2 { font-size: 1.35rem; font-weight: 800; letter-spacing: -.03em; }
  .hero .sub { font-size: .86rem; color: #e0e7ff; max-width: 44rem; margin-top: .3rem; }
  .hero-actions { display: flex; gap: .5rem; flex-wrap: wrap; }
  .hero-actions button { background: rgba(255, 255, 255, .14); color: white; border: 1px solid rgba(255, 255, 255, .28); }
  .hero-actions button.primary { background: white; color: #312e81; border-color: white; }

  .ai-hint-box { background: var(--card); border: 1px solid var(--line); border-left: 4px solid #4940bb; border-radius: 12px; padding: .85rem 1rem; display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
  .ai-hint-box code { background: var(--soft); padding: .08rem .35rem; border-radius: 5px; font-size: .76rem; }

  .notice { background: var(--soft); border-left: 3px solid #368b70; border-radius: 10px; padding: .85rem 1rem; }
  .error-box { background: var(--finance-expense-soft); color: var(--finance-expense); border-radius: 10px; padding: .85rem 1rem; }

  .profile-panel { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 1.1rem; display: grid; gap: .8rem; }
  .four-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr)); gap: .75rem; }
  .profile-foot { display: flex; gap: .75rem; align-items: end; flex-wrap: wrap; }

  .cockpit-grid { display: grid; gap: 1rem; align-items: start; }
  .left-col, .plan-col { display: grid; gap: 1rem; min-width: 0; }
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
  .chat-head-actions { display: flex; align-items: center; gap: .4rem; flex-wrap: wrap; }
  .auto-pill.is-on { background: var(--finance-income-soft); color: var(--finance-income); border-color: var(--finance-income); }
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
  .voice-btn { position: relative; min-width: 48px; font-size: 1.1rem; display: inline-grid; place-items: center; }
  .voice-btn.is-listening { background: #ef4444; border-color: #ef4444; color: white; }
  @media (prefers-reduced-motion: no-preference) {
    .voice-btn.is-listening::after {
      content: '';
      position: absolute;
      inset: -3px;
      border-radius: inherit;
      border: 2px solid #ef4444;
      pointer-events: none;
      animation: voice-ring 1.1s var(--ease-out, ease-out) infinite;
    }
    @keyframes voice-ring {
      from { transform: scale(1); opacity: 0.7; }
      to { transform: scale(1.28); opacity: 0; }
    }
    .act-row {
      animation: act-enter 200ms var(--ease-out, ease-out) both;
    }
    .act-row:nth-child(2) { animation-delay: 0ms; }
    .act-row:nth-child(3) { animation-delay: 40ms; }
    .act-row:nth-child(4) { animation-delay: 80ms; }
    .act-row:nth-child(5) { animation-delay: 120ms; }
    .act-row:nth-child(6) { animation-delay: 160ms; }
    @keyframes act-enter {
      from { opacity: 0; transform: translateY(5px); }
      to { opacity: 1; transform: translateY(0); }
    }
  }
  .whatif-box { margin-top: .75rem; padding: .75rem .85rem; background: var(--soft); border: 1px dashed var(--line); border-radius: 12px; display: grid; gap: .55rem; }
  .whatif-title { font-weight: 750; color: inherit; }
  .whatif-sliders { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr)); gap: .6rem; }
  .whatif-sliders input[type="range"] { padding: 0; border: 0; background: transparent; accent-color: #4940bb; }

  /* Memory card */
  .memory-panel { display: grid; gap: .7rem; }
  .memory-form { display: flex; gap: .45rem; flex-wrap: wrap; }
  .memory-form select { flex: 0 0 auto; }
  .memory-form input { flex: 1; min-width: 180px; }
  .memory-list { list-style: none; margin: 0; padding: 0; display: grid; gap: .4rem; }
  .memory-list li { display: flex; align-items: center; gap: .55rem; padding: .5rem .65rem; background: var(--soft); border: 1px solid var(--line); border-radius: 10px; font-size: .82rem; }
  .mem-tag { background: var(--card); border: 1px solid var(--line); border-radius: 6px; padding: .1rem .42rem; font-size: .68rem; font-weight: 750; color: var(--muted); white-space: nowrap; }
  .mem-text { flex: 1; min-width: 0; }
  .mem-del { border: 0; background: transparent; color: var(--muted); padding: .1rem .4rem; font-size: 1.1rem; line-height: 1; border-radius: 99px; }
  .mem-del:hover { background: var(--finance-expense-soft); color: var(--finance-expense); }

  /* Briefing card */
  .briefing-card { border-left: 4px solid #4940bb; }
  .briefing-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .55rem; padding: .65rem; background: var(--soft); border-radius: 10px; margin-bottom: .7rem; }
  .briefing-metrics b { display: block; font-size: .96rem; margin-top: .1rem; }
  .briefing-list { margin: 0; padding-left: 1.15rem; display: grid; gap: .35rem; font-size: .82rem; color: var(--muted); line-height: 1.45; }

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
    .savings-grid, .briefing-metrics { grid-template-columns: 1fr; }
  }
</style>
