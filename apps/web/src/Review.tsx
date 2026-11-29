import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, errorMessage, retryKey, type AnnotationInput, type Book, type Evidence, type Health, type Run, type Topic } from './api'
import { Composer, Cover, Empty, Icon, PageHead, Warning } from './ui'

const statusText: Record<Run['status'], string> = {
  queued: '正在排队', running: '正在准备材料', waiting_user: '等待补充',
  completed: '本轮结束', failed: '本轮未完成', cancelled: '已取消',
}
const running = (run: Run) => run.status === 'queued' || run.status === 'running'
const unresolved = (run: Run) => running(run) || run.status === 'waiting_user'

function useComposer() {
  const [input, onInput] = useState('')
  return { input, onInput }
}

export function Home({ books, topics, health, onStart }: {
  books: Book[]; topics: Topic[]; health: Health | null; onStart: (run: Run) => void
}) {
  const composer = useComposer()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const retryRef = useRef<({ payload: StartInput; id: string; topicId?: string }) | null>(null)

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || !composer.input.trim()) return
    setPending(true); setError('')
    const payload = runInput(composer)
    const attempt = retryKey(retryRef.current, payload) as { payload: StartInput; id: string; topicId?: string }
    retryRef.current = attempt
    try {
      if (!attempt.topicId) attempt.topicId = (await api.topic(payload.question.slice(0, 100))).id
      const run = await api.startRun({ ...payload, topic_id: attempt.topicId, user_event_id: attempt.id })
      onStart(run)
    } catch (reason) {
      setError(errorMessage(reason))
      setPending(false)
    }
  }

  return <div className="page home-page">
    <section className="welcome">
      <div className="welcome-art" aria-hidden="true"><i/><i/><i/><i/></div>
      <PageHead label="我的阅读" title="今天，想回顾什么？" text="带着一个问题，回到你读过、划过、想过的地方。" />
      <Composer {...composer} onSubmit={start} disabled={pending} home />
      <Warning message={error} />
      {health && !health.model_configured && <p className="home-hint">当前可查找阅读材料。配置模型后可根据材料生成回答。 <a href="#/settings">查看设置</a></p>}
    </section>
    <section className="home-section">
      <div className="section-head"><h2>最近议题</h2></div>
      {topics.length ? <ul className="lined-list">{topics.slice(0, 5).map((topic) => <li key={topic.id}>
        <a href={`#/topic/${topic.id}`}><span className="list-glyph"><Icon name="notes" size={17} /></span><strong>{topic.title}</strong><Icon name="arrow" size={17} /></a>
      </li>)}</ul> : <Empty>提出第一个问题后，议题会出现在这里。</Empty>}
    </section>
    <section className="home-section">
      <div className="section-head">
        <h2>从一本书开始</h2>
        <a className="text-button" href="#/library">打开书库 <Icon name="arrow" size={16} /></a>
      </div>
      {books.length ? <>
        <div className="book-strip">{books.slice(0, 4).map((book) => <a className="book-tile" key={book.id} href={`#/library/${book.id}`}>
          <Cover book={book} /><span><strong>{book.title}</strong>{book.author && <small>{book.author}</small>}</span>
        </a>)}</div>
        <button className="text-button random-button" type="button" onClick={() => {
          const book = books[Math.floor(Math.random() * books.length)]
          if (book) window.location.hash = '/library/' + book.id
        }}><Icon name="shuffle" size={17} />随便翻翻</button>
      </> : <Empty action={<a className="button secondary" href="#/library"><Icon name="plus" size={16} />导入第一本书</a>}>导入 EPUB 或 TXT，随时回到划线所在的段落。</Empty>}
    </section>
  </div>
}

type StartInput = Omit<Parameters<typeof api.startRun>[0], 'user_event_id'>

function runInput(composer: ReturnType<typeof useComposer>, topicId?: string): StartInput {
  return { topic_id: topicId, question: composer.input.trim() }
}

function mergeRun(previous: Run[], next: Run) {
  const existing = previous.find((run) => run.id === next.id)
  if (!existing) return [...previous, next]
  if (existing.revision > next.revision) return previous
  return previous.map((run) => run.id === next.id ? { ...run, ...next } : run)
}

