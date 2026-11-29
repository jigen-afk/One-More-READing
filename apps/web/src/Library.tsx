import { useEffect, useId, useRef, useState } from 'react'
import { api, errorMessage, retryKey, type Book, type Evidence, type Passage, type RecordImport } from './api'
import { AnnotationList } from './Notes'
import { Cover, Empty, Icon, PageHead, Warning } from './ui'

type LibraryProps = {
  books: Book[]
  openEvidence: (evidence: Evidence) => void
  onSaved: () => void
  version: number
}

export function Library({ books, onSaved }: LibraryProps) {
  const [importing, setImporting] = useState(false)
  const [search, setSearch] = useState('')
  const key = (value: string) => value.normalize('NFKC').toLocaleLowerCase().replace(/[《》]/g, '')
  const words = key(search.trim()).split(/\s+/).filter(Boolean)
  const visible = books.filter((book) => words.every((word) => key(`${book.title} ${book.author ?? ''}`).includes(word)))
  return <div className="page">
    <PageHead label="阅读资料" title="书库" text="管理作品、正文版本与随书导入的笔记。"
      actions={<button className="button primary" type="button" aria-expanded={importing} onClick={() => setImporting(!importing)}><Icon name={importing ? 'close' : 'plus'} size={17} />{importing ? '收起导入' : '导入书籍'}</button>} />
    {importing && <BookImport onSaved={onSaved} />}
    {books.length > 0 && <div className="search-box library-search"><Icon name="search" size={17} />
      <input type="search" aria-label="搜索书籍" placeholder="按书名或作者搜索" value={search}
        onChange={(event) => setSearch(event.target.value)} />
    </div>}
    {visible.length ? <div className="library-grid">{visible.map((book) =>
      <a className="library-item" key={book.id} href={`#/library/${book.id}`}>
        <Cover book={book} />
        <div><strong>{book.title}</strong><p>{book.author || '作者未填写'}</p>
          <small>{book.editions.length ? book.editions.map((item) => item.format.toUpperCase()).join(' · ') : '尚无正文'}</small></div>
        <Icon name="chevron" size={16} />
      </a>
    )}</div> : books.length ? <Empty>没有符合条件的书籍。</Empty> :
      !importing && <Empty action={<button className="button secondary" type="button" onClick={() => setImporting(true)}><Icon name="upload" size={17} />选择 EPUB 或 TXT</button>}>你的书库还是空的。</Empty>}
  </div>
}

