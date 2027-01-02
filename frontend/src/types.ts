// Shared domain types mirroring the FastAPI response shapes.

export type ModuleKey =
  | 'loans' | 'cards' | 'insurance' | 'investments' | 'expenses'
  | 'reminders' | 'todo' | 'habits' | 'gallery' | 'vault' | 'documents' | 'notes'

export interface NoteItem {
  id?: number
  text: string
  checked: boolean
  position?: number
}

export interface Note {
  id: number
  title: string
  body: string
  kind: 'note' | 'checklist'
  color: string
  labels: string[]
  pinned: boolean
  archived: boolean
  is_trashed: number
  items: NoteItem[]
  /** "2026-12-06T09:00" when the note should remind you; null when it should not. */
  reminder_at?: string | null
  created_at?: string
  updated_at?: string
}

export interface DocumentItem {
  /** What the classifier read this as (see app/doctype.py), and who
   *  decided. A suggestion may be corrected; a correction is never
   *  overwritten by a later indexing pass. */
  kind?: string | null
  kind_source?: string | null
  folder_id?: number | null
  id: number
  title: string
  category: string
  doc_number: string | null
  issue_date: string | null
  issue_fmt: string | null
  expiry_date: string | null
  expiry_fmt: string | null
  days_until_expiry: number | null
  expiry_status: 'expired' | 'soon' | 'ok' | null
  notes: string | null
  ext: string
  mime: string
  is_pdf: boolean
  /** Renderable in an <img>; everything else is offered as a download. */
  is_image: boolean
  /** Showable as text or as a table, via /preview. The server decides from a
   *  list of extensions, so the UI does not keep a second copy of that list. */
  is_text?: boolean
  /** Playable in the browser's own element. The server decides from a list of
   *  extensions, so the UI keeps no second copy of that list. */
  is_video?: boolean
  is_audio?: boolean
  /** A spreadsheet of any kind, and whether the in-app editor can open it
   *  (.xlsx and .csv yes; the old binary .xls no). Server-decided, so the
   *  list of extensions lives in one place: backend sheetfile.py. */
  is_sheet?: boolean
  sheet_editable?: boolean
  updated_at?: string | null
  size_bytes: number
  pages: number
  file_url: string
  thumb_url: string | null
  is_favourite: number
  is_trashed: number
  trashed_fmt: string | null
  created_at: string | null
}

/** A folder in the documents tree. parent_id null means the top level; there
 *  is no root row, because a root that exists as a record can be renamed,
 *  moved into itself or deleted. */
export interface DocFolder {
  id: number
  name: string
  parent_id: number | null
  documents: number
  folders: number
  /** 1 when starred; starred folders also appear in the Starred view. */
  is_favourite?: number
  updated_at: string | null
}

export interface DocumentsData {
  items: DocumentItem[]
  /** Folders sitting alongside these documents. Empty while searching, which
   *  deliberately looks through the whole tree rather than one folder. */
  folders?: DocFolder[]
  /** Top-level-downwards path to the folder being browsed. */
  path?: { id: number; name: string }[]
  total: number
  counts: Record<string, number>
  trashed: number
}

export interface MasterItem {
  id: number
  type: string
  key: string
  label: string
  emoji: string | null
  color: string | null
  sort_order: number
  is_active: number
}

export interface MasterTypeMeta {
  /// Row id. These are rows now, not entries in a dict on the server — a
  /// person can add lists of their own, so the four built-ins are simply the
  /// ones marked is_builtin.
  id: number
  /// The identity, and never editable: values point at their list through it
  /// and the record forms name `expense_category` and `bank` in code.
  type: string
  label: string
  field: 'emoji' | 'color'
  icon?: string | null
  is_builtin?: number
  count?: number
}

