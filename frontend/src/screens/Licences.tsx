// Licences issued to other people, and the app builds that carry them.
//
// The whole flow lives on one screen because it is one decision: who gets a copy,
// for how long, and is it still theirs. Splitting "issue" from "build" across two
// places is how a customer ends up with a licence and no app, or an app whose
// licence was never signed.
import { useCallback, useEffect, useRef, useState } from 'react'
import { fmtDateTime } from '../format'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { useNav } from '../nav'
import { Sheet, Field } from '../ui'
import { ADM, AdmIc } from '../adminKit'
import { SettingsGroup, SettingsRow } from '../settings'
import type { BroadcastItem, Licence, LicenceList, LicenceState } from '../types'
import { appName } from '../branding'

const LOOK: Record<LicenceState, { label: string; tint: string; icon: string }> = {
  ok: { label: 'Active', tint: 'var(--ok)', icon: '🟢' },
  expiring: { label: 'Expiring', tint: 'var(--warn)', icon: '🟡' },
  grace: { label: 'Grace', tint: 'var(--warn)', icon: '🟠' },
  expired: { label: 'Expired', tint: 'var(--danger)', icon: '🔴' },
  revoked: { label: 'Withdrawn', tint: 'var(--danger)', icon: '⛔' },
  invalid: { label: 'Invalid', tint: 'var(--danger)', icon: '⚠️' },
  missing: { label: 'No licence', tint: 'var(--ink-faint)', icon: '—' },
  suspended: { label: 'Suspended', tint: 'var(--warn)', icon: '⏸️' },
  offline: { label: 'Not checked in', tint: 'var(--warn)', icon: '📡' },
}

const KIND_ICON: Record<string, string> = { update: '⬆️', news: '📣', urgent: '⚠️' }

/** Up to two letters for an avatar tile. Falls back to the key id's own letters
 *  rather than rendering an empty circle if a name is ever blank. */
function initials(name: string) {
  const parts = (name || '').trim().split(/\s+/).filter(Boolean)
  if (!parts.length) return '?'
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase()
}

const PRESETS = [7, 30, 90, 365]
// Matches licence_poll_minutes on the backend — how long an instruction takes to
// reach a running copy.
const POLL_MINUTES = 15

interface LicenceRequestRow {
  id: number; name: string; email: string; message: string | null
  platform: string | null; status: string; key_id: string | null
  reject_reason: string | null; created_at: string | null; handled_at: string | null
  /** The live licence this email already holds; approving would be refused. */
  existing?: { id: number; key_id: string; name: string } | null
  /** "No waiting" (Growth): `sent` = asked to confirm their email and has not
   *  yet; `done` = confirmed, and held for the owner all the same. */
  confirm?: 'sent' | 'done' | ''
}

/** What a pending request is waiting for, in the list: the words after the
 *  date, and a small label under them when "No waiting" asked the person to
 *  confirm their email. The label is its own line because the cell cuts a long
 *  first line short, and these are the words that must not be cut. */
const pendingNote = (r: LicenceRequestRow): { rest: string; note?: string; noteTone?: 'on' | 'off' } =>
  r.confirm === 'sent' ? { rest: '', note: 'Email not confirmed yet', noteTone: 'off' }
    : r.confirm === 'done' ? { rest: ' · waiting for you', note: 'Email confirmed', noteTone: 'on' }
      : { rest: ' · waiting for you' }

/** What the last approval chose, so the next one starts from it. */
interface ApproveDefaults { perpetual: boolean; days: number; seats: number }
const FIRST_DEFAULTS: ApproveDefaults = { perpetual: false, days: 365, seats: 1 }

export default function Licences() {
  const toast = useToast()
  const [data, setData] = useState<LicenceList | null>(null)
  const [requests, setRequests] = useState<LicenceRequestRow[]>([])
  const [approving, setApproving] = useState<LicenceRequestRow | null>(null)
  const [newOpen, setNewOpen] = useState(false)
  const [chosen, setChosen] = useState<Licence | null>(null)
  const [issued, setIssued] = useState<Licence | null>(null)
  const [approved, setApproved] = useState<Licence | null>(null)
  const [news, setNews] = useState(false)
  const [rel, setRel] = useState(false)
  const [tab, setTab] = useState<Track>('all')
  const [defaults, setDefaults] = useState<ApproveDefaults>(FIRST_DEFAULTS)
  const [loaded, setLoaded] = useState(false)
  const { route } = useNav()

  const load = useCallback(async () => {
    try {
      const [lic, req] = await Promise.all([
        api<LicenceList>('/api/licences'),
        api<{ requests: LicenceRequestRow[]; defaults?: ApproveDefaults }>('/api/licence-requests')
          .catch(() => ({ requests: [], defaults: undefined })),
      ])
      setData(lic); setRequests(req.requests)
      if (req.defaults) setDefaults(req.defaults)
      setLoaded(true)
    } catch (e) { toast(errorMessage(e, 'Could not load licences')) }
  }, [toast])

  useEffect(() => { load() }, [load])

  // Opened from the "new licence request" email: `licences:req-12` goes straight
  // to that request's approve sheet, `licences:pending` to the waiting list.
  // Handled once per link, so closing the sheet does not reopen it.
  const handled = useRef('')
  useEffect(() => {
    const arg = route.startsWith('licences:') ? route.slice('licences:'.length) : ''
    if (!arg || !loaded || handled.current === arg) return
    handled.current = arg
    if (arg === 'pending') { setTab('pending'); return }
    const id = /^req-(\d+)$/.exec(arg)?.[1]
    if (!id) return
    const req = requests.find((r) => r.id === Number(id))
    if (!req) { toast('That request is no longer here'); setTab('pending'); return }
    if (req.status === 'pending') { setTab('pending'); setApproving(req); return }
    toast(`${req.name}'s request is already ${req.status}`)
    setTab(req.status === 'rejected' ? 'rejected' : 'all')
  }, [route, loaded, requests, toast])

  const pending = requests.filter((r) => r.status === 'pending')
  const dueSoon = (data?.licences ?? []).filter((l) => l.state !== 'revoked'
    && (l.state === 'expired' || (l.days_left != null && l.days_left <= 30)))
  const notSetUp = (data?.licences ?? []).filter(needsSetup).length

  return (
    <div className="screen adm" style={{ ['--ac' as string]: ADM.licences }}>
      <section className="lp-hero">
        <span className="lp-hero-ic" aria-hidden>{AdmIc.licences}</span>
        <div className="lp-hero-t">
          <h1>Licences</h1>
          <span>{data ? <>{data.licences.length} issued
            {pending.length > 0 && <> · <b>{pending.length} request{pending.length === 1 ? '' : 's'} waiting</b></>}
            {dueSoon.length > 0 && <> · {dueSoon.length} due for renewal</>}
            {notSetUp > 0 && <> · {notSetUp} not set up yet</>}</> : 'Loading…'}</span>
        </div>
        <button className="lp-hbtn solid" onClick={() => setNewOpen(true)}>+ Issue a licence</button>
        <button className="lp-hbtn" onClick={() => setNews(true)}>Broadcast</button>
        <button className="lp-hbtn" onClick={() => setRel(true)}>Release</button>
      </section>

      {data && <LicStats licences={data.licences} pending={pending.length} tab={tab} onPick={setTab} />}

      {data && (
        <LicenceTracker licences={data.licences} requests={requests} tab={tab} onTab={setTab}
          onApprove={setApproving} onOpen={setChosen} onChanged={load}
          onIssue={() => setNewOpen(true)} />
      )}

      <p className="lic-foot muted">
        Each copy carries a signed licence and stops working when it expires. The
        person you send it to gets a single user account — never an administrator.
      </p>

      {newOpen && (
        <IssueLicence hosting={data?.hosting ?? { available: false, domain: '' }}
          onClose={() => setNewOpen(false)}
          onDone={(l) => { setNewOpen(false); setIssued(l); load() }}
          onRenew={(l) => { setNewOpen(false); setChosen(l) }} />
      )}
      {chosen && (
        <LicenceDetail licence={chosen} onClose={() => setChosen(null)}
          onChanged={() => { setChosen(null); load() }} />
      )}
      {issued && <TokenSheet licence={issued} onClose={() => setIssued(null)} />}
      {approving && (
        <ApproveSheet req={approving} defaults={defaults} onClose={() => setApproving(null)}
          onDone={(l) => { setApproving(null); setApproved(l); load() }}
          onOpenExisting={(id) => {
            const l = data?.licences.find((x) => x.id === id)
            setApproving(null)
            if (l) setChosen(l)
          }} />
      )}
      {approved && (
        <ApprovedSheet licence={approved} onClose={() => setApproved(null)}
          onShowKey={() => { setIssued(approved); setApproved(null) }} />
      )}
      {news && <Broadcast onClose={() => setNews(false)} />}
      {rel && <Releases onClose={() => setRel(false)} />}
    </div>
  )
}

