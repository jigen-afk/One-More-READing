import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, errorMessage, type Book, type Evidence, type Health, type Run, type Topic } from './api'
import { ContextPanel } from './ContextPanel'
import { BookPage, Library } from './Library'
import { Notes, Settings } from './Notes'
import { Home, TopicReview } from './Review'
import { Empty, Icon, Warning } from './ui'
import './styles.css'

const links = [
  { address: '/', title: '回顾', icon: 'home' },
  { address: '/library', title: '书库', icon: 'book' },
  { address: '/notes', title: '笔记', icon: 'notes' },
  { address: '/settings', title: '设置', icon: 'settings' },
] as const

function route() {
  const [page, id] = location.hash.slice(1).split('/').filter(Boolean)
  return { page, id }
}

function App() {
  const [{ page, id }, setRoute] = useState(route)
  const [books, setBooks] = useState<Book[]>([])
  const [topics, setTopics] = useState<Topic[]>([])
  const [health, setHealth] = useState<Health | null>(null)
  const [errors, setErrors] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [version, setVersion] = useState(0)
  const [run, setRun] = useState<Run | null>(null)
  const [evidence, setEvidence] = useState<Evidence | null>(null)
  const onSaved = useCallback(() => setVersion((number) => number + 1), [])
  const closeEvidence = useCallback(() => {
    setEvidence(null)
    const active = document.querySelector<HTMLElement>('[data-last-evidence]')
    active?.focus()
    active?.removeAttribute('data-last-evidence')
  }, [])
  const openEvidence = useCallback((item: Evidence) => {
    document.querySelector('[data-last-evidence]')?.removeAttribute('data-last-evidence')
    document.activeElement?.setAttribute('data-last-evidence', '')
    setEvidence(item)
  }, [])

  useEffect(() => {
    function updateRoute() {
      setRoute(route())
      setEvidence(null)
      window.scrollTo(0, 0)
    }
    addEventListener('hashchange', updateRoute)
    return () => removeEventListener('hashchange', updateRoute)
  }, [])
  useEffect(() => {
    let connected = true
    Promise.allSettled([api.health(), api.books(), api.topics()]).then(([healthData, booksData, topicsData]) => {
      if (!connected) return
      if (healthData.status === 'fulfilled') setHealth(healthData.value)
      if (booksData.status === 'fulfilled') setBooks(booksData.value)
      if (topicsData.status === 'fulfilled') setTopics(topicsData.value)
      const failure = [healthData, booksData, topicsData].find((item) => item.status === 'rejected')
      setErrors(failure?.status === 'rejected' ? errorMessage(failure.reason) : '')
      setLoaded(true)
    })
    return () => { connected = false }
  }, [version])

  const pickedBook = books.find((item) => item.id === id)
  const libraryProps = { books, openEvidence, onSaved, version }
  const annotationProps = { ...libraryProps, topics }
  const current = page === 'topic' ? '/' : '/' + (page || '')
  return <>
    <a href="#main-content" className="skip-link" onClick={(event) => {
      event.preventDefault()
      document.getElementById('main-content')?.focus()
    }}>跳到内容</a>
    <aside className="sidebar">
      <a href="#/" className="brand" aria-label="回读，回到首页">
        <span className="brand-mark"><Icon name="book" size={24} /></span>
        <span><strong>回读</strong><small>READING AGENT</small></span>
      </a>
      <nav aria-label="主导航">
        {links.map(({ address, title, icon }) => <a key={address} href={'#' + address} aria-current={current === address ? 'page' : undefined}>
          <Icon name={icon} /><span>{title}</span>
        </a>)}
      </nav>
      {topics.length > 0 && <section className="sidebar-topics">
        <h2>最近议题</h2>
        {topics.slice(0, 5).map((topic) => <a key={topic.id} href={`#/topic/${topic.id}`}
          aria-current={page === 'topic' && id === topic.id ? 'page' : undefined}>{topic.title}</a>)}
      </section>}
      <div className="sidebar-foot"><span className={health ? 'connected' : ''} />{health ? '本地工作区' : '等待连接'}</div>
    </aside>
    <main className="workspace" id="main-content" tabIndex={-1}>
      {errors && <div className="connection-warning"><Warning message={`读取工作区时遇到问题。 ${errors}`} />
        <button className="text-button" type="button" onClick={onSaved}>重新连接</button></div>}
      {page === 'topic' && id ? <TopicReview key={id} id={id} topic={topics.find((item) => item.id === id)}
        books={books} initialRun={run} openEvidence={openEvidence} onSaved={onSaved} />
        : page === 'library' ? id ? pickedBook ? <BookPage key={id} book={pickedBook} {...libraryProps} />
          : <div className="page"><Empty action={loaded && <a className="button secondary" href="#/library">返回书库</a>}>{loaded ? '找不到这本书。' : '正在读取书库…'}</Empty></div>
        : <Library {...libraryProps} />
        : page === 'notes' ? <Notes {...annotationProps} />
        : page === 'settings' ? <Settings {...annotationProps} health={health} />
        : <Home books={books} topics={topics} health={health} onStart={(next) => {
          setRun(next)
          onSaved()
          location.hash = '/topic/' + next.topic_id
        }} />}
    </main>
    {evidence && <ContextPanel key={evidence.evidence_id} evidence={evidence} book={books.find((item) => item.id === evidence.book_id)}
      topicId={page === 'topic' ? id : undefined} close={closeEvidence} onSaved={onSaved} />}
  </>
}

const container = document.getElementById('root')
if (!container) throw new Error('找不到页面挂载点')
createRoot(container).render(<App />)