export interface User {
  id: number
  name: string
  email: string
  role: 'admin' | 'user'
  /**
   * Whether this account may actually reach the admin API — decided by the
   * server, not worked out here from `role`.
   *
   * In a licensed copy there is no administrator by design, so a row that says
   * admin is a mistake rather than a permission. Drawing the admin screens from
   * `role` offered a customer User management, Licences and the whole-installation
   * export while every one of those calls came back 403.
   */
  can_admin?: boolean
  status: 'active' | 'suspended'
  phone?: string | null
  initials: string
  /** Signed, expiring URL for the profile photo; null when none is set. */
  avatar_url?: string | null
}

export interface Session {
  token: string
  user: User
  modules: ModuleKey[]
}

/** What POST /api/auth/login answers when the account has a second factor.
 *
 *  It carries NO token on purpose — the password alone must not produce a
 *  session, or the second factor is decorative. The challenge is single-use and
 *  short-lived, and is exchanged for a real session at /api/auth/login/2fa.
 */
export interface TwoFactorChallenge {
  two_factor: true
  challenge: string
  /** In the order to offer them. 'recovery' is always there. */
  methods: ('totp' | 'email' | 'recovery')[]
  /** "o•••@example.com" — present when 'email' is offered. */
  email_hint?: string
  /** Email codes are on for the account but this server cannot send mail now. */
  email_unavailable?: boolean
}

export type TwoFactorMethod = 'totp' | 'email' | 'recovery'

/** What POST /api/auth/login/2fa/email and /2fa/email/start answer. */
export interface EmailCodeSent {
  sent: true
  email_hint: string
  expires_in: number
  resend_in: number
}

export interface TwoFactorStatus {
  /** The authenticator app (kept under its old name for older clients). */
  enabled: boolean
  totp?: boolean
  email?: boolean
  /** Whether this server can send mail at all — email codes need it. */
  email_available?: boolean
  email_hint?: string
  /** Any second factor on. */
  any?: boolean
  recovery_left: number
  since: string | null
}

export interface DashboardData {
  stats: {
    investValue: number
    investDelta: number
    monthSpend: number
    monthIncome: number
    outstanding: number
    duesCount: number
  }
  moduleTotals: Record<string, number>
  moduleAttention?: Record<string, number>
  upcoming: { title: string; module: string; due: string | null; days: number | null }[]
}

export interface Loan {
  id: number; lender: string; loan_type: string; principal: number
  interest_rate: number; emi: number; tenure_months: number; outstanding: number
  start_date: string | null; next_due_date: string | null; status: string; notes?: string | null
  emi_day?: number; period?: string; paid_this_month?: boolean; paid_date?: string | null
  last_paid?: string | null; next_emi?: string; next_emi_fmt?: string; days_until?: number
}

export interface Card {
  id: number; bank: string; last4: string; credit_limit: number
  billing_day: number; due_date: string | null; statement_amount?: number | null
  due_day: number; bill_day?: number | null; next_due: string; next_due_fmt: string; days_until: number
  period?: string; paid_this_month?: boolean; paid_date?: string | null; last_paid?: string | null
  // The bill cycle, from the server's calendar-aware money.card_cycle.
  estimated?: boolean; last_bill?: string; pay_by?: string; paid?: boolean; days_left?: number
  next_bill?: string; next_due_date?: string; today_bill?: string; today_due?: string
  to_bill?: number; to_pay?: number; free_days?: number
  // Billing period of the last statement, and the cycle running now.
  period_from?: string; period_to?: string; cycle_days?: number; grace_days?: number
  open_from?: string; open_to?: string; open_days?: number; open_done?: number; open_left?: number
  free_max?: number; free_min?: number
  edited?: boolean; cycle_auto?: boolean
  // Card name is `bank` (also sent as card_name); the bank is issuer_bank.
  card_name?: string; issuer_bank?: string | null; network?: string | null
  expiry_month?: number | null; expiry_year?: number | null
  expiry?: string | null; expired?: boolean; expires_soon?: boolean
}

export interface CardPayment {
  period: string; period_label: string; paid_date: string | null; amount: number | null
}

