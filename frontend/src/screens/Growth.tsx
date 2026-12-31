// The owner's Growth page (docs/TASKS.md section F; design picked 31 Dec 2026):
// the eight things that bring users and money, each with its numbers and its
// switches. Publisher only: on any other copy the server answers 409 and the
// page says so.
//
// Every number and every switch comes from GET /api/admin/growth, and a change
// is one PUT that answers with the whole page again, so the screen never works
// anything out for itself. Where the picked design showed something the server
// does not have (a switch for renewal, a list of payments), this page says what
// is true instead of drawing a control that does nothing.
import { useCallback, useEffect, useId, useState, type ReactNode } from 'react'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { useNav } from '../nav'
import { Sheet } from '../ui'
import { ADM, AdmIc, AdminBand } from '../adminKit'

interface Settings {
  no_waiting: { on: boolean; days: number; seats: number; per_day: number }
  followup: { on: boolean; first_days: number; second_days: number }
  videos: { home: boolean; guide: boolean }
  stores: { play_url: string; appstore_url: string }
  payment: { price: number; upi_id: string; payee: string; link: string }
  expiry: { on: boolean; first_days: number; second_days: number }
  watch: { alert: boolean; minutes: number }
}
interface Outage {
  id: number; started_at: string | null; ended_at: string | null; open: boolean
  minutes: number; what: string; what_text: string; detail: string
}
interface Video { ready: boolean; plays_30: number; plays: number }
interface Overview {
  settings: Settings
  limits: Record<string, [number, number]>
  mail_ready: boolean
  funnel: { days: number; asked: number; link: number; downloaded: number; opened: number }
  using_now: number
  no_waiting: { issued_today: number; issued_30: number; confirmed_30: number; asked_to_confirm_30: number; waiting_to_confirm: number; pending: number }
  followup: { sent: number; people: number; came_back: number }
  videos: { advert: Video; 'how-to': Video }
  guide: { pictures: number; steps: number; video_steps: number; has_video: boolean }
  payment: { ready: boolean; page_ready: boolean; to_check: number }
  expiry: { sent_30: number; ending_30: number }
  renewal: { from_version: string; copies: number; ready: number }
  watch: { days: number; checks: number; failed: number; off_minutes: number; up_pct: number | null; down_now: boolean; last: Outage | null }
}
interface Sample { which: string; subject: string; text: string }
type Tone = 'on' | 'off' | 'wait' | 'bad' | 'info'
type Saver = (value: boolean | number | string, said?: string) => Promise<boolean>

/** One of the eight: a coloured title bar with its number and its state. */
function Card({ n, color, title, pill, tone, children }: {
  n: number; color: string; title: string; pill: string; tone: Tone; children: ReactNode
}) {
  return (
    <section className="gr-card" aria-label={title} style={{ ['--gc' as string]: color }}>
      <header className="gr-bar">
        <span className="gr-n" aria-hidden="true">{n}</span>
        <h2>{title}</h2>
        <span className={`gr-pill ${tone}`}>{pill}</span>
      </header>
      {children}
    </section>
  )
}

function Row({ label, children }: { label: ReactNode; children?: ReactNode }) {
  return <div className="gr-r"><span>{label}</span>{children}</div>
}

function Sw({ on, label, disabled, onChange }: { on: boolean; label: string; disabled?: boolean; onChange: (on: boolean) => void }) {
  return (
    <button type="button" className={`switch${on ? ' on' : ''}`} role="switch" aria-checked={on}
      aria-label={label} disabled={disabled} onClick={() => onChange(!on)}><span /></button>
  )
}

/** A whole number with its range. Nothing is saved until Save (or Enter), so a
 *  half-typed number never reaches a customer's email. */
