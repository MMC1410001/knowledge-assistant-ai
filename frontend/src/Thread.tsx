import { useEffect, useMemo, useState } from 'react'
import { Icon } from './Icon'
import { apiUrl } from './api'
import type { AMsg, Block, Msg } from './types'

const AGENT: Record<string, string> = {
  fbs: 'Card explainer', moneysign: 'Card explainer', dataq: 'Data check', sayit: 'Draft writer', brief: 'Meeting prep', top3: 'Meeting prep', changed: 'Meeting prep',
  renewal: 'Meeting prep', emergency: 'Plan explainer', life: 'Plan explainer', health: 'Plan explainer', emfund_plan: 'What-if', life_whatif: 'What-if',
  cashflow: 'Plan explainer', prepay: 'Plan explainer', prepay_whatif: 'What-if', networth: 'Plan explainer', concentration: 'Plan explainer',
  taxregime: 'Plan explainer', deductions: 'Plan explainer', nps_whatif: 'What-if', retire: 'Plan explainer', edu: 'Plan explainer', estate: 'Holistic plan',
  holistic: 'Holistic plan', cview: 'Customer view', toolkit: 'Advisory toolkit', followup: 'Draft writer', calllog: 'Draft writer', actions: 'Action tracker',
  platform: 'Learn', life_policy: 'Plan explainer', commission: 'Plan explainer', mf_check: 'Plan explainer', good_debt: 'Plan explainer', card_fit: 'Plan explainer', yields: 'Yield and earnings', payments: 'Yield and earnings', findclients: 'Client search', learn_holistic: 'Learn', learn_aaa: 'Learn', macro_calendar: 'Macro research', market_pe: 'Macro research',
  whatif_open: 'What-if analyst', fwp_changes: 'Plan review', fwp_dates: 'Plan review',
}
const agentFor = (pid: string) => (pid.startsWith('sc_') ? 'Scenario planner' : AGENT[pid] || 'Assistant')

const IMPACT: Record<string, string> = { High: 'hi', Medium: 'md', Low: 'lo' }
const numLike = (c: string) => /^[₹\d–-]/.test(c) && c.length <= 24

/** ₹1.25 Cr, ₹4.1 L, ₹44,087 */
export function inrShort(v: number) {
  const a = Math.abs(v), s = v < 0 ? '−' : ''
  if (a >= 1e7) return s + '₹' + (a / 1e7).toFixed(a >= 1e9 ? 0 : a >= 1e8 ? 1 : 2).replace(/\.0+$/, '') + ' Cr'
  if (a >= 1e5) return s + '₹' + (a / 1e5).toFixed(1).replace(/\.0$/, '') + ' L'
  return s + '₹' + Math.round(a).toLocaleString('en-IN')
}

type FormField = { key: string; label: string; kind: 'n' | 'inr' | 'sel'; group: 'profile' | 'scenario'; value: any; req?: boolean; ph?: string; hint?: string; options?: { v: string; l: string }[]; loan?: boolean; min?: number; max?: number; step?: number }
const toNum = (s: string) => Number(s.replace(/[,₹\s]/g, ''))

