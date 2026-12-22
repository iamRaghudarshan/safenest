// In-app notification list — the reliable half of notifications.
//
// A web push is best-effort: iOS holds them under Focus, drops them silently when
// the permission has been revoked, and never tells the server either way. Every
// alert is therefore also written server-side and shown here, so nothing is missed
// just because the phone didn't buzz.
import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { useNav } from '../nav'
import { useToast } from '../toast'
import { TopBar, Spinner, Empty, Sheet } from '../ui'
import { PullToRefresh } from '../PullToRefresh'
import { fmtDateTime, fmtTime, istDayISO, todayISO } from '../format'
import type { InboxItem } from '../types'
import { AlertCard, AlertSummary, useAlerts, type Alert } from './AlertCards'

const KIND: Record<string, { icon: string; tint: string }> = {
  digest: { icon: '🔔', tint: 'var(--c-reminders)' },
  export: { icon: '💾', tint: 'var(--c-investments)' },
  system: { icon: 'ⓘ', tint: 'var(--c-insurance)' },
  reminder: { icon: '⏰', tint: 'var(--c-reminders)' },
  card: { icon: '💳', tint: 'var(--c-cards, #db2777)' },
}
const kindOf = (k: string) => KIND[k] || KIND[k.split(':')[0]] || KIND.system

type Filter = 'all' | 'card' | 'reminder'

function dayLabel(iso: string | null): string {
  if (!iso) return 'Earlier'
  const d = iso.slice(0, 10)
  if (d === todayISO()) return 'Today'
  if (d === istDayISO(-1)) return 'Yesterday'
  return fmtDateTime(iso).split(',')[0]
}

