"""expected_products has to respect the report's month.

The real report that exposed this: Ashley HomeStore, fourteen line items over
six years in one order and a single live line in another. Mobile Conquesting's
last line ended on New Year's Eve 2025, and the July 2026 report was failed for
not carrying it.
"""
import datetime as dt

import pytest


@pytest.fixture()
def db(tmp_path):
    """A throwaway database built from the live metadata.

    Reloading app.db here would re-register its mappers, and every test that
    ran afterwards without reloading would fail to resolve 'Batch'. Building a
    second engine off the same Base leaves the module alone.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base
    engine = create_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


CLIENT = "Ashley HomeStore - Blacksburg, Virginia"


def _line(db, product, starts, ends):
    from app.db import OrderLine
    db.add(OrderLine(market="Conquest Digital Solutions", client=CLIENT,
                     account_ids="8485", line_ids="86012", campaign=product,
                     product=product,
                     starts_on=dt.date.fromisoformat(starts) if starts else None,
                     ends_on=dt.date.fromisoformat(ends) if ends else None))


def _exp(db, period="2026-07"):
    from app.roster import expected_products
    return expected_products(db, CLIENT, "8485", period=period)


def test_a_product_that_ended_before_the_period_is_not_expected(db):
    _line(db, "Mobile Conquesting Display & Video", "2024-05-01", "2025-12-31")
    _line(db, "Social Mirror Ads", "2026-01-02", "2026-09-30")
    db.commit()
    assert _exp(db) == {"Social Mirror Ads"}


def test_a_product_that_starts_after_the_period_is_not_expected(db):
    _line(db, "Social Mirror Ads", "2026-09-01", "2026-12-31")
    db.commit()
    assert _exp(db) == set()


def test_everything_ended_means_nothing_owed_not_unknown(db):
    """An empty set passes the check. None would skip it and claim nothing."""
    _line(db, "Mobile Conquesting Display & Video", "2024-05-01", "2025-12-31")
    db.commit()
    out = _exp(db)
    assert out == set() and out is not None


def test_a_client_not_on_the_order_list_still_returns_none(db):
    _line(db, "Social Mirror Ads", "2026-01-02", "2026-09-30")
    db.commit()
    from app.roster import expected_products
    assert expected_products(db, "Someone Else Entirely", "999",
                             period="2026-07") is None


def test_an_open_ended_flight_counts(db):
    """No end date means still running, not ended."""
    _line(db, "CTV + Video Ads", "2024-01-01", None)
    db.commit()
    assert _exp(db) == {"CTV + Video Ads"}


def test_a_flight_that_ends_inside_the_period_still_counts(db):
    """An order ending mid-month ran that month and owes a report."""
    _line(db, "Social Mirror Ads", "2026-01-02", "2026-07-15")
    db.commit()
    assert _exp(db) == {"Social Mirror Ads"}


def test_no_period_keeps_the_old_behavior(db):
    """Callers that cannot say which month still get every product."""
    _line(db, "Mobile Conquesting Display & Video", "2024-05-01", "2025-12-31")
    db.commit()
    assert _exp(db, period=None) == {"Mobile Conquesting Display & Video"}


# ------------------------------------------- Blair Regional YMCA, order 31449
#
# Social Mirror CTV ran to 30 June 2026 and starts again on 1 August. Merged
# across those two orders that is one flight from 2025 to December 2026, and
# July - a month in which none ran at all - sits inside it. The July report was
# failed twice for it: once for the product, once for the CTV publishers widget
# the product would have owed.
import datetime as _dt

from app.roster import _ran_during


class _Line:
    def __init__(self, starts, ends, flights=None):
        self.starts_on = starts
        self.ends_on = ends
        self.flights = flights or []


def test_a_gap_between_two_flights_is_not_running():
    line = _Line(_dt.date(2025, 1, 3), _dt.date(2026, 12, 31),
                 [["2025-01-03", "2026-06-30"], ["2026-08-01", "2026-12-31"]])
    assert _ran_during(line, "2026-06") is True
    assert _ran_during(line, "2026-08") is True
    assert _ran_during(line, "2026-07") is False, "July is the gap"


def test_the_merged_span_is_what_got_this_wrong():
    """The same line without its windows: the old answer, kept as the fallback
    for rows loaded before the windows were recorded."""
    line = _Line(_dt.date(2025, 1, 3), _dt.date(2026, 12, 31))
    assert _ran_during(line, "2026-07") is True


def test_one_continuous_flight_still_covers_its_months():
    line = _Line(_dt.date(2026, 4, 1), _dt.date(2026, 8, 31),
                 [["2026-04-01", "2026-08-31"]])
    for p in ("2026-04", "2026-06", "2026-08"):
        assert _ran_during(line, p) is True
    assert _ran_during(line, "2026-03") is False
    assert _ran_during(line, "2026-09") is False


def test_an_open_ended_flight_runs_until_somebody_says_otherwise():
    line = _Line(_dt.date(2026, 4, 1), None, [["2026-04-01", None]])
    assert _ran_during(line, "2027-01") is True


# ------------------------------- River Valley Builders / The Home Store, 2026-07
#
# THE BUG BEHIND A WHOLE RUN OF FALSE POSITIVES.
#
# expected_products matched a client's orders by account id, and only fell back
# to matching by NAME if the id match found nothing. This client's report
# carries order 31050, so the id match found something - and the name match
# that would have found their live Live Chat order under 31171 never ran.
#
# The report was then failed twice: for a Live Chat "with no live order" that
# was sitting right there, and for two products that had stopped in 2024, which
# were the only orders anybody was looking at.
import datetime as _d

from sqlalchemy import create_engine as _ce
from sqlalchemy.orm import sessionmaker as _sm

from app.db import Base as _B, OrderLine as _OL
from app.roster import client_lines, expected_products, expected_why


def _db():
    eng = _ce("sqlite://")
    _B.metadata.create_all(eng)
    s = _sm(bind=eng)()
    s.add_all([
        _OL(market="7 Mountains PA", client="River Valley Builders/The Home Store",
            account_ids="31050", product="Mobile Conquesting",
            starts_on=_d.date(2023, 5, 5), ends_on=_d.date(2024, 6, 30),
            flights=[["2023-05-05", "2024-04-30"], ["2024-05-01", "2024-06-30"]]),
        _OL(market="7 Mountains PA", client="River Valley Builders/The Home Store",
            account_ids="31050", product="Social Mirror",
            starts_on=_d.date(2024, 7, 17), ends_on=_d.date(2024, 11, 30),
            flights=[["2024-07-17", "2024-11-30"]]),
        _OL(market="7 Mountains PA", client="River Valley Builders/The Home Store",
            account_ids="31050", product="Meta",
            starts_on=_d.date(2023, 8, 5), ends_on=_d.date(2026, 7, 31),
            flights=[["2024-12-06", "2026-07-31"]]),
        # The second order. Same client, different id, and live.
        _OL(market="7 Mountains PA", client="River Valley Builders/The Home Store",
            account_ids="31171", product="Live Chat",
            starts_on=_d.date(2024, 7, 17), ends_on=_d.date(2026, 12, 31),
            flights=[["2024-07-17", "2026-12-31"]]),
    ])
    s.commit()
    return s


def test_every_order_for_a_client_counts_not_just_the_one_on_the_report():
    s = _db()
    lines = client_lines(s, "River Valley Builders The Home Store", "31050")
    assert {l.account_ids for l in lines} == {"31050", "31171"}


def test_the_live_chat_order_stops_live_chat_being_rogue():
    s = _db()
    got = expected_products(s, "River Valley Builders The Home Store", "31050",
                            period="2026-07")
    assert "Live Chat" in got


def test_products_that_stopped_in_2024_are_not_expected_in_2026():
    s = _db()
    got = expected_products(s, "River Valley Builders The Home Store", "31050",
                            period="2026-07")
    assert got == {"Meta", "Live Chat"}


def test_the_finding_can_show_its_working():
    """Three rounds of "this is a false positive" all needed the same thing to
    settle them: which orders were looked at and what their dates were."""
    s = _db()
    rows = expected_why(s, "River Valley Builders The Home Store", "31050",
                        period="2026-07")
    flat = " | ".join(f"{a} = {b}" for a, b in rows)
    assert "Live Chat · order 31171" in flat
    assert "Mobile Conquesting · order 31050" in flat
    assert "not running in July 2026" in flat
    assert "counted" in flat


def test_a_client_with_no_orders_at_all_still_says_so():
    s = _db()
    assert client_lines(s, "Someone Else", "99999") is None
    assert expected_products(s, "Someone Else", "99999", period="2026-07") is None


# ------------------------------------------- W&L Subaru, order 14885
#
# The only Meta line item is IO Paused and ended on 30 June. The July report
# was failed for a missing Meta section. A paused buy is not delivering, so it
# is not owed on the report - and if its product does turn up, that is not a
# surprise either. It makes no claim in either direction.
from app.roster import quiet_products


def _paused_db():
    eng = _ce("sqlite://")
    _B.metadata.create_all(eng)
    s = _sm(bind=eng)()
    s.add_all([
        _OL(market="7 Mountains PA", client="W&L Subaru", account_ids="14885", product="Meta", live=False,
            starts_on=_d.date(2020, 8, 10), ends_on=_d.date(2026, 6, 30),
            flights=[["2020-08-10", "2026-06-30"]]),
        _OL(market="7 Mountains PA", client="W&L Subaru", account_ids="14885", product="Video", live=True,
            starts_on=_d.date(2020, 8, 10), ends_on=_d.date(2026, 12, 31),
            flights=[["2020-08-10", "2026-12-31"]]),
    ])
    s.commit()
    return s


def test_a_paused_line_item_is_not_expected():
    s = _paused_db()
    assert expected_products(s, "W&L Subaru", "14885", period="2026-07") == {"Video"}


def test_a_paused_product_on_the_report_is_not_a_surprise_either():
    """"if a line item is paused we don't need an alert for or against"."""
    s = _paused_db()
    quiet = quiet_products(s, "W&L Subaru", "14885", period="2026-07")
    assert "Meta" in quiet

    from app.checks.rules import check_products
    out = check_products({"expected_products": {"Video"},
                          "products": {"Video", "Meta"},
                          "quiet_products": quiet})
    assert out == []


def test_a_product_out_of_flight_is_quiet_too():
    s = _paused_db()
    assert quiet_products(s, "W&L Subaru", "14885", period="2027-06") >= {"Video"}


def test_the_trace_says_why_it_was_left_out():
    s = _paused_db()
    rows = dict(expected_why(s, "W&L Subaru", "14885", period="2026-07"))
    assert rows["Meta · order 14885"].endswith("· paused")


def test_a_product_live_on_one_order_and_paused_on_another_is_live():
    s = _paused_db()
    s.add(_OL(market="7 Mountains PA", client="W&L Subaru", account_ids="14886", product="Meta", live=True,
              starts_on=_d.date(2026, 1, 1), ends_on=_d.date(2026, 12, 31),
              flights=[["2026-01-01", "2026-12-31"]]))
    s.commit()
    assert "Meta" in expected_products(s, "W&L Subaru", "14885", period="2026-07")


# ------------------------------------------- the trace, readable
def test_the_trace_shows_the_flight_that_settles_it_not_all_of_them():
    """"2024-12-13 to 2026-12-31; 2026-02-06 to 2026-12-31" is a wall of dates
    you have to subtract in your head. The question is always the same: which
    flight covers this month, or if none does, how close the nearest came."""
    s = _paused_db()
    s.add(_OL(market="m", client="W&L Subaru", account_ids="14885",
              product="TikTok", live=True, starts_on=_d.date(2024, 12, 13),
              ends_on=_d.date(2026, 12, 31),
              flights=[["2024-12-13", "2026-12-31"], ["2026-02-06", "2026-12-31"]]))
    s.commit()
    rows = dict(expected_why(s, "W&L Subaru", "14885", period="2026-07"))
    line = rows["TikTok · order 14885"]
    assert line.startswith("2024-12-13 to 2026-12-31")
    assert "+1 more covering July 2026" in line
    assert ";" not in line, "it is still listing every window"


def test_a_product_that_stopped_says_when_rather_than_listing_flights():
    s = _paused_db()
    s.add(_OL(market="m", client="W&L Subaru", account_ids="14885",
              product="Social Mirror", live=True,
              starts_on=_d.date(2025, 1, 3), ends_on=_d.date(2026, 6, 30),
              flights=[["2025-01-03", "2025-06-30"], ["2025-08-01", "2026-06-30"]]))
    s.commit()
    rows = dict(expected_why(s, "W&L Subaru", "14885", period="2026-07"))
    assert rows["Social Mirror · order 14885"].startswith("ran to 2026-06-30")


def test_a_product_that_has_not_started_says_when_it_will():
    s = _paused_db()
    s.add(_OL(market="m", client="W&L Subaru", account_ids="14885",
              product="DOOH", live=True, starts_on=_d.date(2026, 8, 1),
              ends_on=None, flights=[["2026-08-01", None]]))
    s.commit()
    rows = dict(expected_why(s, "W&L Subaru", "14885", period="2026-07"))
    assert rows["DOOH · order 14885"].startswith("starts 2026-08-01")


def test_a_lifetime_paces_against_its_own_campaign_only(monkeypatch):
    """Field Of Dreams' lifetime covers Mobile Conquesting, 17 Dec to 13 Jul.
    A Display order starting 28 Jul - after that campaign finished - was
    counted into the same goal, so the panel asked a six-page report about
    750,000 impressions it was never going to carry and called the whole thing
    41% short."""
    import datetime as dt

    from app import roster as R

    class L:
        def __init__(self, product, s, e, imps):
            self.product, self.starts_on, self.ends_on = product, s, e
            self.impressions, self.budget = imps, None
            self.total_impressions = self.total_budget = None
            self.order_starts_on, self.order_ends_on = s, e
            self.sold_with, self.live, self.flights = "", True, None
            self.line_ids, self.account_ids = product, ""

    lines = [L("Mobile Conquesting", dt.date(2025, 12, 17), dt.date(2026, 7, 13), 166666),
             L("Display", dt.date(2026, 7, 28), dt.date(2026, 10, 14), 250000)]
    monkeypatch.setattr(R, "client_lines", lambda *a, **k: lines)

    both = R.ordered_for(None, "Field Of Dreams", "51118", "2026-07", lifetime=True)
    assert set(both) == {"Mobile Conquesting", "Display"}

    own = R.ordered_for(None, "Field Of Dreams", "51118", "2026-07", lifetime=True,
                        window=(dt.date(2025, 12, 17), dt.date(2026, 7, 13)))
    assert set(own) == {"Mobile Conquesting"}


def test_a_grouped_buy_counts_its_goal_once(monkeypatch):
    """"CTV + Video Ads" is one line item sold as two products, so the import
    writes two order rows for it - both carrying the SAME monthly goal, because
    it is one goal. Grouped back into one pacing row and then added, it came out
    doubled: Russell Law's lifetime was measured against 250,000 impressions on
    a campaign sold 125,000, and finished "45% under"."""
    import datetime as dt

    from app import roster as R

    class L:
        def __init__(self, product):
            self.product = product
            self.sold_with = "CTV, Video"
            self.line_ids, self.account_ids = "120341", "51091"
            self.starts_on = self.order_starts_on = dt.date(2026, 2, 15)
            self.ends_on = self.order_ends_on = dt.date(2026, 7, 15)
            self.impressions, self.budget = 50000, None
            self.total_impressions = self.total_budget = None
            self.live, self.flights, self.canceled = True, None, False

    monkeypatch.setattr(R, "client_lines", lambda *a, **k: [L("CTV"), L("Video")])
    life = R.ordered_for(None, "Russell Law", "51091", "2026-07", lifetime=True)
    assert list(life) == ["CTV, Video"]
    assert life["CTV, Video"]["impressions"] == 250000.0     # 5 months x 50,000

    month = R.ordered_for(None, "Russell Law", "51091", "2026-07")
    assert month["CTV, Video"]["impressions"] == 50000.0


# --------------------------------------------------- a cancelled buy on a lifetime
def test_a_product_cancelled_on_every_line_is_not_owed_on_the_lifetime(db):
    """SKYPAC 51251. The August lifetime was failed for "Ordered but not on the
    report: CTV, Performance Max, Video" - and all three of those were called
    off. The pacing panel on the same screen already said so, in as many words:
    a cancelled buy "is not part of what the campaign was asked to deliver"."""
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="7 Mountains KY", client=CLIENT,
                     account_ids="51251", line_ids="120731", campaign="CTV",
                     product="CTV", canceled=True, live=False,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 6, 30),
                     detail=[{"line_id": "120731", "canceled": True,
                              "starts": "2026-01-01", "ends": "2026-06-30"}]))
    db.add(OrderLine(market="7 Mountains KY", client=CLIENT,
                     account_ids="51251", line_ids="120750",
                     campaign="Video Ads", product="Video",
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 8, 31),
                     detail=[{"line_id": "120750", "canceled": False,
                              "starts": "2026-01-01", "ends": "2026-08-31"}]))
    db.commit()
    got = expected_products(db, CLIENT, "51251", lifetime=True)
    assert "CTV" not in got
    assert "Video" in got


def test_a_product_with_one_cancelled_line_and_one_live_one_still_counts(db):
    """Social Mirror CTV on that same campaign: cancelled on 120751, complete
    on 122725 and 128151. One OrderLine row holds all three, so reading the
    rolled-up flag would drop a product that plainly ran."""
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="7 Mountains KY", client=CLIENT,
                     account_ids="51251", line_ids="120751 122725",
                     campaign="Social Mirror", product="Social Mirror Ads",
                     canceled=True, live=False,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 8, 31),
                     detail=[{"line_id": "120751", "canceled": True,
                              "starts": "2026-01-01", "ends": "2026-06-30"},
                             {"line_id": "122725", "canceled": False,
                              "starts": "2026-07-01", "ends": "2026-08-31"}]))
    db.commit()
    assert expected_products(db, CLIENT, "51251",
                             lifetime=True) == {"Social Mirror Ads"}


def test_a_row_with_no_line_detail_falls_back_to_its_own_flag(db):
    """Rows written before the detail existed still have to answer."""
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="7 Mountains KY", client=CLIENT,
                     account_ids="51251", line_ids="1", campaign="CTV",
                     product="CTV", canceled=False,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 8, 31)))
    db.commit()
    assert expected_products(db, CLIENT, "51251", lifetime=True) == {"CTV"}


def test_the_line_item_dates_out_of_the_detail_are_strings(db):
    """REPORT 2255 DIED ON THIS. The detail is JSON, so its dates come back as
    ISO strings while the campaign window is real dates, and Python will not
    compare the two - it raises. Every re-check of a lifetime went to the
    error page."""
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51251",
                     line_ids="1", campaign="CTV", product="CTV",
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 8, 31),
                     detail=[{"line_id": "1", "canceled": False,
                              "starts": "2026-01-01", "ends": "2026-08-31"}]))
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51251",
                     line_ids="2", campaign="Video Ads", product="Video",
                     canceled=True, live=False,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 6, 30),
                     detail=[{"line_id": "2", "canceled": True,
                              "starts": "2026-01-01", "ends": "2026-06-30"}]))
    db.commit()
    got = expected_products(db, CLIENT, "51251", lifetime=True,
                            window=(dt.date(2026, 1, 1), dt.date(2026, 8, 31)))
    assert got == {"CTV"}


def test_a_paused_product_is_still_owed_on_a_lifetime(db):
    """A PAUSE MEANS IT RAN. A lifetime reports on everything the campaign
    delivered, so a product paused in April belongs on it - unlike on a
    monthly, where "not delivering now" is the whole question.

    Order 51681's lifetime was failed for three of these under a trace reading
    "paused, so not owed either way", which is the MONTHLY sentence printed on
    a lifetime. The wording was wrong, not the check - I dropped them from the
    expectation for one build on the strength of it, and that was the mistake.
    """
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51681",
                     line_ids="1", campaign="Display", product="Display",
                     live=False, paused=True,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 4, 30),
                     detail=[{"line": "1", "canceled": False, "paused": True,
                              "starts": "2026-01-01", "ends": "2026-04-30"}]))
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51681",
                     line_ids="2", campaign="Performance Max",
                     product="Performance Max",
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 12, 31),
                     detail=[{"line": "2", "canceled": False, "paused": False,
                              "starts": "2026-01-01", "ends": "2026-12-31"}]))
    db.commit()
    assert expected_products(db, CLIENT, "51681",
                             lifetime=True) == {"Display", "Performance Max"}
    # And NOT on the monthly, where paused means not delivering.
    assert expected_products(db, CLIENT, "51681",
                             period="2026-08") == {"Performance Max"}


def test_a_product_paused_on_one_line_and_running_on_another_still_counts(db):
    """Paused for a while and back is not paused."""
    from app.db import OrderLine
    from app.roster import expected_products
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51681",
                     line_ids="1 2", campaign="Display", product="Display",
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 12, 31),
                     detail=[{"line": "1", "canceled": False, "paused": True,
                              "starts": "2026-01-01", "ends": "2026-04-30"},
                             {"line": "2", "canceled": False, "paused": False,
                              "starts": "2026-05-01", "ends": "2026-12-31"}]))
    db.commit()
    assert expected_products(db, CLIENT, "51681", lifetime=True) == {"Display"}


def test_the_trace_states_the_fact_and_stops(db):
    """It said "paused, so not owed either way" on both kinds of report, which
    is true of a monthly and the reverse of true on a lifetime - so a lifetime
    finding sat above a line contradicting it."""
    from app.db import OrderLine
    from app.roster import expected_why
    db.add(OrderLine(market="M", client=CLIENT, account_ids="51681",
                     line_ids="1", campaign="Display", product="Display",
                     live=False, paused=True,
                     starts_on=dt.date(2026, 1, 1), ends_on=dt.date(2026, 4, 30)))
    db.commit()
    life = dict(expected_why(db, CLIENT, "51681", period="2026-08",
                             lifetime=True))
    key = next(iter(life))
    # The FACT and nothing else. "paused, so not owed either way" was true of a
    # monthly and the reverse of true on a lifetime; "paused" cannot be wrong
    # on either.
    assert life[key].endswith("· paused")
    assert "not owed" not in life[key] and "belongs" not in life[key]


def test_a_year_in_a_campaign_name_is_not_an_order_id():
    """Order ids are read out of the client name as well as the account column,
    and four digits was wide enough to catch the year. "LMSD - Z90 Secret
    Contest 2026" was filed under the id 2026, and so was every other campaign
    named after the year in every market - so they all matched each other.

    Z90's report came out carrying 51666 51923 53511 54820 54822 54824 55200,
    of which one is Z90's; 55200 belongs to Excel Summer-Fall 2026 over at Red
    Pony Marketing. Its pacing was measured against the lot - 303,201 served
    against 1,957,689 ordered, 85% short - and uploading the Z90 file opened
    the 91X report, because on this key they were the same client."""
    from app.roster import _keyify

    z90 = _keyify("LMSD - Z90 Secret Contest 2026", "54824")
    excel = _keyify("Excel Summer-Fall 2026", "55200")
    assert z90 == {"54824"}
    assert not z90 & excel
    # An id in the name is still an id.
    assert _keyify("Acme - 51742", "") == {"51742"}
    # And the account column is taken as it stands, whatever it looks like.
    assert _keyify("Acme 2026", "1999") == {"1999"}


def test_a_display_order_spends_the_geo_framing_allowance():
    """Geo-Framing may print as an ordinary Display widget, because the report
    has no reliable name of its own for it - but only while geo-framing is the
    only Display-ish thing the client bought.

    Susquehanna River Valley bought both: three Display line items delivering
    202,301 against 175,000, and a Geo-Framing order that served nothing at all.
    One Display widget was answering for both orders, so the order that
    delivered nothing never showed up as missing.
    """
    from app.checks.products import any_of_groups

    # Geo-framing on its own: a plain Display widget still settles it.
    alone = any_of_groups(["Geo-Framing Display Ads"], {"Geo-Framing Display"})
    assert alone == [frozenset({"Geo-Framing Display", "Display"})]

    # Both bought: the geo-framing expectation is geo-framing.
    both = any_of_groups(["Geo-Framing Display Ads", "Display Ads"],
                         {"Geo-Framing Display", "Display"})
    assert both == [frozenset({"Geo-Framing Display"})]

    # Nothing else changes - Amazon's two halves are untouched.
    assert any_of_groups(["Amazon Premium CTV + Video Ads"], {"Display"}) == [
        frozenset({"Amazon CTV", "Amazon Video"})]


def test_the_missing_geo_framing_order_is_a_finding():
    """The whole point of the one above, read the way the check reads it."""
    from app.checks.rules import check_products

    ctx = {"expected_products": {"Display", "Geo-Framing Display",
                                 "Mobile Conquesting"},
           "products": {"Display", "Mobile Conquesting"},
           "expected_any": [frozenset({"Geo-Framing Display"})],
           "is_lifetime": False, "text": "", "page_of": lambda _o: 1}
    got = check_products(ctx)
    assert [f["code"] for f in got] == ["product_missing"]
    assert "Geo-Framing Display" in got[0]["title"]

    # And with only the geo-framing order on the books, the Display widget
    # still settles it and nothing is said.
    ctx["expected_products"] = {"Geo-Framing Display", "Mobile Conquesting"}
    ctx["expected_any"] = [frozenset({"Geo-Framing Display", "Display"})]
    assert check_products(ctx) == []


def test_a_skipped_product_check_says_which_reason():
    """The product check stands down for three different reasons and said all
    three at once, which does not answer the question it is asked: which of
    those is it, on this report, right now.

    The expensive one is the middle. Changing how a product name is read
    re-stamps the import code, so every product finding on the board goes quiet
    until the order export has been read again - a fix ships, the re-check runs,
    and the finding it was written for does not appear.
    """
    from app.checks.rules import check_date_range, check_products, skip_reason

    assert skip_reason(check_products, {"expected_products": None}) == \
        "this client is not on the order list"
    behind = skip_reason(check_products, {"expected_products": {"Display"},
                                          "orders_current": False})
    assert "read again" in behind
    assert skip_reason(check_products, {"expected_products": {"Display"},
                                        "is_seo": True}).startswith("an SEO")
    # A check with one reason still gives the one sentence written for it.
    assert skip_reason(check_date_range, {}) == "the report prints no date range"


def test_the_reason_is_stored_on_the_report():
    """On the report, not in my head. Working out why a check said nothing cost
    a screenshot and a guess every time."""
    import inspect
    from pathlib import Path

    from app.checks import rules

    src = inspect.getsource(rules.run_all)
    assert 'checks[-1]["why"] = skip_reason(rule, ctx)' in src
    viewer = (Path(__file__).resolve().parent.parent / "app" / "templates"
              / "viewer.html").read_text()
    assert "c.why or skip_why.get" in viewer


def test_a_hyphen_wrapped_line_item_is_put_back_together():
    """THE SAME CLIENT, TWO MONTHS, ONE RIGHT AND ONE WRONG.

    July's report carries "Susquehanna River Valley Visitors Bureau -
    Geo-Framing Display" and August's does not, which is the finding. Neither
    one produced it, because the column is narrow enough that the name wraps at
    its own hyphen - pdftotext prints "... - Geo-" and "Framing Display" - and
    the two halves were joined with a space. "Geo- Framing Display" matches no
    product pattern anywhere, so the report carried no Geo-Framing at all and
    the finding could not fire on either month.

    Joined at the hyphen only where the hyphen ends a word: "Bureau -" is the
    separator between the client and the strategy and has a space in front of
    it, and joining that one up would make "Bureau -Keyword Display".
    """
    import subprocess
    from pathlib import Path

    from app.checks.parser import extract_tables
    from app.checks.products import any_of_groups, detect
    from app.checks.rules import run_all

    here = Path(__file__).resolve().parent / "fixtures"
    right = here / "srv_july_has_geoframing.pdf"
    wrong = here / "srv_august_missing_geoframing.pdf"
    if not right.exists() or not wrong.exists():
        pytest.skip("fixtures missing")

    def read(p):
        return subprocess.run(["pdftotext", "-layout", str(p), "-"],
                              capture_output=True, text=True).stdout

    names = [r[0] for t in extract_tables(read(right), strict=True)
             if "Line Item" in (t.title or "") for r in t.rows]
    assert any(n.endswith("Geo-Framing Display") for n in names), names
    # The other wrap on the same page breaks the same way.
    assert any("Geo-Retargeting Event Mobile" in n for n in names), names
    # And the separator is left alone.
    assert any(" - Keyword Display" in n for n in names), names

    assert "Geo-Framing Display" in detect(read(right),
                                           extract_tables(read(right), strict=True))
    assert "Geo-Framing Display" not in detect(read(wrong),
                                               extract_tables(read(wrong), strict=True))

    # Read the way the check reads it: the month that has it says nothing, the
    # month that does not is the finding.
    exp = {"Display", "Geo-Framing Display", "Mobile Conquesting"}
    anyof = any_of_groups(["Display Ads", "Geo-Framing Display Ads",
                           "Mobile Conquesting Display & Video Ads"], exp)
    ok = run_all(right, expected_products=exp, expected_any=anyof)
    bad = run_all(wrong, expected_products=exp, expected_any=anyof)
    assert [f["title"] for f in ok["findings"] if f["code"] == "product_missing"] == []
    assert [f["title"] for f in bad["findings"] if f["code"] == "product_missing"] == \
        ["Ordered but not on the report: Geo-Framing Display"]


# --------------------------------------------------------------------------
# A CANCELLED LINE ITEM'S FLIGHT IS NOT THE PRODUCT RUNNING.
#
# USD - MS Applied Artificial Intelligence bought DOOH twice: one line
# cancelled, covering August, and one live nowhere near it. One OrderLine row
# is one client and one product across every order carrying it, so rolled up
# that reads live, not cancelled, and flying over August - and the August
# report was failed for not carrying a product whose only August line item had
# been called off. The order lines drawer said CANCELED about the very same
# row, one click away.
def _two_line_product(db, product, live, dead):
    """One rolled-up row with two line items behind it - one of them dead."""
    from app.db import OrderLine
    D = dt.date.fromisoformat
    db.add(OrderLine(
        market="Conquest Digital Solutions", client=CLIENT, account_ids="8485",
        line_ids="132267,132270", campaign=product, product=product,
        # The merge takes the widest span and stays live while ANY line is,
        # which is what makes this look like a product that ran all year.
        starts_on=D(min(live[0], dead[0])), ends_on=D(max(live[1], dead[1])),
        live=True, canceled=False,
        flights=[[live[0], live[1]], [dead[0], dead[1]]],
        detail=[{"starts": live[0], "ends": live[1], "canceled": False},
                {"starts": dead[0], "ends": dead[1], "canceled": True}]))


def test_a_product_whose_only_line_this_month_was_cancelled_is_not_expected(db):
    _two_line_product(db, "DOOH",
                      live=("2026-01-01", "2026-03-31"),      # nowhere near August
                      dead=("2026-07-01", "2026-09-30"))      # covers it, called off
    db.commit()
    assert _exp(db, period="2026-08") == set()


def test_a_live_line_this_month_still_expects_the_product(db):
    """The other half of it - one cancelled line does not take the product off
    a month something else on it actually ran in."""
    _two_line_product(db, "DOOH",
                      live=("2026-07-01", "2026-09-30"),
                      dead=("2026-01-01", "2026-03-31"))
    db.commit()
    assert _exp(db, period="2026-08") == {"DOOH"}


def test_a_row_with_no_line_items_kept_answers_as_it_always_did(db):
    """Rows loaded before line items were kept have nothing to read, and the
    rolled-up answer is all there is."""
    _line(db, "Social Mirror Ads", "2026-01-01", "2026-12-31")
    db.commit()
    assert _exp(db, period="2026-08") == {"Social Mirror Ads"}


def test_cancelled_products_reads_the_line_items():
    from app.roster import cancelled_products
    s = _paused_db()
    s.add(_OL(market="m", client="W&L Subaru", account_ids="14885",
              product="Social Mirror", live=True,
              detail=[{"canceled": True, "starts": "2026-06-01", "ends": "2026-09-30"}]))
    s.add(_OL(market="m", client="W&L Subaru", account_ids="14885",
              product="Display", live=True,
              detail=[{"canceled": False, "starts": "2026-06-01", "ends": "2026-09-30"}]))
    s.commit()
    got = cancelled_products(s, "W&L Subaru", "14885")
    assert "Social Mirror" in got and "Display" not in got


def test_back_to_back_line_items_count_every_day_they_ran():
    """Suave Mattress's Social Mirror: 111,111 on 9/2-9/16 and 55,555 on
    9/17-9/30. Every day either line ran counts: 29, not 15."""
    from app.roster import ordered_for
    s = _ce("sqlite://")
    _B.metadata.create_all(s)
    db = _sm(bind=s)()
    db.add_all([
        _OL(market="m", client="Suave Mattress", account_ids="56089",
            product="Social Mirror", live=True, complete=True, impressions=111111,
            line_ids="136388", starts_on=_d.date(2026, 9, 2), ends_on=_d.date(2026, 9, 16),
            flights=[["2026-09-02", "2026-09-16"]]),
        _OL(market="m", client="Suave Mattress", account_ids="56089",
            product="Social Mirror", live=True, impressions=55555,
            line_ids="136389", starts_on=_d.date(2026, 9, 17), ends_on=_d.date(2026, 9, 30),
            flights=[["2026-09-17", "2026-09-30"]]),
    ])
    db.commit()
    row = ordered_for(db, "Suave Mattress", "56089", "2026-09")["Social Mirror"]
    assert row["days"] == 29


def test_a_flight_inside_the_month_keeps_its_monthly_goal():
    """Bulldog Winch: three Display lines, all 9/16-9/30, 690,907 between them.
    The monthly goal is still cut to 15 days; the flight goal rides beside it."""
    from app.roster import ordered_for
    eng = _ce("sqlite://")
    _B.metadata.create_all(eng)
    db = _sm(bind=eng)()
    for lid, imps in (("137123", 207272), ("137124", 345454), ("137125", 138181)):
        db.add(_OL(market="m", client="Bulldog Winch", account_ids="56270",
                   product="Display", live=True, impressions=imps, line_ids=lid,
                   starts_on=_d.date(2026, 9, 16), ends_on=_d.date(2026, 9, 30),
                   flights=[["2026-09-16", "2026-09-30"]]))
    # A line that runs on past the month is still a monthly rate.
    db.add(_OL(market="m", client="Bulldog Winch", account_ids="56270",
               product="Meta", live=True, impressions=100000, line_ids="1",
               starts_on=_d.date(2026, 9, 16), ends_on=_d.date(2027, 7, 31),
               flights=[["2026-09-16", "2027-07-31"]]))
    db.commit()
    got = ordered_for(db, "Bulldog Winch", "56270", "2026-09")
    assert got["Display"]["days"] == 15
    assert got["Display"]["impressions"] == 690907
    assert got["Meta"]["days"] == 15


def test_the_campaign_total_is_spread_over_the_flight():
    """Bloomsburg Foundation's Social Mirror: 66,666 over 8/18-9/30, written
    as 33,333 a month. On the flight, September's 30 of 44 days are 45,454."""
    from app.roster import ordered_for
    eng = _ce("sqlite://")
    _B.metadata.create_all(eng)
    db = _sm(bind=eng)()
    db.add(_OL(market="m", client="Bloomsburg Foundation", account_ids="55726",
               product="Social Mirror", live=True, impressions=33333,
               total_impressions=66666, line_ids="135410",
               starts_on=_d.date(2026, 8, 18), ends_on=_d.date(2026, 9, 30),
               flights=[["2026-08-18", "2026-09-30"]],
               detail=[{"line": "135410", "starts": "2026-08-18", "ends": "2026-09-30",
                        "impressions": 33333, "total_impressions": 66666,
                        "budget": 500, "total_budget": 1000, "canceled": False}]))
    db.commit()
    row = ordered_for(db, "Bloomsburg Foundation", "55726", "2026-09")["Social Mirror"]
    assert row["impressions"] == 33333                 # the monthly goal stays
    assert round(row["flight_goal"]["impressions"]) == round(66666 * 30 / 44)
    assert round(row["flight_goal"]["budget"]) == round(1000 * 30 / 44)


