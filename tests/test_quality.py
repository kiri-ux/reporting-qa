"""The checks that read the report's words rather than its arithmetic.

The 317-page everything-sample is the reference document. Where a rule fires on
it, the finding is real and named here, so a future change that silences one
fails a test instead of going quiet.
"""
from pathlib import Path

import pytest

from app.checks import quality as q

SAMPLE_TXT = Path("/root/work/sample.txt")
SAMPLE_PDF = Path("/root/work/sample.pdf")


@pytest.fixture(scope="module")
def sample() -> str:
    if not SAMPLE_TXT.exists():
        pytest.skip("everything-sample not present")
    return SAMPLE_TXT.read_text()


# ---------------------------------------------------------------- helpers
def test_grid_rows_joins_a_name_that_wrapped_below_its_own_numbers(sample):
    """TapClicks wraps the tail of a long name onto the NEXT line, under the
    numbers. Reading line by line splits one line item into two."""
    names = [n for n, _ in q.line_item_names(sample)]
    assert "Matt Heilala - Lookalike Facebook/Instagram Premium" in names
    assert "Alpha Roofing - Severe Thunderstorm Weather Trigger Mobile" in names
    # The whole summary grid, not just the ten rows on page one - and each row
    # once, though two grid titles both end in "Line Item Performance".
    # 3,756 in the main grid plus the ten DOOH rows, which count in "DOOH Ads
    # Served" and were being thrown away - and Belmont Park's Family Keyword
    # line, whose name has a gap in it, which was being thrown away too.
    assert len(names) == 3767


def test_section_at_names_the_page_a_fault_is_on(sample):
    i = sample.index("requesting data for more assignments")
    assert q.section_at(sample, i) == "TIKTOK CONVERSIONS"


# ------------------------------------------------- strategy categorization
def test_uncategorized_strategy_lines_are_found(sample):
    out = q.check_strategy_categorized({"text": sample})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    detail = out[0]["detail"]
    # The two that show up on the product breakout donut as their own slices.
    assert "Mad Hatter Chimney Cleaning - Keywords" in detail
    assert "Monterey County Bank - Geo-Retargeting Lookalike" in detail


def test_a_product_word_anywhere_in_the_name_is_enough():
    """Demanding the product come LAST flagged 263 of one report's 3,756 line
    items - trailing order numbers and "- Non-Muncie" are fine names."""
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Retargeting Social Mirror - 132867   100   1   1.00%\n"
            "Acme - Behavioral Display - Non-Muncie      100   1   1.00%\n")
    assert q.check_strategy_categorized({"text": text}) == []


def test_pmax_asset_groups_are_not_uncategorized_strategies():
    """Lakehouse 5143: "Winter" and "Brickman" are Performance Max asset
    groups, filed under PMax by TapClicks."""
    text = ("Performance Max Week by Week Spend Performance\n"
            "Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Winter     13,343   449   3.37%\n"
            "Brickman    1,635   300  18.35%\n")
    assert q.check_strategy_categorized({"text": text}) == []


def test_mobile_retargeting_video_is_a_video_line():
    """School Choice Wisconsin AD 61 (5429) read its Video line as Mobile
    Conquesting."""
    from app.checks.served import report_product
    assert report_product(
        "School Choice Wisconsin Action - AD 61 - Mobile Retargeting Video") == "Video"
    assert report_product("Close Lumber - Geo-Retargeting Mobile") == "Mobile Conquesting"
    assert report_product("Acme - Behavioral Mobile Conquesting") == "Mobile Conquesting"


def test_a_name_with_no_product_word_at_all_is_flagged():
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Keywords   100   1   1.00%\n")
    out = q.check_strategy_categorized({"text": text})
    assert len(out) == 1 and "Acme - Keywords" in out[0]["detail"]


# ------------------------------------------------------------ truncation
def test_a_cell_clipped_mid_word_is_found(sample):
    """"...Behavioral Social Mirro" - the column ate the last letter."""
    out = q.check_truncated_text({"text": sample})
    detail = " ".join(f["detail"] for f in out)
    assert "Behavioral Social Mirro'" in detail


def test_a_longer_sibling_is_not_a_truncation():
    """"Social Mirror" and "Social Mirror CTV" are two line items, not one
    clipped one. This is why the tolerance is three characters."""
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - AI Social Mirror       100   1   1.00%\n"
            "Acme - AI Social Mirror CTV   100   1   1.00%\n")
    assert q.check_truncated_text({"text": text}) == []


def test_a_one_character_product_suffix_is_not_a_truncation():
    """Vici sells YouTube and YouTube+ as two products, so one report carries
    both names one character apart, each spelled in full.

    North Bay Trade Introduction Program's August report was reported as
    having lost the "+" off the end of a cell. It had not: those are two line
    items, and they say so - 12,273 impressions against 6,535. The length
    rule cannot tell them apart and the figures can.
    """
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "TIP - 18-34/Women YouTube     12,273   2   0.02%\n"
            "TIP - 18-34/Women YouTube+     6,535   1   0.02%\n")
    assert q.check_truncated_text({"text": text}) == []


def test_the_same_line_item_printed_short_in_one_widget_is_still_found():
    """Which is what a clipped cell IS - one line item printed twice, once by
    a widget whose column was too narrow for it. Same row, same figures."""
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Behavioral Social Mirror    100   1   1.00%\n"
            "Native Display Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Behavioral Social Mirro     100   1   1.00%\n")
    out = q.check_truncated_text({"text": text})
    assert len(out) == 1
    assert "Behavioral Social Mirro'" in out[0]["detail"]


def test_a_truncation_with_no_figures_to_compare_is_still_reported():
    """A DOOH grid prints a name and one number, and a row whose figures
    cannot be read at all should not quietly stop being reported - somebody
    dismissing a finding costs less than a truncation nobody is shown."""
    from app.checks.quality import _clipped_cells

    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Behavioral Social Mirror    100   1   1.00%\n"
            "Acme - Behavioral Social Mirro     100   1   1.00%\n")
    assert _clipped_cells(text)[0] == [
        ("Acme - Behavioral Social Mirro", "Acme - Behavioral Social Mirror")]


def test_a_whole_word_added_is_not_a_truncation():
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Display      100   1   1.00%\n"
            "Acme - Display AI   100   1   1.00%\n")
    assert q.check_truncated_text({"text": text}) == []


def test_an_ellipsis_label_is_found():
    """The chart kind: "Category Tar...: 77.78%" needs wrap text turned on."""
    text = ("Line Item Performance\n"
            "Name   Impressions   Clicks   CTR\n"
            "Acme - Display   100   1   1.00%\n"
            "Category Tar...: 77.78%\n")
    out = q.check_truncated_text({"text": text})
    assert any("Category Tar..." in f["detail"] for f in out)


# ------------------------------------------------------- widget errors
def test_the_tiktok_widget_error_is_found(sample):
    out = q.check_widget_errors({"text": sample})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "TIKTOK CONVERSIONS" in out[0]["detail"]


def test_a_clean_report_reports_no_widget_errors():
    assert q.check_widget_errors({"text": "OVERVIEW - PAGE 1\nAll fine.\n"}) == []


# ------------------------------------------------- Social Mirror ad sizes
SIZED = ("SOCIAL MIRROR ADS - PAGE 1\n"
         "Social Mirror Creative Performance\n"
         "Preview Image   Creative Name   Impressions   Clicks   CTR\n"
         "                ESUMC_300x250-Youth-2026.jpg   8,329   732   8.79%\n"
         "                ICPA_8.17_Social Mirror_The countdown is on!"
         "   3,187   256   8.03%\n")


def test_a_social_mirror_creative_carrying_an_ad_size_is_found():
    out = q.check_social_mirror_sizes({"text": SIZED, "market": "Conquest"})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "ESUMC_300x250-Youth-2026.jpg" in out[0]["detail"]
    assert "countdown" not in out[0]["detail"]


def test_display_creatives_keep_their_sizes():
    """Only Social Mirror. A Display name carries 728x90 by design."""
    text = ("DISPLAY ADS - PAGE 1\n"
            "Display Creative Performance\n"
            "Preview Image   Creative Name   Impressions   Clicks   CTR\n"
            "                Farmington_PYCE Fall 728x90.gif   4,380   88   2.01%\n")
    assert q.check_social_mirror_sizes({"text": text, "market": "Conquest"}) == []


def test_curtis_keeps_the_sizes_because_they_asked_for_them():
    assert q.check_social_mirror_sizes(
        {"text": SIZED, "market": "Curtis Media Group"}) == []


def test_the_samples_social_mirror_creatives_carry_no_sizes(sample):
    assert q.check_social_mirror_sizes({"text": sample, "market": "Conquest"}) == []


# ------------------------------------------------- conversion / creative names
def test_a_blank_conversion_name_is_found():
    """A nameless row prints indented to the numbers, so its first cell is one."""
    text = ("DISPLAY CONVERSIONS - PAGE 1\n"
            " Conversion Name        Click Conversions\n"
            "Sun Federal Apply Page View   21   1   0\n"
            "                              20   1   0\n")
    out = q.check_conversion_names({"text": text})
    assert any(f["code"] == "conversion_name_blank" for f in out)


def test_unnamed_reads_a_number_in_the_name_column_as_no_name():
    assert q.unnamed("") and q.unnamed("  ") and q.unnamed("20") and q.unnamed("1,024")
    assert not q.unnamed("Sun Federal Apply Page View")


def test_a_conversion_named_retargeting_is_found():
    text = (" Conversion Name        Click Conversions\n"
            "Acme - Retargeting   21   1   0\n")
    out = q.check_conversion_names({"text": text})
    assert any(f["code"] == "conversion_name_retargeting" for f in out)


def test_the_samples_conversions_are_all_named(sample):
    assert q.check_conversion_names({"text": sample}) == []


def test_the_samples_creatives_are_all_named(sample):
    assert q.check_creative_names({"text": sample}) == []


# ------------------------------------------------------ blank screenshots
def test_the_screenshot_cells_are_located_by_their_coordinates():
    """Screenshot images are not in the text layer, so the cells have to be cut
    out of a rendering - which needs the row labels' coordinates."""
    if not SAMPLE_PDF.exists():
        pytest.skip("everything-sample not present")
    pages = q.page_words(SAMPLE_PDF)
    page = next(p for p in pages if any(w[4] == "Screenshots" for w in p["words"]))
    top, bottom, cells = q._screenshot_cells(page)
    assert bottom > top
    assert len(cells) == 3
    assert cells[0][2].startswith("300x250-WFNissan-Geofencing-Ad1")


def test_a_populated_screenshot_row_passes():
    if not SAMPLE_PDF.exists():
        pytest.skip("everything-sample not present")
    assert q.check_blank_screenshots({"path": SAMPLE_PDF}) == []


def test_is_blank_separates_an_ad_from_an_empty_cell():
    """A real ad has thousands of colors; an empty cell has the table fill and
    its border. There is nothing in between, which is why the threshold is a
    flat count."""
    from PIL import Image
    flat = Image.new("RGB", (60, 60), (102, 163, 209))
    assert q.is_blank(flat)

    ad = Image.new("RGB", (60, 60))
    ad.putdata([(x * 4 % 256, y * 4 % 256, (x + y) % 256)
                for y in range(60) for x in range(60)])
    assert not q.is_blank(ad)


