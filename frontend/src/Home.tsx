import { useEffect, useRef, useState } from 'react'
import { Art, Icon } from './Icon'
import { MODES, MORE, SUBS, TABICON, TABS, phText } from './modes'
import type { Cust, LibItem } from './types'

type CProps = {
  compact?: boolean
  cust: Cust | null
  draft: string
  setDraft: (s: string) => void
  mode: string
  setMode: (m: string) => void
  onMore: (el: HTMLElement) => void
  onPickChip: () => void
  onClear: () => void
  onSend: () => void
  busy: boolean
  moreOpen: boolean
}

export function Composer(p: CProps) {
  const ta = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const i = ta.current
    if (i) { i.style.height = 'auto'; i.style.height = Math.min(180, i.scrollHeight) + 'px' }
  }, [p.draft])
  const inMore = !!MORE[p.mode]
  return (
    <div className={'composer' + (p.compact ? ' compact' : '')} id="composer">
      <div className="crow">
        {p.cust ? (
          <span className="cchip" role="button" tabIndex={0} onClick={p.onPickChip} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); p.onPickChip() } }}>
            <Icon n="spark" />{p.cust.name}
            <button aria-label="Remove customer" onClick={(e) => { e.stopPropagation(); p.onClear() }}><Icon n="close" /></button>
          </span>
        ) : (
          <span className="cchip none" role="button" tabIndex={0} onClick={p.onPickChip} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); p.onPickChip() } }}>Select Customer</span>
        )}
      </div>
      <label className="sr-only" htmlFor="vin">Message the assistant</label>
      <textarea id="vin" ref={ta} rows={1} placeholder={phText(p.mode, p.cust)} value={p.draft}
        onChange={(e) => p.setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); if (p.draft.trim() && !p.busy) p.onSend() } }} />
      <div className="bar">
        {p.compact ? null : (
          <div className="modes" role="tablist" aria-label="Mode">
            {Object.keys(MODES).map((k) => (
              <button key={k} className={'mode' + (p.mode === k ? ' on' : '')} role="tab" aria-selected={p.mode === k} onClick={() => p.setMode(k)}>{k}<Icon n={MODES[k].icon} /></button>
            ))}
            <button className={'mode' + (inMore ? ' on' : '')} aria-haspopup="menu" onClick={(e) => p.onMore(e.currentTarget)}>{inMore ? p.mode : 'More'}<Icon n="grid" /></button>
          </div>
        )}
        <span className="sp" />
        <button className="send" id="vsend" aria-label="Send" disabled={p.busy || !p.draft.trim()} onClick={p.onSend}><Icon n="send" /></button>
      </div>
    </div>
  )
}

const remap = (t: string) => (t === 'Next meeting' ? 'Assess' : t === 'RIA support' ? 'Learn' : t)

function statusTag(s: string) {
  if (s === 'blocked') return <span className="tg blk">Not on current data</span>
  if (s === 'na') return <span className="tg na">Not applicable</span>
  return null
}

type LProps = { lib: LibItem[]; tab: string; setTab: (t: string) => void; sub: string; setSub: (s: string) => void; onAsk: (l: LibItem) => void }

export function Library({ lib, tab, setTab, sub, setSub, onAsk }: LProps) {
  const items = lib.map((l) => ({ ...l, tab: remap(l.tab) }))
  const car = useRef<HTMLDivElement>(null)
  const [pages, setPages] = useState({ n: 1, at: 0, l: false, r: false })
  const subs = SUBS[tab]
  const cur = subs && !subs.some((s) => s[0] === sub) ? subs[0][0] : sub
  const cards = items.filter((l) => l.tab === tab && (!subs || l.sub === cur))
  const upd = () => {
    const c = car.current
    if (!c) return
    const w = c.clientWidth, sw = c.scrollWidth
    setPages({ n: Math.max(1, Math.ceil((sw - 4) / w)), at: Math.round(c.scrollLeft / Math.max(1, w)), l: c.scrollLeft >= 8, r: c.scrollLeft + w < sw - 8 })
  }
  useEffect(() => { upd(); const t = setTimeout(upd, 60); window.addEventListener('resize', upd); return () => { clearTimeout(t); window.removeEventListener('resize', upd) } }, [tab, sub, lib])
  useEffect(() => { if (car.current) car.current.scrollLeft = 0 }, [tab, sub])
  return (
    <div id="lib">
      <div className="jtabs" role="tablist" aria-label="Prompt library">
        {TABS.map((t) => (
          <button key={t} className={'jt' + (tab === t ? ' on' : '')} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>
            <Icon n={TABICON[t]} />{t} <small>{items.filter((l) => l.tab === t).length}</small>
          </button>
        ))}
      </div>
      {subs ? (
        <div className="subs" role="tablist" aria-label={tab + ' sections'}>
          {subs.map((s) => (
            <button key={s[0]} className={'sub' + (cur === s[0] ? ' on' : '')} role="tab" aria-selected={cur === s[0]} onClick={() => setSub(s[0])}>
              {s[1]} <small>{items.filter((l) => l.tab === tab && l.sub === s[0]).length}</small>
            </button>
          ))}
        </div>
      ) : null}
      <div className="carwrap">
        <button className="cnav l" aria-label="Previous" hidden={!pages.l} onClick={() => car.current?.scrollBy({ left: -car.current.clientWidth, behavior: 'smooth' })}><Icon n="chevl" /></button>
        <div className="car" id="car" ref={car} onScroll={() => requestAnimationFrame(upd)}>
          {cards.map((l) => (
            <button className={'cd' + (l.status === 'blocked' || l.status === 'na' ? ' cdis' : '')} data-tab={l.tab} key={l.id} onClick={() => onAsk(l)} title={l.note || undefined}>
              <span className="artp"><Art k={l.art} /></span>
              <b>{l.title}</b>
              <span className="ds">{l.desc || l.q}</span>
              <span className="ft"><span className="tg"><Icon n="file" /> {l.tag}</span>{statusTag(l.status)}</span>
            </button>
          ))}
        </div>
        <button className="cnav r" aria-label="Next" hidden={!pages.r} onClick={() => car.current?.scrollBy({ left: car.current.clientWidth, behavior: 'smooth' })}><Icon n="chev" /></button>
      </div>
      <div className="dots" aria-hidden="true">{pages.n > 1 ? Array.from({ length: pages.n }, (_, i) => <i key={i} className={i === Math.min(pages.at, pages.n - 1) ? 'on' : ''} />) : null}</div>
    </div>
  )
}