/** A follow-up question as a small form. Suggested values come pre-filled; submitting re-asks the same scenario with the values. */
function FormBlock({ b, onSubmit }: { b: Block; onSubmit?: (pid: string, values: Record<string, any>, label: string) => void }) {
  const fields: FormField[] = b.fields || []
  const [vals, setVals] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.key, f.value === null || f.value === undefined ? '' : String(f.value)])))
  const [err, setErr] = useState('')
  const show = (f: FormField) => !f.loan || vals.funding === 'loan'
  const submit = () => {
    const miss = fields.filter((f) => show(f) && f.req && String(vals[f.key] ?? '').trim() === '')
    if (miss.length) { setErr('Fill in: ' + miss.map((f) => f.label).join(', ')); return }
    const out: Record<string, any> = {}
    for (const f of fields) {
      const v = String(vals[f.key] ?? '').trim()
      if (v === '' || !show(f)) continue
      if (f.kind === 'sel') { out[f.key] = v; continue }
      if (!Number.isFinite(toNum(v))) { setErr(f.label + ' must be a number'); return }
      out[f.key] = toNum(v)
    }
    setErr('')
    const shown = (f: FormField) => (f.kind === 'inr' ? inrShort(out[f.key]) : f.kind === 'sel' ? f.options?.find((o) => o.v === out[f.key])?.l || out[f.key] : out[f.key])
    const label = fields.filter((f) => out[f.key] !== undefined && (f.req || String(out[f.key]) !== String(f.value ?? '')))
      .map((f) => `${f.label.replace(/\s*\(.*\)$/, '').replace(/, today's ₹$/, '')}: ${shown(f)}`).join(' · ')
    onSubmit?.(b.pid, out, label || 'Run with the suggested inputs')
  }
  const groups = ([['About the customer', fields.filter((f) => f.group === 'profile')], ['The scenario', fields.filter((f) => f.group !== 'profile' && show(f))]] as [string, FormField[]][]).filter((g) => g[1].length)
  return (
    <div className="sform">
      <div className="btl">{b.title}</div>
      {groups.map(([h, fs]) => (
        <fieldset key={h}>
          {groups.length > 1 ? <legend>{h}</legend> : null}
          <div className="sgrid">
            {fs.map((f) => {
              const id = 'sf-' + b.pid + '-' + f.key
              const v = vals[f.key] ?? ''
              return (
                <label key={f.key} htmlFor={id} className="sfld">
                  <span>{f.label}{f.req ? <i aria-hidden="true"> *</i> : null}</span>
                  {f.kind === 'sel' ? (
                    <select id={id} value={v} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })}>
                      {(f.options || []).map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
                    </select>
                  ) : f.min != null && f.max != null ? (
                    // scenario numbers: a slider, with the exact value editable beside it
                    <div className="slrow">
                      <input type="range" aria-label={f.label} min={f.min} max={f.max} step={f.step || 1}
                        value={Number.isFinite(toNum(v)) && v !== '' ? Math.min(f.max, Math.max(f.min, toNum(v))) : f.min}
                        onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />
                      <input id={id} inputMode="decimal" value={v} placeholder={f.ph || ''} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })}
                        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submit() } }} />
                    </div>
                  ) : (
                    <input id={id} inputMode="decimal" value={v} placeholder={f.ph || ''} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })}
                      onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submit() } }} />
                  )}
                  <small>{f.kind === 'inr' && v !== '' && Number.isFinite(toNum(v)) ? inrShort(toNum(v)) : f.hint || ''}</small>
                </label>
              )
            })}
          </div>
        </fieldset>
      ))}
      {err ? <div className="errline" role="alert">{err}</div> : null}
      <div className="rowx"><button className="btn ved" onClick={submit} disabled={!onSubmit}>{b.submit || 'Run'}</button>{b.note ? <span className="faint">{b.note}</span> : null}</div>
    </div>
  )
}

