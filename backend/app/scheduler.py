"""Daily digest scheduler, and reminders that name an hour.

A single daemon thread wakes every minute and does two things: sends the daily
summary to any user whose configured time has arrived and who hasn't been sent to
today, and rings any reminder set for this minute. A plain thread rather than
APScheduler/cron: this is one job on a single-instance app, and it must not add an
operational dependency to something the user runs by double-clicking.

Because the server is a PC that may be off, `last_sent_on` is a DATE rather than a
timestamp — if the machine was asleep at the send time and wakes later the same
day, the digest still goes out once, late, instead of being skipped entirely.
`Reminder.notified_on` is a DATE for the same reason and works the same way.
"""
import threading
import time
from datetime import date, datetime

from sqlalchemy import or_

from . import ist
from . import alerts, backup, digest, mailer, push
from .routers import documents, gallery
from .config import settings
from .database import SessionLocal
from .models import NotificationPref, PushSubscription, Reminder, User

import logging
log = logging.getLogger(__name__)

CHECK_SECONDS = 60
_started = False


def _due_now(pref: NotificationPref, now: datetime) -> bool:
    if not pref.enabled:
        return False
    if pref.last_sent_on == now.date():
        return False  # already sent today
    target = now.replace(hour=int(pref.send_hour or 9), minute=int(pref.send_minute or 0),
                         second=0, microsecond=0)
    return now >= target


def run_once(now: datetime | None = None) -> dict:
    """One pass over all users. Returns a small summary (used by tests too)."""
    now = now or ist.now()
    summary = {"checked": 0, "sent": 0, "skipped_empty": 0, "no_devices": 0}
    db = SessionLocal()
    try:
        prefs = db.query(NotificationPref).filter(NotificationPref.enabled == 1).all()
        for pref in prefs:
            summary["checked"] += 1
            if not _due_now(pref, now):
                continue
            user = db.query(User).get(pref.user_id)
            if not user or user.status != "active":
                continue
            # No longer skipped when the user has no push device. push.notify()
            # writes the in-app copy before it tries a device, so the daily summary
            # waits in the bell for a phone that never registered for push — which
            # is every iPhone here — instead of the summary simply never running
            # for them. The `no_devices` count stays for the audit line.
            if not db.query(PushSubscription).filter(
                    PushSubscription.user_id == pref.user_id).count():
                summary["no_devices"] += 1

            payload = digest.build(db, pref.user_id, pref)
            # Nothing due is good news — don't interrupt anyone to say so, but do
            # mark the day as handled so we don't retry every minute.
            if not payload:
                pref.last_sent_on = now.date()
                db.commit()
                summary["skipped_empty"] += 1
                continue

            # notify() writes the in-app copy first, so the digest is waiting in the
            # bell even on a day the push itself never reaches the phone.
            push.notify(db, pref.user_id, payload["title"], payload["body"],
                        payload.get("url", "/"), kind="digest")
            # The same summary as a branded email, where mail is set up and the
            # user has an address. Best-effort and queued; the bell copy above is
            # what everyone gets regardless.
            if (user.email or "").strip() and mailer.is_configured(db):
                mailer.enqueue(
                    db, user.email,
                    payload["title"],
                    payload["body"],  # plain-text fallback
                    kind="digest",
                    html=mailer.alert_html(
                        db,
                        title="Your daily summary",
                        intro=f"{payload.get('headline') or 'Here is what is coming up'}.",
                        items=payload.get("items"),
                        accent="#0176D3", emoji="☀️"),
                )
            pref.last_sent_on = now.date()
            db.commit()
            summary["sent"] += 1
    finally:
        db.close()
    return summary


