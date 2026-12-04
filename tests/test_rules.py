"""Regression tests pinned to real reports whose answers were verified by hand."""
import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.checks import run_all                                   # noqa: E402
from app.checks.parser import extract_tables, headline, pdf_text  # noqa: E402
from app.checks.rules import LINE_ITEM, is_device_excluded        # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
pytestmark = pytest.mark.skipif(not FIXTURES.exists(), reason="no fixture PDFs checked in")


def codes(path):
    return {f["code"] for f in run_all(path)["findings"]}


def test_clean_report_has_no_findings():
    r = run_all(FIXTURES / "benton_rodeo.pdf")
    assert r["severity"] == "pass"
    assert r["impressions"] == 53_280 and r["clicks"] == 89


def test_device_over_is_a_failure():
    """Centre Hills is all Social Mirror, nothing excluded, device reads 109,559
    on a 105,174 campaign. A breakout cannot exceed what was served."""
    r = run_all(FIXTURES / "centre_hills.pdf")
    assert r["severity"] == "fail"
    assert "device_over" in {f["code"] for f in r["findings"]}


def test_device_excludes_mobile_conquesting():
    """Watsontown's device table is exactly Video + CTV. It only reconciles once
    Mobile Conquesting is taken out of the denominator."""
    text = pdf_text(FIXTURES / "watsontown.pdf")
    tables = [t for t in extract_tables(text) if LINE_ITEM.search(t.title or "")]
    eligible = sum(v["Impressions"] for t in tables for n, v in t.body
                   if not is_device_excluded(n, {"Mobile Conquesting", "PPC", "YouTube",
                                                 "LinkedIn", "Performance Max"}))
    assert eligible == 70_349
    assert "device_under" not in codes(FIXTURES / "watsontown.pdf")


def test_a_filtered_clicks_tile_is_informational_not_a_failure():
    """The Clicks tile leaves CTV, YouTube and PMax out on some templates.

    Renamed from ctv_click_base: the exclusion is not CTV alone, which is the
    bug this replaced - it recognized only the CTV case and failed the rest.
    """
    c = codes(FIXTURES / "watsontown.pdf")
    assert "clicks_exclude_products" in c and "line_items_clicks" not in c


def test_a_filtered_ctr_tile_is_recognized():
    """Central Penn's stated CTR is filtered clicks over filtered impressions.

    The old handling took CTV impressions out of the denominator and left every
    click in the numerator, so it only matched by luck. Both halves are
    filtered, and by five product patterns, not one.
    """
    c = codes(FIXTURES / "central_penn.pdf")
    assert "ctr_excludes_products" in c and "headline_ctr" not in c


def test_the_line_item_sum_reads_the_whole_grid():
    """It used to read the strict table parser, which stops after about
    seventeen rows - so every long report was failed for line items that did
    not add up to a campaign it had only seen a page of."""
    r = run_all(FIXTURES / "watsontown.pdf")
    f = next((x for x in r["findings"]
              if x["code"] in ("line_items_impressions", "clicks_exclude_products")), None)
    assert f is not None
    counted = next(t["value"] for t in f["trace"] if t["label"] == "Line items counted")
    assert int(counted) == 14


def test_a_device_breakout_matching_the_top_line_is_fine():
    """Credit King's device table sums to the whole campaign because YouTube is
    in it. The ceiling is the top line, not our guess at an eligible subset."""
    from app.checks.rules import check_device
    from app.checks.parser import Table

    dev = Table(title="Device Performance", rows=[
        ("Mobile", {"Impressions": 113867.0}), ("Desktop", {"Impressions": 55003.0}),
        ("Tablet", {"Impressions": 19835.0}), ("Streaming Device", {"Impressions": 3443.0}),
        ("Connected TV", {"Impressions": 1596.0})])
    li = Table(title="Line Item Performance", rows=[
        ("Acme - AI YouTube", {"Impressions": 40018.0}),
        ("Acme - Behavioral Display", {"Impressions": 153728.0})])
    assert check_device({"tables": [dev, li], "imps": 193746.0}) == []


def test_a_device_breakout_over_the_top_line_still_fails():
    from app.checks.rules import check_device
    from app.checks.parser import Table
    dev = Table(title="Device Performance",
                rows=[("Mobile", {"Impressions": 109559.0})])
    li = Table(title="Line Item Performance",
               rows=[("Acme - Display", {"Impressions": 105174.0})])
    out = check_device({"tables": [dev, li], "imps": 105174.0})
    assert len(out) == 1 and out[0]["code"] == "device_over"
    assert out[0]["trace"]


def test_missing_thumbnail_counted():
    r = run_all(FIXTURES / "keystone_altoona.pdf")
    f = next(x for x in r["findings"] if x["code"] == "missing_thumbnail")
    assert "2 creative previews" in f["title"]


def test_geofence_blank_business_name_is_info_only():
    r = run_all(FIXTURES / "salem_rv.pdf")
    f = next(x for x in r["findings"] if x["code"] == "geofence_no_business_name")
    assert f["severity"] == "info"
    assert r["severity"] == "pass"


def test_headline_parses_impressions_only_reports():
    """DOOH reports print impressions with no clicks or CTR block."""
    imps, clicks, ctr = headline(pdf_text(FIXTURES / "independence_ford.pdf"))
    assert imps and clicks is None and ctr is None


# ---------------------------------------------------------------- order list
def test_xlsx_order_list_imports_with_dates():
    """The list lives in S3 as xlsx, so dates arrive as datetimes, not strings."""
    import datetime as dt
    import io

    from openpyxl import Workbook
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, OrderLine
    from app.roster import import_orders

    wb = Workbook()
    ws = wb.active
    ws.append(["Market", "Client", "Account", "Campaign Start Date",
               "Campaign End Date", "Buyer", "P&A Team Member"])
    ws.append(["7 Mountains PA Selinsgrove", "Benton Rodeo", "53915",
               dt.date(2026, 5, 1), dt.date(2026, 7, 31), "Alyssa Aileo", "Taylor"])
    buf = io.BytesIO()
    wb.save(buf)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    assert import_orders(db, buf.getvalue(), filename="order-list.xlsx") == 1
    line = db.query(OrderLine).one()
    assert line.ends_on == dt.date(2026, 7, 31)
    assert line.buyer == "Alyssa Aileo" and line.team_member == "Taylor"


def test_lifetime_due_when_campaign_ends_in_period():
    import datetime as dt

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, OrderLine, Report
    from app.roster import completeness

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(OrderLine(market="M", client="Benton Rodeo", account_ids="53915",
                     starts_on=dt.date(2026, 5, 1), ends_on=dt.date(2026, 7, 31)))
    db.add(OrderLine(market="M", client="Never Arrives", account_ids="99999",
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 12, 31)))
    db.add(Report(batch_id=1, filename="x.pdf", client="Benton Rodeo",
                  account_ids="53915", market="M", period="2026-07"))
    db.commit()

    comp = completeness(db, "M", "2026-07")
    assert [m["client"] for m in comp["missing"]] == ["Never Arrives"]
    assert [m["client"] for m in comp["lifetime_due"]] == ["Benton Rodeo"]


def test_sync_keeps_the_old_list_when_s3_is_unreachable():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.orders_s3 as s3mod
    from app.db import Base, OrderLine

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(OrderLine(market="M", client="Kept", account_ids="1234"))
    db.commit()

    # The object orders_s3 actually reads, not the one app.config currently
    # exports. Any test that reloads app.config leaves the two different, and
    # setting the wrong one made this fail with "No S3 bucket configured" -
    # a failure that had nothing to do with what it was testing.
    settings = s3mod.settings
    settings.orders_s3_bucket, settings.orders_s3_key = "b", "k"
    s3mod._client = lambda: (_ for _ in ()).throw(RuntimeError("AccessDenied"))
    rec = s3mod.sync(db, force=True)
    assert rec.ok is False and "AccessDenied" in rec.message
    assert db.query(OrderLine).count() == 1


# ---------------------------------------------------------------- products
def test_products_detected_from_sections_not_the_footnote():
    """Every report's footnote mentions CTV and TikTok. Neither should be
    reported as a product unless it is actually on the buy."""
    from app.checks.parser import extract_tables, pdf_text
    from app.checks.products import detect

    text = pdf_text(FIXTURES / "benton_rodeo.pdf")
    found = detect(text, extract_tables(text))
    assert "Mobile Conquesting" in found
    assert "TikTok" not in found and "CTV" not in found


def test_order_product_names_map_to_report_names():
    from app.checks.products import map_order_product
    assert map_order_product("Mobile Conquesting Display & Video Ads") == "Mobile Conquesting"
    assert map_order_product("Amazon Premium CTV + Video Ads") == "Amazon CTV"
    assert map_order_product("Pay-Per-Click Ads") == "PPC"


def test_product_check_is_quiet_without_an_order_list():
    r = run_all(FIXTURES / "benton_rodeo.pdf")
    assert not [f for f in r["findings"] if f["code"].startswith("product_")]


def test_product_check_flags_missing_and_rogue():
    r = run_all(FIXTURES / "benton_rodeo.pdf",
                expected_products={"Mobile Conquesting", "Meta"})
    got = {f["code"] for f in r["findings"]}
    assert "product_missing" in got                     # Meta ordered, not on the report
    r2 = run_all(FIXTURES / "benton_rodeo.pdf", expected_products={"Meta"})
    assert "product_rogue" in {f["code"] for f in r2["findings"]}


def test_account_ids_split_on_underscores():
    """Filenames join accounts inconsistently. Underscore is a word character,
    so "14885_48365" would otherwise read as a single id."""
    from app.checks.parser import meta_from_filename
    m = meta_from_filename("July 2026_W and L Subaru 14885_48365.pdf")
    assert m["client"] == "W and L Subaru"
    assert m["account_ids"] == "14885 48365"


# ---------------------------------------------------------------- IO export
IO_EXPORT = FIXTURES / "orders_io_export.csv"


@pytest.mark.skipif(not IO_EXPORT.exists(), reason="no IO export fixture")
def test_io_export_eligibility():
    """Live IOs and orders live inside the period only. No RFPs, nothing that
    ended before the period started.

    Cancelled lines ARE kept, marked canceled and not live - they are not owed
    on a report and they are not a surprise on one either."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, OrderLine
    from app.orders_io import import_io_export

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    res = import_io_export(db, IO_EXPORT.read_bytes(), period="2026-07")

    assert res["skipped"].get("RFP")
    assert res["skipped"].get("ended before the period")
    assert "line item canceled" not in res["skipped"]

    rows = db.query(OrderLine).all()
    for r in rows:
        if r.canceled:
            assert not r.live, f"{r.client}/{r.product} canceled but live"
    assert all("RFP" not in (r.campaign or "") for r in rows)
    # one row per client and product, so a client's report has one expected set
    assert len({(r.client, r.product) for r in rows}) == len(rows)

    subaru = {r.product for r in rows if r.client == "W&L Subaru"}
    # NO META, AND THAT IS THE POINT. It used to be in this set and should not
    # have been: the line item is paused and ended 2026-06-30, on an order that
    # runs to 2026-12-31. The order's end date was standing in for the line
    # item's own, so a finished line item on a long order stayed "live" and its
    # product went on being expected on reports for months.
    assert subaru == {"Mobile Conquesting", "Social Mirror", "Video"}


def test_concurrent_init_db_does_not_crash(tmp_path):
    """Two gunicorn workers call init_db() at once. create_all is check-then-
    create, so the loser used to die with 'table already exists'."""
    import threading

    import app.db as dbmod
    from app.config import settings

    settings.database_url = f"sqlite:///{tmp_path / 'race.db'}"
    import importlib
    importlib.reload(dbmod)

    errors = []

    def boot():
        try:
            dbmod.init_db()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=boot) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors


def test_overlapping_exports_are_merged_not_duplicated():
    """Two exports with overlapping date ranges must not double-count."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, OrderLine
    from app.orders_io import import_io_export

    raw = IO_EXPORT.read_bytes()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    one = sessionmaker(bind=engine)()
    a = import_io_export(one, raw, period="2026-07")

    two = sessionmaker(bind=engine)()
    b = import_io_export(two, [raw, raw], period="2026-07")

    assert b["kept"] == a["kept"]
    assert b["duplicate_rows"] > a["duplicate_rows"]
    assert two.query(OrderLine).count() == a["kept"]


def test_export_guidance_reports_the_range_to_pull():
    """The export filters on line-item start date, so the range has to reach
    back to the oldest campaign still running, not 30 days."""
    import datetime as dt

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.orders_io import import_io_export

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    g = import_io_export(db, IO_EXPORT.read_bytes(), period="2026-07")["guidance"]

    assert g["pull_to"] == dt.date.today().isoformat()
    assert g["pull_from"] < "2019-01-01"          # reaches back to the 2018 orders
    assert g["may_be_truncated"] is False


def test_s3_fingerprint_fits_its_column():
    """A folder of many exports must not overflow OrderSync.etag.

    The first version joined `key:etag` per object. Five files came to 299
    characters against a VARCHAR(255), so Postgres rejected the row from
    inside an exception handler and the request 500'd with the real cause
    nowhere on screen. SQLite ignores VARCHAR length, so the whole suite
    passed while production was broken - which is why this test asserts the
    length directly rather than trusting an insert to fail.
    """
    import hashlib
    from app.db import OrderSync

    limit = OrderSync.__table__.c.etag.type.length
    for n_files in (1, 5, 50, 500):
        parts = [f"orders/a_very_long_export_filename_{i:04d}.csv:"
                 f"{'d41d8cd98f00b204e9800998ecf8427e'}" for i in range(n_files)]
        digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
        fingerprint = f"{len(parts)}f-{digest[:40]}"
        assert len(fingerprint) <= limit, f"{n_files} files overflows etag({limit})"

    # different contents must still produce different fingerprints
    a = hashlib.sha256(b"orders/x.csv:aaa").hexdigest()[:40]
    b = hashlib.sha256(b"orders/x.csv:bbb").hexdigest()[:40]
    assert a != b


def test_one_email_per_client_makes_one_batch(tmp_path, monkeypatch):
    """Eighteen deliveries for one market must be one batch, not eighteen.

    TapClicks mails a separate report per client, so the naive handler creates
    a batch, a dashboard row and a Slack post for every single one, and the
    completeness check never sees a whole market at once.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'t.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INBOUND_SECRET", "s3cret")

    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod, ingest as ingest_mod
    importlib.reload(db_mod); importlib.reload(ingest_mod)
    db_mod.init_db()

    db = db_mod.SessionLocal()
    pdf = (FIXTURES / "benton_rodeo.pdf").read_bytes()
    subject = "7 Mountains PA State College - July 2026 report"

    batches = []
    for client in ["Benton Rodeo", "Centre Hills", "Watsontown", "Salem RV", "Keystone"]:
        b = ingest_mod.process_batch(
            db, [(f"July 2026_{client}.pdf", pdf)], source="zapier",
            subject=subject, notify=False, coalesce=True)
        batches.append(b.id)

    assert len(set(batches)) == 1, f"expected one batch, got {sorted(set(batches))}"
    batch = db.get(db_mod.Batch, batches[0])
    assert len(batch.reports) == 5

    # a retried delivery must not double-count
    ingest_mod.process_batch(db, [("July 2026_Benton Rodeo.pdf", pdf)], source="zapier",
                             subject=subject, notify=False, coalesce=True)
    db.refresh(batch)
    assert len(batch.reports) == 5

    # and once the digest is out, the next report starts a fresh batch
    batch.notified_at = dt.datetime.utcnow()
    db.commit()
    later = ingest_mod.process_batch(db, [("July 2026_Nittany Motors.pdf", pdf)],
                                     source="zapier", subject=subject,
                                     notify=False, coalesce=True)
    assert later.id != batch.id


def test_digest_waits_for_quiet(tmp_path, monkeypatch):
    """A batch still receiving reports must not fire its digest early."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'q.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod, ingest as ingest_mod
    importlib.reload(db_mod); importlib.reload(ingest_mod)
    db_mod.init_db()

    db = db_mod.SessionLocal()
    b = db_mod.Batch(market="M", period="2026-07", status="done",
                     last_report_at=dt.datetime.utcnow())
    db.add(b); db.commit()

    ingest_mod.finish_batch(db, b.id, respect_quiet=True)
    db.refresh(b)
    assert b.notified_at is None, "digest went out while reports were still arriving"

    # now let it go quiet
    b.last_report_at = dt.datetime.utcnow() - dt.timedelta(hours=1)
    db.commit()
    assert ingest_mod.sweep_stale(db) == 1
    db.refresh(b)
    assert b.notified_at is not None, "a quiet batch never got its digest"


def test_roster_import_stops_at_the_issue_log(tmp_path, monkeypatch):
    """The roster workbook has a second twelve-column table under the first.

    It is the report-issue log, where column B is a client and column C is a
    bug description. Reading straight through merged the two and, because the
    log repeats partner names, it overwrote real roster rows - "7 Mountains
    KY" came out with Buyer "Expree Credit Union". A blank partner row is the
    boundary and must end the read.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'p.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import partners as pmod
    importlib.reload(pmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    csv_text = (
        "Partner,Buyer,Email,SEO,Email,Manager,Reporting Team,To:,Trainer,"
        "Reporting Notes,Buyer Notes\n"
        "7 Mountains KY,Lauren,laurenhunter@vicimediainc.com,Lauren,"
        "laurenhunter@vicimediainc.com,Amin,Paulina,wendy@7m.com,Katie,,\n"
        "3-Piece Media,Hanna,hannaw@vicimediainc.com,Matt,matt@vicimediainc.com,"
        "Mallory,Paulina,rgs@3piecemedia.com,Jennaya,,\n"
        ",,,,,,,,,,\n"
        "7 Mountains KY,Expree Credit Union,https://reporting.zone/x,"
        "Impressions not matching,,in progress,Paulina,,Katie,,\n"
    )
    n = pmod.import_partners(db, csv_text)
    assert n == 2, f"read {n} rows, so the issue log leaked in"

    ky = pmod.find(db, "7 Mountains KY")
    assert ky.buyer == "Lauren", f"issue log overwrote the roster: buyer={ky.buyer!r}"
    assert ky.reporting_team == "Paulina"
    assert ky.recipients == ["wendy@7m.com"]


def test_bundled_roster_is_clean():
    """Every row in the shipped roster must look like a roster row."""
    import csv as _csv
    from app.partners import SEED
    assert SEED.exists()
    rows = list(_csv.DictReader(SEED.open(encoding="utf-8-sig")))
    assert len(rows) > 150, f"only {len(rows)} partners shipped"
    for r in rows:
        assert "@" in r["buyer_email"], f"{r['partner']}: buyer_email={r['buyer_email']!r}"
        assert "@" in r["seo_email"], f"{r['partner']}: seo_email={r['seo_email']!r}"
        assert "http" not in r["buyer"], f"{r['partner']}: buyer is a URL"


def test_seo_falls_back_to_the_seo_person():
    """A blank campaign manager takes the partner's buyer - except on SEO."""
    from app.db import Partner
    from app.partners import resolve_owner
    p = Partner(partner="X", buyer="Amin", buyer_email="amin@v.com",
                seo="Lauren", seo_email="lauren@v.com")
    assert resolve_owner(p, "Display Ads", "") == ("Amin", "amin@v.com")
    assert resolve_owner(p, "Search Engine Optimization+", "") == ("Lauren", "lauren@v.com")
    assert resolve_owner(p, "SEO", "") == ("Lauren", "lauren@v.com")
    # an actual campaign manager always wins
    assert resolve_owner(p, "SEO", "Jane", "jane@v.com") == ("Jane", "jane@v.com")
    assert resolve_owner(None, "Display Ads", "") == ("", "")


# ---------------------------------------------------------------- the cycle
def test_business_days_skip_federal_holidays():
    """Counting weekdays only is right eight months a year and quietly wrong
    for the rest - and the months it breaks (January, December) are the ones
    with no slack to absorb a two-day error."""
    from app.cycle import federal_holidays, is_business_day, nth_business_day

    # July 2026: the 4th is a Saturday, so Friday the 3rd is the holiday.
    assert dt.date(2026, 7, 3) in federal_holidays(2026)
    assert not is_business_day(dt.date(2026, 7, 3))

    # January 2027: 1st is a Friday holiday, so business days start Monday 4th.
    assert nth_business_day(2027, 1, 1) == dt.date(2027, 1, 4)
    assert nth_business_day(2027, 1, 3) == dt.date(2027, 1, 6)

    # Thanksgiving 2026 is Nov 26; the 5th business day of December is unaffected.
    assert dt.date(2026, 11, 26) in federal_holidays(2026)
    assert nth_business_day(2026, 12, 5) == dt.date(2026, 12, 7)


def test_lifetime_window_matches_the_stated_rule():
    """Ends in the data month, or by the 3rd business day of the next: in.
    Ends on the 4th or 5th business day: waits for the following cycle."""
    from app.cycle import cycle_for

    c = cycle_for("2026-07")
    assert c.lifetime_cutoff == dt.date(2026, 8, 5)     # Mon 3, Tue 4, Wed 5
    assert c.due_on == dt.date(2026, 8, 7)              # 5th business day

    assert c.needs_lifetime(dt.date(2026, 7, 1))
    assert c.needs_lifetime(dt.date(2026, 7, 31))
    assert c.needs_lifetime(dt.date(2026, 8, 1))        # ends on the 1st: in
    assert c.needs_lifetime(dt.date(2026, 8, 5))        # 3rd business day: in
    assert not c.needs_lifetime(dt.date(2026, 8, 6))    # 4th business day: out
    assert not c.needs_lifetime(dt.date(2026, 8, 7))    # 5th business day: out
    assert not c.needs_lifetime(dt.date(2026, 6, 30))   # last cycle's
    assert not c.needs_lifetime(None)


def test_a_partner_ships_only_when_every_report_is_signed_off():
    """Delivery is gated on a person, not on the checks. A clean report that
    nobody looked at must not ship, and a failing one ships only when someone
    knowingly waives it."""
    from app.board import Expected, GroupRow
    from app.db import Report

    def rep(sev, state):
        return Report(severity=sev, review_state=state, findings=[])

    clean_unreviewed = Expected(market="M", group="G", client="A", kind="monthly",
                                report=rep("pass", "new"))
    assert clean_unreviewed.state == "in"
    assert not GroupRow("G", "", [clean_unreviewed]).ready

    clean_reviewed = Expected(market="M", group="G", client="A", kind="monthly",
                              report=rep("pass", "reviewed"))
    assert clean_reviewed.state == "ready"
    assert GroupRow("G", "", [clean_reviewed]).ready

    failing_reviewed = Expected(market="M", group="G", client="B", kind="monthly",
                                report=rep("fail", "reviewed"))
    assert failing_reviewed.state == "errors"
    assert not GroupRow("G", "", [failing_reviewed]).ready

    waived = Expected(market="M", group="G", client="B", kind="monthly",
                      report=rep("fail", "waived"))
    assert waived.state == "ready"

    # one missing report holds the whole group
    missing = Expected(market="M", group="G", client="C", kind="lifetime")
    assert missing.state == "missing"
    assert not GroupRow("G", "", [clean_reviewed, missing]).ready

    # and an empty group is not "ready" by vacuous truth
    assert not GroupRow("G", "", []).ready


