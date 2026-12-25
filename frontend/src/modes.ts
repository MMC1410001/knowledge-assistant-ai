import type { Cust } from './types'

export type ModeDef = { ph: string; icon: string; sub?: string; tab?: string }
export const MODES: Record<string, ModeDef> = {
  Ask: { ph: 'Ask anything ...', icon: 'spark' },
  'Tax Planning': { ph: 'Should {first} stay in the old tax regime or switch?', icon: 'percent', sub: 'Tax planning' },
  'Retirement Planning': { ph: 'Is {first} on track to retire at 60?', icon: 'trend', sub: 'Retirement and goals' },
  'Insurance Planning': { ph: "Is {first}'s life cover enough?", icon: 'shield', sub: 'Emergency Planning' },
  'Estate Planning': { ph: 'What do we need for will and estate planning?', icon: 'home', sub: 'Will and estate' },
}
export const MORE: Record<string, ModeDef> = {
  'Emergency Planning': { ph: 'How long could {first} last in an emergency?', icon: 'shield', sub: 'Emergency Planning' },
  'Expense and Liability': { ph: 'Should {first} prepay the home loan?', icon: 'percent', sub: 'Expense and Liability' },
  'Asset Allocation': { ph: "Is {first}'s portfolio concentrated anywhere?", icon: 'grid', sub: 'Asset Allocation' },
  'Holistic Plan': { ph: 'Give me the holistic plan order for {name}', icon: 'grid', sub: 'Holistic' },
  'Macro Research': { ph: 'What is on the India macro calendar this month?', icon: 'trend', sub: 'Macro research' },
  'Scenario Planning': { ph: 'What if {first} buys a ₹15 L car on a loan?', icon: 'trend', sub: 'Lifestyle', tab: 'What-If' },
}
export const MODEDEF: Record<string, ModeDef> = { ...MODES, ...MORE }
export const ASUBS: [string, string][] = [
  ['Emergency Planning', 'Emergency Planning'], ['Expense and Liability', 'Expense & Liability'], ['Asset Allocation', 'Asset Allocation'],
  ['Tax planning', 'Tax Planning'], ['Retirement and goals', 'Retirement'], ['Will and estate', 'Estate Planning'], ['Holistic', 'Holistic & Toolkits'], ['Macro research', 'Macro Research'],
]
export const WSUBS: [string, string][] = [
  ['Lifestyle', 'Lifestyle'], ['Family', 'Family'], ['Career', 'Career'], ['Investing', 'Investing'], ['Travel', 'Travel'], ['Debt & property', 'Debt & Property'],
  ['Health & safety', 'Health & Safety'], ['Market forces', 'Market Forces'], ['Uncontrolled events', 'Uncontrolled Events'],
]
export const SUBS: Record<string, [string, string][]> = { Advise: ASUBS, 'What-If': WSUBS }
export const TABICON: Record<string, string> = { Assess: 'search', Advise: 'spark', Act: 'check', 'What-If': 'flask', Learn: 'file' }
export const TABS = ['Assess', 'Advise', 'Act', 'What-If', 'Learn']

export const phText = (mode: string, c: Cust | null) =>
  MODEDEF[mode].ph.replace(/\{first\}/g, c ? c.first : 'the customer').replace(/\{name\}/g, c ? c.name : 'the customer')
export const initials = (n: string) => n.split(' ').map((x) => x[0]).slice(0, 2).join('')
