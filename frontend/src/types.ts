export type Cust = { id: string; name: string; first: string; money_sign: string; tags: string[]; fbs: number; band: string; net_worth: number; updated: string; snapshot: string }
export type LibItem = { id: string; tab: string; tag: string; art: string; sub: string; title: string; desc: string; q: string; cust: boolean; status: 'ready' | 'partial' | 'blocked' | 'na' | 'pick'; note: string }
export type Step = { id: string; label: string; detail: string; status: 'running' | 'done' | 'warn'; ms: number; kind?: 'thought' }
export type Block = any
export type Follow = { id: string; title: string; q: string }
export type UMsg = { id: string; r: 'u'; text: string }
export type AMsg = {
  id: string; r: 'a'; qtext: string; pid?: string | null; title?: string; status?: string; mode?: 'answer' | 'draft'
  steps: Step[]; blocks: Block[]; text: string; kind?: string; follow: Follow[]; followLabel?: string
  phase: 'think' | 'done'; ms?: number; cached?: boolean; model?: string | null; error?: string
  open: boolean; fb?: 'up' | 'down' | null; customerName?: string | null; snapshot?: string | null; file?: string | null
  scn?: any // scenario planning: inputs given in this chat, and the form still waiting for an answer
}
export type Msg = UMsg | AMsg
export type Chat = { id: string; title: string; customer_id: string | null; customer_name: string; updated: number; messages: Msg[] }
export type ChatMeta = { id: string; title: string; customer_id: string | null; customer_name: string; updated: number }
