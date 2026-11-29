import { useEffect, useRef, useState } from 'react'
import { api, errorMessage, retryKey, type AnnotationInput, type Book, type Evidence, type Passage } from './api'
import { Icon, Warning } from './ui'

type TextRange = { passage_id: string; start: number; end: number }

function markedText(passage: Passage, evidence: Evidence) {
  const range = evidence.anchor?.find((item) => item.passage_id === passage.id) ??
    (passage.id === evidence.passage_id && evidence.source_kind !== 'annotation' ? evidence : null)
  if (!range || range.start === null || range.end === null) return passage.text
  const { start, end } = range
  const chars = Array.from(passage.text)
  if (start < 0 || end > chars.length || start >= end) return passage.text
  return <>{chars.slice(0, start).join('')}<mark>{chars.slice(start, end).join('')}</mark>{chars.slice(end).join('')}</>
}

export function ContextPanel({ evidence, book, topicId, close, onSaved }: {
  evidence: Evidence; book?: Book; topicId?: string; close: () => void; onSaved: () => void
}) {
  const [passages, setPassages] = useState<Passage[] | null>(null)
  const [selection, setSelection] = useState<TextRange | null>(null)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const [saving, setSaving] = useState(false)
  const [note, setNote] = useState('')
  const retryRef = useRef<{ payload: Omit<AnnotationInput, 'operation_id'>; id: string } | null>(null)
  const titleRef = useRef<HTMLHeadingElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    titleRef.current?.focus()
    function dismiss(event: KeyboardEvent) { if (event.key === 'Escape') close() }
    document.addEventListener('keydown', dismiss)
    return () => document.removeEventListener('keydown', dismiss)
  }, [close])
  useEffect(() => {
    if (!evidence.book_id || !evidence.passage_id) {
      setPassages([])
      return
    }
    let current = true
    api.passages(evidence.book_id, evidence.edition_id ?? undefined).then((data) => {
      if (!current) return
      const position = data.findIndex((passage) => passage.id === evidence.passage_id)
      if (position < 0) setError('找不到这个版本的原文位置。')
      const chapter = data[position]?.chapter
      setPassages(position < 0 ? [] : data.slice(Math.max(0, position - 2), position + 3).filter((item) => item.chapter === chapter))
    }).catch((reason) => {
      if (!current) return
      setPassages([])
      setError(errorMessage(reason))
    })
    return () => { current = false }
  }, [evidence.book_id, evidence.edition_id, evidence.passage_id])
  useEffect(() => {
    function readSelection() {
      const current = window.getSelection()
      if (!current?.rangeCount || current.isCollapsed) {
        setSelection(null)
        return
      }
      const range = current.getRangeAt(0)
      const node = range.startContainer
      const element = (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>('[data-passage-id]')
      const passageId = element?.dataset.passageId
      if (!element || !passageId || !bodyRef.current?.contains(element) || !element.contains(range.endContainer)) {
        setSelection(null)
        return
      }
      const prefix = document.createRange()
      prefix.selectNodeContents(element)
      prefix.setEnd(range.startContainer, range.startOffset)
      const start = Array.from(prefix.toString()).length
      const end = start + Array.from(range.toString()).length
      setSelection(end > start ? { passage_id: passageId, start, end } : null)
    }
    document.addEventListener('selectionchange', readSelection)
    return () => document.removeEventListener('selectionchange', readSelection)
  }, [])

  async function save(payload: Omit<AnnotationInput, 'operation_id'>) {
    if (saving) return
    setSaving(true); setError(''); setSaved('')
    retryRef.current = retryKey(retryRef.current, payload)
    try {
      await api.createAnnotation({ ...payload, operation_id: retryRef.current.id })
      retryRef.current = null
      setSaved(payload.kind === 'highlight' ? '划线已保存' : '想法已保存')
      if (payload.kind === 'note') setNote('')
      else window.getSelection()?.removeAllRanges()
      onSaved()
    } catch (reason) {
      setError(errorMessage(reason))
    } finally {
      setSaving(false)
    }
  }

  return <aside className="context-panel" aria-labelledby="context-title">
    <header className="context-header">
      <div><p className="eyebrow">阅读材料</p><h2 id="context-title" tabIndex={-1} ref={titleRef}>{book?.title || '证据详情'}</h2></div>
      <button className="icon-button" aria-label="关闭原文侧栏" onClick={close}><Icon name="close" /></button>
    </header>
    <div className="context-scroll" ref={bodyRef}>
      {evidence.chapter && <p className="field-label">{evidence.chapter}</p>}
      {passages === null ? <p role="status">正在读取原文…</p> : passages.length ? passages.map((passage) =>
        <p className="passage" key={passage.id} data-passage-id={passage.id}>{markedText(passage, evidence)}</p>
      ) : <blockquote className="material-quote">{evidence.quote}</blockquote>}
      {evidence.url && /^https?:\/\//i.test(evidence.url) && <a href={evidence.url} target="_blank" rel="noreferrer">打开外部来源 <Icon name="arrow" size={15} /></a>}
      {Boolean(passages?.length) && <div className="context-actions">
        <button className="button secondary" disabled={!selection || saving} onMouseDown={(event) => event.preventDefault()}
          onClick={() => selection && void save({ kind: 'highlight', ...selection, topic_id: topicId })}>
          <Icon name="plus" size={16} />保存选区划线
        </button>
        {!selection && <p className="muted small">选中同一段中的原文后保存划线。</p>}
      </div>}
      <form className="stack" onSubmit={(event) => {
        event.preventDefault()
        if (note.trim()) void save({ kind: 'note', text: note, passage_id: passages?.some((item) => item.id === evidence.passage_id) ? evidence.passage_id ?? undefined : undefined, topic_id: topicId })
      }}>
        <label className="stack field-label">我的想法<textarea rows={3} maxLength={8000} value={note} onChange={(event) => setNote(event.target.value)} placeholder="记下这一次的理解" /></label>
        <button className="button primary" type="submit" disabled={saving || !note.trim()}>保存想法</button>
      </form>
      <Warning message={error} />
      {saved && <p className="success" role="status"><Icon name="check" size={17} />{saved}</p>}
    </div>
  </aside>
}