/** Median lines with a shaded likely range, in rupees by age. */
function ChartBlock({ b }: { b: Block }) {
  const W = 640, H = 250, L = 58, R = 12, T = 12, B = 30
  const xs: number[] = b.x || []
  const n = xs.length
  const [hover, setHover] = useState<number | null>(null)
  const { ymax, step } = useMemo(() => {
    let m = 0
    for (const s of b.series || []) for (const v of s.values) m = Math.max(m, v)
    if (b.band) for (const v of b.band.hi) m = Math.max(m, v)
    m = Math.max(m * 1.08, 100000)
    const raw = m / 4, e = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / e
    const st = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * e
    return { ymax: Math.ceil(m / st) * st, step: st }
  }, [b])
  if (n < 2) return null
  const x = (i: number) => L + ((W - L - R) * i) / (n - 1)
  const y = (v: number) => T + (H - T - B) * (1 - Math.min(v, ymax) / ymax)
  const path = (vs: number[]) => vs.map((v, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1)).join('')
  const band = b.band ? path(b.band.hi) + [...b.band.lo.keys()].reverse().map((i: number) => 'L' + x(i).toFixed(1) + ' ' + y(b.band.lo[i]).toFixed(1)).join('') + 'Z' : ''
  const ticks: number[] = []
  for (let v = 0; v <= ymax + 1; v += step) ticks.push(v)
  const every = Math.max(1, Math.round(n / 8))
  const tone = (t: string) => (t === 'after' ? 'var(--accent)' : 'var(--mute)')
  const move = (e: React.PointerEvent<SVGRectElement>) => {
    const r = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect()
    const sx = ((e.clientX - r.left) / r.width) * W
    setHover(Math.max(0, Math.min(n - 1, Math.round(((sx - L) / (W - L - R)) * (n - 1)))))
  }
  return (
    <div className="schart">
      {b.title ? <div className="btl">{b.title}</div> : null}
      <div className="sch-wrap">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={b.title || 'Chart'}>
          {ticks.map((v) => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" /><text x={L - 6} y={y(v) + 4} textAnchor="end" fontSize="10.5" fill="var(--faint)">{v === 0 ? '0' : inrShort(v)}</text></g>)}
          {xs.map((a, i) => (i % every === 0 || i === n - 1 ? <text key={a} x={x(i)} y={H - 12} textAnchor="middle" fontSize="10.5" fill="var(--faint)">{a}</text> : null))}
          <text x={(L + W - R) / 2} y={H - 1} textAnchor="middle" fontSize="10.5" fill="var(--faint)">{b.xlabel || ''}</text>
          {band ? <path d={band} fill="var(--accent)" opacity=".13" /> : null}
          {(b.marks || []).map((m: any) => { const i = xs.indexOf(m.x); return i < 0 ? null : <g key={m.label}><line x1={x(i)} x2={x(i)} y1={T} y2={H - B} stroke="var(--faint)" strokeDasharray="3 4" /><text x={x(i) + 4} y={T + 11} fontSize="10.5" fill="var(--mute)">{m.label}</text></g> })}
          {(b.series || []).map((s: any) => <path key={s.name} d={path(s.values)} fill="none" stroke={tone(s.tone)} strokeWidth={s.style === 'dash' ? 2 : 2.6} strokeDasharray={s.style === 'dash' ? '6 5' : undefined} />)}
          {hover !== null ? <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="var(--ink)" opacity=".35" /> : null}
          <rect x={L} y={T} width={W - L - R} height={H - T - B} fill="transparent" onPointerMove={move} onPointerDown={move} onPointerLeave={() => setHover(null)} />
        </svg>
        {hover !== null ? (
          <div className="sch-tip" style={{ left: `${Math.min(62, (x(hover) / W) * 100)}%` }}>
            <b>Age {xs[hover]}</b>
            {(b.series || []).map((s: any) => <div key={s.name}>{s.name}: {inrShort(s.values[hover])}</div>)}
            {b.band ? <div>Likely range: {inrShort(b.band.lo[hover])} to {inrShort(b.band.hi[hover])}</div> : null}
          </div>
        ) : null}
      </div>
      <div className="sch-leg">
        {(b.series || []).map((s: any) => <span key={s.name}><i className={s.style === 'dash' ? 'dash' : ''} style={{ ['--c' as any]: tone(s.tone) }} />{s.name}</span>)}
        {b.band ? <span><i className="band" />{b.band.name}</span> : null}
      </div>
      {b.note ? <div className="faint" style={{ fontSize: 11.5 }}>{b.note}</div> : null}
    </div>
  )
}

/** Figures on two dates, with the change coloured by whether it is good or bad for the customer. */
function DeltaBlock({ b }: { b: Block }) {
  return (
    <div>
      {b.title ? <div className="btl">{b.title}</div> : null}
      <div className="atab">
        <table className="dtab">
          <thead><tr><th>Figure</th><th className="r">{b.before}</th><th aria-hidden="true" /><th className="r">{b.after}</th><th className="r">Change</th></tr></thead>
          <tbody>
            {b.rows.map((r: any, i: number) => (
              <tr key={i}>
                <td>{r.label}</td>
                <td className="r num faint">{r.before}</td>
                <td className="arr" aria-hidden="true">→</td>
                <td className="r num"><b>{r.after}</b></td>
                <td className="r"><span className={'chg ' + r.tone}>{r.change}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
        {b.note ? <div className="cap">{b.note}</div> : null}
      </div>
    </div>
  )
}

/** Each FBS parameter on one common scale (below the ideal range, inside it, above it), with an arrow from the earlier plan to the later one. */
function ParamsBlock({ b }: { b: Block }) {
  const tone = (st?: string) => (st === 'in' ? 'good' : st ? 'bad' : 'neutral')
  const moved = (r: any) => r.status_before && r.status_before !== r.status_after
  const pill = (r: any) => (moved(r) ? (r.status_after === 'in' ? 'Now in range' : 'Now ' + r.status_text.toLowerCase()) : r.status_text)
  return (
    <div className="prm">
      {b.title ? <div className="btl">{b.title}</div> : null}
      {b.summary?.length ? (
        <div className="prm-sum">
          {b.summary.map((x: any) => <div key={x.label} className={'ps ' + x.tone}><b className="num">{x.value}</b><small>{x.label}</small></div>)}
        </div>
      ) : null}
      <div className="prm-leg">
        <span><i className="z below" />Below ideal</span><span><i className="z in" />Ideal range</span><span><i className="z above" />Above ideal</span>
        <span><i className="o" />{b.before}</span><span><i className="f" />{b.after}</span>
      </div>
      {b.groups.map((g: any) => (
        <div className="prm-g" key={g.name}>
          <div className="prm-h">{g.name}</div>
          {g.rows.map((r: any) => {
            const has = typeof r.pos_before === 'number'
            const same = !has || Math.abs(r.pos_after - r.pos_before) < 3
            const lo = has ? Math.min(r.pos_before, r.pos_after) : r.pos_after
            const dim = r.toward === 'same' && !moved(r) && !r.range_moved
            const up = r.toward === 'better', dn = r.toward === 'worse'
            const at = (v: number) => `calc(7px + (100% - 14px) * ${v / 100})`        // markers stay inside the track at 0 and 100
            const changed = r.change && r.change !== '–' && !/^±0/.test(r.change)
            return (
              <div className={'prm-r' + (dim ? ' dim' : '') + (moved(r) ? ' moved' : '')} key={r.label}>
                <div className="prm-l">
                  <span>{r.label}</span>
                  <small>Ideal: {r.range_text}{r.range_moved ? <em>was {r.before_range_text}</em> : null}</small>
                </div>
                <div className="prm-t" role="img" aria-label={`${r.label}: ${r.before_text} to ${r.after_text}; ideal ${r.range_text}; ${r.status_text}`}>
                  <span className="zw">{r.zones.map((z: any) => <i key={z.kind} className={'z ' + z.kind} style={{ left: z.from + '%', width: z.to - z.from + '%' }} />)}</span>
                  {!same ? <i className={'ln ' + (r.toward || 'same') + (r.pos_after < r.pos_before ? ' back' : '')} style={{ left: at(lo), width: `calc((100% - 14px) * ${Math.abs(r.pos_after - r.pos_before) / 100})` }} /> : null}
                  {!same ? <i className={'mk o ' + tone(r.status_before)} style={{ left: at(r.pos_before) }} /> : null}
                  <i className={'mk f ' + tone(r.status_after)} style={{ left: at(r.pos_after) }} />
                </div>
                <div className="prm-v num">
                  <span><span className="faint">{r.before_text}</span> → <b>{r.after_text}</b></span>
                  <small className={up ? 'up' : dn ? 'dn' : ''}>
                    {up || dn ? `${r.change} · ${up ? 'closer to ideal' : 'further from ideal'}` : changed ? `${r.change} · ${r.status_after === 'in' ? 'still in range' : 'no closer to ideal'}` : 'no change'}
                  </small>
                </div>
                <div className="prm-s">
                  <span className={'pill ' + tone(r.status_after) + (moved(r) ? ' strong' : '')}>{pill(r)}</span>
                  {r.fwp_differs ? <small>FWP colour differs</small> : null}
                </div>
              </div>
            )
          })}
        </div>
      ))}
      {b.note ? <div className="cap">{b.note}</div> : null}
    </div>
  )
}

/** A document made on request: preview it in a window, or download the PDF. Without PDF printing on the server, the printable pages open instead. */
function DocBlock({ b }: { b: Block }) {
  const [open, setOpen] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const join = (q: string) => apiUrl(b.url) + (b.url.includes('?') ? '&' : '?') + q
  const view = b.pdf ? apiUrl(b.url) : join('format=html')
  useEffect(() => {
    if (!open) return
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [open])
  const dl = b.pdf
    ? <a className="btn ved" href={join('download=1')} download={b.name}><Icon n="download" />Download PDF</a>
    : <a className="btn" href={view} target="_blank" rel="noreferrer"><Icon n="file" />Open printable version</a>
  return (
    <div className="docb">
      <div className="doc-ic"><Icon n="file" /><span>PDF</span></div>
      <div className="doc-t"><small>{b.title}</small><b>{b.name}</b><span>{b.sub}</span></div>
      <div className="doc-a">
        <button className="btn" onClick={() => { setLoaded(false); setOpen(true) }}><Icon n="eye" />Preview</button>
        {dl}
      </div>
      {open ? (
        <div className="doc-modal" role="dialog" aria-modal="true" aria-label={'Preview: ' + b.name} onClick={() => setOpen(false)}>
          <div className="doc-win" onClick={(e) => e.stopPropagation()}>
            <div className="doc-bar">
              <b>{b.name}</b>
              <div className="doc-a">{dl}<button className="btn icon" aria-label="Close preview" onClick={() => setOpen(false)}><Icon n="close" /></button></div>
            </div>
            <div className="doc-frame">
              {!loaded ? <div className="doc-wait">Preparing the document… the first preview takes a few seconds.</div> : null}
              <iframe title={'Preview: ' + b.name} src={view} onLoad={() => setLoaded(true)} />
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}

/** How to get back on track: the single changes that each bring the plan back to the aim. */
function TrackBlock({ b }: { b: Block }) {
  return (
    <div className="track">
      <div className="track-h"><Icon n="trend" /><b>{b.title}</b></div>
      <p className="track-i">{b.intro}</p>
      {b.items.length ? (
        <ul>
          {b.items.map((it: any, i: number) => (
            <li key={i}>
              <div><b>{it.label}</b><span>{it.detail}</span></div>
              <em className="num" title="Chance of success with this change">{it.chance}</em>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

/** Dated points in order: plans, meetings where actions were agreed, the next meeting. */
function TimelineBlock({ b }: { b: Block }) {
  return (
    <div>
      {b.title ? <div className="btl">{b.title}</div> : null}
      <ol className="tl">
        {b.items.map((it: any, i: number) => (
          <li key={i} className={it.kind + (it.on ? ' on' : '')}>
            <i />
            <b>{it.label}</b>
            <small>{it.sub}</small>
          </li>
        ))}
      </ol>
      {b.note ? <div className="cap">{b.note}</div> : null}
    </div>
  )
}

/** One part of a written answer: "- " lines become bullet points, a line ending in ":" a small heading, other lines plain text. */
function AnswerPart({ text, cls }: { text: string; cls: string }) {
  const out: React.ReactNode[] = []
  let items: string[] = []
  const flush = () => {
    if (items.length) out.push(<ul className="abul" key={'u' + out.length}>{items.map((t, k) => <li key={k}>{t}</li>)}</ul>)
    items = []
  }
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const b = line.match(/^(?:[-•*]|\d+[.)])\s+(.*)$/)
    if (b) { items.push(b[1]); continue }
    flush()
    if (/^[^.!?]{2,60}:$/.test(line)) out.push(<div className="ahd" key={'h' + out.length}>{line.slice(0, -1)}</div>)
    else out.push(<p className={cls} key={'p' + out.length}>{line}</p>)
  }
  flush()
  return <>{out}</>
}

export function BlockView({ b, onForm }: { b: Block; onForm?: (pid: string, values: Record<string, any>, label: string) => void }) {
  if (b.type === 'form') return <FormBlock b={b} onSubmit={onForm} />
  if (b.type === 'chart') return <ChartBlock b={b} />
  if (b.type === 'delta') return <DeltaBlock b={b} />
  if (b.type === 'params') return <ParamsBlock b={b} />
  if (b.type === 'timeline') return <TimelineBlock b={b} />
  if (b.type === 'doc') return <DocBlock b={b} />
  if (b.type === 'track') return <TrackBlock b={b} />
  if (b.type === 'kpis')
    return (
      <div className="kp">
        {b.items.map((k: any, i: number) => (
          <div className="kc" key={i}>
            <small>{k.label}</small>
            <b className="num" style={k.value.length > 14 ? { fontSize: 16, lineHeight: 1.35, overflowWrap: 'anywhere' } : { overflowWrap: 'anywhere' }}>{k.value}</b>
            {k.sub ? <i>{k.sub}</i> : null}
          </div>
        ))}
      </div>
    )
  if (b.type === 'table') {
    const right = b.cols.map((_: any, ci: number) => ci > 0 && b.rows.length > 0 && b.rows.every((r: string[]) => numLike(r[ci] ?? '')))
    return (
      <div>
        {b.title ? <div className="btl">{b.title}</div> : null}
        <div className="atab">
          <table>
            <thead><tr>{b.cols.map((h: string, i: number) => <th key={i} className={right[i] ? 'r' : ''}>{h}</th>)}</tr></thead>
            <tbody>{b.rows.map((r: string[], ri: number) => <tr key={ri}>{r.map((c, i) => <td key={i} className={right[i] ? 'r num' : ''}>{b.cols[i] === 'Impact' && IMPACT[c] ? <span className={'imp ' + IMPACT[c]}>{c}</span> : c}</td>)}</tr>)}</tbody>
          </table>
          {b.note ? <div className="cap">{b.note}</div> : null}
        </div>
      </div>
    )
  }
  if (b.type === 'bars')
    return (
      <div>
        {b.title ? <div className="btl">{b.title}</div> : null}
        {b.items.map((r: any, i: number) => (
          <div className="bar-r" key={i}>
            <div className="lb">{r.label}</div>
            <div className="tr"><i className={r.tone === 'neutral' ? '' : r.tone} style={{ width: Math.max(2, Math.min(100, (r.value / (r.max || 1)) * 100)).toFixed(1) + '%' }} /></div>
            <div className="num">{r.text}</div>
          </div>
        ))}
        {b.note ? <div className="faint" style={{ fontSize: 11.5 }}>{b.note}</div> : null}
      </div>
    )
  if (b.type === 'list') {
    if (b.kind === 'flag')
      return (
        <div className="sumbox warn">
          <Icon n="alert" />
          <div><b>{b.title}</b><ul>{b.items.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></div>
        </div>
      )
    return (
      <div className="listb">
        <b>{b.title}</b>
        <ul>{b.items.length ? b.items.map((x: string, i: number) => <li key={i}><i />{x}</li>) : <li className="faint">None</li>}</ul>
        {b.note ? <div className="cap">{b.note}</div> : null}
      </div>
    )
  }
  if (b.type === 'recs')
    return (
      <div className="recs">
        <b className="btl">{b.title}</b>
        {b.items.length ? (
          <ol>
            {b.items.map((r: any, i: number) => (
              <li key={i} className={r.best ? 'best' : ''}>
                <div className="rl">{r.label}{r.best ? <span className="rbadge"><Icon n="spark" />Best fit for {b.sign}</span> : null}</div>
                {r.detail ? <div className="rd">{r.detail}</div> : null}
              </li>
            ))}
          </ol>
        ) : <div className="faint">{b.empty}</div>}
        {b.why ? <div className="rwhy"><b>Money Sign: {b.sign}.</b> {b.why}</div> : null}
      </div>
    )
  if (b.type === 'note') {
    if (b.kind === 'calc') return <div className="ass"><b>{b.title}.</b> {b.text}</div>
    const warn = b.kind === 'gap' || b.kind === 'flag'
    return (
      <div className={'sumbox ' + (warn ? 'warn' : 'ved')}>
        <Icon n={warn ? 'alert' : 'spark'} />
        <div><b>{b.title}</b>{b.text}</div>
      </div>
    )
  }
  return null
}

function tagFor(m: AMsg): string | null {
  if (m.status === 'blocked' || m.status === 'na') return 'NOT AVAILABLE ON CURRENT DATA'
  if (m.status === 'partial') return 'PARTIAL · FROM STORED DATA'
  return null
}

function fmtMs(ms?: number) {
  if (ms == null) return ''
  return ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(1) + ' s'
}

type Actions = {
  onThink: (id: string) => void
  onFb: (id: string, v: 'up' | 'down') => void
  onCopy: (m: AMsg) => void
  onRegen: (m: AMsg) => void
  onAsk: (text: string, pid?: string | null) => void
  onScenario: (m: AMsg, pid: string, values: Record<string, any>, label: string) => void
}

export function MsgView({ m, a }: { m: Msg; a: Actions }) {
  if (m.r === 'u') return <div className="msg-u" id={'m-' + m.id}><div>{m.text}</div></div>
  const agent = m.pid ? agentFor(m.pid) : m.pid === null ? 'Live answer' : 'Assistant'
  const think = m.phase === 'think'
  const tag = tagFor(m)
  const paras = (m.text || '').split(/\n\s*\n/).filter((x) => x.trim())
  const draft = m.mode === 'draft' && m.status !== 'blocked' && m.status !== 'na'
  const waiting = think && !m.text
  return (
    <div className="amsg" id={'m-' + m.id}>
      <div className="ahead"><span className="vlogo"><Icon n="spark" /></span><b>Assistant</b><span className="agent">{agent}</span></div>
      <button className={'think' + (m.open ? ' open' : '') + (think ? ' live' : '')} onClick={() => a.onThink(m.id)} aria-expanded={m.open}>
        <span className="tic"><Icon n="spark" /></span>
        <span className="tl">{think ? 'Thinking…' : 'Done thinking'}</span>
        <Icon n="chev" c="chev" />
      </button>
      {m.open ? (
        <div className="steps">
          {m.steps.map((s, i) => {
            // the model's reasoning, and the steps the system took, read as one list of sentences
            const live = think && (s.status === 'running' || (s.kind === 'thought' && i === m.steps.length - 1))
            const text = s.kind === 'thought' ? s.detail.trim() : s.label.replace(/[.:]$/, '') + (s.detail ? ': ' + s.detail.replace(/\.$/, '') : '') + '.'
            return (
              <div className={'thought' + (s.kind === 'thought' ? ' model' : ' sys') + (s.status === 'warn' ? ' warn' : '')} key={s.id}>
                <span className={'mk' + (live ? ' live' : '')} aria-hidden="true">{live ? '' : s.status === 'warn' ? '!' : '✓'}</span>
                <p>{text}</p>
              </div>
            )
          })}
          {think && !m.steps.length ? <div className="faint">Starting…</div> : null}
          {!think && m.steps.length ? <div className="smeta">{m.steps.filter((s) => !s.kind).length} steps · {fmtMs(m.ms)}{m.cached ? ' · cached' : ''}</div> : null}
        </div>
      ) : null}
      {m.error ? <div className="errline blk st">{m.error}</div> : null}
      {!m.error && (m.text || m.blocks.length || waiting) ? (
        <>
          <div className="blk st">
            <div className="ans-lead">
              {tag && !waiting ? <span className="reviewtag">{tag}</span> : null}
              {waiting ? <><div className="skel" /><div className="skel" style={{ maxWidth: 340 }} /></> : null}
              {!draft && paras.map((p, i) => <AnswerPart key={i} text={p} cls={m.kind === 'gap' ? 'gap' : i > 0 ? 'so' : ''} />)}
              {draft && m.text ? <div className="draft">{m.text}</div> : null}
              {draft && m.text && !think ? <div className="rowx" style={{ marginTop: 6 }}><button className="btn" onClick={() => a.onCopy(m)}><Icon n="copy" /> Copy draft</button></div> : null}
            </div>
          </div>
          {m.blocks.map((b, i) => <div className="blk" key={i}><BlockView b={b} onForm={think ? undefined : (pid, v, label) => a.onScenario(m, pid, v, label)} /></div>)}
        </>
      ) : null}
      {!think ? (
        <>
          <div className="qa">
            <button className={'ib' + (m.fb === 'up' ? ' on' : '')} onClick={() => a.onFb(m.id, 'up')} aria-label="Good answer" aria-pressed={m.fb === 'up'}><Icon n="thumbup" /></button>
            <button className={'ib' + (m.fb === 'down' ? ' on' : '')} onClick={() => a.onFb(m.id, 'down')} aria-label="Bad answer" aria-pressed={m.fb === 'down'}><Icon n="thumbdn" /></button>
            <button className="ib" onClick={() => a.onCopy(m)} aria-label="Copy answer" title="Copy"><Icon n="copy" /></button>
            <button className="ib" onClick={() => a.onRegen(m)} aria-label="Regenerate answer" title="Regenerate"><Icon n="refresh" /></button>
            <span className="rev">Answers can contain mistakes. Review them.</span>
          </div>
          {m.follow.length ? (
            <div className="fus">
              <div className="lab">{m.followLabel === 'Try instead' ? 'Try instead' : 'Ask next'}</div>
              {m.follow.map((f) => <button className="fu" key={f.id} onClick={() => a.onAsk(f.q, f.id)}><Icon n="chev" /> {f.q}</button>)}
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  )
}