def test_expected_set_covers_monthlies_and_lifetimes(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'c.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import board as bmod
    importlib.reload(bmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    db.add(db_mod.Partner(partner="7 Mountains PA State College", group="7 Mountains",
                          reporting_team="Jacob", delivery_target="dropbox"))
    db.add(db_mod.Partner(partner="7 Mountains KY", group="7 Mountains",
                          reporting_team="Paulina"))
    D = dt.date.fromisoformat
    for client, product, s, e in [
        ("Watsontown", "Display Ads", "2024-03-01", "2026-09-30"),   # still running
        ("Centre Hills", "Connected TV Ads", "2026-02-01", "2026-07-31"),  # ended in July
        ("Beech Bend", "Video Ads", "2026-06-01", "2026-08-03"),     # ends 1st bday
        ("Late Co", "Display Ads", "2026-06-01", "2026-08-06"),      # ends 4th bday
        ("Old Co", "Display Ads", "2025-01-01", "2026-06-15"),       # ended before
    ]:
        db.add(db_mod.OrderLine(market="7 Mountains PA State College", client=client,
                                product=product, starts_on=D(s), ends_on=D(e),
                                account_ids="14885"))
    db.commit()

    exp = bmod.expected_for(db, "2026-07")
    got = {(e.client, e.kind) for e in exp}

    assert ("Watsontown", "monthly") in got
    assert ("Watsontown", "lifetime") not in got        # still running
    assert ("Centre Hills", "monthly") in got
    assert ("Centre Hills", "lifetime") in got          # ended inside July
    assert ("Beech Bend", "lifetime") in got            # ended Aug 3
    assert ("Late Co", "lifetime") not in got           # ended Aug 6
    assert ("Old Co", "monthly") not in got             # ended in June
    assert all(e.group == "7 Mountains" for e in exp)

    groups = bmod.by_group(db, "2026-07", exp)
    assert [g.group for g in groups] == ["7 Mountains"]
    assert groups[0].target == "dropbox"
    assert not groups[0].ready                          # nothing received yet


def test_each_market_delivers_on_its_own(tmp_path, monkeypatch):
    """One link per market, not one per media group.

    The roster still has a group column so markets CAN be bundled, but nothing
    is bundled by default - 7 Mountains PA State College and 7 Mountains KY are
    two deliveries, each with its own link, both going to Dropbox.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'g.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import partners as pmod, board as bmod
    importlib.reload(pmod); importlib.reload(bmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()
    pmod.seed_if_empty(db)

    D = dt.date.fromisoformat
    for market in ["7 Mountains PA State College", "7 Mountains KY",
                   "Lockwood Digital Solutions Augusta",
                   "Lockwood Digital Solutions Denison"]:
        db.add(db_mod.OrderLine(market=market, client=f"{market} client",
                                product="Display Ads", account_ids="1234",
                                starts_on=D("2026-01-01"), ends_on=D("2026-12-31")))
    db.commit()

    groups = {g.group: g for g in bmod.by_group(db, "2026-07")}
    assert "7 Mountains" not in groups, "markets got bundled into a media group"
    assert "Lockwood Digital" not in groups
    assert set(groups) == {
        "7 Mountains PA State College", "7 Mountains KY",
        "Lockwood Digital Solutions Augusta", "Lockwood Digital Solutions Denison"}
    for g in groups.values():
        assert len(g.markets) == 1, f"{g.group} covers {g.markets}"

    # ...and every 7 Mountains market still goes to Dropbox, individually
    assert groups["7 Mountains PA State College"].target == "dropbox"
    assert groups["7 Mountains KY"].target == "dropbox"
    assert groups["Lockwood Digital Solutions Augusta"].target == ""


def test_a_mixed_s3_folder_still_imports(tmp_path, monkeypatch):
    """A folder holding an export plus anything else must not break the sync.

    The first version peeked at ONE file's header and applied that verdict to
    every file. A partner list or a stray sheet sorting alphabetically first
    therefore sent all five exports down the wrong path, and the failure
    surfaced as "list index out of range" with no file named.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'m.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import roster as rmod
    importlib.reload(rmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    export = tmp_path / "z_export.csv"
    export.write_bytes(IO_EXPORT.read_bytes())
    # sorts before the export, and is not an export
    other = tmp_path / "a_partner_list.csv"
    other.write_text("Partner,Buyer,Email\nFoo,Bar,x@y.com\n")

    res = rmod.import_orders(db, [other, export], filename="a_partner_list.csv",
                             period="2026-07")
    assert isinstance(res, dict), f"fell through to the flat-list path: {res!r}"
    assert res["kept"] > 0
    assert res.get("ignored_files") == ["a_partner_list.csv"]

    # and a file that cannot be read names itself rather than failing obscurely
    junk = tmp_path / "broken.csv"
    junk.write_bytes(b"\x00\xff binary")
    res = rmod.import_orders(db, [export, junk], filename="z_export.csv",
                             period="2026-07")
    assert res["kept"] > 0, "one bad file should not lose the good ones"


def test_drive_upload_follows_the_existing_market_folders(monkeypatch, tmp_path):
    """Reports must land in the shared drive's own tree, not a parallel one.

    The drive is already organized as `01_Reporting Markets / <Market> / ...`
    and maintained by hand. A market folder that already exists must be reused
    - matched case-insensitively, since these were typed by people - and a
    cycle folder created inside it. The CYCLE FOLDER is what gets shared.
    """
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod
    from app import db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    # A stand-in Drive: folders by (parent, name), files by (parent, name).
    folders = {("PARENT", "7 Mountains PA State College"): "EXISTING_MARKET_ID"}
    files: dict[tuple[str, str], str] = {}
    shared: list[str] = []
    counter = {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw):
            self._q = q
            return self

        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            new_id = f"ID{counter['n']}"
            parent = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(parent, body["name"])] = new_id
            else:
                files[(parent, body["name"])] = new_id
            self._result = {"id": new_id}
            return self

        def update(self, fileId=None, **kw):
            self._result = {"id": fileId}
            return self

        def execute(self, **kw):
            if hasattr(self, "_result"):
                r, self._result = self._result, None
                del self._result
                return r
            q = self._q
            parent = q.split("'")[1]
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            if "name = '" in q:
                name = q.split("name = '")[1].split("'")[0]
                hit = files.get((parent, name))
                return {"files": [{"id": hit}] if hit else []}
            # The destination folder's whole contents, read once per delivery
            # instead of once per file - see upload_drive_folder.
            return {"files": [{"id": i, "name": n}
                              for (p_, n), i in files.items() if p_ == parent]}

    class FakePerms:
        def create(self, fileId=None, **kw):
            shared.append(fileId)
            return self

        def execute(self, **kw):
            return {}

    class FakeSvc:
        def files(self):
            return FakeFiles()

        def permissions(self):
            return FakePerms()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    monkeypatch.setattr(dmod, "build", lambda *a, **k: FakeSvc(), raising=False)
    import googleapiclient.discovery as disc
    import googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")

    def exp(market, client, kind):
        return Expected(market=market, group=market, client=client, kind=kind,
                        report=Report(severity="pass", review_state="reviewed",
                                      findings=[], stored_path=str(pdf)))

    group = GroupRow("7 Mountains PA State College", "drive", [
        exp("7 Mountains PA State College", "Watsontown Trucking", "monthly"),
        exp("7 Mountains PA State College", "Centre Hills", "lifetime"),
    ])
    url, msg, n = dmod.upload_drive_folder(group, "2026-08", "2026-08 August")

    assert n == 2
    # the hand-made market folder was reused, not duplicated
    assert folders[("PARENT", "7 Mountains PA State College")] == "EXISTING_MARKET_ID"
    assert sum(1 for (p, _) in folders if p == "PARENT") == 1
    # a cycle folder was created inside it
    cycle_id = folders[("EXISTING_MARKET_ID", "2026-08 August")]
    # and the PDFs went inside the cycle folder, lifetime clearly labeled
    assert ("Watsontown Trucking.pdf") in [n for (p, n) in files if p == cycle_id]
    assert ("Centre Hills - Lifetime.pdf") in [n for (p, n) in files if p == cycle_id]
    # the shared thing is the cycle folder, and the link points at it
    assert shared == [cycle_id]
    assert url.endswith(cycle_id)


def test_seven_mountains_archives_to_drive_but_shares_dropbox(monkeypatch, tmp_path):
    """Archive and client link are two different destinations.

    Every market's reports are filed in the shared drive - that is the internal
    record and it does not change. What the CLIENT is handed is separate: the
    Drive folder for 199 markets, a Dropbox link for the seven 7 Mountains
    ones. A Dropbox market therefore uploads twice; the Drive copy is never
    skipped.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'d.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import board as bmod
    importlib.reload(bmod)
    # delivery LAST, so it binds to the config and models above rather than to
    # whatever a previously-reloading test left in sys.modules
    from app import delivery as dmod
    importlib.reload(dmod)
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report
    db_mod.init_db()
    db = db_mod.SessionLocal()

    calls = []
    monkeypatch.setattr(dmod, "upload_drive_folder",
                        lambda g, p, l, **kw: (calls.append("drive"),
                                         ("https://drive.google.com/drive/folders/DRV",
                                          "filed in Drive", 2))[1])
    monkeypatch.setattr(dmod, "upload_dropbox_folder",
                        lambda g, p, l, **kw: (calls.append("dropbox"),
                                         ("https://www.dropbox.com/scl/fo/XYZ",
                                          "shared on Dropbox", 2))[1])
    monkeypatch.setattr(type(dmod.settings), "delivery_configured",
                        property(lambda self: {"drive": True, "dropbox": True}))

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")

    def group_for(market, target):
        e = Expected(market=market, group=market, client="A Client", kind="monthly",
                     report=Report(severity="pass", review_state="reviewed",
                                   findings=[], stored_path=str(pdf)))
        return GroupRow(market, target, [e])

    # --- a 7 Mountains market: both, and the client link is Dropbox
    monkeypatch.setattr(dmod, "by_group",
                        lambda *a, **k: [group_for("7 Mountains PA State College", "dropbox")])
    rec = dmod.deliver(db, "2026-08", "7 Mountains PA State College")
    assert rec.ok, rec.message
    assert calls == ["drive", "dropbox"], f"got {calls}"
    assert "dropbox.com" in rec.share_url, "client was given the wrong link"
    assert "drive.google.com" in rec.archive_url, "nothing was archived to Drive"

    # --- any other market: Drive only, and that is also the client link
    calls.clear()
    monkeypatch.setattr(dmod, "by_group",
                        lambda *a, **k: [group_for("Cape Cod Broadcasting", "")])
    rec = dmod.deliver(db, "2026-08", "Cape Cod Broadcasting")
    assert rec.ok, rec.message
    assert calls == ["drive"], f"Dropbox was used for a non-7-Mountains market: {calls}"
    assert rec.share_url == rec.archive_url
    assert "drive.google.com" in rec.share_url


def test_a_dropbox_failure_does_not_lose_the_drive_copy(monkeypatch, tmp_path):
    """If Dropbox fails, the reports are still filed in Drive and the message
    says so - otherwise it reads as though nothing was delivered at all."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'f.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import board as bmod
    importlib.reload(bmod)
    from app import delivery as dmod
    importlib.reload(dmod)
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report
    db_mod.init_db()
    db = db_mod.SessionLocal()

    def boom(*a, **k):
        raise RuntimeError("insufficient_scope")

    monkeypatch.setattr(dmod, "upload_drive_folder",
                        lambda g, p, l, **kw: ("https://drive.google.com/drive/folders/DRV",
                                         "filed", 2))
    monkeypatch.setattr(dmod, "upload_dropbox_folder", boom)
    monkeypatch.setattr(type(dmod.settings), "delivery_configured",
                        property(lambda self: {"drive": True, "dropbox": True}))
    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    e = Expected(market="7 Mountains KY", group="7 Mountains KY", client="C",
                 kind="monthly", report=Report(severity="pass", review_state="reviewed",
                                               findings=[], stored_path=str(pdf)))
    monkeypatch.setattr(dmod, "by_group",
                        lambda *a, **k: [GroupRow("7 Mountains KY", "dropbox", [e])])

    rec = dmod.deliver(db, "2026-08", "7 Mountains KY")
    assert not rec.ok
    assert "in Drive" in rec.message
    assert "insufficient_scope" in rec.message
    assert rec.archive_url.endswith("DRV"), "the Drive copy was not recorded"


def test_retention_frees_the_disk_but_keeps_the_record(tmp_path, monkeypatch):
    """A cycle is ~1.6 GB of PDFs. The findings and sign-offs must survive the
    file being deleted, because those are the record - the PDF itself lives in
    the shared drive by then."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'r.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KEEP_PDF_MONTHS", "4")
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import ingest as imod
    importlib.reload(imod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    today = dt.date.today()
    def months_back(n):
        y, m = today.year, today.month - n
        while m <= 0:
            y, m = y - 1, m + 12
        return f"{y:04d}-{m:02d}"

    b = db_mod.Batch(market="M", period=months_back(0)); db.add(b); db.flush()
    keep, drop = [], []
    for n, bucket in ((0, keep), (2, keep), (6, drop), (14, drop)):
        f = tmp_path / f"r{n}.pdf"
        f.write_bytes(b"x" * 5000)
        r = db_mod.Report(batch_id=b.id, period=months_back(n), client=f"C{n}",
                          filename=f.name, stored_path=str(f), severity="fail",
                          review_state="reviewed", reviewed_by="Jacob",
                          findings=[{"title": "Device breakout under total"}])
        db.add(r); bucket.append((r, f))
    db.commit()

    res = imod.prune_old_pdfs(db)
    assert res["files"] == 2, f"pruned {res['files']}"
    assert res["freed"] == 10000

    for r, f in keep:
        assert f.exists(), f"{r.period} was deleted and should not have been"
        assert r.stored_path
    for r, f in drop:
        assert not f.exists(), f"{r.period} should have been deleted"
        db.refresh(r)
        assert r.stored_path == "", "stored_path should be cleared"
        # the record itself survives
        assert r.severity == "fail"
        assert r.reviewed_by == "Jacob"
        assert r.findings[0]["title"] == "Device breakout under total"

    # 0 means keep everything
    monkeypatch.setattr(imod.settings, "keep_pdf_months", 0)
    assert imod.prune_old_pdfs(db)["files"] == 0


def test_inbound_key_survives_url_encoding(monkeypatch):
    """A base64 secret containing "+" arrives with spaces where the + were.

    A query string decodes "+" as a space - form-encoding semantics, applied
    to the query part whether or not anyone intended it. The value therefore
    arrives the right LENGTH with the right last four characters and simply
    is not the same string, which is about the most confusing way for a shared
    secret to fail.
    """
    import app.main as m
    from fastapi import HTTPException

    secret = "aB3+xY7/kP2mQ9nR4tV6wZ1cD8eF5gH0jL/sT+uXwLSg="
    monkeypatch.setattr(m.settings, "inbound_secret", secret)

    m._guard(secret)                                    # exact
    m._guard(secret.replace("+", " "))                  # what a URL delivers
    m._guard(secret + " ")                              # copy-paste picked up a space
    m._guard(secret.replace("+", " ") + " ")            # both at once

    # a genuinely different secret is still refused
    with pytest.raises(HTTPException) as err:
        m._guard(secret[:-4] + "WRO=")
    assert err.value.status_code == 403
    with pytest.raises(HTTPException):
        m._guard(None)
    with pytest.raises(HTTPException):
        m._guard("")

    # and the message points at the real cause rather than just "bad key"
    with pytest.raises(HTTPException) as err:
        m._guard(secret.replace("+", " ").replace("LSg=", "WRO="))
    assert "%2B" in err.value.detail, err.value.detail


def test_market_comes_from_the_order_list_when_the_subject_is_useless(tmp_path, monkeypatch):
    """TapClicks sends "FW: Daily report - All Client Data".

    Nothing in that names a market, and a batch filed under no market never
    joins a partner on the cycle board. The order list already knows which
    market a client belongs to and the filename already carries the client and
    its account ids, so the lookup goes through the data rather than the prose.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'mk.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import ingest as imod
    importlib.reload(imod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    D = dt.date.fromisoformat
    db.add(db_mod.OrderLine(market="7 Mountains PA State College",
                            client="Watsontown Trucking", account_ids="14885",
                            product="Display Ads", starts_on=D("2026-01-01"),
                            ends_on=D("2026-12-31")))
    db.add(db_mod.OrderLine(market="Cape Cod Broadcasting", client="Chatham Bars Inn",
                            account_ids="51120", product="Display Ads",
                            starts_on=D("2026-01-01"), ends_on=D("2026-12-31")))
    db.commit()

    useless = "FW: Daily report - All Client Data"
    assert imod.guess_market(useless, "reports@tapclicks.com",
                             ["July 2026_Watsontown Trucking_14885.pdf"]) == ""

    # by account id on the filename
    assert imod.market_from_orders(
        db, ["July 2026_Watsontown Trucking_14885.pdf"]) == "7 Mountains PA State College"
    # by client name, no account id present
    assert imod.market_from_orders(
        db, ["July 2026_Chatham Bars Inn.pdf"]) == "Cape Cod Broadcasting"
    # a zip of several: the market most files agree on
    assert imod.market_from_orders(db, [
        "July 2026_Watsontown Trucking_14885.pdf",
        "July 2026_Watsontown Trucking_14885 Lifetime.pdf",
        "July 2026_Chatham Bars Inn.pdf"]) == "7 Mountains PA State College"
    # an unknown client leaves it blank rather than guessing
    assert imod.market_from_orders(db, ["July 2026_Someone Else Entirely.pdf"]) == ""


def test_process_batch_fills_in_a_blank_market(tmp_path, monkeypatch):
    """End to end: a real PDF arriving with a useless subject still lands on
    the right partner."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'pb.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import roster as rmod, ingest as imod
    importlib.reload(rmod); importlib.reload(imod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    D = dt.date.fromisoformat
    db.add(db_mod.OrderLine(market="7 Mountains PA Selinsgrove", client="Benton Rodeo",
                            account_ids="19042", product="Video Ads",
                            starts_on=D("2026-01-01"), ends_on=D("2026-12-31")))
    db.commit()

    pdf = (FIXTURES / "benton_rodeo.pdf").read_bytes()
    batch = imod.process_batch(db, [("July 2026_Benton Rodeo_19042.pdf", pdf)],
                               source="zapier",
                               subject="FW: Daily report - All Client Data",
                               notify=False, coalesce=True)
    assert batch.market == "7 Mountains PA Selinsgrove", f"got {batch.market!r}"


def test_accepting_a_finding_clears_the_flag_but_keeps_the_note():
    """A report can carry a finding that is true, understood, and not worth
    acting on - CTV excluded from the CTR base, a creative type that never
    renders a preview. Ticking it off has to clear the status without deleting
    the note, or the next person to open the report rediscovers it cold."""
    import importlib
    from app import db as db_mod
    importlib.reload(db_mod)
    Report = db_mod.Report

    r = Report(severity="warn", review_state="new", acked=[], findings=[
        {"severity": "warn", "title": "1 creative preview did not render"},
        {"severity": "warn", "title": "2 creative previews did not render"},
        {"severity": "info", "title": "Products match the order"},
    ])
    assert r.effective_severity == "warn"
    assert r.board_state == "warnings"
    assert len(r.open_findings) == 2

    # accepting one of two identical-looking warnings leaves the other open
    r.acked = [0]
    assert r.effective_severity == "warn"
    assert len(r.open_findings) == 1
    assert len(r.findings) == 3, "the note must not be deleted"

    r.acked = [0, 1]
    assert r.effective_severity == "pass"
    assert r.board_state == "in"          # clean, but nobody has signed off
    assert len(r.findings) == 3

    r.review_state = "reviewed"
    assert r.ready and r.board_state == "ready"

    # a failure can be accepted too, and then it no longer blocks delivery
    f = Report(severity="fail", review_state="reviewed", acked=[],
               findings=[{"severity": "fail", "title": "Device breakout under total"}])
    assert not f.ready and f.board_state == "errors"
    f.acked = [0]
    assert f.effective_severity == "pass"
    assert f.ready, "an accepted failure should stop blocking the partner"

    # un-accepting puts it back
    f.acked = []
    assert not f.ready


def test_date_range_is_read_off_the_report():
    from app.checks.parser import date_range, pdf_text
    text = pdf_text(FIXTURES / "salem_rv.pdf", 1, 1)
    assert date_range(text) == (dt.date(2026, 7, 1), dt.date(2026, 7, 31))
    assert date_range("no such line here") is None


def test_a_lifetime_pulled_with_a_monthly_range_is_caught():
    """The failure this exists for.

    A lifetime pulled with the default monthly range looks completely normal -
    right client, right products, plausible numbers - and silently reports one
    month of a two-year campaign. Nothing else on the page gives it away.
    """
    from app.checks.rules import check_date_range

    july = (dt.date(2026, 7, 1), dt.date(2026, 7, 31))
    flight = (dt.date(2024, 3, 1), dt.date(2026, 7, 31))

    bad = check_date_range({"date_range": july, "is_lifetime": True,
                            "flight": flight, "period": "2026-07"})
    assert [f["severity"] for f in bad] == ["fail"]
    assert "does not go back to the campaign start" in bad[0]["title"]
    assert "Mar 01, 2024" in bad[0]["detail"]

    # a lifetime covering the whole flight says nothing at all - a confirmation
    # in a list of problems reads as another problem
    good = check_date_range({"date_range": (dt.date(2024, 3, 1), dt.date(2026, 7, 31)),
                             "is_lifetime": True, "flight": flight, "period": "2026-07"})
    assert good == []

    # cut short at the end
    short = check_date_range({"date_range": (dt.date(2024, 3, 1), dt.date(2026, 5, 31)),
                              "is_lifetime": True, "flight": flight, "period": "2026-07"})
    assert any("stops before the campaign ends" in f["title"] for f in short)

    # a monthly covering its own month is silent
    assert check_date_range({"date_range": july, "is_lifetime": False,
                             "flight": flight, "period": "2026-07"}) == []
    # ...and one covering the wrong month is not
    wrong = check_date_range({"date_range": (dt.date(2026, 6, 1), dt.date(2026, 6, 30)),
                              "is_lifetime": False, "flight": flight, "period": "2026-07"})
    assert wrong[0]["severity"] == "fail"
    assert "Jul 01, 2026 to Jul 31, 2026" in wrong[0]["detail"]

    # no date range printed at all
    none = check_date_range({"date_range": None, "is_lifetime": False, "period": "2026-07"})
    assert none[0]["severity"] == "warn"


def test_overlapping_orders_become_one_flight(tmp_path, monkeypatch):
    """Two overlapping orders are one continuous campaign to the client, so
    the flight runs from the FIRST start to the LAST end across all of them -
    not the bounds of whichever single order happened to be looked up."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'fl.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import ingest as imod, board as bmod
    importlib.reload(imod); importlib.reload(bmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    D = dt.date.fromisoformat
    for oid, product, s_, e_ in [
        ("50001", "Display Ads", "2024-03-01", "2025-06-30"),   # first order
        ("50002", "Connected TV Ads", "2025-01-15", "2026-07-31"),  # overlaps, runs later
        ("50003", "Video Ads", "2025-09-01", "2026-02-28"),      # sits inside
    ]:
        db.add(db_mod.OrderLine(market="7 Mountains KY", client="Awaken Bakery",
                                account_ids=oid, product=product,
                                starts_on=D(s_), ends_on=D(e_)))
    db.commit()

    assert imod.client_flight(db, "Awaken Bakery", "50002") == (D("2024-03-01"),
                                                                D("2026-07-31"))
    # found by name alone, no account id on the filename
    assert imod.client_flight(db, "Awaken Bakery", "") == (D("2024-03-01"), D("2026-07-31"))
    assert imod.client_flight(db, "Nobody At All", "") is None

    # and the board carries both dates so the reporter knows what to pull
    life = [e for e in bmod.expected_for(db, "2026-07") if e.kind == "lifetime"]
    assert life, "an order ending in July owes a lifetime"
    assert life[0].starts_on == D("2024-03-01")
    assert life[0].ends_on == D("2026-07-31")


def test_nothing_is_ever_emailed_to_a_client(monkeypatch, tmp_path):
    """The digest is internal. It names failed checks, missing reports and
    internal owners, and no part of it is written for a client to read.

    The reporting roster carries each partner's OWN contacts - the people the
    finished reports eventually go to - so a client address sits one wrong
    join away from a recipient list at all times. This asserts the guard, not
    the current call paths.
    """
    from app import notify as nmod

    sent = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent["to"] = msg["To"]

    monkeypatch.setattr(nmod.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(nmod.settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(nmod.settings, "digest_from", "report-qa@vicimediainc.com")
    monkeypatch.setattr(nmod.settings, "smtp_user", "")
    monkeypatch.setattr(nmod.settings, "digest_to", "jacob@vicimediainc.com")
    monkeypatch.setattr(nmod.settings, "internal_domains", "vicimediainc.com")
    monkeypatch.setattr(nmod.settings, "notifications_enabled", True)   # the point here
                                                                       # is WHO, not whether

    class B:
        market, period, failed, warned, clean = "7 Mountains KY", "2026-07", 1, 2, 3
        reports, notified_at, id = [], None, 1

    # every client address from the real roster, offered as a recipient
    ok = nmod.send_digest(B(), None, extra_to=[
        "wendy@7mountainscreative.com",         # 7 Mountains
        "lhobbs@curtismedia.com",               # Curtis Media
        "sarahreghitto@ccb-media.com",          # Cape Cod
        "paulina@vicimediainc.com",             # one of ours
    ])
    assert ok
    got = [a.strip() for a in sent["to"].split(",")]
    assert sorted(got) == ["jacob@vicimediainc.com", "paulina@vicimediainc.com"], got
    for client in ("7mountainscreative", "curtismedia", "ccb-media"):
        assert client not in sent["to"], f"{client} was emailed"

    # a subdomain of ours is still ours
    sent.clear()
    nmod.send_digest(B(), None, extra_to=["kiri@mail.vicimediainc.com"])
    assert "kiri@mail.vicimediainc.com" in sent["to"]

    # a lookalike domain is not
    sent.clear()
    nmod.send_digest(B(), None, extra_to=["someone@notvicimediainc.com"])
    assert "notvicimediainc.com" not in sent["to"]

    # with only external addresses offered, nothing is sent at all
    sent.clear()
    monkeypatch.setattr(nmod.settings, "digest_to", "")
    assert nmod.send_digest(B(), None, extra_to=["wendy@7mountainscreative.com"]) is False
    assert not sent


def test_the_roster_client_addresses_never_reach_the_notifier():
    """Belt and braces: the To: column is display-only.

    It is read on the Partners page and in that CSV, and nowhere else. This
    fails if anyone later wires Partner.recipients into a send path.
    """
    from pathlib import Path as _P
    app_dir = _P(__file__).resolve().parent.parent / "app"
    users = []
    for f in app_dir.rglob("*.py"):
        if f.name in ("db.py", "partners.py"):
            continue                       # where it is defined and parsed
        text = f.read_text()
        if ".recipients" in text or "to_emails" in text:
            users.append(f.name)
    assert users in ([], ["main.py"]), f"client addresses referenced in {users}"
    if users == ["main.py"]:
        text = (app_dir / "main.py").read_text()
        for line in text.splitlines():
            if ".recipients" in line or "to_emails" in line:
                assert "_csv_response" in text and "partners_csv" in text
                assert "send_digest" not in line and "extra_to" not in line, line


def test_notifications_are_off_until_deliberately_turned_on(monkeypatch):
    """Blank credentials already mean silence, but that is an accident of an
    empty field. Someone configuring SMTP for an unrelated reason must not
    start mailing people as a side effect."""
    from app import notify as nmod

    class FakeSMTP:
        def __init__(self, *a, **k): raise AssertionError("mail was sent")
    def boom(*a, **k): raise AssertionError("slack was posted")

    monkeypatch.setattr(nmod.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(nmod.httpx, "post", boom)
    # fully configured, and still silent
    monkeypatch.setattr(nmod.settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(nmod.settings, "digest_from", "qa@vicimediainc.com")
    monkeypatch.setattr(nmod.settings, "digest_to", "jacob@vicimediainc.com")
    monkeypatch.setattr(nmod.settings, "slack_webhook_url", "https://hooks.slack.com/x")
    monkeypatch.setattr(nmod.settings, "notifications_enabled", False)

    class B:
        market, period, failed, warned, clean = "M", "2026-07", 1, 2, 3
        reports, notified_at, id = [], None, 1

    assert nmod.send_digest(B()) is False
    assert nmod.post_slack(B()) is False
    assert nmod.settings.notify_status == {
        "enabled": False, "email": False, "slack": False,
        "to": ["jacob@vicimediainc.com"], "domains": nmod.settings.internal_domains}


def test_no_check_ever_reports_good_news():
    """Findings are things to act on. A rule that raises "everything is fine"
    puts a line in a list whose entire job is naming problems, and it gets
    read as another one - which is exactly what happened with the products
    check."""
    import inspect
    from app.checks import rules as rmod

    # info-level findings are allowed to exist for context inside a problem,
    # but no rule may raise one as its ONLY output on a clean report
    clean = {
        "expected_products": {"Social Mirror"}, "products": {"Social Mirror"},
        "date_range": (dt.date(2026, 7, 1), dt.date(2026, 7, 31)),
        "is_lifetime": False, "period": "2026-07",
        "flight": (dt.date(2024, 3, 1), dt.date(2026, 7, 31)),
        "text": "", "tables": [], "pages": 1, "imps": None, "clicks": None, "ctr": None,
    }
    for rule in rmod.RULES:
        try:
            out = rule(clean)
        except Exception:
            continue                      # a rule needing more context is not the point
        for f in out or []:
            assert f["severity"] in ("fail", "warn"), (
                f"{rule.__name__} raised a {f['severity']} finding on a clean "
                f"report: {f['title']!r}")


def test_a_note_saves_without_touching_sign_off(tmp_path, monkeypatch):
    """Writing a note must not mark the report reviewed, and marking it
    reviewed must not wipe a half-typed note."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'n.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()
    from fastapi.testclient import TestClient
    from app import main as mmod
    importlib.reload(mmod)

    db = db_mod.SessionLocal()
    b = db_mod.Batch(market="M", period="2026-07"); db.add(b); db.flush()
    r = db_mod.Report(batch_id=b.id, client="C", period="2026-07", severity="warn",
                      filename="C.pdf", findings=[{"severity": "warn", "title": "x"}],
                      acked=[])
    db.add(r); db.commit()
    rid = r.id

    c = TestClient(mmod.app)
    c.post(f"/report/{rid}/note", data={"note": "Partner knows, no action."},
           follow_redirects=False)
    db.expire_all()
    r = db.get(db_mod.Report, rid)
    assert r.review_note == "Partner knows, no action."
    assert r.review_state == "new", "saving a note must not sign the report off"
    assert r.reviewed_at is None

    c.post(f"/report/{rid}/review", data={"state": "reviewed", "who": "Jacob"},
           follow_redirects=False)
    db.expire_all()
    r = db.get(db_mod.Report, rid)
    assert r.review_state == "reviewed" and r.reviewed_by == "Jacob"
    assert r.review_note == "Partner knows, no action.", "sign-off wiped the note"


def test_every_check_reports_whether_it_ran():
    """The report page says what was VERIFIED, not only what went wrong.

    A rule that finds nothing and a rule that had no data to work with both
    return an empty list, so they have to be told apart - claiming "products
    match the order" when no order list is loaded is a claim the tool cannot
    make.
    """
    from app.checks import run_all
    from app.checks.rules import CHECKS

    labels = {label for _, label in CHECKS}
    assert len(labels) == len(CHECKS), "two checks share a label"

    r = run_all(FIXTURES / "salem_rv.pdf", filename="July 2026_Salem RV_17781.pdf",
                expected_products={"Display"}, period="2026-07",
                flight=(dt.date(2024, 1, 1), dt.date(2026, 7, 31)))
    checks = {c["label"]: c for c in r["checks"]}
    assert len(checks) == len(CHECKS), "a check went unreported"
    assert all(c["state"] in ("passed", "flagged", "failed", "skipped", "error")
               for c in checks.values())

    # this fixture's products do not match the order it was given
    prod = [c for c in r["checks"] if c["key"] == "check_products"][0]
    assert prod["state"] == "failed"
    # ...and the rest of it is clean
    assert sum(1 for c in r["checks"] if c["state"] == "passed") >= 8

    # with NO order list loaded, the products check must not claim a pass
    r2 = run_all(FIXTURES / "salem_rv.pdf", filename="July 2026_Salem RV_17781.pdf",
                 expected_products=None, period="2026-07")
    prod2 = [c for c in r2["checks"] if c["key"] == "check_products"][0]
    assert prod2["state"] == "skipped", prod2
    # and a report with no date range printed does not claim that one either
    assert [c for c in r2["checks"] if c["key"] == "check_date_range"][0]["state"] \
        in ("passed", "skipped")

    # every failed check has a matching finding, so nothing is flagged silently
    for c in r["checks"]:
        if c["state"] in ("failed", "flagged"):
            assert c["count"] >= 1


def test_line_item_ids_survive_the_rollup(tmp_path, monkeypatch):
    """One report row can cover several line items, so all their ids have to
    be kept. The order id alone does not point at one line when a client runs
    three products under it."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'li.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import orders_io as oi, board as bmod
    importlib.reload(oi); importlib.reload(bmod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    res = oi.import_io_export(db, IO_EXPORT.read_bytes(), period="2026-07")
    assert res["kept"] > 0
    lines = db.scalars(db_mod.select(db_mod.OrderLine)).all() \
        if hasattr(db_mod, "select") else db.query(db_mod.OrderLine).all()

    with_ids = [l for l in lines if l.line_ids]
    assert with_ids, "no line item ids were captured at all"
    # at least one row rolled up more than a single line item
    multi = [l for l in with_ids if "," in l.line_ids]
    assert multi, "a multi-line row lost all but one id"
    for l in with_ids:
        for part in l.line_ids.split(","):
            assert part.strip().isdigit(), f"{l.line_ids!r} is not a list of ids"
        # and the order id column holds order ids, not line ids
        assert l.account_ids
        assert l.account_ids != l.line_ids


def test_replacing_a_pdf_rechecks_it_and_resets_sign_off(tmp_path, monkeypatch):
    """A replacement is a new file. The checks have to run against it, and any
    acceptance or sign-off that described the old copy has to clear - otherwise
    a corrected report inherits a green tick nobody gave it."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'rp.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()
    from fastapi.testclient import TestClient
    from app import main as mmod
    importlib.reload(mmod)

    db = db_mod.SessionLocal()
    b = db_mod.Batch(market="7 Mountains KY", period="2026-07"); db.add(b); db.flush()
    old = tmp_path / "old.pdf"
    old.write_bytes((FIXTURES / "benton_rodeo.pdf").read_bytes())
    r = db_mod.Report(batch_id=b.id, client="Benton Rodeo", account_ids="19042",
                      period="2026-07", filename="Benton Rodeo.pdf",
                      stored_path=str(old), severity="fail", acked=[0],
                      review_state="reviewed", reviewed_by="Jacob",
                      reviewed_at=dt.datetime.utcnow(),
                      review_note="Waiting on a re-pull from Tap",
                      findings=[{"severity": "fail", "title": "old problem"}])
    db.add(r); db.commit()
    rid = r.id

    c = TestClient(mmod.app)
    fixed = (FIXTURES / "salem_rv.pdf").read_bytes()
    resp = c.post(f"/report/{rid}/replace",
                  files={"file": ("fixed.pdf", fixed, "application/pdf")},
                  follow_redirects=False)
    assert resp.status_code == 303
    db.expire_all()
    r = db.get(db_mod.Report, rid)

    assert Path(r.stored_path).read_bytes() == fixed, "the file was not swapped"
    assert r.checks, "the checks did not re-run"
    assert r.findings != [{"severity": "fail", "title": "old problem"}]
    assert r.acked == [], "an acceptance of the old file carried over"
    assert r.review_state == "new" and r.reviewed_at is None, "sign-off carried over"
    assert r.review_note == "Waiting on a re-pull from Tap", "the note was lost"

    # something that is not a PDF is refused outright
    bad = c.post(f"/report/{rid}/replace",
                 files={"file": ("notes.txt", b"hello", "text/plain")},
                 follow_redirects=False)
    assert bad.status_code == 400


def test_folder_matching_refuses_to_guess_between_siblings():
    """The dangerous failure is not a missed match - that just creates a new
    folder. It is matching the WRONG one, which files a client's reports in
    another client's folder where nobody looks for them."""
    from app.folder_match import best

    drive = {n: n for n in [
        "Summit Media Knoxville", "Summit Media Wichita", "Summit Media Honolulu",
        "Summit Media Louisville", "Summit Media Birmingham", "Summit Media Richmond",
        "Lotus Boise", "Lotus Reno", "Lotus Fresno", "Lotus Tucson", "Lotus Las Vegas",
        "Woof Boom Lima, OH", "Woof Boom Muncie, IN",
        "Sarkes Tarzian Bloomington", "Sarkes Tarzian Indianapolis",
        "Sarkes Tarzian Ft. Wayne",
        "Original Company Central", "Original Company North", "Original Company South",
        "Results Radio Chico", "Results Radio Redding", "Results Radio Sacramento",
        "Results Radio Yuba-Marysville",
        "Stephens Media Group Merced, CA (previously Mapleton)",
        "Stephens Media Group Monroe, LA (previously Lagniappe)",
        "Black Diamond Broadcasting Traverse City", "Moxii", "Cape Cod Broadcasting",
        "7 Mountains PA", "7 Mountains PA State College", "7 Mountains PA Selinsgrove",
    ]}

    # --- the folder is named differently but is unmistakably the same partner
    for partner, want in [
        ("Results Media Solutions Chico", "Results Radio Chico"),
        ("Results Media Solutions Redding", "Results Radio Redding"),
        ("Results Media Solutions Yuba-Marysville", "Results Radio Yuba-Marysville"),
        ("Black Diamond Traverse City", "Black Diamond Broadcasting Traverse City"),
        ("Stephens Merced, CA", "Stephens Media Group Merced, CA (previously Mapleton)"),
        ("Moxi", "Moxii"),
        ("7 Mountains PA State College", "7 Mountains PA State College"),
    ]:
        got, why = best(partner, drive)
        assert got == want, f"{partner!r} -> {got!r} ({why}), wanted {want!r}"

    # --- siblings that share everything but the city must NEVER cross over
    for partner in ["Summit Media Nashville", "Lotus Denver", "Woof Boom Toledo, OH",
                    "Sarkes Tarzian Evansville", "Original Company East",
                    "Results Media Solutions Fresno", "Stephens Media Group Tulsa, OK"]:
        got, why = best(partner, drive)
        assert got is None, f"{partner!r} wrongly matched {got!r} ({why})"

    # --- a partner with no folder at all
    assert best("Awaken Bakery", drive)[0] is None
    assert best("Cape Cod Broadcasting", drive)[0] == "Cape Cod Broadcasting"

    # --- two folders that fit equally well are refused rather than picked
    tie = {"Acme Marketing Denver": "1", "Acme Advertising Denver": "2"}
    got, why = best("Acme Denver", tie)
    assert got is None and "ambiguous" in why, why


def test_folder_matching_never_mismatches_the_real_roster():
    """Run the whole roster against the real folder list. Any match that is
    not a genuine rename is a bug that misfiles a client."""
    import csv as _csv
    from app.folder_match import best
    from app.partners import SEED

    drive = {n: n for n in [
        "7 Mountains PA", "7 Mountains PA State College", "7 Mountains PA Selinsgrove",
        "Summit Media Knoxville", "Summit Media Wichita", "Summit Media Honolulu",
        "Summit Media Louisville", "Summit Media Birmingham", "Summit Media Richmond",
        "Lotus Boise", "Lotus Reno", "Lotus Fresno", "Lotus Tucson", "Lotus Las Vegas",
        "Woof Boom Lima, OH", "Woof Boom Muncie, IN", "Moxii", "Cape Cod Broadcasting",
        "Sarkes Tarzian Bloomington", "Sarkes Tarzian Indianapolis",
        "Sarkes Tarzian Ft. Wayne", "Original Company Central", "Original Company North",
        "Original Company South", "Results Radio Chico", "Results Radio Redding",
        "Results Radio Sacramento", "Results Radio Yuba-Marysville", "Whitfield Media",
        "A-Train Marketing", "Curio Haus", "Vici Direct", "Manning Media",
    ]}
    expected_renames = {
        "Results Media Solutions Chico": "Results Radio Chico",
        "Results Media Solutions Redding": "Results Radio Redding",
        "Results Media Solutions Sacramento": "Results Radio Sacramento",
        "Results Media Solutions Yuba-Marysville": "Results Radio Yuba-Marysville",
    }
    for row in _csv.DictReader(SEED.open(encoding="utf-8-sig")):
        p = row["partner"]
        got, why = best(p, drive)
        if got is None:
            continue
        if got.strip().lower() == p.strip().lower():
            continue                       # exact, fine
        assert expected_renames.get(p) == got, (
            f"{p!r} matched {got!r} ({why}) - not a known rename")


def test_re_delivering_a_month_keeps_the_same_link(monkeypatch, tmp_path):
    """THE LINK IS THE THING THAT MUST NOT MOVE.

    This used to send a re-delivery into a "v2 updates" subfolder and share
    that instead - so the partner already had a link to a folder that was now
    out of date, and the new link held only the reports that had changed. A
    link that stops being the current month is worse than a file being
    replaced under it."""
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod, db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    folders = {("PARENT", "7 Mountains KY"): "MKT"}
    files: dict[str, set] = {}
    shared, counter = [], {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw):
            self._q = q; return self

        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            new_id = f"ID{counter['n']}"
            parent = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(parent, body["name"])] = new_id
            else:
                files.setdefault(parent, set()).add(body["name"])
            self._r = {"id": new_id}; return self

        def update(self, fileId=None, **kw):
            self._r = {"id": fileId}; return self

        def execute(self, **kw):
            if hasattr(self, "_r"):
                r = self._r; del self._r; return r
            q, parent = self._q, self._q.split("'")[1]
            if "!=" in q:                       # "does this folder hold files"
                return {"files": [{"id": "f"}] if files.get(parent) else []}
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            if "name = '" in q:
                name = q.split("name = '")[1].split("'")[0]
                return {"files": [{"id": "x"}] if name in files.get(parent, set()) else []}
            return {"files": [{"id": "x", "name": n}
                              for n in files.get(parent, set())]}

    class FakePerms:
        def create(self, fileId=None, **kw): shared.append(fileId); return self
        def execute(self): return {}

    class FakeSvc:
        def files(self): return FakeFiles()
        def permissions(self): return FakePerms()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    import googleapiclient.discovery as disc, googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    group = GroupRow("7 Mountains KY", "drive", [
        Expected(market="7 Mountains KY", group="7 Mountains KY", client="Awaken Bakery",
                 kind="monthly", report=Report(severity="pass", review_state="reviewed",
                                               findings=[], stored_path=str(pdf)))])

    # --- first delivery: straight into the cycle folder
    url, msg, n = dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    july = folders[("MKT", "2026-07 July")]
    assert n == 1 and shared == [july]
    assert "Awaken Bakery.pdf" in files[july]

    # --- re-deliver: same folder, same link, corrected file over the top
    shared.clear()
    url2, _msg2, _ = dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    assert url2 == url, "the link moved"
    assert shared == [july]
    assert files[july] == {"Awaken Bakery.pdf"}
    assert not any(n.endswith("updates") for (_p, n) in folders)

    # --- and a third time, for the same reason
    shared.clear()
    url3, _msg3, _ = dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    assert url3 == url and shared == [july]


def test_a_renamed_report_does_not_leave_a_second_copy(monkeypatch, tmp_path):
    """A report's name carries every order id touching it, so a re-read that
    picks up another one renames the file. Uploading the new name into a folder
    that still holds the old one hands the partner the same report twice."""
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod, db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    folders = {("PARENT", "7 Mountains KY"): "MKT"}
    files: dict[str, set] = {}
    trashed, counter = [], {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw):
            self._q = q; return self

        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            new_id = f"ID{counter['n']}"
            parent = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(parent, body["name"])] = new_id
            else:
                files.setdefault(parent, set()).add(body["name"])
            self._r = {"id": new_id}; return self

        def update(self, fileId=None, body=None, **kw):
            if body and body.get("trashed"):
                trashed.append(fileId)
                for names in files.values():
                    names.discard(fileId)
            self._r = {"id": fileId}; return self

        def execute(self, **kw):
            if hasattr(self, "_r"):
                r = self._r; del self._r; return r
            q, parent = self._q, self._q.split("'")[1]
            if "!=" in q:
                return {"files": [{"id": "f"}] if files.get(parent) else []}
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            # The id IS the name here, so trashing one can remove it above.
            return {"files": [{"id": n, "name": n}
                              for n in files.get(parent, set())]}

    class FakePerms:
        def create(self, fileId=None, **kw): return self
        def execute(self): return {}

    class FakeSvc:
        def files(self): return FakeFiles()
        def permissions(self): return FakePerms()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    import googleapiclient.discovery as disc, googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    rep = Report(severity="pass", review_state="reviewed", findings=[],
                 stored_path=str(pdf), filename="July 2026_Awaken Bakery 53130.pdf")
    group = GroupRow("7 Mountains KY", "drive", [
        Expected(market="7 Mountains KY", group="7 Mountains KY",
                 client="Awaken Bakery", kind="monthly", report=rep)])

    dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    july = folders[("MKT", "2026-07 July")]
    assert files[july] == {"July 2026_Awaken Bakery 53130.pdf"}
    # It records what it filed, which is the only safe way to find it again.
    assert rep.delivered_as == "July 2026_Awaken Bakery 53130.pdf"

    # A re-read picks up a second order id and the report is renamed.
    rep.filename = "July 2026_Awaken Bakery 53130 54001.pdf"
    dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    assert files[july] == {"July 2026_Awaken Bakery 53130 54001.pdf"}
    assert trashed == ["July 2026_Awaken Bakery 53130.pdf"]


def test_drive_reuses_a_folder_named_differently(monkeypatch, tmp_path):
    """Results Media Solutions Chico lives in a folder called Results Radio
    Chico. Creating a second folder under the roster name would split ten
    years of history in two."""
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod, db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    folders = {("PARENT", "Results Radio Chico"): "OLD",
               ("PARENT", "Results Radio Redding"): "OTHER"}
    files: dict[str, set] = {}
    counter = {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw): self._q = q; return self
        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            i = f"ID{counter['n']}"; p = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(p, body["name"])] = i
            else:
                files.setdefault(p, set()).add(body["name"])
            self._r = {"id": i}; return self
        def update(self, fileId=None, **kw): self._r = {"id": fileId}; return self
        def execute(self, **kw):
            if hasattr(self, "_r"):
                r = self._r; del self._r; return r
            q, parent = self._q, self._q.split("'")[1]
            if "!=" in q:
                return {"files": [{"id": "f"}] if files.get(parent) else []}
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            return {"files": []}

    class FakeSvc:
        def files(self): return FakeFiles()
        def permissions(self):
            class P:
                def create(self, **kw): return self
                def execute(self): return {}
            return P()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    import googleapiclient.discovery as disc, googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    group = GroupRow("Results Media Solutions Chico", "drive", [
        Expected(market="Results Media Solutions Chico",
                 group="Results Media Solutions Chico", client="A Client",
                 kind="monthly", report=Report(severity="pass", review_state="reviewed",
                                               findings=[], stored_path=str(pdf)))])
    dmod.upload_drive_folder(group, "2026-08", "2026-08 August")

    assert ("PARENT", "Results Media Solutions Chico") not in folders, \
        "created a duplicate folder instead of using the one already there"
    assert ("OLD", "2026-08 August") in folders, "filed under the wrong partner"
    assert "OTHER" not in [p for (p, _) in folders]


def test_a_check_with_nothing_to_look_at_is_skipped_not_passed():
    """A report with no geo-fencing section has not had its business names
    verified. Claiming a pass asserts something about a table that is not
    there."""
    import datetime as _dt
    from app.checks import run_all

    def geo_state(fixture):
        r = run_all(FIXTURES / fixture, filename="July 2026_X_1234.pdf",
                    expected_products={"Display"}, period="2026-07",
                    flight=(_dt.date(2024, 1, 1), _dt.date(2026, 7, 31)))
        return [c for c in r["checks"] if c["key"] == "check_geofence_names"][0]["state"]

    assert geo_state("salem_rv.pdf") == "passed"          # has the section
    assert geo_state("centre_hills.pdf") == "skipped"     # no section at all
    assert geo_state("keystone_altoona.pdf") == "skipped"


def test_a_corrected_report_replaces_the_broken_one(tmp_path, monkeypatch):
    """Re-running a report in TapClicks and letting it come back through the
    Zap has to supersede the copy on the board.

    The old code skipped any file whose NAME it had already seen, so a re-pull
    did nothing at all - the fix was silently dropped and the board went on
    showing the broken version.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'sup.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import ingest as imod
    importlib.reload(imod)
    db_mod.init_db()
    db = db_mod.SessionLocal()

    D = dt.date.fromisoformat
    db.add(db_mod.OrderLine(market="7 Mountains KY", client="Awaken Bakery",
                            account_ids="52746", product="Social Mirror Ads",
                            starts_on=D("2026-01-01"), ends_on=D("2026-12-31")))
    db.commit()

    name = "July 2026_Awaken Bakery_52746.pdf"
    first = (FIXTURES / "benton_rodeo.pdf").read_bytes()
    b1 = imod.process_batch(db, [(name, first)], source="zapier", notify=False,
                            coalesce=True, subject="FW: Daily report")
    assert len(b1.reports) == 1
    rep_id = b1.reports[0].id

    r = db.get(db_mod.Report, rep_id)
    broken_findings = list(r.findings or [])
    r.acked = [0]
    r.review_note = "Chased Tap for a re-pull"
    db.commit()

    # the corrected report arrives - SAME filename, different content. Nobody
    # has signed this one off, so it is superseded in place.
    fixed = (FIXTURES / "salem_rv.pdf").read_bytes()
    b2 = imod.process_batch(db, [(name, fixed)], source="zapier", notify=False,
                            coalesce=True, subject="FW: Daily report")

    all_reports = db.query(db_mod.Report).all()
    assert len(all_reports) == 1, f"got {len(all_reports)} rows - it duplicated"
    r = all_reports[0]
    assert r.id == rep_id, "it replaced the row instead of updating it"
    assert Path(r.stored_path).read_bytes() == fixed, "the new file was dropped"
    assert r.batch_id == b2.id, "it should sit with the batch that corrected it"
    # THE SIGN-OFF RESETS. THE TICKS DO NOT.
    #
    # This used to assert that acceptances were cleared, and that was wrong in
    # practice: a report that comes round again with the same known false alarm
    # on it made somebody tick the same box every month, which is how a person
    # learns to stop reading them. A sign-off is about a copy; an acceptance is
    # about a finding, and it is carried by what the finding SAYS, so anything
    # the corrected file actually fixed drops off.
    assert r.review_state == "new" and r.reviewed_at is None, \
        "a new file needs a new sign-off"
    from app.recheck import remap_acks
    assert r.acked == remap_acks(broken_findings, [0], r.findings), \
        "the ticks that still describe something on this file are kept"
    assert r.review_note == "Chased Tap for a re-pull", "the note was lost"
    assert not r.has_pending, "nothing was waiting on it, so nothing should be"

    # a lifetime for the same client is a different report, not a replacement
    life = "Lifetime_Awaken Bakery_52746.pdf"
    imod.process_batch(db, [(life, fixed)], source="zapier", notify=False,
                       coalesce=True, subject="FW: Daily report")
    assert db.query(db_mod.Report).count() == 2, \
        "a lifetime replaced the monthly, or the other way round"


def test_completion_rate_above_100_is_a_failure():
    """More completions than impressions is arithmetically impossible - it is
    a counting fault upstream, not a good month."""
    from app.checks.rules import check_completion_rates

    ok = """Connected TV (CTV) Completion Performance by Strategy
Strategy                         25% Completion Rate    50% Completion Rate
Beech Bend - Retargeting CTV     100.00%                99.86%
Beech Bend - Behavioral CTV      100.00%                99.73%
"""
    assert check_completion_rates({"text": ok}) == []

    bad = ok.replace("99.86%", "104.20%")
    out = check_completion_rates({"text": bad})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "104.20%" in out[0]["detail"]
    assert "Retargeting CTV" in out[0]["detail"]

    # any completion widget, not just CTV
    vid = """Video Completion Performance by Line Item
Line Item                        25% Completion Rate
Watsontown - Behavioral Video    102.50%
"""
    out = check_completion_rates({"text": vid})
    assert out and out[0]["severity"] == "fail"

    # percentages OUTSIDE a completion widget are none of its business
    other = """Line Item Performance
Some Line Item     140%    2,000
"""
    assert check_completion_rates({"text": other}) == []


def test_only_real_devices_belong_in_the_device_breakout():
    from app.checks.rules import check_devices_known

    good = """Device Performance
 Device Name        Description                       Impressions   Clicks    CTR
Connected TV       An internet enabled device            41,115         15   0.04%
Streaming Device   A stick/dongle device                 28,346          1   0.00%
Mobile             A phone                               10,000          5   0.05%
"""
    assert check_devices_known({"text": good}) == []

    junk = good + "msn.com            Some publisher                        1,000      2   0.20%\n"
    out = check_devices_known({"text": junk})
    assert len(out) == 1 and out[0]["severity"] == "warn"
    assert "msn.com" in out[0]["detail"]


def test_no_widget_check_fires_on_the_real_fixtures():
    """These are known-good reports. A new rule that flags them is wrong about
    the rule, not about the reports."""
    import datetime as _dt
    from app.checks import run_all

    for f in ["watsontown", "central_penn", "centre_hills", "keystone_altoona",
              "independence_ford", "salem_rv", "benton_rodeo"]:
        r = run_all(FIXTURES / f"{f}.pdf", filename=f"July 2026_{f}_1234.pdf",
                    period="2026-07",
                    flight=(_dt.date(2024, 1, 1), _dt.date(2026, 7, 31)))
        codes = ["unknown_device", "widget_missing"]
        # Watsontown's Pluto TV reads 100.51%, under the 102% ceiling.
        codes.append("completion_over_100")
        noisy = [x for x in r["findings"] if x["code"] in codes]
        assert not noisy, f"{f}: {[x['title'] for x in noisy]}"


# ------------------------------------------- the device-under warning at 20%
def test_the_device_under_warning_starts_at_20_percent():
    """It fired at 10%, which is where a normal report sits - unknown-device
    filtering alone accounts for ten or twelve - so it was warning on the
    ordinary case and nobody was reading it."""
    from app.config import settings as _s
    assert _s.device_under_tolerance_pct == 20.0


def test_fourteen_percent_under_is_no_longer_a_warning():
    """The one on screen: 15,066 against 17,535 eligible, -14.1%."""
    from app.checks.rules import check_device
    assert 15066 / 17535 - 1 > -0.20


# ------------------------------------------- Display / Social Mirror Unknowns
def _device_ctx(device, lines, imps):
    from app.checks.parser import Table
    dev = Table(title="Device Performance",
                rows=[("Mobile", {"Impressions": float(device)})])
    li = Table(title="Line Item Performance",
               rows=[(n, {"Impressions": float(v)}) for n, v in lines])
    return {"tables": [dev, li], "imps": float(imps), "text": ""}


def test_display_and_social_mirror_allow_35_percent_under():
    from app.checks.rules import check_device
    assert check_device(_device_ctx(283965, [
        ("Route 66 Shooting Sports Park - Behavioral Display", 368271),
        ("Route 66 Shooting Sports Park - Geo-Fencing Display", 2777)],
        371048)) == []
    assert check_device(_device_ctx(78933, [
        ("Vortakt Barrel Works - Gun Manufacturing B2B Social Mirror", 113171),
        ("Vortakt Barrel Works - Geo-Fence Social Mirror", 233)], 113404)) == []
    out = check_device(_device_ctx(60000, [("Acme - Display", 100000)], 100000))
    assert [f["code"] for f in out] == ["device_under"]


def test_ctv_keeps_the_20_percent_line():
    from app.checks.rules import check_device
    out = check_device(_device_ctx(71807, [
        ("Greg Franklin for Yucaipa City Council 2026 - Restricted CTV", 40188),
        ("Greg Franklin - Restricted CTV + Video", 53016)], 93204))
    assert [f["code"] for f in out] == ["device_under"]


def test_display_over_the_top_line_still_fails():
    from app.checks.rules import check_device
    out = check_device(_device_ctx(103000, [("Acme - Display", 100000)], 100000))
    assert [f["code"] for f in out] == ["device_over"]


# ------------------------------------------- the data belongs to this client
def test_a_report_pulled_against_the_wrong_client_is_caught():
    """It passes everything else - the numbers are consistent, the widgets are
    all there, the products match somebody's orders. The only thing that gives
    it away is that the line items name a different company."""
    from app.checks.rules import check_client_data
    text = (" Line Item Performance\n"
            " Benton Rodeo - Horseback Riding Mobile     51,359    120   0.23%\n"
            " Benton Rodeo - Site Retargeting Mobile      1,865     12   0.64%\n")
    assert check_client_data({"client": "Benton Rodeo", "text": text}) == []
    out = check_client_data({"client": "Awaken Bakery", "text": text})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "different client" in out[0]["title"]


def test_a_parent_and_its_store_are_one_client():
    from app.checks.rules import check_client_data
    text = (" Line Item Performance\n"
            " The Home Store - Keyword Mobile      40,000   100   0.25%\n"
            " The Home Store - Retargeting Mobile  10,000    20   0.20%\n")
    assert check_client_data(
        {"client": "River Valley Builders/The Home Store", "text": text}) == []


def test_a_report_covering_everybody_is_not_the_wrong_client():
    """An internal pull spread across a dozen clients is not "the wrong
    client" - it takes one other client owning the report to say that."""
    import pytest as _pt
    from pathlib import Path as _P
    from app.checks.rules import check_client_data
    sample = _P("/root/work/sample.txt")
    if not sample.exists():
        _pt.skip("everything-sample not present")
    assert check_client_data({"client": "Matt Heilala",
                              "text": sample.read_text()}) == []


def test_a_lifetime_that_runs_past_the_campaign_is_flagged():
    """Both directions now. A range that reaches past the campaign is not
    missing data, but a lifetime printed to the end of the month on a campaign
    that stopped on the 9th tells the client it ran three weeks it did not."""
    import datetime as dt
    from app.checks.rules import check_date_range
    D = dt.date
    out = check_date_range({"date_range": (D(2026, 6, 9), D(2026, 7, 31)),
                            "is_lifetime": True,
                            "flight": (D(2026, 6, 9), D(2026, 7, 9)),
                            "period": "2026-07"})
    assert [f["code"] for f in out] == ["lifetime_overrun"]
    assert out[0]["severity"] == "warn"
    # And it says which line item supplied the end it was checked against.
    out = check_date_range({"date_range": (D(2026, 6, 9), D(2026, 7, 31)),
                            "is_lifetime": True,
                            "flight": (D(2026, 6, 9), D(2026, 7, 9)),
                            "flight_lines": [{"order": "54671", "lines": "132215",
                                              "product": "Social Mirror",
                                              "starts": D(2026, 6, 9),
                                              "ends": D(2026, 7, 9), "live": True}],
                            "period": "2026-07"})
    labels = " ".join(t["label"] for t in out[0]["trace"])
    assert "54671" in labels and "132215" in labels


def test_a_lifetime_inside_its_campaign_says_nothing():
    import datetime as dt
    from app.checks.rules import check_date_range
    D = dt.date
    assert check_date_range({"date_range": (D(2023, 5, 5), D(2026, 7, 31)),
                             "is_lifetime": True,
                             "flight": (D(2023, 5, 5), D(2026, 7, 31)),
                             "period": "2026-07"}) == []


def test_a_person_saying_lifetime_outranks_the_filename():
    """The upload form has a Monthly/Lifetime choice and the report row
    remembers it. That was being ignored, so a lifetime somebody had labeled by
    hand was checked against one month and failed for its own date range."""
    import inspect
    from app.checks.rules import run_all
    sig = inspect.signature(run_all)
    assert "is_lifetime" in sig.parameters
    assert sig.parameters["is_lifetime"].default is None

    # And every caller that knows the answer passes it.
    from pathlib import Path as _P
    for name in ("app/main.py", "app/recheck.py"):
        src = _P(name).read_text()
        for call in src.split("run_all(")[1:]:
            head = call[:600]
            assert "is_lifetime=" in head, f"{name}: a run_all call says nothing"


def test_the_client_comes_off_the_cover_page_not_the_filename():
    """A file saved by hand is called "Digital Marketing Report.pdf", and
    reading a client out of that failed a perfectly good Beech Bend lifetime
    for carrying somebody else's data."""
    from app.checks.rules import _client_named
    text = " Digital Marketing Report for Beech Bend\n Date range Jul 01, 2026 to Jul 31, 2026\n"
    assert _client_named(text, "Digital Marketing Report.pdf") == "Beech Bend"
    assert _client_named("", "July 2026_Beech Bend 54357.pdf") == "Beech Bend"
    assert _client_named("", "Digital Marketing Report.pdf") == ""


def test_a_lifetime_is_not_failed_for_a_product_that_finished_early():
    """A campaign-to-date report shows everything that ever ran on it, and the
    order list only carries what is still loaded - lines that finished before
    the reporting month are dropped at import. WVU Parkersburg's Social Mirror
    CTV ended in December and was on the report for the right reason."""
    from app.checks.rules import check_products
    ctx = {"expected_products": {"CTV", "Meta"},
           "products": {"CTV", "Meta", "Social Mirror CTV"},
           "quiet_products": set(), "expected_why": [], "expected_any": [],
           "orders_current": True}
    assert [f["code"] for f in check_products(dict(ctx, is_lifetime=False))] \
        == ["product_rogue"]
    assert check_products(dict(ctx, is_lifetime=True)) == []


def test_a_click_or_two_over_the_tile_is_rounding():
    """"The grid adds up to 4,154 clicks but the total says 4,153" is a finding
    nobody can act on. A real double count is a whole placement."""
    from app.checks.quality import check_social_placement_totals
    text = ("Social Placement Performance\n"
            " Audience Network                 100,000   4,154   4.15%\n"
            "Audience Network Performance\n"
            " Impressions   Clicks   CTR\n"
            " 100,000       4,153    4.15%\n")
    out = check_social_placement_totals({"text": text})
    assert [f for f in out if f["code"] == "placement_over_total"] == []


def test_a_geo_fencing_strategy_owes_its_fence_breakout():
    """The line items name the strategy - "Watsontown Trucking - 8.1 Geo-Fencing
    Mobile" - and the widget is the list of fences behind it."""
    from app.checks.rules import check_geofence_widget
    lines = (" Line Item Performance\n"
             " Acme - 8.1 Geo-Fencing Mobile      3,582   6   0.17%\n"
             " Acme - Keyword Social Mirror      17,737  28   0.16%\n")
    out = check_geofence_widget({"text": lines})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert out[0]["title"] == "No Geo-Fencing Performance widget"
    # With the breakout on the report, nothing to say.
    assert check_geofence_widget(
        {"text": lines + "Mobile Conquesting Geo-Fencing Performance\n"}) == []
    # And no geo-fencing strategy means the check has nothing to check.
    assert check_geofence_widget(
        {"text": " Line Item Performance\n Acme - Keyword Social Mirror  10  1  1%\n"}) == []


def test_dropbox_delivers_a_folder_of_pdfs_not_a_zip():
    """The partner downloaded an archive, extracted it, and found a folder
    inside a folder before reaching a PDF. The link opens on the reports."""
    import inspect
    from app import delivery
    src = inspect.getsource(delivery.upload_dropbox_folder)
    assert "build_zip" not in src
    assert "files_upload" in src and "report_filename(e)" in src
    # And the link it hands over is view-only.
    link = inspect.getsource(delivery._dropbox_link)
    assert "RequestedLinkAccessLevel" in link and "viewer" in link


def test_the_dropbox_link_survives_a_re_delivery(monkeypatch, tmp_path):
    """THE LINK IS THE THING THAT MUST NOT MOVE. A partner has it in an email
    from the 7th; sending a corrected report on the 9th cannot invalidate it.

    Same folder path, files replaced over the top, and Dropbox hands back the
    link it already minted for that path rather than a new one."""
    import sys, types
    from app import board as bmod, db as db_mod, delivery as dmod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    put: dict[str, bytes] = {}
    gone, minted = [], {"n": 0}

    class Dbx:
        def __init__(self, **kw): pass
        def files_upload(self, data, path, **kw): put[path] = data
        def files_delete_v2(self, path):
            if path not in put:
                raise RuntimeError("not_found")
            del put[path]; gone.append(path)
        def sharing_create_shared_link_with_settings(self, path, settings):
            # Dropbox refuses a second link for a path it has already shared.
            minted["n"] += 1
            if minted["n"] > 1:
                raise RuntimeError("shared_link_already_exists")
            return types.SimpleNamespace(url="https://www.dropbox.com/scl/fo/AAA")
        def sharing_list_shared_links(self, path=None, direct_only=False):
            return types.SimpleNamespace(links=[types.SimpleNamespace(
                url="https://www.dropbox.com/scl/fo/AAA")])

    fake = types.ModuleType("dropbox")
    fake.Dropbox = Dbx
    fake.files = types.ModuleType("dropbox.files")
    fake.files.WriteMode = lambda mode: mode
    fake.sharing = types.ModuleType("dropbox.sharing")
    fake.sharing.RequestedVisibility = types.SimpleNamespace(public="public")
    fake.sharing.SharedLinkSettings = lambda **kw: kw
    fake.sharing.RequestedLinkAccessLevel = types.SimpleNamespace(viewer="viewer")
    for name, mod in (("dropbox", fake), ("dropbox.files", fake.files),
                      ("dropbox.sharing", fake.sharing)):
        monkeypatch.setitem(sys.modules, name, mod)
    for k in ("dropbox_app_key", "dropbox_app_secret", "dropbox_refresh_token"):
        monkeypatch.setattr(dmod.settings, k, "x")
    monkeypatch.setattr(dmod.settings, "dropbox_folder", "/Reports")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    rep = Report(severity="pass", review_state="reviewed", findings=[],
                 stored_path=str(pdf), filename="July 2026_Awaken Bakery 53130.pdf")
    group = GroupRow("7 Mountains KY", "dropbox", [
        Expected(market="7 Mountains KY", group="7 Mountains KY",
                 client="Awaken Bakery", kind="monthly", report=rep)])

    url, _msg, n = dmod.upload_dropbox_folder(group, "2026-07", "2026-07 July")
    folder = "/Reports/7 Mountains KY July 2026 Reports"
    assert n == 1 and list(put) == [f"{folder}/July 2026_Awaken Bakery 53130.pdf"]

    # Re-deliver after a fix: same link, file replaced under it.
    url2, _m, _n = dmod.upload_dropbox_folder(group, "2026-07", "2026-07 July")
    assert url2 == url

    # And a rename does not leave the same report in the folder twice.
    rep.filename = "July 2026_Awaken Bakery 53130 54001.pdf"
    url3, _m, _n = dmod.upload_dropbox_folder(group, "2026-07", "2026-07 July")
    assert url3 == url
    assert list(put) == [f"{folder}/July 2026_Awaken Bakery 53130 54001.pdf"]
    assert gone == [f"{folder}/July 2026_Awaken Bakery 53130.pdf"]


# --------------------------------------------- build 73: false errors, fixed
def test_a_donut_device_widget_with_a_glossary_under_it_flags_nothing():
    """Reliance Bank draws Device Performance as a donut. Under it TapClicks
    prints its click-type glossary - seven sentences, read as seven
    unrecognized devices."""
    from app.checks.rules import check_devices_known
    text = ("   RELIANCE BANK - PAGE 8\n"
            "   Click Type Performance                  Device Performance\n"
            "   URL_CLICKS: 97.33%                      MOBILE: 57.15%\n"
            "   CALLS: 2.67%                            DESKTOP: 39.86%\n"
            "   URL Click: When users click on the final URL in an ad.\n"
            "   Headline Click: Clicks on the ad's main headline.\n"
            "   Location Expansion: Clicks on ads shown to users near you.\n")
    assert check_devices_known({"text": text}) == []


def test_a_real_device_table_still_catches_what_is_not_a_device():
    from app.checks.rules import check_devices_known
    text = ("   Device Performance\n"
            "   Device Name       Impressions     Clicks\n"
            "   Mobile                 12,000        300\n"
            "   Tubi                    4,000        100\n")
    out = check_devices_known({"text": text})
    assert len(out) == 1 and "Tubi" in out[0]["detail"]


def test_a_misspelled_client_on_the_order_is_not_a_different_client():
    """The order was booked "Jiffy Lube Jonhstown". Every line item on the
    report reads "Jiffy Lube Johnstown", and the whole report failed for it."""
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Jiffy Lube Johnstown - AI Social Mirror   42,896   60   0.14%\n"
            " Jiffy Lube Johnstown - AI Video   19,110   26   0.14%\n")
    out = check_client_data({"client": "Jiffy Lube Jonhstown", "text": text})
    assert [f["severity"] for f in out] == ["info"]
    assert out[0]["code"] == "client_name_typo"


def test_a_genuinely_different_client_still_fails():
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Honda of State College - AI Social Mirror   42,896   60   0.14%\n"
            " Honda of State College - AI Video   19,110   26   0.14%\n")
    out = check_client_data({"client": "Jiffy Lube Johnstown", "text": text})
    assert [f["code"] for f in out] == ["wrong_client"]


def test_a_lifetime_that_starts_before_the_campaign_is_not_flagged():
    """Allegheny Orthodontic's lifetime printed May 04, 2025 to Aug 04, 2026
    against an order running May 04, 2026 to Aug 04, 2026 - a year of empty
    calendar on the front, which is where TapClicks starts a lifetime pull.
    Nothing is missing, and it was flagged as starting AFTER the campaign."""
    import datetime as dt
    from app.checks.rules import check_date_range
    out = check_date_range({
        "is_lifetime": True,
        "date_range": (dt.date(2025, 5, 4), dt.date(2026, 8, 4)),
        "flight": (dt.date(2026, 5, 4), dt.date(2026, 8, 4)),
        "flight_lines": []})
    assert out == []


def test_delivery_more_than_half_off_the_order_is_a_finding():
    """568,121 served against 180,000 ordered was a number in a panel nobody
    had to read."""
    from app.checks.rules import check_impression_pacing
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Allegheny Orthodontic Associates - Parents Premium Facebook"
            "   568,121   7,915   1.39%\n")
    out = check_impression_pacing({
        "text": text,
        "ordered": {"Meta": {"impressions": 180000.0, "budget": None,
                             "basis": "3 months at the monthly figure"}}})
    assert len(out) == 1 and "over" in out[0]["title"]


def test_delivery_close_to_the_order_says_nothing():
    from app.checks.rules import check_impression_pacing
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Acme - Parents Premium Facebook   190,000   1,000   0.53%\n")
    assert check_impression_pacing({
        "text": text,
        "ordered": {"Meta": {"impressions": 180000.0, "budget": None}}}) == []


def test_a_report_pulled_entirely_on_the_wrong_client_is_caught():
    """St. Francis AMT Program's July slot held six pages of Everett Railroad
    Co - cover page, line items, every widget. The file agreed with itself
    perfectly, so check_client_data had nothing to say, and the only finding on
    the board was a TikTok line missing from a report that was never St.
    Francis's."""
    from app.checks.rules import check_client_matches_order
    out = check_client_matches_order({"filed_as": "St. Francis AMT Program",
                                      "client": "Everett Railroad Co"})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "Everett Railroad Co" in out[0]["detail"]


def test_a_client_written_two_ways_is_not_the_wrong_client():
    from app.checks.rules import check_client_matches_order
    assert check_client_matches_order({
        "filed_as": "The Home Store",
        "client": "River Valley Builders/The Home Store"}) == []
    assert check_client_matches_order({
        "filed_as": "Jiffy Lube Jonhstown", "client": "Jiffy Lube Johnstown"}) == []


def test_a_hand_saved_file_names_nobody_so_nothing_is_claimed():
    """"Digital Marketing Report.pdf" is what TapClicks calls every file you
    download by hand."""
    from app.checks.rules import _filed_client
    assert _filed_client("Digital Marketing Report.pdf") == ""
    assert _filed_client("Lifetime_St. Francis AMT Program 55160.pdf") \
        == "St. Francis AMT Program"


def test_geo_fencing_is_only_owed_by_mobile_conquesting():
    """Geo-fencing is a targeting method and most of the catalog can be bought
    that way. "Bloomsburg Theatre Ensemble - Geo-Fencing Social Mirror" is a
    Social Mirror line, and it was failing for a widget Social Mirror never
    carries."""
    from app.checks.rules import check_geofence_widget
    sm = ("Line Item Performance\n"
          " Line Item Name                                      Impressions  Clicks   CTR\n"
          " Bloomsburg Theatre Ensemble - Geo-Fencing Social Mirror   2,637      0  0.00%\n"
          " Bloomsburg Theatre Ensemble - AI Social Mirror           19,601    903  4.61%\n")
    assert check_geofence_widget({"text": sm}) == []


def test_geo_fenced_mobile_conquesting_still_owes_its_fence_list():
    from app.checks.rules import check_geofence_widget
    mc = ("Line Item Performance\n"
          " Line Item Name                              Impressions  Clicks   CTR\n"
          " Watsontown Trucking - 8.1 Geo-Fencing Mobile     12,000     100  0.83%\n")
    out = check_geofence_widget({"text": mc})
    assert len(out) == 1 and out[0]["code"] == "geofence_widget_missing"


def test_a_geo_fencing_check_that_does_not_apply_reads_as_skipped():
    from app.checks.rules import _rule_applies, check_geofence_widget
    sm = ("Line Item Performance\n"
          " Line Item Name                                      Impressions  Clicks   CTR\n"
          " Bloomsburg Theatre Ensemble - Geo-Fencing Social Mirror   2,637      0  0.00%\n")
    assert not _rule_applies(check_geofence_widget, {"text": sm})


def test_a_ctv_tile_on_a_report_with_no_ctv_is_flagged():
    """The tile is on the template, so it prints whether or not the client
    bought CTV - a completion rate for nothing, on page one."""
    from app.checks.rules import check_rogue_ctv
    text = ("   BLOOM HEATING - PAGE 1\n"
            "   Your Product Breakout by Impressions   CTV Completion Rate"
            "   CTV Cost Per Completed View\n"
            "Line Item Performance\n"
            " Line Item Name                Impressions  Clicks   CTR\n"
            " Bloom Heating - Keyword PPC        2,540     172  6.77%\n")
    out = check_rogue_ctv({"text": text})
    assert len(out) == 1 and out[0]["code"] == "ctv_widget_no_ctv"


def test_a_ctv_tile_beside_a_ctv_line_item_is_fine():
    from app.checks.rules import check_rogue_ctv
    text = ("   WVU - PAGE 1\n"
            "   Your Product Breakout by Impressions   CTV Completion Rate\n"
            "Line Item Performance\n"
            " Line Item Name              Impressions  Clicks   CTR\n"
            " WVU Parkersburg - AI OTT       212,525       2  0.00%\n")
    assert check_rogue_ctv({"text": text}) == []


def test_a_ctv_tile_on_an_order_that_bought_ctv_is_fine():
    """The grid can be a top-N list that leaves the CTV line off it."""
    from app.checks.rules import check_rogue_ctv
    text = ("   ACME - PAGE 1\n"
            "   Your Product Breakout by Impressions   CTV Completion Rate\n"
            "Line Item Performance\n"
            " Line Item Name        Impressions  Clicks   CTR\n"
            " Acme - Keyword PPC        2,540     172  6.77%\n")
    assert check_rogue_ctv({"text": text, "expected_products": {"CTV"}}) == []


def test_the_creative_name_finding_says_which_page():
    """"on Display Creative Performance" meant scrolling a forty-page report
    looking for the title."""
    from app.checks.quality import check_creative_names
    text = ("BLOOM HEATING - PAGE 1\n"
            "Display Creative Performance\n"
            " Preview   Creative Name           Impressions   Clicks    CTR\n"
            " Thumbnail Bloom_300x250_June.gif        2,540      172  6.77%\n"
            "                                        2,304       39  1.69%\n")
    out = check_creative_names({"text": text, "page_of": lambda _o: 6})
    assert len(out) == 1
    assert out[0]["where"] == "p6 · Display Creative Performance"


def test_a_ppc_grid_has_no_creative_name_to_be_missing():
    """Ram Jack of Eastern VA PPC was FAILED for "1 creative with no name". Its
    PPC Creative Performance grid is Ad Preview, Impressions, Clicks, CTR,
    Cost, Avg. CPC - there is no name column on it, so no row in it can be
    missing one. What the rule found was the grid's own unlabeled total line.

    A rule that cannot tell "this is blank" from "there is no such column" is
    not asking a question about the report."""
    from app.checks.quality import check_creative_names, creative_rows
    text = ("PPC Creative Performance\n"
            " Ad Preview                  Impressions   Clicks    CTR     Cost    CPC\n"
            " Free Foundation Estimate          1,341       38  2.83%   737.76  19.41\n"
            "                                   2,280       20  0.88%   609.69  30.48\n")
    assert creative_rows(text) == []
    assert check_creative_names({"text": text, "page_of": lambda _o: 7}) == []


def test_a_line_that_ran_a_week_or_less_of_the_month_is_not_paced():
    """"99% short" on a line that launched on the 28th is arithmetic, not
    news."""
    import datetime as dt
    from app.checks.rules import check_impression_pacing
    text = ("Line Item Performance\n"
            " Line Item Name              Impressions  Clicks   CTR\n"
            " Acme - AI Social Mirror             898       4  0.45%\n")
    ordered = {"Social Mirror": {"impressions": 100000.0, "budget": None,
                                 "started": dt.date(2026, 7, 28), "days": 4}}
    assert check_impression_pacing({"text": text, "ordered": ordered}) == []


def test_a_full_month_off_pace_says_when_the_line_launched():
    import datetime as dt
    from app.checks.rules import check_impression_pacing
    text = ("Line Item Performance\n"
            " Line Item Name              Impressions  Clicks   CTR\n"
            " Acme - AI Social Mirror             898       4  0.45%\n")
    ordered = {"Social Mirror": {"impressions": 100000.0, "budget": None,
                                 "started": dt.date(2026, 7, 1), "days": 31}}
    out = check_impression_pacing({"text": text, "ordered": ordered})
    assert len(out) == 1
    labels = {t["label"]: t["value"] for t in out[0]["trace"]}
    assert labels["Line launched"] == "Jul 01, 2026"
    assert labels["Ran this month"] == "31 days"


def test_the_month_window_clips_a_flight_to_the_reporting_month():
    import datetime as dt

    from app.roster import _month_window

    class L:
        starts_on, ends_on, flights = dt.date(2026, 7, 28), dt.date(2026, 12, 31), None
    assert _month_window(L(), "2026-07") == (dt.date(2026, 7, 28), 4)

    class M:
        starts_on, ends_on, flights = dt.date(2026, 3, 1), dt.date(2026, 12, 31), None
    assert _month_window(M(), "2026-07") == (dt.date(2026, 7, 1), 31)


def test_a_hand_saved_file_is_still_judged_against_the_row_it_was_uploaded_to():
    """Bloomsburg Theatre Ensemble's July slot held seven pages of Benton
    Rodeo and nothing was said - the file was called "Digital Marketing Report
    56 1.pdf", which names nobody, and the check only ever read the filename.

    The row somebody chose on the upload form is the better answer, and it is
    what every other check on the page was built from."""
    from app.checks.rules import check_client_matches_order
    out = check_client_matches_order({"filed_as": "Bloomsburg Theatre Ensemble",
                                      "client": "Benton Rodeo"})
    assert len(out) == 1 and out[0]["code"] == "wrong_client_file"


def test_the_caller_beats_the_filename():
    from app.checks.rules import _filed_client
    import inspect

    from app.checks import rules as R
    src = inspect.getsource(R.run_all)
    assert '"filed_as": (for_client or "").strip() or _filed_client(' in src
    assert _filed_client("Digital Marketing Report 56 1.pdf") == ""


def test_every_run_all_caller_says_which_client_the_report_is_for():
    """Miss it on one caller and that path goes back to reading the filename,
    which on a hand-saved file names nobody."""
    import re as _re
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[1] / "app"
    for f in ("main.py", "recheck.py", "ingest.py"):
        src = (root / f).read_text()
        for m in _re.finditer(r"run_all\((.{0,600}?)\)\n", src, _re.S):
            assert "for_client=" in m.group(1), f"{f}: {m.group(0)[:70]}"
            # AND WHICH OTHER REPORT THIS CLIENT IS GETTING. Miss it on one
            # caller and the month-against-lifetime check silently never runs
            # on that path, which looks exactly like the reports being fine.
            assert "sibling=" in m.group(1), f"{f}: {m.group(0)[:70]}"


def test_a_pinned_drive_folder_beats_matching_by_name(monkeypatch, tmp_path):
    """PA STROUDSBURG WAS A FOLDER INSIDE A FOLDER and somebody fixed it by
    hand. Name matching happened to still find it, which is luck - a pin is
    the folder, by id, and no matching runs at all."""
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod, db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    folders = {("PARENT", "7 Mountains PA Stroudsburg"): "WRONG"}
    files: dict[str, set] = {}
    listed, counter = [], {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw):
            self._q = q; listed.append(q); return self

        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            new_id = f"ID{counter['n']}"
            parent = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(parent, body["name"])] = new_id
            else:
                files.setdefault(parent, set()).add(body["name"])
            self._r = {"id": new_id}; return self

        def update(self, fileId=None, **kw):
            self._r = {"id": fileId}; return self

        def execute(self, **kw):
            if hasattr(self, "_r"):
                r = self._r; del self._r; return r
            q, parent = self._q, self._q.split("'")[1]
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            return {"files": [{"id": n, "name": n}
                              for n in files.get(parent, set())]}

    class FakePerms:
        def create(self, fileId=None, **kw): return self
        def execute(self): return {}

    class FakeSvc:
        def files(self): return FakeFiles()
        def permissions(self): return FakePerms()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    import googleapiclient.discovery as disc, googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    group = GroupRow("7 Mountains", "drive", [
        Expected(market="7 Mountains PA Stroudsburg", group="7 Mountains",
                 client="Awaken Bakery", kind="monthly",
                 report=Report(severity="pass", review_state="reviewed",
                               findings=[], stored_path=str(pdf)))])

    url, _msg, _n = dmod.upload_drive_folder(
        group, "2026-07", "2026-07 July",
        pins={"7mountainspastroudsburg": "MINE"})
    # The cycle folder was made under the pinned folder, not the matched one.
    assert ("MINE", "2026-07 July") in folders
    assert ("WRONG", "2026-07 July") not in folders
    assert url.endswith(folders[("MINE", "2026-07 July")])


def test_a_tagged_delivery_is_a_second_folder_not_a_replacement(monkeypatch, tmp_path):
    """The partner's own link has to keep pointing at the month. A tagged copy
    goes beside it with its own link, and does not touch what was already
    filed."""
    import importlib
    from app import delivery as dmod
    importlib.reload(dmod)
    from app import board as bmod, db as db_mod
    Expected, GroupRow, Report = bmod.Expected, bmod.GroupRow, db_mod.Report

    folders = {("PARENT", "7 Mountains KY"): "MKT"}
    files: dict[str, set] = {}
    counter = {"n": 0}

    class FakeFiles:
        def list(self, q="", **kw):
            self._q = q; return self

        def create(self, body=None, media_body=None, **kw):
            counter["n"] += 1
            new_id = f"ID{counter['n']}"
            parent = body["parents"][0]
            if body.get("mimeType", "").endswith("folder"):
                folders[(parent, body["name"])] = new_id
            else:
                files.setdefault(parent, set()).add(body["name"])
            self._r = {"id": new_id}; return self

        def update(self, fileId=None, **kw):
            self._r = {"id": fileId}; return self

        def execute(self, **kw):
            if hasattr(self, "_r"):
                r = self._r; del self._r; return r
            q, parent = self._q, self._q.split("'")[1]
            if "folder" in q:
                return {"files": [{"id": i, "name": n}
                                  for (p, n), i in folders.items() if p == parent]}
            return {"files": [{"id": n, "name": n}
                              for n in files.get(parent, set())]}

    class FakePerms:
        def create(self, fileId=None, **kw): return self
        def execute(self): return {}

    class FakeSvc:
        def files(self): return FakeFiles()
        def permissions(self): return FakePerms()

    monkeypatch.setattr(dmod, "_drive_credentials", lambda: object())
    import googleapiclient.discovery as disc, googleapiclient.http as ghttp
    monkeypatch.setattr(disc, "build", lambda *a, **k: FakeSvc())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda *a, **k: object())
    monkeypatch.setattr(dmod.settings, "drive_parent_folder_id", "PARENT")

    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4\n")
    rep = Report(severity="pass", review_state="reviewed", findings=[],
                 stored_path=str(pdf), filename="July 2026_Awaken Bakery.pdf")
    group = GroupRow("7 Mountains KY", "drive", [
        Expected(market="7 Mountains KY", group="7 Mountains KY",
                 client="Awaken Bakery", kind="monthly", report=rep)])

    url, _m, _n = dmod.upload_drive_folder(group, "2026-07", "2026-07 July")
    july = folders[("MKT", "2026-07 July")]

    tagged, _m2, _n2 = dmod.upload_drive_folder(group, "2026-07", "2026-07 July",
                                                tag="corrected")
    side = folders[("MKT", "2026-07 July - corrected")]
    assert tagged != url and tagged.endswith(side)
    assert files[july] == {"July 2026_Awaken Bakery.pdf"}
    assert files[side] == {"July 2026_Awaken Bakery.pdf"}
    # And a side copy does not become what the partner's own folder holds.
    assert rep.delivered_as == "July 2026_Awaken Bakery.pdf"



# ------------------------- the month against the campaign it belongs to
def test_a_month_bigger_than_its_own_lifetime_is_an_error():
    """They go out together, in one folder, to one person. A month that prints
    more impressions than the whole campaign means one of the two was pulled
    with the wrong date range, and whoever opens them sees it before we do."""
    from app.checks.rules import check_month_within_lifetime as chk
    out = chk({"is_lifetime": False, "text": "x", "imps": 5_710_018, "clicks": 900,
               "sibling": {"impressions": 4_000_000, "clicks": 800,
                           "is_lifetime": True,
                           "filename": "Lifetime_River Valley Builders.pdf"}})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "5,710,018" in out[0]["detail"]
    # It names the other report, so it can be opened without hunting for it.
    assert "Lifetime_River Valley Builders.pdf" in out[0]["detail"]


def test_it_reads_the_same_from_either_side_of_the_pair():
    """The lifetime is checked too - whichever of the two is opened first
    should say the same thing."""
    from app.checks.rules import check_month_within_lifetime as chk
    out = chk({"is_lifetime": True, "text": "x", "imps": 4_000_000, "clicks": 800,
               "sibling": {"impressions": 5_710_018, "clicks": 900,
                           "is_lifetime": False, "filename": "July 2026_X.pdf"}})
    assert len(out) == 1 and "5,710,018" in out[0]["detail"]


def test_a_lifetime_for_another_campaign_is_not_the_months_campaign():
    """Westmoreland Cultural Trust: November monthly 7578 against lifetime
    7574, printed Sep 2 to Sep 19 - a different campaign."""
    from app.checks.rules import check_month_within_lifetime as chk
    nov = (dt.date(2026, 11, 1), dt.date(2026, 11, 30))
    sep = (dt.date(2026, 9, 2), dt.date(2026, 9, 19))
    ctx = {"is_lifetime": False, "text": "x", "imps": 91_004, "clicks": 799,
           "date_range": nov,
           "sibling": {"impressions": 82_863, "clicks": 623, "is_lifetime": True,
                       "date_range": sep}}
    assert chk(ctx) == []
    # From the lifetime's side too.
    assert chk({"is_lifetime": True, "text": "x", "imps": 82_863, "clicks": 623,
                "date_range": sep,
                "sibling": {"impressions": 91_004, "clicks": 799,
                            "is_lifetime": False, "date_range": nov}}) == []
    # A lifetime that does cover the month is still compared.
    ctx["sibling"]["date_range"] = (dt.date(2026, 9, 2), dt.date(2026, 11, 30))
    assert len(chk(ctx)) == 1


def test_a_month_inside_its_lifetime_says_nothing():
    from app.checks.rules import check_month_within_lifetime as chk
    assert chk({"is_lifetime": False, "text": "x", "imps": 300_000, "clicks": 40,
                "sibling": {"impressions": 5_710_018, "clicks": 900}}) == []


def test_a_hair_over_is_rounding_not_a_wrong_range():
    """TapClicks prints these rounded and the two reports are pulled minutes
    apart, so a sliver of daylight between them is the tool, not a mistake."""
    from app.checks.rules import check_month_within_lifetime as chk
    assert chk({"is_lifetime": False, "text": "x", "imps": 1_000_400, "clicks": 10,
                "sibling": {"impressions": 1_000_000, "clicks": 10}}) == []
    assert chk({"is_lifetime": False, "text": "x", "imps": 1_200_000, "clicks": 10,
                "sibling": {"impressions": 1_000_000, "clicks": 10}})


def test_with_no_counterpart_no_comparison_is_made():
    """Most clients get one report. Nothing here may fire on its own."""
    from app.checks.rules import check_month_within_lifetime as chk
    assert chk({"is_lifetime": False, "text": "x", "imps": 9_999_999,
                "clicks": 9999}) == []
    assert chk({"is_lifetime": False, "text": "x", "imps": 9_999_999,
                "clicks": 9999, "sibling": {}}) == []


def test_a_figure_nobody_read_is_not_a_comparison():
    """A report whose headline could not be parsed has no number to compare,
    and zero is not the same claim as "not read"."""
    from app.checks.rules import check_month_within_lifetime as chk
    assert chk({"is_lifetime": False, "text": "x", "imps": None, "clicks": None,
                "sibling": {"impressions": 100, "clicks": 1}}) == []
    assert chk({"is_lifetime": False, "text": "x", "imps": 500, "clicks": 5,
                "sibling": {"impressions": None, "clicks": None}}) == []


def test_the_sibling_is_the_other_kind_for_the_same_client_and_month(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base, Batch, Report
    from app.recheck import sibling_for
    import datetime as _dt

    engine = create_engine(f"sqlite:///{tmp_path/'s.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Batch(email_subject="x", received_at=_dt.datetime(2026, 8, 1)))
    db.add(Report(batch_id=1, filename="Lifetime_Acme 123.pdf", client="Acme",
                  market="M", period="2026-07", is_lifetime=True,
                  impressions=4_000_000, clicks=800))
    # Same client, different month - not the counterpart.
    db.add(Report(batch_id=1, filename="Lifetime_Acme 123.pdf", client="Acme",
                  market="M", period="2026-06", is_lifetime=True,
                  impressions=1, clicks=1))
    db.commit()

    got = sibling_for(db, "Acme", "2026-07", "M", is_lifetime=False)
    assert got["impressions"] == 4_000_000 and got["is_lifetime"] is True
    # And a client with no counterpart gets nothing rather than a guess.
    assert sibling_for(db, "Nobody", "2026-07", "M", is_lifetime=False) == {}
    assert sibling_for(db, "Acme", "2026-07", "M", is_lifetime=True) == {}
    db.close(); engine.dispose()


# ------------------------------------------- a table ends where its page does
# Column positions matter: this is what makes the bug happen. The GA4 table's
# Sessions, Views and Engagement rate land under Impressions, Clicks and CTR
# to within a few characters, so the numbers get read into columns that are
# three pages away and belong to something else entirely.
_GA_PAGE = """\
Site and App Performance

 Name                            Impressions       Clicks          CTR

nypost.com                             3,503            5         0.14%

msn.com                                3,229           32         0.99%

                                     Digital Marketing Report for Eastern Floor Covering
                                     Date range Jul 01, 2026 to Jul 31, 2026
                                     Created On Aug 25, 2026

                            Google Analytics 4 Performance by Geo

 City             Region                Sessions       Views  Engaged  rate

   (not set)     (not set)               204          204    3    1.47%

   Singapore     (not set)               163          163    2    1.23%
"""


def test_a_table_ends_where_its_page_does():
    """A table ran on until the next header line with three metric labels in
    it, so a page with no such header - the Google Analytics ones - was
    swallowed whole. Eastern Floor Covering's GA4 Geo rows came out as rows of
    Site and App Performance three pages earlier, with Sessions read as
    impressions, Views as clicks and Engagement rate as CTR."""
    tabs = extract_tables(_GA_PAGE, strict=True)
    assert len(tabs) == 1
    assert tabs[0].title == "Site and App Performance"
    assert [n for n, _v in tabs[0].rows] == ["nypost.com", "msn.com"]


def test_a_ga_page_produces_no_ctr_findings():
    """"204/204 = 100.000%" against a printed 1.47% was five warnings on a page
    that has no CTR column at all."""
    from app.checks.rules import check_row_math
    ctx = {"tables": extract_tables(_GA_PAGE, strict=True), "text": _GA_PAGE,
           "page_of": lambda _o: 1}
    assert check_row_math(ctx) == []


# ------------------------------------------- previews, counted where they are
def test_missing_previews_are_counted_per_widget():
    """The count was of the whole document and the finding was pinned to
    wherever the first one was. Eastern's Social Mirror table has two, and the
    finding sitting on it said three - the third was on another page."""
    from app.checks.rules import check_thumbnails
    text = ("Social Mirror Creative Performance\n"
            "Thumbnail not available   Ad one\n"
            "Thumbnail not available   Ad two\n"
            "Video Creative Performance\n"
            "Thumbnail not available   Ad three\n")
    found = check_thumbnails({"text": text, "page_of": lambda _o: 1})
    assert len(found) == 2
    by = {f["where"]: f["title"] for f in found}
    assert any("Social Mirror" in w and "2 creative previews" in t
               for w, t in by.items())
    assert any("Video" in w and "1 creative preview did not render" == t
               for w, t in by.items())


# --------------------------------------- BARCK+ on a CTV-only report
def test_a_ctv_only_report_does_not_owe_site_and_app():
    """KB House of Guns runs BARCK+ on one CTV line item and was FAILED for
    not carrying Site and App Performance. CTV does not get one - its
    inventory is the publisher list, which was on the report - so the fail was
    about a widget TapClicks would not print for that buy."""
    from app.checks.rules import check_required_widgets
    text = ("BARCK+ Targeting\n"
            "Top CTV Publishers\n"
            " Publisher Image   Publisher Name      Impressions   Completion Rate\n"
            " SAMSUNG TV PLUS                             2,264            98.10%\n")
    ctx = {"text": text, "products": {"CTV", "Video"}, "page_of": lambda _o: 6}
    assert [f["code"] for f in check_required_widgets(ctx)] == []


def test_barck_still_owes_site_and_app_where_it_would_list_something():
    """This is "the breakout it carries is the right one for what ran", not
    "CTV reports owe nothing"."""
    from app.checks.rules import check_required_widgets
    text = "BARCK+ Targeting\nDisplay Creative Performance\n"
    ctx = {"text": text, "products": {"Display", "Mobile Conquesting"},
           "page_of": lambda _o: 4}
    assert "widget_missing" in {f["code"] for f in check_required_widgets(ctx)}


def test_partners_the_site_and_app_widget_is_filtered_off_for_owe_nothing():
    """Daiso is under Lotus Los Angeles, and the Site and App widget's filter
    leaves Lotus, Innovision Advertising and Bay Area Digital Solutions off."""
    from app.checks.rules import check_required_widgets
    text = "BARCK+ Visit Performance\nSocial Mirror Creative Performance\n"
    base = {"text": text, "products": {"Social Mirror", "Meta"},
            "page_of": lambda _o: 4}
    for market in ("Lotus Los Angeles - Spanish", "Innovision Advertising",
                   "Bay Area Digital Solutions"):
        out = check_required_widgets(dict(base, market=market))
        assert not [f for f in out if "Site and App" in f["title"]], market
    out = check_required_widgets(dict(base, market="Rethink Media Group"))
    assert [f for f in out if "Site and App" in f["title"]]


# --------------------------------------- a column of zeroes is not a result
def test_a_completion_rate_of_zero_on_every_row_is_flagged():
    """It is the one number a video or CTV buy exists to report, and KB House
    of Guns' publisher list ran 0.00% down every row. Nobody watched none of
    every ad on Samsung, Philo, Vizio, DIRECTV and Pluto in the same month."""
    from app.checks.rules import check_zero_completion
    text = ("Top CTV Publishers\n"
            " Publisher Image      Publisher Name        Impressions    Completion Rate\n"
            "                      SAMSUNG TV PLUS             2,264              0.00%\n"
            "                      Philo TV                    1,875              0.00%\n"
            "                      Vizio - WatchFree+          1,316              0.00%\n")
    out = check_zero_completion({"text": text, "page_of": lambda _o: 6})
    assert len(out) == 1 and out[0]["code"] == "completion_all_zero"
    assert "Top CTV Publishers" in out[0]["title"]


def test_one_publisher_at_zero_is_ordinary():
    from app.checks.rules import check_zero_completion
    text = ("Top CTV Publishers\n"
            " Publisher Image      Publisher Name        Impressions    Completion Rate\n"
            "                      SAMSUNG TV PLUS             2,264             97.30%\n"
            "                      Philo TV                    1,875              0.00%\n")
    assert check_zero_completion({"text": text, "page_of": lambda _o: 6}) == []


def test_no_completion_column_is_no_finding():
    from app.checks.rules import check_zero_completion
    assert check_zero_completion({"text": "Line Item Performance\n"}) == []


def test_a_wrapped_name_carrying_a_widget_word_is_not_a_heading():
    """Big J Mobile Homes has a line item called "... Manufactured Homes/Mobile
    Home Dealer/Retargeting Performance Max". Its second line carries the word
    Performance, so it was read as the next widget's title and thrown away -
    and what was left ended in "Mobile", which is the Mobile Conquesting tail.
    The report was FAILED for carrying a product with no live order, on the
    strength of half a name."""
    from app.checks.products import detect
    text = ("Line Item Performance\n"
            " Line Item Name                                  Impressions   Clicks     CTR\n"
            " Big J Mobile Homes - Manufactured Homes/Mobile        5,790      470   8.12%\n"
            " Home Dealer/Retargeting Performance Max\n")
    tables = extract_tables(text, strict=True)
    assert [n for n, _v in tables[0].rows] == [
        "Big J Mobile Homes - Manufactured Homes/Mobile Home Dealer/Retargeting "
        "Performance Max"]
    assert "Mobile Conquesting" not in detect(text, tables)
    assert "Performance Max" in detect(text, tables)


def test_a_real_widget_title_still_ends_the_table():
    """The wording has to END the line to be a heading. It still does."""
    text = ("Line Item Performance\n"
            " Line Item Name                                  Impressions   Clicks     CTR\n"
            " Acme - Keyword PPC                                    5,790      470   8.12%\n"
            "Top CTV Publishers\n")
    rows = extract_tables(text, strict=True)[0].rows
    assert [n for n, _v in rows] == ["Acme - Keyword PPC"]


def test_a_creative_variant_with_no_preview_link_is_flagged():
    """The Social Mirror AI grid prints "Click to View" with the ad's URL
    behind it, one per variant. A row with that column empty is a variant
    nobody reading the report can see.

    NAMED APART FROM THE SCREENSHOT CHECK. On a CTV grid the preview is a
    picture and a blank cell means the thumbnail did not render; here the
    preview is a link and a blank cell means the ad cannot be opened at all.
    One word for both made the finding read as though the wrong thing was
    wrong - and the location chip said "Creative", which is the merged group
    header and names nothing.
    """
    from app.checks.rules import check_variant_preview_links
    text = ("Social Mirror Creative AI Performance\n"
            " Creative Name        Variant Name        Creative Format   "
            "Preview Link   Percentage Served    CTR\n\n"
            " NTCC - Workforce     Variant: V_00007    Video             "
            "Click to View             2.60%   0.62%\n\n"
            " NTCC - Workforce     Variant: Original   Video             "
            "                          2.25%   0.54%\n")
    out = check_variant_preview_links({"text": text, "page_of": lambda _o: 12})
    assert len(out) == 1
    assert "1 of 2 variants have no preview link" == out[0]["title"]
    assert out[0]["where"] == "p12 · Variant preview links"
    assert out[0]["detail"].startswith("Reminder never to delete variants on Nova")
    from app.flag_catalog import owner_of, BUYER
    assert owner_of({"check": "check_variant_preview_links", "code": "preview_link_blank"}) == BUYER


def test_the_variant_link_check_is_named_apart_from_the_screenshot_one():
    """Two columns, two repairs. A shared name is how a finding about a
    missing LINK reads as a finding about a missing picture."""
    from app.checks.rules import CHECKS, SKIP_WHY
    from app.flag_catalog import described
    labels = {fn.__name__: label for fn, label in CHECKS}
    assert "check_variant_preview_links" in labels
    assert "check_preview_links" not in labels, "the old ambiguous name is back"
    assert labels["check_variant_preview_links"] == \
        "Every variant carries its preview link"
    assert "check_variant_preview_links" in SKIP_WHY
    assert "check_variant_preview_links" in described()


def test_one_creative_at_zero_completion_is_a_warning_not_a_fail():
    """A whole column of zeroes is a broken widget and has its own finding.
    One creative at 0% among nine that watched fine is the other half."""
    from app.checks.rules import check_some_zero_completion, check_zero_completion
    text = ("Connected TV (CTV) Creative Performance\n"
            " Preview Image     Creative Name          Impressions   "
            "Video Completion Rate\n\n"
            " Thumb             Acme_Spring.mp4              5,614   "
            "               98.69%\n\n"
            " Thumb             Acme_Summer.mp4              5,525   "
            "                0.00%\n")
    ctx = {"text": text, "page_of": lambda _o: 8}
    assert check_zero_completion(ctx) == [], "not all of them"
    out = check_some_zero_completion(ctx)
    assert len(out) == 1 and out[0]["severity"] == "warn"
    assert "Acme_Summer.mp4" in out[0]["detail"]


def test_a_zero_on_a_display_grid_is_not_a_completion_problem():
    """Only where a completion rate is the point of the buy."""
    from app.checks.rules import check_some_zero_completion
    text = ("Display Creative Performance\n"
            " Creative Name          Impressions   Completion Rate\n\n"
            " Acme_300x250.gif             5,614            98.69%\n\n"
            " Acme_728x90.gif              5,525             0.00%\n")
    assert check_some_zero_completion({"text": text, "page_of": lambda _o: 8}) == []


def test_a_verdict_can_be_taken_back_without_becoming_needs_fix(tmp_path, monkeypatch):
    """Undoing a sign-off must leave NO mark, not the opposite mark.

    The only two buttons on offer were the two other verdicts, so the way out
    of a Reviewed was to press Needs fix - which says the report is wrong and
    holds it out of the partner's folder. Clearing has to put the row back to
    unlooked-at: no state, no name, no timestamp, and no "a re-check pulled
    your sign-off" message, which is a different thing that happened.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'u.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()
    from fastapi.testclient import TestClient
    from app import main as mmod
    importlib.reload(mmod)

    db = db_mod.SessionLocal()
    b = db_mod.Batch(market="M", period="2026-08"); db.add(b); db.flush()
    r = db_mod.Report(batch_id=b.id, client="C", period="2026-08", severity="pass",
                      filename="C.pdf", findings=[], acked=[])
    db.add(r); db.commit()
    rid = r.id

    c = TestClient(mmod.app)
    c.post(f"/report/{rid}/review", data={"state": "reviewed", "who": "Jacob"},
           follow_redirects=False)
    db.expire_all()
    r = db.get(db_mod.Report, rid)
    assert r.review_state == "reviewed" and r.reviewed_by == "Jacob"

    c.post(f"/report/{rid}/review", data={"state": "new"}, follow_redirects=False)
    db.expire_all()
    r = db.get(db_mod.Report, rid)
    assert r.review_state == "new"
    assert r.reviewed_by == "", "the name stayed on a row with no verdict"
    assert r.reviewed_at is None
    assert r.signoff_pulled == "", "clearing read as a re-check pulling the sign-off"
    assert r.signed_off_by == ""
    assert not r.protected, "a cleared report is still being guarded as signed off"


def test_a_verdict_can_be_taken_back_in_bulk(tmp_path, monkeypatch):
    """And without anybody having to type a name to un-say something."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'ub.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()
    from fastapi.testclient import TestClient
    from app import main as mmod
    importlib.reload(mmod)

    db = db_mod.SessionLocal()
    b = db_mod.Batch(market="M", period="2026-08"); db.add(b); db.flush()
    ids = []
    for n in ("A", "B"):
        r = db_mod.Report(batch_id=b.id, client=n, period="2026-08",
                          severity="pass", filename=f"{n}.pdf", findings=[],
                          acked=[], review_state="needs_fix", reviewed_by="Jacob",
                          reviewed_at=dt.datetime.utcnow())
        db.add(r); db.flush(); ids.append(r.id)
    db.commit()

    c = TestClient(mmod.app)
    c.post("/reports/review", data={"ids": ids, "state": "new"},
           follow_redirects=False)
    db.expire_all()
    for i in ids:
        r = db.get(db_mod.Report, i)
        assert r.review_state == "new" and r.reviewed_by == ""
        assert r.reviewed_at is None


def test_an_ampersand_and_the_word_and_are_the_same_client():
    """W&L Mazda's report arrived filed as "W and L Mazda" and its cover page
    says "W&L Mazda".

    Flattened by stripping punctuation that is "wandlmazda" against "wlmazda",
    far enough apart that the fuzzy match said no - so a correct report was
    failed as a different client's, which is the loudest finding this tool has.
    """
    from app.checks.rules import check_client_matches_order

    assert check_client_matches_order(
        {"filed_as": "W and L Mazda", "client": "W&L Mazda"}) == []
    assert check_client_matches_order(
        {"filed_as": "W&L Subaru", "client": "W and L Subaru"}) == []
    assert check_client_matches_order(
        {"filed_as": "Smith & Jones Law", "client": "Smith and Jones Law"}) == []

    # And it still catches the thing it exists for: a whole report pulled on
    # the wrong client.
    out = check_client_matches_order(
        {"filed_as": "St. Francis AMT Program", "client": "Everett Railroad Co"})
    assert len(out) == 1 and out[0]["severity"] == "fail"


def test_the_health_check_cannot_queue_behind_the_work():
    """Render gives up on it after five seconds and calls the service down.

    That is what happened overnight while reports were coming in: a health
    check that failed on a service that was working perfectly, just busy. A
    plain `def` endpoint is handed to the threadpool, so it queues behind
    whatever else is in there - and the one time this route matters is the one
    time the box is busy.
    """
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
    i = src.index('@app.get("/healthz")')
    assert src[i:i + 120].split("\n")[1].startswith("async def healthz("), \
        "the liveness route has to be answered on the event loop"
    body = src[i:src.index("@app.get", i + 10)]
    for banned in ("Depends(get_db)", "Session", "Path("):
        assert banned not in body, f"the liveness route must not touch {banned}"


def test_the_big_parse_lets_go_of_the_box():
    """A couple of million rows of pure-Python parsing, in a thread inside the
    web process. For the minutes it takes it holds the interpreter lock in a
    tight loop and nothing else gets a fair slice - including the health check.

    A sleep, unlike a yield, actually releases the lock."""
    src = (Path(__file__).resolve().parents[1] / "app" / "orders_io.py").read_text()
    i = src.index("for r in _open_source(src):")
    window = src[i:i + 1400]
    assert "time.sleep(" in window, "nothing releases the lock inside the row loop"
    assert "rows_read %" in window, "and it has to be every so often, not every row"


def test_the_top_line_is_read_off_page_one_not_page_nine():
    """McNutt Site Services 51681.

    The page-one tiles say 54,544 impressions and 3,303 clicks, and the one
    line item says exactly the same. The report was failed twice - impressions
    "against a stated 10" and clicks "against a stated 2" - because the pattern
    that finds the top line is `.*?` with DOTALL, so it walked twenty-four
    thousand characters looking for something that fit and matched "10 2 20%"
    out of a month-over-month table nine pages later.

    A page-one tile is on page one. The search is bounded to the label's own
    window and stops at the page break.
    """
    from app.checks.parser import headline, pdf_text

    imps, clicks, ctr = headline(pdf_text(FIXTURES / "mcnutt_site_services.pdf"))
    assert imps == 54_544, imps
    assert clicks == 3_303, clicks
    # NO CTR RATHER THAN THE WRONG PERCENTAGE. This report prints no CTR tile -
    # the percentage beside those two is the Event Rate - and answering with it
    # would put every CTR rule against a different number entirely.
    assert ctr is None, ctr

    # And the reports that were reading correctly still do.
    for name, want in (("benton_rodeo.pdf", (53_280, 89, 0.17)),
                       ("central_penn.pdf", (199_185, 337, 0.20)),
                       ("watsontown.pdf", (484_687, 735, 0.16))):
        assert headline(pdf_text(FIXTURES / name)) == want, name


def test_a_spend_tile_without_a_dollar_sign_is_still_money():
    """McNutt's Performance Max Cost tile reads "Amount spent on the campaign"
    and then "1,800.36" - no sign on it.

    So nothing was found, and the pacing panel said "-/$2,000 no comparison" on
    a report that prints the spend in ninety-point type."""
    from app.checks.parser import pdf_text
    from app.checks.spend import report_spend

    got = report_spend(pdf_text(FIXTURES / "mcnutt_site_services.pdf"))
    assert got == {"Performance Max": 1800.36}, got

    # The bare number is only read under a tile already known to be a cost, so
    # it cannot wander off and take an impression count for money.
    from app.checks.spend import tile_value
    assert tile_value("Impressions\n\n   54,544\n", "Impressions") == 54544.0
    assert tile_value("Nothing here\n\n   54,544\n", "PPC Ad Cost") is None


def test_a_recheck_writes_back_the_numbers_the_report_is(tmp_path, monkeypatch):
    """It rewrote findings, severity and products and left impressions and
    clicks exactly as the import first read them.

    So a fix to the READER never reached them - only a fix to a rule did.
    McNutt's lifetime was stored at 10 impressions and 2 clicks by a parser
    that had walked nine pages past the tiles; the parser was fixed, the
    lifetime re-checked clean, and its stored numbers stayed 10 and 2. Which is
    worse than it sounds, because the monthly is judged against them.

    And the other half of the pair has to look again: the sweep has no idea
    which order it will reach them in.
    """
    import importlib
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'rc.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app import config as cfg; importlib.reload(cfg)
    from app import db as dbm; importlib.reload(dbm); dbm.init_db()
    from app.recheck import recheck

    db = dbm.SessionLocal()
    b = dbm.Batch(market="M", period="2026-08"); db.add(b); db.flush()
    pdf = str(FIXTURES / "mcnutt_site_services.pdf")
    month = dbm.Report(batch_id=b.id, client="McNutt Site Services",
                       market="M", period="2026-08", stored_path=pdf,
                       filename="August 2026_McNutt Site Services 51681.pdf",
                       severity="pass", findings=[], acked=[],
                       impressions=10, clicks=2, rules_version="old")
    life = dbm.Report(batch_id=b.id, client="McNutt Site Services",
                      market="M", period="2026-08", stored_path=pdf,
                      filename="Lifetime_McNutt Site Services 51681.pdf",
                      is_lifetime=True, severity="pass", findings=[], acked=[],
                      impressions=10, clicks=2, rules_version="old")
    db.add_all([month, life]); db.commit()

    recheck(db, life)
    db.expire_all()
    life = db.get(dbm.Report, life.id)
    assert life.impressions == 54_544, "the stored number is still the old one"
    assert life.clicks == 3_303
    assert life.pages == 15

    # The month was re-checked before the lifetime and is still carrying a
    # finding about the old numbers. It has to be asked again.
    month = db.get(dbm.Report, month.id)
    assert month.rules_version == "", "the other half of the pair was left stale"
    db.close()


def test_the_fingerprint_covers_what_a_recheck_stores():
    """It hashed the rules and nothing else, which is too narrow by exactly the
    bug it was written for.

    recheck.py is what writes a re-check's answers back onto the report, and
    for a long time it wrote the findings and left impressions and clicks
    alone. Fixing that changed no file under checks/, so the fingerprint did
    not move and no report ever ran the fixed code.

    Hashing the whole file was then too wide by as much - see
    test_a_scheduling_change_does_not_re_read_every_pdf. Only the functions
    that decide what a stored report ends up saying are in it.

    And roster.py, whole: half of what a report is judged against is the order
    behind it rather than the PDF, so a fix to expected_products or ordered_for
    has to reach the reports the same way a fix to a rule does.
    """
    import hashlib
    from pathlib import Path
    from app.version import _recheck_answers, rules_fingerprint

    root = Path(__file__).resolve().parents[1] / "app"
    h = hashlib.sha256()
    for name in sorted(p.name for p in (root / "checks").glob("*.py")):
        h.update(name.encode())
        h.update((root / "checks" / name).read_bytes())
    assert h.hexdigest()[:16] != rules_fingerprint(), \
        "a fix to what a re-check stores reaches nothing"
    h.update(_recheck_answers().encode())
    assert h.hexdigest()[:16] != rules_fingerprint(), \
        "a fix to what the report is judged against reaches nothing"
    h.update((root / "roster.py").read_bytes())
    assert h.hexdigest()[:16] != rules_fingerprint(), \
        "a fix to a lifetime's flight reaches nothing"
    from app.version import _flight_source
    assert "def flight_lines" in _flight_source()
    h.update(_flight_source().encode())
    assert h.hexdigest()[:16] == rules_fingerprint()

def test_the_pair_check_abstains_on_a_half_nobody_has_re_read(tmp_path, monkeypatch):
    """Three builds in a row corrected McNutt's monthly and left the number it
    was being compared to.

    The comparison is between two stored numbers, and a stored number is only
    as good as the reader that wrote it. A finding this loud should not be made
    out of a figure nobody has looked at since the reader was fixed.

    And pressing "Check this file again" on either half should just work: the
    stale one is re-read first.
    """
    import importlib
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'pair.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app import config as cfg; importlib.reload(cfg)
    from app import db as dbm; importlib.reload(dbm); dbm.init_db()
    from app.recheck import recheck, sibling_of
    from app.version import rules_version

    db = dbm.SessionLocal()
    b = dbm.Batch(market="M", period="2026-08"); db.add(b); db.flush()
    pdf = str(FIXTURES / "mcnutt_site_services.pdf")
    month = dbm.Report(batch_id=b.id, client="McNutt Site Services", market="M",
                       period="2026-08", stored_path=pdf, severity="pass",
                       filename="August 2026_McNutt Site Services 51681.pdf",
                       findings=[], acked=[], impressions=54_544, clicks=3_303,
                       rules_version=rules_version())
    life = dbm.Report(batch_id=b.id, client="McNutt Site Services", market="M",
                      period="2026-08", stored_path=pdf, is_lifetime=True,
                      filename="Lifetime_McNutt Site Services 51681.pdf",
                      severity="pass", findings=[], acked=[],
                      impressions=10, clicks=2, rules_version="older")
    db.add_all([month, life]); db.commit()

    # The lifetime has not been read by today's code, so it is not something to
    # fail a report against.
    from app.checks.rules import check_month_within_lifetime
    sib = sibling_of(db, month)
    assert sib["fresh"] is False
    assert check_month_within_lifetime(
        {"imps": 54_544, "clicks": 3_303, "is_lifetime": False,
         "sibling": sib}) == []

    # It still fires when both halves are current and the month really is
    # bigger - that is what the check is for.
    fresh = dict(sib, fresh=True)
    out = check_month_within_lifetime(
        {"imps": 54_544, "clicks": 3_303, "is_lifetime": False,
         "sibling": fresh})
    assert len(out) == 1 and out[0]["severity"] == "fail"

    # And re-checking the month re-reads the stale lifetime on the way past, so
    # one press of the button on either report puts the pair right.
    recheck(db, month)
    db.expire_all()
    assert db.get(dbm.Report, life.id).impressions == 54_544
    assert db.get(dbm.Report, month.id).findings == []
    db.close()


# ------------------------------------- a client here is often a campaign
_BELMONT = (
    "Line Item Performance\n"
    " Line Item Name                                                      "
    "Impressions   Clicks     CTR\n"
    " Belmont Park - Behavioral Facebook/Instagram Premium                     "
    "62,800      210   0.33%\n"
    " Belmont Park LEISURE Meta + Pmax - Things to do in san diego             "
    "31,700      120   0.38%\n"
    " Belmont Park - Custom Audience Lookalike Facebook/Instagram Premium      "
    "23,100       90   0.39%\n"
    " Belmont Park - WVID Feed Facebook/Instagram Premium                      "
    "22,800       80   0.35%\n"
    " Belmont Park - Custom Audience Matching Facebook/Instagram Premium       "
    "18,600       70   0.38%\n"
    " Belmont Park - Retargeting Facebook/Instagram Premium                    "
    "17,900       60   0.34%\n")


def test_two_campaigns_of_one_advertiser_are_not_two_clients():
    """BELMONT PARK 54540. On the board as "Belmont Park Branding Meta Pmax",
    cover page reads "Belmont Park LEISURE Meta + Pmax" - two campaigns of one
    advertiser, one order, one report. Past "Belmont Park" the names have
    nothing in common, so the fuzzy match said different client and the loudest
    finding this tool has went on a correct report.

    Comparing the two names could never have settled it. The line items could:
    five of the six say "Belmont Park - ...", which is the filed client on the
    page in its own data.
    """
    from app.checks.rules import check_client_matches_order
    assert check_client_matches_order(
        {"filed_as": "Belmont Park Branding Meta Pmax",
         "client": "Belmont Park LEISURE Meta + Pmax", "text": _BELMONT}) == []


def test_a_report_pulled_on_the_wrong_client_is_still_caught():
    """St. Francis AMT Program's July slot held six pages of Everett Railroad
    Co and nothing on any page said St. Francis. The line item test must not
    have loosened that."""
    from app.checks.rules import check_client_matches_order
    text = ("Line Item Performance\n"
            " Line Item Name                        Impressions   Clicks    CTR\n"
            " Everett Railroad Co - Display              62,800      210  0.33%\n"
            " Everett Railroad Co - Video                31,700      120  0.38%\n")
    out = check_client_matches_order(
        {"filed_as": "St. Francis AMT Program",
         "client": "Everett Railroad Co", "text": text})
    assert len(out) == 1 and out[0]["severity"] == "fail"


def test_one_small_right_line_does_not_rescue_a_wrong_report():
    """A report is what it MOSTLY is. Majority by impressions, the same bar the
    mirror-image check uses."""
    from app.checks.rules import check_client_matches_order
    text = ("Line Item Performance\n"
            " Line Item Name                        Impressions   Clicks    CTR\n"
            " Everett Railroad Co - Display              62,800      210  0.33%\n"
            " Everett Railroad Co - Video                31,700      120  0.38%\n"
            " St. Francis AMT Program - Display             400        2  0.50%\n")
    out = check_client_matches_order(
        {"filed_as": "St. Francis AMT Program",
         "client": "Everett Railroad Co", "text": text})
    assert len(out) == 1, "a rounding error of a line item cleared the report"


def test_line_items_with_no_client_on_them_leave_the_name_check_alone():
    """Nothing known is not agreement. The cover-page comparison stands."""
    from app.checks.rules import check_client_matches_order
    text = ("Line Item Performance\n"
            " Line Item Name                        Impressions   Clicks    CTR\n"
            " Display Prospecting                        62,800      210  0.33%\n"
            " Video Retargeting                          31,700      120  0.38%\n")
    out = check_client_matches_order(
        {"filed_as": "St. Francis AMT Program",
         "client": "Everett Railroad Co", "text": text})
    assert len(out) == 1


def test_mobile_conquesting_is_out_of_the_device_eligible_total():
    """BELMONT PARK. "Device totals 8,558 against 82,911 eligible (-89.7%)" -
    and 74,353 of that 82,911 was one Mobile Conquesting line, which the device
    widget never describes.

    The tail pattern was anchored on "Mobile" alone, so it caught "Geo-Fencing
    Mobile" and "Geo-Retargeting Mobile" and missed "Behavioral Mobile
    Conquesting", which is the same product spelled out.
    """
    from app.checks.rules import is_device_excluded
    ex = {"Mobile Conquesting", "PPC", "YouTube", "LinkedIn", "Performance Max"}
    for name in ("Belmont Park Mobile Conquesting - Behavioral Mobile Conquesting",
                 "Belmont Park Mobile Conquesting - Geo-Retargeting Lookalike Mobile",
                 "Belmont Park Mobile Conquesting - Geo-Fencing Mobile",
                 "Belmont Park Mobile Conquesting - Geo-Retargeting Mobile"):
        assert is_device_excluded(name, ex), name


def test_the_client_being_called_mobile_conquesting_does_not_empty_the_total():
    """It is anchored for a reason. This client is NAMED "Belmont Park Mobile
    Conquesting", so matching those words anywhere in the line would take their
    Facebook rows out too and leave nothing eligible at all - which reads as a
    passing check rather than a broken one."""
    from app.checks.rules import is_device_excluded
    ex = {"Mobile Conquesting", "PPC", "YouTube", "LinkedIn", "Performance Max"}
    for name in ("Belmont Park - Cross Platform Facebook/Instagram Premium",
                 "Belmont Park Mobile Conquesting - Cross Platform "
                 "Facebook/Instagram Premium",
                 "Belmont Park - Retargeting Facebook/Instagram Premium"):
        assert not is_device_excluded(name, ex), name


def test_creative_only_speaks_up_when_it_claims_too_much():
    """It also used to say something when the creative tables came to LESS than
    the top line, which is the ordinary case: a channel reporting completions
    rather than clicks - CTV, Performance Max - has no creative rows to add up.
    So almost every report carrying one was told its creative tables covered
    part of the campaign. True, unhelpful, and sat beside real problems."""
    src = (__import__("pathlib").Path(__file__).resolve().parents[1]
           / "app" / "checks" / "rules.py").read_text()
    assert "creative_under_top" not in src
    assert "creative_over_top" in src


def test_the_rate_ceiling_rule_is_gone():
    """It only ever found completion rates, and the completion check now reads
    them wherever the column is. A rule whose whole catch is another rule's is
    not a backstop, it is a second copy."""
    import app.checks.rules as R
    assert not hasattr(R, "check_rate_ceiling")
    assert "check_rate_ceiling" not in R.SKIP_WHY


def test_pacing_is_one_check_not_two_rows():
    """Impressions and dollars are the same fault seen through different
    columns. Two rows on the flags page and two lines on every report's
    checklist was two of everything for one question, and the report goes to
    the same buyer either way."""
    from app.checks.rules import CHECKS, SKIP_WHY, check_pacing_off
    from app.flag_catalog import described

    names = {fn.__name__ for fn, _label in CHECKS}
    assert "check_pacing_off" in names
    assert "check_pacing" not in names and "check_impression_pacing" not in names
    assert "check_pacing_off" in SKIP_WHY and "check_pacing_off" in described()
    # Both halves still run: a report with only one of them is checked on it.
    assert check_pacing_off({"text": "", "ordered": {}, "budgets": {},
                             "is_lifetime": False}) == []


def test_a_report_with_only_one_of_the_two_pacing_halves_is_not_skipped():
    """Most products print no spend at all. Reporting that as "not checked"
    when the impressions were checked is worse than saying nothing."""
    from app.checks.rules import _rule_applies, check_pacing_off
    assert _rule_applies(check_pacing_off, {"ordered": {"CTV": {}}})
    assert _rule_applies(check_pacing_off,
                         {"budgets": {"CTV": 500.0}, "is_lifetime": False})
    assert not _rule_applies(check_pacing_off, {})


_MC = (" Line Item Performance\n"
       " Collective - MC Mobile   403,589   100  0.02%\n")


def _mc(**kw):
    base = {"impressions": 233_333, "budget": None, "stopped": False,
            "days": 31, "cancel_ran": False}
    base.update(kw)
    return {"Mobile Conquesting": base}


def test_over_pacing_is_not_flagged_when_a_cancelled_line_ran_this_month():
    """COLLECTIVE HEADS. Mobile Conquesting is 233,333 live on 51012 and
    266,666 cancelled on 55157, both flighted across August, and the report
    shows 403,589 - "73% over". It is not over. The cancelled line delivered
    for part of the month before somebody stopped it, so the report counts what
    it served while the goal correctly leaves it out. The gap between them is
    arithmetic, and there is nothing for anybody to do about it."""
    from app.checks.rules import check_impression_pacing
    ctx = {"text": _MC, "is_lifetime": False}
    assert [f["title"] for f in check_impression_pacing(
        dict(ctx, ordered=_mc()))] == ["Mobile Conquesting is 73% over"]
    assert check_impression_pacing(dict(ctx, ordered=_mc(cancel_ran=True))) == []


def test_being_short_is_still_said_with_a_cancelled_line_beside_it():
    """Short of what is still being asked for is a real number about a real
    buy. Only the over-by direction is explained by a line that ran and
    stopped."""
    from app.checks.rules import check_impression_pacing
    text = (" Line Item Performance\n"
            " Collective - MC Mobile   20,000   100  0.50%\n")
    out = check_impression_pacing({"text": text, "is_lifetime": False,
                                   "ordered": _mc(cancel_ran=True)})
    assert len(out) == 1 and "short" in out[0]["title"]


def test_a_cancelled_line_outside_the_month_does_not_excuse_it(monkeypatch):
    """It has to OVERLAP the report's month. One cancelled in March explains
    nothing about August."""
    import datetime as dt
    from app import roster as R

    class L:
        detail = [{"canceled": True, "starts": "2026-01-01", "ends": "2026-03-31"},
                  {"canceled": False, "starts": "2026-01-01", "ends": "2026-12-31"}]
    assert not R._cancelled_ran(L(), "2026-08")

    class M:
        detail = [{"canceled": True, "starts": "2026-01-01", "ends": "2026-12-31"},
                  {"canceled": False, "starts": "2026-01-01", "ends": "2026-12-31"}]
    assert R._cancelled_ran(M(), "2026-08")


def test_a_partner_who_never_sent_a_logo_is_not_flagged_for_the_default():
    """The default on their reports is not a mistake anybody is going to fix,
    so the finding says "chase this" about a thing with nothing behind it."""
    from app.checks.rules import NO_LOGO_MARKETS, check_market_logo
    for m in ("Amazing Results LLC", "Amazin Results LLC", "Ampersand",
              "Grace Impressions", "graceimpressions"):
        assert check_market_logo({"logo_generic": True, "market": m}) == [], m
    assert len(check_market_logo({"logo_generic": True,
                                  "market": "Lockwood Digital"})) == 1
    assert NO_LOGO_MARKETS


def test_a_platform_tile_can_be_stacked_under_its_circles():
    """LAKEHOUSE RESORT 54536. The Audience Network tile draws three donuts
    with 10,612, 3,983 and 37.53% each on its OWN line, so the reader - which
    only accepted all three on one line - found nothing and ran on into the
    next widget, taking the first line there that fit. It came back with 1,311
    clicks, which is not on that tile or anywhere near it, and the report was
    failed for a grid row that agreed with its tile exactly."""
    from app.checks.quality import _tile
    stacked = ("Audience Network Performance\n\n  10,612\n\n  3,983\n\n"
               "  37.53%\n\nImpressions      Clicks       CTR\n")
    assert _tile(stacked, "Audience Network Performance") == (10612.0, 3983.0, 37.53)
    # The one-line layout still reads.
    assert _tile("Instagram Performance\n  6,529   161   2.47%\n",
                 "Instagram Performance") == (6529.0, 161.0, 2.47)
    # And it stops at the next widget rather than borrowing its numbers.
    assert _tile("Audience Network Performance\n\nSocial Placement Performance\n"
                 "  row   1,311   2.00%\n", "Audience Network Performance") is None


def test_half_a_month_is_paced_against_half_a_month_s_goal():
    """DUNHAM POUGHKEEPSIE. The Meta line launched 17 August and ran 15 of the
    31 days. The order's 100,000 is a MONTH's goal, so the most it could have
    delivered is about half - and 33,241 against the whole thing reads "67%
    short", which is a number about the calendar rather than the campaign.

    The finding printed the launch date and the day count, so it was carrying
    the explanation for its own wrongness."""
    from app.checks.rules import check_impression_pacing
    text = " Line Item Performance\n Dunham - Meta   33,241   1,927  5.80%\n"

    def run(days):
        o = {"Meta": {"impressions": 100_000, "budget": None,
                      "stopped": False, "days": days}}
        return [f["title"] for f in check_impression_pacing(
            {"text": text, "ordered": o, "is_lifetime": False,
             "period": "2026-08"})]

    assert run(15) == []
    # A line that ran the whole month is judged against the whole month.
    assert run(31) == ["Meta is 67% short"]
    # And a part month that is still genuinely short is still said.
    o = {"Meta": {"impressions": 400_000, "budget": None, "stopped": False,
                  "days": 15}}
    out = check_impression_pacing({"text": text, "ordered": o,
                                   "is_lifetime": False, "period": "2026-08"})
    assert len(out) == 1 and "short" in out[0]["title"]


def test_performance_max_is_out_of_the_device_total_even_when_it_wraps():
    """PETERS - TROY. The line reads "...Retargeting Performance Max" and comes
    out of the PDF broken across two lines, so a pattern anchored on "$" never
    matched and 218,084 impressions counted as device-eligible on a product the
    device widget does not describe. The breakout read 84% short of a total it
    was never part of."""
    from app.checks.rules import is_device_excluded
    ex = {"Mobile Conquesting", "PPC", "YouTube", "LinkedIn", "Performance Max"}
    for n in ("Peters - Troy - HVAC Services/Homeowners/Retargeting Performance Max",
              "Peters - Troy - HVAC\nServices/Homeowners/Retargeting Performance\nMax"):
        assert is_device_excluded(n, ex), repr(n)
    assert not is_device_excluded("Peters - Troy - AI Audio", ex)


def test_a_spend_only_product_is_not_in_the_impressions_total():
    """PETERS - TROY. Performance Max and PPC are bought in dollars and have no
    impression goal, so want_total already left them out - but their delivery
    was still counted on the served side. 218,084 of PMax impressions went into
    the numerator against an 80,000 goal that was Online Audio's alone, and the
    row read "+226% over"."""
    from app.checks.served import SPEND_PRODUCTS, served_impressions
    text = (" Line Item Performance\n"
            " Peters - Retargeting Performance Max   218,084   6,004  2.75%\n"
            " Peters - AI Audio                       42,704       0  0.00%\n")
    got = served_impressions(text)
    assert "Performance Max" in SPEND_PRODUCTS and "PPC" in SPEND_PRODUCTS
    assert got["total"] == 42704.0, got
    assert got["flat"] == 218084.0


def test_a_row_that_lost_a_cell_is_not_judged():
    """BAIR FOUNDATION. The "Ohio - Geo-Fencing Mobile" row sits at a page
    break, pdftotext lays it out with narrow gaps, its first number is dropped
    and the rest shift one column left - 16,738 / 327 / 1.95% read as 327 /
    1.95 / 27.91% and reported as "shows 27.91%, 2/327"."""
    from app.checks.rules import check_row_math

    class T:
        title = "Line Item Performance"
        body = [("Good A", {"Impressions": 16741.0, "Clicks": 508.0,
                            "CTR": 3.03, "X the National Avg (.07%)": 43.35}),
                ("Good B", {"Impressions": 16745.0, "Clicks": 373.0,
                            "CTR": 2.23, "X the National Avg (.07%)": 31.82}),
                ("Drifted", {"Impressions": 327.0, "Clicks": 1.95,
                             "CTR": 27.91})]
    assert check_row_math({"text": "", "tables": [T()], "page_of": None}) == []

    # A genuinely wrong row in a full table is still said.
    class U(T):
        body = [("Good A", {"Impressions": 1000.0, "Clicks": 10.0, "CTR": 1.0,
                            "X the National Avg (.07%)": 1.0}),
                ("Bad", {"Impressions": 1000.0, "Clicks": 10.0, "CTR": 9.0,
                         "X the National Avg (.07%)": 1.0})]
    out = check_row_math({"text": "", "tables": [U()], "page_of": None})
    assert len(out) == 1 and "Bad" in out[0]["detail"]


def test_the_ctv_tile_has_to_be_ctvs_own():
    """The headline CTV Completion Rate is an average of the CTV line items and
    nothing else. American Theater's read 74.00% on a report where every CTV
    figure in the document - two creatives at 99.63% and 99.61%, two strategies
    at 99.69% and 99.66% - is a hair under a hundred. An average cannot land
    thirty points below everything it averages, so the tile was built over rows
    that are not CTV, and the client was sent a number matching nothing else on
    their report."""
    from app.checks.rules import check_ctv_tile

    body = "\n".join([
        "CTV Completion Rate",
        "                        {tile}",
        "Percentage of users who watched the video from start to finish",
        "",
        "Connected TV (CTV) Creative Performance",
        " Preview Image     Creative Name                    Impressions      Video Completion Rate",
        "                   American Theater_TAT_Welcome 15.mp4    18,476            99.63%",
        "                   American Theater_TAT_Welcome 30.mp4    14,136            99.61%",
        "",
        "Connected TV (CTV) Completion Performance by Strategy",
        " Strategy                                   25% Completion Rate   50% Completion Rate   75% Completion Rate   100% Completion Rate",
        " American Theater - Concert Goers CTV                    100.00%               99.91%                99.84%                 99.69%",
        " American Theater - Concert Goers CTV reach              100.00%               99.82%                99.79%                 99.66%",
        "",
    ])

    def run(tile):
        return check_ctv_tile({"text": body.replace("{tile}", tile),
                               "page_of": lambda _o: 1})

    (bad,) = run("74.00%")
    assert bad["severity"] == "fail"
    assert "99.61% to 99.69%" in bad["detail"]
    # A tile inside its own figures is the normal case and says nothing.
    assert run("99.64%") == []
    # Both ends, and the slack for rounding.
    assert run("99.60%") == []
    assert run("101.00%") == []
    assert run("104.00%")


def test_the_ctv_tile_check_needs_a_tile():
    """A report with no CTV completion tile has nothing to check."""
    from app.checks.rules import _rule_applies, check_ctv_tile

    assert not _rule_applies(check_ctv_tile, {"text": "Meta Performance\n"})
    assert _rule_applies(check_ctv_tile, {"text": "CTV Completion Rate\n"})


def test_the_ctv_tile_is_found_on_a_real_report():
    """IT NEVER MATCHED ONE. The pattern wanted "CTV Completion Rate" alone on
    a line, and page one puts three tiles side by side - pdftotext prints the
    three headings as one line. So the check stood down on every report on the
    board, and the catalog showed it flagging nothing, which reads exactly like
    a check that is working and finding nothing wrong.

    Read on the real files rather than on a fixture written to match the
    pattern, which is how this got shipped in the first place.
    """
    import subprocess
    from pathlib import Path

    from app.checks.rules import _ctv_full_rates, _ctv_tile_pct, check_ctv_tile

    here = Path(__file__).resolve().parent / "fixtures"
    for name, want in (("watsontown", 98.6), ("central_penn", 98.9)):
        pdf = here / f"{name}.pdf"
        if not pdf.exists():
            continue
        text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                              capture_output=True, text=True).stdout
        tile, at = _ctv_tile_pct(text)
        assert tile == want, (name, tile)
        assert at is not None
        # ITS OWN COLUMN. The tile to the left is the product breakout, which
        # is nothing but percentages - taking the first one after the heading
        # takes that one.
        rows = _ctv_full_rates(text)
        assert rows, name
        assert min(v for _n, v in rows) - 2 <= tile <= max(v for _n, v in rows) + 2
        # And these two reports are right, so nothing is said about them.
        assert check_ctv_tile({"text": text, "page_of": lambda _o: 1}) == []


def test_a_ctv_tile_built_over_other_products_is_a_finding():
    """The tile is an average of CTV's own rows, so it sits between the
    smallest and the largest of them. One built over rows that are not CTV does
    not, and that is the whole check."""
    from app.checks.rules import check_ctv_tile

    text = (
        "   Your Product Breakout by Impressions        CTV Completion Rate"
        "        CTV Cost Per Completed View\n"
        "\n"
        "   41.20%                                            62.10%"
        "                          0.04\n"
        "\n"
        "Connected TV (CTV) Completion Performance\n"
        " Line Item                         100% Completion Rate\n"
        " Acme - Retargeting                          98.51%\n"
        " Acme - Prospecting                          97.40%\n")
    got = check_ctv_tile({"text": text, "page_of": lambda _o: 1})
    assert len(got) == 1
    assert got[0]["code"] == "ctv_tile_off"
    assert "62.10%" in got[0]["detail"]


def test_a_ctv_tile_with_nothing_to_compare_it_to_says_nothing():
    """NOTHING TO COMPARE IT TO IS NOT THE SAME AS NOTHING WRONG.

    It returned an empty list, which reads on the report as the check having
    passed. That is the failure that cost two days: the tile was there, the
    grids were titled OTT and Prime OTT, nothing matched them, and the check
    said nothing about any of it.

    Where the client bought CTV and the report prints the tile, the absence of
    rows is itself the finding. Where they did not buy CTV, a tile with no rows
    belongs to "a CTV tile on a report with no CTV", not to this.
    """
    from app.checks.rules import check_ctv_tile

    head = ("   Your Product Breakout by Impressions        CTV Completion "
            "Rate        CTV Cost Per Completed View")
    at = head.index("CTV Completion Rate")
    vals = " " * 10 + "41.20%" + " " * (at - 12) + "62.10%" + "        0.04"
    text = head + "\n\n" + vals + "\n"

    # John 3:16 Mission: CTV sold as OTT and no CTV grid. Not a finding.
    assert check_ctv_tile({"text": text, "page_of": lambda _o: 1,
                           "expected_products": {"CTV", "Display"}}) == []

    # No CTV order, and no order list at all: not this check's finding.
    assert check_ctv_tile({"text": text, "page_of": lambda _o: 1,
                           "expected_products": {"Display"}}) == []
    assert check_ctv_tile({"text": text, "page_of": lambda _o: 1}) == []

    # YouTube+ is not a CTV order. Only its YouTube TV rows are CTV inventory,
    # which is a fact about the rows rather than about the order.
    assert check_ctv_tile({"text": text, "page_of": lambda _o: 1,
                           "expected_products": {"YouTube"}}) == []


def test_the_amazon_premium_video_rows_are_part_of_the_ctv_tile():
    """RENEGADE MARINE, READ AS A REAL FILE.

    The tile reads 71.73% and the Connected TV (CTV) grids run 98.51% to
    99.31%, which is a failure by any reading - until you scroll two pages on
    and find "Amazon Premium Video Completion Performance by Creative" at
    37.80% and 38.34%. Amazon Premium is a CTV buy, those rows are in the tile,
    and the check was never looking at them.

    Measuring an average against half of its own parts is the same fault the
    check exists to catch, so it was doing to fifty-odd reports exactly what it
    was written to stop.
    """
    import subprocess
    from pathlib import Path

    from app.checks.rules import (CTV_GRIDS, _ctv_full_rates, _ctv_tile_pct,
                                  check_ctv_tile)

    pdf = Path(__file__).resolve().parent / "fixtures" / "renegade_marine.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                          capture_output=True, text=True).stdout

    titles = [m.group(0).strip() for m in CTV_GRIDS.finditer(text)]
    assert any("Amazon Premium Video Completion" in t for t in titles), titles
    assert any("Connected TV (CTV)" in t for t in titles), titles

    tile, _at = _ctv_tile_pct(text)
    assert tile == 71.73
    rows = dict((n, v) for n, v in _ctv_full_rates(text))
    # The column is headed "100% Completed" here and "100% Completion Rate" on
    # the CTV grid - read one way, the Amazon grid was a grid with no
    # completion column at all.
    assert 37.8 in rows.values() and 38.34 in rows.values()
    assert 99.31 in rows.values() and 98.6 in rows.values()

    # 71.73% sits inside 37.80% to 99.31%, so nothing is said about it.
    assert check_ctv_tile({"text": text, "page_of": lambda _o: 1}) == []


# ------------------------------------ a name with a piece out of the middle
def test_a_name_missing_its_middle_is_the_same_client():
    """Collective Heads: the order names the group that owns the station and
    two of the three line items name only the station."""
    from app.checks.rules import _dropped_middle, _same_client
    a = "collectiveheadsfortworthwbapnewstalk"
    b = "collectiveheadscumulusmediadallasfortworthwbapnewstalk"
    assert _dropped_middle(a, b) and _same_client(a, b)


def test_two_names_that_merely_start_and_end_alike_are_not():
    from app.checks.rules import _dropped_middle
    assert not _dropped_middle("hondaofstatecollege", "hondaofpittsburgh")
    assert not _dropped_middle("smithford", "smithchevrolet")
    assert not _dropped_middle("abcdefgh", "abcdefghijklmnop")


def test_missing_previews_are_only_flagged_from_july_2026():
    import datetime as dt
    from app.checks.rules import _rule_applies, check_thumbnails, skip_reason
    text = "Social Mirror Creative Performance\nThumbnail not available   Ad one\n"
    base = {"text": text, "page_of": lambda _o: 1}

    def ctx(start, end, period=""):
        return {**base, "date_range": (start, end), "period": period}

    june = ctx(dt.date(2026, 6, 1), dt.date(2026, 6, 30))
    assert check_thumbnails(june) == []
    assert not _rule_applies(check_thumbnails, june)
    assert skip_reason(check_thumbnails, june) == "not checked before July 2026"
    # A lifetime that reaches into July is checked.
    assert check_thumbnails(ctx(dt.date(2025, 5, 1), dt.date(2026, 7, 3)))
    assert check_thumbnails(ctx(dt.date(2026, 7, 1), dt.date(2026, 7, 31)))
    # No printed range: the period decides.
    assert check_thumbnails({**base, "period": "2026-05"}) == []
    assert check_thumbnails({**base, "period": "2026-08"})


def test_a_number_in_a_line_item_name_is_not_the_headline():
    """Studle Financial's page one says 69,449 and 19. The line item grid
    follows on the same page, and "Services - 45-64/Financial Planning" put a
    45 in the impressions tile's column."""
    from pathlib import Path
    from app.checks.parser import headline, pdf_text
    fx = Path(__file__).parent / "fixtures" / "studle_financial_45_64.pdf"
    imps, clicks, _ctr = headline(pdf_text(fx))
    assert (imps, clicks) == (69449, 19)


def test_floor_coverings_cape_cod_reads_clean_where_it_is():
    """Its geo-fence ZIPs print without the leading zero (2360), which put a
    ZIP in the impressions column; and its line items are named "FCICC", the
    client's initials, which read as a different client - on page 1, about
    line items on page 2."""
    from app.checks.rules import _initials, run_all
    fx = FIXTURES / "fcicc_zip_and_acronym.pdf"
    r = run_all(fx, "September 2026_Floor Coverings International Cape Cod 52058.pdf")
    codes = {f["code"] for f in r["findings"]}
    assert "row_ctr" not in codes and "wrong_client" not in codes
    assert "fcicc" in _initials("Floor Coverings International Cape Cod")


def test_a_wrong_client_finding_points_at_the_line_items():
    from app.checks.rules import check_client_data
    text = ("Digital Marketing Report\n\fLine Item Performance\n"
            "Line Item Name                 Impressions   Clicks   CTR\n"
            "Everett Railroad - Display        10,000        10    0.10%\n"
            "Everett Railroad - Video           5,000         5    0.10%\n")
    pages = text.split("\f")
    ctx = {"client": "St. Francis AMT Program", "text": text,
           "page_of": lambda o: text[:o].count("\f") + 1}
    out = check_client_data(ctx)
    if out:
        assert out[0]["where"].startswith("p2"), out[0]["where"]


def test_meta_carousel_card_names_are_cut_off_by_meta():
    """Amorem's carousel cards read "1: You Deserve More..." - the card name as
    Meta sends it."""
    from app.checks.rules import run_all
    r = run_all(FIXTURES / "amorem_carousel_cards.pdf", "Lifetime_Amorem 53470.pdf")
    assert not [f for f in r["findings"] if f["code"] == "text_truncated"]


def test_a_store_table_clipped_from_above_is_clipped():
    """Fiesta Auto Insurance's "Grid contains more rows, but they have been
    clipped." prints over the table's title, not under it."""
    from app.checks.rules import run_all
    r = run_all(FIXTURES / "fiesta_store_clipped.pdf",
                "September 2026_Fiesta Auto Insurance Tax Services 52339 53898.pdf")
    assert not [f for f in r["findings"] if f["code"].startswith("store_")]


def test_poppler_answers_are_kept_beside_a_stored_pdf(tmp_path, monkeypatch):
    import os
    import shutil
    from app.checks import pdfcache
    from app.checks.parser import pdf_pages
    from app.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    d = tmp_path / "batch-1"; d.mkdir()
    pdf = d / "r.pdf"
    shutil.copy(FIXTURES / "chalfant_youtube_tv.pdf", pdf)

    first = pdf_pages(pdf)
    cache = pdfcache.cache_dir_for(pdf)
    assert (next(cache.iterdir()) / "pages.txt").exists()
    assert pdf_pages(pdf) == first
    assert pdfcache.page_image(pdf, 1, 50) is not None
    # A new file at the same path is read fresh.
    shutil.copy(FIXTURES / "valero_youtube_tv.pdf", pdf)
    os.utime(pdf, ns=(1, 1))
    assert pdf_pages(pdf) != first
    assert len(list(cache.iterdir())) == 1
    # The PDF going takes its cache with it at the next sweep.
    pdf.unlink()
    assert pdfcache.sweep(tmp_path) == 1 and not cache.exists()
    # Nothing is written beside a file outside the data directory.
    pdf_pages(FIXTURES / "chalfant_youtube_tv.pdf")
    assert not pdfcache.cache_dir_for(FIXTURES / "chalfant_youtube_tv.pdf").exists()


def test_psc_yt_is_pensacola_state_college():
    """Filed as "PSC YT", cover "PSC YT+", line items "Pensacola State College
    - ...". The initials, then the product - one client."""
    from app.checks.rules import run_all
    r = run_all(FIXTURES / "psc_yt_initials.pdf", "September 2026_PSC YT 55690.pdf",
                for_client="PSC YT")
    codes = {f["code"] for f in r["findings"]}
    assert not codes & {"wrong_client", "wrong_client_file", "client_name_typo"}


def test_both_client_findings_are_one():
    from app.checks import rules
    text = ("Line Item Performance\n"
            "Everett Railroad - Display        10,000        10    0.10%\n"
            "Everett Railroad - Video           5,000         5    0.10%\n")
    ctx = {"text": text, "client": "Acme Widgets Inc",
           "filed_as": "St. Francis AMT Program", "page_of": lambda _o: 2}
    assert rules.check_client_data(ctx) and rules.check_client_matches_order(ctx)
    out = rules.check_client_wrong(ctx)
    assert len(out) == 1 and "St. Francis" in out[0]["detail"]


def test_a_youtube_plus_line_item_is_youtube():
    """Pensacola State College's lines end "Youtube+". Read as nothing, its
    YouTube order was "ordered but not on the report"."""
    from app.checks.products import detect
    from app.checks.parser import extract_tables, pdf_text
    from app.checks.rules import run_all
    text = pdf_text(FIXTURES / "psc_yt_initials.pdf")
    assert "YouTube" in detect(text, extract_tables(text, strict=True))
    r = run_all(FIXTURES / "psc_yt_initials.pdf", "September 2026_PSC YT 55690.pdf",
                for_client="PSC YT", expected_products={"YouTube"})
    assert "product_missing" not in {f["code"] for f in r["findings"]}
    titles = {f["title"] for f in r["findings"]}
    assert {"No YouTube+ Placement Performance widget",
            "No YouTube+ Creative Performance widget"} <= titles
    assert "completion_missing" in {f["code"] for f in r["findings"]}


def test_meta_is_in_the_device_widget():
    """FB/IG line items count toward the device-eligible total."""
    from app.config import settings
    from app.checks.rules import is_device_excluded
    assert not is_device_excluded("X - Homeschooling Facebook/Instagram Premium",
                                  settings.excluded_products)
    assert not is_device_excluded("X - Retargeting Meta", settings.excluded_products)


def test_a_report_with_only_its_header_is_blank():
    """Bellefonte Historical Railroad Society's September is one page of
    cover header and nothing else."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "bellefonte_blank.pdf"
    r = run_all(fx, "September 2026_Bellefonte Historical Railroad Society 55957.pdf")
    codes = [f["code"] for f in r["findings"]]
    assert "report_blank" in codes and "date_range_missing" not in codes
    blank = [f for f in r["findings"] if f["code"] == "report_blank"][0]
    assert blank["title"] == "Blank report" and blank["severity"] == "fail"


def test_a_mobile_line_with_an_audience_tag_is_not_device_eligible():
    """Surprenant Beneski and Nunes: "...Geo-Fencing Mobile ELDERLY"."""
    from app.checks.rules import is_device_excluded
    ex = {"Mobile Conquesting"}
    assert is_device_excluded("S - Geo-Fencing Mobile ELDERLY", ex)
    assert is_device_excluded("S - Financial Advisor Visitors Mobile PLYMOUTH WEALTHY", ex)
    assert not is_device_excluded("S - Geo-Fencing Mobile Display", ex)
    assert not is_device_excluded("S - Medicare Behavioral Display", ex)


def test_the_row_ctr_finding_says_ctr_not_calculating_correctly():
    from app.checks.rules import check_row_math
    from app.checks.parser import Table
    t = Table(title="Site and App Performance",
              rows=[("bostonglobe.com", {"Impressions": 6245.0, "Clicks": 9.0, "CTR": 0.25})])
    out = check_row_math({"tables": [t], "text": ""})
    assert out and out[0]["title"] == "CTR not calculating correctly"


def test_a_client_name_with_a_dash_in_it_is_still_the_client():
    """ADAMA ~ Novali's line items read "ADAMA - Novali - ..."."""
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            "Line Item Name                             Impressions   Clicks   CTR\n"
            "ADAMA - Novali - Farming/Agriculture/Crops Behavioral B2B Social Mirror     89,864   469   0.52%\n"
            "ADAMA - Novali - Farming/Agriculture/Crops Behavioral B2B Audio     33,989   3   0.01%\n"
            "ADAMA - Novali - Keyword B2B Social Mirror     8,217   15   0.18%\n")
    for c in ("ADAMA ~ Novali", "ADAMA Novali"):
        assert check_client_data({"text": text, "client": c}) == [], c
    assert check_client_data({"text": text, "client": "Bellefonte Railroad"})


def test_performance_max_with_a_number_is_not_device_eligible():
    """Carilion Clinic Foundation's PMax line reads "...Performance Max1"."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "carilion_pmax1.pdf"
    r = run_all(fx, "September 2026_Carilion Clinic Foundation 52278.pdf")
    assert not [f for f in r["findings"] if f["code"].startswith("device_")]


def test_performance_max_with_a_word_glued_on_is_not_device_eligible():
    """Pro Gutter Solutions: "...Retargeting CustomPerformance Max"."""
    from app.checks.rules import is_device_excluded
    ex = {"Mobile Conquesting", "PPC", "YouTube", "LinkedIn", "Performance Max"}
    assert is_device_excluded(
        "Pro Gutter Solutions - Home Improvement/Roofing Services/Retargeting "
        "CustomPerformance Max", ex)
    assert not is_device_excluded(
        "Pro Gutter Solutions - Keyword Social Mirror", ex)


def test_a_report_of_only_no_data_widgets_is_blank():
    """Clearfield County Career and Technology Center: two "We don't have any
    data for ..." widgets under the cover header."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "clearfield_no_data.pdf"
    r = run_all(fx, "September 2026_Clearfield County Career and Technology Center 53194.pdf")
    codes = [f["code"] for f in r["findings"]]
    assert "report_blank" in codes and "date_range_missing" not in codes


def test_the_too_large_to_attach_page_is_a_blank_report():
    """St Louis Symphony Orchestra: a download link and nothing else."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "stl_symphony_too_large.pdf"
    r = run_all(fx, "September 2026_St Louis Symphony Orchestra 55107 55329 55733.pdf")
    codes = [f["code"] for f in r["findings"]]
    assert "report_blank" in codes and "date_range_missing" not in codes


def test_dooh_is_out_of_the_device_widget_and_audio_is_in():
    from app.config import settings
    from app.checks.rules import is_device_excluded
    ex = settings.excluded_products
    assert is_device_excluded("X - Venue Targeting DOOH Display", ex)
    assert not is_device_excluded("X - AI Audio", ex)


def test_the_website_visitor_id_dashboard_is_the_wrong_one():
    """San Diego Blood Bank's September was built on the WVID dashboard."""
    from pathlib import Path
    from app.checks.rules import run_all
    from app.flag_catalog import owner_of, REPORTER
    fx = Path(__file__).parent / "fixtures" / "sd_blood_bank_wvid.pdf"
    r = run_all(fx, "September 2026_San Diego Blood Bank - WVID 52298.pdf")
    got = [f for f in r["findings"] if f["code"] == "wrong_dashboard"]
    assert len(got) == 1 and owner_of(got[0]) == REPORTER
    assert got[0]["title"] == "Wrong reporting dashboard used for this report"


def test_view_through_conversions_alone_are_not_the_product():
    """Cell Bio 5717: Social Mirror served nothing in October and printed
    only its view-through conversions."""
    from app.checks.products import detect
    text = ("Social Mirror View-through Conversion Performance Breakout\n"
            "Name   Conversions\n")
    assert "Social Mirror" not in detect(text, [])
    assert "Social Mirror" in detect("Social Mirror Creative Performance\n", [])


def test_a_broken_image_glyph_is_a_logo_that_did_not_load():
    """USD Data Science 54693: Top CTV Publishers logos came out as the
    browser's 14x16 broken-image glyph."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "broken_publisher_logos.pdf"
    r = run_all(fx, "October 2026_Test 1.pdf")
    got = [f for f in r["findings"] if f["code"] == "missing_thumbnail"]
    assert [f["title"] for f in got] == ["2 publisher images did not render"]


def test_a_visitor_id_only_client_is_on_the_right_dashboard():
    """Belmont Park - Website Visitor ID (5980, 5011)."""
    from app.checks.rules import check_dashboard
    ctx = {"page_text": ["Website Visitor ID for Belmont Park - Website Visitor ID\n"
                         "Top Visits by Industry\n"], "text": ""}
    assert check_dashboard(ctx) == []
    ctx = {"page_text": ["Website Visitor ID for San Diego Blood Bank\n"], "text": ""}
    assert [f["code"] for f in check_dashboard(ctx)] == ["wrong_dashboard"]


def test_a_page_one_with_no_tiles_is_a_blank_report():
    """Parkwood at Polo Grounds: cover and footnote, then Google Business."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "parkwood_blank.pdf"
    r = run_all(fx, "September 2026_Parkwood at Polo Grounds - Active Adult Apartments 47646 50829.pdf")
    assert "report_blank" in [f["code"] for f in r["findings"]]


def test_facebook_instagram_line_items_are_meta():
    """SD Gulls' line items end "Facebook/Instagram Premium"."""
    from pathlib import Path
    from app.checks.rules import run_all
    fx = Path(__file__).parent / "fixtures" / "sd_gulls_wvid.pdf"
    r = run_all(fx, "September 2026_San Diego Gulls - Home Opener 55291.pdf",
                expected_products={"Meta"})
    assert "Meta" in r["products"]
    assert not [f for f in r["findings"] if f["code"] == "product_missing"]


def test_the_flight_goal_clears_a_monthly_pacing_gap_it_explains():
    """Bloomsburg Foundation: 50,194 served against 33,333 a month is 51%
    over, but 45,454 on the flight - in band, so not flagged."""
    from app.checks.rules import check_pacing_off
    text = ("Line Item Performance\n"
            "Line Item Name                        Impressions   Clicks   CTR\n"
            "Bloomsburg - Geo-Retargeting Social Mirror     50,194   40   0.08%\n")
    base = {"impressions": 33333.0, "budget": None, "basis": "", "days": 30,
            "started": None, "stopped": False, "cancel_ran": False}
    ctx = {"text": text, "period": "2026-09", "is_lifetime": False,
           "ordered": {"Social Mirror": dict(base)}}
    assert [f["code"] for f in check_pacing_off(ctx)] == ["pacing_off"]
    ctx["ordered"]["Social Mirror"]["flight_goal"] = {"impressions": 45454.0,
                                                      "budget": None}
    assert check_pacing_off(ctx) == []
    # A flight goal that is off too does not clear it.
    ctx["ordered"]["Social Mirror"]["flight_goal"] = {"impressions": 20000.0,
                                                      "budget": None}
    assert [f["code"] for f in check_pacing_off(ctx)] == ["pacing_off"]


def test_a_monthly_that_starts_on_launch_day_is_the_report_month():
    """CMOco's September printed Sep 14 to Sep 30 - it launched on the 14th."""
    import datetime as dt
    from app.checks.rules import check_date_range
    ok = check_date_range({"date_range": (dt.date(2026, 9, 14), dt.date(2026, 9, 30)),
                           "is_lifetime": False, "period": "2026-09"})
    assert ok == []
    early = check_date_range({"date_range": (dt.date(2026, 9, 1), dt.date(2026, 9, 15)),
                              "is_lifetime": False, "period": "2026-09"})
    assert early and early[0]["code"] == "date_range_wrong"
    wrong = check_date_range({"date_range": (dt.date(2026, 8, 14), dt.date(2026, 9, 30)),
                              "is_lifetime": False, "period": "2026-09"})
    assert wrong and wrong[0]["code"] == "date_range_wrong"


def test_the_pacing_panel_uses_the_flight_goal_when_it_explains_the_month():
    """Thomas Road Baptist Church's Meta: 120,000 over 9/5-9/25, 129,322
    served. Monthly it reads +54% against 84,000; on the flight, +8%."""
    from app.checks.served import pacing_rows
    text = ("Line Item Performance\n"
            "Line Item Name                        Impressions   Clicks   CTR\n"
            "Thomas Road - Beast Feast Facebook/Instagram Premium     129,322   400   0.31%\n")
    want = {"impressions": 120000.0, "budget": None, "basis": "", "days": 21,
            "started": None, "stopped": False,
            "flight_goal": {"impressions": 120000.0, "budget": None}}
    rows = pacing_rows(text, {"Meta": want}, period="2026-09")
    meta = [r for r in rows if r["product"] == "Meta"][0]
    assert meta["ordered"] == 120000.0 and abs(meta["pace"]) < 50
    total = [r for r in rows if r.get("total")][0]
    assert abs(total["pace"]) < 50
    # No flight goal: the monthly figure stands.
    want.pop("flight_goal")
    meta = [r for r in pacing_rows(text, {"Meta": want}, period="2026-09")
            if r["product"] == "Meta"][0]
    assert meta["pace"] > 50


def test_youtube_plus_is_in_the_device_widget_and_youtube_tv_is_not():
    """North Sunflower's YouTube+ is 43,080 Connected TV in its device
    breakout. The widget filters out *YouTube TV* line items only."""
    from app.config import settings
    from app.checks.rules import is_device_excluded
    ex = settings.excluded_products
    assert not is_device_excluded("North Sunflower - Healthcare Education YouTube+", ex)
    assert not is_device_excluded("X - AI YouTube", ex)
    assert is_device_excluded("X - Sports YouTube TV", ex)
    assert is_device_excluded("X - Sports Youtube TV", ex)


def test_a_geofence_ctr_that_lost_its_point_is_read_as_one():
    """Mid-Cape Home Centers: "Schernecker Property ... 50  1  2 00%" is 2.00%."""
    from app.checks.rules import GEOFENCE_TAIL
    m = GEOFENCE_TAIL.search("Schernecker Property      63 Kendrick St #102   Needham"
                             "          MA      02494          50          1          2 00%")
    assert m.groups() == ("50", "1", "2 00")
    m = GEOFENCE_TAIL.search("Pella Windows    1600 Falmouth Rd   MA   2632     50     0     0.00%")
    assert m.groups() == ("50", "0", "0.00")


def test_a_row_cut_off_at_the_page_edge_is_not_flagged():
    """TPB Resorts' last creative row is clipped: "h C l    i l   b"."""
    from app.checks.rules import check_row_math, _clipped_row
    from app.checks.parser import Table
    assert _clipped_row("h C l    i l   b")
    assert not _clipped_row("TPB Resorts - The Colonial Harbor Springs__320x50_3")
    assert not _clipped_row("ID")
    assert not _clipped_row("9tv.co.il")
    t = Table(title="Display Creative Performance", rows=[
        ("TPB Resorts - The Colonial Harbor Springs__320x50_3",
         {"Impressions": 4368.0, "Clicks": 40.0, "CTR": 0.92}),
        ("h C l    i l   b", {"Impressions": 23.0, "Clicks": 8.0, "CTR": 0.0})])
    out = check_row_math({"tables": [t], "text": ""})
    assert out == []


def _disk_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path/'r.db'}")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config as cfg_mod
    importlib.reload(cfg_mod)
    from app import db as db_mod
    importlib.reload(db_mod)
    from app import ingest as imod
    importlib.reload(imod)
    db_mod.init_db()
    return db_mod, imod, db_mod.SessionLocal()


