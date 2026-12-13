export type ServiceCategory = 'dev' | 'hardware' | 'infra' | 'outros';
export type PricingType = 'fixo' | 'hora' | 'misto';
export type QuoteStatus = 'rascunho' | 'enviado' | 'negociacao' | 'aprovado' | 'recusado' | 'concluido';
export type QuoteRevisionAction = 'edicao' | 'status' | 'exclusao' | 'restauracao';

export interface Service {
  id: string;
  nome: string;
  categoria: ServiceCategory;
  tipo_cobranca: PricingType;
  valor_base: number;
  custo_base: number;
  permite_peca: boolean;
  descricao_padrao: string | null;
  criado_em: string;
}

export interface ClientInfo {
  nome: string;
  telefone?: string | null;
  identificador_aparelho?: string | null;
}

export interface QuoteItemInput {
  service_id: string;
  nome: string;
  categoria?: ServiceCategory | null;
  mao_de_obra: number;
  custo_interno?: number;
  custo_peca?: number;
  horas_estimadas?: number | null;
  taxa_hora?: number | null;
  margem_seguranca?: number | null;
  descricao_customizada?: string | null;
}

export interface QuoteCreate {
  cliente: ClientInfo;
  itens: QuoteItemInput[];
  desconto?: number;
  taxa_deslocamento?: number;
  observacoes?: string | null;
}

export interface QuoteItemResponse extends QuoteItemInput {
  subtotal: number;
  margem_bruta?: number;
}

export interface QuoteResponse {
  id: string;
  cliente: ClientInfo;
  itens: QuoteItemResponse[];
  total_mao_de_obra: number;
  total_pecas: number;
  subtotal_bruto: number;
  desconto: number;
  taxa_deslocamento: number;
  valor_total: number;
  custo_interno_total?: number;
  margem_bruta?: number;
  margem_percentual?: number;
  status: QuoteStatus;
  criado_em: string;
  atualizado_em?: string | null;
  observacoes?: string | null;
  mensagem_whatsapp: string;
  share_token?: string | null;
}

export interface QuoteRevision {
  id: string;
  quote_id: string;
  acao: QuoteRevisionAction;
  alterado_em: string;
  cliente: ClientInfo;
  valor_total: number;
  status: QuoteStatus;
  quantidade_itens: number;
}

export interface AccessStatus {
  configured: boolean;
  authenticated: boolean;
}

export interface SuggestedService {
  service_id: string;
  nome: string;
  motivo: string;
}

export interface AIInterpretation {
  resumo_problema: string;
  servicos_sugeridos: SuggestedService[];
  observacoes_tecnicas: string;
}

export interface ServiceCreate {
  nome: string;
  categoria: ServiceCategory;
  tipo_cobranca: PricingType;
  valor_base: number;
  custo_base?: number;
  permite_peca: boolean;
  descricao_padrao?: string | null;
}

const API_BASE_URL = import.meta.env.VITE_API_URL ?? '/api';

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has('content-type')) {
    headers.set('content-type', 'application/json');
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: 'include',
    headers,
  });
  const data = await response.json().catch(() => null);

  if (!response.ok) {
    const detail = data && typeof data.detail === 'string' ? data.detail : 'Não foi possível concluir a operação.';
    throw new Error(detail);
  }

  return data as T;
}

export function getAccessStatus(): Promise<AccessStatus> {
  return request<AccessStatus>('/auth/me');
}

export function loginWithPin(pin: string): Promise<AccessStatus> {
  return request<AccessStatus>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ pin }),
  });
}

export function logoutFromApi(): Promise<AccessStatus> {
  return request<AccessStatus>('/auth/logout', { method: 'POST' });
}

export function getServices(): Promise<Service[]> {
  return request<Service[]>('/services');
}

export function seedServices(): Promise<Service[]> {
  return request<Service[]>('/services/seed', { method: 'POST' });
}

export function createService(service: ServiceCreate): Promise<Service> {
  return request<Service>('/services', {
    method: 'POST',
    body: JSON.stringify(service),
  });
}

