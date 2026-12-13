<script lang="ts">
  import { browser } from '$app/environment';
  import { onDestroy, onMount, tick } from 'svelte';
  import { simulateLoanAmortization } from './analytics';
  import { isVoiceSupported, startVoiceRecognition, type VoiceSession } from './voiceInput';
  import { haptic } from './haptics';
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
  let error = '';

  // Mobile view switcher (Chat-first experience!)
  let mobileView: 'chat' | 'plan' = 'chat';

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
  let feedEl: HTMLDivElement;
  let composerEl: HTMLTextAreaElement;

  function autoResizeComposer() {
    if (!composerEl) return;
    composerEl.style.height = 'auto';
    const nextH = Math.min(176, Math.max(44, composerEl.scrollHeight));
    composerEl.style.height = `${nextH}px`;
    composerEl.style.overflowY = composerEl.scrollHeight > 176 ? 'auto' : 'hidden';
  }

  $: if (composerEl && input !== undefined) {
    void tick().then(autoResizeComposer);
  }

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
    haptic('light');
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
    haptic('light');
    if (browser) localStorage.setItem(AUTO_APPLY_KEY, autoApply ? '1' : '0');
    toast.info(
      autoApply
        ? 'Modo automático ativado: tudo que você informar no chat atualiza o painel na hora.'
        : 'Modo de confirmação ativado: a IA pedirá 1 clique antes de alterar seu financeiro.',
    );
  }

  const quickPrompts = [
    { label: '💵 Recebi hoje', text: 'Recebi pagamento de R$ 2.500 hoje.', prefillOnly: true },
    { label: '💳 Compra parcelada', text: 'Comprei algo de R$ 600 em 3x no cartão hoje.', prefillOnly: true },
    { label: '🏦 Ajustar saldo', text: 'Meu saldo na conta principal agora é R$ 1.850.', prefillOnly: true },
    { label: '✅ Baixa / Amortizar', text: 'Já paguei o aluguel e amortizei R$ 500 no empréstimo.', prefillOnly: true },
    { label: '🎯 Estratégia dívidas', text: 'Analise minha situação atual e monte o melhor plano passo a passo para quitar meus empréstimos e guardar dinheiro.', prefillOnly: false },
    { label: '📋 Contar minha vida', text: 'Ganho R$ 6.000 dia 5.\nTenho um empréstimo no Nubank de R$ 10.000 pagando R$ 620 a 3,2% em 24x já paguei 6 dia 12.\nPago aluguel de R$ 1.500 dia 10 e quero quitar tudo rápido.', prefillOnly: true },
  ];

  const actionTypeLabels: Record<ProposedAction['type'], string> = {
    create_account: 'Nova Conta',
    reconcile_account: 'Ajustar Saldo',
    create_transfer: 'Transferência',
    create_card: 'Novo Cartão',
    create_card_purchase: 'Compra Crédito',
    pay_invoice: 'Pagar Fatura',
    create_entry: 'Lançamento',
    delete_entry: 'Excluir',
    create_debt: 'Empréstimo',
    pay_debt: 'Pagar/Amortizar',
    update_debt: 'Atualizar Dívida',
    create_plan: 'Agenda',
    settle_plan: 'Baixa Agenda',
    create_goal: 'Meta',
    contribute_goal: 'Aporte Meta',
    set_budget: 'Limite',
    create_investment: 'Investimento',
    create_sinking_fund: 'Sazonal',
    add_sinking_deposit: 'Reservar Sazonal',
    update_profile: 'Perfil',
    save_memory: 'Memória IA',
  };

  const memoryCategoryLabels: Record<AssistantNote['category'], string> = {
    meta: 'Meta',
    evento: 'Evento',
    preferencia: 'Preferência',
    lembrete: 'Lembrete',
  };

  function escapeHtml(raw: string): string {
    return raw
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function formatBubble(text: string): string {
    const safe = escapeHtml(text);
    const lines = safe.split('\n');
    const out: string[] = [];
    let inList = false;
    for (const line of lines) {
      const formatted = line
        .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.+?)\*/g, '<em>$1</em>');
      if (/^\s*[-•]\s+/.test(line)) {
        if (!inList) {
          out.push('<ul>');
          inList = true;
        }
        out.push(`<li>${formatted.replace(/^\s*[-•]\s+/, '')}</li>`);
      } else {
        if (inList) {
          out.push('</ul>');
          inList = false;
        }
        if (formatted.trim()) out.push(`<p>${formatted}</p>`);
      }
    }
    if (inList) out.push('</ul>');
    return out.join('');
  }

  async function scrollToBottom() {
    await tick();
    if (feedEl) {
      feedEl.scrollTop = feedEl.scrollHeight;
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
      await scrollToBottom();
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
      haptic('success');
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
      haptic('success');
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
    haptic('light');
    const historySnapshot = messages.slice(-10).map((m) => ({ role: m.role, text: m.text }));
    const tempUserId = crypto.randomUUID();
    messages = [...messages, { id: tempUserId, role: 'user', text }];
    if (!customText) input = '';
    await scrollToBottom();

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
      await scrollToBottom();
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
      haptic('success');
      toast.success(
        automatic
          ? `⚡ Dashboard atualizado automaticamente (${res.applied} ação)!`
          : `✓ ${res.applied} ação(ões) aplicada(s) no seu dashboard!`,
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
      toast.info('Conversa limpa.');
    } catch (e) {
      error = e instanceof Error ? e.message : 'Falha ao limpar histórico.';
    }
  }

  $: allocTotal = plan ? Math.max(1, plan.salary_allocation.reduce((s, a) => s + a.amount, 0)) : 1;
</script>

<section class="assistant-shell">
  <!-- Compact Specialist Top Bar -->
  <header class="bot-topbar">
    <div class="bot-id">
      <img src="/icons/logo-96.png" alt="" width="38" height="38" class="bot-avatar" />
      <div class="bot-title">
        <div class="bot-name-row">
          <h2>Especialista Financeiro IA</h2>
          {#if plan?.ai_status}
            <button
              type="button"
              class="status-pill"
              class:is-gemini={plan.ai_status.mode === 'gemini'}
              on:click={() => (showAiHint = !showAiHint)}
              title="Detalhes do motor de IA"
            >
              <span class="dot"></span>
              {plan.ai_status.mode === 'gemini' ? plan.ai_status.model : 'Modo local'}
            </button>
          {/if}
        </div>
        <small>Controla contas, cartões, empréstimos, agenda, metas e saldos em tempo real.</small>
      </div>
    </div>

    <div class="bot-controls">
      <button
        type="button"
        class="ctrl-btn auto-pill"
        class:is-on={autoApply}
        aria-pressed={autoApply}
        title="Quando ligado, qualquer dado informado no chat já atualiza o dashboard automaticamente"
        on:click={toggleAutoApply}
      >
        ⚡ Auto {autoApply ? 'ON' : 'OFF'}
      </button>
      <button type="button" class="ctrl-btn" on:click={() => (showProfile = !showProfile)}>
        ⚙ Perfil
      </button>
      {#if messages.length}
        <button type="button" class="ctrl-btn" on:click={clearChat} title="Limpar histórico do chat">🗑</button>
      {/if}
    </div>
  </header>

  <!-- Live Synced KPI Strip (updates immediately after every AI action!) -->
  {#if plan}
    <div class="live-strip">
      <button type="button" class="live-pill" on:click={() => goTo('Contas')}>
        <small>Saldo livre</small>
        <b data-flow={plan.snapshot.liquid < 0 ? 'expense' : 'income'}>{money(plan.snapshot.liquid, $hideValues)}</b>
      </button>
      <button type="button" class="live-pill" on:click={() => goTo('Patrimônio', 'Dívidas')}>
        <small>Empréstimos</small>
        <b data-flow={plan.snapshot.total_debt > 0 ? 'expense' : 'income'}>{money(plan.snapshot.total_debt, $hideValues)}</b>
      </button>
      <button type="button" class="live-pill" on:click={() => (mobileView = 'plan')}>
        <small>Saúde</small>
        <b>{plan.health.score}/100 <span class="grade-sub">{plan.health.grade}</span></b>
      </button>
    </div>
  {/if}

  {#if showAiHint && plan?.ai_status}
    <div class="ai-hint-box">
      <div>
        {#if plan.ai_status.mode === 'gemini'}
          <strong>Google Gemini ativo ({plan.ai_status.model})</strong>
          <small>Troque o modelo via variável <code>GEMINI_MODEL</code> na Vercel ou `.env`.</small>
        {:else}
          <strong>Motor financeiro local (PT-BR) ativo</strong>
          <small>Todas as 21 ações do dashboard já funcionam offline/localmente. Para conversas abertas com o Gemini e OCR de comprovantes, configure <code>GEMINI_API_KEY</code> nas variáveis de ambiente.</small>
        {/if}
      </div>
      <button type="button" class="ctrl-btn" on:click={() => (showAiHint = false)}>Fechar</button>
    </div>
  {/if}

  {#if error}<p role="alert" class="error-box">{error}</p>{/if}

  {#if showProfile}
    <form class="profile-panel" on:submit|preventDefault={saveProfile}>
      <div class="four-col">
        <label>
          Renda mensal líquida (R$)
          <input type="text" inputmode="numeric" placeholder="R$ 0,00" use:currencyInput={{ value: profIncome, change: (v) => (profIncome = v), min: 0, max: 999999999.99 }} />
        </label>
        <label>
          Foco principal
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
          Contexto pessoal (a IA sempre considera isso)
          <input maxlength="1200" bind:value={profNotes} placeholder="Ex.: Tenho 2 empréstimos, quero quitar até o fim do ano…" />
        </label>
        <button type="submit" class="primary" disabled={savingProfile}>{savingProfile ? 'Salvando…' : 'Salvar perfil'}</button>
      </div>
    </form>
  {/if}

  <!-- Mobile Segmented Switch: Conversa vs Plano & Memória -->
  <div class="mobile-switch" role="tablist" aria-label="Visualização do Assistente">
    <button type="button" role="tab" aria-selected={mobileView === 'chat'} on:click={() => (mobileView = 'chat')}>
      💬 Conversa
    </button>
    <button type="button" role="tab" aria-selected={mobileView === 'plan'} on:click={() => (mobileView = 'plan')}>
      📊 Plano & Memória
    </button>
  </div>

  <div class="cockpit-grid">
    <!-- CHATBOT COLUMN -->
    <div class="chat-stage" class:mobile-hidden={mobileView !== 'chat'}>
      <div class="chat-feed" bind:this={feedEl} aria-live="polite">
        {#if loadingChat}
          <div class="chat-welcome"><small>Sincronizando conversa…</small></div>
        {:else if messages.length === 0}
          <div class="chat-welcome">
            <img src="/icons/icon-192.png" alt="" width="48" height="48" class="welcome-logo" />
            <h3>Olá! Sou seu especialista financeiro.</h3>
            <p>Pode falar comigo como falaria com um consultor pessoal — qualquer conta, cartão, compra parcelada, salário, empréstimo ou ajuste de saldo que você me contar, eu já atualizo lá no seu painel.</p>
            <div class="capabilities">
              <span>🏦 Contas & Saldos</span>
              <span>💳 Cartões & Faturas</span>
              <span>💸 Empréstimos</span>
              <span>📅 Agenda & Metas</span>
              <span>📈 Investimentos</span>
            </div>
          </div>
        {:else}
          {#each messages as msg (msg.id)}
            <div class="bubble-row" class:is-user={msg.role === 'user'}>
              <div class="bubble" class:user={msg.role === 'user'}>
                {#if msg.role === 'user'}
                  <div class="msg-plain">{msg.text}</div>
                {:else}
                  <div class="msg-rich">{@html formatBubble(msg.text)}</div>
                {/if}

                {#if msg.actions && msg.actions.length > 0}
                  <div class="actions-card">
                    <div class="actions-card-head">
                      <b>Atualizações no painel ({msg.actions.length})</b>
                      {#if msg.applied}
                        <span class="badge-ok">✓ Sincronizado</span>
                      {/if}
                    </div>
                    {#each msg.actions as act (act.id)}
                      <label class="act-row">
                        <input type="checkbox" bind:checked={act.selected} disabled={msg.applied || Boolean(applyingId)} />
                        <span class="act-type">{actionTypeLabels[act.type] || act.type}</span>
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
                        {applyingId === msg.id ? 'Atualizando painel…' : `✓ Aplicar ${msg.actions.filter((a) => a.selected).length} atualização(ões)`}
                      </button>
                    {/if}
                  </div>
                {/if}

                {#if msg.source}
                  <small class="msg-meta">{msg.source === 'gemini' ? '✨ Gemini' : '⚡ Motor local'}</small>
                {/if}
              </div>
            </div>
          {/each}
        {/if}

        {#if sending}
          <div class="bubble-row">
            <div class="bubble typing">
              <span></span><span></span><span></span>
            </div>
          </div>
        {/if}
      </div>

      <!-- Quick Prompt Pills (horizontal scroll on mobile) -->
      <div class="prompt-rail">
        {#each quickPrompts as tpl}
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

      <!-- Modern Auto-Growing Multi-line Chat Composer -->
      <form class="chat-composer" on:submit|preventDefault={() => send()}>
        <textarea
          bind:this={composerEl}
          rows="1"
          bind:value={input}
          disabled={sending}
          placeholder={listening ? '🎤 Ouvindo em português…' : 'Escreva sua mensagem ou conte o que aconteceu hoje…'}
          on:input={autoResizeComposer}
          on:keydown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
        ></textarea>
        <div class="composer-actions">
          {#if voiceSupported}
            <button
              type="button"
              class="icon-action voice-btn"
              class:is-listening={listening}
              aria-pressed={listening}
              aria-label={listening ? 'Parar voz' : 'Falar pelo microfone'}
              disabled={sending}
              on:click={toggleVoice}
            >
              {listening ? '⏹' : '🎤'}
            </button>
          {/if}
          <button type="submit" class="icon-action send-btn primary" aria-label="Enviar mensagem" disabled={sending || input.trim().length < 2}>
            ↑
          </button>
        </div>
      </form>
    </div>

    <!-- PLAN & MEMORY SIDEBAR / SECOND TAB ON MOBILE -->
    <div class="plan-col" class:mobile-hidden={mobileView !== 'plan'}>
      {#if loadingPlan && !plan}
        <div class="panel"><small>Calculando plano…</small></div>
      {:else if plan}
        {#if plan.briefing}
          <div class="panel briefing-card">
            <p class="over">📰 {plan.briefing.period_label.toUpperCase()}</p>
            <h3>{plan.briefing.headline}</h3>
            <div class="briefing-metrics">
              <div>
                <small>Gasto no mês</small>
                <b>{money(plan.briefing.spent_this_month, $hideValues)}</b>
                {#if plan.briefing.delta_pct !== null}
                  <small data-flow={plan.briefing.delta_pct > 0 ? 'expense' : 'income'}>
                    {plan.briefing.delta_pct > 0 ? '+' : ''}{plan.briefing.delta_pct}%
                  </small>
                {/if}
              </div>
              <div>
                <small>Vence em 5d</small>
                <b>{plan.briefing.upcoming_5d_count} conta(s)</b>
                <small>{money(plan.briefing.upcoming_5d_total, $hideValues)}</small>
              </div>
              <div>
                <small>Amortização</small>
                <b data-flow="income">{money(plan.briefing.amortization_opportunity, $hideValues)}</b>
              </div>
            </div>
            <ul class="briefing-list">
              {#each plan.briefing.highlights as item}<li>{item}</li>{/each}
            </ul>
          </div>
        {/if}

        <!-- Loan Payoff Plan -->
        <div class="panel">
          <div class="panel-head">
            <div>
              <p class="over">PLANO DE QUITAÇÃO ({plan.loan_plan.strategy.toUpperCase()})</p>
              <h3>{plan.snapshot.active_loans_count > 0 ? `${plan.snapshot.active_loans_count} empréstimo(s) · ${money(plan.snapshot.total_debt, $hideValues)}` : 'Sem empréstimos ativos'}</h3>
            </div>
            <button type="button" class="ctrl-btn" on:click={() => goTo('Patrimônio', 'Dívidas')}>Gerenciar →</button>
          </div>

          {#if plan.loan_plan.priority_loan}
            {@const pl = plan.loan_plan.priority_loan}
            <div class="priority-box">
              <div>
                <small>🎯 PRIORIDADE #1</small>
                <strong>{pl.name} · {pl.interest_rate_monthly}% a.m.</strong>
                <small>Saldo {money(pl.balance, $hideValues)} · Parcela {money(pl.min_payment, $hideValues)}</small>
              </div>
              <strong data-flow="income">+{money(plan.loan_plan.recommended_extra_monthly, $hideValues)}/mês</strong>
            </div>

            {#if priorityWhatIf}
              <div class="whatif-box">
                <small><b>🎛 Simular amortização extra em {pl.name}</b></small>
                <div class="whatif-sliders">
                  <label>
                    <span>Mensal: <b>R$ {whatIfExtra.toLocaleString('pt-BR')}</b></span>
                    <input type="range" min="0" max="4000" step="50" bind:value={whatIfExtra} />
                  </label>
                  <label>
                    <span>Pontual: <b>R$ {whatIfLump.toLocaleString('pt-BR')}</b></span>
                    <input type="range" min="0" max="15000" step="100" bind:value={whatIfLump} />
                  </label>
                </div>
                <small>
                  Quita em <b>{priorityWhatIf.reduceTerm.months}m ({priorityWhatIf.reduceTerm.payoffLabel})</b> · Economiza <b data-flow="income">{money(priorityWhatIf.reduceTerm.interestSaved, $hideValues)}</b>
                </small>
              </div>
            {/if}
          {/if}
          <p class="verdict">{plan.loan_plan.verdict}</p>
        </div>

        <!-- Salary Allocation -->
        {#if plan.salary_allocation.length}
          <div class="panel">
            <p class="over">RATEIO INTELIGENTE DO SALÁRIO</p>
            <h3>Base: {money(plan.snapshot.expected_income, $hideValues)}/mês</h3>
            <div class="alloc-list">
              {#each plan.salary_allocation as item}
                {@const pct = Math.round((item.amount / allocTotal) * 100)}
                <div>
                  <div class="alloc-head">
                    <span>{item.label} <small class="inline">({pct}%)</small></span>
                    <b>{money(item.amount, $hideValues)}</b>
                  </div>
                  <div class="track"><i class={`bar-${item.kind}`} style:width={`${pct}%`}></i></div>
                </div>
              {/each}
            </div>
          </div>
        {/if}

        <!-- Persistent AI Memory -->
        <div class="panel memory-panel">
          <p class="over">🧠 MEMÓRIA PERMANENTE DA IA</p>
          <form class="memory-form" on:submit|preventDefault={addMemory}>
            <select bind:value={newMemoryCat} aria-label="Categoria da memória">
              <option value="lembrete">Lembrete</option>
              <option value="meta">Meta</option>
              <option value="evento">Evento</option>
              <option value="preferencia">Preferência</option>
            </select>
            <input type="text" maxlength="500" bind:value={newMemoryText} placeholder="Ex.: Em julho recebo férias…" />
            <button type="submit" class="ctrl-btn primary" disabled={savingMemory || newMemoryText.trim().length < 2}>＋</button>
          </form>
          {#if plan.memories?.length}
            <ul class="memory-list">
              {#each plan.memories as mem (mem.id)}
                <li>
                  <span class="mem-tag">{memoryCategoryLabels[mem.category] || 'Lembrete'}</span>
                  <span class="mem-text">{mem.text}</span>
                  <button type="button" class="mem-del" aria-label="Remover memória" on:click={() => removeMemory(mem.id)}>&times;</button>
                </li>
              {/each}
            </ul>
          {:else}
            <small>Diga “Lembre que…” no chat ou salve aqui fatos importantes da sua vida financeira.</small>
          {/if}
        </div>
      {/if}
    </div>
  </div>
</section>

<style>
  .assistant-shell { display: grid; gap: .75rem; }

  .bot-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: .75rem;
    flex-wrap: wrap;
    padding: .85rem 1rem;
    border-radius: 18px;
    background: var(--card);
    border: 1px solid var(--line);
  }
  .bot-id { display: flex; align-items: center; gap: .7rem; min-width: 0; }
  .bot-avatar { width: 38px; height: 38px; border-radius: 11px; flex-shrink: 0; }
  .bot-title { min-width: 0; }
  .bot-name-row { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }
  .bot-topbar h2 { font-size: 1.02rem; font-weight: 800; letter-spacing: -.03em; margin: 0; }
  .bot-controls { display: flex; align-items: center; gap: .4rem; flex-wrap: wrap; }

  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: .35rem;
    font-size: .68rem;
    font-weight: 750;
    padding: .16rem .52rem;
    border-radius: 99px;
    border: 1px solid var(--line);
    background: var(--finance-warn-soft);
    color: var(--finance-warn);
  }
  .status-pill.is-gemini { background: var(--finance-income-soft); color: var(--finance-income); border-color: transparent; }
  .status-pill .dot { width: 6px; height: 6px; border-radius: 99px; background: currentColor; }

  .ctrl-btn { padding: .38rem .68rem; font-size: .76rem; font-weight: 700; border-radius: 10px; border: 1px solid var(--line); background: var(--soft); color: inherit; cursor: pointer; }
  .ctrl-btn.primary { background: #4f46e5; border-color: #4f46e5; color: white; }
  .auto-pill.is-on { background: var(--finance-income-soft); color: var(--finance-income); border-color: var(--finance-income); }

  .live-strip { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem; }
  .live-pill {
    text-align: left;
    padding: .6rem .75rem;
    border-radius: 14px;
    border: 1px solid var(--line);
    background: var(--card);
    color: inherit;
    cursor: pointer;
    min-width: 0;
  }
  .live-pill b { display: flex; align-items: baseline; gap: .3rem; font-size: .88rem; margin-top: .1rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .grade-sub { font-size: .68rem; font-weight: 650; color: var(--muted); }

  .mobile-switch {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: .3rem;
    padding: .25rem;
    border-radius: 14px;
    background: var(--soft);
    border: 1px solid var(--line);
  }
  .mobile-switch button {
    border: 0;
    background: transparent;
    padding: .5rem .75rem;
    border-radius: 10px;
    font-size: .8rem;
    font-weight: 700;
    color: var(--muted);
  }
  .mobile-switch button[aria-selected="true"] {
    background: var(--card);
    color: inherit;
    box-shadow: 0 2px 6px rgba(15, 23, 42, .08);
  }

  .ai-hint-box { background: var(--card); border: 1px solid var(--line); border-left: 3px solid #4f46e5; border-radius: 14px; padding: .75rem .9rem; display: flex; align-items: center; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
  .ai-hint-box code { background: var(--soft); padding: .08rem .35rem; border-radius: 5px; font-size: .74rem; }
  .error-box { background: var(--finance-expense-soft); color: var(--finance-expense); border-radius: 12px; padding: .75rem .9rem; font-size: .84rem; }

  .profile-panel { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 1rem; display: grid; gap: .75rem; }
  .four-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr)); gap: .65rem; }
  .profile-foot { display: flex; gap: .65rem; align-items: end; flex-wrap: wrap; }

  .cockpit-grid { display: grid; gap: .85rem; align-items: start; }
  .chat-stage {
    display: grid;
    grid-template-rows: minmax(340px, 1fr) auto auto;
    gap: .6rem;
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 20px;
    padding: .85rem;
    min-height: 520px;
  }

  .chat-feed {
    display: flex;
    flex-direction: column;
    gap: .7rem;
    overflow-y: auto;
    max-height: 58vh;
    padding: .35rem .25rem;
    scroll-behavior: smooth;
  }

  .chat-welcome {
    margin: auto;
    text-align: center;
    max-width: 380px;
    padding: 1.5rem .75rem;
    display: grid;
    justify-items: center;
    gap: .55rem;
  }
  .welcome-logo { width: 48px; height: 48px; border-radius: 14px; box-shadow: 0 10px 24px -6px rgba(79, 70, 229, .4); }
  .chat-welcome h3 { font-size: 1.08rem; font-weight: 800; letter-spacing: -.03em; margin: 0; }
  .chat-welcome p { font-size: .83rem; color: var(--muted); line-height: 1.5; margin: 0; }
  .capabilities { display: flex; flex-wrap: wrap; justify-content: center; gap: .35rem; margin-top: .25rem; }
  .capabilities span { font-size: .72rem; font-weight: 650; padding: .24rem .55rem; border-radius: 99px; background: var(--soft); border: 1px solid var(--line); }

  .bubble-row { display: flex; justify-content: flex-start; }
  .bubble-row.is-user { justify-content: flex-end; }
  .bubble {
    max-width: 88%;
    padding: .75rem .95rem;
    border-radius: 18px 18px 18px 6px;
    background: var(--soft);
    border: 1px solid var(--line);
    display: grid;
    gap: .45rem;
  }
  .bubble.user {
    border-radius: 18px 18px 6px 18px;
    background: linear-gradient(135deg, #4338ca, #4f46e5);
    border-color: transparent;
    color: white;
  }
  .msg-plain { white-space: pre-wrap; font-size: .86rem; line-height: 1.48; }
  .msg-rich { font-size: .86rem; line-height: 1.52; display: grid; gap: .35rem; }
  .msg-rich :global(p) { margin: 0; }
  .msg-rich :global(ul) { margin: .1rem 0; padding-left: 1.15rem; display: grid; gap: .25rem; }
  .msg-meta { font-size: .68rem; opacity: .65; }

  .bubble.typing { display: inline-flex; align-items: center; gap: .35rem; padding: .85rem 1rem; }
  .bubble.typing span { width: 7px; height: 7px; border-radius: 99px; background: var(--muted); animation: dot-bounce 1s infinite ease-in-out; }
  .bubble.typing span:nth-child(2) { animation-delay: .15s; }
  .bubble.typing span:nth-child(3) { animation-delay: .3s; }
  @keyframes dot-bounce { 0%, 80%, 100% { transform: scale(.7); opacity: .45; } 40% { transform: scale(1); opacity: 1; } }

  .actions-card { margin-top: .25rem; padding: .75rem; border-radius: 14px; background: var(--card); border: 1px solid #4f46e5; display: grid; gap: .45rem; color: inherit; }
  .actions-card-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; font-size: .8rem; }
  .badge-ok { background: var(--finance-income-soft); color: var(--finance-income); font-size: .7rem; font-weight: 750; padding: .14rem .5rem; border-radius: 99px; }
  .act-row { display: flex; align-items: flex-start; gap: .45rem; font-weight: 500; font-size: .79rem; cursor: pointer; }
  .act-type { background: var(--soft); border: 1px solid var(--line); border-radius: 6px; padding: .08rem .38rem; font-size: .66rem; font-weight: 750; white-space: nowrap; }
  .act-label { flex: 1; }
  .apply-btn { margin-top: .2rem; width: 100%; }

  .prompt-rail {
    display: flex;
    gap: .4rem;
    overflow-x: auto;
    padding-bottom: .15rem;
    scrollbar-width: none;
  }
  .prompt-rail::-webkit-scrollbar { display: none; }
  .chip {
    flex-shrink: 0;
    background: var(--soft);
    border: 1px solid var(--line);
    border-radius: 99px;
    font-size: .74rem;
    font-weight: 650;
    padding: .36rem .72rem;
    color: inherit;
    cursor: pointer;
  }

  .chat-composer {
    display: flex;
    align-items: flex-end;
    gap: .5rem;
    padding: .5rem .5rem .5rem .95rem;
    border-radius: 22px;
    background: var(--soft);
    border: 1px solid var(--line);
    transition: border-color 150ms ease, box-shadow 150ms ease;
  }
  .chat-composer:focus-within {
    border-color: #6366f1;
    box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.16);
  }
  .chat-composer textarea {
    flex: 1;
    min-width: 0;
    min-height: 44px;
    max-height: 176px;
    border: 0;
    background: transparent;
    resize: none;
    padding: .55rem 0;
    font-size: .95rem;
    line-height: 1.45;
    color: inherit;
    outline: none;
    overflow-wrap: anywhere;
    word-break: break-word;
    box-sizing: border-box;
  }
  .composer-actions {
    display: flex;
    align-items: center;
    gap: .35rem;
    flex-shrink: 0;
    padding-bottom: .1rem;
  }
  @media (max-width: 640px) {
    .chat-composer textarea {
      font-size: 16px;
    }
  }
  .icon-action {
    width: 40px;
    height: 40px;
    min-width: 40px;
    padding: 0;
    border-radius: 999px;
    display: grid;
    place-items: center;
    font-size: 1.05rem;
    border: 1px solid var(--line);
    background: var(--card);
    color: inherit;
    cursor: pointer;
  }
  .send-btn { background: #4f46e5; border-color: #4f46e5; color: white; font-weight: 800; font-size: 1.1rem; }
  .voice-btn { position: relative; }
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
  }

  /* Plan & Memory Column */
  .plan-col { display: grid; gap: .85rem; min-width: 0; }
  .panel { background: var(--card); border: 1px solid var(--line); border-radius: 18px; padding: 1.05rem; min-width: 0; }
  .panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .5rem; flex-wrap: wrap; margin-bottom: .65rem; }
  .over { color: #616697; font-size: .66rem; font-weight: 800; text-transform: uppercase; letter-spacing: .12em; margin-bottom: .2rem; }
  :global(html.dark) .over { color: #b9b8ed; }
  h3 { font-size: .98rem; font-weight: 750; margin: 0; }
  small { display: block; color: var(--muted); font-size: .76rem; }
  small.inline { display: inline; }

  button, input, select { color: inherit; background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: .5rem .72rem; font-size: .84rem; }
  button.primary { background: #4f46e5; color: white; border-color: #4f46e5; font-weight: 700; }
  button:disabled { opacity: .48; cursor: not-allowed; }
  label { display: grid; gap: .28rem; font-size: .78rem; font-weight: 650; }

  .briefing-card { border-left: 3px solid #4f46e5; }
  .briefing-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .45rem; padding: .6rem; background: var(--soft); border-radius: 12px; margin: .6rem 0; }
  .briefing-metrics b { display: block; font-size: .88rem; margin-top: .1rem; }
  .briefing-list { margin: 0; padding-left: 1.1rem; display: grid; gap: .3rem; font-size: .8rem; color: var(--muted); }

  .priority-box { background: var(--soft); border: 1px solid var(--line); border-left: 3px solid var(--finance-expense-chart); border-radius: 12px; padding: .75rem; display: flex; align-items: center; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
  .whatif-box { margin-top: .65rem; padding: .7rem; background: var(--soft); border: 1px dashed var(--line); border-radius: 12px; display: grid; gap: .5rem; }
  .whatif-sliders { display: grid; grid-template-columns: 1fr 1fr; gap: .55rem; }
  .whatif-sliders input[type="range"] { padding: 0; border: 0; background: transparent; accent-color: #4f46e5; }
  .verdict { margin-top: .65rem; font-size: .8rem; color: var(--muted); line-height: 1.45; }

  .alloc-list { display: grid; gap: .55rem; margin-top: .6rem; }
  .alloc-head { display: flex; justify-content: space-between; font-size: .8rem; margin-bottom: .2rem; }
  .track { height: 6px; background: var(--line); border-radius: 99px; overflow: hidden; }
  .track i { display: block; height: 100%; border-radius: 99px; }
  .bar-essential { background: #64748b; }
  .bar-debt { background: #ef4444; }
  .bar-debt_attack { background: #4f46e5; }
  .bar-sinking { background: #f59e0b; }
  .bar-reserve { background: #10b981; }
  .bar-invest { background: #0ea5e9; }
  .bar-lifestyle { background: #8b5cf6; }

  .memory-panel { display: grid; gap: .6rem; }
  .memory-form { display: flex; gap: .4rem; }
  .memory-form input { flex: 1; min-width: 0; }
  .memory-list { list-style: none; margin: 0; padding: 0; display: grid; gap: .35rem; }
  .memory-list li { display: flex; align-items: center; gap: .45rem; padding: .45rem .6rem; background: var(--soft); border: 1px solid var(--line); border-radius: 10px; font-size: .8rem; }
  .mem-tag { background: var(--card); border: 1px solid var(--line); border-radius: 6px; padding: .08rem .38rem; font-size: .66rem; font-weight: 750; color: var(--muted); }
  .mem-text { flex: 1; min-width: 0; }
  .mem-del { border: 0; background: transparent; color: var(--muted); padding: .1rem .35rem; font-size: 1.05rem; cursor: pointer; }

  @media (min-width: 960px) {
    .mobile-switch { display: none; }
    .cockpit-grid { grid-template-columns: minmax(0, 1.35fr) minmax(0, 0.95fr); }
    .chat-stage { min-height: 620px; }
    .chat-feed { max-height: 64vh; }
  }
  @media (max-width: 959px) {
    .mobile-hidden { display: none; }
    .chat-stage { min-height: calc(100dvh - 18.5rem); }
    .chat-feed { max-height: calc(100dvh - 26rem); }
  }
</style>