/** Licensing dashboard tiles — a glance at the whole customer base: how many
 *  copies are out there, how many are healthy, expiring, blocked, and how many
 *  requests are waiting to be approved. */
function LicStats({ licences, pending, tab, onPick }: {
  licences: Licence[]; pending: number; tab: Track; onPick: (t: Track) => void
}) {
  const rows = licences.map(licenceTrack)
  const tiles: { n: number; l: string; c: string; g: string; tab: Track; sel: boolean }[] = [
    { n: licences.length, l: 'Total issued', c: '#4F46E5', g: '#4F46E5,#818CF8', tab: 'all', sel: tab === 'all' },
    { n: rows.filter((r) => r === 'active').length, l: 'Active', c: '#059669', g: '#059669,#4ADE80', tab: 'active', sel: tab === 'active' },
    { n: rows.filter((r) => r === 'expiring').length, l: 'Expiring ≤30d', c: '#D97706', g: '#D97706,#FBBF24', tab: 'expiring', sel: tab === 'expiring' },
    { n: rows.filter((r) => r === 'ended').length, l: 'Expired / withdrawn', c: '#DC2626', g: '#DC2626,#FB7185', tab: 'ended', sel: tab === 'ended' },
    { n: pending, l: 'Requests waiting', c: '#C026D3', g: '#C026D3,#F472B6', tab: 'pending', sel: tab === 'pending' },
    { n: licences.filter((l) => l.checkins > 0).length, l: 'Copies opened', c: '#0284C7', g: '#0284C7,#22D3EE', tab: 'all', sel: false },
  ]
  return (
    <div className="lp-kpis">
      {tiles.map((t) => (
        <button type="button" className={`lp-kpi${t.sel ? ' on' : ''}`} key={t.l} onClick={() => onPick(t.tab)}
          style={{ background: `linear-gradient(140deg,${t.g})`, ['--kc' as string]: t.c }}
          title={`Show ${t.l.toLowerCase()} in the table`} aria-pressed={t.sel}>
          <span className="lp-kpi-l">{t.l}</span>
          <b className="lp-kpi-n">{t.n}</b>
        </button>
      ))}
    </div>
  )
}

// ------------------------------------------------------------ the tracker
//
// ONE TABLE for the whole life of a licence — asked for, approved, running,
// running out, ended, or turned down — instead of request cards in one place
// and licence cards in another. A request that was approved IS its licence, so
// it appears once, as the licence, with "From a request" as its source.

type Track = 'all' | 'pending' | 'setup' | 'active' | 'expiring' | 'ended' | 'rejected'
/** What a row IS. 'setup' is not one of these: it is a view across live licences. */
type RowTrack = Exclude<Track, 'all' | 'setup'>

const TRACK_TABS: { id: Track; label: string; color: string }[] = [
  { id: 'all', label: 'All', color: '#2549E0' },
  { id: 'pending', label: 'Pending', color: '#C026D3' },
  { id: 'setup', label: 'Not set up', color: '#B45309' },
  { id: 'active', label: 'Active', color: '#16A34A' },
  { id: 'expiring', label: 'Expiring', color: '#D97706' },
  { id: 'ended', label: 'Expired', color: '#DC2626' },
  { id: 'rejected', label: 'Rejected', color: '#64748B' },
]

/** Row colours per status: avatar gradient, pill background and text. */
const TONE: Record<RowTrack, { g: string; bg: string; fg: string }> = {
  pending: { g: '#C026D3,#F472B6', bg: '#FAE8FF', fg: '#A21CAF' },
  active: { g: '#059669,#34D399', bg: '#DCFCE7', fg: '#15803D' },
  expiring: { g: '#D97706,#FBBF24', bg: '#FEF3C7', fg: '#B45309' },
  ended: { g: '#DC2626,#FB7185', bg: '#FEE2E2', fg: '#B91C1C' },
  rejected: { g: '#64748B,#94A3B8', bg: '#F1F5F9', fg: '#475569' },
}

/** Which tab an issued licence belongs on. Active with 30 days or fewer left
 *  counts as expiring — that is when a renewal conversation should start. */
function licenceTrack(l: Licence): Exclude<RowTrack, 'pending' | 'rejected'> {
  if (l.state === 'expired' || l.state === 'revoked' || l.state === 'invalid'
    || l.state === 'missing' || l.state === 'suspended') return 'ended'
  if (l.state === 'expiring' || l.state === 'grace') return 'expiring'
  if (!l.perpetual && l.days_left != null && l.days_left <= 30) return 'expiring'
  return 'active'
}

/** A live licence whose copy has never been opened: approved, maybe downloaded,
 *  not running. These are the customers to nudge. */
function needsSetup(l: Licence): boolean {
  const t = licenceTrack(l)
  return (t === 'active' || t === 'expiring') && !!l.getting_started && l.getting_started.step < 4
}