def test_a_border_alone_still_counts_as_blank():
    from PIL import Image
    im = Image.new("RGB", (60, 60), (102, 163, 209))
    for i in range(60):
        im.putpixel((i, 0), (0, 102, 179))
        im.putpixel((0, i), (0, 102, 179))
    assert q.is_blank(im)


# ------------------------------------------------------------- grid bounds
# Where one grid stops is the whole game for these rules. Every finding below
# was a false positive at some point in getting it right.
def test_a_grid_stops_at_the_next_widget_title():
    """A DOOH publisher list under an empty line item grid was reported as
    twenty badly named strategies."""
    text = ("DOOH Line Item Performance\n"
            "Strategy Name        DOOH Ads Served\n"
            "\n"
            " Site and App Performance\n"
            " Name          Impressions   Clicks   CTR\n"
            "screenversemedia.com   13,868   0   0.00%\n"
            "coinstar.com            1,584   0   0.00%\n")
    assert q.check_strategy_categorized({"text": text}) == []


def test_a_wrapped_name_ending_in_a_widget_word_does_not_end_the_grid():
    """"Services/Homeowners/Retargeting Performance" is the tail of a line item
    name, not a title. Treating it as one cut a 3,756-row grid off at 30."""
    text = ("Line Item Performance\n"
            "Line Item Name   Impressions   Clicks   CTR\n"
            "Peters - Troy - HVAC   10,412   203   1.95%\n"
            "Services/Homeowners/Retargeting Performance\n"
            "Max\n"
            "Durham Lead - Address Retargeting Mobile   10,183   7   0.07%\n"
            "Acme - Keywords   100   1   1.00%\n")
    out = q.check_strategy_categorized({"text": text})
    assert len(out) == 1 and "Acme - Keywords" in out[0]["detail"]


def test_a_grid_stops_when_the_page_header_changes_section(sample):
    """The header shares its line with "Date range", so a chrome filter that
    ran first threw it away and a grid ran on for two hundred pages."""
    i = sample.index("Mobile Conquesting Creative Performance")
    rows = q.grid_rows(sample, i + 40)
    assert all("BARCK" not in n for n, _ in rows)
    assert len(rows) < 60


def test_every_real_fixture_stays_clean_of_the_new_rules():
    """Seven real reports. The word-reading rules must not invent work."""
    from app.checks.parser import pdf_text
    fixtures = sorted((Path(__file__).parent / "fixtures").glob("*.pdf"))
    if not fixtures:
        pytest.skip("no fixtures")
    noisy = {}
    for f in fixtures:
        text = pdf_text(f)
        ctx = {"text": text, "market": "", "path": f}
        for fn in (q.check_strategy_categorized, q.check_truncated_text,
                   q.check_conversion_names, q.check_creative_names,
                   q.check_social_mirror_sizes, q.check_widget_errors):
            out = fn(ctx)
            if out:
                noisy.setdefault(f.name, []).extend(x["title"] for x in out)
    assert noisy == {}, noisy


# ------------------------------------------- social placement vs its totals
def test_the_placement_grid_is_read_despite_its_prose_column(sample):
    """A "Where your ads appear" paragraph sits between the name and the
    numbers, so "every cell after the first is a number" is false of every row.
    """
    m = q.PLACEMENT_GRID.search(sample)
    rows = q._placement_rows(sample, m.end())
    assert len(rows) == 10
    assert rows[0] == ("Facebook Feed", 389012.0, 9887.0)
    assert rows[-1][0] == "Unknown"


def test_the_platform_tiles_are_read(sample):
    assert q._tile(sample, "Facebook News Feed Performance") == (810307.0, 16116.0, 1.99)
    assert q._tile(sample, "Instagram Performance") == (201135.0, 2778.0, 1.38)


def test_a_grid_under_its_total_is_fine(sample):
    """The grid shows ten placements and Meta has more than ten, so coming in
    under the total is the normal case and says nothing."""
    assert q.check_social_placement_totals({"text": sample}) == []


def test_a_grid_over_its_total_is_a_double_count():
    text = ("PUBLISHERS & INVENTORY - PAGE 1\n"
            "Social Placement Performance\n"
            " Placement      Where your ads appear   Impressions   Clicks   CTR\n"
            "Facebook Feed   Your ads appear here.      20,000       400   2.00%\n"
            "Facebook Reels  Your ads appear here.      20,000       400   2.00%\n"
            "Facebook News Feed Performance\n"
            "  35,785   857   2.39%\n"
            "  Impressions  Clicks  CTR\n")
    out = q.check_social_placement_totals({"text": text})
    assert any(f["code"] == "placement_over_total" for f in out)


def test_a_tile_whose_ctr_disagrees_with_itself_is_found():
    text = ("Social Placement Performance\n"
            "Facebook News Feed Performance\n"
            "  35,785   857   9.99%\n"
            "  Impressions  Clicks  CTR\n")
    out = q.check_social_placement_totals({"text": text})
    assert any(f["code"] == "tile_ctr" for f in out)


def test_threads_and_unknown_are_not_counted_against_a_platform(sample):
    """Neither belongs to Facebook or Instagram, and adding them to either
    would push the grid over the total and invent a double count."""
    assert q._platform_of("Threads") == ""
    assert q._platform_of("Unknown") == ""
    assert q._platform_of("Instagram Reels") == "instagram"
    assert q._platform_of("Audience Network (Native, Banner, and Interstital)") == "audience"


# ---------------------------------------------------------------- the working
def test_a_trace_is_cleaned_before_anyone_reads_it():
    """TapClicks' icon font leaks private-use glyphs into the text layer, and a
    device name arrives with its whole Description column glued on."""
    from app.checks.rules import _clean, _short_name
    assert _clean("Site and App  Performance") == "Site and App Performance"
    assert _short_name(
        "Desktop A personal computing device that remains stationary.") == "Desktop"
    assert _short_name("Connected TV An internet enabled device") == "Connected TV"
    assert _short_name("Acme - Behavioral Display", 60) == "Acme - Behavioral Display"


def test_the_ctr_finding_carries_its_arithmetic():
    """The point of the trace: the numbers that produced the verdict, without
    anyone having to read the code to find out where they came from."""
    from app.checks.rules import run_all
    pdf = Path(__file__).parent / "fixtures" / "central_penn.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    r = run_all(pdf)
    f = next(x for x in r["findings"] if x["code"] == "ctr_excludes_products")
    labels = [t["label"] for t in f["trace"]]
    assert "Stated CTR" in labels
    assert "After leaving those out" in labels
    assert "Filtered clicks / filtered impressions" in labels


def test_a_gap_inside_a_line_item_name_does_not_lose_the_row():
    """Belmont Park. "Belmont Park - Family -   Family Keyword Social Mirror"
    has three spaces in the middle of its own name, so its second cell was the
    rest of the name rather than a number and the whole row was dropped - the
    15,253 impressions and 71 clicks the report was then failed for."""
    pdf = Path(__file__).parent / "fixtures" / "belmont_park_gap_in_name.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    from app.checks.parser import pdf_text
    rows = q.line_item_totals(pdf_text(str(pdf)))
    assert len(rows) == 14
    assert sum(r[1] for r in rows) == 224870
    assert sum(r[2] for r in rows) == 1601
    assert any("Family Keyword Social Mirror" in r[0] for r in rows)


def test_belmont_park_adds_up_and_says_nothing():
    from app.checks.rules import run_all
    pdf = Path(__file__).parent / "fixtures" / "belmont_park_gap_in_name.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    codes = {f["code"] for f in run_all(pdf)["findings"]}
    assert "line_items_under_total" not in codes
    assert not {c for c in codes if "clicks" in c and "unaccounted" in c}


def test_a_row_whose_figures_printed_on_the_line_below_is_whole():
    """Collective Heads. A name tall enough moved the impressions and clicks
    onto their own line under it, leaving the CTR and national average beside
    the first line of the name. The all-figures line was not a row and not the
    tail of one, so it went - 99,848 impressions and 526 clicks."""
    pdf = Path(__file__).parent / "fixtures" / "collective_heads_split_row.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    from app.checks.parser import pdf_text
    rows = q.line_item_totals(pdf_text(str(pdf)))
    assert len(rows) == 3
    assert sum(r[1] for r in rows) == 208965
    assert sum(r[2] for r in rows) == 718
    assert (99848.0, 526.0) == (rows[0][1], rows[0][2])


def test_collective_heads_is_clean():
    from app.checks.rules import run_all
    pdf = Path(__file__).parent / "fixtures" / "collective_heads_split_row.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    assert run_all(pdf)["findings"] == []


def test_a_blank_line_keeps_the_figures_below_it_out():
    """The rescue only reaches the line immediately under the row. A gap means
    those numbers belong to whatever comes next, not to the row above."""
    text = ("OVERVIEW - PAGE 1\n"
            "Line Item Performance\n"
            " Line Item Name    Impressions   Clicks   CTR\n"
            "\n"
            " Acme Co - Display                  0.50%    9.10\n"
            "\n"
            "        10,000     50\n")
    rows = q.line_item_totals(text)
    assert rows == [("Acme Co - Display", 9.1, 0.0)]


def test_prose_ending_in_a_figure_is_still_not_a_row():
    text = ("OVERVIEW - PAGE 1\n"
            "Line Item Performance\n"
            " Line Item Name    Impressions   Clicks   CTR\n"
            "\n"
            " Acme Co - Display   10,000   50   0.50%\n"
            "\n"
            " This campaign delivered across the whole market and reached an\n"
            "   audience of roughly   40,000\n")
    rows = q.line_item_totals(text)
    assert len(rows) == 1 and rows[0][1] == 10000 and rows[0][2] == 50


# ------------------------------------------------------------ site CTR
def test_a_site_clicking_at_46_percent_is_found():
    """The real one: "Slicing Hero: Sword Master", 783 impressions, 365 clicks.
    An ad under a button people are trying to press."""
    text = ("PUBLISHERS & INVENTORY - PAGE 1\n"
            "Site and App Performance\n"
            " Name    Impressions   Clicks   CTR\n"
            "imdb.com                     9,401     2    0.02%\n"
            "T-Mobile Play                7,321   168    2.29%\n"
            "Slicing Hero: Sword Master     783   365   46.62%\n")
    out = q.check_site_ctr({"text": text})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "Slicing Hero" in out[0]["detail"]
    assert "T-Mobile Play" not in out[0]["detail"]
    # A finished campaign has no site left to block.
    assert q.check_site_ctr({"text": text, "is_lifetime": True}) == []
    from app.checks.rules import _rule_applies, skip_reason
    life = {"text": text, "is_lifetime": True}
    assert not _rule_applies(q.check_site_ctr, life)
    assert skip_reason(q.check_site_ctr, life) == "not checked on a lifetime"


