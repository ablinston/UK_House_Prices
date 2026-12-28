"""The generated pages in web/house-prices, checked as published files.

Step 08 writes 43 pages from the same web/data the map reads, and they are
committed and deployed exactly as written - there is no renderer between the
generator and the visitor to catch a mistake on the way. What can go wrong is
quiet rather than loud: a page whose figures no longer agree with the tool it
links into, a link to an area that was renamed out from under it, a chart whose
path came out empty because a series was missing. None of that raises anything
in step 08; all of it is visible here.

These run against the files rather than by re-running the generator, for the
same reason the rest of the suite reads web/data: what matters before a push is
whether the payload is sound, not whether the code that wrote it still runs.
"""

import json
import re

import numpy as np
import pytest

from conftest import ROOT

PAGES = ROOT / 'web' / 'house-prices'
SITEMAP = ROOT / 'web' / 'sitemap.xml'
HOMEPAGE = ROOT / 'web' / 'index.html'
PAGE_MAP = ROOT / 'web' / 'data' / 'pages.json'
SITE = 'https://realhouseprices.uk'

# Google truncates a title around 60 characters and a description around 160.
# Past those the tail is dropped from the result, which is only a problem when
# the part that matters was in it - hence a ceiling rather than a target.
MAX_TITLE = 62
MAX_DESCRIPTION = 165

# A price that has drifted from the exported matrix means the page and the map
# are telling a visitor two different things. Rounding to the pound is the only
# difference either should ever have.
PRICE_TOLERANCE = 1.0

# The four ranking pages share the directory with the area pages and nothing
# else about their shape: no chart, no entry in pages.json, no area behind the
# slug. The checks that are about an area's own page run on 'area_pages'; the
# ones about any page at all - a title, a canonical, the licence - run on
# 'pages' and take the rankings in with everything else.
RANKINGS = {'cheapest', 'most-expensive', 'rising-fastest', 'falling-most', 'furthest-below-peak'}
RANK_WINDOW = 60          # months, as in step 08
MAPS = PAGES / 'maps'


def _read(path):
    return path.read_text(encoding = 'utf-8')


@pytest.fixture(scope = 'session')
def pages():
    if not PAGES.exists():
        pytest.skip('web/house-prices is absent - run step 08')
    found = {p.parent.name if p.parent != PAGES else '': _read(p)
             for p in PAGES.glob('**/index.html')}
    assert found, 'no pages found in web/house-prices'
    return found


@pytest.fixture(scope = 'session')
def area_pages(pages):
    return {slug: html for slug, html in pages.items() if slug not in RANKINGS}


@pytest.fixture(scope = 'session')
def ranking_pages(pages):
    found = {slug: html for slug, html in pages.items() if slug in RANKINGS}
    if not found:
        pytest.skip('no ranking pages in web/house-prices - run step 08')
    return found


@pytest.fixture(scope = 'session')
def sitemap_urls():
    if not SITEMAP.exists():
        pytest.skip('web/sitemap.xml is absent - run step 08')
    return re.findall(r'<loc>([^<]+)</loc>', _read(SITEMAP))


####################
# Shape


def test_every_page_has_exactly_one_h1(pages):
    """A page with two h1s has no top level, and one with none has no subject.

    The homepage went without one for its whole life, which is what kept it
    from ranking for anything at all - not a mistake worth repeating 43 times.
    """
    wrong = {slug: len(re.findall(r'<h1[ >]', html))
             for slug, html in pages.items()
             if len(re.findall(r'<h1[ >]', html)) != 1}
    assert not wrong, f'pages without exactly one h1: {wrong}'


def test_every_page_has_a_title_and_description(pages):
    missing = [slug for slug, html in pages.items()
               if not re.search(r'<title>.+?</title>', html, re.S)
               or not re.search(r'<meta name="description" content=".+?">', html, re.S)]
    assert not missing, f'pages missing a title or description: {missing}'


def test_titles_and_descriptions_fit_the_result(pages):
    """Long enough to be dropped mid-phrase is long enough to be worth seeing."""
    long_titles, long_descriptions = [], []
    for slug, html in pages.items():
        title = re.search(r'<title>(.*?)</title>', html, re.S).group(1)
        desc = re.search(r'<meta name="description" content="(.*?)">', html, re.S).group(1)
        if len(title) > MAX_TITLE:
            long_titles.append((slug, len(title)))
        if len(' '.join(desc.split())) > MAX_DESCRIPTION:
            long_descriptions.append((slug, len(desc)))
    assert not long_titles, f'titles past {MAX_TITLE} characters: {long_titles}'
    assert not long_descriptions, (
        f'descriptions past {MAX_DESCRIPTION} characters: {long_descriptions}')


def test_every_page_is_its_own_canonical(pages):
    """A canonical pointing anywhere but at the page itself hands the ranking
    to whatever it points at, which is the one way to make 43 pages count as
    one."""
    wrong = []
    for slug, html in pages.items():
        canonical = re.search(r'<link rel="canonical" href="([^"]+)">', html)
        expected = f'{SITE}/house-prices/' + (f'{slug}/' if slug else '')
        if not canonical or canonical.group(1) != expected:
            wrong.append((slug, canonical.group(1) if canonical else None))
    assert not wrong, f'pages whose canonical is not their own URL: {wrong}'


def test_no_chart_came_out_empty(area_pages):
    """An area with no series draws a path with no 'd', which renders as a
    blank box rather than as an error - invisible unless it is looked for."""
    empty = [slug for slug, html in area_pages.items()
             if 'pg-real' in html and re.search(r'class="pg-real" d=""', html)]
    assert not empty, f'pages with an empty chart: {empty}'

    missing = [slug for slug, html in area_pages.items() if 'pg-real' not in html]
    assert not missing, f'pages with no chart at all: {missing}'


def test_the_licence_notice_travels_onto_every_page(pages):
    """OGL v3.0 requires attribution wherever the data is shown, and these
    pages are where most people will meet it rather than the homepage."""
    bare = [slug for slug, html in pages.items()
            if 'Open Government Licence' not in html
            or 'HM Land Registry' not in html]
    assert not bare, f'pages without the licence notice: {bare}'


####################
# Agreement with the data the map reads