export function TopicReview({ id, topic, books, initialRun, openEvidence, onSaved }: {
  id: string; topic?: Topic; books: Book[]; initialRun: Run | null
  openEvidence: (evidence: Evidence) => void; onSaved: () => void
}) {
  const composer = useComposer()
  const [runs, setRuns] = useState<Run[]>(initialRun?.topic_id === id ? [initialRun] : [])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [connection, setConnection] = useState(false)
  const [busy, setBusy] = useState(false)
  const [retryLoad, setRetryLoad] = useState(0)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const request = useRef<{ payload: StartInput; id: string } | null>(null)
  const resumeRequest = useRef<{ payload: { runId: string; revision: number; answer: string }; id: string } | null>(null)
  const active = runs.find(unresolved)
  const activeId = active?.id
  const stream = active && running(active)
  useEffect(() => {
    let current = true
    api.runs(id).then((data) => {
      if (!current) return
      setRuns((old) => old.reduce(mergeRun, data))
    }).catch((reason) => {
      if (current) setError(errorMessage(reason))
    }).finally(() => {
      if (current) setLoading(false)
    })
    return () => { current = false }
  }, [id, retryLoad])
  useEffect(() => {
    if (!activeId || !stream) return
    const channel = api.events(activeId)
    let live = true
    const apply = (next: Run) => {
      if (!live) return
      setRuns((old) => mergeRun(old, next))
      setConnection(false)
      if (!running(next)) channel.close()
    }
    channel.onopen = () => setConnection(false)
    channel.addEventListener('run', (event: MessageEvent<string>) => {
      try { apply(JSON.parse(event.data) as Run) } catch { setConnection(true) }
    })
    channel.onerror = () => {
      setConnection(true)
      void api.run(activeId).then(apply).catch(() => {})
    }
    return () => { live = false; channel.close() }
  }, [activeId, stream])

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || active || !composer.input.trim()) return
    setBusy(true); setError('')
    const payload = runInput(composer, id)
    request.current = retryKey(request.current, payload)
    try {
      const next = await api.startRun({ ...payload, user_event_id: request.current.id })
      setRuns((old) => mergeRun(old, next))
      request.current = null
      composer.onInput('')
      onSaved()
    } catch (reason) {
      setError(errorMessage(reason))
    } finally { setBusy(false) }
  }

  async function continueRun(run: Run, answer: string) {
    if (busy) return false
    setBusy(true); setError('')
    resumeRequest.current = retryKey(resumeRequest.current, { runId: run.id, revision: run.revision, answer })
    try {
      const next = await api.resumeRun(run.id, run.revision, answer, resumeRequest.current.id)
      setRuns((old) => mergeRun(old, next))
      resumeRequest.current = null
      return true
    } catch (reason) {
      setError(errorMessage(reason))
      return false
    } finally { setBusy(false) }
  }

  async function cancel(run: Run) {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await api.cancelRun(run.id)
      const confirmed = response?.id ? response : await api.run(run.id)
      setRuns((old) => mergeRun(old, confirmed))
    } catch (reason) {
      setError(errorMessage(reason))
    } finally { setBusy(false) }
  }

  async function deleteTopic() {
    setBusy(true); setError('')
    try {
      await api.deleteTopic(id)
      onSaved()
      location.hash = '/'
    } catch (reason) {
      setError(errorMessage(reason))
    } finally { setBusy(false) }
  }

  return <div className="page topic-page">
    <PageHead label="我的议题" title={topic?.title || '阅读议题'} actions={<div className="cluster">
      <button className="text-button danger" type="button" disabled={busy} onClick={() => setConfirmDelete(true)}>删除议题</button>
      <a className="button secondary" href="#/"><Icon name="plus" size={17} />新回顾</a>
    </div>} />
    {confirmDelete && <div className="delete-confirm" role="group" aria-label="确认删除议题">
      <p>将永久删除回顾历史和仅在本议题创建的记录。导入的记录及其他议题仍在使用的记录会保留。</p>
      <div className="cluster">
        <button className="button danger-button" type="button" disabled={busy} onClick={() => void deleteTopic()}>确认删除议题</button>
        <button className="button secondary" type="button" disabled={busy} onClick={() => setConfirmDelete(false)}>取消</button>
      </div>
    </div>}
    <div className="review-thread">
      {loading && <p role="status" className="muted">正在读取议题…</p>}
      {!loading && !runs.length && !error && <Empty>提出一个问题，开始本次阅读回顾。</Empty>}
      {runs.map((run) => <RunCard key={run.id} run={run} books={books} topicId={id} onSaved={onSaved}
        openEvidence={openEvidence} onContinue={continueRun} onCancel={cancel} busy={busy} />)}
    </div>
    {connection && active && running(active) && <p role="status" className="muted small">连接已中断，正在重新接收本轮进度…</p>}
    <Warning message={error} />
    {error && !runs.length && <button className="text-button" type="button" onClick={() => { setError(''); setRetryLoad((n) => n + 1) }}>重新读取议题</button>}
    <Composer {...composer} onSubmit={start} disabled={busy || Boolean(active)} />
  </div>
}