def run_reminders(now: datetime | None = None) -> dict:
    """Ring every reminder whose hour has come today.

    Separate from the digest on purpose. The digest is one message a day saying
    what is coming; this is the thing you asked to be told about at half past six,
    and being told about it at nine the next morning is not the same favour.

    Only TODAY's reminders. A reminder from three days ago whose hour passed while
    the machine was off does not ring now — it is already in the digest as overdue,
    and an alarm going off for something three days late reads as a fault. Within
    today the comparison is `now >= target`, not equality, so a PC that was asleep
    at 18:30 and woke at 21:00 still rings, once, late.
    """
    now = now or ist.now()
    today = now.date()
    summary = {"rang": 0}
    db = SessionLocal()
    try:
        # Either channel is reason enough to fire: a reminder that asked only for
        # an email must not be skipped because it did not also ask for a push.
        rows = db.query(Reminder).filter(
            Reminder.is_done == 0,
            or_(Reminder.notify_push == 1, Reminder.notify_email == 1),
            Reminder.due_time.isnot(None),
            Reminder.due_date == today,
        ).all()
        for r in rows:
            if r.notified_on == today:
                continue
            try:
                hh, mm = (int(x) for x in str(r.due_time).split(":")[:2])
            except (ValueError, IndexError):
                # Refused at the door by the router, so this is a row from before
                # that check or one edited in the database by hand. Marking it
                # handled stops the pass re-examining it every minute for ever.
                r.notified_on = today
                db.commit()
                continue
            if now < now.replace(hour=hh, minute=mm, second=0, microsecond=0):
                continue

            user = db.query(User).get(r.user_id)
            if not user or user.status != "active":
                continue

            when = digest.pretty_time(r.due_time)
            # The bell + push. notify() writes the in-app copy before attempting a
            # device, so the reminder is waiting in the bell even where push was
            # never permitted.
            if r.notify_push:
                push.notify(db, r.user_id, r.title or "Reminder",
                            alerts.reminder_body(when, r.recurrence), "/reminders", kind="reminder",
                            # Per reminder. See push.notify: one tag for every
                            # reminder makes two due at the same hour collapse
                            # into one on the phone.
                            tag=f"reminder-{r.id}")
            # And an email, if this reminder asked for one and mail is set up. The
            # `notify_email` flag was a dead control until now — stored and shown on
            # the form, acted on by nothing. Queued and best-effort, so a slow SMTP
            # never holds up the ring, and skipped silently where mail is not
            # configured (an end-user copy has no SMTP) rather than erroring.
            if r.notify_email and (user.email or "").strip() \
                    and mailer.is_configured(db):
                title = r.title or "Reminder"
                mailer.enqueue(
                    db, user.email,
                    f"Reminder: {title}",
                    f"{title} — due today at {when}.",  # plain-text fallback
                    kind="reminder",
                    html=_alert_email(db, chip="REMINDER", tone="remind", kicker="Reminder",
                                      headline=title, sub=alerts.reminder_body(f"today at {when}", r.recurrence),
                                      facts=[], url="/reminders", button="Open in SafeNest", today=today),
                )
            r.notified_on = today
            db.commit()
            summary["rang"] += 1
    finally:
        db.close()
    return summary


def _alert_email(db, *, chip, tone, kicker, headline, sub, facts, url, button, today,
                 paid_url: str = "", also=()) -> str:
    from .routers.branding import app_name
    from .weburl import public_url
    base = public_url(db)
    buttons = []
    if paid_url:
        buttons.append(("I've paid it", paid_url, True))
    if base:
        buttons.append((button, base + "/#" + url, not paid_url))
    return alerts.email_html(
        app=app_name(db), chip=chip, tone=tone, kicker=kicker,
        date_line=today.strftime("%A, %d %B %Y").replace(" 0", " "),
        headline=headline, sub=sub, facts=facts, buttons=buttons, also=list(also),
        footer="You get this because email alerts are on. Turn them off in "
               "Settings › Notifications.")