function Num({ label, value, range, before, unit, note, busy, onSave }: {
  label: string; value: number; range: [number, number]; before?: string; unit?: string
  note?: string; busy: boolean; onSave: (n: number) => Promise<boolean>
}) {
  const id = useId()
  const [draft, setDraft] = useState(String(value))
  useEffect(() => { setDraft(String(value)) }, [value])
  const n = Number(draft)
  const changed = draft !== String(value)
  const bad = draft === '' || n < range[0] || n > range[1]
  const commit = () => { if (changed && !bad && !busy) void onSave(n) }
  return (
    <div className="gr-r">
      <label htmlFor={id}>{label}{note && <small className="gr-m"> · {note}</small>}</label>
      <span className="gr-in">
        {changed && bad && <small className="gr-bad">{range[0]} to {range[1]}</small>}
        {changed && !bad && <button type="button" className="gr-save" disabled={busy} onClick={commit}>Save</button>}
        {before && <em>{before}</em>}
        <input id={id} inputMode="numeric" autoComplete="off" value={draft} aria-invalid={changed && bad}
          onChange={(e) => setDraft(e.target.value.replace(/\D/g, '').slice(0, 6))}
          onKeyDown={(e) => { if (e.key === 'Enter') commit() }} />
        {unit && <em>{unit}</em>}
      </span>
    </div>
  )
}

/** A link or a UPI ID. The server checks it and says what is wrong in words. */
function Txt({ label, value, placeholder, busy, onSave }: {
  label: string; value: string; placeholder: string; busy: boolean; onSave: (v: string) => Promise<boolean>
}) {
  const id = useId()
  const [draft, setDraft] = useState(value)
  useEffect(() => { setDraft(value) }, [value])
  const changed = draft.trim() !== value
  const commit = () => { if (changed && !busy) void onSave(draft.trim()) }
  return (
    <div className="gr-r">
      <label htmlFor={id}>{label}</label>
      <span className="gr-in wide">
        {changed && <button type="button" className="gr-save" disabled={busy} onClick={commit}>Save</button>}
        <input id={id} value={draft} placeholder={placeholder} autoCapitalize="off" autoComplete="off" spellCheck={false}
          onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') commit() }} />
      </span>
    </div>
  )
}

const minutesSaid = (m: number) => (m <= 1 ? 'about 1 minute' : `${m} minutes`)