export default function Notifications() {
  const { back, canBack, go } = useNav()
  const toast = useToast()
  const [items, setItems] = useState<InboxItem[] | null>(null)
  const [unread, setUnread] = useState(0)
  const [confirmClear, setConfirmClear] = useState(false)
  // Live bills and reminders (design 2A): worked out now, above the history.
  const alerts = useAlerts()
  const [filter, setFilter] = useState<Filter>('all')
  const pick = (xs: Alert[]) => xs.filter((a) => filter === 'all' || a.type === filter)
  const ad = alerts.data
  const count = (t: Filter) => ad ? [...ad.needs, ...ad.upcoming].filter((a) => t === 'all' || a.type === t).length : 0

  const load = useCallback(async () => {
    try {
      const d = await api<{ items: InboxItem[]; unread: number }>('/api/notifications/inbox?limit=100')
      setItems(d.items)
      setUnread(d.unread)
    } catch { setItems([]) }
  }, [])
  useEffect(() => { load() }, [load])

  async function open(n: InboxItem) {
    if (!n.read) {
      setItems((xs) => xs?.map((x) => x.id === n.id ? { ...x, read: true } : x) ?? null)
      setUnread((u) => Math.max(0, u - 1))
      api(`/api/notifications/inbox/${n.id}/read`, { method: 'POST' }).catch(() => {})
    }
    // Only follow in-app routes; a stored url is data, not a place to send someone.
    const route = (n.url || '/').replace(/^\//, '')
    if (route && route !== '' && !route.includes(':')) go(route)
  }

  async function readAll() {
    try {
      await api('/api/notifications/inbox/read-all', { method: 'POST' })
      setItems((xs) => xs?.map((x) => ({ ...x, read: true })) ?? null)
      setUnread(0)
    } catch { toast('Could not mark them read') }
  }

  async function remove(n: InboxItem) {
    setItems((xs) => xs?.filter((x) => x.id !== n.id) ?? null)
    if (!n.read) setUnread((u) => Math.max(0, u - 1))
    // Removed from the list at once; if the computer refuses, it comes back
    // and the person is told, instead of reappearing on the next visit.
    api(`/api/notifications/inbox/${n.id}`, { method: 'DELETE' }).catch((e) => {
      setItems((xs) => (xs && !xs.some((x) => x.id === n.id) ? [n, ...xs] : xs))
      if (!n.read) setUnread((u) => u + 1)
      toast(errorMessage(e))
    })
  }

  async function clearAll() {
    try {
      await api('/api/notifications/inbox', { method: 'DELETE' })
      setItems([]); setUnread(0); setConfirmClear(false)
      toast('Notifications cleared')
    } catch { toast('Could not clear them') }
  }

  const groups: { day: string; rows: InboxItem[] }[] = []
  for (const n of items ?? []) {
    const day = dayLabel(n.at)
    if (!groups.length || groups[groups.length - 1].day !== day) groups.push({ day, rows: [n] })
    else groups[groups.length - 1].rows.push(n)
  }

  return (
    <div className="screen">
      <TopBar title="Notifications" onBack={canBack ? back : undefined}
        sub={unread ? `${unread} unread` : items?.length ? 'All read' : undefined}
        right={items?.length ? (
          <div style={{ display: 'flex', gap: 8 }}>
            {unread > 0 && <button className="btn ghost sm" onClick={readAll}>Mark all read</button>}
            <button className="btn ghost sm" onClick={() => setConfirmClear(true)}>Clear</button>
          </div>
        ) : undefined} />

      <PullToRefresh onRefresh={async () => { alerts.load(); await load() }}>
        {ad && (ad.needs.length + ad.upcoming.length > 0) && (
          <div className="al-wrap">
            <div className="al-filters" role="group" aria-label="Show">
              {([['all', 'All'], ['card', 'Bills'], ['reminder', 'Reminders']] as [Filter, string][]).map(([k, label]) => (
                <button key={k} className={filter === k ? 'on' : ''} aria-pressed={filter === k}
                  onClick={() => setFilter(k)}>{label} · {count(k)}</button>
              ))}
            </div>
            {filter !== 'reminder' && <AlertSummary d={ad} />}
            {pick(ad.needs).length > 0 && <>
              <div className="al-h">Needs action</div>
              {pick(ad.needs).map((a) => <AlertCard key={a.type + a.id} a={a} act={alerts.act} busy={alerts.busy} />)}
            </>}
            {pick(ad.upcoming).length > 0 && <>
              <div className="al-h">Coming up</div>
              {pick(ad.upcoming).map((a) => <AlertCard key={a.type + a.id} a={a} act={alerts.act} busy={alerts.busy} />)}
            </>}
          </div>
        )}
        {!items ? <Spinner />
          : items.length === 0
            ? (ad && ad.needs.length + ad.upcoming.length > 0 ? null
              : <Empty icon="🔔" title="No notifications"
                hint="Card bills, reminders and finished exports will appear here." />)
            : groups.map((g) => (
              <div key={g.day}>
                <div className="section-title">{g.day === 'Today' && ad && ad.needs.length + ad.upcoming.length ? 'Earlier today' : g.day}</div>
                <div className="list">
                  {g.rows.map((n) => {
                    const k = kindOf(n.kind)
                    return (
                      <div key={n.id} className={`card notif-item${n.read ? '' : ' unread'}`}>
                        <button className="notif-main" onClick={() => open(n)}>
                          <span className="notif-ic" style={{ background: k.tint }}>{k.icon}</span>
                          <span className="notif-body">
                            <span className="notif-title">{n.title}</span>
                            <span className="notif-text">{n.body}</span>
                            <span className="notif-meta">
                              {fmtTime(n.at) || dayLabel(n.at)}
                              {!n.pushed && ' · in-app only'}
                            </span>
                          </span>
                          {!n.read && <span className="notif-dot" aria-label="Unread" />}
                        </button>
                        <button className="notif-del" onClick={() => remove(n)}
                          aria-label="Delete notification">×</button>
                      </div>
                    )
                  })}
                </div>
              </div>
            ))}
      </PullToRefresh>

      {confirmClear && (
        <Sheet title="Clear all notifications?" onClose={() => setConfirmClear(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 16 }}>
            Removes every notification from this list. Nothing else is affected.
          </p>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn ghost block" onClick={() => setConfirmClear(false)}>Cancel</button>
            <button className="btn danger block" onClick={clearAll}>Clear all</button>
          </div>
        </Sheet>
      )}
    </div>
  )
}
