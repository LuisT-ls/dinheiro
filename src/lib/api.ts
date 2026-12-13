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

export interface BankAccount {
  archived?: boolean;
  type?: AccountType;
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
}

export const getLedger = () => request<FinanceLedger>('/finance');
export const exportFinanceBackup = () => request<Record<string, unknown>>('/finance/export');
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
export interface CategoryBudget { id: string; category: string; month: string; amount: number }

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
}
export interface CardInvoice { id: string; card: string; closing: string; due: string; amount: number; paid?: string; account?: string }
