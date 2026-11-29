import { useEffect, useId, useState } from 'react'
import { api, errorMessage, type Annotation, type Book, type Evidence, type Health, type Topic } from './api'
import { NoteForm } from './Review'
import { Empty, Icon, PageHead, Warning } from './ui'

type ListProps = {
  books: Book[]
  topics?: Topic[]
  version: number
  onSaved: () => void
  openEvidence: (evidence: Evidence) => void
}

export function Notes(props: ListProps) {
  return <div className="page">
    <PageHead label="我的记录" title="全部笔记" text="查找旧划线、个人想法和回顾中记下的内容。" />
    <NoteForm onSaved={props.onSaved} />
    <AnnotationList {...props} searchable />
  </div>
}

export function Settings({ health, ...props }: ListProps & { health: Health | null }) {
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const connection = (configured?: boolean) => health ? configured ? '已配置' : '未配置' : '连接状态未知'
  return <div className="page">
    <PageHead label="管理" title="设置" />
    <section className="surface settings-section">
      <div className="section-head"><h2>数据连接</h2></div>
      <dl className="settings-list">
        <div><dt>回答模型</dt><dd>{connection(health?.model_configured)}</dd></div>
        <div><dt>外部搜索</dt><dd>{connection(health?.external_configured)}</dd></div>
        <div><dt>微信读书</dt><dd><span>{connection(health?.weread_configured)}</span>
          <button className="button secondary" type="button" disabled={!health?.weread_configured || busy} onClick={async () => {
            setBusy(true); setStatus(''); setError('')
            try {
              await api.syncWeRead()
              setStatus('微信读书同步完成')
              props.onSaved()
            } catch (reason) { setError(errorMessage(reason)) }
            finally { setBusy(false) }
          }}>{busy ? '正在同步…' : '同步笔记'}</button></dd></div>
      </dl>
      <p className="muted small">连接凭证由服务端配置。</p>
      {status && <p className="success" role="status">{status}</p>}
      <Warning message={error} />
    </section>
    <section className="surface settings-section">
      <div className="section-head"><div><h2>导出</h2><p className="muted">下载笔记、书籍来源与议题关联。</p></div>
        <a className="button secondary" download="reading-agent-export.json" href={api.exportUrl}><Icon name="download" size={16} />导出 JSON</a></div>
    </section>
    <section className="settings-section"><h2>回收站</h2><AnnotationList {...props} trash /></section>
  </div>
}

export function AnnotationList({ books, topics, version, onSaved, openEvidence, bookId, searchable, trash }: ListProps & {
  bookId?: string; searchable?: boolean; trash?: boolean
}) {
  const searchId = useId()
  const [input, setInput] = useState('')
  const [term, setTerm] = useState('')
  const [filter, setFilter] = useState('')
  const [kind, setKind] = useState<'all' | 'highlight' | 'note'>('all')
  const [order, setOrder] = useState<'asc' | 'desc'>('desc')
  const [status, setStatus] = useState<'loading' | 'error' | 'ready'>('loading')
  const [error, setError] = useState('')
  const [records, setRecords] = useState<Annotation[]>([])
  useEffect(() => {
    let current = true
    setStatus('loading'); setError('')
    api.annotations({ q: term, book_id: bookId || filter, trash, order }).then((data) => {
      if (current) { setRecords(data); setStatus('ready') }
    }).catch((reason) => {
      if (current) { setError(errorMessage(reason)); setStatus('error') }
    })
    return () => { current = false }
  }, [term, filter, bookId, version, trash, order])
  const visible = records.filter((item) => kind === 'all' || item.kind === kind)
  return <section className="annotations">
    {!trash && <div className="cluster annotation-order">
      <label>时间排序 <select value={order} onChange={(event) => setOrder(event.target.value as typeof order)}>
        <option value="desc">最新在前</option>
        <option value="asc">最早在前</option>
      </select></label>
    </div>}
    {searchable && <form className="note-search" onSubmit={(event) => { event.preventDefault(); setTerm(input.trim()) }}>
      <label className="sr-only" htmlFor={searchId}>搜索笔记</label>
      <div className="search-box"><Icon name="search" size={17} /><input type="search" id={searchId} value={input} maxLength={500}
        placeholder="搜索笔记内容" onChange={(event) => { setInput(event.target.value); if (!event.target.value) setTerm('') }} /></div>
      <select aria-label="筛选书籍" value={filter} onChange={(event) => setFilter(event.target.value)}>
        <option value="">全部书籍</option>{books.map((book) => <option key={book.id} value={book.id}>{book.title}</option>)}
      </select>
      <select aria-label="筛选笔记类型" value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}>
        <option value="all">全部类型</option><option value="highlight">划线</option><option value="note">想法</option>
      </select>
      <button className="button secondary" type="submit">搜索</button>
    </form>}
    <Warning message={error} />
    {status === 'loading' ? <p className="muted" role="status">正在读取笔记…</p> :
      status === 'ready' && (visible.length ? <ul className="annotation-list">{visible.map((item) =>
        <AnnotationCard key={item.id} record={item} book={books.find((book) => book.id === item.book_id)}
          topic={topics?.find((topic) => topic.id === item.topic_id)} trash={trash} onSaved={onSaved} openEvidence={openEvidence} />)}</ul>
        : <Empty>{trash ? '回收站为空。' : term ? '没有找到符合条件的笔记。' : '这里还没有笔记。'}</Empty>)}
  </section>
}