def test_the_headline_price_matches_the_exported_matrix(pages, meta, prices):
    """The page and the map have to quote the same number.

    A visitor who reads a price here, clicks through to the map and sees a
    different one has been told a lie by one of the two, with nothing on either
    to say which. Both come from web/data, so they can only differ if step 08
    has drifted from what it decodes.
    """
    by_slug = {}
    for i, area in enumerate(meta['areas']):
        slug = re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-')
        by_slug.setdefault(slug, i)
        if area['c'] == 'K02000001':
            by_slug[''] = i          # the index page is the UK's own page

    checked, wrong = 0, []
    for slug, html in pages.items():
        if slug not in by_slug:
            continue
        area = by_slug[slug]
        shown = re.search(r'<span class="pg-stat-value">£([\d,]+)</span>', html)
        if not shown:
            continue
        expected = prices[0][area][-1]
        if not np.isfinite(expected):
            continue
        checked += 1
        if abs(float(shown.group(1).replace(',', '')) - expected) > PRICE_TOLERANCE:
            wrong.append((slug, shown.group(1), round(expected)))

    assert checked, 'no page headline could be matched to an area'
    assert not wrong, f'pages quoting a price the matrix disagrees with: {wrong}'


def test_every_area_without_a_boundary_has_a_page(pages, meta):
    """The series that have no polygon are exactly the ones the map cannot
    show, so a page is the only way anyone reaches them."""
    slugs = set(pages)
    missing = []
    for area in meta['areas'][meta['geoAreas']:]:
        if area['c'] == 'K02000001':
            continue                  # the UK lives on the index page
        slug = re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-')
        if slug not in slugs:
            missing.append(area['n'])
    assert not missing, f'areas without a page: {missing}'


####################
# Links


def test_internal_links_point_at_something(pages):
    """A link to a page that was renamed away is a dead end a crawler follows
    once and a visitor follows never again."""
    dead = []
    for slug, html in pages.items():
        for href in re.findall(r'href="(/house-prices/[^"]*)"', html):
            target = href.strip('/').split('/')
            name = target[1] if len(target) > 1 else ''
            if name and not (PAGES / name / 'index.html').exists():
                dead.append((slug, href))
    assert not dead, f'links with no page behind them: {dead[:8]}'


def test_every_page_links_back_to_the_index(pages):
    orphans = [slug for slug, html in pages.items()
               if slug and 'href="/house-prices/"' not in html]
    assert not orphans, f'pages with no way back to the index: {orphans}'


def test_the_index_links_to_every_page(pages):
    index = pages.get('')
    assert index is not None, 'no index page in web/house-prices'
    linked = set(re.findall(r'href="/house-prices/([^/"]+)/"', index))
    unlinked = sorted(slug for slug in pages if slug and slug not in linked)
    assert not unlinked, f'pages the index does not link to: {unlinked}'


def test_the_map_links_carry_a_code_the_data_knows(pages, meta):
    """The deep link is by ONS code rather than by name, because names collide
    - the West Midlands is both a region and a county. A code the export has
    never heard of silently drops the visitor on the default area instead."""
    codes = {area['c'] for area in meta['areas']}
    unknown = []
    for slug, html in pages.items():
        for code in re.findall(r'href="/\?area=([^"]+)"', html):
            if code not in codes:
                unknown.append((slug, code))
    assert not unknown, f'map links with a code the data does not have: {unknown}'


####################
# The sitemap


def test_the_sitemap_lists_every_page_and_nothing_else(pages, sitemap_urls):
    """A sitemap that names a page which does not exist teaches a crawler to
    trust it less; one that leaves a page out is the reason it never gets
    found."""
    listed = {url for url in sitemap_urls if '/house-prices/' in url}
    expected = {f'{SITE}/house-prices/' + (f'{slug}/' if slug else '')
                for slug in pages}
    assert listed == expected, (
        f'missing from the sitemap: {sorted(expected - listed)[:5]}; '
        f'listed but absent: {sorted(listed - expected)[:5]}')


def test_the_sitemap_includes_the_homepage(sitemap_urls):
    assert f'{SITE}/' in sitemap_urls, 'the homepage is not in the sitemap'


def test_the_sitemap_dates_match_the_export(sitemap_urls, meta):
    """lastmod is generated from meta.generated for exactly this reason: a date
    that stops matching the data is one a crawler stops believing."""
    dates = set(re.findall(r'<lastmod>([^<]+)</lastmod>', _read(SITEMAP)))
    assert dates == {meta['generated']}, (
        f'sitemap dates {sorted(dates)} against export {meta["generated"]}')


####################
# The way in from the rest of the site


def test_the_homepage_links_to_the_area_pages():
    """Without this the 43 pages are orphans.

    A sitemap tells a crawler a page exists; a link tells it the page matters,
    and only the link passes any authority to it. Pages that are listed and
    never linked get crawled, indexed and then left at the bottom - which is
    the whole of the difference between publishing them and ranking them.

    It has to be in the markup rather than built by JavaScript, which is why
    this reads index.html rather than anything the app renders at runtime.
    """
    html = HOMEPAGE.read_text(encoding = 'utf-8')
    assert 'href="/house-prices/"' in html, (
        'index.html has no static link to /house-prices/ - the area pages are '
        'reachable only from the sitemap')


def test_the_page_map_matches_the_pages_on_disk(area_pages):
    """The app reads this to decide whether to offer a link through.

    An entry with no page behind it is a 404 handed to a reader who trusted the
    button; a page with no entry is a page the tool never offers at all.
    """
    if not PAGE_MAP.exists():
        pytest.skip('web/data/pages.json is absent - run step 08')

    mapping = json.loads(PAGE_MAP.read_text(encoding = 'utf-8'))

    dead = {code: url for code, url in mapping.items()
            if url.strip('/').split('/')[-1] != 'house-prices'
            and url.strip('/').split('/')[-1] not in area_pages}
    assert not dead, f'page map entries with no page behind them: {dead}'

    linked = {url.strip('/').split('/')[-1] for url in mapping.values()}
    unoffered = sorted(slug for slug in area_pages
                       if slug and slug not in linked)
    assert not unoffered, f'pages the app is never told about: {unoffered}'


def test_the_page_map_only_names_areas_the_data_has(meta):
    if not PAGE_MAP.exists():
        pytest.skip('web/data/pages.json is absent - run step 08')

    mapping = json.loads(PAGE_MAP.read_text(encoding = 'utf-8'))
    codes = {area['c'] for area in meta['areas']}
    unknown = sorted(set(mapping) - codes)
    assert not unknown, f'page map names areas the export does not have: {unknown}'


