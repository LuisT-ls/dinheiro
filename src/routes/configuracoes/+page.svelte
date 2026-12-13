<script lang="ts">
  import { onMount } from 'svelte';
  import { DEFAULT_BUSINESS_SETTINGS, getBusinessSettings, resetBusinessSettings, saveBusinessSettings, type BusinessSettings } from '$lib/settings';
  import { configureVaultLock, disableVaultLock, lockVaultNow, setAutoPrivacy, updateVaultTimeout, vaultSettings } from '$lib/vault';
  import { toast } from '$lib/toast';
  import Seo from '$lib/Seo.svelte';

  let form: BusinessSettings = { ...DEFAULT_BUSINESS_SETTINGS };
  let saved = '';
  let pinInput = '';
  let pinConfirm = '';
  let pinTimeout = 5;
  let pinError = '';

  onMount(() => {
    form = getBusinessSettings();
    pinTimeout = $vaultSettings.timeoutMinutes;
  });

  async function savePinLock() {
    pinError = '';
    const clean = pinInput.replace(/\D/g, '');
    if (clean.length !== 4) {
      pinError = 'Digite exatamente 4 números.';
      return;
    }
    if (clean !== pinConfirm.replace(/\D/g, '')) {
      pinError = 'Os dois PINs não conferem.';
      return;
    }
    try {
      await configureVaultLock(clean, pinTimeout);
      pinInput = '';
      pinConfirm = '';
      toast.success('🔒 Bloqueio por PIN ativado neste aparelho!');
    } catch (e) {
      pinError = e instanceof Error ? e.message : 'Não foi possível ativar o PIN.';
    }
  }

  function save() {
    form = { ...form, nome: form.nome.trim(), subtitulo: form.subtitulo.trim(), rodape: form.rodape.trim() };
    saveBusinessSettings(form);
    saved = 'Configurações salvas neste dispositivo.';
    window.setTimeout(() => (saved = ''), 3000);
  }

  function reset() {
    if (!window.confirm('Restaurar as configurações padrão?')) return;
    form = { ...resetBusinessSettings() };
    saved = 'Configurações padrão restauradas.';
    window.setTimeout(() => (saved = ''), 3000);
  }
</script>

<Seo title="Configurações comerciais | Dinheiro" description="Personalize identidade, validade, pagamento e garantias das suas propostas." />

