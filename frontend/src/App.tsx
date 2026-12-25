import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { getChat, getCustomers, getLibrary, listChats, saveChat, streamChat } from './api'
import { Drawer, Picker, type PickerState } from './Chrome'
import { Composer, Library } from './Home'
import { Icon } from './Icon'
import { LOGO } from './logo'
import { MODEDEF } from './modes'
import { MsgView } from './Thread'
import type { AMsg, Chat, ChatMeta, Cust, LibItem, Msg, Step } from './types'

const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4)
const firstPara = (t: string) => (t || '').split(/\n\s*\n/)[0] || ''

export default function App() {
  const [customers, setCustomers] = useState<Cust[]>([])
  const [custId, setCustId] = useState<string | null>(null)
  const [mode, setMode] = useState('Ask')
  const [tab, setTab] = useState('Assess')
  const [sub, setSub] = useState('Emergency Planning')
  const [lib, setLib] = useState<LibItem[]>([])
  const [chats, setChats] = useState<ChatMeta[]>([])
  const [chat, setChat] = useState<Chat | null>(null)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState('')
  const [drawer, setDrawer] = useState(false)
  const [picker, setPicker] = useState<PickerState>(null)
  const [pq, setPq] = useState('')
  const [toast, setToast] = useState<string | null>(null)
  const pending = useRef<{ text: string; pid?: string | null } | null>(null)
  const abort = useRef<AbortController | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const chatRef = useRef<Chat | null>(null)
  chatRef.current = chat

  const cust = useMemo(() => customers.find((c) => c.id === custId) || null, [customers, custId])
  const hasThread = !!(chat && chat.messages.length)

  const say = useCallback((m: string) => {
    setToast(m)
    window.setTimeout(() => setToast((t) => (t === m ? null : t)), 2800)
  }, [])

  const refreshChats = useCallback(() => { listChats().then((c) => setChats(c)).catch(() => {}) }, [])

  useEffect(() => {
    getCustomers().then(setCustomers).catch(() => say('Cannot reach the server. Is it running?'))
    refreshChats()
    const open = new URL(window.location.href).searchParams.get('chat')
    if (open) openChat(open)
  }, [])
  useEffect(() => { getLibrary(custId).then(setLib).catch(() => {}) }, [custId])

  // save the chat a moment after it changes (not while an answer is streaming)
  useEffect(() => {
    if (!chat || !chat.messages.length || busy) return
    const t = window.setTimeout(() => { saveChat(chat).then(refreshChats).catch(() => {}) }, 500)
    return () => window.clearTimeout(t)
  }, [chat, busy])

  // ---------- picker ----------
  // The customer list always opens at the Select Customer chip (the More menu at its button): below it when
  // there is room, otherwise above, and it follows the chip when the page scrolls or resizes.
  const pickerAnchor = useRef<HTMLElement | null>(null)
  const composerEl = () => (document.getElementById('composer') || document.body) as HTMLElement
  const custAnchor = () => (document.querySelector('#composer .cchip') || composerEl()) as HTMLElement
  const place = (a: HTMLElement): React.CSSProperties => {
    const r = a.getBoundingClientRect(), vw = window.innerWidth, vh = window.innerHeight, w = Math.min(320, vw - 24)
    const left = Math.max(12, Math.min(vw - w - 12, r.left))
    const below = vh - r.bottom, above = r.top
    return below >= 240 || below >= above ? { left, top: r.bottom + 6, bottom: 'auto' } : { left, top: 'auto', bottom: vh - r.top + 6 }
  }
  const openPicker = useCallback((anchor: HTMLElement | null, slash: boolean, kind: 'cust' | 'more' = 'cust') => {
    const a = kind === 'cust' || !anchor ? custAnchor() : anchor
    pickerAnchor.current = a
    setPicker({ kind, slash, style: place(a) })
  }, [])
  const closePicker = useCallback(() => { setPicker(null); setPq('') }, [])
  const pickerKind = picker?.kind
  useEffect(() => {
    if (!pickerKind) return
    const re = () => {
      let a = pickerAnchor.current
      if (!a || !a.isConnected) a = pickerAnchor.current = custAnchor()      // the composer moved (home to chat)
      setPicker((p) => (p ? { ...p, style: place(a!) } : p))
    }
    window.addEventListener('resize', re)
    window.addEventListener('scroll', re, true)
    const t = window.setTimeout(re, 60)
    return () => { window.removeEventListener('resize', re); window.removeEventListener('scroll', re, true); window.clearTimeout(t) }
  }, [pickerKind])

  useEffect(() => {
    if (draft.startsWith('/')) { setPq(draft.slice(1)); if (!picker) openPicker(composerEl(), true) }
    else if (picker && picker.slash) closePicker()
  }, [draft])

  // ---------- chat helpers ----------
  const patchMsg = (id: string, fn: (m: AMsg) => AMsg) =>
    setChat((c) => (c ? { ...c, messages: c.messages.map((m) => (m.r === 'a' && m.id === id ? fn(m) : m)) } : c))

  const scrollToMsg = (id: string) => window.setTimeout(() => {
    const el = document.getElementById('m-' + id), b = scrollRef.current
    if (el && b) b.scrollTop += el.getBoundingClientRect().top - b.getBoundingClientRect().top - 10
  }, 40)

  const newChat = useCallback(() => {
    abort.current?.abort()
    setBusy(false); setChat(null); setDraft(''); setDrawer(false)
  }, [])

  // The open chat's id lives in the address (?chat=id), so a refresh reopens it
  const chatId = chat && chat.messages.length ? chat.id : null
  useEffect(() => {
    const u = new URL(window.location.href)
    if ((u.searchParams.get('chat') || null) === chatId) return
    if (chatId) u.searchParams.set('chat', chatId)
    else u.searchParams.delete('chat')
    window.history.replaceState(null, '', u.pathname + u.search + u.hash)
  }, [chatId])

  const handleEvent = (aid: string, e: any) => {
    if (e.type === 'step')
      patchMsg(aid, (m) => {
        const s: Step = { id: e.id, label: e.label, detail: e.detail || '', status: e.status, ms: e.ms }
        const i = m.steps.findIndex((x) => x.id === s.id)
        return { ...m, steps: i >= 0 ? m.steps.map((x, k) => (k === i ? s : x)) : [...m.steps, s] }
      })
    else if (e.type === 'thinking')
      patchMsg(aid, (m) => {
        const i = m.steps.findIndex((x) => x.id === e.sid)
        if (i >= 0) return { ...m, steps: m.steps.map((x, k) => (k === i ? { ...x, detail: x.detail + e.delta } : x)) }
        const s: Step = { id: e.sid, label: '', detail: e.delta, status: 'running', ms: 0, kind: 'thought' }
        return { ...m, steps: [...m.steps.map((x) => (x.kind === 'thought' ? { ...x, status: 'done' as const } : x)), s] }
      })
    else if (e.type === 'meta')
      patchMsg(aid, (m) => ({ ...m, pid: e.prompt_id ?? null, title: e.title, status: e.status, mode: e.mode, customerName: e.customer, snapshot: e.snapshot, file: e.file }))
    else if (e.type === 'blocks') patchMsg(aid, (m) => ({ ...m, blocks: e.blocks || [] }))
    else if (e.type === 'text') patchMsg(aid, (m) => ({ ...m, text: (m.text || '') + e.delta, kind: e.kind || m.kind }))
    else if (e.type === 'text_replace') patchMsg(aid, (m) => ({ ...m, text: e.text }))
    else if (e.type === 'follow') patchMsg(aid, (m) => ({ ...m, follow: e.items || [], followLabel: e.label }))
    else if (e.type === 'scenario') patchMsg(aid, (m) => ({ ...m, scn: e.state }))
    else if (e.type === 'done') patchMsg(aid, (m) => ({ ...m, phase: 'done', open: false, ms: e.ms, cached: !!e.cached, model: e.model ?? null, steps: m.steps.map((x) => (x.kind === 'thought' ? { ...x, status: 'done' as const } : x)) }))
    else if (e.type === 'error') patchMsg(aid, (m) => ({ ...m, phase: 'done', open: true, error: e.message }))
  }

  /** Ask a question. `o.pid` is a library prompt id; `o.cust` overrides the selected customer. */
  const ask = useCallback(async (text: string, o: { pid?: string | null; cust?: string | null; regen?: string; needsCust?: boolean; scenario?: any } = {}) => {
    text = (text || '').trim()
    if (!text) return
    if (busy) { say('The assistant is still answering. Wait a moment.'); return }
    const cid = o.cust !== undefined ? o.cust : custId
    if (!cid && o.needsCust) {
      pending.current = { text, pid: o.pid }
      openPicker(composerEl(), true); say('Pick a customer first. This answer is about one customer.')
      return
    }
    const cur = chatRef.current
    const base: Chat = cur || { id: uid(), title: 'New chat', customer_id: cid, customer_name: customers.find((c) => c.id === cid)?.name || '', updated: Date.now(), messages: [] }
    let msgs: Msg[] = base.messages.map((m) => (m.r === 'a' ? { ...m, open: false } : m))
    const history = msgs.filter((m): m is AMsg => m.r === 'a' && !!m.pid && m.phase === 'done' && !m.error && m.status !== 'blocked' && m.status !== 'na')
      .slice(-8).map((m) => ({ prompt_id: m.pid, title: m.title, lead: firstPara(m.text) }))
    let um: Msg | null = null
    if (o.regen) msgs = msgs.filter((m) => m.id !== o.regen)
    // scenario inputs given earlier in this chat; a form only counts as waiting if it is the last answer
    const answers = msgs.filter((m): m is AMsg => m.r === 'a')
    const lastScn = [...answers].reverse().find((m) => m.scn)?.scn
    const scenario = o.scenario ?? (lastScn ? { ...lastScn, pending: answers[answers.length - 1]?.scn?.pending ?? null } : null)
    // everything already asked or offered in this chat, so follow-ups never repeat
    const seen = {
      texts: [...msgs.filter((m) => m.r === 'u').map((m) => m.text), ...answers.flatMap((m) => m.follow.map((f) => f.q))],
      ids: [...new Set(answers.flatMap((m) => [m.pid, ...m.follow.map((f) => f.id)]).filter((x): x is string => !!x && x !== 'typed'))],
    }
    if (!o.regen) { um = { id: uid(), r: 'u', text }; msgs = [...msgs, um] }
    const aid = uid()
    const am: AMsg = { id: aid, r: 'a', qtext: text, pid: o.pid ?? undefined, steps: [], blocks: [], text: '', follow: [], phase: 'think', open: true, fb: null, customerName: customers.find((c) => c.id === cid)?.name || null }
    msgs = [...msgs, am]
    const title = base.title === 'New chat' ? (text.length > 40 ? text.slice(0, 38) + '…' : text) : base.title
    setChat({ ...base, title, customer_id: cid, customer_name: customers.find((c) => c.id === cid)?.name || '', messages: msgs })
    setDraft(''); setBusy(true)
    if (um) scrollToMsg(um.id)
    const ac = new AbortController()
    abort.current = ac
    let rolledBack = false
    try {
      await streamChat({ customer_id: cid, prompt_id: o.pid ?? null, text, history, mode, scenario, seen }, (e) => {
        if (e.type === 'error' && /^Pick a customer first/.test(e.message || '')) {
          rolledBack = true
          pending.current = { text, pid: o.pid }
          setChat((c) => (c ? { ...c, messages: c.messages.filter((m) => m.id !== aid && m.id !== um?.id) } : c))
          openPicker(composerEl(), true); say('Pick a customer first. This answer is about one customer.')
          return
        }
        handleEvent(aid, e)
      }, ac.signal)
      patchMsg(aid, (m) => (m.phase === 'think' && !rolledBack ? { ...m, phase: 'done', open: false } : m))
    } catch (err: any) {
      if (err?.name !== 'AbortError') patchMsg(aid, (m) => ({ ...m, phase: 'done', open: true, error: 'The request failed: ' + (err?.message || 'server not reachable') }))
    } finally {
      setBusy(false)
    }
  }, [busy, custId, customers, mode, openPicker, say])

  const askLib = (l: LibItem) => {
    if (l.cust && !custId) { pending.current = { text: l.q, pid: l.id }; openPicker(composerEl(), true); say('Pick a customer first. This answer is about one customer.'); return }
    ask(l.q, { pid: l.id, needsCust: l.cust })
  }

  // ---------- customer ----------
  const selectCust = (id: string | null) => {
    closePicker()
    if (draft.startsWith('/')) setDraft('')
    if (id !== custId) {
      const c = chatRef.current
      if (c && c.messages.length) newChat()
      setCustId(id)
    }
    const p = pending.current
    pending.current = null
    if (p && id) window.setTimeout(() => ask(p.text, { pid: p.pid, cust: id }), 80)
    else window.setTimeout(() => document.getElementById('vin')?.focus({ preventScroll: true }), 40)
  }

  const send = () => {
    const t = draft.trim()
    if (!t) return
    if (t.startsWith('/')) {
      const q = t.slice(1).trim().toLowerCase()
      const hit = customers.find((c) => !q || c.name.toLowerCase().includes(q) || c.money_sign.toLowerCase().includes(q))
      if (hit) selectCust(hit.id)
      else say('No customer found.')
      return
    }
    ask(t)
  }

  const openChat = async (id: string) => {
    try {
      const c = await getChat(id)
      abort.current?.abort(); setBusy(false)
      setChat(c); setCustId(c.customer_id); setDrawer(false)
      setTimeout(() => { if (scrollRef.current) scrollRef.current.scrollTop = 0 }, 30)
    } catch { say('Could not open that chat.') }
  }

  // ---------- message actions ----------
  const actions = {
    onThink: (id: string) => patchMsg(id, (m) => ({ ...m, open: !m.open })),
    onFb: (id: string, v: 'up' | 'down') => patchMsg(id, (m) => ({ ...m, fb: m.fb === v ? null : v })),
    onCopy: (m: AMsg) => {
      const t = [m.text, ...m.blocks.map((b: any) => (b.type === 'table' ? [b.cols.join('\t'), ...b.rows.map((r: string[]) => r.join('\t'))].join('\n') : ''))].filter(Boolean).join('\n\n')
      try { navigator.clipboard.writeText(t).then(() => say('Copied'), () => say('Copy is not allowed here')) } catch { say('Copy is not allowed here') }
    },
    onRegen: (m: AMsg) => ask(m.qtext, { pid: m.pid ?? undefined, regen: m.id, needsCust: !!m.pid }),
    onAsk: (text: string, pid?: string | null) => ask(text, { pid: pid && pid !== 'typed' ? pid : undefined, needsCust: !!pid }),
    // a scenario form was submitted: send its values with the state of the answer that showed it
    onScenario: (m: AMsg, pid: string, values: Record<string, any>, label: string) => {
      const latest = [...(chatRef.current?.messages || [])].reverse().find((x): x is AMsg => x.r === 'a' && !!x.scn)?.scn || {}
      const own = m.scn || {}
      ask(label, { pid, needsCust: true, scenario: { ...own, known: { ...(own.known || {}), ...(latest.known || {}) }, for: pid, values, submitted: true, pending: own.pending ?? null } })
    },
  }

  // ---------- keyboard ----------
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (picker) closePicker()
      else if (drawer) setDrawer(false)
    }
    document.addEventListener('keydown', k)
    return () => document.removeEventListener('keydown', k)
  }, [picker, drawer])
  useEffect(() => {
    const click = (e: MouseEvent) => {
      if (!picker) return
      const t = e.target as HTMLElement
      if (t.closest('#picker') || t.closest('.cchip') || t.closest('.mode') || t.closest('#vin')) return
      closePicker()
    }
    document.addEventListener('click', click)
    return () => document.removeEventListener('click', click)
  }, [picker])

  // Picking a mode also shows that mode's prompt templates in the library, without moving the page
  const chooseMode = (m: string) => {
    setMode(m)
    const sub = MODEDEF[m]?.sub
    if (sub) { setTab(MODEDEF[m].tab || 'Advise'); setSub(sub) }
  }

  // The Select Customer chip opens the customer list with its search box, at the chip
  const pickViaSlash = () => {
    if (picker) { closePicker(); return }
    openPicker(null, false)
  }

  const comp = (compact: boolean) => (
    <Composer compact={compact} cust={cust} draft={draft} setDraft={setDraft} mode={mode} setMode={(m) => { chooseMode(m); closePicker() }}
      onMore={(el) => (picker?.kind === 'more' ? closePicker() : openPicker(el, false, 'more'))}
      onPickChip={pickViaSlash} onClear={() => selectCust(null)} onSend={send} busy={busy} moreOpen={picker?.kind === 'more'} />
  )

  return (
    <>
      <div id="app" className={drawer ? 'side-open' : ''}>
        <header className="top">
          <button className="logo" onClick={newChat} aria-label="Home" title="Home"><img src={'data:image/png;base64,' + LOGO} width={32} height={36} alt="acmefinance" /></button>
          <span className="sp" />
          <button className={'ib' + (drawer ? ' on' : '')} id="hbtn" aria-label="Open sidebar" aria-expanded={drawer} title="Sidebar" onClick={() => setDrawer((d) => !d)}><Icon n="panel" /></button>
        </header>
        <div className="scroll" id="scroll" ref={scrollRef}>
          {hasThread ? (
            <div className="thread">
              {chat!.messages.map((m) => <MsgView key={m.id} m={m} a={actions} />)}
              <div className="spacer" />
            </div>
          ) : (
            <div className="home">
              <h1 className="greet">How can I help you today, Manan?</h1>
              <div className="cwrap">
                {comp(false)}
                <button className="rstrip" onClick={() => setDrawer(true)}><Icon n="history" /> Recent chats <Icon n="arrow" /></button>
              </div>
              <Library lib={lib} tab={tab} setTab={setTab} sub={sub} setSub={setSub} onAsk={askLib} />
            </div>
          )}
        </div>
        {hasThread ? (
          <div className="dock" id="dock">
            <div className="in">
              {comp(true)}
              <div className="fine">Answers can contain mistakes. Review them before you share them.</div>
            </div>
          </div>
        ) : null}
      </div>
      <Drawer open={drawer} chats={chats.filter((c) => c.title)} cur={chat?.id || null} onClose={() => setDrawer(false)} onNew={newChat} onOpen={openChat} />
      <Picker st={picker} customers={customers} q={pq} setQ={setPq} selected={custId} onSelect={selectCust} mode={mode}
        onMode={(m) => { if (MODEDEF[m]) chooseMode(m); closePicker() }} />
      <div id="overlay">{toast ? <div className="toast" role="status">{toast}</div> : null}</div>
    </>
  )
}