def test_a_handful_of_impressions_is_not_evidence():
    """9 clicks on 30 impressions is 30% and means nothing."""
    text = ("Site and App Performance\n"
            " Name   Impressions   Clicks   CTR\n"
            "Tiny App      30     9   30.00%\n")
    assert q.check_site_ctr({"text": text}) == []


def test_the_samples_sites_are_all_below_the_ceiling(sample):
    assert q.check_site_ctr({"text": sample}) == []


def test_a_glued_widget_title_is_stripped_from_a_site_name():
    """The last row of a grid absorbs the next widget's heading as if it were a
    wrapped name, so "minefun.io" arrived as "minefun.io Top CTV Publishers"."""
    text = ("Site and App Performance\n"
            " Name   Impressions   Clicks   CTR\n"
            "minefun.io Top CTV Publishers   95   24   25.26%\n")
    out = q.check_site_ctr({"text": text})
    assert "minefun.io:" in out[0]["detail"]
    assert "Publishers" not in out[0]["detail"]


# ------------------------------------------- video and audio owe a rate
def test_the_sample_reports_completion_for_every_watched_product(sample):
    """Every video and audio section of the everything-sample carries it."""
    assert q.check_completion_present({"text": sample}) == []


def test_a_video_section_with_no_completion_is_found():
    text = ("VIDEO ADS - PAGE 1\n"
            "Video Creative Performance\n"
            "Preview   Creative Name   Impressions   Clicks   CTR\n"
            "          spot.mp4          1,000   10   1.00%\n")
    out = q.check_completion_present({"text": text})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "Video" in out[0]["detail"]


def test_an_online_audio_section_with_no_completion_is_found():
    text = ("ONLINE AUDIO ADS - PAGE 1\n"
            "Online Audio Creative Performance\n"
            "Creative Name   Impressions   Clicks   CTR\n"
            "spot.mp3            2,762    0   0.00%\n")
    # Owned by check_required_widgets now, as a missing widget.
    assert q.check_completion_present({"text": text}) == []
    from app.checks.rules import check_required_widgets
    out = check_required_widgets({"text": text, "products": {"Online Audio"}})
    assert [f["title"] for f in out if "Audio" in f["title"]] == [
        "No Online Audio Completion Performance by Line Item widget"]


def test_completion_reported_as_a_column_counts(sample):
    """Social Mirror CTV has no completion WIDGET - its rate is a column inside
    the creative grid. A list of exact widget titles would have failed it."""
    body = q.section_bodies(sample)["SOCIAL MIRROR CTV ADS"]
    assert "Completion Performance" not in body
    assert "Video Completion Rate" in body
    assert q.check_completion_present({"text": sample}) == []


def test_display_and_dooh_do_not_owe_a_completion_rate():
    """Nothing gets watched to the end on a display banner or a billboard."""
    text = ("DISPLAY ADS - PAGE 1\nDisplay Creative Performance\n"
            "DOOH ADS - PAGE 1\nDOOH Creative Performance\n")
    assert q.check_completion_present({"text": text}) == []


def test_amazon_display_alone_does_not_owe_one():
    """Amazon Premium Display shares the section and has nothing to complete."""
    text = ("AMAZON ADS - PAGE 1\n"
            "Amazon Premium Display Creative Performance\n"
            "Creative Name   Preview Link   Impressions   Clicks   CTR\n"
            "banner.jpg      Click to View     1,000   10   1.00%\n")
    assert q.check_completion_present({"text": text}) == []


def test_amazon_video_in_the_same_section_does_owe_one():
    text = ("AMAZON ADS - PAGE 1\n"
            "Amazon Premium Video Creative Performance\n"
            "Creative Name   Preview Link   Impressions   Clicks   CTR\n"
            "spot.mp4        Click to View     1,000   10   1.00%\n")
    out = q.check_completion_present({"text": text})
    assert len(out) == 1 and "Amazon Premium Video" in out[0]["detail"]


# The older template prints no section banners at all, so there is nothing to
# look inside and the question has to be asked of the whole report.
def test_a_report_with_no_section_banners_falls_back_to_its_products():
    out = q.check_completion_present(
        {"text": "Digital Marketing Report\nCTV Creative Performance\n",
         "products": {"CTV", "Display"}})
    assert len(out) == 1 and "CTV" in out[0]["detail"]


def test_the_fallback_is_satisfied_by_the_word_anywhere():
    out = q.check_completion_present(
        {"text": "Video Completion Performance by Line Item\n",
         "products": {"Video"}})
    assert out == []


def test_the_fallback_says_nothing_without_a_watched_product():
    assert q.check_completion_present(
        {"text": "Display Creative Performance\n",
         "products": {"Display", "Mobile Conquesting"}}) == []


def test_one_products_completion_tile_does_not_answer_for_another():
    """CONGRESSMAN MIKE KELLY, JULY. Page one carries a "CTV Completion Rate"
    tile. Page four carries an Online Audio table with Impressions, Clicks and
    CTR and no completion rate at all, and the report passed - because the check
    asked whether the word appeared ANYWHERE, and it did, once, about CTV."""
    text = ("Digital Marketing Report\n"
            "CTV Completion Rate\n99.02%\n"
            "Online Audio Performance by Line Item\n"
            "Line Item   Impressions   Clicks   CTR\n"
            "WQLN Audio    119,133   64   0.05%\n")
    from app.checks.rules import check_required_widgets
    out = check_required_widgets({"text": text,
                                  "products": {"CTV", "Online Audio"}})
    assert "No Online Audio Completion Performance by Line Item widget" in [
        f["title"] for f in out]


def test_naming_the_audio_widget_properly_clears_it():
    """The same report once the widget is the one it should have been."""
    text = ("Digital Marketing Report\n"
            "CTV Completion Rate\n99.02%\n"
            "Online Audio Completion Performance\n"
            "Line Item   Impressions   Completion Rate\n")
    assert q.check_completion_present(
        {"text": text, "products": {"CTV", "Online Audio"}}) == []


def test_both_real_fixtures_with_video_report_their_completion():
    """central_penn runs CTV, watsontown runs CTV and Video. Both print it."""
    from app.checks.parser import pdf_text
    for stem in ("central_penn", "watsontown"):
        f = Path(__file__).parent / "fixtures" / f"{stem}.pdf"
        if not f.exists():
            pytest.skip("fixture missing")
        assert "Completion" in pdf_text(f)


def test_dooh_and_tiktok_never_owe_a_completion_rate():
    """Nothing gets watched to the end on a billboard, and TikTok does not
    report completion. Neither is in the owed list, on either path."""
    from app.checks.quality import COMPLETION_OWED, WATCHED_PRODUCTS
    owed = {s for s, _o in COMPLETION_OWED}
    assert "DOOH ADS" not in owed and "TIKTOK ADS" not in owed
    assert "DOOH" not in WATCHED_PRODUCTS and "TikTok" not in WATCHED_PRODUCTS

    text = ("DOOH ADS - PAGE 1\nDOOH Creative Performance\n"
            "TIKTOK ADS - PAGE 1\nTikTok Creative Performance\n")
    assert q.check_completion_present({"text": text}) == []
    assert q.check_completion_present(
        {"text": "DOOH Creative Performance\n",
         "products": {"DOOH", "TikTok"}}) == []


def test_a_dooh_video_line_item_is_dooh_not_video():
    """"... Venue Targeting DOOH Video" was read as Video by the generic tail,
    which put a billboard campaign on the report as a video product - and would
    then have demanded a completion rate for it."""
    import re as _re
    from app.checks.products import TAIL_PATTERNS

    def tail(name):
        return next((p for p, rx in TAIL_PATTERNS if _re.search(rx, name)), None)

    assert tail("Acme - Venue Targeting DOOH Video") == "DOOH"
    assert tail("Acme - Venue Targeting DOOH Display") == "DOOH"
    assert tail("Acme - Venue Targeting DOOH") == "DOOH"
    # and the generic tails still work on everything else
    assert tail("Acme - Retargeting Video") == "Video"
    assert tail("Acme - AI Display") == "Display"


# ------------------------------------------------------------ geo-fencing
def test_an_empty_geofence_widget_is_not_a_pass():
    """TapClicks prints the heading and the column header whether or not there
    is data under them. "The heading is here" was enough to tick "Every
    geo-fencing row has a business name" on reports with no geo-fencing rows
    at all - a claim about nothing."""
    from app.checks.rules import _geofence_rows, _rule_applies, check_geofence_names

    empty = ("Mobile Conquesting Geo-Fencing Performance\n"
             "Business Name   Address   City   State   Zip   Impressions\n"
             "\n")
    assert _geofence_rows(empty) == []
    assert _rule_applies(check_geofence_names, {"text": empty}) is False


def test_a_geofence_widget_with_rows_is_judged():
    from app.checks.rules import _geofence_rows, _rule_applies, check_geofence_names

    filled = ("Mobile Conquesting Geo-Fencing Performance\n"
              "Business Name   Address   City   State   Zip   Impressions   Clicks   CTR\n"
              "Bay City Point  500 E 23rd St  Panama City  FL  32405  3,330  6  0.18%\n")
    assert len(_geofence_rows(filled)) == 1
    assert _rule_applies(check_geofence_names, {"text": filled}) is True


def test_no_geofence_widget_at_all_still_abstains():
    from app.checks.rules import _rule_applies, check_geofence_names
    assert _rule_applies(check_geofence_names,
                         {"text": "Display Creative Performance\n"}) is False


def test_the_samples_geofence_rows_are_found(sample):
    from app.checks.rules import _geofence_rows
    assert len(_geofence_rows(sample)) >= 15


# ------------------------------------------------------------ store visits
STORES = ("VISITS - PAGE 1\n"
          "Mobile Conquesting Visit Performance   Mobile Conquesting Number of Store Locations\n"
          "\n"
          "                                                          3\n"
          "                                        " + q.LOCATIONS_LABEL + "\n"
          "\n"
          "                                        Mobile Conquesting Visits by Store Location\n"
          "                                        Business Name   Address   City   State   Zip   Visits\n"
          "\n"
          "                                        Close's Lumber   142 Davis St   Bradford   PA   16701   200\n"
          "                                        Close's Lumber   11 Buckler DR   Roulette   PA   16746     3\n"
          "                                        Close's Lumber   625 N Union ST   Olean   NY   14760     1\n"
          "\n"
          "           204                816\n"
          "\n"
          "        Visits               Estimated Visits (4x Verified Data)\n")


def test_a_consistent_visits_page_says_nothing():
    got = q.store_visits(STORES)
    assert got["locations"] == 3 and len(got["rows"]) == 3 and got["visits"] == 204
    assert q.check_store_visits({"text": STORES}) == []


def test_a_location_count_that_does_not_match_the_table_is_found():
    text = STORES.replace("                          3\n", "                          5\n")
    out = q.check_store_visits({"text": text})
    assert any(f["code"] == "store_locations_mismatch" for f in out)


def test_visits_that_do_not_match_the_table_are_found():
    text = STORES.replace("           204     ", "           250     ")
    out = q.check_store_visits({"text": text})
    f = next(x for x in out if x["code"] == "store_visits_mismatch")
    assert "204" in f["detail"] and "250" in f["detail"]