<div class="space-y-7">
  <section class="flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
    <div><p class="eyebrow">Configuração do negócio</p><h1 class="mt-2 text-3xl font-extrabold tracking-[-0.055em] text-slate-950 sm:text-4xl">Dados comerciais</h1><p class="mt-2 max-w-2xl text-sm leading-6 text-slate-500">Essas informações aparecem no PDF e ajudam a deixar cada proposta com a sua identidade.</p></div>
    <a href="/" class="inline-flex items-center justify-center rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-bold text-slate-600 transition hover:border-indigo-200 hover:text-indigo-700">← Voltar ao orçamento</a>
  </section>

  {#if saved}<div class="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-semibold text-emerald-700" role="status">✓ {saved}</div>{/if}

  <form class="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_360px]" on:submit|preventDefault={save}>
    <section class="surface p-5 sm:p-6">
      <p class="eyebrow">Identidade</p><h2 class="mt-1 text-xl font-extrabold tracking-tight text-slate-900">Como você aparece para o cliente</h2><p class="mt-2 text-sm leading-6 text-slate-500">Use um nome e subtítulo curtos para manter o cabeçalho do orçamento elegante.</p>
      <div class="mt-5 grid gap-4 sm:grid-cols-2"><label><span class="field-label">Nome / marca</span><input class="field" bind:value={form.nome} required maxlength="100" placeholder="Ex.: Luís Teixeira" /></label><label><span class="field-label">Subtítulo</span><input class="field" bind:value={form.subtitulo} maxlength="120" placeholder="Soluções digitais & suporte técnico" /></label></div>
      <div class="mt-4 grid gap-4 sm:grid-cols-2"><label><span class="field-label">Telefone comercial</span><input class="field" bind:value={form.telefone} inputmode="tel" placeholder="(71) 99999-0000" /></label><label><span class="field-label">E-mail</span><input class="field" bind:value={form.email} type="email" placeholder="contato@seudominio.com" /></label></div>
      <label class="mt-4 block"><span class="field-label">Endereço ou cidade</span><input class="field" bind:value={form.endereco} placeholder="Salvador — BA" /></label>
    </section>

    <aside class="surface p-5 sm:p-6 lg:sticky lg:top-6"><p class="eyebrow">Proposta</p><h2 class="mt-1 text-xl font-extrabold tracking-tight text-slate-900">Padrões comerciais</h2><div class="mt-5 space-y-4"><label><span class="field-label">Validade (dias)</span><input class="field" type="number" min="1" max="90" bind:value={form.validade_dias} /></label><label><span class="field-label">Condição de pagamento</span><textarea class="field min-h-20 resize-y" bind:value={form.pagamento}></textarea></label><label><span class="field-label">Garantia de hardware</span><textarea class="field min-h-20 resize-y" bind:value={form.garantia_hardware}></textarea></label><label><span class="field-label">Suporte para desenvolvimento</span><textarea class="field min-h-20 resize-y" bind:value={form.garantia_dev}></textarea></label><label><span class="field-label">Rodapé do documento</span><textarea class="field min-h-20 resize-y" bind:value={form.rodape}></textarea></label></div></aside>

    <div class="flex flex-wrap gap-2 lg:col-span-2"><button type="submit" class="rounded-xl bg-indigo-600 px-5 py-3 text-sm font-bold text-white transition hover:bg-indigo-700">Salvar configurações</button><button type="button" class="rounded-xl border border-slate-200 bg-white px-5 py-3 text-sm font-bold text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700" on:click={reset}>Restaurar padrão</button></div>
  </form>

  <!-- Modo Cofre & Privacidade do App -->
  <section class="surface p-5 sm:p-6">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <p class="eyebrow">Segurança no celular & PWA</p>
        <h2 class="mt-1 text-xl font-extrabold tracking-tight text-slate-900">🔒 Modo Cofre & Privacidade Automática</h2>
        <p class="mt-1.5 max-w-2xl text-sm leading-6 text-slate-500">Proteja seus saldos em público abrindo o app sempre oculto e ative um PIN rápido de 4 dígitos ao voltar do segundo plano.</p>
      </div>
      {#if $vaultSettings.lockEnabled}
        <button type="button" class="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-xs font-bold text-indigo-700 transition hover:bg-indigo-100" on:click={lockVaultNow}>
          🔒 Bloquear app agora
        </button>
      {/if}
    </div>

    <div class="mt-5 grid gap-5 lg:grid-cols-2">
      <div class="rounded-2xl border border-slate-200 bg-slate-50 p-4">
        <label class="flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            class="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600"
            checked={$vaultSettings.autoPrivacyOnOpen}
            on:change={(e) => {
              const checked = e.currentTarget.checked;
              setAutoPrivacy(checked);
              toast.success(checked ? 'Privacidade automática ativada.' : 'Privacidade automática desativada.');
            }}
          />
          <div>
            <span class="block text-sm font-bold text-slate-900">Abrir sempre com valores ocultos</span>
            <span class="mt-0.5 block text-xs leading-5 text-slate-500">Toda vez que você abrir o Dinheiro (ou voltar após ficar em segundo plano), os valores ficam ocultos até você tocar em 👁 Mostrar.</span>
          </div>
        </label>
      </div>

      <div class="rounded-2xl border border-slate-200 bg-slate-50 p-4 space-y-3">
        <div class="flex items-center justify-between gap-2">
          <span class="text-sm font-bold text-slate-900">Bloqueio rápido por PIN (4 dígitos)</span>
          <span class={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${$vaultSettings.lockEnabled ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-200/70 text-slate-600'}`}>
            {$vaultSettings.lockEnabled ? 'Ativo' : 'Desativado'}
          </span>
        </div>

        <label class="block">
          <span class="field-label">Bloquear após ficar em segundo plano</span>
          <select
            class="field"
            bind:value={pinTimeout}
            on:change={() => {
              if ($vaultSettings.lockEnabled) {
                updateVaultTimeout(pinTimeout);
                toast.success('Tempo de bloqueio atualizado.');
              }
            }}
          >
            <option value={0}>Imediatamente ao sair do app</option>
            <option value={1}>Após 1 minuto</option>
            <option value={5}>Após 5 minutos</option>
            <option value={15}>Após 15 minutos</option>
          </select>
        </label>

        <form class="grid gap-2.5 sm:grid-cols-2" on:submit|preventDefault={savePinLock}>
          <input class="field text-center tracking-[0.25em]" type="password" inputmode="numeric" maxlength="4" bind:value={pinInput} placeholder="Novo PIN (4)" />
          <input class="field text-center tracking-[0.25em]" type="password" inputmode="numeric" maxlength="4" bind:value={pinConfirm} placeholder="Confirmar PIN" />
          {#if pinError}<p class="text-xs font-semibold text-rose-600 sm:col-span-2" role="alert">{pinError}</p>{/if}
          <div class="flex flex-wrap gap-2 sm:col-span-2">
            <button type="submit" class="rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-indigo-700">
              {$vaultSettings.lockEnabled ? 'Alterar PIN' : 'Ativar bloqueio por PIN'}
            </button>
            {#if $vaultSettings.lockEnabled}
              <button type="button" class="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-bold text-rose-700 transition hover:bg-rose-100" on:click={() => { disableVaultLock(); toast.info('Bloqueio por PIN desativado.'); }}>
                Desativar PIN
              </button>
            {/if}
          </div>
        </form>
      </div>
    </div>
  </section>
</div>