def test_the_clients_other_orders_count_when_the_report_name_differs():
    """Blessing Health System - Recruitment: the file names LinkedIn order
    29741; CTV and the rest are live on 29704 under the order list's name."""
    eng = _ce("sqlite://")
    _B.metadata.create_all(eng)
    s = _sm(bind=eng)()
    s.add_all([
        _OL(market="M", client="Blessing Health System", account_ids="29741",
            product="LinkedIn", starts_on=_d.date(2026, 1, 1),
            ends_on=_d.date(2026, 12, 31)),
        _OL(market="M", client="Blessing Health System", account_ids="29704",
            product="CTV", starts_on=_d.date(2026, 1, 1),
            ends_on=_d.date(2026, 12, 31)),
        _OL(market="M", client="Somebody Else", account_ids="11111",
            product="Meta", starts_on=_d.date(2026, 1, 1),
            ends_on=_d.date(2026, 12, 31)),
    ])
    s.commit()
    got = expected_products(s, "Blessing Health System - Recruitment LinkedIn",
                            "29741", period="2026-11")
    assert got == {"LinkedIn", "CTV"}


def test_a_strategy_name_that_leaves_off_amazon_is_the_amazon_buy():
    """Cornerstone Auto Service bought Amazon CTV and Amazon Video and named its
    strategies "... Behavioral CTV" and "... Behavioral Video"."""
    from app.checks.parser import extract_tables
    from app.checks.products import detect
    from app.checks.rules import check_products
    text = ("Line Item Performance\n"
            " Line Item Name                                   Impressions   Clicks   CTR\n"
            " Cornerstone Auto Service - Owners Behavioral Video   34,959   723   2.07%\n"
            " Cornerstone Auto Service - Owners Behavioral CTV      8,934     0   0.00%\n\n"
            "Amazon Premium CTV Creative Performance\n"
            "Amazon Premium Video Creative Performance\n")
    tables = extract_tables(text)
    found = detect(text, tables)
    assert {"CTV", "Video", "Amazon CTV", "Amazon Video"} <= found
    ctx = {"text": text, "tables": tables, "products": found,
           "expected_products": {"Amazon CTV", "Amazon Video"}}
    assert [f["code"] for f in check_products(ctx)] == []
    # A plain CTV widget is a CTV buy nobody ordered.
    text2 = text + "Connected TV (CTV) Creative Performance\n"
    tables2 = extract_tables(text2)
    ctx2 = dict(ctx, text=text2, tables=tables2, products=detect(text2, tables2))
    out = check_products(ctx2)
    assert [f["code"] for f in out] == ["product_rogue"]
    assert out[0]["title"].endswith(": CTV")


def test_social_mirror_ctvs_ai_creative_widget_is_not_social_mirror():
    from app.checks.parser import extract_tables
    from app.checks.products import detect
    from app.checks.rules import check_products
    text = ("Line Item Performance\n"
            " Line Item Name                                   Impressions   Clicks   CTR\n"
            " IBEW - Retargeting Lookalike Social Mirror CTV   8,162   5   0.06%\n"
            " IBEW - Retargeting Social Mirror                 7,104   4   0.06%\n\n"
            "Social Mirror Creative AI Performance\n"
            "Social Mirror CTV Creative Performance\n")
    tables = extract_tables(text)
    ctx = {"text": text, "tables": tables, "products": detect(text, tables),
           "expected_products": {"Social Mirror CTV"}}
    assert "Social Mirror" in ctx["products"]
    assert check_products(ctx) == []
    # Social Mirror's own creative widget is Social Mirror.
    text2 = text + "Social Mirror Creative Performance\n"
    tables2 = extract_tables(text2)
    ctx2 = dict(ctx, text=text2, tables=tables2, products=detect(text2, tables2))
    assert [f["code"] for f in check_products(ctx2)] == ["product_rogue"]