def _card_email(db, user, c, slot, cy, title, body, amount, today):
    """One card alert as an email, when the person has an address, mail is set
    up, and they have not switched bill emails off."""
    from .models import NotificationPref
    if not (user.email or "").strip() or not mailer.is_configured(db):
        return
    pref = db.query(NotificationPref).get(user.id)
    if pref is not None and pref.email_bills == 0:
        return
    from .weburl import public_url
    base = public_url(db)
    paid = ""
    if base:
        paid = f"{base}/api/public/card-paid?t={alerts.sign_paid(c.id, c.user_id, cy['period'])}"
    tone, words = alerts.card_status(int(cy["days_left"]))
    from .money import inr
    facts = [("Bill date", alerts._fmt(cy["last_bill"])), ("Pay by", alerts._fmt(cy["pay_by"]))]
    if c.credit_limit:
        facts.append(("Limit", inr(float(c.credit_limit))))
    html = _alert_email(db, chip=words.upper(), tone=tone, kicker="Card bill alert",
                        headline=inr(amount) if amount > 0 else title,
                        sub=f"{alerts.card_name(c)} · {body}" if amount > 0 else body,
                        facts=facts, url="/cards", button="Open in SafeNest", today=today,
                        paid_url=paid)
    mailer.enqueue(db, user.email, title, f"{title}. {body}", kind="card", html=html)


def run_card_alerts(now: datetime | None = None) -> dict:
    """Credit-card bill alerts, worked out from each card every day.

    money.card_alert_slots says what is due today (bill date, 3 and 1 days
    before due, due day at 9 and 7 pm, daily when late, nothing once paid).
    Each alert is sent once: the bell row it writes (kind ``card:<id>:<slot>``)
    is what marks it sent, so no new column and a restart never repeats one.
    Like reminders, an hour missed while the PC slept rings once, late, the
    same day.
    """
    from .models import CreditCard, Notification
    from .routers.cards import cycle_for
    from . import money
    now = now or ist.now()
    today = now.date()
    start = datetime(today.year, today.month, today.day)
    summary = {"sent": 0}
    db = SessionLocal()
    try:
        for c in db.query(CreditCard).all():
            cy = cycle_for(c, db, today)
            for slot, hour, text in money.card_alert_slots(cy, today):
                if now.hour < hour:
                    continue
                kind = f"card:{c.id}:{slot}"[:30]
                if db.query(Notification).filter(
                        Notification.user_id == c.user_id, Notification.kind == kind,
                        Notification.created_at >= start).first():
                    continue
                user = db.query(User).get(c.user_id)
                if not user or user.status != "active":
                    continue
                name = alerts.card_name(c)
                amount = float(c.statement_amount or 0)
                title, body = alerts.card_text(slot, name, amount, cy["pay_by"], cy["days_left"])
                push.notify(db, c.user_id, title, body, "/cards", kind=kind, tag=f"card-{c.id}")
                summary["sent"] += 1
                # And by email, for the alerts worth a message in the inbox:
                # the bill arriving, three days before, the day itself, and the
                # first day late. Not the 7 pm repeat or the daily late nag.
                if slot in ("bill", "d3", "d0") or (slot == "late" and cy["days_left"] == -1):
                    try:
                        _card_email(db, user, c, slot, cy, title, body, amount, today)
                    except Exception:
                        log.exception("card alert email for card %s failed", c.id)
    finally:
        db.close()
    return summary


#: Date of the last completed sweep, so the tick below costs one comparison
#: for the other 1439 minutes of the day.
_swept_on: date | None = None


def run_sweeps() -> None:
    """Once-a-day disk reclaim: expired bin, then abandoned upload parts.

    Date-based rather than interval-based, for the same reason the digest is
    (see the note at the top of this module): a PC that was asleep at the
    moment a timer would have fired still sweeps once when it wakes, late,
    instead of skipping the day entirely.
    """
    global _swept_on
    today = ist.today()
    if _swept_on == today:
        return
    db = SessionLocal()
    try:
        gallery.sweep_trash(db)
    finally:
        db.close()
    # Its own session, because the gallery sweep above deletes rows and a
    # failure there must not take the documents bin down with it — the two bins
    # are independent and a user with a problem in one still deserves the other
    # to be emptied.
    db = SessionLocal()
    try:
        documents.sweep_trash(db)
        documents.sweep_partials(db)
    finally:
        db.close()
    # Outside the session on purpose — it only touches the filesystem, and a
    # database fault above should not stop the disk being reclaimed.
    gallery.sweep_partials()
    _swept_on = today


