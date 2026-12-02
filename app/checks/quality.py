"""Checks on what the report SAYS, not on whether its numbers add up.

The rules in rules.py mostly do arithmetic. These read the words: a strategy
line the buyer named badly, a grid cell the layout clipped, a conversion still
carrying the word "retargeting", a widget that printed an error instead of a
table. None of it is a math fault, and all of it is visible to whoever the
report is sent to.
"""
from __future__ import annotations

import re

# A page header, e.g. "TIKTOK CONVERSIONS - PAGE 1". Used to say WHERE a fault
# is, since pdftotext drops the form feeds that would have given page numbers.
# The pipes are optional: some templates print the banner bare, others wrap it
# as "| OVERVIEW - PAGE 1 |". Without them the whole section-boundary mechanism
# was blind on every report using the second style.
PAGE_HEADER = re.compile(
    r"^[ \t]*\|?[ \t]*([A-Z][A-Z0-9 &+/'.-]{2,60}?)\s+-\s+(?:PAGE\s+\d+|SUMMARY GRIDS)",
    re.M)

# The same thing, found anywhere on the line rather than at the start of it -
# the banner is centered, so on a wide page it sits in the middle of a line
# shared with the logo and the date range.
PAGE_BANNER = re.compile(
    r"\|[ \t]*([A-Z][A-Z0-9 &+/'.-]{2,60}?)\s+-\s+(?:PAGE\s+\d+|SUMMARY GRIDS)[ \t]*\|")

# Boilerplate that appears on every page and is never a data row.
CHROME = ("Digital Marketing Report", "Date range ", "Created On ",
          "Grid contains more rows")

# The part of that boilerplate that means A NEW PAGE STARTED. It is the only
# thing in the text that says so - pdftotext's form feeds are stripped long
# before any of this runs, and most templates print no page banner. Not the
# whole of CHROME: "Grid contains more rows" is a note inside a grid, on the
# grid's own page, and ending the grid there would throw away its own rows.
PAGE_BREAK = re.compile(r"(Digital Marketing Report|Date range \w{3} \d{2}, \d{4}"
                        r"|Created On \w{3} \d{2}, \d{4}|Powered by TCPDF)")

NUMERIC = re.compile(r"^\$?-?[\d,]+(?:\.\d+)?%?$")

# TapClicks prints a small icon before the first row of a grid, and it comes
# out of the PDF as a private-use glyph. Harmless while the first line of a
# name was being discarded; the moment names started at their real first line
# it turned up on the front of them.
ICON = re.compile(r"[-]+\s*")


def _clean_cell(s: str) -> str:
    return ICON.sub("", s).strip()

# The wording a widget title tends to end in. On its own this is not enough to
# end a grid - see _title_of_next_widget.
#
# "per Line Item" earns its place: Reliance Bank prints Line Item Performance
# on one page and PPC Cost per Line Item on the next, listing the same line.
# With no boundary between them the grid ran straight on and counted that line
# twice - 17,380 impressions and 3,748 clicks against 8,690 and 1,874 on the
# report, and two fails on a report with nothing wrong with it.
NEXT_WIDGET = re.compile(
    r"^\s*(?:Top\s+\S.*"
    r"|\S.*(?:Performance|Breakout|Publishers|Screenshots|Details|"
    r"Conversions|per Line Item|by Strategy|by Day|by Creative|by Ad Size|"
    r"by Age|by Gender|by Device|by Placement))\s*$")


def _is_chrome(line: str) -> bool:
    return any(c in line for c in CHROME)


def section_at(text: str, pos: int) -> str:
    """The page header in force at this point in the report."""
    last = ""
    for m in PAGE_HEADER.finditer(text, 0, max(pos, 1)):
        last = m.group(1).strip()
    return last or "the report"


def _header_row(t: str) -> bool:
    """A column header: several cells, none of them a number."""
    cells = [c for c in re.split(r"\s{2,}", t) if c]
    return len(cells) >= 2 and not any(NUMERIC.match(c) for c in cells)


def _looks_like_row(t: str) -> bool:
    """A data row that happens to end in a widget word is still a data row.

    "Acme - Behavioral Display Performance   100   1   1.00%" carries numbers;
    a widget title never does.
    """
    cells = [c for c in re.split(r"\s{2,}", t) if c]
    return len(cells) >= 3 and all(NUMERIC.match(c) for c in cells[1:])


NAME_CELLS_MAX = 3


def _name_width(cells: list[str], min_cells: int) -> int:
    """How many opening cells are the row's name, or 0 if this is not a row.

    A ROW'S NAME CAN HAVE A GAP IN IT. The rule was "everything after the first
    cell is a number", and a name is one cell only if nobody typed two spaces
    into it. "Belmont Park - Family -   Family Keyword Social Mirror" has three
    spaces in the middle, so its second cell was the rest of its own name, the
    line did not read as a row, and it was dropped whole - 15,253 impressions
    and 71 clicks off a report whose fourteen rows add up to its top line
    exactly. It was then failed for both.

    So the name is whatever comes before the numbers rather than the first cell
    on its own - capped, because a line of prose ending in a figure is not a
    row and the cap is what keeps it from looking like one.
    """
    n = len(cells)
    if n < min_cells:
        return 0
    first = n
    for i in range(n - 1, 0, -1):
        if not NUMERIC.match(cells[i]):
            break
        first = i
    if first >= n:                       # nothing numeric on the end
        return 0
    if n - first < min_cells - 1:        # too few figures to be a data row
        return 0
    return first if first <= NAME_CELLS_MAX else 0


def grid_rows(text: str, start: int, stop_at_new_section: bool = True,
              min_cells: int = 3) -> list[tuple[str, int]]:
    """Rows of a grid, as (first cell, offset), with wrapped cells joined.

    A row is "a line whose cells after the first are all numeric", and the text
    lines around it are the rest of its name.

    WHICH row they belong to is the subtlety. TapClicks centers a row
    vertically, so a name on three lines prints its numbers on the MIDDLE one -
    the name wraps above its own figures as well as below. Treating every text
    line as the tail of the row above therefore did two things at once: it
    threw away the first line of every name, which is the half carrying the
    client, and it glued the next row's opening line onto the previous row's
    name.

    On Window World that put "Amazon CTV" and the start of the next line item
    into one name, so BOTH line items read as CTV, both were left out of the
    clicks total, and the CTR check went on to divide by an empty set.

    Rows of one grid all open the same way - "<Client> - ..." - so the opening
    is learned from the first row and used to cut the block of text lines
    between two rows into the tail of the one above and the head of the one
    below.

    Ending a grid is the hard part. The page-header section is one boundary,
    but several grids share a section, and without a second one a line item
    table ran on into the publisher list below it and reported "Tubi - Free
    Movies & TV" as a badly named strategy. The other boundary is the next
    widget's title - which cannot be recognized by its wording alone, because
    a wrapped name like "Services/Homeowners/Retargeting Performance" reads
    exactly like one. What separates them is that a real title has a column
    header under it and a wrapped name does not.
    """
    rows: list[tuple[str, int]] = []
    cur: list[str] | None = None
    cur_at = 0
    here = section_at(text, start)
    pending: list[str] = []          # text lines whose row is not settled yet
    lead = ""                        # how a row of this grid opens

    def split_pending() -> list[str]:
        """The part of the held text that belongs to the row ABOVE.

        Whatever is left is the opening of the row about to start. With no
        lead learned yet - the first row of the grid - everything held is that
        first row's opening, because there is no row above it to own it.
        """
        nonlocal pending
        block, pending = pending, []
        if not lead:
            pending = block
            return []
        for j, t in enumerate(block):
            if t.startswith(lead):
                pending = block[j:]
                return block[:j]
        return block

    lines, pos = [], start
    for line in text[start:].split("\n"):
        lines.append((line, pos))
        pos += len(line) + 1

    for i, (line, at) in enumerate(lines):
        t = line.strip()
        if not t:
            continue
        # Tested before the chrome filter: the page header shares its line with
        # "Date range Aug 18, 2026", so skipping it as boilerplate threw away
        # the one line that says the section changed.
        m = PAGE_HEADER.match(line)
        if m:
            if stop_at_new_section and m.group(1).strip() != here:
                break
            continue
        # A GRID ENDS WHERE ITS PAGE DOES.
        #
        # The section banner ("OVERVIEW - PAGE 1") was the only page boundary
        # this knew about, and most templates do not print one at all - not
        # one report in the fixtures has a single banner on it. So on those
        # the grid ran on until something looked like the next widget's title,
        # and a page whose title does not look like one - the Google Analytics
        # pages - was read as more rows of a grid several pages back. Dominion
        # Floor Covering was FAILED for a site clicking at 187%, off the GA4
        # summary strip: 733 read as clicks and 391 as impressions, on a page
        # with no CTR column anywhere on it.
        #
        # The report header block prints on every page and nowhere else, so it
        # is the boundary the banner was meant to be. A grid carrying on over
        # the page repeats its own title and starts again there.
        if stop_at_new_section and PAGE_BREAK.search(line):
            break
        if _is_chrome(line):
            continue
        cells = [c for c in re.split(r"\s{2,}", t) if c]
        name_cells = _name_width(cells, min_cells)
        if name_cells:
            tail = split_pending()
            if cur is not None:
                cur.extend(tail)
                rows.append((" ".join(cur), cur_at))
            head = pending
            pending = []
            cur, cur_at = head + [_clean_cell(" ".join(cells[:name_cells]))], at
            if not lead:
                # The opening of the first row, which every other row of this
                # grid repeats. Two words is enough to recognize "Window World"
                # without demanding the whole client name match character for
                # character - and short enough that a one-word client still
                # yields something.
                lead = " ".join(" ".join(cur).split()[:2])
            continue
        # No "only once rows have started" guard here: a grid with no rows at
        # all is exactly the case that ran on into the next widget and reported
        # a DOOH publisher list as twenty badly named strategies.
        if _title_of_next_widget(lines, i):
            break
        # A WRAPPED NAME LINE CAN STILL SPLIT INTO MORE THAN ONE CELL.
        #
        # Only single-cell lines were taken as the tail of a name, and anything
        # else was dropped. Lemmata Chiropractic has a line item called
        # "... Behavioral Social Mirror    reachv2", and that gap makes its
        # second line two cells - so the tail was thrown away and the name came
        # out as "Lemmata Chiropractic - Chiropractic - 35-64/Back". No product
        # word in it, and the report was FAILED for a strategy line that names
        # its product perfectly well.
        #
        # A NUMBER in the extra cells still means a data row, not a name, so a
        # two-column total line is dropped exactly as it was.
        if len(cells) < min_cells and not any(NUMERIC.match(c) for c in cells[1:]):
            c = _clean_cell(" ".join(cells))
            if c:
                pending.append(c)
        elif cur is not None and len(cells) >= min_cells:
            cur.extend(split_pending())
            rows.append((" ".join(cur), cur_at))
            cur = None
    if cur is not None:
        cur.extend(split_pending())
        rows.append((" ".join(cur), cur_at))
    return rows