def test_a_clipped_table_is_not_expected_to_add_up():
    """Ten rows of a longer list cannot sum to the whole, and saying so every
    month would be noise, not a finding."""
    text = STORES.replace("Business Name",
                          "Grid contains more rows, but they have been clipped.\nBusiness Name")
    text = text.replace("           204     ", "           250     ")
    assert q.check_store_visits({"text": text}) == []


def test_ten_rows_under_a_bigger_location_count_is_the_row_cap():
    rows = "".join(f"                                        Circle K   {100 + n} Main St   Raleigh   NC   2760{n}   {50 - n}\n"
                   for n in range(10))
    text = (STORES.replace("                          3\n", "                          77\n")
            .replace("           204     ", "           1,836     "))
    head, _, tail = text.partition("                                        Close's Lumber   142")
    tail = tail[tail.index("\n\n"):]
    text = head + rows + tail
    got = q.store_visits(text)
    assert len(got["rows"]) == 10 and got["locations"] == 77 and got["clipped"]
    assert q.check_store_visits({"text": text}) == []


def test_ten_rows_that_should_be_all_of_them_still_have_to_add_up():
    rows = "".join(f"                                        Circle K   {100 + n} Main St   Raleigh   NC   2760{n}   {50 - n}\n"
                   for n in range(10))
    text = (STORES.replace("                          3\n", "                          10\n")
            .replace("           204     ", "           1,836     "))
    head, _, tail = text.partition("                                        Close's Lumber   142")
    tail = tail[tail.index("\n\n"):]
    text = head + rows + tail
    out = q.check_store_visits({"text": text})
    assert any(f["code"] == "store_visits_mismatch" for f in out)


def test_the_samples_visits_page_reconciles(sample):
    got = q.store_visits(sample)
    assert got and got["locations"] == 1 and got["rows"] == [1.0] and got["visits"] == 1
    assert q.check_store_visits({"text": sample}) == []


TWO_NAMES_ONE_ADDRESS = (
    "VISITS - PAGE 1\n"
    "Mobile Conquesting Visit Performance   Mobile Conquesting Number of Store Locations\n"
    "\n"
    "                                                          1\n"
    "                                        " + q.LOCATIONS_LABEL + "\n"
    "\n"
    "                                        Mobile Conquesting Visits by Store Location\n"
    "                                        Business Name   Address   City   State   Zip   Visits\n"
    "\n"
    "                                        Belmont Park   3146 Mission BLVD   San Diego   CA   92109   78\n"
    "                                        Belmont Park - custom   3146 Mission BLVD   San Diego   CA   92109   27\n"
    "\n"
    "           105                420\n"
    "\n"
    "        Visits               Estimated Visits (4x Verified Data)\n")


def test_one_store_entered_under_two_names_is_one_location():
    """The headline counts places and the table counts rows. Same address, so
    the two agree and there is nothing to say."""
    got = q.store_visits(TWO_NAMES_ONE_ADDRESS)
    assert len(got["rows"]) == 2 and got["addresses"] == 1
    assert q.check_store_visits({"text": TWO_NAMES_ONE_ADDRESS}) == []


def test_a_wrapped_address_still_pairs_up():
    text = TWO_NAMES_ONE_ADDRESS.replace(
        "3146 Mission BLVD   San Diego   CA   92109   78\n",
        "3146 Mission   San Diego   CA   92109   78\n"
        "                                                       BLVD\n")
    text = text.replace(
        "3146 Mission BLVD   San Diego   CA   92109   27\n",
        "3146 Mission   San Diego   CA   92109   27\n"
        "                                                       BLVD\n")
    assert q.store_visits(text)["addresses"] == 1
    assert q.check_store_visits({"text": text}) == []


def test_two_real_addresses_under_one_headline_still_fails():
    text = TWO_NAMES_ONE_ADDRESS.replace("3146 Mission BLVD   San Diego   CA   92109   27",
                                         "700 Garnet AVE   San Diego   CA   92109   27")
    f = next(x for x in q.check_store_visits({"text": text})
             if x["code"] == "store_locations_mismatch")
    assert "2 addresses" in f["detail"]


def test_the_repeat_count_is_named_when_they_still_disagree():
    text = TWO_NAMES_ONE_ADDRESS.replace(
        "                                                          1\n",
        "                                                          4\n")
    f = next(x for x in q.check_store_visits({"text": text})
             if x["code"] == "store_locations_mismatch")
    assert "1 address" in f["detail"] and "2 rows" in f["detail"]


def test_visits_are_still_added_up_across_every_row():
    """Two rows at one address are one location and two lots of visits."""
    text = TWO_NAMES_ONE_ADDRESS.replace("           105     ", "           78      ")
    f = next(x for x in q.check_store_visits({"text": text})
             if x["code"] == "store_visits_mismatch")
    assert "105" in f["detail"]


def test_a_report_with_no_visits_page_abstains():
    from app.checks.rules import _rule_applies, check_store_visits
    assert q.store_visits("Display Creative Performance\n") is None
    assert _rule_applies(check_store_visits, {"text": "Display Ads\n"}) is False


def test_a_display_creative_widget_really_does_mean_display_ran():
    """Field Of Dreams looked like a false positive - a Mobile Conquesting
    report credited with Display off a line item called "AI Display". It turned
    out to carry a Display Creative Performance widget, so the finding was
    right. The tails were nearly removed over a bug that was not there."""
    from app.checks.parser import extract_tables
    from app.checks.products import detect
    text = ("Display Creative Performance\n"
            "Preview Image   Creative Name   Impressions   Clicks   CTR\n"
            "                Field Of Dreams_7.14__888x138   11,199   117   1.04%\n")
    assert "Display" in detect(text, extract_tables(text, strict=True))


# ---------------------------------------------------------------------- DOOH
DOOH_AND_REST = ("DOOH ADS - PAGE 1\n"
                 "DOOH Line Item Performance\n"
                 "Strategy Name                       DOOH Ads Served\n"
                 "\n"
                 "Service One CU - Venue Targeting DOOH Video    36,666\n"
                 "\n"
                 "LINE ITEMS - PAGE 1\n"
                 "Line Item Performance\n"
                 "Line Item Name          Impressions   Clicks   CTR\n"
                 "Service One CU - Auto Loans     64,242   500   0.78%\n"
                 "Service One CU - AI CTV         36,057   103   0.29%\n")


def test_a_dooh_row_counts_towards_the_line_item_total():
    """DOOH counts in "DOOH Ads Served" and has no clicks or CTR column, so its
    rows are a name and one number. The three-cell rule that keeps prose out of
    every other grid threw all of them away, and Service One Credit Union was
    failed for a line item sum that came up short by exactly its DOOH figure."""
    rows = q.line_item_totals(DOOH_AND_REST)
    dooh = [r for r in rows if "DOOH" in r[0]]
    assert dooh == [("Service One CU - Venue Targeting DOOH Video", 36666.0, 0.0)]
    assert sum(r[1] for r in rows) == 36666 + 64242 + 36057


def test_a_dooh_row_brings_no_clicks_with_it():
    """There is no clicks column to read, and inventing one would break the
    other half of the same check."""
    assert all(r[2] == 0.0 for r in q.line_item_totals(DOOH_AND_REST)
               if "DOOH" in r[0])


def test_the_two_cell_rule_is_only_used_on_dooh_grids():
    """Everywhere else a two-cell line is a wrapped name or a stray caption,
    and taking them as rows is how a grid runs away with itself."""
    text = ("LINE ITEMS - PAGE 1\n"
            "Line Item Performance\n"
            "Line Item Name    Impressions   Clicks   CTR\n"
            "Acme - AI Display     14,524   163   1.12%\n"
            "Some caption           99\n")
    names = [n for n, _ in q.line_item_names(text)]
    assert names == ["Acme - AI Display Some caption 99"] or "Some caption" not in names


def test_the_samples_line_items_now_include_its_dooh(sample):
    rows = q.line_item_totals(sample)
    dooh = [r for r in rows if "DOOH" in r[0]]
    assert len(dooh) == 10
    assert sum(r[1] for r in dooh) == 9540
    # and the whole grid now lands within half a percent of the top line
    assert abs(sum(r[1] for r in rows) - 5_168_436) / 5_168_436 < 0.005


# ------------------------------------------------------------ file names
def test_a_duplicate_download_suffix_is_not_part_of_the_client_name():
    """"... 52753 (1).pdf" made "Service One Credit Union (1)" a different
    client from "Service One Credit Union" - it matched no order and filed
    itself as a new report instead of replacing the one it corrects."""
    from app.checks.parser import meta_from_filename as m
    plain = m("July 2026_Service One Credit Union 52750 52753.pdf")
    for name in ("July 2026_Service One Credit Union 52750 52753 (1).pdf",
                 "July 2026_Service One Credit Union 52750 52753 (12).pdf",
                 "July 2026_Service One Credit Union 52750 52753 copy.pdf",
                 "July 2026_Service One Credit Union 52750 52753 copy 2.pdf",
                 "July 2026_Service One Credit Union 52750 52753 (1) copy.pdf"):
        assert m(name) == plain, name


def test_a_bracketed_number_inside_a_real_name_is_left_alone():
    """Only a trailing one is a duplicate marker."""
    from app.checks.parser import meta_from_filename as m
    assert m("July 2026_Store (1) Ltd 52746.pdf")["client"] == "Store (1) Ltd"


def test_pdf_pages_reads_the_whole_document_in_one_call():
    """The blank-page check ran one pdftotext PER PAGE - forty-one subprocesses
    on a forty-one page report, and most of the wait after an upload."""
    from app.checks.parser import pdf_pages, page_count
    f = Path(__file__).parent / "fixtures" / "watsontown.pdf"
    if not f.exists():
        pytest.skip("fixture missing")
    pages = pdf_pages(f)
    assert len(pages) == page_count(f)
    assert "Watsontown" in "".join(pages)


# --------------------------------------------------- replacing a report's file
def test_a_replacement_is_filed_under_the_reports_own_name():
    """Whatever Acrobat or the browser called it. "(1)" and " copy" are the
    machine's business, not a client name."""
    from app.main import canonical_filename

    class R:
        id = 1
        account_ids = "52750, 52753"
        client = "Service One Credit Union"
        filename = "July 2026_Service One Credit Union 52750 52753 (1).pdf"

    r = R()
    assert canonical_filename(r) == "July 2026_Service One Credit Union 52750 52753.pdf"
    r.filename = "July 2026_Awaken Bakery 52746 copy 2.pdf"
    assert canonical_filename(r) == "July 2026_Awaken Bakery 52746.pdf"
    r.filename = None
    assert canonical_filename(r) == "report-1.pdf"


def test_any_upload_name_is_accepted():
    """The point of the field: bring back whatever came out of Acrobat."""
    from app.main import _names_another_report

    class R:
        account_ids = "52750, 52753"
        client = "Service One Credit Union"

    for name in ("download.pdf", "Corrected.pdf", "",
                 "July 2026_Service One Credit Union 52750 52753 (1).pdf",
                 "July 2026_Service One 52753.pdf"):
        assert _names_another_report(R(), name) == "", name


