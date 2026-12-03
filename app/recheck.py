"""Re-run the checks on reports that were judged by older code.

Findings are written once, when a report arrives, and then stored. That is the
right design - a report page has to load instantly and a 300-page PDF takes
seventeen seconds to read - but it means a deploy that fixes a rule does not
fix the reports that rule already got wrong. They keep showing yesterday's
answer until something re-reads the PDF.

So each report records the fingerprint of the code that judged it, and this
module re-checks anything stamped with an older one, a few at a time, in the
background. Two things it is careful about:

  * An acceptance is attached to a FINDING, not to a position in a list. Acks
    were stored as indexes, and when the findings change the indexes shift -
    so an automatic sweep would silently move somebody's tick from "CTV
    excluded from the CTR base" onto a real failure. They are re-mapped by
    what was accepted.
  * A sign-off is a person saying "I looked at this answer". It survives a
    re-check that changes nothing they would have cared about, and is reset
    when a failure appears that was not there when they signed.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .db import KnownLogo, Report, SessionLocal
from .version import rules_version

log = logging.getLogger("report-qa.recheck")

# A report re-reads in about half a second - 0.3s for a seven-page one, 1.1s
# for nineteen pages. The old pacing rested twenty seconds after four seconds
# of work, which turned a ten-minute job into two hours and meant a queue that
# never drained while builds were going out several times a day.
#
# So the rest is proportional to the work instead: never longer than the batch
# took, capped at ten seconds. That is still under a 50% duty cycle on a box
# that is also serving pages, and it drains twelve hundred reports in under
# twenty minutes.
BATCH = 10
MAX_REST_SECONDS = 20.0

# HOW HARD THE SWEEP IS ALLOWED TO LEAN ON THE BOX.
#
# Every batch is ten PDFs through pdftotext, and the rest between batches was
# "however long that batch took, capped at twenty seconds" - a rough half of
# the box for as long as the queue lasts. That is fine for the fifty reports a
# rule fix usually touches. It is not fine for eight hundred, which is what a
# change to the checking code queues, and on a small instance the difference
# between half a box and a third of one is the difference between a page that
# feels slow and a page that feels broken.
#
# So the rest is longer than the work when the queue is long. The sweep takes
# more wall-clock time and nobody is waiting on it - the reports it is
# correcting have already been on the board for hours.
REST_MULTIPLIER = 2.0
LONG_QUEUE = 200                 # more than this and it treads carefully
MAX_REST_LONG = 45.0

# ONE HEAVY JOB AT A TIME, ACROSS THE WHOLE SERVICE.
#
# There are two gunicorn workers and each used to start its own sweeper, so two
# streams of pdftotext ran against a box that also has to serve the board - and
# an order sync could be downloading 850 MB and parsing a couple of million
# rows beside them. Every one of those is defensible on its own; together they
# are why the dashboard sat there with three spinners going and then stopped
# responding. The claim below is a database row rather than a process flag,
# because a lock one worker holds means nothing to the other.
SWEEP_KEY = "sweep"
CLAIM_STALE_MINUTES = 4          # a claim not touched in this long is dead

# AND NOT WHILE SOMEBODY IS LOOKING AT THE BOARD.
#
# The order re-read is minutes of solid work in the web process, and it starts
# a minute after a deploy - which is to say, exactly when the person who
# deployed is reloading the page to see whether it worked. Waiting for a gap in
# the traffic costs nothing: the reports it corrects have been wrong for hours.
#
# Capped, because "quiet" may never come on a busy afternoon and the orders do
# have to be re-read eventually. At the cap it goes ahead anyway, niced.
QUIET_SECONDS = 25               # no real request for this long means go
QUIET_WAIT_MAX = 900             # but never hold off longer than this


def _key(f: dict) -> tuple:
    """What identifies a finding across a re-check.

    The code alone is too coarse - a report can carry four "Row CTR does not
    match" findings and accepting one must not accept the others. The title
    carries the specific row, so the pair is stable enough to re-map by and
    specific enough not to leak an acceptance onto something else.
    """
    return ((f.get("code") or ""), (f.get("title") or ""))


def remap_acks(old_findings: list, acked: list, new_findings: list) -> list[int]:
    """Indexes into the NEW findings for everything that was accepted before.

    A finding that no longer exists drops off, which is correct: the acceptance
    was about that finding, and it is gone.
    """
    old_findings = old_findings or []
    accepted = {_key(f) for i, f in enumerate(old_findings) if i in (acked or [])}
    if not accepted:
        return []
    out, used = [], set()
    for i, f in enumerate(new_findings or []):
        k = _key(f)
        if k in accepted and k not in used:
            used.add(k)
            out.append(i)
    return out


def _new_failures(old_findings: list, acked: list, new_findings: list) -> list[str]:
    """Failures on the new answer that were not on the old one, ignoring any
    the person had already accepted."""
    old = {_key(f) for f in (old_findings or [])}
    fresh = []
    for f in new_findings or []:
        if f.get("severity") != "fail":
            continue
        if _key(f) not in old:
            fresh.append(f.get("title") or f.get("code") or "")
    return fresh


def _orders_current(db: Session) -> bool:
    """Were the loaded orders produced by the import code running now?

    While they were not, the product check has nothing current to compare
    against and abstains. It was answering from the old data instead, and
    saying the same wrong thing about the same report over and over.
    """
    from .db import OrderSync
    from .version import map_stamp
    from .orders_s3 import is_order_sync
    row = db.scalars(select(OrderSync).where(OrderSync.state != "running",
                                             is_order_sync(OrderSync))
                     .order_by(OrderSync.id.desc()).limit(1)).first()
    if row is None or not row.ok:
        return True                    # nothing loaded: a different problem
    return (row.map_version or "") == map_stamp()


def sibling_for(db, client: str, period: str, market: str,
                is_lifetime: bool, exclude_id=None) -> dict:
    """The counterpart report, looked up from what is known rather than from a
    row - two of the callers run before the row exists."""
    from sqlalchemy import select as _select

    from .db import Report

    if not client or not period:
        return {}
    other = db.scalars(
        _select(Report).where(Report.client == client,
                              Report.period == period,
                              Report.market == (market or ""),
                              Report.is_lifetime.is_(not bool(is_lifetime)),
                              Report.id != (exclude_id or -1))
        .order_by(Report.id.desc()).limit(1)).first()
    if other is None:
        return {}
    return {"impressions": float(other.impressions or 0) or None,
            "clicks": float(other.clicks or 0) or None,
            "is_lifetime": bool(other.is_lifetime),
            "filename": other.filename or "",
            # WHETHER TODAY'S CODE HAS ACTUALLY READ IT.
            #
            # The comparison is between two stored numbers, and one of them
            # belongs to a report nobody has looked at since the reader was
            # fixed. McNutt's lifetime sat at 10 impressions and 2 clicks -
            # read off page nine by a parser that has since been corrected -
            # and the monthly was failed for printing 54,544 against it, three
            # builds running. The check abstains on a stale half now.
            "fresh": (other.rules_version or "") == rules_version(),
            "date_range": _printed_range(other.stored_path)}


def _printed_range(stored_path: str):
    """The date range printed on page one of a stored report, or None.

    The month-inside-the-campaign comparison needs to know the two reports are
    about the same campaign. Westmoreland Cultural Trust's November monthly
    (7578, order 56969) was failed against a lifetime printed Sep 2 to Sep 19 -
    a September TikTok campaign that happened to share the client and cycle.
    """
    if not stored_path:
        return None
    try:
        from pathlib import Path
        from .checks.parser import date_range, pdf_text
        path = Path(stored_path)
        if not path.is_file():
            return None
        return date_range(pdf_text(path, 1, 1))
    except Exception:                       # noqa: BLE001
        return None


def sibling_of(db, rep) -> dict:
    """The other report this client is getting in the same cycle.

    A monthly and a lifetime go out together, in the same folder, to the same
    person. If the month prints more impressions than the whole campaign, one
    of the two was pulled with the wrong range - and the person opening them
    will see it before we do.

    Returns {} when there is no counterpart, and a check that gets {} makes no
    comparison at all rather than inventing one.
    """
    return sibling_for(db, rep.client, rep.period, rep.market or "",
                       bool(rep.is_lifetime), exclude_id=rep.id)


def recheck(db: Session, rep: Report, *, manual: bool = False,
            _pair: bool = True) -> dict:
    """Re-read this report's PDF with today's rules. Returns what changed."""
    from .checks.rules import run_all
    from .cycle import cycle_for
    from .ingest import client_flight, flight_lines
    from .roster import (budgets_for, expected_any, expected_products,
                     expected_why, ordered_for, quiet_products,
                     cancelled_products)

    path = Path(rep.stored_path or "")
    if not path.exists():
        # Stamp it anyway. Without the stamp the sweeper picks it up forever,
        # and there is nothing on disk that a later pass could do better with.
        rep.rules_version = rules_version()
        db.commit()
        return {"ok": False, "reason": "the stored PDF is gone"}

    # THE OTHER HALF OF THE PAIR FIRST, IF NOBODY HAS READ IT LATELY.
    #
    # A monthly is compared against its lifetime, so re-reading the monthly
    # while the lifetime still carries numbers from an older parser corrects
    # the wrong one of the two. Pressing "Check this file again" on the report
    # you are looking at should just work, whichever of the pair that is.
    #
    # One level deep - the sibling is re-checked with _pair off, so this cannot
    # bounce back and forth between the two.
    if _pair:
        for other in db.scalars(select(Report).where(
                Report.client == rep.client, Report.period == rep.period,
                Report.market == (rep.market or ""),
                Report.is_lifetime.is_(not bool(rep.is_lifetime)),
                Report.id != rep.id)).all():
            if (other.rules_version or "") != rules_version():
                try:
                    recheck(db, other, _pair=False)
                except Exception:                            # noqa: BLE001
                    log.exception("sibling re-check failed for %s", other.id)

    # A REPORT WITH NO MARKET BELONGS TO NO PARTNER.
    #
    # It shows as "no market" on the board, sits under no card, and is in
    # nobody's cycle - eighty-six of them turned up at once on a single logo.
    # The market is stamped from the order line at ingest, and anything that
    # arrived before its client was on the order list, or whose name did not
    # match the way it does now, never got one. A re-check is the moment to
    # look again.
    if not rep.market:
        from .roster import attach_owners
        attach_owners(db, rep)

    # AND THE ORDERS IT IS ABOUT, WORKED OUT AGAIN.
    #
    # The same shape as the impressions bug further down: this wrote back
    # findings and left the ids exactly as the import first read them, so a fix
    # to the rule that decides which orders belong to a client never reached a
    # single stored report. A year in a campaign name was read as an order id -
    # "LMSD - Z90 Secret Contest 2026" filed under 2026, along with every other
    # campaign named after the year - and Z90's report came out carrying seven
    # orders, one of them Z90's and one of them Red Pony Marketing's. It was
    # paced against all seven, and still was after the rule was fixed.
    #
    # Before the lookups below, not after: they are what the ids are for.
    from .naming import canonical_name, rebuild_ids
    fresh = rebuild_ids(db, rep)
    if fresh and fresh != (rep.account_ids or ""):
        rep.account_ids = fresh
        rep.filename = canonical_name(rep)

    # A lifetime is measured against the campaign that ended, so its flight
    # stops at this cycle's lifetime window rather than at whatever else the
    # client still has running.
    flight = client_flight(db, rep.client, rep.account_ids,
                           cutoff=(cycle_for(rep.period).lifetime_cutoff
                                   if rep.is_lifetime and rep.period else None),
                           period=rep.period)
    exp = expected_products(db, rep.client, rep.account_ids, period=rep.period,
                            lifetime=bool(rep.is_lifetime), window=flight)
    ordered = ordered_for(db, rep.client, rep.account_ids, rep.period,
                          lifetime=bool(rep.is_lifetime), window=flight)
    why = expected_why(db, rep.client, rep.account_ids, period=rep.period,
                       lifetime=bool(rep.is_lifetime))
    any_of = expected_any(db, rep.client, rep.account_ids, period=rep.period)
    quiet = quiet_products(db, rep.client, rep.account_ids, period=rep.period,
                           lifetime=bool(rep.is_lifetime))
    budgets = budgets_for(db, rep.client, rep.account_ids, period=rep.period)
    orders_ok = _orders_current(db)
    # The corner of page one, and which other markets print the same mark.
    # Computed here rather than inside the checks because it takes a database
    # question, and a check is handed facts rather than going looking.
    from .checks.logo import header_logo_hash, is_generic
    # THE FINGERPRINT IS TAKEN ONCE, WHEN THE FILE ARRIVES.
    #
    # It shells out to pdftoppm - a fifth of a second of CPU - and re-taking it
    # on every re-check put that on top of every report in an 838-deep queue,
    # on a box that is also meant to be answering a five-second health check.
    # Render started mailing about failed health checks, and this was why.
    #
    # The file cannot have changed under a re-check: a replacement goes through
    # its own path and re-fingerprints there. So an existing hash is reused,
    # and only a report that has never had one pays for it.
    logo = rep.logo_hash or header_logo_hash(path)
    logo_bad = is_generic(db, logo)
    logo_seen = bool(db.scalar(select(func.count()).select_from(KnownLogo)))
    # A REPORT NOBODY IS JUDGING IS NOT JUDGED HERE EITHER.
    #
    # The upload path has always known about this: SEO is pulled outside
    # TapClicks and looks nothing like a Digital Marketing Report, so it is
    # stored with the checks not run rather than run and disbelieved. The
    # re-check did not know, and ran all thirty-six against it every time.
    #
    # It went unnoticed while the findings were hidden - the board prints
    # "Checks not run" on those rows whatever is stored behind it - and then
    # the sweep started reading signed-off work, every one of those findings
    # counted as new, and eighty SEO reports landed in Report review for a date
    # range an SEO report does not print.
    if rep.checks_skipped:
        from .checks.parser import quick_meta
        result = quick_meta(path, rep.filename)
        if str(path).lower().endswith(".pptx"):
            from .filekind import slide_count
            result["pages"] = slide_count(path)
    else:
      result = run_all(path, filename=rep.filename,
                       for_client=rep.client, expected_products=exp,
                       flight=flight,
                       flight_lines=flight_lines(db, rep.client, rep.account_ids),
                       # What the report row says it is - a person may have said
                       # so on the upload form, and that outranks the filename.
                       is_lifetime=bool(rep.is_lifetime),
                       period=rep.period, market=rep.market or "",
                       expected_why=why, expected_any=any_of,
                       quiet_products=quiet,
                       cancelled_products=cancelled_products(
                           db, rep.client, rep.account_ids),
                       logo_hash=logo, logo_generic=logo_bad,
                       logo_known=logo_seen, budgets=budgets, ordered=ordered,
                       orders_current=orders_ok,
                       is_seo=bool(getattr(rep, "is_seo", False)),
                       sibling=sibling_of(db, rep))

    was_sev = rep.severity
    old_findings, old_acked = list(rep.findings or []), list(rep.acked or [])

    rep.findings = result["findings"]
    rep.checks = result.get("checks") or []
    rep.severity = result["severity"]
    rep.products = ", ".join(result.get("products") or [])
    rep.acked = remap_acks(old_findings, old_acked, rep.findings)
    rep.rules_version = rules_version()
    rep.logo_hash = logo

    # THE NUMBERS THE REPORT *IS*, NOT ONLY THE ONES IT IS JUDGED BY.
    #
    # This wrote back findings, severity and products and left impressions and
    # clicks exactly as the import first read them - so a fix to the READER
    # never reached them, only a fix to a rule did. McNutt Site Services'
    # lifetime was stored at 10 impressions and 2 clicks by a parser that had
    # walked nine pages past the tiles; the parser was fixed, the lifetime
    # re-checked clean, and its stored numbers stayed at 10 and 2 forever.
    #
    # Which is worse than it sounds, because the monthly is judged against
    # them: "this month prints 54,544 against 10 on the lifetime" is a real
    # finding on a real report, made of a number nothing could correct.
    was_imps, was_clicks = rep.impressions, rep.clicks
    rep.impressions = result["impressions"]
    rep.clicks = result["clicks"]
    if result.get("pages"):
        rep.pages = result["pages"]

    # AND THE OTHER HALF OF THE PAIR HAS TO LOOK AGAIN.
    #
    # The month and the lifetime are compared against each other, and the sweep
    # has no idea which order it will reach them in. Fixing the lifetime's
    # numbers leaves the month still carrying a finding about the old ones
    # until something re-reads it, so this asks: the sibling is marked stale
    # and the sweep picks it up on its next pass.
    if (rep.impressions, rep.clicks) != (was_imps, was_clicks):
        sib = db.scalars(select(Report).where(
            Report.client == rep.client, Report.period == rep.period,
            Report.market == (rep.market or ""),
            Report.is_lifetime.is_(not bool(rep.is_lifetime)),
            Report.id != rep.id)).all()
        for other in sib:
            other.rules_version = ""

    # A NAME THAT WAS NEVER BUILT GETS BUILT NOW.
    #
    # Renaming only ever happened on the feed and on a replacement, so every
    # report uploaded by hand kept whatever it arrived as - and two of them
    # reached a partner's Dropbox folder as "Digital Marketing Report.pdf".
    # This is the same self-healing every other fix in here relies on: the
    # reports that already exist are put right the next time they are read.
    from .naming import canonical_name, ids_for_report
    ids = ids_for_report(db, rep)
    if ids and ids != (rep.account_ids or ""):
        rep.account_ids = ids
    built = canonical_name(rep)
    if built and built != rep.filename:
        rep.filename = built

    fresh = _new_failures(old_findings, old_acked, rep.findings)
    reset = False
    # THE PARTNER ALREADY HAS THIS FILE. A new failure on a report that has
    # been filed is not the same job as a new failure on one still being read:
    # the fix is to send it again. Marked so it can be found, because among
    # everything else waiting to be looked at it could not be.
    if fresh and (getattr(rep, "delivered_as", "")
                  or getattr(rep, "dbx_as", "")):
        rep.resend_at = dt.datetime.utcnow()
    elif rep.resend_at and rep.effective_severity != "fail":
        # AND IT COMES OFF WHEN THE REASON DOES. The mark is set by a failure
        # that appeared after the report went out; a later re-check that no
        # longer finds one has answered the question. Eighty SEO reports were
        # marked for resending by a rule that should never have run on them,
        # and without this they would have sat there after the rule was fixed.
        rep.resend_at = None
    if fresh and rep.review_state in ("reviewed", "waived"):
        # They signed off on a different answer. Saying so is the whole point;
        # leaving the sign-off would ship a report nobody has actually read.
        rep.review_state = "new"
        rep.reviewed_at = None
        # The name stays - somebody has to be told whose sign-off went - but it
        # is marked as pulled, so the row stops showing an initial beside a
        # report that is back to unreviewed.
        rep.signoff_cleared_at = dt.datetime.utcnow()
        reset = True
    db.commit()
    return {"ok": True, "was": was_sev, "now": rep.severity,
            "new_failures": fresh, "signoff_reset": reset,
            "acks_kept": len(rep.acked), "acks_before": len(old_acked)}


# ------------------------------------------------------------------ the sweep
_running = threading.Event()


def recent_periods(n: int) -> list[str]:
    """The cycles the automatic sweep covers.

    Old months are re-checked on demand, not on every deploy. A finding on a
    cycle that shipped in March is not in anybody's way, and re-reading four
    years of PDFs every time a rule changes is work nobody asked for.
    """
    from .cycle import pinned_period
    from .cycle import recent_periods as _recent
    out = _recent(max(n, 1))
    pin = pinned_period()
    if pin and pin not in out:
        out.append(pin)
    return out


def _stale_query(db: Session, periods: list[str] | None, group: str | None,
                 period: str | None, stale_only: bool = True,
                 skip_signed: bool = False, signed_only: bool = False,
                 logo: str | None = None, products: tuple | None = None):
    q = select(Report)
    if products:
        # ONLY THE REPORTS A CHECK CAN SAY ANYTHING ABOUT. A rule about the CTV
        # tile has nothing to say about a report with no CTV on it, and reading
        # twelve hundred PDFs to find the hundred it is about is the difference
        # between an answer this morning and an answer tomorrow.
        #
        # THE ORDER COUNTS AS WELL AS THE REPORT, and that is not belt and
        # braces - it is the whole thing working at all.
        #
        # A report's product list is what the detector made of it LAST TIME it
        # was read. The reports this scope is for are exactly the ones the
        # detector used to get wrong: a report whose CTV prints as OTT carried
        # no CTV product, nothing re-read it, and the stored list still says so.
        # Scoping on that alone skips precisely the reports the check was
        # written for, and comes back "nothing to read" in a second.
        #
        # The orders do not have that problem. They are re-imported whenever the
        # import code changes, so they say what the client bought today.
        from sqlalchemy import or_

        from .db import OrderLine

        like = [Report.products.ilike(f"%{p}%") for p in products]
        bought = select(OrderLine.client).where(
            or_(*[OrderLine.product.ilike(f"%{p}%") for p in products]))
        q = q.where(or_(*like, Report.client.in_(bought)))
    if stale_only:
        q = q.where(Report.rules_version != rules_version())
    if logo:
        # Marking a logo changes the answer for every report that carries it,
        # wherever it is and whoever has signed it off. That is a scope of its
        # own - not a partner, not a cycle.
        q = q.where(Report.logo_hash == logo)
    if skip_signed:
        # A REPORT SOMEBODY HAS SIGNED OFF IS NOT WHAT THE BUTTON IS FOR.
        #
        # Pressing Re-check on a partner with one report still pending said
        # "6 of 8" and worked through six that were already done. The button
        # means "bring this partner up to date", and a signed-off report is up
        # to date by definition - somebody read it and said so.
        #
        # The background sweep still covers them, which is how a rule change
        # reaches a signed-off report and pulls the sign-off if it finds a new
        # failure. This only narrows the button.
        q = q.where(Report.review_state.notin_(("reviewed", "waived")))
    if signed_only:
        # The deliberate pass before delivery: only the finished work, and only
        # where the code that judged it has since changed.
        q = q.where(Report.review_state.in_(("reviewed", "waived")))
    if period:
        q = q.where(Report.period == period)
    elif periods:
        q = q.where(Report.period.in_(periods))
    if group:
        from .board import market_names_for_group
        markets = market_names_for_group(db, group)
        q = q.where(Report.market.in_(markets or [group]))
    return q


def stale_count(db: Session, *, scoped: bool = False, group: str | None = None,
                period: str | None = None, stale_only: bool = True,
                skip_signed: bool = False, signed_only: bool = False,
                logo: str | None = None, products: tuple | None = None) -> int:
    from sqlalchemy import func
    periods = recent_periods(settings.recheck_periods) if scoped else None
    q = _stale_query(db, periods, group, period, stale_only, skip_signed,
                     signed_only, logo, products)
    return db.scalar(select(func.count()).select_from(q.subquery())) or 0


def _stale_batch(db: Session, limit: int, *, scoped: bool = True,
                 group: str | None = None, period: str | None = None,
                 stale_only: bool = True, after: int = 0,
                 skip_signed: bool = False,
                 signed_only: bool = False,
                 logo: str | None = None,
                 products: tuple | None = None) -> list[Report]:
    """Newest cycles first. The month somebody is working on is the one where a
    stale answer is actually in the way."""
    periods = recent_periods(settings.recheck_periods) if scoped else None
    q = _stale_query(db, periods, group, period, stale_only, skip_signed,
                     signed_only, logo, products)
    if after:
        q = q.where(Report.id > after)
    # Stale-only runs shrink their own queue, so newest-first is right. A run
    # over everything does not, so it walks the ids upward instead.
    order = (Report.id.asc(),) if not stale_only else (Report.period.desc(),
                                                       Report.id.desc())
    return list(db.scalars(q.order_by(*order).limit(limit)).all())


def sweep_once(db: Session, limit: int = BATCH, *, scoped: bool = True,
               group: str | None = None, period: str | None = None) -> int:
    """One batch of the automatic sweep.

    IT COVERS SIGNED-OFF REPORTS TOO, and that is a change of mind twice over.

    It used to. Then it stopped, because with a rule changing several times a
    day, re-reading finished work meant the queue never emptied and every pass
    that found a new failure pulled somebody's sign-off - the board kept
    un-reviewing itself. The signed-off ones were counted on the board instead,
    with a button to do them deliberately.

    That was the wrong half to leave out. Signed off is what has GONE TO THE
    PARTNER: a check added afterward - the CTV completion tile is the one that
    made this obvious - would never reach a single report a client is actually
    holding, which is the population where a wrong answer costs something. On a
    cycle of 1,222 reports with 1,206 signed off, the sweep was covering 16.

    What makes it bearable now is that a new failure on a delivered report has
    somewhere to go: it is marked for resending and shows as Report review,
    its own status, rather than dropping back into the pile of things waiting
    to be read. The queue is still bounded by the fingerprint - it only moves
    when the checking code does - and Mark all as current is there for a
    deploy that changed nothing.
    """
    done = 0
    for rep in _stale_batch(db, limit, scoped=scoped, group=group, period=period):
        try:
            out = recheck(db, rep)
            done += 1
            if out.get("ok") and (out["was"] != out["now"] or out["new_failures"]):
                log.info("rechecked %s %s: %s -> %s%s", rep.id, rep.client,
                         out["was"], out["now"],
                         " (sign-off reset)" if out["signoff_reset"] else "")
        except Exception as exc:                       # never let one PDF stop the sweep
            log.warning("recheck failed for report %s: %s", rep.id, exc)
            rep.rules_version = rules_version()        # do not retry it forever
            db.commit()
            done += 1
    return done


def _remap_orders_if_stale() -> None:
    """Re-read the order export when the code that interprets it has changed.

    Reports get this treatment already: a rule changes, the reports it judged
    are re-read. The order list needs the same and did not have it - the export
    is parsed into products once and only the products are kept, so a mapping
    fix left every loaded order carrying the old answer, and the ETag test
    meant the file was never read again to correct it.

    Best effort. No S3, no credentials, someone else already syncing - none of
    those are this thread's problem, and none of them should stop the report
    sweep that runs after it.
    """
    from .db import OrderSync
    from .version import map_stamp

    db = SessionLocal()
    try:
        from .orders_s3 import is_order_sync
        prev = db.scalars(select(OrderSync).where(OrderSync.state != "running",
                                                  is_order_sync(OrderSync))
                          .order_by(OrderSync.id.desc()).limit(1)).first()
        if prev is None or not prev.ok:
            return                        # nothing loaded, so nothing is stale
        if (prev.map_version or "") == map_stamp():
            return
        from .orders_s3 import begin_sync, sync as sync_orders
        claim = begin_sync(db, trigger="rules")
        if claim is None:
            return                        # the other worker has it
        log.info("re-reading the order export: the product mapping changed")
        rec = sync_orders(db, force=True, claim_id=claim.id, trigger="rules")
        log.info("order re-read: %s", getattr(rec, "message", ""))
        if getattr(rec, "ok", False):
            n = queue_stood_down(db)
            if n:
                log.info("queued %d report(s) whose product check stood down "
                         "for stale orders", n)
    except Exception as exc:              # noqa: BLE001
        log.warning("could not re-read the order export: %s", exc)
    finally:
        db.close()


def queue_stood_down(db: Session, stale_only: bool = False) -> int:
    """Queue every report whose product check abstained.

    A RE-READ FIXES THE ORDERS AND NOT THE REPORTS. Findings are stored, so a
    report that abstained while the orders were stale keeps saying so for ever
    - and _restamp_changed_clients does not cover it, because that only queues
    clients whose PRODUCTS moved. Susquehanna River Valley's did not: the
    mapping version changed, its products did not, and the missing Geo-Framing
    finding stayed unwritten through four builds that each fixed a different
    reason for it.

    ANY REASON, NOT JUST THE STALE-ORDERS ONE. The first version matched on
    the sentence skip_reason writes, which only exists on reports judged since
    that sentence did - and Susquehanna River Valley's answer is from 3
    September, so it carried a skipped product check with no reason recorded
    and was not queued. The report that this whole thing is about was the one
    the filter missed.

    A report whose product check did not run has no answer about its products.
    Reading it again costs one PDF and settles it, whichever of the reasons it
    was.
    """
    from .db import Report

    n = 0
    for rep in db.scalars(select(Report).where(Report.rules_version != "")).all():
        for c in (rep.checks or []):
            if (isinstance(c, dict) and c.get("key") == "check_products"
                    and c.get("state") == "skipped"
                    # stale_only: the ones skipped for out-of-date orders, or
                    # with no reason recorded - not SEO, not off the order list.
                    and (not stale_only or not c.get("why")
                         or "older import code" in c.get("why", ""))):
                rep.rules_version = ""    # the Run picks it up from here
                n += 1
                break
    if n:
        db.commit()
    return n


def _claim(db: Session, key: str) -> bool:
    """Take the one-at-a-time claim for background work, or say no.

    Held as a row so it means something to the other gunicorn worker, and
    stamped as it goes so a claim left behind by a killed process expires
    instead of blocking the sweep until somebody notices.
    """
    from .db import RecheckJob
    row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    now = dt.datetime.utcnow()
    if row is not None and row.state == "running":
        touched = row.updated_at or row.started_at or now
        if (now - touched).total_seconds() < CLAIM_STALE_MINUTES * 60:
            return False
    if row is None:
        row = RecheckJob(key=key)
        db.add(row)
    row.state = "running"
    row.started_at = row.updated_at = now
    row.note = ""
    db.commit()
    return True


def _release(db: Session, key: str) -> None:
    from .db import RecheckJob
    row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    if row is not None:
        row.state = "done"
        row.updated_at = dt.datetime.utcnow()
        db.commit()


def _wait_for_the_sync(db: Session) -> None:
    """Stand aside while the order export is being read.

    That job downloads the whole file and parses a couple of million rows. Two
    hundred pdftotext calls running beside it is how the box ends up with
    nothing left for the page somebody is actually looking at.
    """
    import time
    from .orders_s3 import running_sync
    waited = 0
    while running_sync(db) is not None and waited < 30 * 60:
        time.sleep(20)
        waited += 20


def _wait_for_a_quiet_box() -> None:
    """Hold off until nobody has asked this worker for a page in a while.

    The re-read starts a minute after a deploy, which is the same minute the
    person who deployed spends reloading the board - so the heaviest job in the
    service and the most impatient audience it has arrive together, every time.

    Only this worker's own traffic is visible from here. That is enough: the
    other one is answering pages instead of running this, and a box busy enough
    to matter is busy on both.
    """
    import time
    from .timing import quiet_for
    waited = 0
    while quiet_for() < QUIET_SECONDS and waited < QUIET_WAIT_MAX:
        time.sleep(5)
        waited += 5
    if waited:
        log.info("order re-read waited %ss for a gap in the traffic", waited)


def start_sweeper() -> None:
    """Re-read the order export if the import code has changed. That is all.

    THE AUTOMATIC REPORT SWEEP IS GONE, and it was asked for. A rule changing
    put every report on the board in a queue that ran for hours, on its own
    schedule, while the person who needed an answer this morning watched a
    number that was not moving. Re-checking is a thing you press now: Run
    against one check, or Run all, both on the Checks page, both saying how far
    through they are.

    The order re-read stays automatic, and it has to. The order list is parsed
    once and only the answer is kept, so a change to the import code leaves
    every loaded order carrying the old reading - and the product checks stand
    down entirely until it is re-read. Nobody would know to press that.

    A daemon thread rather than a scheduler: it has one job, it finishes, and
    it must not keep a worker alive at shutdown.
    """
    if _running.is_set():
        return
    _running.set()

    def run():
        import time
        from .proc import background
        # THE FIRST MINUTE AFTER A DEPLOY BELONGS TO WHOEVER IS LOOKING.
        #
        # Five seconds was not "letting the first requests through" - it was
        # letting the first request through and then starting an 850 MB
        # download and a two-million-row parse underneath the second one.
        # Render sends traffic the moment the container answers, so the people
        # who reload straight after a deploy are exactly the ones who land in
        # it, and the site takes minutes to come up for them.
        time.sleep(60)
        # WHATEVER HAPPENS, THE FLAG COMES OFF. It is one flag saying "this is
        # already going", and a throw below - the order re-read is an 850 MB
        # download and the heaviest thing in this file - used to leave it set
        # with nothing behind it. That worker then declined to start another
        # one ever again, quietly, for the life of the process.
        try:
            # INSIDE background(). Every other heavy thing this service does
            # marks itself so a page load outranks it, and the single heaviest
            # one was running at full priority in the web process right after
            # every deploy that touches the order code.
            _wait_for_a_quiet_box()
            with background():
                _remap_orders_if_stale()
        except Exception as exc:                                 # noqa: BLE001
            log.warning("order re-read stopped: %s", exc)
        finally:
            _running.clear()

    threading.Thread(target=run, name="order-remap", daemon=True).start()


# ------------------------------------------------------ re-check on demand
def job_row(db: Session, key: str):
    from .db import RecheckJob
    return db.scalar(select(RecheckJob).where(RecheckJob.key == key))


def running_jobs(db: Session) -> dict[str, dict]:
    """Every re-check currently going, readable from either worker.

    Held in process memory this was invisible to the other gunicorn worker, so
    pressing the button and landing on the wrong one showed no job at all.
    """
    from .db import RecheckJob
    out = {}
    dead = False
    for j in db.scalars(select(RecheckJob).where(RecheckJob.state == "running")).all():
        if j.key == SWEEP_KEY:
            continue          # the background sweep is not a job somebody started
        # A JOB WHOSE PROCESS IS GONE IS NOT STILL RUNNING.
        #
        # The work happens in a thread, and a deploy takes the thread with it -
        # so the row said "running" and the card sat at "52 of 93" for an hour
        # with a spinner on it, which reads as the tool being stuck rather than
        # as the job having been killed mid-way. Anything untouched for four
        # minutes is closed out here, and the count stops lying.
        touched = j.updated_at or j.started_at or dt.datetime.utcnow()
        if (dt.datetime.utcnow() - touched).total_seconds() > CLAIM_STALE_MINUTES * 60:
            j.state = "stopped"
            j.note = (f"Stopped after {j.done} of {j.total or '?'} - the process "
                      f"running it went away, usually a deploy. Press the button "
                      f"again to pick up where it left off.")[:255]
            dead = True
            continue
        out[j.key] = {"group": j.partner_group, "period": j.period,
                      "done": j.done, "total": j.total, "changed": j.changed,
                      "stalled": j.stalled, "note": j.note}
    if dead:
        try:
            db.commit()
        except Exception:                    # noqa: BLE001
            db.rollback()
    return out


def _touch(db: Session, key: str, **fields) -> None:
    from .db import RecheckJob
    row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    if row is None:
        return
    for k, v in fields.items():
        setattr(row, k, v)
    row.updated_at = dt.datetime.utcnow()
    db.commit()


def start_job(db: Session, key: str, *, group: str | None = None,
              period: str | None = None, stale_only: bool = True,
              skip_signed: bool = False, signed_only: bool = False,
              logo: str | None = None, products: tuple | None = None,
              note: str = "", count_for: str = "") -> dict:
    """Re-check a partner, or a whole cycle, now.

    The sweep gets to everything eventually; this is for when eventually is not
    soon enough - after a fix has gone out and somebody wants that partner's
    board right rather than right in twenty minutes.
    """
    from .db import RecheckJob

    row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    if row is not None and row.state == "running" and not row.stalled:
        return {"done": row.done, "total": row.total}
    if row is None:
        row = RecheckJob(key=key)
        db.add(row)
    row.partner_group = group or ""
    row.period = period or ""
    row.state = "running"
    row.total = stale_count(db, group=group, period=period,
                            stale_only=stale_only, skip_signed=skip_signed,
                            signed_only=signed_only, logo=logo,
                            products=products)
    row.done = row.changed = 0
    row.note = note or ""
    row.started_at = row.updated_at = dt.datetime.utcnow()
    db.commit()
    total = row.total

    def run():
        from .proc import background
        own = SessionLocal()
        after = 0
        done = changed = 0
        try:
          with background():           # a button press still yields to a page
            _wait_for_the_sync(own)
            while True:
                batch = _stale_batch(own, BATCH, scoped=False, group=group,
                                     period=period, stale_only=stale_only,
                                     after=0 if stale_only else after,
                                     skip_signed=skip_signed,
                                     signed_only=signed_only, logo=logo,
                                     products=products)
                if not batch:
                    break
                # ASKED TO STOP. A run over the whole cycle is twelve hundred
                # PDFs, and until this it could only be waited out - the button
                # that stopped it was the one that also marked every report
                # current without reading it, which is a different thing and
                # not always what was wanted.
                if _asked_to_stop(own, key):
                    _touch(own, key, state="stopped", done=done,
                           changed=changed)
                    return
                if not stale_only:
                    after = max(r.id for r in batch)
                for rep in batch:
                    was = rep.severity
                    try:
                        out = recheck(own, rep)
                    except Exception as exc:                     # noqa: BLE001
                        log.warning("recheck failed for %s: %s", rep.id, exc)
                        rep.rules_version = rules_version()
                        own.commit()
                        out = {"ok": False}
                    done += 1
                    if not out.get("ok"):
                        pass
                    elif count_for:
                        # WHAT THE RUN WAS FOR. A severity that moved is the
                        # wrong thing to count here: a report already failing
                        # for something else picks up this finding and stays
                        # failing, so "339 read, 1 changed" was true and said
                        # nothing about the 64 reports the check had flagged.
                        if any(f.get("check") == count_for
                               for f in (rep.open_findings or [])):
                            changed += 1
                    elif out.get("now") != was or out.get("new_failures"):
                        # A run over everything: the answer moved, whether or
                        # not the severity did.
                        changed += 1
                    # Written every report, not every batch: a job that stops
                    # halfway has to be able to say where it got to.
                    _touch(own, key, done=done, changed=changed)
            _touch(own, key, state="done", done=done, changed=changed,
                   note=note)
        except Exception as exc:                                 # noqa: BLE001
            log.warning("recheck job %s stopped: %s", key, exc)
            try:
                _touch(own, key, state="failed", note=f"{type(exc).__name__}: {exc}"[:255])
            except Exception:                                    # noqa: BLE001
                pass
        finally:
            own.close()

    threading.Thread(target=run, name=f"recheck-{key}", daemon=True).start()
    return {"done": 0, "total": total}


def _asked_to_stop(db: Session, key: str) -> bool:
    """Did somebody press Stop while this was running?"""
    from .db import RecheckJob

    try:
        db.expire_all()
        row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    except Exception:                                            # noqa: BLE001
        return False
    return bool(row is not None and row.state != "running")


def stop_job(db: Session, key: str) -> bool:
    """Ask a running job to stop. It stops at the end of its current batch."""
    from .db import RecheckJob

    row = db.scalar(select(RecheckJob).where(RecheckJob.key == key))
    if row is None or row.state != "running":
        return False
    row.state = "stopping"
    row.updated_at = dt.datetime.utcnow()
    db.commit()
    return True


ALL_KEY = "all"


def check_jobs(db: Session, period: str) -> dict:
    """{check name: how its last Run went} for this cycle.

    NOT ONLY THE ONES STILL GOING. A run over a check nobody's reports match
    finishes before the page comes back, so the button simply reappeared and
    nothing on screen said it had run at all - which is indistinguishable from
    the button not working, and that is how it was read.
    """
    from .db import RecheckJob

    out: dict = {}
    rows = db.scalars(select(RecheckJob).where(
        RecheckJob.key.like(f"check:%:{period}"))).all()
    for j in rows:
        name = j.key.split(":")[1]
        out[name] = {"state": "stopped" if j.stalled else j.state,
                     "done": j.done or 0, "total": j.total or 0,
                     "changed": j.changed or 0}
    return out


def skip_the_sweep(db: Session, *, period: str | None = None,
                   who: str = "") -> int:
    """Mark everything stale as current WITHOUT re-reading it. Returns how many.

    A deploy that changes how a report is judged has to reach the reports it
    already judged, which is what the sweep is for. A deploy that does not -
    and most do not - queues the same eight hundred PDFs for an afternoon of
    pdftotext that cannot change a single answer.

    The fingerprint cannot tell the two apart on its own; it is a hash, and it
    moves when the FORMULA changes as readily as when a rule does. Build 178
    changed the formula itself, so eight hundred and seventy-two reports were
    read again to arrive at exactly what they already said.

    So there is a way to say "not this one". It is deliberately a person's
    decision and it is recorded: if the deploy did change a rule, this skips
    corrections that were owed, and the next deploy that touches the rules
    queues them again anyway.
    """
    q = _stale_query(db, None, None, period, stale_only=True)
    n = 0
    for rep in db.scalars(q).all():
        rep.rules_version = rules_version()
        n += 1
    if n:
        db.commit()
        log.info("sweep skipped by %s: %d reports stamped current",
                 who or "somebody", n)
    # And stop the one that is running, or it carries on underneath the answer.
    try:
        _release(db, SWEEP_KEY)
    except Exception:                                        # noqa: BLE001
        db.rollback()
    return n
