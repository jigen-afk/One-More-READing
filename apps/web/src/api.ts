export type Status = 'queued' | 'running' | 'waiting_user' | 'completed' | 'failed' | 'cancelled'

export interface Health {
  status: string
  model_configured: boolean
  weread_configured: boolean
  external_configured: boolean
}

export interface Edition {
  id: string
  format: string
}

export interface Book {
  id: string
  title: string
  author: string | null
  editions: Edition[]
}

export interface Passage {
  id: string
  chapter: string
  ordinal: number
  text: string
  edition_id: string
  book_id: string
}

export interface Annotation {
  id: string
  kind: 'highlight' | 'note'
  text: string
  book_id: string | null
  edition_id: string | null
  passage_id: string | null
  start: number | null
  end: number | null
  alignment_status: string | null
  provider: string | null
  excluded: boolean
  deleted: boolean
  topic_id?: string | null
  version: number
  recorded_at?: string
  original_text?: string | null
}

export interface Topic {
  id: string
  title: string
}

export interface Evidence {
  evidence_id: string
  quote: string
  book_id: string | null
  edition_id: string | null
  passage_id: string | null
  chapter: string | null
  start: number | null
  end: number | null
  source_kind: string
  source_id: string
  url?: string | null
  alignment_status?: string | null
  anchor?: { passage_id: string; start: number; end: number }[]
}

export interface RunResult {
  answer: string
  evidence: Evidence[]
  external_material?: {
    source_id: string
    source_label?: string
    snippet?: string
    title: string
    author: string
    url: string | null
    excerpts?: { source_id: string; text: string; chapter: string | null; truncated: boolean }[]
    excerpts_unavailable?: boolean
  }[] | null
  citations: { evidence_id: string }[]
  limitation?: string | null
  receipt?: unknown
}

export interface Run {
  id: string
  topic_id: string
  status: Status
  question?: string
  clarification?: string | null
  outcome?: string | null
  result?: RunResult | null
  revision: number
  stop_reason?: string | null
}

export type RecordImport = {
  source_id: string
  book_id?: string
  edition_id?: string
  text: string
  kind: 'highlight' | 'note'
  chapter?: string
  note?: string
}

export type AnnotationInput = {
  kind: 'highlight' | 'note'
  text?: string
  passage_id?: string
  start?: number
  end?: number
  topic_id?: string
  operation_id: string
}

const encode = encodeURIComponent

export function query(params: Record<string, string | boolean | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  return search.size ? '?' + search.toString() : ''
}

function detailText(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((item) => detailText(item)).filter(Boolean).join('；')
  if (detail && typeof detail === 'object') {
    for (const field of ['message', 'msg', 'detail', 'code', 'error'] as const) {
      if (field in detail) {
        const text = detailText((detail as Record<string, unknown>)[field])
        if (text) return text
      }
    }
  }
  return null
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, options)
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null)
    const detail = detailText(payload)
    const fallback = response.status === 404 ? '内容已不存在或无法访问' : '请求未完成'
    throw new Error(detail || `${fallback}（${response.status}）`)
  }
  return response.status === 204 ? undefined as T : response.json()
}

function json<T>(path: string, method: string, payload?: unknown) {
  return request<T>(path, {
    method,
    ...(payload === undefined ? {} : {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  })
}

export const api = {
  health: () => request<Health>('/health'),
  books: () => request<Book[]>('/books'),
  passages: (bookId: string, editionId?: string) =>
    request<Passage[]>(`/books/${encode(bookId)}/passages${query({ edition_id: editionId })}`),
  importBook: (file: File, title: string, author: string) =>
    request<Book>('/books/import' + query({ filename: file.name, title, author }), {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
    }),
  annotations: (params: { q?: string; book_id?: string; trash?: boolean; order?: 'asc' | 'desc' } = {}) =>
    request<Annotation[]>('/annotations' + query(params)),
  importAnnotations: (provider: string, records: RecordImport[]) =>
    json<unknown>('/annotations/import', 'POST', { provider, records }),
  createAnnotation: (input: AnnotationInput) => json<unknown>('/annotations', 'POST', input),
  editAnnotation: (id: string, update: { excluded?: boolean; text?: string; expected_version?: number }) =>
    json<unknown>('/annotations/' + encode(id), 'PATCH', update),
  deleteAnnotation: (id: string, permanent = false) =>
    json<unknown>('/annotations/' + encode(id) + query({ permanent }), 'DELETE'),
  restoreAnnotation: (id: string) => json<unknown>('/annotations/' + encode(id) + '/restore', 'POST'),
  exportUrl: '/api/export',
  topics: () => request<Topic[]>('/topics'),
  topic: (title: string) => json<Topic>('/topics', 'POST', { title }),
  deleteTopic: (id: string) => json<void>('/topics/' + encode(id), 'DELETE'),
  runs: (topicId: string) => request<Run[]>('/runs' + query({ topic_id: topicId })),
  run: (id: string) => request<Run>('/runs/' + encode(id)),
  startRun: (payload: { topic_id?: string; question: string; user_event_id: string }) =>
    json<Run>('/runs', 'POST', payload),
  cancelRun: (id: string) => json<Run>('/runs/' + encode(id) + '/cancel', 'POST'),
  resumeRun: (id: string, revision: number, answer: string, userEvent: string) =>
    json<Run>('/runs/' + encode(id) + '/resume', 'POST', { revision, answer, user_event_id: userEvent }),
  events: (id: string) => new EventSource('/api/runs/' + encode(id) + '/events'),
  syncWeRead: () => json<unknown>('/integrations/weread/sync', 'POST'),
}

export const errorMessage = (error: unknown) => error instanceof Error ? error.message : '请求失败，请重试'

export function retryKey<T>(previous: { payload: T; id: string } | null, payload: T) {
  return previous && JSON.stringify(previous.payload) === JSON.stringify(payload)
    ? previous
    : { payload, id: crypto.randomUUID() }
}