export interface Insurance {
  id: number; policy_type: string; provider: string; policy_no: string
  premium: number; sum_assured: number; frequency: string; renewal_date: string | null
}

export interface Investment {
  id: number; broker: string; invest_type: string; name: string
  invested_amount: number; current_value: number; units: number; maturity_date: string | null
}

export interface Expense {
  id: number; kind: 'income' | 'expense'; category: string; amount: number
  method: string | null; txn_date: string | null; note: string | null
}

export interface Reminder {
  id: number; title: string; module_ref: string | null; due_date: string | null
  // "18:30", or null for one that is simply due that day. time_fmt is the same
  // value read aloud ("6:30 pm") and is only present when due_time is.
  due_time: string | null; time_fmt?: string | null
  recurrence: string | null; is_done: number; days: number | null; due_fmt: string | null
}

export interface Todo {
  id: number; title: string; priority: 'low' | 'medium' | 'high'
  due_date: string | null; status: 'pending' | 'done'
  recurrence: string | null
}

export interface HabitDay {
  date: string; active: boolean; done: boolean; count: number
}

export interface Habit {
  id: number
  name: string
  icon: string
  color: string
  kind: 'build' | 'quit'
  goal_type: 'daily' | 'weekdays' | 'weekly'
  weekdays: string          // CSV of ISO weekday numbers, Mon=1…Sun=7
  target_count: number
  unit: string
  weekly_target: number
  reminder_time: string | null
  note: string | null
  archived: number
  sort_order: number
  // Computed by the server on every read:
  target: number
  today_count: number
  done_today: boolean
  active_today: boolean
  current_streak: number
  best_streak: number
  rate30: number
  week: HabitDay[]
}

export interface VaultItem {
  id: number; title: string; username: string | null; url: string | null
  category: string | null; has_password: boolean
}

export interface AdminUser extends User {
  modules_granted: number
  last_login: string | null
  /** Second factors switched on: 'app' (authenticator) and/or 'email'. Absent on older servers. */
  two_step?: ('app' | 'email')[]
}

export interface Photo {
  id: number
  url: string
  thumb_url: string
  is_favourite: number
  taken_at: string | null
  taken_fmt?: string | null
  caption: string | null
  /** 'photo' or 'video'. The server has always sent this; the UI ignored it,
   *  which is why a video opened in an <img> and showed nothing. */
  kind?: 'photo' | 'video'
  /** Videos only. Drives the duration badge on the tile. */
  duration_ms?: number | null
  /** Shape, for the justified timeline. Null on rows uploaded before EXIF was
   *  read; those fall back to a 4:3 guess rather than collapsing the row. */
  width?: number | null
  height?: number | null
  /** The edit currently applied, or null for an untouched photo. Present so
   *  the editor opens with the sliders where they were left, rather than at
   *  zero over a picture that is visibly not unedited. */
  edit?: PhotoEdit | null
}

/** Photo + everything read from its EXIF. Any field may be null: shared photos,
 *  screenshots and older uploads simply never carried that information. */
export interface PhotoDetail extends Photo {
  orig_name: string | null
  width: number | null
  height: number | null
  megapixels: number | null
  size_bytes: number
  camera: string | null
  lens: string | null
  lat: number | null
  lon: number | null
  shot_at: string | null
  uploaded_at: string | null
}

export interface PhotoInfo {
  photo: PhotoDetail
  people: { id: number; name: string }[]
  albums: { id: number; name: string }[]
}

export interface InboxItem {
  id: number
  kind: string
  title: string
  body: string
  url: string
  read: boolean
  /** False when the push was never accepted for delivery — shown as "in-app only". */
  pushed: boolean
  at: string | null
}

export interface ActivityChange { field: string; from: string | null; to: string | null }

export interface ActivityRow {
  id: number
  at: string | null
  action: string
  verb: string
  title: string
  tone: 'ok' | 'info' | 'warn' | 'danger'
  entity: string | null
  entity_label: string
  entity_id: number | null
  label: string | null
  by: string
  by_id: number | null
  mine: boolean
  ip: string | null
  security: boolean
  changes: ActivityChange[]
  extra: Record<string, unknown>
}