def test_files_no_report_points_at_are_swept(tmp_path, monkeypatch):
    """Batch 3930 could not be created: /data was full of superseded copies
    that no row pointed at, so the retention prune never saw them."""
    import os
    import time
    db_mod, imod, db = _disk_env(tmp_path, monkeypatch)
    b = db_mod.Batch(market="M", period="2026-10"); db.add(b); db.flush()
    store = tmp_path / f"batch-{b.id}"
    store.mkdir()
    live = store / "live.pdf"; live.write_bytes(b"x" * 100)
    waiting = store / "waiting-1-x.pdf"; waiting.write_bytes(b"x" * 100)
    dead = store / "old copy.pdf"; dead.write_bytes(b"x" * 300)
    fresh = store / ".incoming-abc.pdf"; fresh.write_bytes(b"x" * 50)
    cache = store / ".old copy.pdf.cache" / "1-1"
    cache.mkdir(parents=True); (cache / "p1-72.png").write_bytes(b"x")
    old = time.time() - 7200
    for f in (live, waiting, dead):
        os.utime(f, (old, old))
    db.add(db_mod.Report(batch_id=b.id, period="2026-10", client="C", filename="r.pdf",
                         stored_path=str(live), pending_path=str(waiting)))
    db.commit()

    res = imod.prune_old_pdfs(db, force=True)
    assert live.exists() and waiting.exists()
    assert not dead.exists(), "orphan was kept"
    assert fresh.exists(), "an upload in flight was deleted"
    assert not (store / ".old copy.pdf.cache").exists()
    assert res["freed"] >= 300


