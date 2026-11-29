import { useId, type FormEvent, type ReactNode } from 'react'
import type { Book } from './api'

const paths = {
  book: 'M12 6.5C9 4.6 5.7 4.6 3 5.5v13c2.7-.9 6-.9 9 1 3-1.9 6.3-1.9 9-1v-13c-2.7-.9-6-.9-9 1Zm0 0v13',
  home: 'm3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
  notes: 'M6 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm2 5h8m-8 4h8m-8 4h4',
  settings: 'M4 7h16M4 17h16M8 4v6m8 4v6',
  arrow: 'M4 12h15m-6-6 6 6-6 6',
  up: 'M12 20V4m-6 6 6-6 6 6',
  plus: 'M12 5v14M5 12h14',
  shuffle: 'm17 3 4 4-4 4m0 2 4 4-4 4M3 7h3c4 0 5 10 10 10h5M3 17h3c2 0 3-2 4-4m4-5c.6-.6 1.3-1 2-1h5',
  close: 'm6 6 12 12m0-12L6 18',
  panel: 'M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm9 0v16',
  search: 'M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-1.5 4.5L21 21',
  upload: 'M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4M12 4v11M7 9l5-5 5 5',
  download: 'M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4M12 4v11m-5-5 5 5 5-5',
  chevron: 'm9 5 7 7-7 7',
  check: 'm4 12 5 5L20 6',
} as const

export function Icon({ name, size = 19 }: { name: keyof typeof paths; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d={paths[name]} />
  </svg>
}

export function PageHead({ label, title, text, actions }: {
  label: string; title: string; text?: string; actions?: ReactNode
}) {
  return <header className="page-head">
    <div><p className="eyebrow">{label}</p><h1>{title}</h1>{text && <p className="lede">{text}</p>}</div>
    {actions && <div className="cluster">{actions}</div>}
  </header>
}

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="empty"><Icon name="book" size={26} /><p>{children}</p>{action}</div>
}

export function Warning({ message }: { message: string }) {
  return message ? <p className="warning" role="alert">{message}</p> : null
}

export function Composer({ input, onInput, disabled, onSubmit, home = false }: {
  input: string; onInput: (text: string) => void; disabled?: boolean
  onSubmit: (event: FormEvent<HTMLFormElement>) => void; home?: boolean
}) {
  const id = useId()
  return <form className="composer" onSubmit={onSubmit}>
    <label className="sr-only" htmlFor={id}>回顾问题</label>
    <textarea id={id} value={input} onChange={(e) => onInput(e.target.value)} rows={home ? 3 : 2}
      maxLength={4000} placeholder={home ? '输入阅读问题，或输入「联网搜索：书名或关键词」' : '继续当前议题，也可以要求联网补查…'}
      required disabled={disabled} />
    <div className="composer-actions">
      <button className="button primary composer-submit" type="submit" disabled={disabled || !input.trim()}>
        {home ? '开始回顾' : '发送'} <Icon name="up" size={16} />
      </button>
    </div>
  </form>
}

export function Cover({ book }: { book: Book }) {
  const variant = (book.title.codePointAt(0) ?? 0) % 4
  return <span aria-hidden="true" className={`cover cover-${variant}`}><Icon name="book" size={19} /></span>
}