function BookImport({ onSaved, extraBook }: { onSaved: () => void; extraBook?: Book }) {
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState(extraBook?.title ?? '')
  const [author, setAuthor] = useState(extraBook?.author ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState<Book | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  return <form className="surface stack import-form" onSubmit={async (event) => {
    event.preventDefault()
    if (!file || busy) return
    setBusy(true); setError(''); setSaved(null)
    try {
      const book = await api.importBook(file, title.trim(), author.trim())
      setSaved(book)
      setFile(null)
      if (fileRef.current) fileRef.current.value = ''
      if (!extraBook) { setTitle(''); setAuthor('') }
      onSaved()
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }}>
    <h2>{extraBook ? '添加正文版本' : '导入正文'}</h2>
    <label className="stack field-label">EPUB 或 UTF-8 TXT<input ref={fileRef} type="file" accept=".epub,.txt,text/plain,application/epub+zip" required onChange={(event) => setFile(event.target.files?.[0] ?? null)} /></label>
    <div className="form-grid">
      <label className="stack field-label">书名<input value={title} maxLength={300} placeholder="可从文件读取" onChange={(event) => setTitle(event.target.value)} /></label>
      <label className="stack field-label">作者<input value={author} maxLength={200} onChange={(event) => setAuthor(event.target.value)} /></label>
    </div>
    <div className="cluster"><button className="button primary" type="submit" disabled={busy || !file}>{busy ? '正在导入…' : '导入书籍'}</button>
      {saved && <a className="success" href={`#/library/${saved.id}`} role="status"><Icon name="check" size={17} />导入完成，打开《{saved.title}》</a>}
    </div>
    <Warning message={error} />
  </form>
}

export function BookPage({ book, books, onSaved, openEvidence, version }: LibraryProps & { book: Book }) {
  const [edition, setEdition] = useState(book.editions[0]?.id ?? '')
  const [passages, setPassages] = useState<Passage[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [chapter, setChapter] = useState('')
  const [view, setView] = useState<'notes' | 'text'>('notes')
  const activeEdition = edition || book.editions[0]?.id || ''
  useEffect(() => {
    if (!activeEdition || view !== 'text') return
    let current = true
    setLoading(true); setError('')
    api.passages(book.id, activeEdition)
      .then((data) => { if (current) setPassages(data) })
      .catch((reason) => { if (current) setError(errorMessage(reason)) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [book.id, activeEdition, view, version])
  const chapters = Array.from(new Set(passages.map((item) => item.chapter)))
  const activeChapter = chapter || chapters[0] || ''
  return <div className="page">
    <a className="text-button breadcrumb" href="#/library"><Icon name="book" size={16} />书库</a>
    <PageHead label="作品" title={book.title} text={book.author ?? undefined} />
    <div className="tabs" aria-label="书籍视图">
      <button type="button" aria-pressed={view === 'notes'} onClick={() => setView('notes')}>书中笔记</button>
      <button type="button" aria-pressed={view === 'text'} onClick={() => setView('text')}>正文</button>
    </div>
    {view === 'notes' ? <>
      <NoteImport book={book} edition={activeEdition} onSaved={onSaved} />
      <AnnotationList bookId={book.id} books={books} version={version} onSaved={onSaved} openEvidence={openEvidence} />
    </> : <>
      {book.editions.length > 0 ? <div className="cluster edition-controls">
        <label className="stack field-label">正文版本<select value={activeEdition} onChange={(event) => {
          setPassages([]); setChapter(''); setEdition(event.target.value)
        }}>{book.editions.map((item, index) => <option key={item.id} value={item.id}>版本 {index + 1} · {item.format.toUpperCase()}</option>)}</select></label>
        {chapters.length > 0 && <label className="stack field-label">章节<select value={activeChapter} onChange={(event) => setChapter(event.target.value)}>
          {chapters.map((item) => <option key={item} value={item}>{item}</option>)}
        </select></label>}
      </div> : <BookImport onSaved={onSaved} extraBook={book} />}
      {loading && <p className="muted" role="status">正在读取正文…</p>}
      <Warning message={error} />
      {!loading && passages.filter((item) => item.chapter === activeChapter).map((item) =>
        <button type="button" key={item.id} className="paragraph-link" onClick={() => openEvidence({
          evidence_id: item.id, passage_id: item.id, book_id: item.book_id, edition_id: item.edition_id,
          chapter: item.chapter, quote: item.text, source_kind: 'book_text', source_id: item.id, start: null, end: null,
        })}>{item.text}</button>)}
      {book.editions.length > 0 && <details className="note-form"><summary><Icon name="plus" size={17} />添加正文版本</summary><BookImport onSaved={onSaved} extraBook={book} /></details>}
    </>}
  </div>
}

function makeImport(value: unknown, book: Book, edition: string): RecordImport {
  if (typeof value !== 'object' || value === null) throw new Error('笔记文件中存在格式无效的记录。')
  const record = value as Partial<RecordImport>
  if (typeof record.source_id !== 'string' || !record.source_id.trim() || typeof record.text !== 'string' ||
      !record.text.trim() || (record.kind !== 'note' && record.kind !== 'highlight')) {
    throw new Error('每条记录需有 source_id、text 和 kind（highlight 或 note）。')
  }
  return {
    source_id: record.source_id, text: record.text, kind: record.kind, book_id: book.id,
    edition_id: edition || undefined, chapter: typeof record.chapter === 'string' ? record.chapter : undefined,
    note: typeof record.note === 'string' ? record.note : undefined,
  }
}

function NoteImport({ book, edition, onSaved }: { book: Book; edition: string; onSaved: () => void }) {
  const [files, setFiles] = useState<File | null>(null)
  const [text, setText] = useState('')
  const [kind, setKind] = useState<'highlight' | 'note'>('highlight')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const filename = useId()
  const fileInput = useRef<HTMLInputElement>(null)
  const request = useRef<{ payload: { kind: string; text: string; edition: string }; id: string } | null>(null)
  return <details className="surface note-form import-notes">
    <summary><Icon name="upload" size={17} />导入已有笔记</summary>
    <form className="stack" onSubmit={async (event) => {
      event.preventDefault()
      if (busy || (!files && !text.trim())) return
      setBusy(true); setError(''); setStatus('')
      try {
        let records: RecordImport[]
        if (files) {
          if (files.size > 5_000_000) throw new Error('笔记文件不能超过 5 MB。')
          const data: unknown = JSON.parse(await files.text())
          if (!Array.isArray(data) || !data.length) throw new Error('笔记文件需包含非空 JSON 数组。')
          records = data.map((item) => makeImport(item, book, edition))
        } else {
          request.current = retryKey(request.current, { kind, text, edition })
          records = [{ source_id: request.current.id, book_id: book.id, edition_id: edition || undefined, kind, text }]
        }
        await api.importAnnotations('manual', records)
        request.current = null
        setStatus('笔记导入完成')
        setText(''); setFiles(null)
        if (fileInput.current) fileInput.current.value = ''
        onSaved()
      } catch (reason) { setError(reason instanceof SyntaxError ? '笔记文件不是有效的 JSON。' : errorMessage(reason)) }
      finally { setBusy(false) }
    }}>
      {book.editions.length > 1 && <p className="muted small">笔记会与当前正文版本匹配。可在「正文」中切换版本。</p>}
      <label className="stack field-label">内容类型<select value={kind} disabled={!!files || busy} onChange={(event) => setKind(event.target.value as typeof kind)}>
        <option value="highlight">旧划线</option><option value="note">旧想法</option>
      </select></label>
      <label className="stack field-label">粘贴已有内容<textarea rows={3} value={text} maxLength={8000} disabled={!!files || busy}
        onChange={(event) => setText(event.target.value)} placeholder="粘贴原句以尝试定位" /></label>
      <label htmlFor={filename} className="field-label">或选择 JSON 笔记文件</label>
      <input id={filename} ref={fileInput} type="file" accept=".json,application/json" disabled={busy} onChange={(event) => setFiles(event.target.files?.[0] ?? null)} />
      <details className="format-help"><summary>查看文件格式</summary><pre>{JSON.stringify([{ source_id: 'line-001', kind: 'highlight', text: '原文片段' }], null, 2)}</pre></details>
      <div className="cluster"><button className="button primary" disabled={busy || (!text.trim() && !files)} type="submit">{busy ? '正在导入…' : '导入笔记'}</button>
        {status && <span className="success" role="status"><Icon name="check" size={17} />{status}</span>}</div>
      <Warning message={error} />
    </form>
  </details>
}