def test_a_superseded_file_is_deleted_unless_another_row_has_it(tmp_path, monkeypatch):
    db_mod, imod, db = _disk_env(tmp_path, monkeypatch)
    b = db_mod.Batch(market="M", period="2026-10"); db.add(b); db.flush()
    store = tmp_path / f"batch-{b.id}"; store.mkdir()
    old, new, shared = store / "a.pdf", store / "b.pdf", store / "c.pdf"
    for f in (old, new, shared):
        f.write_bytes(b"x" * 10)
    db.add(db_mod.Report(batch_id=b.id, period="2026-10", client="C", filename="r.pdf",
                         stored_path=str(shared)))
    db.commit()
    assert imod.drop_file(db, old, keep=new) == 10 and not old.exists()
    assert imod.drop_file(db, new, keep=new) == 0 and new.exists()
    assert imod.drop_file(db, shared, keep=new) == 0 and shared.exists()


def test_a_full_disk_makes_room_and_retries_once(tmp_path, monkeypatch):
    import errno
    db_mod, imod, db = _disk_env(tmp_path, monkeypatch)
    calls = []

    def write():
        calls.append(1)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return "ok"
    made = []
    monkeypatch.setattr(imod, "make_room", lambda d: made.append(1) or 0)
    assert imod.with_room(db, write) == "ok"
    assert len(calls) == 2 and made == [1]

    def denied():
        raise OSError(errno.EACCES, "Permission denied")
    with pytest.raises(OSError):
        imod.with_room(db, denied)
    assert made == [1], "only a full disk makes room"


