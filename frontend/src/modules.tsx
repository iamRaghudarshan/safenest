// Central registry of the ten feature modules: label, accent, icon, dashboard
// metric, and the copy shown when a module has nothing in it yet.
import type { ModuleKey } from './types'
import { money } from './format'
import {
  IcLoans, IcCards, IcShield, IcTrend, IcWallet, IcBell, IcCheck, IcHabits, IcImage, IcLock, IcDoc, IcNote, IcSheet, IcWrite,
} from './icons'

interface ModuleDef {
  label: string
  color: string
  Icon: (p: { className?: string }) => React.ReactElement
  metric?: (n: number) => string
  /** Noun for the primary action, e.g. "Add expense". */
  addLabel: string
  /** One line explaining what this module is for — shown on the empty state.
   *  A blank screen that only says "nothing here" tells a new user nothing. */
  blurb: string
}

export const MODULES: Record<ModuleKey, ModuleDef> = {
  loans: {
    label: 'Loans', color: 'var(--c-loans)', Icon: IcLoans,
    metric: (n) => `${n} active`, addLabel: 'Add loan',
    blurb: 'Track EMIs, interest and outstanding balances, and tick each month off as you pay.',
  },
  cards: {
    label: 'Credit Cards', color: 'var(--c-cards)', Icon: IcCards,
    metric: (n) => `${n} cards`, addLabel: 'Add card',
    blurb: 'Keep every billing date in one place so a statement never slips past its due date.',
  },
  insurance: {
    label: 'Insurance', color: 'var(--c-insurance)', Icon: IcShield,
    metric: (n) => `${n} policies`, addLabel: 'Add policy',
    blurb: 'Store policy numbers, premiums and renewal dates, and get warned before they lapse.',
  },
  investments: {
    label: 'Investments', color: 'var(--c-investments)', Icon: IcTrend,
    metric: (n) => `${n} holdings`, addLabel: 'Add investment',
    blurb: 'Follow what you put in against what it is worth today, across every broker.',
  },
  expenses: {
    label: 'Expenses', color: 'var(--c-expenses)', Icon: IcWallet,
    metric: (n) => `${money(n, true)} this month`, addLabel: 'Add transaction',
    blurb: 'Log what you spend and earn — this is what drives your daily safe-to-spend figure.',
  },
  reminders: {
    label: 'Reminders', color: 'var(--c-reminders)', Icon: IcBell,
    metric: (n) => `${n} pending`, addLabel: 'Add reminder',
    blurb: 'Anything with a date — renewals, payments, follow-ups — surfaced before it is due.',
  },
  todo: {
    label: 'To-Do', color: 'var(--c-todo)', Icon: IcCheck,
    metric: (n) => `${n} pending`, addLabel: 'Add task',
    blurb: 'Simple tasks with priorities and due dates, alongside everything else you track.',
  },
  habits: {
    label: 'Habits', color: 'var(--c-habits)', Icon: IcHabits,
    metric: (n) => `${n} today`, addLabel: 'Add habit',
    blurb: 'Build a routine and keep the streak going — tick each day and watch the run grow.',
  },
  gallery: {
    label: 'Media', color: 'var(--c-gallery)', Icon: IcImage,
    metric: (n) => `${n} items`, addLabel: 'Upload media',
    blurb: 'Your private photo library, with people grouped automatically and duplicates found for you.',
  },
  vault: {
    label: 'Vault', color: 'var(--c-vault)', Icon: IcLock,
    metric: (n) => `${n} items`, addLabel: 'Add item',
    blurb: 'Passwords and logins, encrypted with AES-256 and revealed only when you ask.',
  },
  documents: {
    label: 'Files', color: 'var(--c-documents)', Icon: IcDoc,
    metric: (n) => `${n} files`, addLabel: 'Add document',
    blurb: 'ID cards, policies and certificates — scanned, searchable and kept off the public web.',
  },
  notes: {
    label: 'Notes', color: '#f5c518', Icon: IcNote,
    metric: (n) => `${n} notes`, addLabel: 'Add note',
    blurb: 'Quick notes and checklists — colour them, pin the ones that matter, and find them by a word inside.',
  },
}

/** Tools: screens that sit beside the modules but are NOT modules.
 *
 *  A tool has no permission row of its own — `gate` names the module whose
 *  permission it borrows — so it is not in MODULES, which Admin iterates to draw
 *  the permission matrix (a Sheets row there would be a switch that did
 *  nothing). It still gets a tile in Modules and a line in the sidebar, which
 *  is what "one more option" means to the person using it. */
export interface ToolDef {
  label: string
  color: string
  Icon: (p: { className?: string }) => React.ReactElement
  gate: ModuleKey
  metric?: (n: number) => string
  blurb: string
}

export const TOOLS: Record<string, ToolDef> = {
  sheets: {
    label: 'Sheets', color: 'var(--c-sheets)', Icon: IcSheet, gate: 'documents',
    metric: (n) => `${n} spreadsheets`,
    blurb: 'Open any Excel file from Documents and edit it here — formulas, formatting and all — with every change saved as you type.',
  },
  docs: {
    label: 'Docs', color: 'var(--c-docs)', Icon: IcWrite, gate: 'documents',
    metric: (n) => `${n} documents`,
    blurb: 'Write and edit Word documents here — styles, lists, tables, pictures and comments — saved as you type, still opening in Word.',
  },
}