export function updateService(id: string, service: ServiceCreate): Promise<Service> {
  return request<Service>(`/services/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify(service),
  });
}

export async function deleteService(id: string): Promise<void> {
  await request<{ message: string }>(`/services/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export function createQuote(quoteData: QuoteCreate): Promise<QuoteResponse> {
  return request<QuoteResponse>('/quotes', {
    method: 'POST',
    body: JSON.stringify(quoteData),
  });
}

export function getQuote(id: string): Promise<QuoteResponse> {
  return request<QuoteResponse>(`/quotes/${encodeURIComponent(id)}`);
}

export function updateQuote(id: string, quoteData: QuoteCreate): Promise<QuoteResponse> {
  return request<QuoteResponse>(`/quotes/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify(quoteData),
  });
}

export async function deleteQuote(id: string): Promise<void> {
  await request<{ success: boolean; message: string }>(`/quotes/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export function getQuotes(): Promise<QuoteResponse[]> {
  return request<QuoteResponse[]>('/quotes');
}

export function updateQuoteStatus(id: string, status: QuoteStatus): Promise<QuoteResponse> {
  return request<QuoteResponse>(`/quotes/${encodeURIComponent(id)}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  });
}

export function getQuoteHistory(id?: string): Promise<QuoteRevision[]> {
  const query = id ? `?quote_id=${encodeURIComponent(id)}` : '';
  return request<QuoteRevision[]>(`/quote-history${query}`);
}

export function getQuoteRevisions(id: string): Promise<QuoteRevision[]> {
  return request<QuoteRevision[]>(`/quotes/${encodeURIComponent(id)}/history`);
}

export function restoreQuote(id: string, revisionId: string): Promise<QuoteResponse> {
  return request<QuoteResponse>(
    `/quotes/${encodeURIComponent(id)}/restore/${encodeURIComponent(revisionId)}`,
    { method: 'POST' },
  );
}

export function getPublicQuote(id: string, token: string): Promise<QuoteResponse> {
  return request<QuoteResponse>(
    `/quotes/public/${encodeURIComponent(id)}?token=${encodeURIComponent(token)}`,
  );
}

export function updatePublicQuoteStatus(
  id: string,
  token: string,
  status: 'aprovado' | 'recusado',
): Promise<QuoteResponse> {
  return request<QuoteResponse>(
    `/quotes/public/${encodeURIComponent(id)}/status?token=${encodeURIComponent(token)}`,
    {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    },
  );
}

export function parseClientRequest(mensagem: string): Promise<AIInterpretation> {
  return request<AIInterpretation>('/ai/parse-request', {
    method: 'POST',
    body: JSON.stringify({ mensagem }),
  });
}

export type AccountType = 'checking' | 'wallet' | 'savings' | 'investment' | 'benefits';
export type EntryScope = 'pessoal' | 'profissional';
export type Currency = 'BRL' | 'USD' | 'EUR';
export type TaxCategory = 'saude' | 'educacao' | 'previdencia' | 'livro_caixa' | 'dependente' | 'outros';
export type AssetClass = 'renda_fixa' | 'tesouro' | 'acoes' | 'fiis' | 'etfs' | 'cripto' | 'previdencia' | 'outros';

export interface EntrySplit {
  category: string;
  amount: number;
  description?: string | null;
}

export interface BankAccount {
  archived?: boolean;
  type?: AccountType;
  currency?: Currency;
  id: string;
  name: string;
  opening: number;
}

export interface LedgerEntry {
  invoice?: string;
  card?: string;
  category?: string;
  reference?: string;
  notes?: string;
  tags?: string[];
  scope?: EntryScope;
  quote_id?: string;
  merchant?: string;
  splits?: EntrySplit[];
  reimbursable?: number;
  reimbursed?: boolean;
  reimbursed_by?: string;
  tax_deductible?: boolean;
  tax_category?: TaxCategory;
  provider_doc?: string;
  currency?: Currency;
  original_currency_amount?: number;
  fx_rate?: number;
  installments?: number;
  installmentNumber?: number;
  originalAmount?: number;
  id: string;
  account: string;
  day: string;
  description: string;
  kind: 'entrada' | 'fixo' | 'variável' | 'transferência';
  destination?: string;
  amount: number;
}

export interface FinancialGoal {
  id: string;
  name: string;
  target: number;
  current: number;
  deadline?: string | null;
  account?: string | null;
  notes?: string | null;
  archived?: boolean;
}

export interface CategoryRule {
  id: string;
  pattern: string;
  category: string;
  kind?: 'entrada' | 'fixo' | 'variável' | null;
  scope?: EntryScope | null;
  tags?: string[];
}

export interface InvestmentDividend {
  id: string;
  day: string;
  amount: number;
  kind: 'dividendo' | 'jcp' | 'rendimento' | 'aluguel';
}

export interface Investment {
  id: string;
  name: string;
  ticker?: string;
  asset_class: AssetClass;
  institution?: string;
  quantity: number;
  avg_price: number;
  current_price: number;
  currency?: Currency;
  annual_yield_pct?: number;
  notes?: string;
  dividends?: InvestmentDividend[];
}

export type LoanType = 'pessoal' | 'consignado' | 'financiamento' | 'cartao' | 'familiar' | 'outro';

export interface DebtItem {
  id: string;
  name: string;
  loan_type?: LoanType;
  balance: number;
  original_amount?: number;
  interest_rate_monthly: number;
  min_payment: number;
  total_installments?: number;
  paid_installments?: number;
  due_day?: number;
  creditor?: string;
  notes?: string;
  plan_id?: string;
}

export interface AssistantProfile {
  monthly_net_income: number;
  salary_days: number[];
  primary_focus: 'quitar_dividas' | 'reserva' | 'investir' | 'equilibrado';
  risk_profile: 'conservador' | 'moderado' | 'arrojado';
  strategy: 'avalanche' | 'snowball';
  notes?: string;
}

export interface ProposedAction {
  id: string;
  type:
    | 'create_account'
    | 'reconcile_account'
    | 'create_transfer'
    | 'create_card'
    | 'create_card_purchase'
    | 'pay_invoice'
    | 'create_entry'
    | 'delete_entry'
    | 'create_debt'
    | 'pay_debt'
    | 'update_debt'
    | 'create_plan'
    | 'settle_plan'
    | 'create_goal'
    | 'contribute_goal'
    | 'set_budget'
    | 'create_investment'
    | 'create_sinking_fund'
    | 'add_sinking_deposit'
    | 'update_profile'
    | 'save_memory';
  label: string;
  payload: Record<string, unknown>;
}

export interface AiStatus {
  mode: 'gemini' | 'local';
  model: string;
  configured: boolean;
  sdk_available: boolean;
  has_api_key: boolean;
}

export interface ProactiveAlert {
  id: string;
  severity: 'high' | 'medium' | 'info';
  kind: 'due_soon' | 'overdue' | 'budget_pace' | 'bill_increase' | 'idle_cash' | 'invoice_due';
  title: string;
  detail: string;
  cta_label: string;
  target: string;
  subtab?: string;
}

export interface AssistantBriefing {
  period_label: string;
  headline: string;
  spent_this_month: number;
  spent_prev_month: number;
  delta_pct: number | null;
  top_increase: { category: string; delta: number; current: number; previous: number } | null;
  top_saving: { category: string; delta: number; current: number; previous: number } | null;
  upcoming_5d_count: number;
  upcoming_5d_total: number;
  upcoming_5d_items: { description: string; day: string; amount: number }[];
  amortization_opportunity: number;
  highlights: string[];
}

export interface AssistantNote {
  id: string;
  text: string;
  category: 'meta' | 'lembrete' | 'preferencia' | 'evento';
  created_at: string;
}

export interface PersistedChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  source?: 'gemini' | 'local';
  actions?: ProposedAction[];
  applied?: boolean;
  created_at?: string;
}

export interface MasterPlan {
  today: string;
  month: string;
  ai_status: AiStatus;
  profile: AssistantProfile;
  health: {
    score: number;
    grade: string;
    runway_months: number;
    debt_to_income_pct: number;
    savings_rate_pct: number;
    overdue_count: number;
    breakdown: { reserve: number; debt: number; savings: number; punctuality: number };
  };
  snapshot: {
    expected_income: number;
    fixed_bills: number;
    actual_var_month: number;
    total_debt: number;
    total_debt_min: number;
    liquid: number;
    reserves: number;
    invested: number;
    open_invoices: number;
    net_worth: number;
    active_loans_count: number;
  };
  loan_plan: {
    strategy: 'avalanche' | 'snowball';
    recommended_extra_monthly: number;
    priority_loan: {
      id: string;
      name: string;
      balance: number;
      interest_rate_monthly: number;
      interest_rate_annual: number;
      min_payment: number;
      recommended_total_payment: number;
    } | null;
    baseline_months: number;
    baseline_interest: number;
    ai_months: number;
    ai_interest: number;
    months_saved: number;
    interest_saved: number;
    debt_free_label: string | null;
    avalanche_interest: number;
    snowball_interest: number;
    order: { id: string; name: string; month: number; rate: number }[];
    verdict: string;
  };
  salary_allocation: { label: string; amount: number; kind: string }[];
  checklist: { priority: 'high' | 'medium' | 'low'; title: string; detail: string; target: string }[];
  alerts: ProactiveAlert[];
  briefing: AssistantBriefing;
  memories: AssistantNote[];
}

export interface SinkingFund {
  id: string;
  name: string;
  target_amount: number;
  saved_amount: number;
  due_date: string;
  recurrence: 'annual' | 'semiannual' | 'once';
  category: string;
  notes?: string;
}

export interface SmartEntrySuggestion {
  description: string;
  amount: number | null;
  kind: 'entrada' | 'fixo' | 'variável';
  method: 'debit' | 'credit';
  category: string;
  day: string;
  installments: number;
  account: string | null;
  card: string | null;
  scope: EntryScope;
  tags: string[];
  confidence: 'high' | 'medium' | 'low';
  source: 'gemini' | 'local';
}

export interface ReceiptExtraction {
  description: string;
  merchant?: string | null;
  amount: number | null;
  day: string;
  kind: 'entrada' | 'fixo' | 'variável';
  method: 'debit' | 'credit';
  category: string;
  installments: number;
  provider_doc?: string | null;
  tax_deductible: boolean;
  tax_category?: TaxCategory | null;
  notes?: string | null;
  account?: string | null;
  card?: string | null;
}

export interface FxRatesResponse {
  base: 'BRL';
  rates: Record<Currency, number>;
  source: string;
  updated_at: string;
}

export interface OpenFinanceStatus {
  provider: string;
  configured: boolean;
  docs_url: string;
  env_vars: string[];
}

export interface FinanceLedger {
  accounts: BankAccount[];
  entries: LedgerEntry[];
  storage?: string;
  plans: PlanSeries[];
  budgets: CategoryBudget[];
  cards: CreditCard[];
  purchases: CardPurchase[];
  invoices: CardInvoice[];
  goals: FinancialGoal[];
  rules: CategoryRule[];
  investments: Investment[];
  debts: DebtItem[];
  sinking_funds: SinkingFund[];
}

export const getLedger = () => request<FinanceLedger>('/finance');
export const exportFinanceBackup = () => request<Record<string, unknown>>('/finance/export');
export const restoreFinanceBackup = (data: Record<string, unknown>, mode: 'merge' | 'replace' = 'merge') =>
  request<{ restored: Record<string, number>; total: number }>('/finance/restore', {
    method: 'POST',
    body: JSON.stringify({ version: 1, mode, data }),
  });
export const getFxRates = () => request<FxRatesResponse>('/finance/fx');
export const getOpenFinanceStatus = () => request<OpenFinanceStatus>('/finance/open-finance/status');
export const chatWithCopilot = (question: string, history: { role: 'user' | 'assistant'; text: string }[] = []) =>
  request<{ answer: string; source: 'gemini' | 'local' }>('/finance/ai/chat', {
    method: 'POST',
    body: JSON.stringify({ question, history }),
  });
export const parseReceiptOcr = (payload: { mime_type: string; data_base64: string; filename?: string }) =>
  request<ReceiptExtraction>('/finance/ai/parse-receipt', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
export const getMasterPlan = () => request<MasterPlan>('/finance/ai/plan');
export const getAiAlerts = () =>
  request<{ alerts: ProactiveAlert[]; briefing: AssistantBriefing; ai_status: AiStatus }>('/finance/ai/alerts');
export const getAssistantMessages = () => request<{ messages: PersistedChatMessage[] }>('/finance/ai/messages');
export const clearAssistantMessages = () => request<{ cleared: boolean }>('/finance/ai/messages', { method: 'DELETE' });
export const createAssistantNote = (text: string, category: AssistantNote['category'] = 'lembrete') =>
  request<AssistantNote>('/finance/ai/notes', { method: 'POST', body: JSON.stringify({ text, category }) });
export const deleteAssistantNote = (id: string) =>
  request<{ id: string }>('/finance/ai/notes/' + encodeURIComponent(id), { method: 'DELETE' });
export const saveAssistantProfile = (profile: AssistantProfile) =>
  request<AssistantProfile>('/finance/ai/profile', { method: 'PUT', body: JSON.stringify(profile) });
export const sendAssistantMessage = (message: string, history: { role: 'user' | 'assistant'; text: string }[] = []) =>
  request<{ message_id: string; reply: string; actions: ProposedAction[]; source: 'gemini' | 'local' }>('/finance/ai/assistant', {
    method: 'POST',
    body: JSON.stringify({ message, history }),
  });
export const applyAssistantActions = (actions: ProposedAction[], message_id?: string) =>
  request<{ applied: number; results: unknown[] }>('/finance/ai/apply-actions', {
    method: 'POST',
    body: JSON.stringify({ actions, ...(message_id ? { message_id } : {}) }),
  });
export const addAccount = (account: Omit<BankAccount, 'id'>) =>
  request<BankAccount>('/finance/accounts', { method: 'POST', body: JSON.stringify(account) });
export const addEntry = (entry: Omit<LedgerEntry, 'id'>) =>
  request<LedgerEntry>(entry.kind === 'transferência' ? '/finance/transfers' : '/finance/entries', { method: 'POST', body: JSON.stringify(entry) });

export function editAccount(id: string, account: Omit<BankAccount, 'id'>) {
  return request('/finance/accounts/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify(account) });
}

export function removeAccountData(id: string, keepAccount: boolean) {
  const path = '/finance/accounts/' + encodeURIComponent(id) + (keepAccount ? '/entries' : '');
  return request(path, { method: 'DELETE' });
}

export function deleteEntry(id: string) {
  return request<{ id: string }>('/finance/entries/' + encodeURIComponent(id), { method: 'DELETE' });
}

export function deleteCardPurchase(id: string) {
  return request<{ id: string }>('/finance/cards/purchases/' + encodeURIComponent(id), { method: 'DELETE' });
}

export function parseSmartEntry(text: string) {
  return request<SmartEntrySuggestion>('/finance/ai/parse-entry', {
    method: 'POST',
    body: JSON.stringify({ text }),
  });
}

export interface PlanRow {
  estimated?: boolean;
  settled_day?: string;
  settled_amount?: number;
  method?: 'debit' | 'credit';
  account?: string | null;
  card?: string | null;
  notes?: string | null;
  tags?: string[];
  scope?: EntryScope;
  quote_id?: string | null;
  description: string;
  category: string;
  day: string;
  kind: 'entrada' | 'fixo' | 'variável';
  amount: number;
  settled?: string;
}
export interface PlanSeries { id: string; rows: PlanRow[] }
export interface CategoryBudget { id: string; category: string; month: string; amount: number; rollover?: boolean }

export function financeAction<T = unknown>(path: string, payload?: unknown, method = 'POST') {
  return request<T>('/finance/' + path, {
    method,
    ...(payload !== undefined ? { body: JSON.stringify(payload) } : {}),
  });
}

export interface CreditCard { id: string; account?: string | null; name: string; limit: number; used: number; closing: number; due: number }
export interface CardPurchase {
  id: string;
  card: string;
  day: string;
  first_closing: string;
  description: string;
  category: string;
  amount: number;
  installments: number;
  kind: 'fixo' | 'variável';
  notes?: string;
  tags?: string[];
  scope?: EntryScope;
  reference?: string;
  merchant?: string;
  splits?: EntrySplit[];
  reimbursable?: number;
  reimbursed?: boolean;
  reimbursed_by?: string;
  tax_deductible?: boolean;
  tax_category?: TaxCategory;
  provider_doc?: string;
  currency?: Currency;
  original_currency_amount?: number;
  fx_rate?: number;
}
export interface CardInvoice { id: string; card: string; closing: string; due: string; amount: number; paid?: string; account?: string }