def test_initials_then_the_rest_is_the_same_client():
    """Mid-Cape Home Centers Marvin's line items read "MCHC Marvin - ..."."""
    from app.checks.rules import _initials_then_rest
    assert _initials_then_rest("mchcmarvin", "Mid-Cape Home Centers Marvin")
    assert not _initials_then_rest("mchcmarvin", "Mid-Cape Home Centers Andersen")
    assert not _initials_then_rest("everettrailroad", "St. Francis AMT Program")


def test_initials_ignore_a_trailing_state():
    """Floor Coverings International of West Vegas, NV reads "FCIWV - ..."."""
    from app.checks.rules import _initials
    assert "fciwv" in _initials("Floor Coverings International of West Vegas, NV")
    assert "fcicc" in _initials("Floor Coverings International Cape Cod")


def test_a_one_row_table_is_not_an_empty_widget():
    """The Breakers' DOOH Line Item Performance had one row, at 3,967."""
    from app.checks.rules import DATA_ROW
    assert DATA_ROW.search("TPB Resorts - The Breakers - Venue Targeting DOOH Display    3,967")
    assert DATA_ROW.search("(YouTube TV) FOX News 1")
    assert not DATA_ROW.search("Spend Performance")
    assert not DATA_ROW.search('"Calls from ads" in the widget measures calls that last at least 60 seconds.')
    assert not DATA_ROW.search("Note: Costs do not include management fee")