def test_a_file_named_for_a_different_order_is_refused():
    """Replacing the wrong report silently is the expensive mistake here."""
    from app.main import _names_another_report

    class R:
        account_ids = "52750, 52753"
        client = "Service One Credit Union"

    msg = _names_another_report(R(), "July 2026_Awaken Bakery 52746.pdf")
    assert "52746" in msg and "Service One Credit Union" in msg


def test_the_viewer_url_changes_when_the_file_does():
    """The URL is identical before and after a replacement, so the browser kept
    showing the file that had just been fixed - findings updated, page did not.
    """
    import time
    from pathlib import Path as _P
    from app.main import file_token

    class R:
        stored_path = ""

    r = R()
    assert file_token(r) == "0"                     # nothing stored yet

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = _P(d) / "a.pdf"
        f.write_bytes(b"%PDF-1.4 one")
        r.stored_path = str(f)
        first = file_token(r)
        time.sleep(1.05)                            # mtime has one-second grain
        f.write_bytes(b"%PDF-1.4 a different length of file")
        assert file_token(r) != first


def test_the_pdf_is_served_uncacheable():
    import inspect
    from app import main
    src = inspect.getsource(main.report_file)
    assert "no-store" in src


# --------------------------------------------- Window World, order 51329
#
# Three findings on one report, all from one parsing fault. TapClicks centers a
# row vertically, so a name on three lines prints its numbers on the MIDDLE
# one. Reading every text line as the tail of the row above threw away the
# first line of each name and glued the next row's opening onto the previous
# row's - which put "Amazon CTV" into both line items.
WINDOW_WORLD = """ Line Item Performance
 Line Item Name                                       Impressions      Clicks      CTR    X the National Avg (.07%)
 Window World - Bowling Green - Home
 Improvement and Reno/DIY Home Improvement                 26,480           7    0.03%                       0.38
 Amazon CTV
 Window World - Bowling Green -
 Siding/Gutters/Windows/Doors Products Video               18,834          84    0.45%                       6.37
 Amazon

 Amazon Premium Site and App Performance
 Name                                                 Impressions      Clicks      CTR
 Samsung TV Plus- STV                                      10,424           1    0.01%
"""


def test_a_name_that_wraps_above_its_numbers_keeps_its_first_line():
    rows = q.line_item_totals(WINDOW_WORLD)
    names = [r[0] for r in rows]
    assert names[0].startswith("Window World - Bowling Green - Home")
    assert names[1].startswith("Window World - Bowling Green - Siding")


def test_the_next_rows_opening_does_not_land_on_this_rows_name():
    """This is the bug itself: 'Amazon CTV' in the Video line's name made both
    line items read as CTV, so both were left out of the clicks total."""
    rows = q.line_item_totals(WINDOW_WORLD)
    assert rows[0][0].endswith("Amazon CTV")
    assert "CTV" not in rows[1][0]
    assert rows[1][0].endswith("Video Amazon")


def test_the_numbers_stay_with_the_right_rows():
    rows = q.line_item_totals(WINDOW_WORLD)
    assert [(r[1], r[2]) for r in rows] == [(26480.0, 7.0), (18834.0, 84.0)]


def test_only_the_ctv_line_is_left_out_of_the_clicks_total():
    """84 stated, 91 across the line items, and the 7 are the Amazon CTV line.
    Reported as unaccounted-for, it was a failure on a correct report."""
    from app.checks.rules import CLICKS_EXCLUDED, check_line_items
    rows = q.line_item_totals(WINDOW_WORLD)
    excluded = [r for r in rows if CLICKS_EXCLUDED.search(r[0])]
    assert [r[2] for r in excluded] == [7.0]

    out = check_line_items({"text": WINDOW_WORLD, "imps": 45314, "clicks": 84})
    assert not [f for f in out if f["severity"] == "fail"]


def test_the_ctr_check_abstains_when_every_line_is_excluded():
    """First it crashed - "could not run: division by zero". Then it failed the
    report on 0 over 0.

    Neither is a verdict. A tile that filtered out every line item would print
    nothing, and it printed a rate - so the names have been read wrong, and the
    only honest answer is that the check could not run. It says which names it
    read, because that is the part that is wrong.
    """
    from app.checks.rules import check_headline_ctr
    text = """ Line Item Performance
 Line Item Name              Impressions   Clicks    CTR
 Acme - Behavioral CTV            10,000       50   0.50%
 Acme - Retargeting OTT           10,000       50   0.50%
"""
    out = check_headline_ctr({"text": text, "imps": 20000, "clicks": 100,
                              "ctr": 0.90})
    assert len(out) == 1
    assert out[0]["severity"] == "info"
    assert out[0]["code"] == "ctr_unverifiable"
    names = {r["label"]: r["value"] for r in out[0]["trace"]}["Names as read"]
    assert "Behavioral CTV" in names and "Retargeting OTT" in names


def test_the_clicks_check_abstains_when_every_line_is_excluded():
    from app.checks.rules import check_line_items
    text = """ Line Item Performance
 Line Item Name              Impressions   Clicks    CTR
 Acme - Behavioral CTV            10,000       50   0.50%
 Acme - Retargeting OTT           10,000       41   0.41%
"""
    out = check_line_items({"text": text, "imps": 20000, "clicks": 84})
    assert [f["severity"] for f in out] == ["info"]
    assert out[0]["code"] == "clicks_unverifiable"


def test_an_icon_glyph_is_not_part_of_a_name():
    """TapClicks prints a small icon before the first row of a grid, and it
    comes out of the PDF as a private-use character."""
    text = (" Line Item Performance\n"
            " Line Item Name        Impressions   Clicks   CTR\n"
            "  Acme - Behavioral Display     1,000        5   0.50%\n")
    rows = q.line_item_totals(text)
    assert rows and rows[0][0].startswith("Acme")


def test_amazon_only_ctv_does_not_owe_a_top_ctv_publishers_widget():
    """Amazon Premium is bought as CTV but prints its publishers as "Amazon
    Premium Site and App Performance". Window World ran nothing but Amazon and
    was failed for a widget that does not exist for it."""
    from app.checks.rules import check_required_widgets
    text = ("AMAZON ADS - PAGE 1\n"
            "Amazon Inventory Source Performance\n"
            "Amazon Premium Site and App Performance\n")
    out = check_required_widgets({"text": text, "products": {"CTV"}})
    assert [f["title"] for f in out] == []


def test_a_report_with_real_ctv_as_well_still_owes_the_widget():
    """Amazon covers Amazon. It does not cover the other half of a mixed buy."""
    from app.checks.rules import check_required_widgets
    text = ("CTV ADS - PAGE 1\n"
            "AMAZON ADS - PAGE 1\n"
            "Amazon Inventory Source Performance\n"
            "Amazon Premium Site and App Performance\n")
    out = check_required_widgets({"text": text, "products": {"CTV"}})
    assert [f["title"] for f in out] == ["No Top CTV Publishers widget"]


# ------------------------------------------- 5% needs volume behind it
def test_a_small_placement_just_over_5_percent_is_not_a_finding():
    """Field Of Dreams: "Slicing Hero: Sword Master: 10 clicks on 183
    impressions is 5.46%". One click either way moves that half a point, and
    183 impressions of a 62,679-impression campaign is not actionable."""
    text = ("Site and App Performance\n"
            " Name    Impressions   Clicks   CTR\n"
            "Slicing Hero: Sword Master     183    10    5.46%\n")
    assert q.check_site_ctr({"text": text}) == []


def test_volume_over_5_percent_is_still_a_finding():
    text = ("Site and App Performance\n"
            " Name    Impressions   Clicks   CTR\n"
            "Some Game App              12,400   800    6.45%\n")
    out = q.check_site_ctr({"text": text})
    assert len(out) == 1 and "Some Game App" in out[0]["detail"]


def test_a_small_placement_at_46_percent_is_still_a_finding():
    """The case the check was written for. No volume makes 46% a coincidence,
    and a flat impressions floor would have thrown it away."""
    text = ("Site and App Performance\n"
            " Name    Impressions   Clicks   CTR\n"
            "Slicing Hero: Sword Master     783   365   46.62%\n")
    out = q.check_site_ctr({"text": text})
    assert len(out) == 1 and "Slicing Hero" in out[0]["detail"]


# ------------------------------------------- build 73: false positives, fixed
def test_a_creative_named_with_an_ellipsis_is_not_a_cut_off_label():
    """Shy Beaver's creative is called "The lake is calling... are you ready to
    answer". Two of those on one report, two fails, nothing wrong."""
    text = ("Social Mirror Creative Performance\n"
            " Preview Image   Creative Name   Impressions   Clicks\n"
            "   Shy Beaver Boat Center_SM_7.31.26_The lake is calling..."
            " are you ready to answer   3,174   33\n")
    assert q.check_truncated_text({"text": text}) == []


def test_a_donut_label_cut_off_before_its_value_is_still_found():
    """The figure after the ellipsis is not another word - the label really did
    run out of room."""
    text = ("Line Item Performance\nName   Impressions\n"
            "Category Tar...: 77.78%\n")
    out = q.check_truncated_text({"text": text})
    assert any("Category Tar..." in f["detail"] for f in out)


def test_one_line_item_listed_by_two_widgets_is_counted_once():
    """Reliance Bank's single PPC line appears in Line Item Performance and
    again in PPC Cost per Line Item. Added twice it read as 17,380 impressions
    and 3,748 clicks against 8,690 and 1,874 on the report."""
    text = ("  RELIANCE BANK - PAGE 3\n"
            "  Line Item Performance\n"
            "     Line Item Name              Impressions   Clicks     CTR\n"
            "     Reliance Bank - Keyword PPC       8,690    1,874  21.57%\n"
            "\n"
            "  RELIANCE BANK - PAGE 4\n"
            "  PPC Cost per Line Item\n"
            "     Ad Group                    Impressions   Clicks     CTR"
            "        Cost   Avg. CPC\n"
            "     Reliance Bank - Keyword PPC       8,690    1,874  21.57%"
            "    1,824.25       0.97\n")
    assert q.line_item_totals(text) == [("Reliance Bank - Keyword PPC", 8690.0, 1874.0)]


def test_a_page_banner_left_switched_on_is_flagged():
    """"| OVERVIEW - PAGE 1 |" across the top of page one, above the client's
    name. The template's own section marker, meaningless to whoever the report
    is sent to."""
    text = ("        | OVERVIEW - PAGE 1 |            Digital Marketing Report\n"
            "                     Digital Marketing Report\n"
            "        | SOCIAL MIRROR - PAGE 2 |\n")
    out = q.check_page_banners({"text": text})
    assert len(out) == 1 and out[0]["severity"] == "fail"
    assert "OVERVIEW - PAGE 1" in out[0]["detail"]


def test_a_report_with_no_banners_says_nothing():
    assert q.check_page_banners({"text": "Digital Marketing Report\nImpressions\n"}) == []


def test_the_section_boundary_reads_a_banner_written_either_way():
    """Some templates print it bare, others wrap it in pipes. Without the pipes
    the whole section-boundary mechanism was blind on the second style."""
    assert q.PAGE_HEADER.match("TIKTOK CONVERSIONS - PAGE 1")
    assert q.PAGE_HEADER.match("   | OVERVIEW - PAGE 1 |")