export interface ActivitySummary {
  days: number
  total: number
  buckets: { added: number; edited: number; deleted: number; security: number }
  top: { label: string; count: number }[]
  /** Parts of the app this user has actually used, biggest first. */
  modules: { key: string; label: string; count: number }[]
  tracking_since: string
}

/** Progress of the background pass that reads photos for faces and content. */
export interface IndexStatus {
  running: boolean
  job: string
  done: number
  total: number
  error: string | null
  faces_found: number
  people: number
  /** Photos that contained a face but were judged a document/screenshot. */
  skipped_documents: number
  models: { faces: boolean; clip: boolean }
  pending: { faces: number; clip: number }
  photos: number
}

/** The rule behind a saved search. Every key is optional; an empty rule is
 *  refused at creation, because an album that matches everything is the
 *  gallery with a different name. */
export interface AlbumRule {
  person_id?: number
  label?: string
  year?: number
  month?: number
  kind?: string
  place?: string
  favourite?: number
}

/** An edit applied to a photo. Every key optional; an empty object means the
 *  photo is exactly as the device sent it. */
/** One drawn mark. Coordinates are FRACTIONS of the picture, so the same
 *  numbers drive the on-screen preview and the server's render — the screen
 *  cannot drift from the file. */
export interface PhotoMark {
  t: 'pen' | 'highlight' | 'arrow' | 'rect' | 'ellipse' | 'text' | 'redact'
  c: string
  w?: number
  p: [number, number][]
  text?: string
}

export interface PhotoEdit {
  rotate?: number
  flip?: boolean
  crop?: { x: number; y: number; w: number; h: number }
  brightness?: number
  contrast?: number
  saturation?: number
  sharpness?: number
  filter?: string
  /** Drawn over everything, last. */
  markup?: PhotoMark[]
  /** Videos only. A lossless cut, recorded so the clip can be put back. */
  trim?: { start_ms: number; end_ms: number }
  /** Videos only, and only where the build has a transcoder. Re-encodes, so
   *  the pristine original is the only way back. */
  effect?: string
}

export interface AlbumSummary {
  id: number
  name: string
  count: number
  cover_url: string | null
  created_at: string | null
  /** True when this album is a saved search rather than a hand-picked list. */
  smart?: boolean
  rule?: AlbumRule | null
  /** The rule in words, for the subtitle. */
  rule_text?: string | null
}

export interface PersonSummary {
  id: number
  name: string
  count: number
  cover_url: string | null
  /** Exactly one person may be "me", which is what makes "photos of me"
   *  searchable. Optional so an older server simply omits it. */
  is_me?: number
  is_hidden?: number
  /** Where the face is in `cover_url`, as fractions of that photo.
   *
   *  Without it a client can only show the middle of the picture, which on a
   *  group shot is somebody's shoulder. Optional: an older server omits it,
   *  and a face whose position was never recorded has none. */
  box?: { x: number; y: number; w: number; h: number } | null
}

export interface MemoryGroup {
  years: number
  label: string
  items: Photo[]
}

export interface DuplicateGroup {
  hash: string
  count: number
  keep_id: number
  items: Photo[]
}

export interface DuplicatesData {
  groups: DuplicateGroup[]
  group_count: number
  extra: number
  distance?: number  // similar-mode only: perceptual Hamming threshold used
  skipped?: number   // similar-mode only: over-large clusters left out for safety
}

export interface BriefingBill {
  type: 'card' | 'loan'; id: number; name: string; sub: string
  amount: number | null; due_fmt: string; days: number
}

export interface BriefingDue {
  module: string; kind: 'bill' | 'renewal' | 'reminder' | 'task'; payType?: 'card' | 'loan'
  id: number; title: string; sub: string; amount: number | null
  due_fmt: string; days: number; payable: boolean
}