def test_every_page_links_to_the_hub_in_its_markup(pages):
    """Every page carries the nav link, so the hub is one hop from anywhere."""
    missing = [slug or '(index)' for slug, html in pages.items()
               if 'href="/house-prices/"' not in html]
    assert not missing, f'pages with no link to the hub: {missing}'


def test_the_peak_each_page_quotes_is_its_own(pages, meta, prices):
    """A page that names a peak has to name the month its own series peaked.

    An earlier version quoted September 2007 on every page, borrowed from the
    national story. Only three of the forty-three peak that month in real terms
    - Surrey peaks in 2016, the South East in 2021, Greater Manchester in 2022 -
    so forty pages asserted something the chart directly above them contradicted.
    Wrong on the one claim the whole site trades on, and invisible without this.
    """
    cpi = np.array(meta['cpi'], dtype = float)
    start_year, start_month = (int(v) for v in meta['months']['start'].split('-'))
    months = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
              'August', 'September', 'October', 'November', 'December']

    def label(i):
        total = start_year * 12 + (start_month - 1) + i
        return f'{months[total % 12]} {total // 12}'

    by_slug = {}
    for i, area in enumerate(meta['areas']):
        slug = re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-')
        by_slug.setdefault(slug, i)
        if area['c'] == 'K02000001':
            by_slug[''] = i          # the index page is the UK's own page

    checked, wrong = 0, []
    for slug, html in pages.items():
        if slug not in by_slug:
            continue
        area = by_slug[slug]
        # Each housing type states its own peak, so each one is checked
        for block in re.findall(r'data-type="(\d+)"[^>]*>(.*?)'
                                r'(?=<div class="pg-type"|\Z)', html, re.S):
            t, body = int(block[0]), block[1]
            shown = re.search(r'Below its ([A-Z][a-z]+ \d{4}) peak', body)
            if not shown:
                continue
            series = prices[t][area] / (cpi / cpi[-1])
            if np.all(np.isnan(series)):
                continue
            checked += 1
            expected = label(int(np.nanargmax(series)))
            if shown.group(1) != expected:
                wrong.append((slug, t, shown.group(1), expected))

    assert checked, 'no page states a peak month - has the tile been removed?'
    assert not wrong, f'pages naming a peak that is not their own: {wrong}'


def test_every_page_has_a_working_type_picker(pages, meta):
    """The dropdown switches between blocks that are already in the markup.

    Which means three things have to hold together: an option per housing type,
    a block per housing type wherever the page shows a figure, and exactly one
    of each set on show. A missing block leaves the page blank when that type is
    picked; a second unhidden one stacks two readings on top of each other.
    """
    types = len(meta['types'])
    broken = []
    for slug, html in pages.items():
        options = len(re.findall(r'<option value="\d+">', html))
        blocks = re.findall(r'<div class="pg-type" data-type="(\d+)"( hidden)?>', html)
        shown = [t for t, hidden in blocks if not hidden]
        counts = {t for t, _ in blocks}

        if options != types:
            broken.append((slug, f'{options} options for {types} types'))
        elif counts != set(str(t) for t in range(types)):
            broken.append((slug, f'blocks cover {sorted(counts)}'))
        elif len(blocks) % types:
            broken.append((slug, f'{len(blocks)} blocks is not a multiple of {types}'))
        elif set(shown) != {'0'} or len(shown) != len(blocks) // types:
            broken.append((slug, f'visible blocks: {shown}'))

    assert not broken, f'pages with a broken type picker: {broken[:5]}'


def test_the_hidden_blocks_are_actually_hidden():
    """The blocks sit on grids and flex rows, and a display rule on an element
    beats the browser's own [hidden] default. Without this one line every page
    shows all five housing types stacked on top of each other."""
    css = (ROOT / 'web' / 'css' / 'style.css').read_text(encoding = 'utf-8')
    assert re.search(r'\[hidden\]\s*{[^}]*display:\s*none\s*!important', css), (
        'style.css has no [hidden] { display: none !important } rule')


