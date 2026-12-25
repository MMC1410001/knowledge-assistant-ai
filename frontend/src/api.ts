import type { Chat, ChatMeta, Cust, LibItem } from './types'

/** Empty in local use (same origin / Vite proxy). On Vercel set VITE_API_BASE to the backend URL. */
const BASE = ((import.meta as any).env?.VITE_API_BASE || '').replace(/\/+$/, '')
/** A backend path such as /api/short-fwp/x as a full URL (for links and frames). */
export const apiUrl = (path: string) => BASE + path

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
  return r.json()
}
export const getCustomers = () => fetch(BASE + '/api/customers').then(j<Cust[]>)
export const getLibrary = (customer: string | null) => fetch(BASE + '/api/library' + (customer ? `?customer=${encodeURIComponent(customer)}` : '')).then(j<LibItem[]>)
export const getHealth = () => fetch(BASE + '/api/health').then(j<{ ok: boolean; claude_key_set: boolean; model: string; effort: string }>)
export const listChats = () => fetch(BASE + '/api/chats').then(j<ChatMeta[]>)
export const getChat = (id: string) => fetch(BASE + '/api/chats/' + id).then(j<Chat>)
export const saveChat = (c: Chat) => fetch(BASE + '/api/chats/' + c.id, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(c) }).then(j<Chat>)

export type ChatReq = { customer_id: string | null; prompt_id?: string | null; text?: string | null; history: any[]; mode?: string; scenario?: any; seen?: { texts: string[]; ids: string[] } }

/** POST /api/chat and call onEvent for every server-sent event as it arrives. */
export async function streamChat(req: ChatReq, onEvent: (e: any) => void, signal?: AbortSignal) {
  const r = await fetch(BASE + '/api/chat', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(req), signal })
  if (!r.ok || !r.body) throw new Error(`${r.status} ${r.statusText}`)
  const reader = r.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let i
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i)
      buf = buf.slice(i + 2)
      const line = chunk.split('\n').find((l) => l.startsWith('data: '))
      if (line) {
        try { onEvent(JSON.parse(line.slice(6))) } catch { /* ignore a bad frame */ }
      }
    }
  }
}