def test_two_line_items_with_the_same_name_are_both_counted():
    """WVU Parkersburg runs two line items both displayed as "WVU Parkersburg -
    AI Online Audio" - 119,133 and 105,020. Deduping on the name alone threw
    the second away, and the report was then failed for being 105,020
    impressions short of its own top line, which is exactly what had been
    dropped."""
    text = ("  WVU - PAGE 2\n"
            "  Line Item Performance\n"
            "   Line Item Name                        Impressions  Clicks    CTR\n"
            "   WVU Parkersburg - AI Online Audio         119,133     264  0.22%\n"
            "   WVU Parkersburg - AI Online Audio         105,020      52  0.05%\n")
    rows = q.line_item_totals(text)
    assert len(rows) == 2
    assert sum(r[1] for r in rows) == 224153.0


def test_the_same_row_listed_by_two_widgets_is_still_counted_once():
    """Name AND figures. Reliance Bank's single PPC line appears in Line Item
    Performance and again in PPC Cost per Line Item, identical both times."""
    text = ("  RELIANCE BANK - PAGE 3\n"
            "  Line Item Performance\n"
            "     Line Item Name              Impressions   Clicks     CTR\n"
            "     Reliance Bank - Keyword PPC       8,690    1,874  21.57%\n"
            "\n"
            "  RELIANCE BANK - PAGE 4\n"
            "  PPC Cost per Line Item\n"
            "     Ad Group                    Impressions   Clicks     CTR"
            "        Cost   Avg. CPC\n"
            "     Reliance Bank - Keyword PPC       8,690    1,874  21.57%"
            "    1,824.25       0.97\n")
    assert q.line_item_totals(text) == [("Reliance Bank - Keyword PPC", 8690.0, 1874.0)]


# ------------------------------------------- a grid ends where its page does
_SITES_THEN_GA = """\
Site and App Performance

 Name                            Impressions       Clicks          CTR

nypost.com                             3,503            5         0.14%

msn.com                                3,229           32         0.99%

                            Digital Marketing Report for Dominion Floor Covering
                            Date range Jul 01, 2026 to Jul 31, 2026
                            Created On Aug 25, 2026

                          Google Analytics 4 Performance

      2,313 845            391          46.27%        733       672       766
      VIEWS SESSIONS   ENGAGED SESSIONS  ENGAGEMENT RATE  ACTIVE USERS
"""


# The GA4 title is CENTERED, which is why the next-widget guard did not stop
# the grid: an indented line is taken for the tail of a wrapped row name, not
# for a title. The page header block above it is the only reliable boundary.
def test_a_grid_ends_where_its_page_does():
    """The section banner was the only page boundary this knew about, and most
    templates print none - so the grid ran on and read a Google Analytics page
    as more of its own rows."""
    from app.checks.quality import site_rows
    got = [r[1] for r in site_rows(_SITES_THEN_GA)]
    assert got == ["nypost.com", "msn.com"]


def test_a_ga_summary_strip_is_not_a_site_clicking_too_much():
    """Dominion Floor Covering was FAILED for "2,313 845: 733 clicks on 391
    impressions is 187.47%" - three numbers off a GA4 summary strip, on a page
    with no CTR column anywhere on it."""
    from app.checks.quality import check_site_ctr
    assert check_site_ctr({"text": _SITES_THEN_GA, "page_of": lambda _o: 1}) == []


def test_a_wrapped_name_line_can_split_into_cells():
    """Only single-cell lines counted as the tail of a wrapped name, so
    "... Behavioral Social Mirror    reachv2" was thrown away and the name came
    out as "Lemmata Chiropractic - Chiropractic - 35-64/Back". No product word
    in it, and the report was FAILED for a line that names its product fine."""
    from app.checks.quality import check_strategy_categorized, line_item_names
    text = ("Line Item Performance\n\n"
            " Line Item Name                                    Impressions"
            "      Clicks       CTR    X the National Avg (.07%)\n\n"
            " Lemmata Chiropractic - Chiropractic - 35-64/Back        15,058"
            "          14     0.09%                       1.33\n"
            " Pain/Neck Pain Behavioral Social Mirror     reachv2\n\n"
            " Lemmata Chiropractic - AI CTV REACH                     30,472"
            "           2     0.01%                       0.09\n")
    names = [n for n, _at in line_item_names(text)]
    assert names[0].endswith("Behavioral Social Mirror reachv2")
    assert check_strategy_categorized({"text": text, "page_of": lambda _o: 2}) == []


def test_a_two_column_total_line_is_still_not_a_name():
    """A NUMBER in the extra cells means a data row, not a wrapped name."""
    from app.checks.quality import line_item_names
    text = ("Line Item Performance\n\n"
            " Line Item Name             Impressions      Clicks       CTR\n\n"
            " Acme - Keyword PPC              15,058          14     0.09%\n"
            " Total                           15,058\n")
    assert [n for n, _at in line_item_names(text)] == ["Acme - Keyword PPC"]


def test_a_preview_that_printed_nothing_counts_too(tmp_path):
    """There are two ways for a preview to be missing and the report only says
    one of them out loud. Wine and Design Newport News' CTV grid has five
    creatives: four print "Thumbnail not available" and the fifth prints
    nothing at all. Counting the words found four, and four is the number that
    gets checked against the page and disbelieved.

    The text cannot tell that cell from one holding a WORKING thumbnail - an
    image is empty in pdftotext exactly like an empty cell is - so this one is
    decided on the rendered pixels.
    """
    import io
    import random
    pytest.importorskip("reportlab")
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from PIL import Image
    from app.checks.quality import blank_previews, page_words

    random.seed(3)
    thumb = Image.new("RGB", (120, 90))
    px = thumb.load()
    for y in range(90):
        for x in range(120):
            px[x, y] = (random.randrange(256), random.randrange(256),
                        random.randrange(256))
    buf = io.BytesIO()
    thumb.save(buf, "PNG")

    path = tmp_path / "previews.pdf"
    c = canvas.Canvas(str(path), pagesize=(792, 612))
    c.setFont("Helvetica", 11)
    c.drawString(40, 560, "Connected TV (CTV) Creative Performance")
    c.setFont("Helvetica", 9)
    for x, t in ((40, "Preview Image"), (200, "Creative Name"),
                 (430, "Impressions"), (540, "Video Completion Rate")):
        c.drawString(x, 535, t)
    y = 495
    for name, imps, kind in (("Acme_3.30_Spring.mp4", "10,161", "image"),
                             ("Acme_1.12_Summer.mp4", "35,030", "none"),
                             ("Acme_12.12_Gift.mp4", "80", "text")):
        if kind == "image":
            buf.seek(0)
            c.drawImage(ImageReader(buf), 42, y - 22, width=110, height=40)
        elif kind == "text":
            c.drawString(42, y, "Thumbnail not available")
        c.drawString(200, y, name)
        c.drawString(430, y, imps)
        y -= 70
    c.save()

    got = blank_previews(path, page_words(path))
    assert len(got) == 1, "the working thumbnail and the worded one are not blank"
    assert got[0][1] == "Connected TV (CTV) Creative Performance"


def test_a_broken_publisher_image_counts_too(tmp_path):
    """It is not only the creative grids. Top CTV Publishers prints a
    Publisher Image per row, and one coming through as the browser's
    broken-image glyph is the same failure with a different word on the
    header."""
    import io
    import random
    pytest.importorskip("reportlab")
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from PIL import Image
    from app.checks.quality import blank_previews, page_words

    random.seed(11)
    logo = Image.new("RGB", (120, 90))
    px = logo.load()
    for y in range(90):
        for x in range(120):
            px[x, y] = (random.randrange(256), random.randrange(256),
                        random.randrange(256))
    buf = io.BytesIO()
    logo.save(buf, "PNG")

    path = tmp_path / "publishers.pdf"
    c = canvas.Canvas(str(path), pagesize=(792, 612))
    c.setFont("Helvetica", 11)
    c.drawString(40, 560, "Top CTV Publishers")
    c.setFont("Helvetica", 9)
    for x, t in ((40, "Publisher Image"), (200, "Publisher Name"),
                 (430, "Impressions"), (540, "Completion Rate")):
        c.drawString(x, 535, t)
    y = 495
    for name, imps, kind in (("FOX 8", "2,264", "image"),
                             ("Fox News", "1,875", "broken")):
        if kind == "image":
            buf.seek(0)
            c.drawImage(ImageReader(buf), 42, y - 22, width=110, height=40)
        else:
            # What a broken image looks like in the PDF: a tiny placeholder
            # glyph and nothing else.
            c.rect(70, y - 4, 7, 7)
        c.drawString(200, y, name)
        c.drawString(430, y, imps)
        y -= 70
    c.save()

    got = blank_previews(path, page_words(path))
    assert len(got) == 1, "the real logo is not blank and the broken one is"
    assert got[0][1] == "Top CTV Publishers"
    assert got[0][2] == "publisher image"


# ------------------ the product names the widget, the column names the metric
_TVCC = """\
Line Item Performance
 Line Item Name                                          Impressions   Clicks    CTR

 Trinity Valley Community College - Retargeting Social         330        0    0.00%
 Mirror CTV

                                   Digital Marketing Report for Trinity Valley
                                   Date range Jul 01, 2026 to Jul 31, 2026
                                   Created On Aug 25, 2026

Social Mirror CTV Creative Performance
 Preview Image     Creative Name                     Impressions   Video Completion Rate

 Thumbnail not available   TVCC_Social Mirror CTV_Home     5,614                  98.69%
"""


def test_a_completion_rate_two_lines_under_its_own_title_counts():
    """This asked for the product and the word "Completion" on ONE LINE, and
    they are never on one line here. Trinity Valley prints "Social Mirror CTV
    Creative Performance" as the title and "Video Completion Rate" as a column
    header underneath it, so the report was FAILED for a rate printed two
    lines below the name it was being looked for beside."""
    from app.checks.quality import check_completion_present
    assert check_completion_present(
        {"text": _TVCC, "products": {"Social Mirror CTV"},
         "page_of": lambda o: 2 if o < 200 else 8}) == []


def test_a_product_widget_with_no_completion_column_still_fails():
    """The rule is not switched off, only pointed at the right place."""
    from app.checks.quality import check_completion_present
    text = _TVCC.replace("Video Completion Rate", "                CTR")
    out = check_completion_present(
        {"text": text, "products": {"Social Mirror CTV"},
         "page_of": lambda o: 2 if o < 200 else 8})
    assert len(out) == 1
    # AND IT SAYS WHERE IT SHOULD HAVE BEEN. It used to point at the first line
    # mentioning the product at all - the Line Item Performance row on page
    # two, where a completion rate is never printed and nobody would look.
    assert out[0]["where"] == "p8 · Social Mirror CTV Creative Performance"