def _title_of_next_widget(lines: list[tuple[str, int]], i: int) -> bool:
    """Is lines[i] a widget title, rather than the tail of a wrapped name?

    A title is followed by its column header. A wrapped name is followed by
    blank space, or by the next row.
    """
    line = lines[i][0]
    if not NEXT_WIDGET.match(line) or len(line) - len(line.lstrip()) > 4:
        return False
    seen = 0
    for nxt, _ in lines[i + 1:]:
        t = nxt.strip()
        if not t or _is_chrome(nxt) or PAGE_HEADER.match(nxt):
            continue
        seen += 1
        if seen > 3:
            return False
        if _header_row(t):
            return True
    return False


def widget_rows(text: str, title_test) -> list[tuple[str, str, int]]:
    """(widget title, first cell, offset) for every grid whose title passes."""
    out = []
    for m in re.finditer(r"^[ \t]*(\S[^\n]*?)[ \t]*$", text, re.M):
        title = m.group(1).strip()
        if not title_test(title) or _is_chrome(title):
            continue
        for name, at in grid_rows(text, m.end()):
            out.append((title, name, at))
    return out


# ---------------------------------------------------------------- findings
def _f(code, sev, title, detail, trace=None, where="") -> dict:
    """A finding. `where` is a pill on the report page - the page number and
    the widget - because "1 site clicking above 5%" is true and unhelpful until
    you know which of forty-one pages to open."""
    out = {"code": code, "severity": sev, "title": title, "detail": detail}
    if where:
        out["where"] = where
    if trace:
        out["trace"] = [{"label": l, "value": v} for l, v in trace]
    return out


def _where(ctx, offset: int, widget: str = "") -> str:
    page_of = ctx.get("page_of")
    page = page_of(offset) if page_of and offset is not None and offset >= 0 else 0
    bits = [f"p{page}"] if page else []
    if widget:
        bits.append(widget)
    return " · ".join(bits)


# The same wording as NEXT_WIDGET, scanned over a whole document rather than
# matched against one line - NEXT_WIDGET has no re.M because every other caller
# hands it a single line.
WIDGET_TITLE = re.compile(NEXT_WIDGET.pattern, re.M)


def widget_at(text: str, offset: int) -> str:
    """The title of the widget this offset sits inside, or "".

    A page number narrows a forty-page report to one page; the widget name
    narrows it to one table on it. Between them a finding says where to look
    without anybody scanning for the number it quoted.
    """
    if offset is None or offset < 0:
        return ""
    best = ""
    for m in WIDGET_TITLE.finditer(text, 0, offset):
        line = m.group(0).strip()
        # A data row can end in a widget word; a title never carries numbers.
        if not _looks_like_row(line):
            best = line
    return best[:60]


def _sample(items: list[str], n: int = 8) -> str:
    """The first n, then a count. A finding somebody has to act on gets a
    bigger n - a list of names to fix is useless truncated at eight."""
    shown = "; ".join(items[:n])
    return shown + (f"; and {len(items) - n} more" if len(items) > n else "")


# ------------------------------------------------- 1. strategy categorization
# A line item is named "<Client> - <targeting> <Product>". TapClicks reads the
# product out of that name to file the line under a product on the breakout
# donut. When the name carries no product word at all there is nothing to read,
# so the raw name becomes its own slice - which is what "JAGHousing -
# Geo-Retargeting Social Mirror" sitting between "Display" and "Meta" means.
#
# Matching on the product word appearing ANYWHERE rather than at the end is
# deliberate. Plenty of good names carry a trailing qualifier - an order number,
# "- Non-Muncie", "(Crozet)" - and demanding the product come last flagged 263
# of one report's 3,756 line items. Requiring it merely to be present flagged 8,
# every one of them a name a buyer needs to fix.
PRODUCT_WORDS = (
    "social mirror", "facebook", "instagram", "meta", "performance max", "pmax",
    "mobile", "display", "video", "ctv", "ott", "native", "youtube", "amazon",
    "tiktok", "linkedin", "online audio", "audio", "ppc", "pay-per-click",
    "dooh", "news feed", "dynamic", "live chat", "geo-framing", "geo framing",
    "visitor id", "reputation", "seo", "twitch", "spotify", "pandora",
)

LINE_ITEM_GRID = re.compile(r"^[ \t]*((?:[A-Z][\w+&/'. -]*)?Line Item Performance)[ \t]*$", re.M)


def line_item_names(text: str) -> list[tuple[str, int]]:
    """Every line item on the report, once.

    "DOOH Line Item Performance" and "Line Item Performance" are two grids in
    the same section, so reading from each title covers the second one twice.
    """
    seen: set[int] = set()
    out: list[tuple[str, int]] = []
    for m in LINE_ITEM_GRID.finditer(text):
        # DOOH counts in "DOOH Ads Served" and has no clicks or CTR column, so
        # its rows are a name and one number. The three-cell rule that keeps
        # prose out of every other grid was throwing all of them away, and the
        # line item sum came up short by exactly the DOOH figure.
        two = m.group(1).strip().upper().startswith("DOOH")
        for name, at in grid_rows(text, m.end(), min_cells=2 if two else 3):
            # THE GRID'S OWN TOTAL ROW. AlaTrust Credit Union's Line Item
            # Performance ends in a "Total" row; read as a line item it was
            # failed for naming no product, and it would double every sum taken
            # over these rows. parser.Table.total() skips it the same way.
            if re.sub(r"\s+", " ", name or "").strip().lower() in ("total", "grand total"):
                continue
            if at not in seen:
                seen.add(at)
                out.append((name, at))
    return out


def _figures(cells: list[str]) -> list[float]:
    out = []
    for c in cells:
        if NUMERIC.match(c) and not c.endswith("%"):
            try:
                out.append(float(c.replace(",", "").lstrip("$")))
            except ValueError:
                pass
    return out


def _orphaned_figures(text: str, eol: int) -> list[float]:
    """A row's left-hand columns when they printed on the line below.

    HALF A ROW CAN LAND ON THE NEXT LINE. TapClicks centers a cell vertically,
    so a name tall enough moves some of its own columns down with it. Collective
    Heads Cumulus Media printed the CTR and the national average beside the
    first line of the name and the impressions and clicks on the line under it,
    on their own:

        Collective Heads - Cumulus Media (Dallas-Fort        0.53%       7.53
                                          99,848      526

    The second line is all figures and no name, so it was not a row and not the
    tail of one either - it was dropped, and with it 99,848 impressions and 526
    clicks off a report whose three rows add up to its top line exactly. What
    was left read as 47% of a campaign belonging to somebody else.

    Only the line IMMEDIATELY below, and only when it is nothing but figures.
    A blank line between them means the numbers belong to whatever comes next.
    """
    if eol < 0:
        return []
    nxt = text.find("\n", eol + 1)
    line = text[eol + 1:nxt if nxt > 0 else len(text)]
    if not line.strip():
        return []
    cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
    if len(cells) < 2 or not all(NUMERIC.match(c) for c in cells):
        return []
    return _figures(cells)


def line_item_totals(text: str) -> list[tuple[str, float, float]]:
    """(name, impressions, clicks) for every line item on the report.

    The report's own footnote says the top-line CTR leaves CTV, YouTube and
    PMax out of BOTH halves of the fraction, so checking it needs the campaign
    broken down far enough to leave them out too. This grid is the only place
    that breakdown exists in the text.
    """
    out = []
    # ONE ROW, COUNTED ONCE - AND THE NUMBERS ARE PART OF WHAT MAKES IT ONE ROW.
    #
    # Reliance Bank's single PPC line appears in Line Item Performance and again
    # in PPC Cost per Line Item, same name and same figures both times, and
    # adding both doubled a campaign that was perfectly correct.
    #
    # But a name on its own is NOT unique. WVU Parkersburg runs two line items
    # both displayed as "WVU Parkersburg - AI Online Audio" - 119,133 and
    # 105,020 - and keying on the name alone threw the second one away. The
    # report was then failed for being 105,020 impressions short of its own top
    # line, which is exactly what had been dropped.
    seen: set[tuple] = set()
    for name, at in line_item_names(text):
        eol = text.find("\n", at)
        line = text[at:eol if eol > 0 else len(text)]
        cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
        vals = _figures(cells[1:])
        if len(vals) < 2:
            vals = _orphaned_figures(text, eol) + vals
        if len(vals) >= 2:
            row = (name, vals[0], vals[1])
        elif len(vals) == 1:
            # DOOH counts in "DOOH Ads Served" and has no clicks column, so its
            # rows carry one number. Skipping them left the line item sum
            # 36,666 short of a top line that plainly included them - exactly
            # the DOOH figure, on a report that was then failed for it.
            row = (name, vals[0], 0.0)
        else:
            continue
        key = (re.sub(r"[^a-z0-9]", "", (name or "").lower()), row[1], row[2])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


PMAX_SECTION = re.compile(r"^[ \t]*Performance Max\b[^\n]*\b(?:Performance|Spend|Conversions?)\b", re.M)


def check_strategy_categorized(ctx) -> list[dict]:
    """Every strategy line has to name the product it runs."""
    text = ctx.get("text") or ""
    # PERFORMANCE MAX ASSET GROUPS. A PMax line item is named after its asset
    # group - "Winter", "Brickman", "Patton Collision Center - Commercial
    # Vehicle Repair/Dent Repair/Fleet Vehicle" - and TapClicks files it under
    # Performance Max by data source, not by name, so it never becomes its own
    # slice (Patton 5190, Lakehouse 5143, Nov 2026). On a report carrying a
    # Performance Max section a bare name is taken to be one of those.
    if PMAX_SECTION.search(text):
        return []
    bad, seen, first_at = [], set(), -1
    for name, at in line_item_names(text):
        low = name.lower()
        if any(w in low for w in PRODUCT_WORDS):
            continue
        if name in seen:
            continue
        seen.add(name)
        bad.append(name)
        if first_at < 0:
            first_at = at
    if not bad:
        return []
    return [_f("strategy_uncategorized", "fail",
               f"{len(bad)} strategy line{'s' if len(bad) > 1 else ''} not "
               f"categorized to a product",
               "No product word in the name, so each lands on the product "
               "breakout as its own slice. Fix in the order: "
               + _sample(sorted(bad), 30),
               where=_where(ctx, first_at, "Line Item Performance"))]


# ------------------------------------------------------ 2. truncated text
# Two ways a cell runs out of room. The chart kind prints an ellipsis
# ("Category Tar...") and is easy. The grid kind just stops mid-word, and the
# only reason it is findable at all is that the same name usually appears
# somewhere else in the report at full length.
ELLIPSIS = re.compile(r"[A-Za-z0-9)\]](?:\.\.\.|…)")

# A grid keyed on the ad rather than the line item: "Display Creative
# Performance", "YouTube+ Video Completion Performance by Creative". Its first
# column is the ad's own copy.
# Grids whose names are written longer than the cell on purpose. Its own name:
# it was CREATIVE_GRID, and a second CREATIVE_GRID further down this module
# replaced it, so the exception below never matched a creative widget.
#
# META CAROUSEL CARDS too. Amorem's "1: You Deserve More..." is the card name as
# Meta sends it - cut off before TapClicks ever sees it.
AD_COPY_GRID = re.compile(r"\bcreatives?\b|\bcarousel card\b", re.I)