def test_no_page_claims_history_it_does_not_have(pages, meta, prices):
    """The open-ended column has to start where the series actually starts.

    Northern Ireland, Scotland and the UK publish an overall index back to 1995
    but no breakdown by property type until 2004 or 2005. Reading that column
    off the start of the axis regardless produced 'Since 1995, from January
    1995' above two dashes - a page that looks broken rather than one saying
    the data was never collected.
    """
    by_slug = {}
    for i, area in enumerate(meta['areas']):
        slug = re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-')
        by_slug.setdefault(slug, i)
        if area['c'] == 'K02000001':
            by_slug[''] = i          # the index page is the UK's own page

    start_year, start_month = (int(v) for v in meta['months']['start'].split('-'))

    checked, wrong, blank = 0, [], []
    for slug, html in pages.items():
        if slug not in by_slug:
            continue
        area = by_slug[slug]
        for t, body in re.findall(r'data-type="(\d+)"[^>]*>(.*?)'
                                  r'(?=<div class="pg-type"|\Z)', html, re.S):
            t = int(t)
            claimed = re.search(r'<th scope="col"[^>]*>Since (\d{4})', body)
            if not claimed:
                continue

            observed = np.flatnonzero(np.isfinite(prices[t][area]))
            if not observed.size:
                continue
            total = start_year * 12 + (start_month - 1) + int(observed[0])
            checked += 1
            if claimed.group(1) != str(total // 12):
                wrong.append((slug, t, claimed.group(1), total // 12))

            # A column that survived the filter has to carry figures, not dashes
            table = re.search(r'<table class="pg-table pg-wide">.*?</table>', body, re.S)
            if table and re.search(r'<td class="pg-num[^"]*">-</td>', table.group(0)):
                blank.append((slug, t))

    assert checked, 'no page carries an open-ended column'
    assert not wrong, f'pages claiming history before their data starts: {wrong}'
    assert not blank, f'pages with an empty cell in the change table: {blank[:5]}'


####################
# What a data refresh can break


def _month_labels(meta):
    year, month = (int(v) for v in meta['months']['start'].split('-'))
    names = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
             'August', 'September', 'October', 'November', 'December']
    out = []
    for i in range(meta['months']['count']):
        total = year * 12 + (month - 1) + i
        out.append(f'{names[total % 12]} {total // 12}')
    return out


def test_the_pages_are_as_fresh_as_the_data(pages, meta):
    """Step 08 has to have run after step 06, and this is what says so.

    The likeliest way this payload goes wrong is the most ordinary one: someone
    regenerates web/data on its own - the README documents running step 06 by
    itself - and the pages keep quoting last month while the map shows this
    month. Nothing else here compares the two, and a visitor would only notice
    by reading a date.
    """
    latest = _month_labels(meta)[-1]
    stale = []
    for slug, html in pages.items():
        for said in set(re.findall(r'as of ([A-Z][a-z]+ \d{4})', html)):
            if said != latest:
                stale.append((slug or '(index)', said))
        for said in set(re.findall(r'Figures updated ([A-Z][a-z]+ \d{4})', html)):
            if said != latest:
                stale.append((slug or '(index)', said))
    assert not stale, (
        f'pages quoting a month other than {latest} - run step 08: {stale[:5]}')


def test_the_structured_data_parses_on_every_page(pages):
    """A malformed block is not an error anyone sees: the browser ignores it,
    the page looks perfect, and the breadcrumb simply never appears in a result.
    The one way it shows up is a parser being pointed at it."""
    broken = []
    for slug, html in pages.items():
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                html, re.S):
            try:
                parsed = json.loads(block)
            except json.JSONDecodeError as error:
                broken.append((slug or '(index)', str(error)[:60]))
                continue
            if not parsed.get('itemListElement'):
                broken.append((slug or '(index)', 'breadcrumb has no items'))
    assert not broken, f'pages with unparseable structured data: {broken[:5]}'


def test_no_page_leaks_a_failed_calculation(pages):
    """NaN reaches a page as the word 'nan', not as a blank or an error.

    Every figure here is a ratio of two numbers that can each be missing, and a
    missing one is meant to be caught and turned into a dash. Where it is not,
    the page reads 'nan%' or 'Â£None' in the middle of a sentence - which looks
    like the whole site is broken, and is invisible to every other check.
    """
    smells = re.compile(r'\bnan\b|\binf\b|\bNone\b|\bundefined\b|Â£-?nan',
                        re.IGNORECASE)
    leaking = []
    for slug, html in pages.items():
        # The visible text only - class names and scripts are not prose
        text = re.sub(r'<script.*?</script>', '', html, flags = re.S)
        text = re.sub(r'<[^>]+>', ' ', text)
        for hit in set(smells.findall(text)):
            leaking.append((slug or '(index)', hit))
    assert not leaking, f'pages showing a failed calculation: {leaking[:8]}'


def test_the_change_table_agrees_with_the_data(pages, meta, prices):
    """The substance of the page, recomputed.

    Only the headline price was ever checked against the export. Everything a
    reader actually compares - the real and cash change over each window - came
    from the same helper and was taken on trust, so a fault in the deflation or
    in the window arithmetic would leave the headline right and every figure
    under it wrong.
    """
    cpi = np.array(meta['cpi'], dtype = float)
    labels = _month_labels(meta)
    by_slug = {}
    for i, area in enumerate(meta['areas']):
        slug = re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-')
        by_slug.setdefault(slug, i)
        if area['c'] == 'K02000001':
            by_slug[''] = i

    checked, wrong = 0, []
    for slug, html in pages.items():
        if slug not in by_slug:
            continue
        area = by_slug[slug]
        for t, body in re.findall(r'data-type="(\d+)"[^>]*>(.*?)'
                                  r'(?=<div class="pg-type"|\Z)', html, re.S):
            t = int(t)
            table = re.search(r'<table class="pg-table pg-wide">(.*?)</table>',
                              body, re.S)
            if not table:
                continue

            froms = re.findall(r'<span class="pg-from">from ([^<]+)</span>', table.group(1))
            rows = re.findall(r'<th scope="row">In (real|cash) terms</th>(.*?)</tr>',
                              table.group(1), re.S)
            if len(rows) != 2:
                wrong.append((slug, t, 'table is not two rows'))
                continue

            cash_series = prices[t][area]
            real_series = cash_series / (cpi / cpi[-1])

            for measure, cells in rows:
                values = re.findall(r'>([+-][\d.]+)%</td>', cells)
                if len(values) != len(froms):
                    wrong.append((slug, t, f'{measure}: {len(values)} cells for '
                                           f'{len(froms)} columns'))
                    continue
                series = real_series if measure == 'real' else cash_series
                for shown, frm in zip(values, froms):
                    i = labels.index(frm)
                    expected = (series[-1] / series[i] - 1) * 100
                    checked += 1
                    if abs(float(shown) - expected) > 0.06:
                        wrong.append((slug, t, measure, frm, shown,
                                      round(float(expected), 1)))

    assert checked > 500, f'only {checked} cells checked - has the table changed shape?'
    assert not wrong, f'change table cells the data disagrees with: {wrong[:5]}'


def test_no_chart_line_escapes_its_box(pages):
    """A scaling fault draws the line outside the viewBox, where it is simply
    clipped - the chart still renders, still looks like a chart, and is missing
    whichever part of the history went over the edge."""
    escaped = []
    for slug, html in pages.items():
        for box, paths in re.findall(r'viewBox="0 0 (\d+ \d+)"(.*?)</svg>', html, re.S):
            width, height = (int(v) for v in box.split())
            for d in re.findall(r'class="pg-(?:real|nominal)" d="([^"]*)"', paths):
                for point in re.findall(r'(-?[\d.]+),(-?[\d.]+)', d):
                    x, y = float(point[0]), float(point[1])
                    if not (0 <= x <= width and 0 <= y <= height):
                        escaped.append((slug or '(index)', round(x), round(y)))
                        break
    assert not escaped, f'chart lines drawn outside the viewBox: {escaped[:5]}'


def test_every_page_has_its_own_title_and_description(pages):
    """Two pages sharing a title is two pages competing for one result, and
    Google picking whichever it prefers - usually not the one you wanted."""
    titles, descriptions = {}, {}
    for slug, html in pages.items():
        title = re.search(r'<title>(.*?)</title>', html, re.S).group(1)
        desc = re.search(r'<meta name="description" content="(.*?)">', html, re.S).group(1)
        titles.setdefault(title, []).append(slug or '(index)')
        descriptions.setdefault(' '.join(desc.split()), []).append(slug or '(index)')

    shared_titles = {k: v for k, v in titles.items() if len(v) > 1}
    shared_descs = {k: v for k, v in descriptions.items() if len(v) > 1}
    assert not shared_titles, f'pages sharing a title: {shared_titles}'
    assert not shared_descs, f'pages sharing a description: {shared_descs}'


def test_no_page_is_left_over_from_a_renamed_area(area_pages, meta):
    """Step 08 clears these, and this is what notices if it stops.

    A reorganisation renames areas, and nothing would overwrite the old page -
    it would sit in the tree and deploy for ever, frozen at the figures of the
    month the name changed, with no way of ever being corrected.
    """
    expected = set()
    for area in meta['areas'][meta['geoAreas']:]:
        if area['c'] == 'K02000001':
            continue
        expected.add(re.sub(r'[^a-z0-9]+', '-', area['n'].lower()).strip('-'))

    orphans = sorted(slug for slug in area_pages if slug and slug not in expected)
    assert not orphans, f'pages for areas that are no longer in the data: {orphans}'


def test_the_page_says_counties_not_county(pages):
    """Plurals agree with the number beside them.

    'Other county' and 'Ranked 27 of 29 county' went out on every county and
    country page, in two places each, because the rule had been written as 'a
    word ending in y takes no suffix'. It is visible, it is on a third of the
    site, and it sits exactly where the page is claiming to be authoritative.
    """
    wrong = []
    for slug, html in pages.items():
        heading = re.search(r'<h2>Other ([a-z]+)</h2>', html)
        siblings = len(re.findall(r'<ul class="pg-siblings">(.*?)</ul>', html, re.S))
        if heading and siblings:
            listed = len(re.findall(r'<li><a href="/house-prices/',
                                    re.search(r'<ul class="pg-siblings">(.*?)</ul>',
                                              html, re.S).group(1)))
            if listed > 1 and not heading.group(1).endswith('s'):
                wrong.append((slug, f'"Other {heading.group(1)}" for {listed}'))

        rank = re.search(r'Ranked <b>\d+ of (\d+)</b> ([a-z]+)', html)
        if rank and int(rank.group(1)) > 1 and not rank.group(2).endswith('s'):
            wrong.append((slug, f'"{rank.group(1)} {rank.group(2)}"'))

    assert not wrong, f'pages with a singular where a plural belongs: {wrong[:6]}'


####################
# The ranking pages

def test_every_ranking_page_has_its_map_on_disk(ranking_pages):
    """The map is an image the page points at, so a missing or broken file is a
    blank space where the map should be and no error anywhere."""
    missing, broken = [], []
    for slug, html in ranking_pages.items():
        for src in re.findall(r'<img src="/house-prices/maps/([^"]+)"', html):
            path = MAPS / src
            if not path.exists():
                missing.append((slug, src))
                continue
            svg = _read(path)
            if svg.count('<path ') < 300 or '@media (prefers-color-scheme: dark)' not in svg:
                broken.append((slug, src))
    assert not missing, f'maps the pages point at that are not on disk: {missing}'
    assert not broken, f'maps with too few areas or only one theme: {broken}'


def test_the_ranking_tops_are_the_extremes_in_the_data(ranking_pages, meta, prices):
    """Whoever is first on each list has to be first in the matrix.

    The order is the whole page. A ranking that put the second cheapest area at
    the top would read exactly like one that had it right, so the top row of
    the overall list is recomputed here from the export - the price for the two
    price pages, the five-year real change for the two movement pages.
    """
    cpi = np.array(meta['cpi'], dtype = float)
    lads = meta['geoAreas']
    latest = prices[0][:lads, -1]
    real = prices[0][:lads] / cpi[None, :]
    five = (real[:, -1] / real[:, -1 - RANK_WINDOW] - 1) * 100

    def top_row(html):
        block = re.search(r'<div class="pg-type" data-type="0">(.*?)</div>', html, re.S).group(1)
        row = re.search(r'<td class="pg-rank-n">1</td><th scope="row"><a href="[^"]*">([^<]+)</a></th>'
                        r'<td class="pg-num[^"]*">([^<]+)</td>', block)
        return row.group(1), row.group(2)

    names = [a['n'] for a in meta['areas'][:lads]]
    below = _below_peak(real)
    expected = {'cheapest': names[int(np.nanargmin(latest))],
                'most-expensive': names[int(np.nanargmax(latest))],
                'rising-fastest': names[int(np.nanargmax(five))],
                'falling-most': names[int(np.nanargmin(five))],
                'furthest-below-peak': names[int(np.nanargmin(below))]}

    wrong = []
    for slug, html in ranking_pages.items():
        name, value = top_row(html)
        if name != expected[slug]:
            wrong.append((slug, name, expected[slug]))
    assert not wrong, f'ranking pages whose first row is not the extreme in the data: {wrong}'


def test_the_ranking_lists_are_in_order(ranking_pages):
    """Each table's first column has to run one way, whichever way that is:
    a list that is nearly sorted is the kind of wrong nobody notices."""
    disordered = []
    for slug, html in ranking_pages.items():
        for table in re.findall(r'<table class="pg-table pg-ranking">(.*?)</table>', html, re.S):
            values = []
            for cell in re.findall(r'</th><td class="pg-num[^"]*">([^<]+)</td>', table):
                text = cell.replace('£', '').replace(',', '').replace('%', '').replace('+', '')
                values.append(float(text))
            if values != sorted(values) and values != sorted(values, reverse = True):
                disordered.append(slug)
                break
    assert not disordered, f'ranking pages with a table out of order: {disordered}'


def test_the_index_and_sitemap_carry_the_rankings(pages, sitemap_urls):
    index = pages.get('')
    unlisted = sorted(slug for slug in RANKINGS
                      if f'href="/house-prices/{slug}/"' not in index)
    assert not unlisted, f'rankings the index does not link to: {unlisted}'
    absent = sorted(slug for slug in RANKINGS
                    if f'{SITE}/house-prices/{slug}/' not in sitemap_urls)
    assert not absent, f'rankings missing from the sitemap: {absent}'


# The ramp as step 08 bakes it into the map: this many colour classes, prices
# starting this far up the sequential half. Both are copied from the generator
# rather than imported, because the point is to notice if it changes.
RAMP_BINS = 32
SEQ_FLOOR = 0.15
RANK_TOP = 25
RANK_SECTION = 10

# A percentage on the page is printed to one decimal, so half a unit in the
# last place is the most the recomputed figure should ever be away from it.
PCT_TOLERANCE = 0.051


def _series(meta, prices, t):
    """Nominal and real matrices for the local authorities alone, deflated the
    way the app deflates - straight through by the CPI series."""
    lads = meta['geoAreas']
    cpi = np.array(meta['cpi'], dtype = float)
    nominal = prices[t][:lads]
    return nominal, nominal / cpi[None, :]


def _pct_change(series, back):
    with np.errstate(invalid = 'ignore', divide = 'ignore'):
        return (series[:, -1] / series[:, -1 - back] - 1) * 100


def _number(text):
    return float(text.replace('£', '').replace(',', '').replace('%', '').replace('+', ''))


def _type_block(html, t):
    """The markup for one housing type on a ranking page.

    Not a regex to the closing tag: the block holds tables in wrappers of their
    own, so 'to the first </div>' is the top of the first table and nothing
    after it. The blocks sit end to end, so each runs to the next one's
    opening tag, and the last to the call to action that follows them.
    """
    starts = [m.start() for m in re.finditer(r'<div class="pg-type" data-type="\d+"', html)]
    start = html.index(f'<div class="pg-type" data-type="{t}"')
    after = [n for n in starts if n > start]
    end = after[0] if after else html.index('<p class="pg-cta">')
    return html[start:end]


def _rank_tables(html, t):
    """Every table in one type block, as (heading, rows); a row is
    (rank, area code, [cell values]) with the cells as floats."""
    block = _type_block(html, t)
    out = []
    for heading, table in re.findall(r'<h2>([^<]+)</h2>.*?<table class="pg-table pg-ranking">(.*?)</table>',
                                     block, re.S):
        rows = []
        for rank, code, cells in re.findall(
                r'<td class="pg-rank-n">(\d+)</td><th scope="row"><a href="/\?area=([^"]+)">[^<]+</a></th>(.*?)</tr>',
                table):
            values = [_number(v) if v != '-' else np.nan
                      for v in re.findall(r'<td class="pg-num[^"]*">([^<]+)</td>', cells)]
            rows.append((int(rank), code, values))
        out.append((heading, rows))
    return out


def _below_peak(real):
    """How far each area is below its own highest month, in per cent.

    The fifth ranking is the only one measured against a month that differs
    from area to area, so there is no single window to recompute it over -
    each row's own maximum is the thing being checked.
    """
    valid = np.isfinite(real)
    peaks = np.where(valid.any(axis = 1),
                     np.nanmax(np.where(valid, real, -np.inf), axis = 1),
                     np.nan)
    return (real[:, -1] / peaks - 1) * 100


def test_every_ranking_figure_agrees_with_the_data(ranking_pages, meta, prices):
    """The whole table, recomputed - not just who is first.

    The first row being right says the sort worked. It says nothing about the
    columns beside it, which come from a different helper with its own window
    arithmetic, and a five-year column that was quietly reading a four-year one
    would leave the order intact and every number wrong.
    """
    codes = {a['c']: i for i, a in enumerate(meta['areas'][:meta['geoAreas']])}
    checked, wrong = 0, []
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            nominal, real = _series(meta, prices, t)
            if slug in ('cheapest', 'most-expensive'):
                columns = [nominal[:, -1], _pct_change(real, 60), _pct_change(real, 120)]
            elif slug == 'furthest-below-peak':
                columns = [_below_peak(real), nominal[:, -1]]
            else:
                columns = [_pct_change(real, 60), _pct_change(nominal, 60),
                           _pct_change(real, 12), _pct_change(real, 120)]
            for heading, rows in _rank_tables(html, t):
                for rank, code, values in rows:
                    area = codes[code]
                    for k, (shown, column) in enumerate(zip(values, columns)):
                        expected = column[area]
                        if not np.isfinite(expected) and not np.isfinite(shown):
                            continue
                        checked += 1
                        money_column = ((k == 0 and slug in ('cheapest', 'most-expensive'))
                                        or (k == 1 and slug == 'furthest-below-peak'))
                        tolerance = PRICE_TOLERANCE if money_column else PCT_TOLERANCE
                        if not np.isfinite(expected) or abs(shown - expected) > tolerance:
                            wrong.append((slug, t, heading, code, k, shown, round(float(expected), 2)))
    assert checked > 1000, f'only {checked} ranking figures could be matched to the data'
    assert not wrong, f'{len(wrong)} ranking figures the data disagrees with: {wrong[:6]}'


def test_the_ranking_rows_are_local_authorities_and_nothing_else(ranking_pages, meta):
    """A ranking of local authorities with Surrey in it is a ranking of nothing.

    The aggregates sit after the boundaries in meta.areas and have prices like
    everything else, so a loop that ran to the end of the list rather than to
    geoAreas would rank the UK against Burnley without a murmur.
    """
    lads = {a['c'] for a in meta['areas'][:meta['geoAreas']]}
    strays = []
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            for heading, rows in _rank_tables(html, t):
                strays += [(slug, heading, code) for _, code, _ in rows if code not in lads]
    assert not strays, f'ranking rows that are not local authorities: {strays[:6]}'


def test_the_ranking_sections_hold_only_their_own_country(ranking_pages, meta):
    """The Scotland table has to be Scottish, and London has to be boroughs -
    an English district in the Wales list is the kind of wrong a reader from
    Wales spots in a second and never trusts the page again after."""
    prefix = {'England': ('E',), 'Scotland': ('S',), 'Wales': ('W',),
              'Northern Ireland': ('N',), 'London': ('E09',)}
    misplaced = []
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            for heading, rows in _rank_tables(html, t):
                country = next((name for name in prefix if heading.endswith(f' in {name}')), None)
                if country is None:
                    continue
                misplaced += [(slug, heading, code) for _, code, _ in rows
                              if not code.startswith(prefix[country])]
    assert not misplaced, f'rows in the wrong country\'s table: {misplaced[:6]}'


def test_the_ranking_tables_count_from_one_without_gaps(ranking_pages, meta):
    """Ranks run 1, 2, 3 in every table, to the length the page promises: the
    national list is 'The 25 ...' in its heading, and each country's is a top
    ten unless the country has fewer areas than that."""
    wrong = []
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            for heading, rows in _rank_tables(html, t):
                ranks = [r for r, _, _ in rows]
                limit = RANK_TOP if heading.startswith('The ') else RANK_SECTION
                if ranks != list(range(1, len(ranks) + 1)) or len(ranks) > limit:
                    wrong.append((slug, t, heading, ranks[:3], len(ranks)))
                if len({code for _, code, _ in rows}) != len(rows):
                    wrong.append((slug, t, heading, 'an area listed twice'))
    assert not wrong, f'tables whose ranks do not run 1..N: {wrong[:6]}'


def test_the_ranking_verdict_counts_add_up(ranking_pages, meta, prices):
    """'30 are up and 330 are down' is the sentence the page exists for, and it
    is assembled from the same figures as the table, so it can only be wrong if
    the two have been counted differently. Recounted here from the export."""
    wrong = []
    for slug, html in ranking_pages.items():
        if slug not in ('rising-fastest', 'falling-most'):
            continue
        for t in range(len(meta['types'])):
            _, real = _series(meta, prices, t)
            five = _pct_change(real, 60)
            finite = five[np.isfinite(five)]
            block = _type_block(html, t)
            said = re.search(r'Of the (\d+) local authorities with a figure, <b>(\d+)</b> are up '
                             r'in real terms over those five years and <b>(\d+)</b> are down', block)
            if not said:
                wrong.append((slug, t, 'no verdict'))
                continue
            total, up, down = (int(v) for v in said.groups())
            if (total, up, down) != (len(finite), int((finite > 0).sum()), int((finite <= 0).sum())):
                wrong.append((slug, t, (total, up, down),
                              (len(finite), int((finite > 0).sum()), int((finite <= 0).sum()))))
    assert not wrong, f'verdicts whose counts the data disagrees with: {wrong}'


def test_the_map_legend_ends_are_the_ramp_bounds(ranking_pages, meta, prices):
    """The two numbers under the map say what its darkest colours mean. The
    change maps are symmetric about the tenth largest absolute change, and the
    price maps run between the ninth area from each end - as on the homepage,
    and recomputed here so the legend cannot drift from the picture."""
    wrong = []
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            nominal, real = _series(meta, prices, t)
            block = _type_block(html, t)
            ends = re.findall(r'<span class="pg-map-end">([^<]+)</span>', block)
            if len(ends) != 2:
                wrong.append((slug, t, f'{len(ends)} legend ends'))
                continue
            lo, hi = (_number(v) for v in ends)
            if slug in ('cheapest', 'most-expensive'):
                finite = np.sort(nominal[:, -1][np.isfinite(nominal[:, -1])])
                trim = min(9, len(finite) // 20)
                expected = (finite[trim], finite[-1 - trim])
                tolerance = PRICE_TOLERANCE
            else:
                five = (_below_peak(real) if slug == 'furthest-below-peak'
                        else _pct_change(real, 60))
                magnitudes = np.sort(np.abs(five[np.isfinite(five)]))[::-1]
                bound = max(magnitudes[min(9, len(magnitudes) - 1)], 0.1)
                expected = (-bound, bound)
                tolerance = 0.51            # printed to the whole percent
            if abs(lo - expected[0]) > tolerance or abs(hi - expected[1]) > tolerance:
                wrong.append((slug, t, (lo, hi), tuple(round(float(v), 1) for v in expected)))
    assert not wrong, f'map legends that do not match the ramp bounds: {wrong}'


def test_the_map_colours_agree_with_the_values(ranking_pages, meta, prices):
    """Each area's shade on the map, recomputed from the data.

    The image is the one part of these pages that has no numbers on it, so a
    slip in the binning - the wrong bound, the sequential floor left off, an
    area coloured from its neighbour's row - shows as a plausible map and
    nothing else. The paths are written in area order, so the k-th path is
    area k, and its class is the bin its value falls in.
    """
    lads = meta['geoAreas']
    wrong, checked = [], 0
    for slug, html in ranking_pages.items():
        for t in range(len(meta['types'])):
            nominal, real = _series(meta, prices, t)
            block = _type_block(html, t)
            src = re.search(r'<img src="/house-prices/maps/([^"]+)"', block)
            if not src:
                continue
            classes = re.findall(r'<path class="([^"]+)"', _read(MAPS / src.group(1)))
            if len(classes) != lads:
                wrong.append((slug, t, f'{len(classes)} paths for {lads} areas'))
                continue

            if slug in ('cheapest', 'most-expensive'):
                values = nominal[:, -1]
                finite = np.sort(values[np.isfinite(values)])
                trim = min(9, len(finite) // 20)
                lo, hi = finite[trim], finite[-1 - trim]
                normalised = SEQ_FLOOR + (1 - SEQ_FLOOR) * np.clip((values - lo) / (hi - lo), 0, 1)
            else:
                values = (_below_peak(real) if slug == 'furthest-below-peak'
                          else _pct_change(real, 60))
                magnitudes = np.sort(np.abs(values[np.isfinite(values)]))[::-1]
                bound = max(magnitudes[min(9, len(magnitudes) - 1)], 0.1)
                normalised = np.clip(values / bound, -1, 1)

            for area, cls in enumerate(classes):
                checked += 1
                if not np.isfinite(values[area]):
                    if cls != 'n':
                        wrong.append((slug, t, area, cls, 'should be no-data'))
                    continue
                expected = round((normalised[area] + 1) / 2 * (RAMP_BINS - 1))
                # A value on a bin boundary can round either way
                if cls == 'n' or abs(int(cls[1:]) - expected) > 1:
                    wrong.append((slug, t, area, cls, f'c{expected}'))
    assert checked, 'no map could be matched to a page'
    assert not wrong, f'{len(wrong)} areas shaded for the wrong value: {wrong[:6]}'


def test_the_ranking_titles_carry_the_year_of_the_data(ranking_pages, meta):
    """The year is in the title because people type it, and it is only worth
    having while it is right: a page called 'cheapest house prices 2025' in
    2026 says the list is a year stale, whether or not it is."""
    year = _month_labels(meta)[-1][-4:]
    stale = []
    for slug, html in ranking_pages.items():
        title = re.search(r'<title>(.*?)</title>', html, re.S).group(1)
        h1 = re.search(r'<h1>(.*?)</h1>', html, re.S).group(1)
        if year not in title or not h1.endswith(year):
            stale.append((slug, title, h1))
    assert not stale, f'ranking pages not carrying the data year {year}: {stale}'


####################
# The detail map at /map/
#
# Typed by hand like index.html rather than written by step 08, so nothing in
# the pipeline would notice it breaking. It reads the same web/data as the map
# on the homepage and shares two of the three modules with it, which is the
# whole reason these are here: a refresh or a tidy-up aimed at the homepage
# reaches this page too, and only this page is one directory down.

WEB = ROOT / 'web'
DETAIL_MAP = WEB / 'map' / 'index.html'
JS = WEB / 'js'


@pytest.fixture(scope = 'session')
def detail_map():
    assert DETAIL_MAP.exists(), 'web/map/index.html is missing, but /map/ is in the sitemap'
    return _read(DETAIL_MAP)


def test_the_detail_map_is_well_formed(detail_map):
    """The head the generated pages get by construction, on the page that does not.

    Step 08 writes the other 43 heads from one template and cannot lose a
    canonical from them. This one is typed, so the h1, the description and the
    canonical are each a single edit away, and losing any of them costs the
    page its place in a result without breaking anything a visitor would see.
    """
    assert len(re.findall(r'<h1[ >]', detail_map)) == 1, 'not exactly one h1'

    title = re.search(r'<title>(.*?)</title>', detail_map, re.S)
    description = re.search(r'<meta name="description" content="(.*?)">', detail_map, re.S)
    assert title, 'no title'
    assert description, 'no description'
    assert len(title.group(1)) <= MAX_TITLE, f'title is {len(title.group(1))} characters'
    assert len(' '.join(description.group(1).split())) <= MAX_DESCRIPTION, (
        f'description is {len(description.group(1))} characters')

    canonical = re.search(r'<link rel="canonical" href="([^"]+)">', detail_map)
    assert canonical and canonical.group(1) == f'{SITE}/map/', (
        f'canonical is {canonical.group(1) if canonical else None}, not {SITE}/map/')


def test_the_detail_map_points_only_at_things_that_exist(detail_map):
    """Every local path on it is written from the root, and has to be.

    That is the one thing moving a copy of the map into /map/ changed:
    index.html can say 'css/style.css' and get away with it, this page cannot.
    A path that loses its leading slash resolves under /map/, 404s, and takes
    the stylesheet or the renderer down with it.
    """
    missing = []
    for path in sorted(set(re.findall(r'(?:href|src)="(/[^"]*)"', detail_map))):
        target = WEB / path.strip('/')
        if path.endswith('/'):
            target = target / 'index.html'
        if not target.exists():
            missing.append(path)
    assert not missing, f'paths with nothing behind them: {missing}'

    relative = re.findall(r'(?:href|src)="(?!https?:|/|#|mailto:)([^"]+)"', detail_map)
    assert not relative, f'local paths not written from the root: {relative}'


def test_the_detail_map_and_its_script_agree_on_every_id(detail_map):
    """getElementById on an id that is not there returns null, and the page
    dies on the first property set after it - a blank map and one line in a
    console nobody has open. The other direction is softer but worth the same
    check: an id nothing refers to is usually half of a finished rename.
    """
    script = _read(JS / 'full-map.js')
    present = set(re.findall(r'\bid="([^"]+)"', detail_map))
    wanted = set(re.findall(r"getElementById\('([^']+)'\)", script))

    assert wanted, 'full-map.js reads no ids at all - has it been rewritten?'
    assert not wanted - present, (
        f'ids the script reads and the page has not: {sorted(wanted - present)}')

    # The rest are addressed by the markup instead - a label, an aria
    # reference, or a link to the fragment
    referenced = wanted.union(
        re.findall(r'(?:for|aria-labelledby|aria-controls|aria-describedby)="([^"]+)"', detail_map),
        re.findall(r'href="#([^"]+)"', detail_map))
    assert not present - referenced, f'ids nothing refers to: {sorted(present - referenced)}'

    # The same contract through querySelector, which breaks the same way
    for name in re.findall(r"querySelector(?:All)?\('\.([a-z-]+)'\)", script):
        assert re.search(rf'class="[^"]*\b{name}\b', detail_map), f'nothing carries .{name}'
    for attribute in re.findall(r"querySelector(?:All)?\('\w+\[([^\]]+)\]'\)", script):
        assert attribute in detail_map, f'nothing carries [{attribute}]'


def test_the_detail_map_preloads_data_the_export_still_has(detail_map, meta):
    """The page starts its three largest downloads in the markup, by name.

    prices-N.bin is the one that can move: the N is a position in meta.types,
    so a type dropped from the export leaves a preload that 404s and a page
    that recovers by fetching the right file late instead - slower than having
    never preloaded at all, and silent either way.
    """
    hrefs = re.findall(r'<link rel="preload" href="(/data/[^"]+)"', detail_map)
    assert hrefs, 'the page preloads none of the data it waits on'

    missing = [href for href in hrefs if not (WEB / href.strip('/')).exists()]
    assert not missing, f'preloaded data files that are not on disk: {missing}'

    unknown = []
    for href in hrefs:
        matched = re.fullmatch(r'/data/prices-(\d+)\.bin', href)
        if matched and int(matched.group(1)) >= len(meta['types']):
            unknown.append(href)
    assert not unknown, f'preloads naming a housing type the export does not have: {unknown}'


def test_the_detail_map_credits_the_basemap(detail_map):
    """The tile licence wants the attribution wherever the tiles are shown, and
    this is the only page that shows them. It is also the only part of the map
    with no symptom when it goes: the tiles keep arriving perfectly well
    without it. The preconnect is checked against the same constant the
    renderer fetches from, so swapping provider cannot leave it pointing at
    the old one.
    """
    for named in ('Esri', 'OpenStreetMap'):
        assert named in detail_map, f'the basemap credit does not name {named}'

    host = re.search(r"const TILE_URL = 'https://([^/']+)", _read(JS / 'map-canvas.js'))
    assert host, 'map-canvas.js has no TILE_URL to check the preconnect against'
    assert f'rel="preconnect" href="https://{host.group(1)}"' in detail_map, (
        f'the page does not preconnect to {host.group(1)}, where the tiles come from')


def test_the_sitemap_and_the_homepage_carry_the_detail_map(sitemap_urls):
    """Listed so it is crawled, linked so the crawl counts for something - the
    same pair the area pages needed. Step 08 writes the sitemap half and the
    homepage half is typed, so the two can go wrong on their own.
    """
    assert f'{SITE}/map/' in sitemap_urls, '/map/ is not in the sitemap'
    assert 'href="/map/"' in HOMEPAGE.read_text(encoding = 'utf-8'), (
        'index.html has no static link to /map/')


def test_the_shared_modules_read_their_data_from_the_root():
    """data.js and map-canvas.js are shared with a page one directory up.

    Which is why every data path in them starts with a slash. A relative one
    works perfectly on the homepage and resolves to /map/data/... here, so the
    detail map alone comes up blank - and nothing on the homepage, where the
    edit would have been made and tried out, would show it.
    """
    for name in ('data.js', 'map-canvas.js', 'full-map.js', 'postcode.js'):
        relative = re.findall(r"fetch\([`'](?!/)([^`']*data/[^`']+)", _read(JS / name))
        assert not relative, f'{name} fetches {relative} relative to the page'