def test_a_flat_clipped_logo_is_not_an_empty_cell(tmp_path):
    """Northeast Texas Community College came back "2 creative previews did
    not render" when one had. Its creatives come through as a solid navy band
    clipped to a few points tall - two or three colours in the whole cell - and
    the colour count alone called them empty."""
    pytest.importorskip("reportlab")
    from reportlab.lib.colors import Color
    from reportlab.pdfgen import canvas
    from app.checks.quality import blank_previews, page_words

    path = tmp_path / "flat.pdf"
    c = canvas.Canvas(str(path), pagesize=(792, 612))
    c.setFont("Helvetica", 11)
    c.drawString(40, 560, "Mobile Conquesting Creative Performance")
    c.setFont("Helvetica", 9)
    for x, t in ((40, "Preview"), (200, "Creative Name"),
                 (430, "Impressions"), (520, "Clicks")):
        c.drawString(x, 535, t)
    c.setFillColor(Color(0.09, 0.13, 0.36))
    c.rect(42, 500, 110, 11, fill=1, stroke=0)      # the clipped navy band
    c.setFillColorRGB(0, 0, 0)
    for y, name, imps in ((482, "NTCCCA_1.gif", "42,018"),
                          (432, "Scroller Ad", "38,809")):
        c.drawString(200, y, name)
        c.drawString(430, y, imps)
        c.drawString(520, y, "112")
    c.save()

    got = blank_previews(path, page_words(path))
    assert len(got) == 1, "only the row with nothing in it at all"


def test_a_wrapped_name_ending_in_a_widget_word_is_still_the_name():
    """Peters - Troy's Performance Max line item wraps as

        Peters - Troy - HVAC                    218,084  6,004 ...
        Services/Homeowners/Retargeting Performance
        Max

    and the middle line ends in "Performance", so it was read as the next
    widget's title and thrown away. The row came out as "Peters - Troy - HVAC
    Max", the product was gone from the name, and 218,084 Performance Max
    impressions stayed in the device-eligible total - a breakout of 41,737
    judged against a figure it was never part of, reported as 84% short.

    A heading has a blank line above it. A wrapped name does not."""
    from app.checks.parser import extract_tables

    text = "\n".join([
        "Line Item Performance",
        "Line Item Name                     Impressions   Clicks    CTR",
        "",
        "Peters - Troy - HVAC                    218,084    6,004  2.75%",
        "Services/Homeowners/Retargeting Performance",
        "Max",
        "",
        "Peters - Troy - Homeowners/HVAC/Air      24,115        0  0.00%",
        "Conditioning Audio",
        "",
        "Online Audio Creative Performance",
    ])
    t = [x for x in extract_tables(text) if x.title == "Line Item Performance"][0]
    names = [n for n, _v in t.body]
    assert names[0] == ("Peters - Troy - HVAC Services/Homeowners/"
                        "Retargeting Performance Max")
    assert names[1] == "Peters - Troy - Homeowners/HVAC/Air Conditioning Audio"
    # And the widget title after the blank line is not swallowed into the name.
    assert len(names) == 2


def test_performance_max_is_not_device_eligible():
    from app.checks.rules import is_device_excluded
    from app.config import settings
    ex = settings.excluded_products
    assert is_device_excluded("Peters - Troy - HVAC Services/Homeowners/"
                              "Retargeting Performance Max", ex)
    assert not is_device_excluded("Peters - Troy - AI Audio", ex)


def test_an_impressions_figure_stuck_to_the_name_is_still_a_column():
    """Columns are found by the gap between them, and the gap is two spaces. A
    long line item name reaches far enough right to leave only one space before
    its own impressions figure, and the two are then read as a single cell - so
    the row comes out a column short and every value shifts left.

    St Louis Muny Theater's "Ain't Too Proud" line is 85,835 impressions, 4,770
    clicks, 5.56% CTR and 79.39 times the national average. Swallowed, it read
    as 4,770 impressions, 5.56 clicks and a CTR of 79.39% - and the row was
    flagged for a CTR that does not match its own numbers, five times over on
    one report, every one of them arithmetic this tool had done to itself."""
    from app.checks.parser import extract_tables

    hdr = ("Line Item Name                              Impressions"
           "       Clicks    CTR    X the National Avg (.07%)")
    imp_end = hdr.index("Impressions") + len("Impressions")
    name = "St. Louis Muny Theater in Forest Park - Ain't Too Proud Con"
    line = name[:imp_end - len(" 85,835")] + " 85,835"
    for val, col, width in (("4,770", "Clicks", len("Clicks")),
                            ("5.56%", "CTR", len("CTR")),
                            ("79.39", "X the National Avg", 5)):
        line += " " * (hdr.index(col) + width - len(line) - len(val)) + val
    assert "  85,835" not in line, "the point of the fixture is the single space"

    text = "\n".join(["Line Item Performance", hdr, "", line,
                      "Proud Concerts/Live Theater/Age 25-54", ""])
    (row,) = extract_tables(text)[0].body
    assert row[1]["Impressions"] == 85835.0
    assert row[1]["Clicks"] == 4770.0
    assert row[1]["CTR"] == 5.56


def test_a_number_in_a_name_is_not_pulled_out_of_it():
    """Line item names carry figures of their own - "Age 25-54", "6.15
    Concerts". Only a thousands separator, a percentage or a dollar sign says
    the thing on the end of the name is a column that has drifted into it."""
    from app.checks.parser import _split_glued, tokens

    for line in ("Acme - Concerts/Live Theater/Age 25-54    12,000   3   0.03%",
                 "Acme - 6.15 Concerts Behavioral    12,000   3   0.03%"):
        assert [c[0] for c in _split_glued(tokens(line))] == \
            [line.split("   ")[0].strip(), "12,000", "3", "0.03%"]


def test_a_tile_reads_its_own_column_not_the_one_beside_it():
    """Two tiles sit side by side under one line of headings and their figures
    share the line under that. Read in document order, the right-hand tile came
    back with the left-hand tile's numbers: LMSD's Audience Network read 7,550
    / 214 / 2.83%, which is the Facebook News Feed, and the placement grid's
    25,873 Audience Network impressions were failed for exceeding a total that
    was not theirs.

    And the left-hand tile of every pair was never read at all - the tile
    beside it sat at the front of the block and looked like the next widget."""
    from app.checks.quality import _tile, check_social_placement_totals

    text = (
        "Social Placement Performance\n"
        " Placement                   Where your ads appear      Impressions   Clicks   CTR\n\n"
        " Audience Network (Native, Banner, and Interstitial)   Apps.   25,873   128   0.49%\n"
        " Facebook Feed    The desktop Feed.                     4,361   150   3.44%\n\n"
        "Facebook News Feed Performance                    Audience Network Performance\n"
        "\n\n"
        "                        7,550    214      2.83%                       25,873      128                     0.49%\n"
        "\n\n"
        "                   Impressions   Clicks    CTR                      Impressions   Clicks                    CTR\n"
        "\n\n"
        "Instagram Performance\n\n\n"
        "                        4,622     90      1.95%\n\n"
        "                   Impressions   Clicks    CTR\n")

    assert _tile(text, "Audience Network Performance") == (25873.0, 128.0, 0.49)
    assert _tile(text, "Facebook News Feed Performance") == (7550.0, 214.0, 2.83)
    assert _tile(text, "Instagram Performance") == (4622.0, 90.0, 1.95)
    # The grid and the tiles agree, so there is nothing to say.
    assert check_social_placement_totals(
        {"text": text, "page_of": lambda _o: 15}) == []


def test_a_narrower_row_further_down_the_table_still_lines_up():
    """A table does not always keep the same column widths all the way down.
    St Louis Muny Theater's line item grid narrows partway through - the last
    rows print a dozen characters left of the ones above them - so the
    impressions figure landed near no heading and was dropped, and the other
    three each slid one column left: 4,770 impressions, 5.56 clicks, a CTR of
    79.39%. Five rows on one report flagged for a CTR that does not match its
    own numbers, all of it arithmetic this tool had done to itself."""
    from app.checks.parser import extract_tables

    text = "\n".join([
        "Line Item Performance",
        "Line Item Name                                    Impressions       Clicks     CTR                       X the National Avg (.07%)",
        "",
        "St. Louis Muny Theater in Forest Park - Weather          137,278         656     0.48%                         6.83",
        "Trigger Mobile",
        "",
        "St. Louis Muny Theater in Forest Park - Ain't Too     85,835   4,770    5.56%    79.39",
        "Proud Concerts/Live Theater/Age 25-54",
        "Behavioral Social Mirror",
        "",
        "St. Louis Muny Theater in Forest Park - South         84,511    243     0.29%     4.11",
        "Pacific Live Event Attendees/Live",
        "Theater/Concerts Behavioral",
        "",
    ])
    got = {n.split(" - ")[1][:12]: v for n, v in extract_tables(text)[0].body}
    assert got["Weather Trig"]["Impressions"] == 137278.0
    assert got["Ain't Too Pr"]["Impressions"] == 85835.0
    assert got["Ain't Too Pr"]["Clicks"] == 4770.0
    assert got["Ain't Too Pr"]["CTR"] == 5.56
    assert got["South Pacifi"]["Impressions"] == 84511.0
    assert got["South Pacifi"]["CTR"] == 0.29
    # Every row's printed CTR now agrees with its own two columns.
    for v in got.values():
        assert abs(v["Clicks"] / v["Impressions"] * 100 - v["CTR"]) < 0.05


def test_linkedin_is_read_off_the_report():
    """Its widgets are titled "LinkedIn Spend Performance", "LinkedIn Ad Cost"
    and "LinkedIn Cost-Per-Click", and none of them was read as anything - so
    Society of Women Engineers, which runs LinkedIn and prints a full page of
    it, was failed for a product ordered but not on the report while the page
    was open beside the finding."""
    from app.checks.products import detect

    text = ("LinkedIn Spend Performance\nDoes not include management fee\n"
            "LinkedIn Ad Cost                    LinkedIn Cost-Per-Click\n")
    assert detect(text, []) == {"LinkedIn"}


def test_a_completion_grid_is_not_more_rows_of_the_grid_above_it():
    """The next widget only ended a table when its header carried three known
    metric labels, and "Line Item Name | 25% Completed | 50% | 75% | 100%"
    carries none - so Video Completion Performance was read as more rows of the
    Video Creative grid above it, and 96.68% / 95.04% / 93.24% were judged as
    impressions, clicks and a CTR that does not match them."""
    from app.checks.parser import extract_tables

    text = "\n".join([
        "Video Creative Performance",
        "Preview Image        Creative Name          Impressions      Clicks     CTR      X the National Avg (.07%)",
        "",
        "                     Muny_Newsies 5 sec - HD    52,005          159    0.31%                       4.37",
        "                     1080p.mov",
        "",
        "",
        "Video Completion Performance by Line Item",
        "Line Item Name                      25% Completed     50% Completed    75% Completed    100% Completed",
        "",
        "Muny - Valentines Day/Live Theater      96.68%           95.04%           93.24%            89.34%",
        "Age 25-54 Behavioral Video",
        "",
    ])
    (row,) = extract_tables(text)[0].body
    assert row[0].startswith("Muny_Newsies")
    assert row[1]["Impressions"] == 52005.0
    assert row[1]["CTR"] == 0.31