const ago = (days: number | null | undefined) =>
  days == null ? '' : days <= 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`
const PLATFORM: Record<string, string> = { windows: 'Windows', mac: 'Mac' }

/** The Getting started cell: how many of the four steps are done, the step
 *  they are on in one bold word, and what is still missing. */
function licenceProgress(l: Licence): { step: number; word: string; rest: string } {
  const g = l.getting_started
  if (!g || g.step >= 4) {
    const bits = [PLATFORM[l.last_platform || ''] || '', l.last_version || ''].filter(Boolean)
    return { step: 4, word: 'Running', rest: [g?.opened_at ? `since ${g.opened_at}` : '', ...bits].filter(Boolean).join(' · ') }
  }
  if (g.step === 3) {
    const plat = PLATFORM[g.download_platform || '']
    return { step: 3, word: 'Downloaded', rest: `${ago(g.downloaded_days)}${plat ? ` (${plat})` : ''} · not opened yet` }
  }
  return { step: 2, word: 'Approved', rest: `${ago(g.approved_days)} · has not downloaded` }
}

interface TrackRow {
  key: string
  track: RowTrack
  name: string
  email: string
  label: string
  tint: string
  /** Steps done out of four (Asked, Approved, Downloaded, Opened); 0 hides the bar. */
  step: number
  word: string
  rest: string
  /** A small label under the words (a pending request and its email). */
  note?: string
  noteTone?: 'on' | 'off'
  setup: boolean
  expires: string
  daysLeft: number | null
  seen: string
  req?: LicenceRequestRow
  lic?: Licence
}

const ORDER: Record<RowTrack, number> = { pending: 0, expiring: 1, active: 2, ended: 3, rejected: 4 }

function trackRows(licences: Licence[], requests: LicenceRequestRow[]): TrackRow[] {
  const byKey = new Map(licences.map((l) => [l.key_id, l]))
  const rows: TrackRow[] = []
  for (const r of requests) {
    if (r.status === 'approved' && r.key_id && byKey.has(r.key_id)) continue // shown as its licence
    const track = r.status === 'pending' ? 'pending' : r.status === 'rejected' ? 'rejected' : 'active'
    const waits = r.status === 'pending' ? pendingNote(r) : { rest: '' }
    rows.push({
      key: `r${r.id}`, track, name: r.name, email: r.email,
      label: r.status === 'pending' ? 'Pending' : r.status === 'rejected' ? 'Rejected' : 'Approved',
      tint: r.status === 'pending' ? 'var(--c-reminders)' : r.status === 'rejected' ? 'var(--ink-faint)' : 'var(--ok)',
      // created_at arrives already written out for people ("23-12-2026, 10:41 AM").
      step: r.status === 'pending' ? 1 : 0,
      word: r.status === 'pending' ? 'Asked' : r.status === 'rejected' ? 'Rejected' : 'Approved',
      rest: `${r.created_at || ''}${waits.rest}`,
      note: waits.note, noteTone: waits.noteTone,
      setup: false,
      expires: '—', daysLeft: null,
      seen: r.status === 'rejected' && r.reject_reason ? r.reject_reason : '—',
      req: r,
    })
  }
  for (const l of licences) {
    const look = LOOK[l.state] ?? LOOK.invalid
    const track = licenceTrack(l)
    const ended = l.state === 'revoked' || l.state === 'expired'
    const setup = needsSetup(l)
    rows.push({
      key: `l${l.id}`, track, name: l.name, email: l.email,
      label: track === 'expiring' && l.state === 'ok' ? 'Expiring'
        : setup && track === 'active' ? 'Not set up' : look.label,
      tint: track === 'expiring' ? 'var(--warn)' : look.tint,
      ...licenceProgress(l), setup,
      expires: l.perpetual ? 'Never' : (l.expires_on || '—'),
      daysLeft: ended || l.perpetual ? null : l.days_left,
      seen: l.checkins > 0 ? (l.last_seen || '—') : 'Never opened',
      lic: l,
    })
  }
  return rows.sort((a, b) => ORDER[a.track] - ORDER[b.track]
    || (a.daysLeft ?? 99999) - (b.daysLeft ?? 99999))
}

function LicenceTracker({ licences, requests, tab, onTab, onApprove, onOpen, onChanged, onIssue }: {
  licences: Licence[]; requests: LicenceRequestRow[]
  tab: Track; onTab: (t: Track) => void
  onApprove: (r: LicenceRequestRow) => void; onOpen: (l: Licence) => void
  onChanged: () => void; onIssue: () => void
}) {
  const toast = useToast()
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(0)
  const all = trackRows(licences, requests)
  const inTab = (r: TrackRow, t: Track) => t === 'all' || (t === 'setup' ? r.setup : r.track === t)
  const count = (t: Track) => all.filter((r) => inTab(r, t)).length
  const needle = q.trim().toLowerCase()
  const [linkBusy, setLinkBusy] = useState('')
  const shown = all.filter((r) => inTab(r, tab)
    && (!needle || `${r.name} ${r.email} ${r.lic?.key_id ?? ''}`.toLowerCase().includes(needle)))

  async function reject(r: LicenceRequestRow) {
    const reason = prompt(`Reject the request from ${r.name}?\n\nReason (optional, for your records):`, '')
    if (reason === null) return
    setBusy(r.id)
    try {
      await api(`/api/licence-requests/${r.id}/reject`, { method: 'POST', body: { reason } })
      toast(`Rejected — ${r.name}`)
      onChanged()
    } catch (e) { toast(errorMessage(e, 'Could not reject that')) }
    finally { setBusy(0) }
  }

  /** A fresh personal download link on the clipboard, to paste into a chat. */
  async function copyLink(l: Licence) {
    setLinkBusy(`c${l.id}`)
    try {
      const out = await api<{ link: string; platform: string }>(`/api/licences/${l.id}/download-link`, { method: 'POST' })
      try {
        await navigator.clipboard.writeText(out.link)
        toast(`Download link copied${PLATFORM[out.platform] ? ` (${PLATFORM[out.platform]})` : ''}. It works for 30 days`)
      } catch { prompt(`Copy this link and send it to ${l.name}:`, out.link) }
    } catch (e) { toast(errorMessage(e, 'Could not make a link')) }
    finally { setLinkBusy('') }
  }

  /** Email them their download again, to the address on the licence. */
  async function sendAgain(l: Licence) {
    if (!confirm(`Email ${l.name} their download link again?\n\nIt goes to ${l.email}.`)) return
    setLinkBusy(`s${l.id}`)
    try {
      await api(`/api/licences/${l.id}/send-link`, { method: 'POST' })
      toast(`Sent to ${l.email}`)
      onChanged()
    } catch (e) { toast(errorMessage(e, 'Could not send that')) }
    finally { setLinkBusy('') }
  }

  const summary = (['pending', 'expiring', 'active'] as const)
    .map((t) => [t, count(t)] as const).filter(([, n]) => n > 0)
    .map(([t, n]) => `${n} ${t}`).join(' · ')

  return (
    <section className="lp-track" aria-label="Licence tracker">
      <header className="lp-track-bar">
        <span className="lp-track-ic" aria-hidden>☰</span>
        <b>Licence tracker</b>
        <span className="lp-track-sum">{summary || `${all.length} in total`}</span>
      </header>

      <div className="lp-filt">
        <span className="lp-filt-l">Show</span>
        <div className="lp-pills" role="tablist" aria-label="Filter by status">
          {TRACK_TABS.map((t) => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id}
              className={`lp-pill${tab === t.id ? ' on' : ''}`} style={{ ['--c' as string]: t.color }}
              onClick={() => onTab(t.id)}>
              <i aria-hidden />{t.label}<span>{count(t.id)}</span>
            </button>
          ))}
        </div>
        <input id="lic-search" className="lp-search" type="search" value={q}
          onChange={(e) => setQ(e.target.value)} placeholder="Search name, email or key" />
      </div>

      {shown.length === 0 ? (
        <div className="adm-empty">
          {needle ? `Nothing matches “${q}”.`
            : tab === 'pending' ? 'No requests waiting. New ones from the download page land here.'
              : tab === 'setup' ? 'Everyone you approved has opened their copy.'
              : all.length === 0 ? <>No licences yet. <button className="btn sm" onClick={onIssue}>Issue the first one</button></>
                : 'Nothing in this list.'}
        </div>
      ) : (
        <div className="lp-table-wrap">
          <table className="lp-table">
            <colgroup>
              <col style={{ width: '26%' }} /><col style={{ width: '11%' }} /><col style={{ width: '27%' }} />
              <col style={{ width: '13%' }} /><col style={{ width: '13%' }} />
              <col style={{ width: 200 }} />
            </colgroup>
            <thead>
              <tr>
                <th>Customer</th><th>Status</th><th>Getting started</th>
                <th>Expires</th><th>Last seen</th><th aria-label="Actions"></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => {
                const tone = TONE[r.track]
                return (
                  <tr key={r.key} className={`${r.lic ? 'click' : ''}${r.track === 'pending' ? ' pend' : ''}`}
                    onClick={r.lic ? () => onOpen(r.lic!) : undefined}>
                    <td>
                      <div className="lp-who">
                        <span className="lp-av" style={{ background: `linear-gradient(135deg,${tone.g})` }}>{initials(r.name)}</span>
                        <span className="lp-who-t">
                          <b>{r.name}</b>
                          <span>{r.email}</span>
                          {r.req?.message && r.track === 'pending' && <em>“{r.req.message}”</em>}
                        </span>
                      </div>
                    </td>
                    <td><span className="lp-st" style={{ background: tone.bg, color: tone.fg }}><i aria-hidden />{r.label}</span></td>
                    <td>
                      <div className="lp-gs">
                        {r.step > 0 && (
                          <span className="lp-steps" role="img" aria-label={`Step ${r.step} of 4`}>
                            {[1, 2, 3, 4].map((n) => <i key={n} className={n <= r.step ? 'on' : ''} />)}
                          </span>
                        )}
                        <span className="lp-gs-t" title={`${r.word} ${r.rest}`}><b>{r.word}</b> {r.rest}</span>
                        {r.note && <span className={`lp-addr ${r.noteTone || 'off'} lp-gs-n`}>{r.note}</span>}
                      </div>
                    </td>
                    <td className="lp-num">
                      {r.expires}
                      {r.daysLeft != null && (
                        <span className={`lp-days${r.daysLeft <= 7 ? ' hot' : r.daysLeft <= 30 ? ' warm' : ''}`}>
                          {r.daysLeft < 0 ? 'ended' : `${r.daysLeft}d`}
                        </span>
                      )}
                    </td>
                    <td className="lp-seen" title={r.seen}>
                      {r.seen}
                      {r.lic?.address && (r.lic.address.status === 'healthy' || r.lic.address.status === 'degraded') && (
                        <span className="lp-addr on">Address online</span>
                      )}
                      {r.lic?.address?.status === 'down' && (
                        <span className="lp-addr off">Address off{r.lic.address.days ? ` ${r.lic.address.days} day${r.lic.address.days === 1 ? '' : 's'}` : ''}</span>
                      )}
                    </td>
                    <td className="lp-acts" onClick={(e) => e.stopPropagation()}>
                      {r.req && r.track === 'pending' ? (
                        <>
                          <button className="lp-act ok" onClick={() => onApprove(r.req!)}>✓ Approve</button>
                          <button className="lp-act no" disabled={busy === r.req.id} onClick={() => reject(r.req!)}>
                            {busy === r.req.id ? '…' : 'Reject'}
                          </button>
                        </>
                      ) : r.lic && (r.track === 'expiring' || (r.track === 'ended' && r.lic.state === 'expired')) ? (
                        <button className="lp-act warm" onClick={() => onOpen(r.lic!)}>↻ Renew</button>
                      ) : r.lic && r.setup ? (
                        <>
                          <button className="lp-act go" disabled={linkBusy === `c${r.lic.id}`} onClick={() => copyLink(r.lic!)}>
                            {linkBusy === `c${r.lic.id}` ? '…' : 'Copy link'}
                          </button>
                          <button className="lp-act alt" disabled={linkBusy === `s${r.lic.id}`} onClick={() => sendAgain(r.lic!)}>
                            {linkBusy === `s${r.lic.id}` ? '…' : 'Send again'}
                          </button>
                        </>
                      ) : r.lic ? (
                        <button className="lp-act go" onClick={() => onOpen(r.lic!)}>Open ›</button>
                      ) : null}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {shown.length > 0 && (
        <p className="lp-legend">
          <span className="lp-steps" aria-hidden><i className="on" /></span>Done
          <span className="lp-steps" aria-hidden><i /></span>Not yet
          <span>The four steps: Asked · Approved · Downloaded · Opened</span>
        </p>
      )}
    </section>
  )
}

/** After approving: say it is done and where the email went, and offer the link
 *  for a chat. The licence key is one press away but no longer the main thing:
 *  their download already has it inside. */
function ApprovedSheet({ licence, onClose, onShowKey }: {
  licence: Licence; onClose: () => void; onShowKey: () => void
}) {
  const toast = useToast()
  const link = licence.download_link || ''
  async function copy() {
    try {
      await navigator.clipboard.writeText(link)
      toast('Download link copied')
    } catch { prompt('Copy this link:', link) }
  }
  const people = licence.seats === 0 ? 'No limit' : licence.seats === 1 || licence.seats == null ? 'Just them' : `${licence.seats} people`
  return (
    <Sheet title="Approved" onClose={onClose} tone="#16A34A" icon="✓" size="sm"
      sub={licence.emailed ? 'The download email is on its way.' : 'No email was sent.'}>
      {!licence.emailed && (
        <div className="pop-box">
          Email is not set up, so {licence.name} was not told.{' '}
          {link ? 'Copy the link below and send it yourself.' : 'Send them the licence key yourself.'}
        </div>
      )}
      <dl className="lp-done">
        <div><dt>{licence.emailed ? 'Sent to' : 'For'}</dt><dd>{licence.email}</dd></div>
        <div><dt>Valid</dt><dd>{licence.perpetual ? 'Never expires' : `Until ${licence.expires_on || '—'}`}</dd></div>
        <div><dt>People</dt><dd>{people}</dd></div>
        {licence.hostname && <div><dt>Web address</dt><dd>{licence.hostname}</dd></div>}
      </dl>
      {licence.hostname && (
        <p className="form-hint">
          This address is reserved for {licence.name}. Their copy uses it from
          the first start. They can change the name later in Profile.
        </p>
      )}
      {link ? (
        <>
          <button className="btn primary block" style={{ marginTop: 14 }} onClick={copy}>Copy download link</button>
          <p className="form-hint">
            For WhatsApp or a text, if {licence.name} does not check email. The link
            is only for {licence.name} and works for 30 days.
          </p>
        </>
      ) : (
        <p className="form-hint" style={{ marginTop: 14 }}>
          No desktop release is published yet, so there is no personal download
          link. Send them the licence key instead.
        </p>
      )}
      <button className="btn block" style={{ marginTop: 8 }} onClick={onShowKey}>Show the licence key</button>
      <button className="btn block" style={{ marginTop: 8 }} onClick={onClose}>Done</button>
    </Sheet>
  )
}

/** Approve a request: choose the term and seats, issue the signed licence, then
 *  hand the token straight to the TokenSheet so it can be sent to the customer. */
function ApproveSheet({ req, defaults, onClose, onDone, onOpenExisting }: {
  req: LicenceRequestRow; defaults: ApproveDefaults; onClose: () => void
  onDone: (l: Licence) => void; onOpenExisting: (id: number) => void
}) {
  const toast = useToast()
  // Starts from what the last approval chose: most customers get the same.
  const [days, setDays] = useState(defaults.days)
  const [perpetual, setPerpetual] = useState(defaults.perpetual)
  const [seats, setSeats] = useState(defaults.seats)
  const [busy, setBusy] = useState(false)
  // They already hold a licence. Approving is refused unless this is ticked,
  // so say it here instead of failing after the button is pressed.
  const held = req.existing || null
  const [second, setSecond] = useState(false)
  const seatChoices = [1, 2, 4, 6].includes(seats) ? [1, 2, 4, 6] : [1, 2, 4, 6, seats]
  async function approve() {
    setBusy(true)
    try {
      const l = await api<Licence>(`/api/licence-requests/${req.id}/approve`, {
        method: 'POST',
        body: { perpetual, days: perpetual ? undefined : days, seats,
                allow_duplicate: held ? second : undefined },
      })
      toast(`Approved — licence issued to ${req.name}`)
      onDone(l)
    } catch (e) { toast(errorMessage(e, 'Could not approve that')) }
    finally { setBusy(false) }
  }
  return (
    <Sheet title={`Approve · ${req.name}`} onClose={onClose} tone="#16A34A" icon="✓" sub={req.email}>
      {req.message && <div className="pop-box pop-quote">“{req.message}”</div>}
      {held && (
        <div className="pop-box">
          <b>{held.name} already has a licence ({held.key_id}).</b>
          <div style={{ marginTop: 4 }}>To give them more time, renew that one instead.</div>
          <button type="button" className="btn block" style={{ marginTop: 8 }}
            onClick={() => onOpenExisting(held.id)}>Open their licence</button>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 10 }}>
            <input type="checkbox" checked={second} onChange={(e) => setSecond(e.target.checked)} />
            <span>Give them a second licence anyway</span>
          </label>
        </div>
      )}
      <label className="lbl">Valid for</label>
      <div className="lic-presets">
        {PRESETS.map((d) => (
          <button key={d} type="button" className={`chip${!perpetual && days === d ? ' on' : ''}`}
            onClick={() => { setPerpetual(false); setDays(d) }}>{d === 365 ? '1 year' : `${d}d`}</button>
        ))}
        <button type="button" className={`chip${perpetual ? ' on' : ''}`}
          onClick={() => setPerpetual(true)}>Never expires</button>
      </div>
      {!perpetual && (
        <input className="input" type="number" inputMode="numeric" min={1} max={3650}
          value={days} onChange={(e) => setDays(Number(e.target.value) || 0)}
          placeholder="Or exactly this many days" style={{ marginTop: 8 }} />
      )}
      <label className="lbl" style={{ marginTop: 10 }}>People who can sign in</label>
      <div className="lic-presets">
        {seatChoices.map((n) => (
          <button key={n} type="button" className={`chip${seats === n ? ' on' : ''}`}
            onClick={() => setSeats(n)}>{n === 0 ? 'No limit' : n === 1 ? 'Just them' : `${n} people`}</button>
        ))}
      </div>
      <button className="btn primary block" style={{ marginTop: 16 }}
        disabled={busy || (!!held && !second)} onClick={approve}>
        {busy ? 'Approving…' : 'Approve and send their download'}
      </button>
      <p className="form-hint">
        {!perpetual === !defaults.perpetual && (perpetual || days === defaults.days) && seats === defaults.seats
          && <>Same as your last approval. </>}
        {req.name} gets an email with one download button. The licence is already
        inside, so there is no key to send.
      </p>
    </Sheet>
  )
}

/** A subdomain label from a name, matching what the server would pick. */
function slug(text: string) {
  return text.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
}

function IssueLicence({ hosting, onClose, onDone, onRenew }: {
  hosting: { available: boolean; domain: string }
  onClose: () => void; onDone: (l: Licence) => void; onRenew: (l: Licence) => void
}) {
  const toast = useToast()
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  // Live check: does this email already hold a licence? Steers an accidental
  // duplicate toward a renewal before anything is signed.
  const [existing, setExisting] = useState<Licence | null>(null)
  const [allowDup, setAllowDup] = useState(false)
  const [days, setDays] = useState(30)
  const [perpetual, setPerpetual] = useState(false)
  // How many sign-ins their household may have. 1 is the licence holder alone,
  // which is what every licence issued before this option existed allows.
  const [seats, setSeats] = useState(1)
  const [unlimitedSeats, setUnlimitedSeats] = useState(false)
  const [note, setNote] = useState('')
  const [host, setHost] = useState(false)
  const [sub, setSub] = useState('')
  const [busy, setBusy] = useState(false)

  // Follows the name until the admin types their own, then stops fighting them.
  const [subEdited, setSubEdited] = useState(false)
  const label = subEdited ? slug(sub) : slug(name) || slug(email.split('@')[0] || '')
  const subBad = host && !/^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/.test(label)
    ? 'Letters, numbers and hyphens only' : ''

  const nameBad = name.trim().length < 2 ? 'Enter their name' : ''
  const mailBad = !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim()) ? 'Enter a valid email' : ''

  // Debounced lookup as the email is typed; reset the override on every change.
  useEffect(() => {
    setAllowDup(false)
    if (mailBad) { setExisting(null); return }
    let live = true
    const t = setTimeout(() => {
      api<{ existing: Licence | null }>(`/api/licences/lookup?email=${encodeURIComponent(email.trim().toLowerCase())}`)
        .then((r) => { if (live) setExisting(r.existing) })
        .catch(() => { if (live) setExisting(null) })
    }, 350)
    return () => { live = false; clearTimeout(t) }
  }, [email, mailBad])
  // Only checked when it applies: a perpetual licence has no number of days to be
  // wrong about, and a disabled field must not block the form.
  const daysBad = !perpetual && !(days >= 1 && days <= 3650)
    ? 'Between 1 and 3650 days' : ''
  const seatsBad = !unlimitedSeats && !(seats >= 1 && seats <= 50)
    ? 'Between 1 and 50 people' : ''

  async function submit() {
    setBusy(true)
    try {
      const l = await api<Licence>('/api/licences', {
        method: 'POST',
        body: {
          name: name.trim(), email: email.trim(), note: note.trim(),
          perpetual, days: perpetual ? undefined : days,
          unlimited_seats: unlimitedSeats, seats: unlimitedSeats ? undefined : seats,
          hosting: host, subdomain: host ? label : undefined,
          allow_duplicate: allowDup,
        },
      })
      toast(l.hostname ? `Issued — ${l.hostname}`
        : l.perpetual ? 'Licence issued — never expires'
          : `Licence issued — ${l.days_left} days`)
      onDone(l)
    } catch (e) { toast(errorMessage(e, 'Could not issue the licence')) }
    finally { setBusy(false) }
  }

  return (
    <Sheet title="Issue a licence" onClose={onClose} tone="#0D9488" icon="🔑" sub="A signed licence for one customer">
      <Field label="Their name">
        <input className="input" value={name} onChange={(e) => setName(e.target.value)}
          placeholder="Full name" autoFocus maxLength={120} />
      </Field>
      {name && nameBad && <p className="form-hint warn">{nameBad}</p>}

      <Field label="Their email">
        <input className="input" type="email" value={email} autoComplete="off"
          onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" />
      </Field>
      {email && mailBad
        ? <p className="form-hint warn">{mailBad}</p>
        : <p className="form-hint">They sign in with this, and it is written into the
          licence itself — the copy cannot be set up under a different name.</p>}

      {existing && !mailBad && (
        <div className="lic-dup">
          <div className="lic-dup-h">⚠️ {existing.name} already holds a licence</div>
          <div className="lic-dup-facts">
            <span className="lic-pill" style={{ color: (LOOK[existing.state] ?? LOOK.invalid).tint, borderColor: (LOOK[existing.state] ?? LOOK.invalid).tint }}>
              {(LOOK[existing.state] ?? LOOK.invalid).label}
            </span>
            <span>{existing.key_id}</span>
            {existing.perpetual
              ? <span>· never expires</span>
              : existing.expires_on && <span>· {existing.days_left != null && existing.days_left >= 0 ? `${existing.days_left} days left` : 'expired'} ({existing.expires_on})</span>}
          </div>
          <p className="lic-dup-note">Renew their existing licence rather than create a duplicate customer.</p>
          <button type="button" className="btn sm" onClick={() => onRenew(existing)}>Renew this licence →</button>
          <label className="lic-check" style={{ marginTop: 12 }}>
            <input type="checkbox" checked={allowDup} onChange={(e) => setAllowDup(e.target.checked)} />
            <span>This is a different person — issue a separate licence anyway</span>
          </label>
        </div>
      )}

      <label className="lbl" style={{ marginTop: 4 }}>Valid for</label>
      <div className="lic-presets">
        {PRESETS.map(d => (
          <button key={d} type="button"
            className={`chip${!perpetual && days === d ? ' on' : ''}`}
            onClick={() => { setPerpetual(false); setDays(d) }}>
            {d === 365 ? '1 year' : `${d} days`}
          </button>
        ))}
        <button type="button" className={`chip${perpetual ? ' on' : ''}`}
          onClick={() => setPerpetual(true)}>Never expires</button>
      </div>
      {perpetual ? (
        <p className="form-hint">
          Sold outright — this copy keeps working with no end date. You can still
          withdraw it later if you need to.
        </p>
      ) : (
        <>
          <Field label="Or exactly this many days">
            <input className="input" type="number" inputMode="numeric" min={1} max={3650}
              value={days} onChange={(e) => setDays(Number(e.target.value) || 0)} />
          </Field>
          {daysBad && <p className="form-hint warn">{daysBad}</p>}
        </>
      )}

      <label className="lbl" style={{ marginTop: 4 }}>People who can sign in</label>
      <div className="lic-presets">
        {[1, 2, 4, 6].map(n => (
          <button key={n} type="button"
            className={`chip${!unlimitedSeats && seats === n ? ' on' : ''}`}
            onClick={() => { setUnlimitedSeats(false); setSeats(n) }}>
            {n === 1 ? 'Just them' : `${n} people`}
          </button>
        ))}
        <button type="button" className={`chip${unlimitedSeats ? ' on' : ''}`}
          onClick={() => setUnlimitedSeats(true)}>No limit</button>
      </div>
      {unlimitedSeats ? (
        <p className="form-hint">
          They can add as many family sign-ins as they like.
        </p>
      ) : (
        <>
          <Field label="Or exactly this many people">
            <input className="input" type="number" inputMode="numeric" min={1} max={50}
              value={seats} onChange={(e) => setSeats(Number(e.target.value) || 0)} />
          </Field>
          {seatsBad && <p className="form-hint warn">{seatsBad}</p>}
        </>
      )}
      <p className="form-hint">
        Counts everyone signing in to their copy, themselves included. Each person's
        records stay their own. The limit travels inside the signed licence, so it
        cannot be raised on their machine.
      </p>

      {hosting.available && (
        <>
          <label className="lbl" style={{ marginTop: 4 }}>Web address</label>
          <label className="lic-check">
            <input type="checkbox" checked={host} onChange={(e) => setHost(e.target.checked)} />
            <span>Give them their own address on {hosting.domain}</span>
          </label>
          {host && (
            <>
              <div className="lic-host">
                <input className="input" value={subEdited ? sub : label}
                  onChange={(e) => { setSubEdited(true); setSub(e.target.value) }}
                  placeholder="their-name" />
                <span className="lic-host-suffix">.{hosting.domain}</span>
              </div>
              {subBad
                ? <p className="form-hint warn">{subBad}</p>
                : <p className="form-hint">
                  Created when you issue this. Their app arrives already pointed at it —
                  they never see Cloudflare, and never paste a token.
                </p>}
            </>
          )}
        </>
      )}

      <Field label="Note (optional)">
        <input className="input" value={note} maxLength={200}
          onChange={(e) => setNote(e.target.value)} placeholder="Trial, invoice no., …" />
      </Field>
      <p className="form-hint">For your own reference only — the customer never sees it.</p>

      <p className="muted" style={{ fontSize: 12.5, margin: '4px 0 14px' }}>
        The expiry counts from today, not from when they first open the app.
      </p>

      <button className="btn primary block"
        disabled={busy || !!(nameBad || mailBad || daysBad || seatsBad || subBad) || (!!existing && !allowDup)}
        onClick={submit}>
        {busy ? 'Signing…'
          : existing && !allowDup ? 'This person already has a licence'
          : host ? 'Issue licence and create their address' : 'Issue licence'}
      </button>
    </Sheet>
  )
}

function LicenceDetail({ licence, onClose, onChanged }: {
  licence: Licence; onClose: () => void; onChanged: () => void
}) {
  const toast = useToast()
  const [busy, setBusy] = useState('')
  const [extendDays, setExtendDays] = useState(365)
  const [platform, setPlatform] = useState<'windows' | 'mac'>('windows')
  // Which platform this machine can actually produce a runnable copy for.
  const [ready, setReady] = useState<string[] | null>(null)
  useEffect(() => {
    api<{ ready_platforms: string[] }>('/api/system/export')
      .then((r) => setReady(r.ready_platforms)).catch(() => { })
  }, [])
  // Unknown until it answers — do not disable the button on a failed fetch.
  const canBuildHere = ready === null || ready.includes(platform)
  const [token, setToken] = useState<Licence | null>(null)
  const [notice, setNotice] = useState(false)
  const look = LOOK[licence.state] ?? LOOK.invalid

  async function act(what: string, path: string, body?: unknown) {
    setBusy(what)
    try {
      await api(path, { method: 'POST', body: body ?? {} })
      toast(what === 'suspend' ? 'Copy suspended'
        : what === 'unsuspend' ? 'Suspension lifted'
        : what === 'revoke' ? 'Licence withdrawn'
        : what === 'restore' ? 'Licence reinstated'
          : what === 'reset' ? 'Activation reset — the next computer can now activate'
          : what === 'build' ? 'Building their app — you will be notified'
            : 'Licence extended')
      onChanged()
    } catch (e) { toast(errorMessage(e, 'That did not work')) }
    finally { setBusy('') }
  }

  async function showToken() {
    try {
      setToken(await api<Licence>(`/api/licences/${licence.id}/token`))
    } catch (e) { toast(errorMessage(e, 'Could not fetch the licence file')) }
  }

  const ended = !!licence.revoked_at || licence.state === 'expired'
  const days = licence.days_left
  const share = licence.perpetual ? 1 : days == null ? 0 : Math.max(0, Math.min(365, days)) / 365
  const tone = LW_TONE[licence.state] ?? LW_TONE.invalid
  const validDays = extendDays >= 1 && extendDays <= 3650
  const newEnd = (() => {
    const d = new Date(); d.setDate(d.getDate() + (validDays ? extendDays : 0))
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  })()
  const presetEnd = (n: number) => {
    const d = new Date(); d.setDate(d.getDate() + n)
    return d.toLocaleDateString('en-GB', n >= 365 ? { day: 'numeric', month: 'short', year: 'numeric' } : { day: 'numeric', month: 'short' })
  }
  const custom = !LW_PRESETS.includes(extendDays)
  const pName = platform === 'mac' ? 'Mac' : 'Windows'

  return (
    <Sheet title={licence.name} onClose={onClose} size="wide" bare>
      <div className="lw" style={{ ['--lw' as string]: tone[1], ['--lw0' as string]: tone[0], ['--lw2' as string]: tone[2] }}>
        {/* LEFT — who this is, in the licence's own colour */}
        <aside className="lw-who">
          <button className="lw-x lw-x-m" onClick={onClose} aria-label="Close">✕</button>
          <div className="lw-id">
            <span className="lw-av">{initials(licence.name)}</span>
            <b className="lw-name">{licence.name}</b>
            <span className="lw-mail">{licence.email}</span>
            <span className="lw-state">● {look.label}</span>
          </div>
          <div className="lw-ring" style={{ background: `conic-gradient(#fff 0 ${share * 100}%, rgba(255,255,255,.22) ${share * 100}% 100%)` }}>
            <div className="lw-ring-in">
              {licence.perpetual ? <b className="lw-ring-n">∞</b> : <>
                <b className="lw-ring-n">{days == null ? '—' : Math.max(0, days)}</b>
                <span>{days != null && days < 0 ? 'days — ended' : 'days left'}</span>
              </>}
            </div>
          </div>
          <div className="lw-until">
            {licence.perpetual ? 'Lifetime — never ends'
              : <>{days != null && days < 0 ? 'Ended' : 'Runs until'} <b>{licence.expires_on || '—'}</b></>}
          </div>
          {(licence.suspend_reason || licence.revoke_reason || licence.suspended || licence.revoked_at) && (
            <p className="lw-why">
              {licence.revoked_at
                ? `Withdrawn ${licence.revoked_at}${licence.revoke_reason ? ` — ${licence.revoke_reason}` : ''}`
                : `Suspended ${licence.suspended_at ?? ''}${licence.suspend_reason ? ` — ${licence.suspend_reason}` : ''}`}
            </p>
          )}
          <dl className="lw-facts">
            <div><dt>Issued</dt><dd>{licence.issued_on || '—'}</dd></div>
            <div><dt>Last seen</dt><dd>{licence.last_seen || 'Never opened'}</dd></div>
            <div><dt>Times opened</dt><dd>{licence.checkins}</dd></div>
            {licence.last_seen && <div><dt>Running on</dt><dd>{licence.last_os || '—'}{licence.last_hostname ? ` · ${licence.last_hostname}` : ''}</dd></div>}
            {licence.last_version && <div><dt>Version</dt><dd>{licence.last_version}</dd></div>}
            {licence.last_ip && <div><dt>IP address</dt><dd>{licence.last_ip}</dd></div>}
            {licence.hostname && <div><dt>Address</dt><dd>{licence.hosted
              ? <a href={licence.url && /^https?:\/\//i.test(licence.url) ? licence.url : undefined} target="_blank" rel="noreferrer noopener">{licence.hostname}</a>
              : <>{licence.hostname} (off)</>}</dd></div>}
            {licence.bundle_at && <div><dt>App built</dt><dd>{licence.bundle_at}</dd></div>}
            <div><dt>Activation</dt><dd>{licence.activated
              ? <>One computer{!licence.revoked_at && (
                <button className="lw-mini" disabled={busy === 'reset'}
                  onClick={() => act('reset', `/api/licences/${licence.id}/reset-activation`)}>{busy === 'reset' ? '…' : 'Reset'}</button>)}</>
              : 'Not yet'}</dd></div>
            <div><dt>Key</dt><dd className="lw-mono">{licence.key_id}</dd></div>
            {licence.note && <div><dt>Note</dt><dd>{licence.note}</dd></div>}
          </dl>
        </aside>

        {/* RIGHT — what can be done */}
        <section className="lw-do">
          <div className="lw-top">
            <b>Manage this licence</b>
            <button className="lw-x" onClick={onClose} aria-label="Close">✕</button>
          </div>

          <div className="lw-blk">
            <div className="lw-h" style={{ ['--hb' as string]: 'linear-gradient(100deg,#2549E0,#3B6FF5 60%,#60A5FA)' }}>
              <i>↻</i><b>Renew or extend</b><span>from today</span>
            </div>
            <div className="lw-chips">
              {LW_PRESETS.map((d) => (
                <button key={d} type="button" className={`lw-chip${extendDays === d ? ' on' : ''}`} onClick={() => setExtendDays(d)}>
                  {d === 365 ? '1 year' : d === 730 ? '2 years' : `${d} d`}<small>{presetEnd(d)}</small>
                </button>
              ))}
              <label className={`lw-chip lw-custom${custom ? ' on' : ''}`}>
                <input type="number" inputMode="numeric" min={1} max={3650} aria-label="Custom number of days"
                  value={custom ? extendDays : ''} placeholder="Custom"
                  onChange={(e) => setExtendDays(Number(e.target.value) || 0)} />
                <small>days</small>
              </label>
            </div>
            <div className="lw-row">
              <button className="lw-go" style={{ ['--g' as string]: 'linear-gradient(90deg,#4F46E5,#7C3AED)' }}
                disabled={!!busy || !validDays}
                onClick={() => act('extend', `/api/licences/${licence.id}/extend`, { days: extendDays })}>
                {busy === 'extend' ? 'Signing…' : validDays ? `Extend to ${newEnd}` : 'Pick a length'}
              </button>
              <button className="lw-ghost" disabled={!!busy} onClick={showToken}>📄 Licence file</button>
            </div>
          </div>

          <div className="lw-blk">
            <div className="lw-h" style={{ ['--hb' as string]: 'linear-gradient(100deg,#C2185B,#DB2777 55%,#F472B6)' }}>
              <i>⬇</i><b>Build their app</b><span>empty copy, none of your records</span>
            </div>
            <div className="lw-plat">
              {(['windows', 'mac'] as const).map((p) => (
                <button key={p} type="button" className={`lw-pl${platform === p ? ' on' : ''}`} onClick={() => setPlatform(p)}>
                  <span className={`lw-pl-ic ${p}`}>{p === 'mac' ? '' : '⊞'}</span>
                  <b>{p === 'mac' ? 'Mac' : 'Windows'}</b>
                  {platform === p && <em>✓</em>}
                </button>
              ))}
              <button className="lw-go" style={{ ['--g' as string]: 'linear-gradient(90deg,#DB2777,#F43F5E)' }}
                disabled={!!busy || licence.state === 'revoked' || !canBuildHere}
                onClick={() => act('build', '/api/system/export', { platform, scope: 'licence', licence_id: licence.id })}>
                {busy === 'build' ? 'Starting…' : canBuildHere ? 'Build' : `Needs ${pName}`}
              </button>
            </div>
            {!canBuildHere && (
              <p className="lw-note warn">
                There is no {pName} build on this computer yet. A {pName} app can only be compiled
                on {platform === 'mac' ? 'a Mac' : 'Windows'}, once per release — run the build there
                (or the GitHub workflow), then copy it into <code>dist-app/{platform}/</code>.
              </p>
            )}
            {platform === 'mac' && canBuildHere && <p className="lw-note">Send them the .zip, not the unpacked folder.</p>}
          </div>

          <div className="lw-pair">
            <div className="lw-blk">
              <div className="lw-h" style={{ ['--hb' as string]: 'linear-gradient(100deg,#15803D,#16A34A 55%,#4ADE80)' }}>
                <i>✉</i><b>Message</b><span>on their copy + email</span>
              </div>
              <button className="lw-soft green" disabled={!!busy} onClick={() => setNotice(true)}>Write a message</button>
            </div>
            <div className="lw-blk danger">
              <div className="lw-h" style={{ ['--hb' as string]: 'linear-gradient(100deg,#B91C1C,#DC2626 55%,#F87171)' }}>
                <i>⛔</i><b>Stop this copy</b><span>within {POLL_MINUTES} min online</span>
              </div>
              <div className="lw-two">
                {licence.suspended ? (
                  <button className="lw-soft amber" disabled={!!busy}
                    onClick={() => act('unsuspend', `/api/licences/${licence.id}/unsuspend`)}>
                    {busy === 'unsuspend' ? '…' : 'Lift suspension'}<small>let it run again</small>
                  </button>
                ) : (
                  <button className="lw-soft amber" disabled={!!busy || ended}
                    onClick={() => act('suspend', `/api/licences/${licence.id}/suspend`, { reason: 'Suspended by supplier' })}>
                    {busy === 'suspend' ? '…' : 'Suspend'}<small>can undo</small>
                  </button>
                )}
                {licence.revoked_at ? (
                  <button className="lw-soft green" disabled={!!busy}
                    onClick={() => act('restore', `/api/licences/${licence.id}/restore`)}>
                    {busy === 'restore' ? '…' : 'Reinstate'}<small>give it back</small>
                  </button>
                ) : (
                  <button className="lw-red" disabled={!!busy}
                    onClick={() => {
                      if (!confirm(`Withdraw ${licence.name}'s licence? This is meant to be final.`)) return
                      act('revoke', `/api/licences/${licence.id}/revoke`, { reason: 'Withdrawn by supplier' })
                    }}>
                    {busy === 'revoke' ? '…' : 'Withdraw'}<small>final</small>
                  </button>
                )}
              </div>
              {licence.hosted && !licence.revoked_at && <p className="lw-note">Withdrawing also deletes their web address at once.</p>}
            </div>
          </div>
        </section>
      </div>

      {token && <TokenSheet licence={token} onClose={() => setToken(null)} />}
      {notice && <Notice licence={licence} onClose={() => setNotice(false)} />}
    </Sheet>
  )
}