def check_truncated_text(ctx) -> list[dict]:
    """Nothing on the report should be cut off for want of space."""
    text = ctx.get("text") or ""
    out = []

    cut, cut_at = [], -1
    at, widget = 0, ""
    for line in text.split("\n"):
        here, at = at, at + len(line) + 1
        # widget_at's rule, carried along the scan instead of re-derived from
        # the top of the document at every hit.
        if NEXT_WIDGET.match(line) and not _looks_like_row(line.strip()):
            widget = line.strip()
        if _is_chrome(line):
            continue
        for m in ELLIPSIS.finditer(line):
            # AN ELLIPSIS WITH MORE WORDS AFTER IT IS PUNCTUATION.
            #
            # Shy Beaver names its creative "The lake is calling... are you
            # ready to answer" and got failed for two labels cut off. Text
            # that ran out of room has no more words after it - that is what
            # running out of room means. A figure can still follow, because a
            # donut prints "Category Tar...: 77.78%", so it is letters that
            # decide, not emptiness.
            tail = re.split(r"\s{2,}", line[m.end():], 1)[0]
            if re.search(r"[A-Za-z]", tail):
                continue
            # AD COPY IS WRITTEN LONGER THAN THE CELL ON PURPOSE.
            #
            # Gravenstein Apple Fair's TikTok ads run four lines of social copy
            # in the Ad Name column and the last one ends "Who's coming? 👇
            # #Graven...". Nobody is going to widen that column to fit a post,
            # so the cut is the design and not a defect. Only where the line
            # ends there: a donut label under the same title still prints its
            # figure after the ellipsis, and that one is a real one.
            if not tail.strip() and AD_COPY_GRID.search(widget):
                continue
            frag = line[max(0, m.start() - 40):m.end() + 8].strip()
            if frag not in cut:
                cut.append(frag)
                if cut_at < 0:
                    cut_at = here
    if cut:
        out.append(_f("text_truncated", "fail",
                      f"{len(cut)} label{'s' if len(cut) > 1 else ''} cut off",
                      "Runs past the space it was given. Widen the column or "
                      "turn wrap text on: " + _sample(cut),
                      where=_where(ctx, cut_at)))

    clipped, clipped_at = _clipped_cells(text)
    if clipped:
        out.append(_f("text_truncated", "fail",
                      f"{len(clipped)} grid cell{'s' if len(clipped) > 1 else ''} "
                      f"cut off mid-word",
                      "The same value appears in full elsewhere, so this one "
                      "lost its last characters to the column width: "
                      + _sample([f"{a!r} (should be {b!r})" for a, b in clipped]),
                      where=_where(ctx, clipped_at, "Line Item Performance")))
    return out


def _row_figures(text: str, at: int) -> tuple[float, ...]:
    """The numbers printed on the row that starts at this offset.

    Read off the line the name opens on, which is where TapClicks puts them:
    a name tall enough wraps around its own figures, above and below, and the
    figures stay on the line the row began on.
    """
    line = text[at:text.find("\n", at) if text.find("\n", at) > at else len(text)]
    return tuple(_figures(re.split(r"\s{2,}", line.strip())))


def _clipped_cells(text: str) -> tuple[list[tuple[str, str]], int]:
    """Names that are one or two characters short of another name.

    "...Behavioral Social Mirro" against "...Behavioral Social Mirror" is a
    clipped cell. The tolerance has to stay tight: at four characters
    "Social Mirror" starts matching "Social Mirror CTV", which is a different
    line item, not a truncation of this one.

    AND THE LENGTH RULE IS NOT ENOUGH, which is what "YouTube" against
    "YouTube+" showed. Vici sells YouTube and YouTube+ as two products, so one
    report carries "18-34/Women YouTube" at 12,273 impressions and
    "18-34/Women YouTube+" at 6,535 - one character apart, both spelled in
    full, and the shorter reported as the longer with its tail eaten.

    A CLIPPED CELL IS ONE LINE ITEM PRINTED TWICE, once by a widget whose
    column was too narrow for it. So it is the same row either way and its
    figures are the same in both places. Two line items have their own. Where
    both rows print numbers and the numbers disagree, these are two names and
    not one name cut short - and where the numbers cannot be read, it is
    reported as it always was, because a truncation nobody is shown is worse
    than one somebody has to dismiss.
    """
    # A name is rebuilt from lines that wrapped, so it does not appear in the
    # text verbatim - the offset has to come from where its row started.
    at_of: dict[str, int] = {}
    for n, at in line_item_names(text):
        at_of.setdefault(n, at)
    names = sorted(at_of)
    hits = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if not b.startswith(a):
                break
            extra = b[len(a):]
            if len(extra) > 3:
                continue
            # " AI" is a whole word - a different line item. "r" and " -" are
            # what is left when a cell ran out of room.
            if extra.startswith((" ", "\t")) and re.search(r"[A-Za-z0-9]", extra):
                continue
            fa, fb = _row_figures(text, at_of[a]), _row_figures(text, at_of[b])
            if fa and fb and fa != fb:
                continue
            hits.append((a, b))
    return hits, (at_of.get(hits[0][0], -1) if hits else -1)


# ------------------------------------------------- 3. blank ad screenshots
# The screenshot cells are images, so the text layer says nothing about
# whether one rendered. What it does give is coordinates: the "Screenshot" row
# label, the "Ad Preview" label below it, and the ad names across the top. That
# is enough to cut each cell out of a rendering of the page and look at it.
#
# A cell holding a real ad has thousands of distinct colors. An empty one has
# the table fill and its border - two or three. There is no middle ground, so
# the threshold does not have to be clever.
BLANK_COLORS = 12

# How much of a cell has to be something other than its background before it
# counts as holding a picture. A table border and nothing else is a few per
# cent; a clipped logo is a quarter of the cell.
INK_TO_COUNT = 0.10

_BBOX_WORD = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>')
_BBOX_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)"')


def page_words(path) -> list[list[tuple]]:
    """(xMin, yMin, xMax, yMax, text) per word, per page, in PDF points.

    One pdftotext call for the whole document. Asking page by page cost 317
    subprocesses on the everything-sample.
    """
    import html
    from .. import proc as _proc
    from .parser import _bin
    from .pdfcache import text as _cached
    out = _cached(path, "bbox", lambda: _proc.run(
        [_bin("pdftotext"), "-bbox-layout", str(path), "-"],
        capture_output=True, text=True, timeout=300).stdout)
    pages = []
    for chunk in out.split("<page ")[1:]:
        h = _BBOX_PAGE.search("<page " + chunk)
        words = [(float(a), float(b), float(c), float(d), html.unescape(e))
                 for a, b, c, d, e in _BBOX_WORD.findall(chunk)]
        pages.append({"height": float(h.group(2)) if h else 612.0, "words": words})
    return pages


def _screenshot_cells(page: dict) -> tuple[float, float, list[tuple[float, float, str]]]:
    """(band top, band bottom, [(x start, x end, ad name)]) or (0, 0, [])."""
    words = page["words"]
    label = next((w for w in words if w[4] == "Screenshot"), None)
    if not label:
        return 0.0, 0.0, []
    top = label[1]
    below = [w for w in words if w[1] > top + 4]
    preview = next((w for w in sorted(below, key=lambda w: w[1])
                    if w[4] == "Preview"), None)
    bottom = preview[1] if preview else min(
        [w[1] for w in below] + [page["height"]])

    # The ad names sit on the row immediately above the label. The widget's own
    # title is one row further up, and taking both split the first cell in two.
    above = [w for w in words if w[3] <= top + 1]
    if not above:
        return 0.0, 0.0, []
    row_y = max(w[1] for w in above)
    header = sorted([w for w in above if abs(w[1] - row_y) < 3 and w[0] > label[2]],
                    key=lambda w: w[0])
    if not header:
        return 0.0, 0.0, []

    # Words of one ad name run together; a gap wider than a space starts the
    # next column.
    cols: list[list[tuple]] = [[header[0]]]
    for w in header[1:]:
        if w[0] - cols[-1][-1][2] > 12:
            cols.append([w])
        else:
            cols[-1].append(w)
    cells = []
    for i, grp in enumerate(cols):
        x0 = grp[0][0]
        x1 = cols[i + 1][0][0] if i + 1 < len(cols) else None
        cells.append((x0, x1, " ".join(w[4] for w in grp)))
    return top - 6, bottom - 6, cells


def check_blank_screenshots(ctx) -> list[dict]:
    """Every ad screenshot cell has to actually hold a screenshot."""
    path = ctx.get("path")
    if not path:
        return []
    pages = ctx.get("page_words") or page_words(path)
    ctx["page_words"] = pages

    blank, first_page = [], 0
    for n, page in enumerate(pages, start=1):
        if not any(w[4] == "Screenshots" for w in page["words"]):
            continue
        top, bottom, cells = _screenshot_cells(page)
        if not cells or bottom - top < 8:
            continue
        for name, empty in _empty_cells(path, n, top, bottom, cells, page):
            if empty:
                blank.append(f"page {n}: {name}")
                first_page = first_page or n
    if not blank:
        return []
    return [_f("blank_screenshot", "fail",
               f"{len(blank)} ad screenshot did not render"
               if len(blank) == 1 else
               f"{len(blank)} ad screenshots did not render",
               "Named, but no image in the cell: " + _sample(blank),
               where=f"p{first_page} · Ad Screenshots" if first_page else "")]


def is_blank(crop) -> bool:
    """A cell holding a real ad has thousands of colors; an empty one has the
    table fill and its border.

    A FLAT PICTURE IS STILL A PICTURE. Northeast Texas Community College's
    creatives come through as a solid navy band clipped to a few points tall -
    two or three colors in the whole cell - and the color count alone called
    two of them empty when one was. So a cell with few colors is asked the
    other question: how much of it is NOT the background. Almost all of it, and
    the cell is empty; a quarter of it in navy, and something is printed there.
    """
    colors = crop.getcolors(maxcolors=300000) or []
    if len(colors) >= BLANK_COLORS:
        return False
    total = crop.width * crop.height
    if not total or not colors:
        return True
    biggest = max(n for n, _c in colors)
    return (total - biggest) / total < INK_TO_COUNT


def _empty_cells(path, page_no: int, top: float, bottom: float,
                 cells: list[tuple], page: dict):
    """Yield (ad name, is blank) by looking at the rendered page."""
    from .pdfcache import page_image

    dpi = 100
    got = page_image(path, page_no, dpi)
    if got is None:
        return
    im = got.convert("RGB")
    sc = dpi / 72.0
    width_pt = im.width / sc
    for x0, x1, name in cells:
        box = (max(int(x0 * sc) - 4, 0), int(top * sc),
               int((x1 if x1 else width_pt) * sc) - 6, int(bottom * sc))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            continue
        yield name, is_blank(im.crop(box))


# ------------------------------------------------- 4. conversion names
# A conversion name is what the client reads to know what the ad achieved.
# Blank tells them nothing, and "Retargeting" is the targeting strategy leaking
# into a field meant for the action - it is the buyer's name for the line item,
# pasted where the conversion's name should be.
CONVERSION_HEADER = re.compile(r"^[ \t]*Conversion Name\b.*$", re.M)
RETARGETING = re.compile(r"retargeting", re.I)


def unnamed(name: str) -> bool:
    """Did this row come through with no name?

    A row whose name cell is empty is printed indented to where the numbers
    start, so the first thing on the line is a figure. Reading the column
    geometry off the header is the obvious alternative and does not survive
    contact with these reports - the creative grids indent their names past a
    Preview Image column, so "starts at the header's x" is false for a whole
    class of perfectly good rows.
    """
    return not name.strip() or bool(NUMERIC.match(name.strip()))