export default function Growth() {
  const toast = useToast()
  const { go } = useNav()
  const [d, setD] = useState<Overview | null>(null)
  const [fail, setFail] = useState('')
  const [busy, setBusy] = useState('')
  // "Read the email": which ones the open reader offers, and the one shown.
  const [mail, setMail] = useState<{ title: string; tone: string; items: { key: string; label: string }[]; at: string } | null>(null)
  const [sample, setSample] = useState<Sample | null>(null)
  const [fails, setFails] = useState<Outage[] | 'loading' | null>(null)

  const load = useCallback(async () => {
    try { setD(await api<Overview>('/api/admin/growth')); setFail('') }
    catch (e) { setFail(errorMessage(e, 'Could not load the Growth page')) }
  }, [])
  useEffect(() => { load() }, [load])

  const mailAt = mail?.at
  useEffect(() => {
    if (!mailAt) return
    let live = true
    setSample(null)
    api<Sample>(`/api/admin/growth/email/${mailAt}`)
      .then((s) => { if (live) setSample(s) })
      .catch((e) => { if (live) { toast(errorMessage(e, 'Could not load the email')); setMail(null) } })
    return () => { live = false }
  }, [mailAt, toast])

  const saver = (sec: keyof Settings, key: string): Saver => async (value, said) => {
    setBusy(`${sec}.${key}`)
    try {
      setD(await api<Overview>('/api/admin/growth', { method: 'PUT', body: { settings: { [sec]: { [key]: value } } } }))
      toast(said || 'Saved')
      return true
    } catch (e) {
      toast(errorMessage(e, 'Could not save'))
      return false
    } finally { setBusy('') }
  }
  const saving = (sec: keyof Settings, key: string) => busy === `${sec}.${key}`

  async function openFailures() {
    setFails('loading')
    try { setFails((await api<{ outages: Outage[] }>('/api/admin/site-watch')).outages) }
    catch (e) { toast(errorMessage(e, 'Could not load the list')); setFails(null) }
  }

  if (fail) return (
    <div className="screen adm" style={{ ['--ac' as string]: ADM.growth }}>
      <AdminBand color={ADM.growth} icon={AdmIc.growth} title="Growth" sub="What brings users and money, in one place." />
      <div className="adm-card adm-empty">
        <p style={{ margin: '0 0 10px' }}>{fail}</p>
        <button className="adm-link" onClick={load}>Try again</button>
      </div>
    </div>
  )
  if (!d) return <div className="screen"><div className="spinner" /></div>

  const s = d.settings
  const lim = (k: string): [number, number] => d.limits[k] || [1, 999999]
  const needsMail = !d.mail_ready
  const months = Math.round(s.no_waiting.days / 30.44)
  // A request whose email is not confirmed yet waits for that person, not for
  // the owner, so it is not counted as "waiting for you".
  const forYou = Math.max(0, d.no_waiting.pending - d.no_waiting.waiting_to_confirm)

  // What each of the eight says in its title bar.
  const onOff = (on: boolean): [string, Tone] => on ? (needsMail ? ['Needs email', 'wait'] : ['On', 'on']) : ['Off', 'off']
  const vidsOn = [s.videos.home && d.videos.advert.ready, s.videos.guide && d.videos['how-to'].ready].filter(Boolean).length
  const linksSaved = [s.stores.play_url, s.stores.appstore_url].filter(Boolean).length
  const state: [string, Tone][] = [
    onOff(s.no_waiting.on),
    onOff(s.followup.on),
    vidsOn === 2 ? ['On', 'on'] : vidsOn === 1 ? ['1 of 2 on', 'on'] : ['Off', 'off'],
    linksSaved === 2 ? ['Saved', 'on'] : linksSaved === 1 ? ['1 of 2 saved', 'wait'] : ['Waiting for you', 'wait'],
    d.payment.ready ? ['Ready', 'on'] : ['Waiting for you', 'wait'],
    s.expiry.on ? onOff(true) : d.payment.ready ? ['Off', 'off'] : ['Needs a way to pay', 'wait'],
    d.renewal.ready > 0 && d.renewal.ready === d.renewal.copies ? ['Ready', 'on']
      : d.renewal.ready > 0 ? [`${d.renewal.ready} of ${d.renewal.copies} ready`, 'info']
        : ['Needs new desktop version', 'info'],
    d.watch.down_now ? ['Down now', 'bad'] : d.watch.checks ? ['On', 'on'] : ['No checks yet', 'off'],
  ]
  const count = (tones: Tone[]) => state.filter(([, t]) => tones.includes(t)).length
  const sub = `8 things that bring users and money. ${count(['on', 'bad'])} on, ${count(['off'])} off, ${count(['wait', 'info'])} waiting for you.`

  const f = d.funnel
  const bar = (n: number) => `${f.asked ? Math.round((100 * n) / f.asked) : 0}%`
  const noDownload = f.link - f.downloaded
  const notOpened = f.downloaded - f.opened
  const last = d.watch.last

  const turnOn = (save: Saver, on: boolean, ask: string, saidOn: string, saidOff: string) => {
    if (on && ask && !confirm(ask)) return
    void save(on, on ? saidOn : saidOff)
  }
  const reader = (title: string, tone: string, items: { key: string; label: string }[]) =>
    setMail({ title, tone, items, at: items[0].key })

  return (
    <div className="screen adm gr" style={{ ['--ac' as string]: ADM.growth }}>
      <AdminBand color={ADM.growth} icon={AdmIc.growth} title="Growth" sub={sub}>
        <span className="gr-top"><small>Site up, {d.watch.days} days</small><b>{d.watch.up_pct == null ? '—' : `${d.watch.up_pct}%`}</b></span>
        <span className="gr-top"><small>Asked, {f.days} days</small><b>{f.asked}</b></span>
        <span className="gr-top"><small>Using it now</small><b>{d.using_now}</b></span>
      </AdminBand>

      {needsMail && (
        <div className="gr-warn" role="status">
          <span><b>Email is not set up.</b> No email on this page can go out until it is.</span>
          <button className="adm-link" onClick={() => go('mail')}>Set up email ›</button>
        </div>
      )}

      <section className="adm-card gr-funnel" aria-label="From asking to using">
        <div className="gr-fhead"><h2>From asking to using</h2><span className="gr-m">last {f.days} days</span></div>
        <div className="gr-steps">
          {([['Asked', f.asked, '#2549E0'], ['Got the link', f.link, '#5B21B6'],
            ['Downloaded', f.downloaded, '#C2410C'], ['Opened the app', f.opened, '#15803D']] as [string, number, string][])
            .map(([label, n, color]) => (
              <div className="gr-step" key={label}>
                <small>{label}</small><b>{n}</b>
                <i aria-hidden="true"><i style={{ width: bar(n), background: color }} /></i>
              </div>
            ))}
        </div>
        <div className="gr-notes">
          {f.asked === 0 && <span className="gr-note plain">Nobody asked in the last {f.days} days.</span>}
          {noDownload > 0 && (
            <span className="gr-note"><b>{noDownload}</b> got the link and did not download.{' '}
              {s.followup.on ? 'The follow-up email writes to them.' : 'The follow-up email is off.'}</span>
          )}
          {notOpened > 0 && <span className="gr-note"><b>{notOpened}</b> downloaded and did not open it.</span>}
        </div>
      </section>

      <div className="gr-grid">
        <Card n={1} color="#15803D" title="No waiting" pill={state[0][0]} tone={state[0][1]}>
          <Row label="Send the download by itself">
            <Sw on={s.no_waiting.on} label="Send the download by itself" disabled={saving('no_waiting', 'on')}
              onChange={(on) => turnOn(saver('no_waiting', 'on'), on,
                'Turn on "No waiting"?\n\nA person who confirms their email then gets the licence and the download by themselves. You are not asked first. You get an email each time.',
                'No waiting is on', 'No waiting is off')} />
          </Row>
          <Num label="Free time" unit="days" note={months >= 2 ? `about ${months} months` : undefined}
            value={s.no_waiting.days} range={lim('no_waiting.days')} busy={saving('no_waiting', 'days')} onSave={saver('no_waiting', 'days')} />
          <Num label="Sign-ins for the family" value={s.no_waiting.seats} range={lim('no_waiting.seats')}
            busy={saving('no_waiting', 'seats')} onSave={saver('no_waiting', 'seats')} />
          <Num label="Most in one day" value={s.no_waiting.per_day} range={lim('no_waiting.per_day')}
            busy={saving('no_waiting', 'per_day')} onSave={saver('no_waiting', 'per_day')} />
          <Row label={<span className="gr-m">Today: {d.no_waiting.issued_today} of {s.no_waiting.per_day} used
            {d.no_waiting.waiting_to_confirm > 0 && ` · ${d.no_waiting.waiting_to_confirm} not confirmed yet`}</span>}>
            {forYou > 0
              ? <button className="adm-link" onClick={() => go('licences:pending')}>{forYou} waiting for you ›</button>
              : d.no_waiting.pending > 0
                ? <button className="adm-link" onClick={() => go('licences:pending')}>See them ›</button>
                : <span className="gr-m">Nobody is waiting</span>}
          </Row>
        </Card>

        <Card n={2} color="#2549E0" title="Follow-up email" pill={state[1][0]} tone={state[1][1]}>
          <Row label="Write to people who did not download">
            <Sw on={s.followup.on} label="Write to people who did not download" disabled={saving('followup', 'on')}
              onChange={(on) => turnOn(saver('followup', 'on'), on,
                `Turn on the follow-up email?\n\nPeople who got the link and did not download get one email after ${s.followup.first_days} days, and one more after ${s.followup.second_days} days.`,
                'The follow-up email is on', 'The follow-up email is off')} />
          </Row>
          <Num label="First email after" unit="days" value={s.followup.first_days} range={lim('followup.first_days')}
            busy={saving('followup', 'first_days')} onSave={saver('followup', 'first_days')} />
          <Num label="Last email after" unit="days" value={s.followup.second_days} range={lim('followup.second_days')}
            busy={saving('followup', 'second_days')} onSave={saver('followup', 'second_days')} />
          <Row label="So far"><b>{d.followup.sent} sent · {d.followup.came_back} came back</b></Row>
          <Row label={<span className="gr-m">No third email is sent.</span>}>
            <button className="adm-link" onClick={() => reader('Follow-up email', '#2549E0',
              [{ key: 'followup1', label: 'First email' }, { key: 'followup2', label: 'Last email' }])}>Read the email ›</button>
          </Row>
        </Card>

        <Card n={3} color="#5B21B6" title="Videos and guide pictures" pill={state[2][0]} tone={state[2][1]}>
          <Row label={<>Advert on the home page{!d.videos.advert.ready && <small className="gr-bad"> · the file is missing</small>}</>}>
            <Sw on={s.videos.home} label="Advert on the home page" disabled={saving('videos', 'home')}
              onChange={(on) => void saver('videos', 'home')(on, on ? 'The advert is on the home page' : 'The advert is off the home page')} />
          </Row>
          <Row label={<>How-to video on the guide{!d.videos['how-to'].ready && <small className="gr-bad"> · the file is missing</small>}</>}>
            <Sw on={s.videos.guide} label="How-to video on the guide" disabled={saving('videos', 'guide')}
              onChange={(on) => void saver('videos', 'guide')(on, on ? 'The video is on the guide' : 'The video is off the guide')} />
          </Row>
          <Row label="Plays, last 30 days"><b>{d.videos.advert.plays_30} advert · {d.videos['how-to'].plays_30} how-to</b></Row>
          <Row label="Pictures in the guide"><b>{d.guide.pictures} of {d.guide.steps}</b></Row>
          <Row label={<span className="gr-m">{d.guide.pictures < d.guide.steps ? 'Pictures are still to do.' : 'Every step has its picture.'}</span>}>
            <a className="adm-link" href="/guide" target="_blank" rel="noopener">Open the guide ›</a>
          </Row>
        </Card>

        <Card n={4} color="#C2410C" title="Phone app in the stores" pill={state[3][0]} tone={state[3][1]}>
          <Row label="Privacy and delete-account pages"><b className="gr-ok">Ready</b></Row>
          <Row label="Store words and pictures"><b>Not made yet</b></Row>
          <Txt label="Play Store link" placeholder="Paste when it is live" value={s.stores.play_url}
            busy={saving('stores', 'play_url')} onSave={saver('stores', 'play_url')} />
          <Txt label="App Store link" placeholder="Paste when it is live" value={s.stores.appstore_url}
            busy={saving('stores', 'appstore_url')} onSave={saver('stores', 'appstore_url')} />
          <Row label={<span className="gr-m">The links are kept here. The emails and the guide do not use them yet.</span>} />
        </Card>

        <Card n={5} color="#B5195F" title={`Payment of ₹${s.payment.price}`} pill={state[4][0]} tone={state[4][1]}>
          <Num label="Price for one year" before="₹" value={s.payment.price} range={lim('payment.price')}
            busy={saving('payment', 'price')} onSave={saver('payment', 'price')} />
          <Txt label="Your UPI ID" placeholder="name@bank" value={s.payment.upi_id}
            busy={saving('payment', 'upi_id')} onSave={saver('payment', 'upi_id')} />
          <Txt label="Payment link" placeholder="https://…" value={s.payment.link}
            busy={saving('payment', 'link')} onSave={saver('payment', 'link')} />
          <Row label={<span className="gr-m">
            {d.payment.page_ready ? 'Customers can pay by UPI or by the link.'
              : 'The page where a customer pays by UPI is not made yet. A payment link works today.'}
          </span>} />
          <Row label={<span className="gr-m">Marking a payment as paid comes with the pay page.</span>} />
        </Card>

        <Card n={6} color="#0F766E" title="Email before the free time ends" pill={state[5][0]} tone={state[5][1]}>
          <Row label="Remind before the free time ends">
            <Sw on={s.expiry.on} label="Remind before the free time ends"
              disabled={saving('expiry', 'on') || (!s.expiry.on && !d.payment.ready)}
              onChange={(on) => turnOn(saver('expiry', 'on'), on,
                `Turn on the emails before the free time ends?\n\nEach customer gets one email ${s.expiry.first_days} days before the end, and one more ${s.expiry.second_days} days before.`,
                'The reminder emails are on', 'The reminder emails are off')} />
          </Row>
          <Num label="First email" unit="days before" value={s.expiry.first_days} range={lim('expiry.first_days')}
            busy={saving('expiry', 'first_days')} onSave={saver('expiry', 'first_days')} />
          <Num label="Last email" unit="days before" value={s.expiry.second_days} range={lim('expiry.second_days')}
            busy={saving('expiry', 'second_days')} onSave={saver('expiry', 'second_days')} />
          <Row label="Ending in the next 30 days"><b>{d.expiry.ending_30} {d.expiry.ending_30 === 1 ? 'licence' : 'licences'}</b></Row>
          <Row label={<span className="gr-m">{d.payment.ready ? `${d.expiry.sent_30} sent in the last 30 days.` : 'It can be turned on when a way to pay is saved.'}</span>}>
            <button className="adm-link" onClick={() => reader('Email before the free time ends', '#0F766E',
              [{ key: 'expiry1', label: 'First email' }, { key: 'expiry2', label: 'Last email' }])}>Read the email ›</button>
          </Row>
        </Card>

        <Card n={7} color="#334155" title="Renewal by itself" pill={state[6][0]} tone={state[6][1]}>
          <Row label="The copy fetches its new date"><b>By itself, no key to type</b></Row>
          <Row label="Copies that can take it"><b>{d.renewal.ready} of {d.renewal.copies}</b></Row>
          <Row label="Needs desktop version"><b>{d.renewal.from_version} or newer</b></Row>
          <Row label={<span className="gr-m">Older copies still get the key by email. There is nothing to switch on here.</span>} />
        </Card>

        <Card n={8} color="#1E40AF" title="Staying up" pill={state[7][0]} tone={state[7][1]}>
          <Row label="Checks the website every minute"><b>Always on</b></Row>
          <Row label={`Up, last ${d.watch.days} days`}><b>{d.watch.up_pct == null ? 'No checks yet' : `${d.watch.up_pct}%`}</b></Row>
          <Row label="Last failure">
            <b>{last ? `${last.started_at || ''} · ${last.open ? `still down, ${minutesSaid(last.minutes)} so far` : minutesSaid(last.minutes)}` : 'None so far'}</b>
          </Row>
          <Row label="Email me when it stays down">
            <Sw on={s.watch.alert} label="Email me when it stays down" disabled={saving('watch', 'alert')}
              onChange={(on) => void saver('watch', 'alert')(on, on ? 'You get an email when the site stays down' : 'No email when the site is down')} />
          </Row>
          <Num label="Down for" unit="minutes" value={s.watch.minutes} range={lim('watch.minutes')}
            busy={saving('watch', 'minutes')} onSave={saver('watch', 'minutes')} />
          <Row label={<span className="gr-m">Every failure is kept in a list.</span>}>
            <span className="gr-links">
              <button className="adm-link" onClick={() => reader('Email when the site is down', '#1E40AF', [{ key: 'site-down', label: 'The email' }])}>Read the email ›</button>
              <button className="adm-link" onClick={openFailures}>All failures ›</button>
            </span>
          </Row>
        </Card>
      </div>

      <section className="adm-card gr-later" aria-label="Later">
        <b>Later</b>
        {['Spare copy in one press', 'Windows warning certificate', 'Docker for NAS and Linux'].map((t) => (
          <span key={t}>{t} · <em>not started</em></span>
        ))}
      </section>

      {mail && (
        <Sheet title={mail.title} sub="An example, as it would be written today. It is sent to nobody."
          tone={mail.tone} icon="✉️" onClose={() => setMail(null)}>
          {mail.items.length > 1 && (
            <div className="gr-tabs" role="radiogroup" aria-label="Which email">
              {mail.items.map((it) => (
                <button key={it.key} type="button" role="radio" aria-checked={mail.at === it.key}
                  className={mail.at === it.key ? 'on' : ''} onClick={() => setMail({ ...mail, at: it.key })}>{it.label}</button>
              ))}
            </div>
          )}
          {!sample ? <div className="spinner" /> : (
            <div className="gr-mail">
              <small>Subject</small>
              <b>{sample.subject}</b>
              <pre>{sample.text}</pre>
            </div>
          )}
        </Sheet>
      )}

      {fails && (
        <Sheet title="All failures" sub="Every time the website did not answer, newest first." tone="#1E40AF" icon="📋" onClose={() => setFails(null)}>
          {fails === 'loading' ? <div className="spinner" /> : fails.length === 0 ? <p className="gr-m gr-none">No failure so far.</p> : (
            <ul className="gr-fails">
              {fails.map((o) => (
                <li key={o.id}>
                  <b>{o.started_at} · {o.open ? `still down, ${minutesSaid(o.minutes)} so far` : minutesSaid(o.minutes)}</b>
                  <span>{o.what_text || o.what}</span>
                  {o.detail && <small>{o.detail}</small>}
                </li>
              ))}
            </ul>
          )}
        </Sheet>
      )}
    </div>
  )
}