function RunCard({ run, books, topicId, onSaved, openEvidence, onContinue, onCancel, busy }: {
  run: Run; books: Book[]; topicId: string; onSaved: () => void; openEvidence: (evidence: Evidence) => void
  onContinue: (run: Run, answer: string) => Promise<boolean>; onCancel: (run: Run) => Promise<void>; busy: boolean
}) {
  const [answer, setAnswer] = useState('')
  const result = run.result
  const cards = new Map<string, Evidence>()
  for (const material of (result?.evidence ?? [])) {
    cards.set(material.evidence_id, material)
  }
  const personal = Array.from(cards.values()).filter((item) => !item.url && !item.source_kind.startsWith('external'))
  const external = Array.from(cards.values()).filter((item) => item.url || item.source_kind.startsWith('external'))

  return <article className="run">
    {run.question && <div className="question"><span>我的问题</span><p>{run.question}</p></div>}
    <div className="run-body">
      <div className="section-head">
        <p className={`run-status ${running(run) ? 'active' : ''}`} role="status">{statusText[run.status] ?? run.status}</p>
        {unresolved(run) && <button className="text-button" type="button" disabled={busy} onClick={() => void onCancel(run)}>取消本轮</button>}
      </div>
      {run.status === 'waiting_user' && <form className="stack" onSubmit={async (event) => {
        event.preventDefault()
        if (answer.trim() && await onContinue(run, answer.trim())) setAnswer('')
      }}>
        <label className="stack">{run.clarification || '补充要回顾的对象或范围'}
          <textarea rows={2} maxLength={2000} required value={answer} onChange={(event) => setAnswer(event.target.value)} />
        </label>
        <button className="button secondary" type="submit" disabled={busy || !answer.trim()}>继续本轮</button>
      </form>}
      {result?.answer && <p className="answer">{result.answer}</p>}
      {result?.limitation && <p className="limitation">{result.limitation}</p>}
      {!result && run.stop_reason && !unresolved(run) && <p className="limitation">{run.stop_reason}</p>}
      <MaterialList title="我的阅读材料" materials={personal} books={books} openEvidence={openEvidence} />
      <MaterialList title="外部材料" materials={external} books={books} openEvidence={openEvidence} />
      {!!result?.external_material?.length && <section className="materials">
        <h3>公开资料</h3>
        {result.external_material.map((book) => <div className="material" key={book.source_id}>
          <span className="material-caption">{book.source_label ?? '微信读书 · 书目线索'}</span>
          <span>{book.url ? <a href={book.url} target="_blank" rel="noopener noreferrer">{book.title}</a> : book.title}</span>
          {book.author && <span className="muted">{book.author}</span>}
          {book.snippet && <span className="muted">{book.snippet}</span>}
          {!!book.excerpts?.length && <details>
            <summary>微信读书热门划线片段</summary>
            {book.excerpts.map((excerpt) => <blockquote key={excerpt.source_id}>
              {excerpt.chapter && <small className="muted">{excerpt.chapter}</small>}
              <p className="material-quote">{excerpt.text}{excerpt.truncated && '…'}</p>
            </blockquote>)}
          </details>}
          {book.excerpts_unavailable && <small className="muted">热门划线暂不可用。</small>}
        </div>)}
      </section>}
      {run.status === 'completed' && <NoteForm topicId={topicId} onSaved={onSaved} />}
    </div>
  </article>
}

function MaterialList({ title, materials, books, openEvidence }: {
  title: string; materials: Evidence[]; books: Book[]; openEvidence: (evidence: Evidence) => void
}) {
  if (!materials.length) return null
  return <section className="materials"><h3>{title}</h3>
    {materials.map((material) => {
      const book = books.find((item) => item.id === material.book_id)
      const kind = ({ book_text: '书籍原文', highlight: '划线', note: '个人想法',
        external: '外部来源', external_snippet: '搜索摘要' } as Record<string, string>)[material.source_kind]
      return <button type="button" className="material" key={material.evidence_id} onClick={() => openEvidence(material)}>
        <span className="material-caption"><span>{[book?.title, material.chapter].filter(Boolean).join(' · ') || kind || '来源材料'}</span>
          <span className="material-action"><Icon name="panel" size={17} />查看来源</span></span>
        <span className="material-quote">{material.quote}</span>
      </button>
    })}
  </section>
}

export function NoteForm({ topicId, onSaved }: { topicId?: string; onSaved: () => void }) {
  const [text, setText] = useState('')
  const [state, setState] = useState<'idle' | 'saving' | 'saved'>('idle')
  const [error, setError] = useState('')
  const key = useRef<{ payload: Omit<AnnotationInput, 'operation_id'>; id: string } | null>(null)
  return <details className="note-form">
    <summary><Icon name="plus" size={17} />记下想法</summary>
    <form className="stack" onSubmit={async (event) => {
      event.preventDefault()
      if (!text.trim() || state === 'saving') return
      const payload = { kind: 'note' as const, text, topic_id: topicId }
      key.current = retryKey(key.current, payload)
      setState('saving'); setError('')
      try {
        await api.createAnnotation({ ...payload, operation_id: key.current.id })
        key.current = null
        setText(''); setState('saved'); onSaved()
      } catch (reason) { setError(errorMessage(reason)); setState('idle') }
    }}>
      <label className="stack field-label">我的想法<textarea rows={3} maxLength={8000} value={text} onChange={(event) => {
        setText(event.target.value)
        if (state === 'saved') setState('idle')
      }} /></label>
      <div className="cluster"><button className="button primary" type="submit" disabled={state === 'saving' || !text.trim()}>保存想法</button>
        {state === 'saved' && <span className="success" role="status"><Icon name="check" size={17} />已保存</span>}</div>
      <Warning message={error} />
    </form>
  </details>
}