export interface BriefingData {
  date: string
  safeToSpend: {
    hasIncome: boolean; remainingToday: number; allowanceToday: number; spentToday: number
    overBudget: boolean; ringPct: number; savingsTarget: number; monthlyBudget: number
    spentMonth: number; monthOver: number
  }
  spentToday: number; incomeMonth: number
  bills: BriefingBill[]; billsTotal: number; billsCount: number
  dues: BriefingDue[]; duesCount: number
  streak: { current: number; todayLogged: boolean }
  memory: { thumb_url: string; years: number; label: string } | null
}

/** A computer the app has run on. The app is portable, so "which machine is
 *  serving this?" is a real question — especially when two are running at once. */
export interface AppHost {
  id: number | null
  hostname: string
  platform: 'windows' | 'mac' | 'linux'
  os_name: string
  local_ip: string
  public_url: string
  app_version: string
  data_dir: string
  first_seen: string | null
  last_seen: string | null
  is_current: boolean
}

export interface HostReport {
  current: AppHost
  history: AppHost[]
  /** How many times the app has changed computers. */
  moves: number
}

export interface StorageSlice { files: number; bytes: number }

export interface StorageUsage {
  /** `partial` is chunked uploads still in flight. Optional because a
   *  server older than this build does not report it, and the settings
   *  screen must render against both. */
  modules: { gallery: StorageSlice; documents: StorageSlice; avatars: StorageSlice;
             partial?: StorageSlice }
  files: number
  bytes: number
}

export interface StorageReport {
  /** Always present: what the signed-in user is storing. */
  mine: StorageUsage
  /** Admin only — everyone's files, the database, and room left on the drive. */
  server: StorageUsage | null
  database: number | null
  disk: { free: number; total: number } | null
}

/** 'offline': a copy that has not reached its supplier for 60 days, so it
 *  cannot tell whether its licence still stands (licensing.OFFLINE). */
export type LicenceState = 'ok' | 'expiring' | 'grace' | 'expired' | 'revoked' | 'invalid' | 'missing' | 'suspended' | 'offline'

/** A licence this installation has issued to somebody else. */
export interface Licence {
  id: number
  key_id: string
  name: string
  email: string
  role: string
  note: string | null
  issued_on: string | null
  expires_on: string | null
  days_left: number | null
  /** Sold outright: no end date. expires_on and days_left are null when true. */
  perpetual?: boolean
  /** Sign-ins the household may have; 0 is unlimited. */
  seats?: number
  state: LicenceState
  revoked_at: string | null
  revoke_reason: string | null
  bundle_at: string | null
  created_at: string | null
  /** Their own web address, when you host them. */
  hostname: string | null
  url: string | null
  hosted: boolean
  suspended: boolean
  suspended_at: string | null
  suspend_reason: string | null
  /** What the customer's copy reported when it last checked in. Operational
   *  facts about the machine and the build — never anything about their data. */
  last_seen: string | null
  last_ip: string | null
  last_platform: string | null
  last_os: string | null
  last_version: string | null
  last_hostname: string | null
  checkins: number
  /** Activation lock (Option B): whether this key has been claimed by a machine. */
  activated: boolean
  activated_at: string | null
  /** Only returned when the licence is issued or extended. */
  token?: string
  /** Approved -> downloaded -> opened. step: 2 approved, 3 downloaded, 4 opened. */
  getting_started?: {
    step: number; opened: boolean
    approved_days: number | null; downloaded_days: number | null
    downloaded_at: string | null; download_platform: string | null; downloads: number
    opened_at: string | null; link_sent_at: string | null; link_sent_days: number | null
  }
  /** Whether their own web address answers, in Cloudflare's word. Absent = not known. */
  address?: { status: string; since: string | null; days: number | null }
  /** Only on the answer to approving a request. */
  emailed?: boolean
  download_link?: string
}

export interface LicenceList {
  licences: Licence[]
  live: number
  total: number
  public_key: string
  /** Whether this server can provision subdomains, and the domain they hang off. */
  hosting: { available: boolean; domain: string }
}