/** The licence window's colours per state: dark, mid, light. */
const LW_TONE: Record<string, [string, string, string]> = {
  ok: ['#064E3B', '#059669', '#5EEAD4'],
  expiring: ['#7C2D12', '#EA580C', '#FDBA74'],
  grace: ['#7C2D12', '#EA580C', '#FDBA74'],
  suspended: ['#78350F', '#D97706', '#FCD34D'],
  expired: ['#7F1D1D', '#DC2626', '#FCA5A5'],
  revoked: ['#1F2937', '#475569', '#94A3B8'],
  invalid: ['#7F1D1D', '#DC2626', '#FCA5A5'],
  missing: ['#1F2937', '#475569', '#94A3B8'],
}
const LW_PRESETS = [30, 90, 365, 730]

/** The licence text, to be saved as data/licence.key on the customer's machine. */
function TokenSheet({ licence, onClose }: { licence: Licence; onClose: () => void }) {
  const toast = useToast()
  async function copy() {
    try {
      await navigator.clipboard.writeText(licence.token || '')
      toast('Licence copied')
    } catch { toast('Could not copy — select it and copy by hand') }
  }
  return (
    <Sheet title="Their licence file" onClose={onClose} tone="#4F46E5" icon="📄" sub="Copy it and send it to them">
      <p className="muted" style={{ fontSize: 13.5, marginBottom: 12 }}>
        Save this as <b>licence.key</b> inside their <b>data</b> folder. If you built
        their app from here it is already inside — this is for replacing an expired
        one without rebuilding.
      </p>
      <textarea className="lic-token" readOnly value={licence.token || ''} rows={7}
        onClick={(e) => e.currentTarget.select()} />
      <button className="btn primary block" onClick={copy} style={{ marginTop: 12 }}>
        Copy licence
      </button>
      <p className="muted" style={{ fontSize: 12, marginTop: 10 }}>
        Anyone holding this file can run a copy licensed to {licence.name} until it
        expires. Send it the way you would send a password.
      </p>
    </Sheet>
  )
}