def check_conversion_names(ctx) -> list[dict]:
    """Conversions have to be named for what the user did."""
    text = ctx.get("text") or ""
    blank, retg = [], []
    blank_at = retg_at = -1
    for m in CONVERSION_HEADER.finditer(text):
        where = section_at(text, m.start())
        for name, at in grid_rows(text, m.end()):
            if unnamed(name):
                blank.append(where)
                blank_at = at if blank_at < 0 else blank_at
            elif RETARGETING.search(name) and name not in retg:
                retg.append(name)
                retg_at = at if retg_at < 0 else retg_at
    out = []
    if blank:
        out.append(_f("conversion_name_blank", "fail",
                      f"{len(blank)} conversion{'s' if len(blank) > 1 else ''} with no name",
                      "Numbers but no label, on " + _sample(blank),
                      where=_where(ctx, blank_at, widget_at(text, blank_at))))
    if retg:
        out.append(_f("conversion_name_retargeting", "fail",
                      f"{len(retg)} conversion{'s' if len(retg) > 1 else ''} named "
               f"after a targeting strategy",
                      "Named for how they were reached, not what they did: " + _sample(retg),
                      where=_where(ctx, retg_at, widget_at(text, retg_at))))
    return out


# ------------------------------------------------- 5. creative names
CREATIVE_GRID = re.compile(r"^[ \t]*(\S[^\n]*Creative Performance[^\n]*)$", re.M)


# A column header that holds the creative's name: "Creative Name", "Ad Name",
# "Video Name". PPC's grid has none of them - its first column is "Ad Preview",
# which is the ad's own headline and description text, and there is no file
# name on that widget anywhere. See has_name_column.
NAME_COLUMN = re.compile(r"\bName\b", re.I)


def has_name_column(text: str, start: int) -> bool:
    """Does this grid have a column for the creative's name at all?

    Ram Jack of Eastern VA PPC was FAILED for "1 creative with no name". Its
    PPC Creative Performance grid is Ad Preview, Impressions, Clicks, CTR,
    Cost, Avg. CPC - no name column exists on it, so no row in it can be
    missing one. What the rule actually found was the grid's own unlabeled
    total line, read as a creative whose name cell was empty.

    A rule that cannot tell "this is blank" from "there is no such column"
    is not asking a question about the report.
    """
    for line in text[start:].split("\n")[:6]:
        if not line.strip() or _is_chrome(line):
            continue
        cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
        # Numbers mean the header is already behind us, or there never was one.
        if len(cells) < 2 or any(NUMERIC.match(c) for c in cells):
            return False
        return any(NAME_COLUMN.search(c) for c in cells)
    return False


# A column that holds a PICTURE, by whichever name a template gives it. The
# creative grids call it Preview Image; the publisher lists call it Publisher
# Image and have exactly the same problem.
PREVIEW_COLUMN = re.compile(
    r"^(Preview Image|Publisher Image|Station Image|Ad Preview|Preview"
    r"|Thumbnail|Logo|Image)$", re.I)
NO_THUMBNAIL = "Thumbnail not available"

# AN HTML5 CREATIVE CANNOT HAVE A PREVIEW, AND ITS NAME SAYS SO.
#
# HTML5 ads ship as a zip of markup and assets. There is nothing to take a
# picture of and no still frame to link to, so the preview cell is empty and
# the preview link is missing on every one of them - correctly. Flagging that
# is flagging the format, and the reporter can do nothing about it but tick the
# box again next month.
HTML5_CREATIVE = re.compile(r"\.zip\s*$", re.I)


def is_html5(name: str) -> bool:
    """A creative that ships as a zip - HTML5, so no preview exists."""
    return bool(HTML5_CREATIVE.search((name or "").strip()))

# What to call the things in that column, on the finding.
IMAGE_NOUN = {"preview image": "creative preview", "ad preview": "creative preview",
              "preview": "creative preview", "thumbnail": "creative preview",
              "publisher image": "publisher image", "station image": "station image",
              "logo": "logo", "image": "image"}


def _column_groups(words, y, x_from=0.0):
    """The header cells on the row at y, as [(x start, x end, text)]."""
    row = sorted([w for w in words if abs(w[1] - y) < 3 and w[0] >= x_from],
                 key=lambda w: w[0])
    if not row:
        return []
    cols = [[row[0]]]
    for w in row[1:]:
        if w[0] - cols[-1][-1][2] > 12:
            cols.append([w])
        else:
            cols[-1].append(w)
    return [(g[0][0], (cols[i + 1][0][0] if i + 1 < len(cols) else None),
             " ".join(w[4] for w in g)) for i, g in enumerate(cols)]


def blank_previews(path, pages) -> list[tuple[int, str, str]]:
    """Rows whose picture cell holds NOTHING, as (page, grid title, noun).

    THERE ARE TWO WAYS FOR A PREVIEW TO BE MISSING AND THE REPORT ONLY SAYS
    ONE OF THEM OUT LOUD. Wine and Design Newport News' CTV grid has five
    creatives: four print "Thumbnail not available" and the fifth prints
    nothing at all. Counting the words found four, and four is the number that
    gets checked against the page and disbelieved.

    The text cannot tell the difference, and that is not a solvable problem in
    the text: a preview that WORKED is an image, and an image is empty in
    pdftotext exactly like an empty cell is. So this looks at the rendered
    pixels of the cell, the same way the ad-screenshot check does - a cell
    holding a real ad has thousands of colors and an empty one has the table
    fill and its border.
    """

    want = []                # (page index, title, noun, x0, x1, [row y])
    for n, page in enumerate(pages, start=1):
        words = page["words"]
        # A PUBLISHER LIST HAS THE SAME COLUMN AND THE SAME PROBLEM. It is not
        # only the creative grids: Top CTV Publishers prints a Publisher Image
        # per row, and one of them coming through as the browser's broken-image
        # glyph is the same failure with a different word on the header.
        heads = [w for w in words
                 if w[4] in ("Preview", "Publisher", "Station", "Thumbnail",
                             "Logo", "Image", "Ad")]
        seen_rows = set()
        for h in heads:
            cols = _column_groups(words, h[1])
            if not cols or not PREVIEW_COLUMN.match(cols[0][2].strip()):
                continue
            if len(cols) < 3:
                continue           # no name column and no numbers column
            if round(h[1], 1) in seen_rows:
                continue           # two words of the same header
            seen_rows.add(round(h[1], 1))
            noun = IMAGE_NOUN.get(cols[0][2].strip().lower(), "image")
            title = ""
            above = [w for w in words if w[3] <= h[1] - 2]
            if above:
                ty = max(w[1] for w in above)
                title = " ".join(w[4] for w in sorted(
                    [w for w in above if abs(w[1] - ty) < 3], key=lambda w: w[0]))
            if not title:
                continue
            # One row per number in the column after the name column.
            num_x0 = cols[2][0]
            num_x1 = cols[3][0] if len(cols) > 3 else None
            ys = sorted({round(w[1], 1) for w in words
                         if w[1] > h[1] + 4 and w[0] >= num_x0 - 6
                         and (num_x1 is None or w[0] < num_x1 - 2)
                         and NUMERIC.match(w[4])})
            if len(ys) < 1:
                continue
            want.append((n, title, noun, cols[0][0], cols[1][0], ys, h[1],
                         words, num_x0))

    out: list[tuple[int, str, str]] = []
    if not want:
        return out
    dpi = 100
    sc = dpi / 72.0
    done: set = set()
    from .pdfcache import page_image

    for n, title, noun, x0, x1, ys, head_y, words, name_x1 in want:
        got = page_image(path, n, dpi)
        if got is None:
            continue
        im = got.convert("RGB")
        # THE WHOLE CELL, not a band around the number.
        #
        # The row's figures are centered vertically and its picture is not -
        # a short logo sits at the TOP of a tall row - so a symmetric slice
        # around the number missed it and called the cell empty. Northeast
        # Texas Community College came back "2 previews did not render"
        # when one had. Halfway to the row above, halfway to the row below:
        # that is the cell, whatever shape it is.
        for i, y in enumerate(ys):
            above = ys[i - 1] if i else max(head_y, y - 60.0)
            below = ys[i + 1] if i + 1 < len(ys) else y + (y - above)
            top = max(y - (y - above) / 2 + 1, head_y + 3)
            bottom = y + (below - y) / 2 - 1
            box = (max(int(x0 * sc) - 4, 0), max(int(top * sc), 0),
                   int(x1 * sc) - 6, min(int(bottom * sc), im.height))
            if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                continue
            # AN HTML5 CREATIVE HAS NO PREVIEW TO RENDER. The name column
            # of this row is read for that and nothing else: a zip is a
            # bundle of markup, there is no still to show, and the empty
            # cell is the format rather than a fault.
            name = " ".join(w[4] for w in sorted(
                [w for w in words
                 if x1 - 4 <= w[0] < name_x1 - 2 and top <= w[1] <= bottom],
                key=lambda w: (round(w[1], 1), w[0])))
            if is_html5(name):
                continue
            if is_blank(im.crop(box)):
                key = (n, round(y, 1), round(x0, 1))
                if key in done:
                    continue   # the same grid found twice by two header words
                done.add(key)
                out.append((n, title, noun))
    return out


COMPLETION_HEADER = re.compile(r"Completion Rate", re.I)


def _cells_with_span(line: str) -> list[tuple[str, int, int]]:
    """(text, start column, end column) for each cell on the line."""
    return [(m.group().strip(), m.start(), m.end())
            for m in re.finditer(r"\S+(?: \S+)*?(?=\s{2,}|\s*$)", line)
            if m.group().strip()]


def zero_completion(text: str) -> list[tuple[int, str, int]]:
    """Grids whose completion rate is 0% on EVERY row: (offset, title, rows).

    A completion rate is the one number a video or CTV buy exists to report,
    and a column of 0.00% down a publisher list is not a result - nobody
    watched none of every ad on Samsung TV Plus, Philo, Vizio, DIRECTV and
    Pluto in the same month. It is the metric arriving unmapped, and it goes
    out to the client looking like the campaign did nothing at all.

    Every row, not some: a single publisher at zero is ordinary.
    """
    out = []
    lines = text.split("\n")
    starts, pos = [], 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1

    i = 0
    while i < len(lines):
        cells = _cells_with_span(lines[i])
        head = next((c for c in cells if COMPLETION_HEADER.search(c[0])), None)
        if not head or any(NUMERIC.match(c[0]) for c in cells) or len(cells) < 2:
            i += 1
            continue
        title = ""
        for j in range(i - 1, max(-1, i - 8), -1):
            t = lines[j].strip()
            if t and not _is_chrome(lines[j]) and len(t) > 3:
                title = t
                break
        vals, j = [], i + 1
        while j < len(lines):
            if PAGE_BREAK.search(lines[j]) or _title_of_next_widget(
                    [(l, 0) for l in lines], j):
                break
            for c in _cells_with_span(lines[j]):
                # Right-aligned under its own header, which is how a number
                # column is printed - matching the START would take the first
                # digit of a wide number and land in the column before.
                if abs(c[2] - head[2]) <= 4 and c[0].endswith("%"):
                    v = c[0][:-1].replace(",", "")
                    try:
                        vals.append(float(v))
                    except ValueError:
                        pass
            j += 1
        if len(vals) >= 2 and not any(vals):
            out.append((starts[i], title or "Completion Rate", len(vals)))
        i = max(j, i + 1)
    return out