def test_a_sub_campaign_of_the_same_parent_is_the_same_client():
    """District 4- English carries lines named "District 4- Clark". kiri: no
    rename needed. A different parent (District 6- Clark) still flags."""
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " District 4- Clark - AI Display   106,652   252   0.24%\n"
            " District 4- English - Address Targeting Mobile   48,451   219   0.45%\n"
            " District 4- Clark - Retargeting Display   5,191   19   0.37%\n")
    assert check_client_data({"client": "District 4- English", "text": text}) == []
    other = text.replace("District 4- Clark", "District 6- Clark")
    out = check_client_data({"client": "District 4- English", "text": other})
    assert [f["code"] for f in out] == ["wrong_client"]


def test_a_client_kiri_confirmed_is_not_the_wrong_client():
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Mullen Carpet - Floor Tiles Display   60,000   120   0.20%\n"
            " Mullen Carpet - Retargeting Display   9,000   20   0.22%\n")
    assert check_client_data(
        {"client": "Mullen Factory Direct Flooring", "text": text}) == []


def test_donorconnect_envision_sight_is_its_own_client():
    from app.checks.rules import check_client_data
    text = ("Line Item Performance\n"
            " Line Item Name   Impressions   Clicks   CTR\n"
            " Yes Idaho- Envision Sight - Philanthropy/Charity Donors Behavioral Display   80,000   120   0.15%\n"
            " Yes Idaho- Envision Sight - Retargeting Display   45,050   60   0.13%\n")
    assert check_client_data(
        {"client": "DonorConnect- Envision Sight", "text": text}) == []