/** This installation's own licence, when it is a copy running under one. */
export interface LicenceStatus {
  licensed: boolean
  state: LicenceState
  reason: string | null
  name?: string
  email?: string
  key_id?: string
  expires_on?: string
  days_left?: number
  /** Sold outright — no expiry. expires_on and days_left are null when true. */
  perpetual?: boolean
  blocked?: boolean
  /** No longer sent. The server stopped returning what a licensed copy validates
   *  and where: shown in Settings it read as the app reporting on its owner, and
   *  it put the publisher's own domain on a customer's screen. Kept optional so an
   *  older cached build that still reads them does not break. */
  reports?: Record<string, string>
  reports_to?: string
}

/** Text the app read out of a document, and the fields it implies. */
export interface DocSuggestions {
  ready: boolean
  has_text: boolean
  reason?: string
  /** Only fields that are still empty on the record — never overwrites your typing. */
  fields: Partial<{ expiry_date: string; issue_date: string; doc_number: string }>
  amounts?: number[]
  dates?: string[]
  text?: string
  preview?: string
}

/** An album the library implies, offered before anything is created. */
export interface AlbumSuggestion {
  name: string
  label: string
  confidence: number
  span: string
  count: number
  photo_ids: number[]
  cover_id: number
  cover_url: string | null
  exists: boolean
}

export interface SearchHit {
  id: number
  title: string
  sub?: string
  when?: string | null
  amount?: number
  route: string
  thumb_url?: string
  /** "text" = the words were found; "looks" = it merely resembles the query. */
  matched?: string
  /** True when the words were found only inside a scan, not in the title. */
  inside?: boolean
  /** Where the words were found when it is not the title: "in the checklist", "label", "place"… */
  why?: string
}

export interface SearchGroup { kind: string; label: string; count: number; items: SearchHit[] }

export interface SearchResults {
  query: string
  groups: SearchGroup[]
  total: number
  understood: { modules?: string[]; year?: number; month?: number }
  /** Nothing matched every word, so these match most of them. */
  relaxed?: boolean
}

/** A message sent to everyone running a copy of the app. */
/** Who a message reached. `audience` also carries "licence:L-XXXX" for a message
 *  sent to one customer, which is why it is a plain string. */
export interface BroadcastRecipient {
  key_id: string
  name: string
}

export interface BroadcastItem {
  id: number
  title: string
  body: string
  url: string | null
  kind: 'news' | 'update' | 'urgent'
  audience: string
  app_version: string | null
  delivered_local: number
  created_at: string | null
  resend_of: number | null
  /** Id of the later message that replaced this one, if it was sent again. A
   *  superseded message can never finish delivering — copies are handed only the
   *  newest of a lineage — so it reports no outstanding recipients. */
  superseded_by: number | null
  /** How many licensed copies this message is addressed to. */
  targets: number
  collected: BroadcastRecipient[]
  waiting: BroadcastRecipient[]
}

/** GET /api/welcome: the three steps that finish a new copy (backend
 *  routers/welcome.py). Each "done" is read from records the app already
 *  keeps, so the screen has no list of its own. */
export interface WelcomeState {
  /** This account is the one that can do the steps: the owner of the copy. */
  mine: boolean
  /** Show the reminder in Profile: the owner's, until the steps are done. */
  show: boolean
  all_done: boolean
  /** First name, for the greeting. */
  name: string
  /** The kind of computer the copy runs on, in the copy tool's words. */
  platform: 'windows' | 'mac' | ''
  /** pending: the supplier's kept address is still being fetched on this
   *  copy's first start; coming: its name, once the supplier has said. */
  address: { done: boolean; url: string; host: string; pending?: boolean; coming?: string }
  /** Whether this copy can have a free <name>.<domain> address. */
  free: { available: boolean; domain: string }
  phone: { done: boolean; device: string; count: number }
  spare: { done: boolean; at: string | null; days: number | null }
}