# The widgets where a completion rate is the point of the buy.
WATCHED_WIDGET = re.compile(r"\b(video|ctv|connected tv|audio)\b", re.I)


def some_zero_completion(text: str) -> list[tuple[int, str, list]]:
    """Rows at 0.00% in a completion column: (offset, title, [row names]).

    A campaign-wide column of zeroes is a broken widget and gets its own
    finding. THIS is the other half: one creative at 0.00% among nine that
    watched fine is a creative nobody finished once - not a metric fault, but
    not something to send to a client without having looked at it either.

    Only where a completion rate is the point of the buy: video, CTV, audio.
    A percentage column on a display grid is something else.
    """
    out = []
    lines = text.split("\n")
    starts, pos = [], 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1

    i = 0
    while i < len(lines):
        cells = _cells_with_span(lines[i])
        head = next((c for c in cells if COMPLETION_HEADER.search(c[0])), None)
        if not head or any(NUMERIC.match(c[0]) for c in cells) or len(cells) < 2:
            i += 1
            continue
        title = ""
        for k in range(i - 1, max(-1, i - 8), -1):
            t = lines[k].strip()
            if t and not _is_chrome(lines[k]) and len(t) > 3:
                title = t
                break
        zero, seen, j = [], 0, i + 1
        while j < len(lines):
            if PAGE_BREAK.search(lines[j]) or _title_of_next_widget(
                    [(l, 0) for l in lines], j):
                break
            row = _cells_with_span(lines[j])
            for c in row:
                if abs(c[2] - head[2]) <= 4 and c[0].endswith("%"):
                    try:
                        v = float(c[0][:-1].replace(",", ""))
                    except ValueError:
                        continue
                    seen += 1
                    if v == 0.0:
                        # The row's NAME, which is its longest text cell - the
                        # first cell on a creative grid is the preview, and
                        # "Thumbnail" is not what anybody is looking for.
                        text_cells = [c[0] for c in row
                                      if not NUMERIC.match(c[0])]
                        zero.append(max(text_cells, key=len)[:60]
                                    if text_cells else "a row")
            j += 1
        # All of them is the other finding's business.
        if zero and seen > len(zero) and WATCHED_WIDGET.search(title or ""):
            out.append((starts[i], title, zero))
        i = max(j, i + 1)
    return out


# The link column on the Social Mirror AI grid. Every variant is supposed to
# carry one; the report prints the words "Click to View" and hangs the URL off
# them, so a row with nothing in that column has no way to see the ad.
LINK_HEADER = re.compile(r"(Preview Link|Ad Preview Link|Creative Link)", re.I)


def missing_preview_links(text: str) -> list[tuple[int, str, int, int]]:
    """(offset, widget title, rows with no link, rows in the grid)."""
    out = []
    lines = text.split("\n")
    starts, pos = [], 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1

    i = 0
    while i < len(lines):
        cells = _cells_with_span(lines[i])
        head = next((c for c in cells if LINK_HEADER.search(c[0])), None)
        if not head or any(NUMERIC.match(c[0]) for c in cells) or len(cells) < 2:
            i += 1
            continue
        title = ""
        for k in range(i - 1, max(-1, i - 8), -1):
            t = lines[k].strip()
            if t and not _is_chrome(lines[k]) and len(t) > 3:
                title = t
                break
        rows = blank = 0
        j = i + 1
        while j < len(lines):
            if PAGE_BREAK.search(lines[j]) or _title_of_next_widget(
                    [(l, 0) for l in lines], j):
                break
            row = _cells_with_span(lines[j])
            # A ROW, not the tail of a wrapped name: it carries a number of its
            # own somewhere to the right of the link column.
            if row and any(NUMERIC.match(c[0]) and c[1] > head[1] for c in row):
                # An HTML5 creative ships as a zip and has no preview to link
                # to, so it is not a row with a missing link - it is a row that
                # cannot have one. Out of both counts, or "2 of 9" would be
                # answering a question nobody asked.
                if any(is_html5(c[0]) for c in row):
                    j += 1
                    continue
                rows += 1
                cell = lines[j][head[1]:head[2] + 8]
                if not cell.strip():
                    blank += 1
            j += 1
        if rows and blank:
            out.append((starts[i], title or "Preview Link", blank, rows))
        i = max(j, i + 1)
    return out


def creative_rows(text: str) -> list[tuple[str, str, int]]:
    """(grid title, creative name, offset). The offset is what turns "on PPC
    Creative Performance" into a page number on the finding."""
    out = []
    for m in CREATIVE_GRID.finditer(text):
        title = m.group(1).strip()
        if not has_name_column(text, m.end()):
            continue
        for name, at in grid_rows(text, m.end()):
            out.append((title, name, at))
    return out


def check_creative_names(ctx) -> list[dict]:
    """Every creative row has to say which creative it is."""
    text = ctx.get("text") or ""
    rows = [(t, at) for t, n, at in creative_rows(text) if unnamed(n)]
    if not rows:
        return []
    return [_f("creative_name_blank", "fail",
               f"{len(rows)} creative{'s' if len(rows) > 1 else ''} with no name",
               "Impressions and clicks but no file name, on "
               + _sample([t for t, _at in rows]),
               # The grid was named but not the page, so finding it meant
               # scrolling a forty-page report looking for the title.
               where=_where(ctx, rows[0][1], rows[0][0]))]


# --------------------------------------- 6. Social Mirror creatives with sizes
# A Social Mirror ad is one creative rendered into a social feed, so the display
# ad size in the file name is left over from a display build and means nothing
# to the client reading it. Display and Mobile Conquesting names keep theirs.
# NAMED SIZES ONLY. Any pair of numbers was being read as an ad size, so the
# shapes a social ad is actually built at - 1080x1920 for a story, 1200x628 for
# a feed - were failing reports for carrying their own size. These four are the
# display sizes, and a display size is the only thing this check is about.
# Not \b: an underscore is a word character, so "\b" refused to start on the
# "_300x250" the sizes are actually written as.
DISPLAY_SIZES = ("300x250", "300x600", "320x480", "336x280")
AD_SIZE = re.compile(
    r"(?<!\d)(?:" + "|".join(s.replace("x", r"\s*[xX]\s*") for s in DISPLAY_SIZES)
    + r")(?!\d)")
SOCIAL_MIRROR_GRID = re.compile(r"Social Mirror.*Creative Performance", re.I)

# Curtis asked for the sizes and gets to keep them.
SIZE_EXEMPT = ("curtis",)


def check_social_mirror_sizes(ctx) -> list[dict]:
    """Social Mirror creative names should not carry an ad size."""
    market = (ctx.get("market") or "") + " " + (ctx.get("client") or "")
    if any(x in market.lower() for x in SIZE_EXEMPT):
        return []
    text = ctx.get("text") or ""
    bad, at_of = [], {}
    for title, name, at in creative_rows(text):
        if not SOCIAL_MIRROR_GRID.search(title):
            continue
        if AD_SIZE.search(name) and name not in bad:
            bad.append(name)
            at_of[name] = (at, title)
    if not bad:
        return []
    return [_f("social_mirror_ad_size", "fail",
               f"{len(bad)} Social Mirror creative"
               f"{'s' if len(bad) > 1 else ''} named with an ad size",
               _sample(bad),
               where=_where(ctx, *at_of[bad[0]]))]


# ------------------------------------------------- 7. widgets that errored
# ------------------------------------------------- page banners left switched on
# "| OVERVIEW - PAGE 1 |" across the top of page one, above the client's name.
# It is the template's own section marker, useful while a report is being built
# and meaningless to whoever it is sent to.


def check_page_banners(ctx) -> list[dict]:
    """The template's section banners have to be off before this goes out."""
    text = ctx.get("text") or ""
    seen, first = [], -1
    for m in PAGE_BANNER.finditer(text):
        label = m.group(0).strip()
        if label not in seen:
            seen.append(label)
        if first < 0:
            first = m.start()
    if not seen:
        return []
    return [_f("page_banner", "fail",
               f"{len(seen)} page banner{'s' if len(seen) > 1 else ''} still "
               f"printing",
               "The template's own section markers, on the page the client "
               "reads: " + _sample(seen, 6) + ".",
               where=_where(ctx, first))]


# TapClicks prints its own error into the widget's space and carries on. The
# page still has a heading and a border, so it does not read as broken until
# somebody looks - which on a 300-page report is nobody.
# THE ASSIGNMENT LIMIT IS NOT HERE. "This widget is requesting data for more
# assignments than is allowed" is a widget with no data, and the fix is to
# delete it - check_blank_pages flags it as that. North Bay Trade's TikTok
# conversion widget printed it on a page of its own.
ASSIGNMENT_LIMIT = ("requesting data for more assignments than is allowed",
                    "within the assignment limit")
WIDGET_ERRORS = (
    "no data available for the selected",
    "an error occurred while loading this widget",
    "this widget could not be loaded",
)


def check_widget_errors(ctx) -> list[dict]:
    """No widget may print an error where its table should be."""
    text = ctx.get("text") or ""
    low = text.lower()
    hits, first = [], None
    for line in text.split("\n"):
        l = line.strip()
        if not l:
            continue
        ll = l.lower()
        if any(e in ll for e in WIDGET_ERRORS):
            off = low.index(ll) if ll in low else 0
            sec = section_at(text, off)
            frag = f"{sec}: {l.lstrip('0123456789. ')[:120]}"
            if frag not in hits:
                hits.append(frag)
                if first is None:
                    first = (off, sec)
    if not hits:
        return []
    return [_f("widget_error", "fail",
               f"{len(hits)} widget{'s' if len(hits) > 1 else ''} printed an "
               f"error instead of its data",
               "TapClicks wrote the reason into the page instead. Re-pull the "
               "report: " + _sample(hits),
               where=_where(ctx, first[0] if first else -1,
                            first[1] if first else ""))]


# ------------------------------------------- 8. social placement vs its totals
# Three numbers describe the same campaign on the same page: the placement
# grid, the three platform tiles beside the funnel, and the funnel itself. The
# funnel is a picture, so it is out of reach, but the other two are readable.
#
# They do not add up to each other, and that is expected: the grid shows the
# top ten placements and Meta has more than ten, so the grid is always a
# subset. What is NOT expected is the grid exceeding the tile, which can only
# mean a placement is being counted twice.
PLATFORM_TILES = (
    ("facebook", "Facebook News Feed Performance"),
    ("audience", "Audience Network Performance"),
    ("instagram", "Instagram Performance"),
)

PLACEMENT_GRID = re.compile(r"^[ \t]*Social Placement Performance[ \t]*$", re.M)
NUM = re.compile(r"[\d,]+(?:\.\d+)?%?")


def _platform_of(placement: str) -> str:
    p = placement.lower()
    if p.startswith("audience network"):
        return "audience"
    if p.startswith("instagram"):
        return "instagram"
    if p.startswith("facebook"):
        return "facebook"
    return ""                       # Threads, Messenger, Unknown - unassigned