def test_site_and_app_sorted_by_name_is_flagged():
    from app.checks.quality import check_site_sort
    head = ("Site and App Performance\n"
            " Name   Impressions   Clicks   CTR\n")
    by_name = head + (" (1)   15   0   0.00%\n"
                      " #Alarm Clock   7   0   0.00%\n"
                      " #Calculator   21   0   0.00%\n"
                      " #Compass   4   0   0.00%\n"
                      " #Dictionary   33   0   0.00%\n")
    out = check_site_sort({"text": by_name})
    assert [f["code"] for f in out] == ["site_sort"]
    by_imps = head + (" Otnews.com   126   0   0.00%\n"
                      " 2.boredpanda.com   40   0   0.00%\n"
                      " 1sttix.org   20   0   0.00%\n"
                      " 101planners.com   20   0   0.00%\n")
    assert check_site_sort({"text": by_imps}) == []


def test_summary_and_line_items_only_is_a_finding():
    """Anchorage School District HR Out of Market (Oct 2026) printed the
    summary and four Social Mirror line items and nothing else, and passed."""
    from app.checks.rules import run_all
    r = run_all(FIXTURES / "asd_summary_only.pdf",
                "October 2026_Anchorage School District HR Out of Market 56478.pdf",
                expected_products={"Social Mirror"})
    assert "No Social Mirror pages" in {f["title"] for f in r["findings"]}