def _loop() -> None:
    while True:
        # Two independent passes, each in its own try. A digest that throws must
        # not take the reminders down with it — they are the half someone is
        # sitting there waiting for.
        # Runs whether or not push is configured, like the reminders pass below:
        # the digest's in-app copy belongs in the bell even on an installation that
        # never set up VAPID. The push attempt inside notify() just no-ops there.
        try:
            run_once()
        except Exception as e:  # never let one bad pass kill the thread
            print(f"[digest] pass failed: {e}")
        try:
            run_reminders()
        except Exception as e:
            print(f"[reminders] pass failed: {e}")
        try:
            run_card_alerts()
        except Exception as e:
            print(f"[card-alerts] pass failed: {e}")
        # A daily backup to the internal disk. maybe_backup() is a cheap stat on
        # every tick and a real copy only once the newest snapshot is ~a day old,
        # so this costs nothing 1439 minutes out of 1440.
        try:
            backup.maybe_backup("daily")
        except Exception as e:
            print(f"[backup] pass failed: {e}")
        # Reclaim disk: empty the gallery bin past its retention, and delete
        # chunked uploads nobody came back for. Both were previously unbounded
        # — a binned photo and an abandoned .part file each sat on the drive
        # for ever, and the .part files did not even show up in the storage
        # screen. Paced to once a day like the backup above; this is the only
        # pass that DELETES a user's data, so it gets its own try and says out
        # loud what it removed.
        try:
            run_sweeps()
        except Exception as e:
            print(f"[sweep] pass failed: {e}")
        # First-page pictures for documents uploaded before they existed, a
        # dozen a minute so a large library never holds the computer up.
        try:
            db = SessionLocal()
            try:
                documents.backfill_thumbs(db)
            finally:
                db.close()
        except Exception as e:
            print(f"[doc-thumb] pass failed: {e}")
        # Publisher only: tell a customer whose own web address has been
        # unreachable for two days. Paces itself to once every six hours and
        # does nothing on a copy with no Cloudflare account behind it.
        try:
            from . import onboarding
            db = SessionLocal()
            try:
                onboarding.run_address_alerts(db)
            finally:
                db.close()
        except Exception as e:
            print(f"[onboarding] address pass failed: {e}")
        # Publisher only: is the public address answering? Every failure is
        # kept (sitewatch.py), so "the site was down this morning" has an
        # answer afterwards. Last in the loop: a check that times out takes
        # fifteen seconds, and the reminders above should not wait for it.
        try:
            from . import sitewatch
            db = SessionLocal()
            try:
                sitewatch.run(db)
            finally:
                db.close()
        except Exception as e:
            print(f"[sitewatch] pass failed: {e}")
        # Publisher only: the Growth jobs (growth.py): the follow-up email,
        # the reminders before the free time ends, and the email to the owner
        # when the website is down. After the check above, so that alert sees
        # the newest answer. Each job paces itself and does nothing while its
        # switch is off, and they all start off.
        try:
            from . import growth
            if settings.is_publisher:
                db = SessionLocal()
                try:
                    growth.run_passes(db)
                finally:
                    db.close()
        except Exception as e:
            print(f"[growth] pass failed: {e}")
        time.sleep(CHECK_SECONDS)


def start() -> None:
    """Start the background thread once.

    It now runs whether or not push is configured, which it did not before. A
    reminder set for half past six has to arrive at half past six on an
    installation with no VAPID keys too — push.notify() writes the in-app copy
    before it ever tries a device, so the bell is right even where the phone
    never rings. Gating the whole thread on push meant that on those
    installations the hour simply passed.
    """
    global _started
    if _started:
        return
    _started = True
    if not settings.push_enabled:
        print("[digest] push not configured — daily summaries off, "
              "timed reminders still appear in the app")
    threading.Thread(target=_loop, name="finmate-digest", daemon=True).start()
    print(f"[digest] scheduler running (checks every {CHECK_SECONDS}s)")