def test_a_spend_product_is_read_off_its_own_tiles():
    """A spend product's page is titled "Spend Performance", which names no
    product. The only place PPC appears in words on Mad Hatter Chimney Cleaning
    is the pair of tiles under it - "PPC Ad Cost" and "PPC Cost-Per-Click" -
    and neither was read, so a report with a full page of PPC on it was failed
    for a product ordered but not on the report. Its line items are no help:
    they are named "... - Keywords", which is the strategy, not the product."""
    from app.checks.products import detect

    # THE REAL SPACING. Two tiles side by side are one line with the width of
    # the page between them - Peters - Troy's is 107 characters - and the
    # eighty-character cap on widget titles threw it away. A fixture padded to
    # fit under the cap passes while the report it is modelled on fails.
    gap = " " * 60
    mad = ("Spend Performance\nDoes not include management fee\n"
           f"PPC Ad Cost{gap}PPC Cost-Per-Click\n"
           f"Amount spent on the campaign{gap}Cost/Clicks\n"
           f"1,762.52{gap}3.94\n")
    assert max(len(x) for x in mad.split("\n")) > 80, "the fixture is the point"
    assert detect(mad, []) == {"PPC"}
    swe = f"LinkedIn Spend Performance\nLinkedIn Ad Cost{gap}LinkedIn Cost-Per-Click\n"
    assert detect(swe, []) == {"LinkedIn"}
    # The "Client Ad Cost" column inside a creative table is not a widget title.
    assert detect("Creative Group Name   Search Themes   Client Ad Cost   "
                  "Client CPE   Impressions   Events   Event Rate\n", []) == set()


def _grid_pdf(dirpath, shots, rows=None):
    """A two-page report whose second page is a Social Mirror grid.

    `shots` is [(width, height)] for the previews drawn on it. The station logo
    is drawn on both pages, which is what makes it furniture.
    """
    from PIL import Image
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    logo = dirpath / "logo.png"
    Image.new("RGB", (200, 60), (0, 0, 0)).save(logo)
    files = []
    for i, (w, h) in enumerate(shots):
        f = dirpath / f"shot{i}.png"
        Image.new("RGB", (w, h), (30 + i * 40, 90, 200)).save(f)
        files.append(f)
    out = dirpath / "grid.pdf"
    c = canvas.Canvas(str(out), pagesize=letter)
    for page in (1, 2):
        c.drawImage(str(logo), 30, 730, width=100, height=30)
        if page == 2:
            c.drawString(40, 700, "Social Mirror Creative Performance")
            c.drawString(40, 685, "Preview Image  Creative Name  Impressions"
                                  "  Clicks  CTR")
            y = 640
            for i, f in enumerate(files):
                # `rows` short of the pictures: the extra ones are the
                # screenshot widget under the grid, not previews.
                if rows is None or i < rows:
                    c.drawString(40, y, f"Acme_Social Mirror_{i}.gif   1,000"
                                        f"   5   0.50%")
                c.drawImage(str(f), 300, y - 10, width=90, height=20)
                y -= 100
        else:
            c.drawString(40, 700, "Digital Marketing Report")
        c.showPage()
    c.save()
    return out


def _shape_ctx(path):
    import subprocess
    txt = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                         capture_output=True, text=True).stdout
    return {"text": txt, "page_text": txt.split("\f"), "path": path}


def test_a_picture_that_is_not_a_preview_is_not_called(tmp_path):
    """Social Mirror Ad Screenshots sits under the grid on the same page, and
    its screenshot strip is 2205x464 - a banner shape by any measure. Midwest
    Technical Institute was failed for it with three perfectly good square
    previews above it.

    One picture per row or nothing is said: where the count does not line up,
    this page has pictures on it that are not previews and there is no telling
    which is which.
    """
    pytest.importorskip("reportlab")
    from app.checks.quality import check_creative_shape

    # Three rows, four pictures - the fourth is the screenshot strip.
    pdf = _grid_pdf(tmp_path, [(1080, 1080), (1080, 1080), (1080, 1080),
                               (2205, 464)], rows=3)
    assert check_creative_shape(_shape_ctx(pdf)) == []


def test_a_display_banner_in_the_social_mirror_grid_is_a_finding(monkeypatch):
    """WHAT A SOCIAL MIRROR CREATIVE LOOKS LIKE, which the name cannot tell you.

    Social Mirror renders one creative into a social feed, so the artwork is a
    square, a feed image or a story. What turns up instead is a display build -
    a leaderboard sitting in the Social Mirror grid, at a shape no social feed
    uses. The naming rule catches the ones whose file name still carries the
    size; this catches the picture, which is the thing being read.

    Read on a real report's grid rather than on a PDF written to match: the
    first version of this test drew its own grid, `creative_rows` could not
    parse a word of it, and the check passed on a page it had understood
    nothing about.
    """
    import subprocess
    from pathlib import Path

    from app.checks import quality

    pdf = Path(__file__).resolve().parent / "fixtures" / "central_penn.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                          capture_output=True, text=True).stdout
    pages = text.split("\f")
    at = next(i for i, t in enumerate(pages, 1)
              if quality.SOCIAL_MIRROR_GRID.search(t))
    ctx = {"text": text, "page_text": pages, "path": pdf}

    # The page has one creative row. Its picture is the 400x1061 story it
    # really carries: nothing is said.
    assert quality.check_creative_shape(ctx) == []

    # The same page, with a leaderboard where the story was.
    monkeypatch.setattr(quality, "page_images", lambda _p: {at: [(728, 90)]})
    got = quality.check_creative_shape(ctx)
    assert len(got) == 1, got
    assert got[0]["code"] == "creative_shape"
    assert got[0]["title"] == "1 Social Mirror preview is a display banner"
    assert "Social Mirror" in got[0]["detail"]
    assert got[0]["where"] == f"p{at}"

    # And a page whose pictures outnumber its rows says nothing, whatever
    # shape they are - see the screenshot widget test above.
    monkeypatch.setattr(quality, "page_images",
                        lambda _p: {at: [(728, 90), (1080, 1080)]})
    assert quality.check_creative_shape(ctx) == []


def test_the_social_shapes_are_left_alone(tmp_path):
    """The square, the feed image and the story. The tall display sizes are
    deliberately not called: a 300x600 half page is 0.5:1 and a story is
    0.5625:1, and no threshold separates those without being wrong about
    somebody's story every month."""
    pytest.importorskip("reportlab")
    from app.checks.quality import check_creative_shape

    pdf = _grid_pdf(tmp_path, [(1080, 1080), (1200, 628), (1080, 1920),
                               (300, 600)])
    assert check_creative_shape(_shape_ctx(pdf)) == []


def test_the_station_logo_is_furniture_not_a_preview(tmp_path):
    """Every station's logo is a different shape and a wide wordmark reads as a
    leaderboard to anything measuring width over height. It is dropped by being
    drawn on every page rather than by being recognized."""
    pytest.importorskip("reportlab")
    from app.checks.quality import check_creative_shape, page_images

    pdf = _grid_pdf(tmp_path, [(1080, 1080)])
    pics = page_images(pdf)
    assert (200, 60) not in [s for got in pics.values() for s in got]
    assert check_creative_shape(_shape_ctx(pdf)) == []


def test_a_real_report_with_a_story_creative_is_quiet():
    """Central Penn's Social Mirror grid carries one 400x1061 story. It is the
    shape the check is written to leave alone, on a real file."""
    from pathlib import Path

    from app.checks.quality import check_creative_shape, page_images

    pdf = Path(__file__).resolve().parent / "fixtures" / "central_penn.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    assert (400, 1061) in page_images(pdf).get(5, [])
    assert check_creative_shape(_shape_ctx(pdf)) == []


# ------------------------------------------ build 263: ad copy cut to fit
def test_ad_copy_cut_off_in_a_creative_grid_is_not_a_finding():
    """Gravenstein Apple Fair's TikTok ads carry a whole social post in the Ad
    Name column and TapClicks cuts it to fit. Nobody widens a column to fit a
    post, so the report was failed for the one thing on it working."""
    text = ("TikTok Creative Performance\n"
            " Ad Name   Impressions   Clicks   CTR\n"
            "🍎 Sonoma County's sweetest weekend is almost here!"
            "   39,601   344   0.87%\n"
            "Who's coming? 👇 #Graven...\n")
    assert q.check_truncated_text({"text": text}) == []


def test_a_label_cut_off_outside_a_creative_grid_is_still_found():
    """The skip is the creative grid's, not every grid's."""
    text = ("Site and App Performance\n"
            " Site   Impressions   Clicks   CTR\n"
            "Acme - Display   100   1   1.00%\n"
            "sonomacountyfarmtrails.o...\n")
    out = q.check_truncated_text({"text": text})
    assert any("sonomacountyfarmtrails.o..." in f["detail"] for f in out)


def test_a_donut_label_under_a_creative_title_is_still_found():
    """A figure after the ellipsis means a label that ran out of room, not ad
    copy - the widget title does not excuse it."""
    text = ("Display Creative Performance\n"
            " Creative   Impressions\n"
            "Category Tar...: 77.78%\n")
    out = q.check_truncated_text({"text": text})
    assert any("Category Tar..." in f["detail"] for f in out)


def test_the_real_tiktok_report_is_quiet():
    from pathlib import Path

    from app.checks.rules import pdf_text

    pdf = Path(__file__).resolve().parent / "fixtures" / "gravenstein_ad_copy.pdf"
    if not pdf.exists():
        pytest.skip("fixture missing")
    got = pdf_text(pdf)
    text = got if isinstance(got, str) else got[0]
    assert "#Graven..." in text
    assert q.check_truncated_text({"text": text}) == []


def test_an_empty_linkedin_page_is_not_linkedin():
    """FCSI TAD bought no LinkedIn and printed an empty LinkedIn Spend page."""
    from app.checks.products import detect

    empty = ("LinkedIn Spend Performance﻿\n       Does not include management fee\n"
             "Line Item Performance\nFCSI TAD - Architect Social Mirror CTV   50,981   12\n")
    assert "LinkedIn" not in detect(empty, [])
    full = ("LinkedIn Spend Performance\nDoes not include management fee\n"
            "$1,762.52\n")
    assert detect(full, []) == {"LinkedIn"}


def test_a_pmax_asset_group_line_is_left_out_of_the_ctr():
    """Roanoke Symphony 7098. The PMax line is named after its asset group, so
    nothing in its name says PMax - but the tile leaves it out all the same."""
    from app.checks.rules import check_headline_ctr
    text = """ Performance Max Week by Week Spend Performance
 Line Item Performance
 Line Item Name                                     Impressions   Clicks    CTR
 Roanoke Symphony - Behavioral Display                  120,000      650   0.54%
 Roanoke Symphony - AI Social Mirror                     61,286      332   0.54%
 Roanoke Symphony - Live Music Events/Classical Music    15,742    1,263   8.02%
"""
    out = check_headline_ctr({"text": text, "imps": 197028, "clicks": 2245,
                              "ctr": 0.54})
    assert [f["code"] for f in out] == ["ctr_excludes_products"]