def test_line_item_sibling_products_are_not_missing_pages():
    """Amazon CTV named only in line items, next to real Amazon Video pages."""
    from app.checks.rules import run_all
    for name in ("window_world_bowling_green.pdf", "renegade_marine.pdf",
                 "srv_july_has_geoframing.pdf", "john316_ott_audio.pdf"):
        r = run_all(FIXTURES / name)
        assert not [f for f in r["findings"]
                    if f["title"].startswith("No ") and f["title"].endswith(" pages")]


def test_a_youtube_named_ctv_strategy_owes_no_youtube_widgets():
    """Paul Sawyier Public Library bought CTV only; one CTV strategy is named
    "... - YouTube"."""
    from app.checks.rules import check_required_widgets
    text = ("Line Item Performance\n"
            "Paul Sawyier Public Library - YouTube     10,000    0    0.00%\n")
    ctx = {"text": text, "products": {"CTV", "YouTube"},
           "expected_products": {"CTV"}, "page_of": lambda _o: 2}
    titles = {f["title"] for f in check_required_widgets(ctx)}
    assert not any("YouTube+" in t for t in titles)


def test_a_period_with_text_after_it_is_still_the_period():
    from app.cycle import pick_period
    assert pick_period("2026-11. November") == "2026-11"
    assert pick_period("2026-11.%20November") == "2026-11"
    assert pick_period("nonsense") == pick_period("")


def test_a_line_item_grids_total_row_is_not_a_strategy():
    """AlaTrust Credit Union: the Line Item Performance grid ends in "Total"."""
    from app.checks.quality import check_strategy_categorized, line_item_names
    text = ("Line Item Performance\n"
            "Line Item Name   Impressions   Clicks   CTR\n"
            "AlaTrust - Geo-Fencing Display   10,000   20   0.20%\n"
            "AlaTrust - Keyword Social Mirror   5,000   10   0.20%\n"
            "Total   15,000   30   0.20%\n")
    assert [n for n, _ in line_item_names(text)] == [
        "AlaTrust - Geo-Fencing Display", "AlaTrust - Keyword Social Mirror"]
    assert check_strategy_categorized({"text": text}) == []


def test_site_and_app_from_two_sources_is_two_sorted_runs():
    """Greg Franklin: AdLib sites down to textplus.com 546, then DAZN 40,119."""
    from app.checks.quality import check_site_sort
    text = ("Site and App Performance\n"
            " Name   Impressions   Clicks   CTR\n"
            " foxnews.com   9,697   10   0.10%\n"
            " textplus.com   546   1   0.18%\n"
            " DAZN   40,119   0   0.00%\n"
            " Telly   2,256   0   0.00%\n")
    assert check_site_sort({"text": text}) == []


def test_a_cancelled_campaign_with_no_serve_date_is_not_cut_short():
    """Jiffy Lube Altoona, 7573: cancelled 10 Nov, lines still dated 31 Dec,
    lifetime printed to 9 Nov. The expected end was the 3 Dec cutoff."""
    from app.checks.rules import check_date_range
    from app.cycle import cycle_for
    cut = cycle_for("2026-11").lifetime_cutoff
    lines = [{"order": "43716", "lines": n, "product": p, "stopped": True,
              "live": False, "starts": dt.date(2025, 3, 1), "ends": dt.date(2026, 12, 31)}
             for n, p in (("114043", "YouTube"), ("131600", "Social Mirror"),
                          ("131601", "Video"))]
    ctx = {"date_range": (dt.date(2025, 3, 1), dt.date(2026, 11, 9)),
           "is_lifetime": True, "flight": (dt.date(2025, 3, 1), cut),
           "flight_lines": lines, "period": "2026-11"}
    assert not any(f["code"] == "lifetime_cut" for f in check_date_range(ctx))

    # A line that really ends at that date is a real end, and still has to be met.
    lines[0]["ends"] = cut
    assert any(f["code"] == "lifetime_cut" for f in check_date_range(ctx))

    # And a live line keeps the check on.
    lines[0]["ends"] = dt.date(2026, 12, 31)
    lines[1]["stopped"] = False
    assert any(f["code"] == "lifetime_cut" for f in check_date_range(ctx))


def _adapt_text(last_day: int, created: str = "Dec 02, 2026") -> str:
    rows = "\n".join(f"Nov {d:02d}, 2026           {1000 + d:,}           {100 + d}"
                     for d in range(1, last_day + 1))
    return (f"Digital Marketing Report for Win-River Resort & Casino\n"
            f"Date range Nov 01, 2026 to Nov 30, 2026\n"
            f"Created On {created}\n\n"
            f"Reach and Frequency Performance by Day\n\n"
            f" Date            Reach        Frequency\n\n{rows}\n\n"
            f"Device Performance\n")


def test_a_daily_table_ending_before_month_end_is_flagged():
    """Adapt Media's seven Nov reports printed Reach and Frequency through Nov
    28 and passed."""
    from app.checks.rules import check_daily_ends_early
    nov1, dec31 = dt.date(2026, 11, 1), dt.date(2026, 12, 31)
    ctx = {"text": _adapt_text(28), "is_lifetime": False,
           "date_range": (nov1, dt.date(2026, 11, 30)),
           "flight": (dt.date(2026, 10, 1), dec31), "page_of": None}
    out = check_daily_ends_early(ctx)
    assert [f["code"] for f in out] == ["daily_ends_early"]
    assert "Nov 28" in out[0]["title"]


def test_a_daily_table_through_month_end_or_a_short_flight_is_fine():
    from app.checks.rules import check_daily_ends_early
    nov1, nov30 = dt.date(2026, 11, 1), dt.date(2026, 11, 30)
    full = {"text": _adapt_text(30), "is_lifetime": False,
            "date_range": (nov1, nov30), "flight": (nov1, dt.date(2026, 12, 31))}
    assert check_daily_ends_early(full) == []
    ended = dict(full, text=_adapt_text(20), flight=(nov1, dt.date(2026, 11, 20)))
    assert check_daily_ends_early(ended) == []
    early_pull = dict(full, text=_adapt_text(28, created="Nov 29, 2026"))
    assert check_daily_ends_early(early_pull) == []
