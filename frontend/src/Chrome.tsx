import { useEffect, useRef } from 'react'
import { Icon } from './Icon'
import { MORE, initials } from './modes'
import type { ChatMeta, Cust } from './types'

export function Drawer({ open, chats, cur, onClose, onNew, onOpen }: { open: boolean; chats: ChatMeta[]; cur: string | null; onClose: () => void; onNew: () => void; onOpen: (id: string) => void }) {
  const now = new Date()
  const day = (t: number) => {
    const d = new Date(t), diff = Math.floor((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()) / 864e5)
    return diff <= 0 ? 'Today' : diff === 1 ? 'Yesterday' : 'Earlier'
  }
  const when = (t: number) => (day(t) === 'Earlier' ? new Date(t).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' }) : day(t))
  const groups = ['Today', 'Yesterday', 'Earlier']
  return (
    <>
      <div className={'dmask' + (open ? ' on' : '')} onClick={onClose} />
      <aside className={'drawer' + (open ? ' on' : '')} id="drawer" aria-label="Chat history" aria-hidden={!open}>
        <div className="dh"><b>Menu</b><button className="ib" onClick={onClose} aria-label="Close history"><Icon n="close" /></button></div>
        <div style={{ padding: '0 14px 6px' }}><button className="btn ved" onClick={onNew} style={{ width: '100%', justifyContent: 'center' }}><Icon n="edit" /> New chat</button></div>
        <div className="dl">
          <h5 style={{ marginTop: 4 }}>Chat history</h5>
          {chats.length === 0 ? <div className="faint" style={{ padding: '12px 8px', fontSize: 12.5 }}>No chats yet.</div> : null}
          {groups.map((g) => {
            const cs = chats.filter((c) => day(c.updated) === g)
            return cs.length ? (
              <div key={g}>
                <h5>{g}</h5>
                {cs.map((c) => (
                  <button key={c.id} className={'hrow' + (c.id === cur ? ' on' : '')} onClick={() => onOpen(c.id)}>
                    {c.title}<small>{c.customer_name ? c.customer_name + ' · ' : ''}{when(c.updated)}</small>
                  </button>
                ))}
              </div>
            ) : null
          })}
        </div>
      </aside>
    </>
  )
}

export type PickerState = { kind: 'cust' | 'more'; slash: boolean; style: React.CSSProperties } | null

export function Picker({ st, customers, q, setQ, selected, onSelect, onMode, mode }: { st: PickerState; customers: Cust[]; q: string; setQ: (s: string) => void; selected: string | null; onSelect: (id: string | null) => void; onMode: (m: string) => void; mode: string }) {
  const inp = useRef<HTMLInputElement>(null)
  useEffect(() => { if (st && st.kind === 'cust' && !st.slash) setTimeout(() => inp.current?.focus(), 30) }, [st])
  if (!st) return <div className="picker" id="picker" role="dialog" aria-label="Choose a customer" />
  const ql = q.trim().toLowerCase()
  const rows = customers.filter((c) => !ql || c.name.toLowerCase().includes(ql) || c.money_sign.toLowerCase().includes(ql))
  return (
    <div className="picker on" id="picker" role="dialog" aria-label={st.kind === 'more' ? 'More modes' : 'Choose a customer'} style={st.style}>
      {st.kind === 'more' ? (
        <div className="pl">{Object.keys(MORE).map((k) => <button key={k} className={'prow' + (mode === k ? ' hl' : '')} onClick={() => onMode(k)}><span className="tx">{k}</span></button>)}</div>
      ) : (
        <>
          <div className="ps" hidden={st.slash}><Icon n="search" /><input ref={inp} aria-label="Search customer" placeholder="Search by name or Money Sign" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          <div className="pl cust">
            {rows.map((c, i) => (
              <button key={c.id} className={'prow real' + (i === 0 && ql ? ' hl' : '') + (selected === c.id ? ' hl' : '')} data-id={c.id} onClick={() => onSelect(c.id)}>
                <span className="av">{initials(c.name)}</span>
                <span className="tx">{c.name}<small>{c.money_sign} · FBS {c.fbs}</small></span>
                <span className="st">{c.band}</span>
              </button>
            ))}
            {!rows.length ? <div className="pnote">No customer found.</div> : null}
          </div>
        </>
      )}
    </div>
  )
}