def _row_numbers(text: str, at: int, name: str) -> tuple[float, float] | None:
    """(impressions, clicks) off the row that starts at this offset."""
    eol = text.find("\n", at)
    line = text[at:eol if eol > 0 else len(text)]
    nums = [n for n in NUM.findall(line[len(line) - len(line.lstrip()) + len(name):])
            if not n.endswith("%")]
    vals = []
    for n in nums:
        try:
            vals.append(float(n.replace(",", "")))
        except ValueError:
            pass
    return (vals[0], vals[1]) if len(vals) >= 2 else None


def _column(text: str, at: int) -> int:
    return at - (text.rfind("\n", 0, at) + 1)


def _tile_band(text: str, at: int, title: str) -> tuple[int, float]:
    """Which columns belong to the tile whose title starts at `at`.

    Its heading line may carry another tile's heading beside it, and the two
    tiles' numbers then share the lines underneath. The boundary is halfway
    between one heading and the next - the numbers are centered under their own
    circle, so the gap between the headings is the widest thing available and
    the middle of it is the safest place to cut.
    """
    line_start = text.rfind("\n", 0, at) + 1
    eol = text.find("\n", at)
    line = text[line_start:eol if eol > 0 else len(text)]
    spans = [(m.start(), m.end()) for m in re.finditer(r"\S+(?: \S+)*", line)]
    mine = at - line_start
    which = next((k for k, (s, _e) in enumerate(spans) if s == mine), 0)
    if len(spans) < 2:
        return 0, float("inf")

    # THE LABELS BELOW, NOT THE HEADINGS. A tile's three figures are centered
    # under its circles and reach a good way right of its own heading - the
    # Facebook News Feed CTR sits past the midpoint between the two headings,
    # so cutting there still handed it to Audience Network. The "Impressions
    # Clicks CTR" strip under the tiles is drawn in the same columns as the
    # figures, one group per tile, left to right in the same order.
    groups = _label_groups(text, eol if eol > 0 else len(text))
    if len(groups) == len(spans) and which < len(groups):
        lo = 0 if not which else (groups[which - 1][1] + groups[which][0]) // 2
        hi = (float("inf") if which + 1 >= len(groups)
              else (groups[which][1] + groups[which + 1][0]) // 2)
        return lo, hi

    lo = 0 if not which else (spans[which - 1][1] + mine) // 2
    hi = (float("inf") if which + 1 >= len(spans)
          else (spans[which][1] + spans[which + 1][0]) // 2)
    return lo, hi


def _label_groups(text: str, at: int) -> list[tuple[int, int]]:
    """Column spans of each "Impressions ... Clicks ... CTR" strip below `at`."""
    for line in text[at:at + 900].split("\n"):
        if "Impressions" not in line or "CTR" not in line:
            continue
        out, start = [], None
        for m in re.finditer(r"Impressions|Clicks|CTR", line):
            if m.group() == "Impressions":
                start = m.start()
            elif m.group() == "CTR" and start is not None:
                out.append((start, m.end()))
                start = None
        return out
    return []


def _tile(text: str, title: str) -> tuple[float, float, float] | None:
    """(impressions, clicks, ctr) off a three-number platform tile."""
    i = text.find(title)
    if i < 0:
        return None
    # ALL THREE ON ONE LINE, OR ONE UNDER EACH CIRCLE.
    #
    # This only ever accepted a single line carrying two numbers and a percent.
    # Lakehouse Resort's Audience Network tile draws three donuts with 10,612,
    # 3,983 and 37.53% each on their OWN line, so no line matched - and the
    # scan ran on into the next widget and took the first line there that did.
    # It came back with 1,311 clicks, which is not on that tile or anywhere
    # near it, and the report was failed for a grid row that agreed with its
    # tile exactly.
    #
    # So: read the numbers in the order they appear, however they are laid out,
    # and stop at the next widget rather than running into it.
    # AND IN ITS OWN COLUMN. Two tiles sit side by side under one line of
    # headings, and their numbers share the line under that. Reading in
    # document order gave the right-hand tile the left-hand tile's figures:
    # LMSD's Audience Network came back 7,550 / 214 / 2.83%, which is the
    # Facebook News Feed beside it, and the placement grid's 25,873 Audience
    # Network impressions were failed for exceeding a total that was not
    # theirs. The band is this title's share of the heading line.
    lo, hi = _tile_band(text, i, title)
    # FROM THE END OF THE HEADING LINE. Starting just past the title left the
    # tile beside it sitting at the front of the block, which reads as the next
    # widget - so the left-hand tile of every pair was skipped entirely and
    # never checked against its own grid rows.
    eol = text.find("\n", i)
    start = eol if eol > 0 else i + len(title)
    block = text[start:start + 1500]
    from .rules import WIDGET_END
    end = WIDGET_END.search(block)
    if end:
        block = block[:end.start()]
    plain: list[str] = []
    pct: list[str] = []
    for m in NUM.finditer(block):
        col = _column(text, start + m.start())
        if not (lo <= col < hi):
            continue
        tok = m.group()
        (pct if tok.endswith("%") else plain).append(tok)
        if len(plain) >= 2 and pct:
            break
    if len(plain) < 2 or not pct:
        return None
    try:
        return (float(plain[0].replace(",", "")),
                float(plain[1].replace(",", "")),
                float(pct[0].rstrip("%").replace(",", "")))
    except ValueError:
        return None


def _placement_rows(text: str, start: int) -> list[tuple[str, float, float]]:
    """(placement, impressions, clicks) from the Social Placement grid.

    grid_rows cannot read this one: a "Where your ads appear" column of prose
    sits between the name and the numbers, so "every cell after the first is a
    number" is false of every row. Here the rule is the other way round - the
    LAST three cells are the numbers, and everything before them is the name
    and its description.
    """
    rows = []
    here = section_at(text, start)
    for line in text[start:].split("\n"):
        t = line.strip()
        if not t:
            continue
        m = PAGE_HEADER.match(line)
        if m:
            if m.group(1).strip() != here:
                break
            continue
        if _is_chrome(line):
            continue
        cells = [c for c in re.split(r"\s{2,}", t) if c]
        if len(cells) < 3 or len(line) - len(line.lstrip()) > 2:
            continue                # a wrapped description line, not a row
        tail = cells[-3:]
        if not all(NUM.fullmatch(c) for c in tail) or not tail[-1].endswith("%"):
            continue
        try:
            rows.append((cells[0], float(tail[0].replace(",", "")),
                         float(tail[1].replace(",", ""))))
        except ValueError:
            continue
    return rows


def check_social_placement_totals(ctx) -> list[dict]:
    """The placement grid and the platform tiles have to agree with each other.

    Only in one direction. The grid is capped at ten placements and Meta has
    more than ten, so a grid that comes in UNDER its tile is the normal case
    and says nothing. A grid that comes in over it is a placement counted
    twice.
    """
    text = ctx.get("text") or ""
    m = PLACEMENT_GRID.search(text)
    if not m:
        return []
    spot = _where(ctx, m.start(), m.group(0).strip()[:60])

    sums: dict[str, list[float]] = {}
    for name, imps, clicks in _placement_rows(text, m.end()):
        plat = _platform_of(name)
        if not plat:
            continue                # Threads, Messenger, Unknown
        cur = sums.setdefault(plat, [0.0, 0.0])
        cur[0] += imps
        cur[1] += clicks

    out = []
    for key, title in PLATFORM_TILES:
        tile = _tile(text, title)
        if not tile:
            continue
        imps, clicks, ctr = tile

        # The tile has to agree with itself before it can be used as a total.
        if imps and abs((clicks / imps * 100) - ctr) > 0.05:
            out.append(_f("tile_ctr", "fail", f"{title} CTR does not match its "
                          f"own numbers",
                          f"{clicks:,.0f} clicks on {imps:,.0f} impressions is "
                          f"{clicks / imps * 100:.2f}%, but the tile prints "
                          f"{ctr:.2f}%.", where=spot))

        got = sums.get(key)
        if not got:
            continue
        for label, i, total in (("impressions", 0, imps), ("clicks", 1, clicks)):
            # A COUNT OR TWO OVER IS ROUNDING, NOT DOUBLE COUNTING.
            #
            # "The grid adds up to 4,154 clicks but the total says 4,153" is a
            # finding nobody can act on: the two numbers come from different
            # queries and the tile rounds. A real double count is a whole
            # placement - hundreds - so the slack is the larger of two units
            # or a tenth of a percent.
            slack = max(2.0, total * 0.001)
            if got[i] > total + slack:
                out.append(_f("placement_over_total", "fail",
                              f"Placement rows exceed the {title.split()[0]} total",
                              f"The placement grid adds up to {got[i]:,.0f} "
                              f"{label} for {title.split(' Performance')[0]}, "
                              f"but the total beside it says {total:,.0f}. The "
                              f"grid is a subset of the total, so it cannot be "
                              f"larger - a placement is being counted twice.",
                              where=spot))
    return out


# ------------------------------------------------- 9. sites clicking too much
# A site with a click-through rate in the double digits is not a good
# placement, it is a click farm - almost always a game or utility app where
# the ad sits under a button people are trying to press. "Slicing Hero: Sword
# Master", 783 impressions and 365 clicks, is what it looks like.
#
# Both the printed rate and the arithmetic are tested, because these grids
# print a CTR that does not always agree with their own two columns.
SITE_GRID = re.compile(
    r"^[ \t]*((?:[A-Z][\w+&'. -]*)?Site and App Performance)[ \t]*$", re.M)
SITE_CTR_CEILING = 5.0

# Below this many impressions the 5% line is arithmetic rather than behavior.
# "BeReal. Your friends for real.: 83 clicks on 1,278 impressions is 6.49%" is
# a placement nobody is going to act on, and one click either way moves it by
# a tenth of a point.
SITE_CTR_MIN_IMPS = 5000

# ...but a small placement can still be unmistakable, and throwing those away
# would have lost the case this check was written for: "Slicing Hero: Sword
# Master", 365 clicks on 783 impressions, 46.62%. No volume of impressions
# makes that a coincidence. So a low-volume row is judged against a rate
# nothing organic reaches instead of being dropped.
SITE_CTR_LOUD = 15.0
SITE_CTR_FLOOR_IMPS = 50


# The last row of a grid absorbs the next widget's title as if it were a
# wrapped name - "minefun.io" comes out as "minefun.io Top CTV Publishers".
# Stripping it here rather than in grid_rows, because a line item name really
# can end in "Performance Max" and losing that would break a different rule.
GLUED_TITLE = re.compile(
    r"\s+(?:Top\s+\d*\s*)?[A-Z][\w+&'. -]*?"
    r"(?:Performance|Publishers|Breakout|Screenshots|Conversions)$")


def site_rows(text: str) -> list[tuple[str, str, float, float, float | None, int]]:
    """(widget, name, impressions, clicks, printed CTR, offset) per site."""
    out = []
    for m in SITE_GRID.finditer(text):
        title = m.group(1).strip()
        for name, at in grid_rows(text, m.end()):
            eol = text.find("\n", at)
            line = text[at:eol if eol > 0 else len(text)]
            cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
            nums, pct = [], None
            for c in cells[1:]:
                if not NUMERIC.match(c):
                    continue
                try:
                    v = float(c.rstrip("%").replace(",", "").lstrip("$"))
                except ValueError:
                    continue
                if c.endswith("%"):
                    pct = v
                else:
                    nums.append(v)
            if len(nums) >= 2:
                out.append((title, GLUED_TITLE.sub("", name).strip(),
                            nums[0], nums[1], pct, at))
    return out


def check_site_ctr(ctx) -> list[dict]:
    """No site should be clicking at a rate a person would not.

    A double-digit rate on one placement is a click farm, not an audience -
    usually a game or utility app where the ad sits under a button people are
    trying to press. That explanation belongs here, in the code, rather than on
    the report page every month: the people reading it know what it means and
    are there for the numbers.

    Not on a lifetime: the campaign is over, so there is no site left to block.
    """
    if ctx.get("is_lifetime"):
        return []
    text = ctx.get("text") or ""
    bad = []
    for title, name, imps, clicks, printed, at in site_rows(text):
        if imps < SITE_CTR_FLOOR_IMPS:
            continue                # a handful of impressions makes any rate
        real = clicks / imps * 100 if imps else 0.0
        worst = max(real, printed or 0.0)
        ceiling = (SITE_CTR_CEILING if imps >= SITE_CTR_MIN_IMPS
                   else SITE_CTR_LOUD)
        if worst <= ceiling:
            continue
        shown = (f"{name}: {clicks:,.0f} clicks on {imps:,.0f} impressions "
                 f"is {real:.2f}%")
        if printed is not None and abs(printed - real) > 0.05:
            shown += f" (the report prints {printed:.2f}%)"
        bad.append((worst, shown, at, title))
    if not bad:
        return []
    bad.sort(key=lambda b: -b[0])
    return [_f("site_ctr_high", "fail",
               f"{len(bad)} site{'s' if len(bad) > 1 else ''} clicking above "
               f"{SITE_CTR_CEILING:.0f}%",
               _sample([b[1] for b in bad], 10),
               where=_where(ctx, bad[0][2], bad[0][3]))]


def check_site_sort(ctx) -> list[dict]:
    """Site and App Performance lists the biggest placements first.

    kiri, Nov 2026: the widget is sorted by impressions, largest to smallest.
    Speakeasy Dispensary's printed sorted by name ("Name" header ascending), so
    page one was "(1)", "#Alarm Clock", "#Calculator" - a few impressions each -
    and the placements that carried the campaign were pages away. Ties are
    fine; any row with more impressions than the row above it is not.
    """
    # ONE RESTART IS THE SECOND DATA SOURCE. Widget 326358 is saved sorted by
    # impressions, but TapClicks sorts each service on its own and prints the
    # second one's rows after the first: Greg Franklin's AdLib sites run 9,697
    # down to textplus.com at 546, then DAZN at 40,119. Each run is in order.
    # A name-sorted grid (Speakeasy) climbs over and over and is still caught.
    text = ctx.get("text") or ""
    for m in SITE_GRID.finditer(text):
        title = m.group(1).strip()
        prev = None
        restarts = 0
        for name, at in grid_rows(text, m.end()):
            eol = text.find("\n", at)
            line = text[at:eol if eol > 0 else len(text)]
            cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
            nums = _figures(cells[1:])
            if not nums:
                continue
            row = (GLUED_TITLE.sub("", name).strip(), nums[0])
            if prev and row[1] > prev[1] and restarts == 0:
                restarts = 1
            elif prev and row[1] > prev[1]:
                return [_f("site_sort", "warn",
                           f"{title} is not sorted by impressions",
                           f"\"{row[0][:40]}\" ({row[1]:,.0f}) "
                           f"comes after \"{prev[0][:40]}\" "
                           f"({prev[1]:,.0f}).",
                           where=_where(ctx, m.start(1), title))]
            prev = row
    return []


# ------------------------------------------- 10. video and audio owe a rate
# Anything a person watches or listens to has a completion rate, and the client
# is paying for the watching. A video or audio section with no completion
# figures anywhere in it is a report that cannot answer the one question those
# products exist to answer.
#
# The test is the word "Completion" appearing anywhere inside that product's own
# ads section, rather than a list of exact widget titles. TapClicks reports it
# five different ways - a widget for Video and Online Audio ("Video Completion
# Performance by Line Item"), a strategy grid for CTV, a column inside the
# creative grid for Social Mirror CTV - and a title list would have to know all
# five and stay right as they change.
COMPLETION_OWED = (
    ("VIDEO ADS", None),
    ("CTV ADS", None),
    ("SOCIAL MIRROR CTV ADS", None),
    # Online Audio is check_required_widgets': its completion widget is one
    # of two it owes, and "no completion rate" named only half of what was
    # missing on John 3:16 Mission.
    ("YOUTUBE+ ADS", None),
    ("YOUTUBE TV ADS", None),
    # Amazon Premium Display sits in the same section and has nothing to
    # complete, so this one is only owed when the video half is running.
    ("AMAZON ADS", re.compile(r"Amazon Premium (?:Video|OTT)", re.I)),
)

FRIENDLY_SECTION = {
    "VIDEO ADS": "Video",
    "CTV ADS": "CTV",
    "SOCIAL MIRROR CTV ADS": "Social Mirror CTV",
    "ONLINE AUDIO ADS": "Online Audio",
    "YOUTUBE+ ADS": "YouTube+",
    "YOUTUBE TV ADS": "YouTube TV",
    "AMAZON ADS": "Amazon Premium Video",
}


def section_bodies(text: str) -> dict[str, str]:
    """Everything printed under each page-header section, joined.

    A section runs over many pages and its pages are not contiguous, so this
    collects all of them - "VIDEO ADS - PAGE 1" and "VIDEO ADS - SUMMARY GRIDS"
    are the same section and the completion widget can be on either.
    """
    heads = list(PAGE_HEADER.finditer(text))
    out: dict[str, list[str]] = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        out.setdefault(m.group(1).strip(), []).append(text[m.start():end])
    return {k: "".join(v) for k, v in out.items()}


# Products that owe a completion rate, named the way `detect` names them. Used
# on the older template that prints no "SECTION - PAGE n" banners at all, where
# there are no sections to look inside.
WATCHED_PRODUCTS = ("Video", "CTV", "Social Mirror CTV", "YouTube")


def _section_at_offset(text: str, friendly: str) -> int:
    """Where the section carrying this product's name begins, or -1."""
    for banner, name in FRIENDLY_SECTION.items():
        if name != friendly:
            continue
        i = text.find(banner)
        if i >= 0:
            return i
    return -1


def check_completion_present(ctx) -> list[dict]:
    """Every video and audio product has to report how much got watched."""
    text = ctx.get("text") or ""
    bodies = section_bodies(text)
    if not any(sec in bodies for sec, _o in COMPLETION_OWED):
        return _completion_without_sections(ctx, text)
    missing, trace = [], []
    for section, only_if in COMPLETION_OWED:
        body = bodies.get(section)
        if body is None:
            continue
        if only_if is not None and not only_if.search(body):
            continue
        if section == "VIDEO ADS" and _native_video_only(text):
            continue                       # see _completion_without_sections
        name = FRIENDLY_SECTION.get(section, section.title())
        if "Completion" in body:
            trace.append((name, "completion figures found in its section"))
        else:
            missing.append(name)
            trace.append((name, "no completion figures anywhere in its section"))
    if not missing:
        return []
    return [_f("completion_missing", "fail",
               f"{len(missing)} product{'s' if len(missing) > 1 else ''} with no "
               f"completion rate",
               "No completion figures anywhere in the section for: " + _sample(missing) + ".",
               trace, where=_where(ctx, _section_at_offset(text, missing[0])))]


NATIVE_VIDEO = re.compile(r"\bnative\s+video\b", re.I)


def _native_video_only(text: str) -> bool:
    """Are the report's video line items all Native Video?"""
    vids = [n for n, _at in line_item_names(text)
            if re.search(r"\bvideo\b", n, re.I)]
    return bool(vids) and all(NATIVE_VIDEO.search(n) for n in vids)


def _completion_without_sections(ctx, text: str) -> list[dict]:
    """The same question on a report that prints no section banners.

    Several of these templates exist and carry no "VIDEO ADS - PAGE 1" headers,
    so there is no section to look inside.

    ASKED PER PRODUCT, NOT PER REPORT. This used to ask only whether the word
    "Completion" appeared anywhere - so Congressman Mike Kelly's CTV Completion
    Rate tile on page one answered for the Online Audio table on page four,
    which has Impressions, Clicks and CTR and no completion rate at all.

    TapClicks names these widgets after the product - "CTV Completion Rate",
    "Online Audio Completion Performance", "Video Completion Rate" - so the
    test is whether the product's name and the word share a line.
    """
    watched = sorted(set(ctx.get("products") or ()) & set(WATCHED_PRODUCTS))
    # NATIVE VIDEO PRINTS NO COMPLETION RATE, and the product map reads it as
    # Video. When every video line item is Native Video there is no completion
    # to ask for - American Society for Cell Biology's was flagged, pointed at
    # its view-through conversions page.
    if "Video" in watched and _native_video_only(text):
        watched.remove("Video")
    if not watched:
        return []
    lines = text.split("\n")
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1

    missing, trace, spot = [], [], {}
    for product in watched:
        low = product.lower()
        # THE PRODUCT NAMES THE WIDGET; THE COLUMN NAMES THE METRIC.
        #
        # This asked for the product and the word "Completion" on ONE LINE, and
        # they are never on one line here. Trinity Valley Community College
        # prints "Social Mirror CTV Creative Performance" as the title and
        # "Video Completion Rate" as a column header underneath it, so the
        # report was FAILED for a rate printed two lines below the name it was
        # being looked for beside - 98.69% and 98.76%, right there on page 8.
        #
        # A widget is titled after its product and the figures are inside it,
        # so the question is whether the product's OWN WIDGET carries one.
        widgets = _widgets_named(lines, low)
        got = any("completion" in body.lower() for _i, body in widgets)
        if widgets:
            spot[product] = widgets[0][0]
        if not got:
            # A tile rather than a grid - "CTV Completion Rate" all on its own
            # line - is the other shape this comes in.
            got = any(low in ln.lower() and "completion" in ln.lower()
                      for ln in lines)
        trace.append((product, "completion figures found"
                      if got else "no completion rate in the widgets naming it"))
        if not got:
            missing.append(product)
    if not missing:
        return []
    # WHERE IT SHOULD HAVE BEEN, which is the product's own widget. It used to
    # point at the first line mentioning the product at all - the Line Item
    # Performance row on page two, where a completion rate is never printed and
    # nobody would look for one.
    i = spot.get(missing[0])
    at = offsets[i] if i is not None else -1
    return [_f("completion_missing", "fail",
               f"{len(missing)} product{'s' if len(missing) > 1 else ''} with no "
               f"completion rate",
               "No completion figures for: " + ", ".join(missing) + ".",
               trace, where=_where(ctx, at, lines[i].strip()[:60] if i is not None
                                   else widget_at(text, at)))]


def _widgets_named(lines: list, low: str) -> list[tuple[int, str]]:
    """(title line, block) for every widget whose title carries this name.

    A widget's block runs to the next widget title or the next page, which is
    where its own figures stop and somebody else's start.
    """
    idx = [(l, 0) for l in lines]
    out = []
    for i, ln in enumerate(lines):
        t = ln.strip()
        if not t or low not in t.lower():
            continue
        if not WIDGET_TITLE.match(t) or _looks_like_row(t):
            continue
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if PAGE_BREAK.search(lines[j]):
                break
            if nxt and WIDGET_TITLE.match(nxt) and not _looks_like_row(nxt):
                break
            j += 1
        out.append((i, "\n".join(lines[i:j])))
    return out


# --------------------------------------- 11. store visits against their table
# The Visits page says three things about the same fact and they have to agree:
# a headline count of locations that tracked a visit, a table of those
# locations, and a Visits tile. Each is a separate TapClicks widget pulling its
# own query, so they can and do disagree.
STORE_TABLE = re.compile(r"Visits by Store Location", re.I)
LOCATIONS_LABEL = "NUMBER OF LOCATIONS THAT TRACKED A VISIT"
VISITS_LABEL = re.compile(r"^\s*Visits\s{2,}Estimated Visits", re.M)
# "CHEVROLET OF   420 Central   Bloomsburg   PA   17815   1"
STORE_ROW = re.compile(r"\s{2,}[A-Z]{2}\s{2,}\d{5}\s+([\d,]+)\s*$")
INT_ONLY = re.compile(r"^[\d,]+$")
STORE_ROW_CAP = 10


def _store_place(line: str) -> str:
    """The street address and zip out of one store row.

    THE HEADLINE COUNTS PLACES AND THE TABLE COUNTS ROWS. A store entered twice
    under two names - "Belmont Park" and "Belmont Park - custom" - is two rows
    and one place, so the two figures disagree with nothing wrong. The address
    is what tells them apart, so it is what gets compared.
    """
    cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
    if len(cells) < 5:
        return ""
    addr, zip_ = cells[-5], cells[-2]
    key = re.sub(r"[^a-z0-9 ]", " ", f"{addr} {zip_}".lower())
    return re.sub(r"\s+", " ", key).strip()


def _number_above(lines: list[str], i: int, want: int = 1) -> list[float] | None:
    """The figures printed above a tile's caption.

    These pages put the number on one line and its label three blank lines
    below, which is the only relationship between them in the text.
    """
    for n in range(i - 1, max(i - 8, -1), -1):
        t = lines[n].strip()
        if not t:
            continue
        cells = [c for c in re.split(r"\s{2,}", t) if c]
        if cells and all(INT_ONLY.match(c) for c in cells) and len(cells) >= want:
            try:
                return [float(c.replace(",", "")) for c in cells]
            except ValueError:
                return None
        return None
    return None


def store_visits(text: str) -> dict | None:
    """(locations claimed, store rows, visits claimed) off the Visits page."""
    m = STORE_TABLE.search(text)
    if not m:
        return None
    lines = text.split("\n")
    # The whole visits block, from the store table to the next page header.
    start = text.count("\n", 0, m.start())
    end = start
    for n in range(start, min(start + 80, len(lines))):
        if PAGE_HEADER.match(lines[n]) and n > start:
            break
        end = n

    rows, places = [], []
    for n in range(start, end + 1):
        hit = STORE_ROW.search(lines[n])
        if hit:
            try:
                rows.append(float(hit.group(1).replace(",", "")))
            except ValueError:
                continue
            places.append(_store_place(lines[n]))

    locations = visits = None
    for n, line in enumerate(lines):
        if LOCATIONS_LABEL in line and abs(n - start) < 40:
            got = _number_above(lines, n)
            if got:
                locations = got[0]
        if VISITS_LABEL.match(line) and abs(n - start) < 60:
            got = _number_above(lines, n, want=1)
            if got:
                visits = got[0]

    # The note can print ABOVE the table's title as well as inside it -
    # Fiesta Auto Insurance's sits on the line over "Visits by Store Location".
    clipped = "Grid contains more rows" in "\n".join(lines[max(0, start - 4):end + 1])
    # THE TABLE STOPS AT TEN ROWS, NOTE OR NO NOTE. The widget's row cap is
    # ten, and the "Grid contains more rows" line does not always print -
    # Circle K (7409, Nov 2026) listed its top 10 stores (1,657 visits) under
    # a headline of 77 locations and 1,836 visits with no note anywhere on the
    # page. Ten rows under a larger location count is that cap, not a mismatch.
    if (not clipped and len(rows) == STORE_ROW_CAP and locations is not None
            and locations > STORE_ROW_CAP):
        clipped = True
    return {"locations": locations, "rows": rows, "visits": visits,
            "clipped": clipped, "places": places,
            # A row whose address would not parse is counted on its own rather
            # than folded in with every other one that would not parse.
            "addresses": (len(set(places)) if places and all(places)
                          else len(rows))}


def check_store_visits(ctx) -> list[dict]:
    """The store visit figures have to agree with the table beneath them."""
    text = ctx.get("text") or ""
    got = store_visits(text)
    if not got or got["clipped"] or not got["rows"]:
        return []
    at = STORE_TABLE.search(text)
    spot = _where(ctx, at.start() if at else -1, "Store Visits")

    out = []
    trace = [("Locations that tracked a visit", f"{got['locations']:,.0f}"
              if got["locations"] is not None else "not printed"),
             ("Rows in the store table", f"{len(got['rows'])}"),
             ("Visits", f"{got['visits']:,.0f}"
              if got["visits"] is not None else "not printed"),
             ("Visits in the store table", f"{sum(got['rows']):,.0f}"),
             ("Separate addresses in the table", f"{got['addresses']}"),
             ("Store rows", ", ".join(f"{v:,.0f}" for v in got["rows"][:10]))]

    if (got["locations"] is not None
            and int(got["locations"]) != got["addresses"]):
        dupes = len(got["rows"]) - got["addresses"]
        note = (f" The table has {len(got['rows'])} rows, {dupes} of them a "
                f"repeat of an address already in it." if dupes else "")
        out.append(_f("store_locations_mismatch", "fail",
                      "Store location count does not match the table",
                      f"The report says {got['locations']:,.0f} location"
                      f"{'s' if got['locations'] != 1 else ''} tracked a visit, "
                      f"and lists {got['addresses']} address"
                      f"{'es' if got['addresses'] != 1 else ''}.{note} The table "
                      f"is not clipped, so they are counting different things.",
                      trace, where=spot))

    if got["visits"] is not None and abs(sum(got["rows"]) - got["visits"]) > 0.5:
        out.append(_f("store_visits_mismatch", "fail",
                      "Visits do not match the store table",
                      f"The Visits figure is {got['visits']:,.0f} and the store "
                      f"table adds up to {sum(got['rows']):,.0f} "
                      f"({sum(got['rows']) - got['visits']:+,.0f}). The table is "
                      f"not clipped, so every visit should be in it.", trace,
                      where=spot))
    return out


# ------------------------------- a preview that is not the kind of ad it is on
# WHAT A SOCIAL MIRROR CREATIVE LOOKS LIKE, which is the half the name cannot
# tell you. Social Mirror renders one creative into a social feed, so its
# artwork is a square, a feed image or a story - 1080x1080, 1200x628,
# 1080x1920. What turns up instead, often, is a display build: a leaderboard or
# a banner, sitting in the Social Mirror grid with a preview that is plainly a
# display ad rendered at a shape no social feed uses.
#
# The naming rule catches the ones whose file name still carries the size. This
# catches the picture, which is the thing being read, and it is a different
# finding: one is a name to fix, this is the wrong creative on the report.
#
# ONLY THE WIDE SHAPES ARE SAFE TO CALL. The widest social creative is the
# 1200x628 feed image at 1.91:1; a leaderboard is 8:1, a banner 6.4:1, a
# billboard 3.9:1. There is a clean gap between those and nothing to argue
# about. The tall display sizes are NOT here on purpose - a 300x600 half page
# is 0.5:1 and a story is 0.5625:1, and no threshold separates those two
# without being wrong about somebody's story every month.
BANNER_RATIO = 2.4
# Below this it is an icon, a play button or a rating star, not a preview.
MIN_PREVIEW_PX = 120


def page_images(path) -> dict:
    """{page number: [(width, height)]} for the pictures on each page.

    TEMPLATE CHROME IS DROPPED, and it is dropped by being reused rather than
    by being recognized. The partner's logo is one PDF object drawn on all
    eleven pages, and every station's is a different shape - a wide wordmark
    reads as a leaderboard to anything measuring width over height. An object
    that appears on more than one page is furniture; a creative preview appears
    once.

    Best effort: no poppler, an unreadable file, an odd listing - all of them
    mean no pictures rather than a broken check.
    """
    from .. import proc as _proc

    try:
        from .pdfcache import text as _cached
        listing = _cached(path, "imglist", lambda: _proc.run(
            ["pdfimages", "-list", str(path)], capture_output=True, text=True,
            timeout=60).stdout or "")
    except Exception:                                            # noqa: BLE001
        return {}
    rows = []
    for line in listing.splitlines():
        bits = line.split()
        # page num type width height ... object_id ...
        if len(bits) < 11 or bits[2] != "image":
            continue
        try:
            page, w, h, obj = int(bits[0]), int(bits[3]), int(bits[4]), bits[10]
        except ValueError:
            continue
        rows.append((page, w, h, obj))
    seen: dict = {}
    for page, _w, _h, obj in rows:
        seen.setdefault(obj, set()).add(page)
    got: dict = {}
    for page, w, h, obj in rows:
        if len(seen.get(obj) or ()) > 1:
            continue
        got.setdefault(page, []).append((w, h))
    return got


def check_creative_shape(ctx) -> list[dict]:
    """A Social Mirror preview that is a display banner."""
    pages = ctx.get("page_text") or []
    path = ctx.get("path")
    if not pages or not path:
        return []
    pics = page_images(path)
    if not pics:
        return []
    bad, first = [], None
    for i, text in enumerate(pages, start=1):
        if not SOCIAL_MIRROR_GRID.search(text):
            continue
        shots = [(w, h) for w, h in (pics.get(i) or [])
                 if w >= MIN_PREVIEW_PX and h > 0]
        wide = [(w, h) for w, h in shots if w / h >= BANNER_RATIO]
        if not wide:
            continue
        # ONE PICTURE PER ROW, OR NOTHING IS SAID.
        #
        # pdfimages lists a page's pictures in the order they are drawn, which
        # is the order of the rows - while the previews are the only pictures
        # on the page. They are not: Social Mirror Ad Screenshots sits under
        # the grid on the same page, and its screenshot strip is 2205x464,
        # which is a banner shape by any measure. Midwest Technical Institute
        # was failed for it, with three perfectly good square previews above.
        #
        # So the count has to line up before anything is called. Where it does
        # not, this page has pictures that are not previews on it and there is
        # no telling which is which - which is a check that stays quiet rather
        # than one that guesses.
        names = [n for _t, n, _at in creative_rows(text)]
        if len(names) != len(shots):
            continue
        pairs = dict(zip(shots, names))
        bad += [pairs[s] for s in wide if s in pairs]
        if first is None and wide:
            first = i
    if not bad:
        return []
    return [_f("creative_shape", "fail",
               f"{len(bad)} Social Mirror preview"
               f"{'s' if len(bad) > 1 else ''} {'are' if len(bad) > 1 else 'is'}"
               f" a display banner",
               _sample(bad),
               where=f"p{first}" if first else "")]