function AnnotationCard({ record, book, topic, trash, onSaved, openEvidence }: {
  record: Annotation; book?: Book; topic?: Topic; trash?: boolean; onSaved: () => void; openEvidence: (evidence: Evidence) => void
}) {
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [draft, setDraft] = useState(record.text)
  const [error, setError] = useState('')
  const source = record.provider === 'weread' ? '微信读书' :
    record.provider === 'local' || !record.provider ? '本地记录' : '导入记录'
  const canLocate = !!record.book_id && !!record.passage_id
  async function run(task: () => Promise<unknown>) {
    if (busy) return
    setBusy(true); setError('')
    try { await task(); setEditing(false); setConfirmDelete(false); onSaved() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  return <li className="annotation-card">
    <div className="annotation-meta">
      <span className={record.kind === 'highlight' ? 'pill highlight' : 'pill'}>{record.kind === 'highlight' ? '划线' : '想法'}</span>
      <span>{source}</span>
      {record.recorded_at && <time dateTime={record.recorded_at}>{new Date(record.recorded_at).toLocaleString('zh-CN', {
        dateStyle: 'medium', timeStyle: 'short',
      })}</time>}
      {book && <a href={`#/library/${book.id}`}>{book.title}</a>}
      {topic && <a href={`#/topic/${topic.id}`}>{topic.title}</a>}
      {record.excluded && <span className="pill">已排除 AI 使用</span>}
      {record.kind === 'highlight' && !canLocate && <span>未定位原文</span>}
    </div>
    {record.kind === 'note' && record.original_text && <blockquote className="annotation-original">
      <span>原文</span>
      <p>{record.original_text}</p>
    </blockquote>}
    {editing ? <form className="stack" onSubmit={(event) => {
      event.preventDefault()
      if (draft.trim()) void run(() => api.editAnnotation(record.id, { text: draft, expected_version: record.version }))
    }}>
      <label className="stack field-label">笔记内容<textarea rows={3} maxLength={8000} value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
      <div className="cluster"><button className="button primary" type="submit" disabled={busy || !draft.trim()}>保存修改</button>
        <button className="button secondary" type="button" onClick={() => setEditing(false)}>取消</button></div>
    </form> : <p className="annotation-text">{record.text}</p>}
    <div className="cluster annotation-actions">
      {!trash && canLocate && <button className="text-button" type="button" onClick={() => openEvidence({
        evidence_id: record.id, source_id: record.id, source_kind: record.kind, quote: record.text, book_id: record.book_id,
        edition_id: record.edition_id, passage_id: record.passage_id, chapter: null, start: record.start, end: record.end,
        alignment_status: record.alignment_status,
      })}><Icon name="panel" size={16} />查看原文</button>}
      {!trash && record.kind === 'note' && !editing && <button className="text-button" type="button" disabled={busy}
        onClick={() => { setDraft(record.text); setEditing(true) }}>编辑</button>}
      {!trash && <button className="text-button" type="button" disabled={busy}
        onClick={() => void run(() => api.editAnnotation(record.id, { excluded: !record.excluded, expected_version: record.version }))}>
        {record.excluded ? '允许 AI 使用' : '排除 AI 使用'}
      </button>}
      {!trash ? <button className="text-button danger" type="button" disabled={busy} onClick={() => void run(() => api.deleteAnnotation(record.id))}>移到回收站</button>
        : <>
          <button className="text-button" type="button" disabled={busy} onClick={() => void run(() => api.restoreAnnotation(record.id))}>恢复</button>
          {!confirmDelete && <button className="text-button danger" type="button" disabled={busy} onClick={() => setConfirmDelete(true)}>永久删除</button>}
        </>}
    </div>
    {trash && confirmDelete && <div className="delete-confirm">
      <p>永久删除这条笔记？删除后无法从回收站恢复。</p>
      <div className="cluster"><button className="button danger-button" type="button" disabled={busy}
        onClick={() => void run(() => api.deleteAnnotation(record.id, true))}>确认永久删除</button>
        <button className="button secondary" type="button" onClick={() => setConfirmDelete(false)}>取消</button></div>
    </div>}
    <Warning message={error} />
  </li>
}