/** Compose a message that reaches every copy of the app, including ones running
 *  on machines you cannot touch.
 *
 *  Local users are notified the moment this is sent. Licensed copies are not
 *  reachable from here at all — they collect the message the next time they
 *  check in, which is why the sheet says "waiting" rather than "sent". */
function Broadcast({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [url, setUrl] = useState('')
  const [version, setVersion] = useState('')
  const [kind, setKind] = useState<'news' | 'update' | 'urgent'>('update')
  const [audience, setAudience] = useState<'all' | 'local' | 'licensed'>('all')
  const [alsoEmail, setAlsoEmail] = useState(false)
  const [busy, setBusy] = useState(false)
  const [past, setPast] = useState<BroadcastItem[]>([])

  const loadPast = useCallback(() => {
    api<{ items: BroadcastItem[] }>('/api/licences/broadcast')
      .then(r => setPast(r.items)).catch(() => { })
  }, [])

  useEffect(() => { loadPast() }, [loadPast])

  const bad = title.trim().length < 3 ? 'Give it a title'
    : body.trim().length < 5 ? 'Write the message' : ''

  async function send() {
    setBusy(true)
    try {
      const r = await api<{ delivered_local: number; waiting_for: number; emailed: number }>(
        '/api/licences/broadcast', {
        method: 'POST',
        body: {
          title: title.trim(), body: body.trim(), url: url.trim(),
          app_version: version.trim(), kind, audience, email: alsoEmail,
        },
      })
      toast(`Sent to ${r.delivered_local} here · ${r.waiting_for} copies will collect it`
        + (r.emailed ? ` · ${r.emailed} emailed` : ''))
      onClose()
    } catch (e) { toast(errorMessage(e, 'Could not send that')) }
    finally { setBusy(false) }
  }

  return (
    <Sheet title="Tell everyone" onClose={onClose} tone="#DB2777" icon="📣" sub="News, a new version, or something urgent">
      <label className="lbl">What kind of message</label>
      <div className="lic-presets">
        {(['update', 'news', 'urgent'] as const).map(k => (
          <button key={k} type="button" className={`chip${kind === k ? ' on' : ''}`}
            onClick={() => setKind(k)}>
            {k === 'update' ? '⬆️ New version' : k === 'news' ? '📣 News' : '⚠️ Urgent'}
          </button>
        ))}
      </div>

      <label className="lbl">Who gets it</label>
      <div className="lic-presets">
        {([['all', 'Everyone'], ['licensed', 'Only customers'],
        ['local', 'Only this computer']] as const).map(([v, label]) => (
          <button key={v} type="button" className={`chip${audience === v ? ' on' : ''}`}
            onClick={() => setAudience(v)}>{label}</button>
        ))}
      </div>
      {audience !== 'local' && (
        <label className="lic-check" style={{ marginTop: 10 }}>
          <input type="checkbox" checked={alsoEmail} onChange={(e) => setAlsoEmail(e.target.checked)} />
          <span>Also email customers (requires Email/SMTP set up in Administration)</span>
        </label>
      )}

      <Field label="Title">
        <input className="input" value={title} maxLength={160} autoFocus
          onChange={(e) => setTitle(e.target.value)}
          placeholder={`${appName()} 2.1 is available`} />
      </Field>

      <Field label="Message">
        <textarea className="input" rows={4} value={body} maxLength={2000}
          onChange={(e) => setBody(e.target.value)}
          placeholder="What changed, and what they should do about it." />
      </Field>

      <Field label="Link (optional)">
        <input className="input" value={url} onChange={(e) => setUrl(e.target.value)}
          placeholder="Where to download the new version" />
      </Field>

      <Field label="Version this announces (optional)">
        <input className="input" value={version} maxLength={20}
          onChange={(e) => setVersion(e.target.value)} placeholder="2.1" />
      </Field>

      {bad && <p className="form-hint warn">{bad}</p>}
      <p className="form-hint">
        People here are notified immediately. Copies on other people's machines
        collect it the next time they open {appName()} with a connection — you cannot
        push to a computer you don't run.
      </p>

      <button className="btn primary block" disabled={busy || !!bad} onClick={send}>
        {busy ? 'Sending…' : 'Send'}
      </button>

      {past.length > 0 && (
        <>
          <label className="lbl" style={{ marginTop: 20 }}>Already sent</label>
          {past.slice(0, 8).map(b => (
            <SentMessage key={b.id} item={b} onResent={loadPast} />
          ))}
        </>
      )}
    </Sheet>
  )
}

/** One sent message, and the thing that was missing: whether it actually arrived.
 *
 *  Delivery to a customer is pull-only, so "sent" and "received" are genuinely
 *  different states that can be days apart — or never close, if that person has
 *  not opened their copy yet. Showing only "sent" made a message that will never
 *  arrive look identical to one already read. */
function SentMessage({ item, onResent }: { item: BroadcastItem; onResent: () => void }) {
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const localOnly = item.audience === 'local'
  const done = item.collected.length
  const waiting = item.waiting.length

  async function resend(onlyWaiting: boolean) {
    setBusy(true)
    try {
      const r = await api<{ delivered_local: number; waiting_for: number }>(
        `/api/licences/broadcast/${item.id}/resend`,
        { method: 'POST', body: { only_waiting: onlyWaiting } },
      )
      toast(r.waiting_for > 0
        ? `Sent again · ${r.waiting_for} ${r.waiting_for === 1 ? 'copy' : 'copies'} will collect it`
        : `Sent again to ${r.delivered_local} here`)
      onResent()
    } catch (e) { toast(errorMessage(e, 'Could not send that again')) }
    finally { setBusy(false) }
  }

  const pct = item.targets ? Math.round((done / item.targets) * 100) : 0
  const tone = waiting === 0 ? 'ok' : done === 0 ? 'wait' : 'part'

  return (
    <article className="msg">
      <header className="msg-head">
        <span className={`msg-icon ${item.kind}`}>{KIND_ICON[item.kind] ?? '📣'}</span>
        <div className="msg-headings">
          <h4 className="msg-title">{item.title}</h4>
          <p className="msg-meta">
            {fmtDateTime(item.created_at)}
            {item.delivered_local > 0 && ` · ${item.delivered_local} notified here`}
          </p>
        </div>
        {item.resend_of && <span className="msg-tag">sent again</span>}
      </header>

      {localOnly ? (
        <p className="msg-note ok">Delivered on this computer.</p>
      ) : item.superseded_by ? (
        <p className="msg-note">
          Replaced by a newer send. Copies receive only the latest version, so
          nothing is outstanding here.
        </p>
      ) : item.targets === 0 ? (
        <p className="msg-note">No licensed copies to send to yet.</p>
      ) : (
        <>
          <div className="msg-progress">
            <div className="msg-bar">
              <span className={`msg-fill ${tone}`} style={{ width: `${pct}%` }} />
            </div>
            <span className={`msg-count ${tone}`}>{done} of {item.targets}</span>
          </div>
          <p className={`msg-note ${tone === 'ok' ? 'ok' : ''}`}>
            {waiting === 0
              ? 'Everyone has received this.'
              : `${waiting} ${waiting === 1 ? 'copy has' : 'copies have'} not collected it yet.`}
          </p>

          <button type="button" className="msg-toggle" aria-expanded={open}
            onClick={() => setOpen(!open)}>
            <span className={`msg-caret${open ? ' open' : ''}`}>›</span>
            {open ? 'Hide recipients' : 'Show recipients'}
          </button>

          {open && (
            <ul className="msg-people">
              {item.collected.map(r => (
                <li key={r.key_id} className="msg-person">
                  <span className="msg-av ok">{initials(r.name)}</span>
                  <span className="msg-person-n">{r.name}</span>
                  <span className="msg-person-s ok">Received</span>
                </li>
              ))}
              {item.waiting.map(r => (
                <li key={r.key_id} className="msg-person">
                  <span className="msg-av">{initials(r.name)}</span>
                  <span className="msg-person-n">{r.name}</span>
                  <span className="msg-person-s">Not opened yet</span>
                </li>
              ))}
            </ul>
          )}

          <div className="msg-actions">
            {waiting > 0 && (
              <button type="button" className="btn sm" disabled={busy}
                onClick={() => resend(true)}>
                {busy ? 'Sending…' : `Remind the ${waiting} waiting`}
              </button>
            )}
            <button type="button" className="btn ghost sm" disabled={busy}
              onClick={() => resend(false)}>
              Send to all again
            </button>
          </div>
        </>
      )}
    </article>
  )
}

/** A message for one customer. Reaches only them, on their next check-in. */
function Notice({ licence, onClose }: { licence: Licence; onClose: () => void }) {
  const toast = useToast()
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [busy, setBusy] = useState(false)
  const bad = title.trim().length < 3 || body.trim().length < 5

  async function send() {
    setBusy(true)
    try {
      await api(`/api/licences/${licence.id}/notice`, {
        method: 'POST', body: { title: title.trim(), body: body.trim() },
      })
      toast(`Waiting for ${licence.name}`)
      onClose()
    } catch (e) { toast(errorMessage(e, 'Could not send that')) }
    finally { setBusy(false) }
  }

  return (
    <Sheet title={`Message ${licence.name}`} onClose={onClose} tone="#059669" icon="✉" sub="Only they see this">
      <Field label="Title">
        <input className="input" value={title} maxLength={160} autoFocus
          onChange={(e) => setTitle(e.target.value)} placeholder="Your renewal is due" />
      </Field>
      <Field label="Message">
        <textarea className="input" rows={4} value={body} maxLength={2000}
          onChange={(e) => setBody(e.target.value)}
          placeholder="What they need to know, and what to do about it." />
      </Field>
      <p className="form-hint">
        Only {licence.name} sees this. Their copy collects it the next time it can
        reach this server — you cannot push to a computer you don't run.
      </p>
      <button className="btn primary block" disabled={busy || bad} onClick={send}>
        {busy ? 'Sending…' : 'Send'}
      </button>
    </Sheet>
  )
}

interface ReleaseRow {
  id: number; version: string; notes: string; size_mb: number
  sha256: string; is_current: boolean; published_at: string | null; available: boolean
}

/** Package what has been built here and offer it to every customer.
 *
 * Publishes the compiled folder as it stands, so what customers receive is what
 * was tested on this machine rather than a rebuild that happens to share a commit.
 * Releasing signs a manifest with the same key that signs licences; a customer's
 * copy checks that signature itself before it installs anything.
 */
function Releases({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const [rows, setRows] = useState<ReleaseRow[] | null>(null)
  const [running, setRunning] = useState('')
  const [customers, setCustomers] = useState(0)
  const [version, setVersion] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState('')

  const load = useCallback(async () => {
    try {
      const r = await api<{ releases: ReleaseRow[]; running: string; customers: number }>('/api/releases')
      setRows(r.releases); setRunning(r.running); setCustomers(r.customers)
    } catch (e) { toast(errorMessage(e, 'Could not load releases')) }
  }, [toast])
  useEffect(() => { load() }, [load])

  async function publish() {
    setBusy('publish')
    try {
      await api('/api/releases', { method: 'POST', body: { version: version.trim(), notes: notes.trim() } })
      setVersion(''); setNotes('')
      await load()
      toast('Packaged — now release it to your customers')
    } catch (e) { toast(errorMessage(e, 'Could not package that')) }
    finally { setBusy('') }
  }

  async function releaseAll(r: ReleaseRow) {
    if (!confirm(`Offer version ${r.version} to all ${customers} customer(s)?

Their copies will show an update they can install. Their records are not affected.`)) return
    setBusy(`rel${r.id}`)
    try {
      const out = await api<{ announced_to: number }>(`/api/releases/${r.id}/release-to-all`, { method: 'POST', body: {} })
      await load()
      toast(`Offered to ${out.announced_to} customer(s)`)
    } catch (e) { toast(errorMessage(e, 'Could not release it')) }
    finally { setBusy('') }
  }

  return (
    <Sheet title="Release a new version" onClose={onClose} tone="#EA580C" icon="🚀" sub="Package this build and offer it">
      <SettingsGroup footer={`Packages the compiled build in dist-app as it stands. Build it first with: python packaging/build_exe.py --native`}>
        <SettingsRow icon="●" tint="var(--ink-faint)" label="This installation" value={running} />
        <SettingsRow icon="👥" tint="var(--ink-faint)" label="Live customers" value={String(customers)} />
      </SettingsGroup>

      <Field label="Version">
        <input className="input" value={version} placeholder="2.1" autoCapitalize="off"
          onChange={(e) => setVersion(e.target.value)} />
      </Field>
      <Field label="What changed">
        <textarea className="input" rows={3} value={notes} maxLength={2000}
          placeholder="Shown to customers when they are offered it"
          onChange={(e) => setNotes(e.target.value)} />
      </Field>
      <button className="btn block" disabled={!!busy || !version.trim()} onClick={publish}>
        {busy === 'publish' ? 'Packaging…' : 'Package this build'}
      </button>

      {rows && rows.length > 0 && (
        <SettingsGroup title="Published">
          {rows.map(r => (
            <SettingsRow key={r.id} icon={r.is_current ? '🟢' : '○'}
              tint={r.is_current ? 'var(--ok)' : 'var(--ink-faint)'}
              label={`Version ${r.version}`}
              sub={`${r.size_mb} MB · ${r.published_at || ''}${r.is_current ? ' · offered to everyone' : ''}${r.available ? '' : ' · file missing'}`}
              right={r.is_current ? undefined : (
                <button className="btn ghost sm" disabled={!!busy || !r.available}
                  onClick={() => releaseAll(r)}>
                  {busy === `rel${r.id}` ? '…' : 'Release'}
                </button>
              )} />
          ))}
        </SettingsGroup>
      )}
    </Sheet>
  )
}
