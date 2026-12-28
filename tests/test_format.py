"""Format of the exported web assets.

These are the checks the browser cannot make for itself. It assumes the shape
of every file it fetches, and when an assumption breaks it fails obscurely - a
blank map, an axis off by one, a chart of NaN - rather than saying what went
wrong. Everything here is a property the code in web/js relies on by
construction.
"""

import re

import numpy as np
import pytest

from conftest import (AGGREGATE_CODES, HOUSING_TYPES, UK_BBOX, WEB_DATA,
                      iter_points, iter_rings)

# ONS geography codes: one letter for the country or the tier, then eight digits
AREA_CODE = re.compile(r'^[A-Z]\d{8}$')

MONTH_START = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')

# Step 06 rounds coordinates to 4dp, about 11 m. Anything longer means the
# rounding was skipped and the payload is carrying precision nobody can see.
COORD_DP = 4

# Step 07 has five rank thresholds, so 0-4 inclusive
MAX_PLACE_RANK = 4

# The Land Registry publishes "King's Lynn and West Norfolk " with a trailing
# space, on every row and in every release the git history reaches back
# through. Nothing in the pipeline trims RegionName, so the export carries it
# through to the dropdown. Exempted by code rather than by dropping the check,
# which still holds for the other 404 names the source publishes.
KNOWN_UNTRIMMED_CODES = {'E07000146'}


####################
# meta.json


def test_meta_has_every_key_the_browser_reads(meta):
    for key in ('scale', 'types', 'months', 'geoAreas', 'areas', 'cpi', 'base',
                'cpiBase', 'generated'):
        assert key in meta, f'meta.json is missing {key}'


def test_scale_is_the_documented_index_unit(meta):
    assert meta['scale'] == 1000


def test_types_match_the_pipeline(meta):
    assert meta['types'] == HOUSING_TYPES


def test_one_matrix_file_per_type_and_no_others(meta):
    written = sorted(path.name for path in WEB_DATA.glob('prices-*.bin'))
    assert written == sorted(f'prices-{t}.bin' for t in range(len(meta['types']))), (
        'the prices-N.bin files and meta.types disagree - a stale matrix left '
        'behind gets loaded for whichever type it answers to')


def test_month_axis_is_a_start_and_a_count(meta):
    assert MONTH_START.match(meta['months']['start']), meta['months']['start']
    assert meta['months']['count'] > 0


def test_month_axis_starts_where_the_hpi_series_does(meta):
    # The Land Registry's local authority series begin in January 1995. A
    # different start is either a change at source or a filter that has quietly
    # dropped years off the front.
    assert meta['months']['start'] == '1995-01'


def test_area_codes_are_valid_and_unique(meta):
    codes = [area['c'] for area in meta['areas']]
    assert len(set(codes)) == len(codes), 'duplicate area codes'
    bad = [code for code in codes if not AREA_CODE.match(code)]
    assert not bad, f'malformed area codes: {bad[:5]}'


def test_area_names_are_present_and_trimmed(meta):
    for area in meta['areas']:
        assert area['n'], f'{area["c"]} has no name'
        if area['c'] in KNOWN_UNTRIMMED_CODES:
            continue
        assert area['n'] == area['n'].strip(), f'{area["c"]} name has stray whitespace'


def test_geo_areas_is_within_the_area_list(meta):
    assert 0 < meta['geoAreas'] <= len(meta['areas'])


def test_local_authorities_come_first_and_are_alphabetical(meta):
    # data.js and main.js both take [0, geoAreas) as the mappable range, so the
    # ordering here is load-bearing rather than cosmetic
    names = [area['n'] for area in meta['areas'][:meta['geoAreas']]]
    assert names == sorted(names), 'the local authorities are not in name order'


def test_aggregates_follow_in_the_declared_order(meta):
    codes = [area['c'] for area in meta['areas'][meta['geoAreas']:]]
    assert codes == AGGREGATE_CODES, (
        'the national and regional series are missing, reordered, or mixed in '
        'among the local authorities')


def test_base_prices_are_one_row_per_type(meta):
    assert len(meta['base']) == len(meta['types'])
    for t, row in enumerate(meta['base']):
        assert len(row) == len(meta['areas']), f'base[{t}] is the wrong length'
        values = np.asarray(row, dtype = np.float64)
        assert np.isfinite(values).all(), f'base[{t}] holds NaN or infinity'
        assert (values >= 0).all(), f'base[{t}] holds a negative price'


def test_cpi_covers_the_month_axis(meta):
    assert len(meta['cpi']) == meta['months']['count'], (
        'the CPI series and the month axis are different lengths, so real '
        'prices would be deflated by the wrong month')
    values = np.asarray(meta['cpi'], dtype = np.float64)
    assert np.isfinite(values).all(), 'the CPI series holds NaN or infinity'
    assert (values > 0).all(), 'the CPI series holds a zero or a negative index'


####################
# prices-N.bin
#
# The matrices are loaded and reshaped by the 'matrices' fixture, which is
# where the file length is checked.


@pytest.mark.parametrize('t', range(len(HOUSING_TYPES)))
def test_each_area_is_indexed_from_its_own_first_observation(t, meta, matrices):
    """Every area's first recorded month has to be exactly the scale.

    This is the whole encoding: the stored values are relative to that first
    observation, and the browser gets back to pounds by multiplying through by
    base[type][area]. An area whose series does not start at 1000 has been
    rebased against the wrong month, and every price and growth figure it shows
    is out by that ratio.
    """
    matrix = matrices[t]
    wrong = []
    for area in range(matrix.shape[0]):
        recorded = np.flatnonzero(matrix[area])
        if len(recorded) and matrix[area, recorded[0]] != meta['scale']:
            wrong.append((meta['areas'][area]['n'], int(matrix[area, recorded[0]])))

    assert not wrong, f'areas not indexed from their first observation: {wrong[:5]}'


@pytest.mark.parametrize('t', range(len(HOUSING_TYPES)))
def test_series_have_no_holes_in_the_middle(t, meta, matrices):
    """A series may start late or stop early, but it should not be interrupted.

    Scotland and Northern Ireland genuinely begin after England and Wales, so a
    leading run of zeros is expected. A gap between two observations is not: it
    breaks the chart into pieces, and growth measured across the gap is
    unavailable without anything on screen explaining why.
    """
    matrix = matrices[t]
    holes = []
    for area in range(matrix.shape[0]):
        recorded = np.flatnonzero(matrix[area])
        if len(recorded) and len(recorded) != recorded[-1] - recorded[0] + 1:
            holes.append(meta['areas'][area]['n'])

    assert not holes, f'{len(holes)} series have interior gaps: {holes[:5]}'


@pytest.mark.parametrize('t', range(len(HOUSING_TYPES)))
def test_no_value_sits_against_the_uint16_ceiling(t, matrices):
    # Step 06 clips to 65535, so a value at the ceiling is a clipped one - a
    # price up more than 65x on the area's first observation, which in practice
    # means the base is wrong rather than the market extraordinary
    assert matrices[t].max() < 65535, 'a value was clipped to the uint16 maximum'


####################
# lads.geojson


def test_boundaries_are_a_feature_collection(lads):
    assert lads['type'] == 'FeatureCollection'
    assert lads['features'], 'lads.geojson has no features'


def test_every_mappable_area_has_exactly_one_boundary(meta, lads):
    """Area index is the join key between the matrix and the map.

    The feature id is what setFeatureState keys off, so a missing feature is an
    area that can never be coloured, and a stray one is a feature addressing a
    row of the matrix that belongs to somebody else.
    """
    ids = [feature['id'] for feature in lads['features']]
    assert len(set(ids)) == len(ids), 'duplicate feature ids'
    assert set(ids) == set(range(meta['geoAreas'])), (
        f'{len(ids)} boundaries for {meta["geoAreas"]} mappable areas - the '
        'geography release and the price data have drifted apart')


def test_feature_id_and_properties_agree(lads):
    for feature in lads['features']:
        assert feature['id'] == feature['properties']['i'], feature['id']


def test_geometries_are_polygons(lads):
    types = {feature['geometry']['type'] for feature in lads['features']}
    assert types <= {'Polygon', 'MultiPolygon'}, types


def test_rings_are_closed_and_long_enough(meta, lads):
    for feature in lads['features']:
        name = meta['areas'][feature['id']]['n']
        for ring in iter_rings(feature['geometry']):
            assert len(ring) >= 4, f'{name} has a ring of {len(ring)} points'
            assert ring[0] == ring[-1], f'{name} has an unclosed ring'


def test_boundaries_are_inside_the_uk(meta, lads):
    west, south, east, north = UK_BBOX
    for feature in lads['features']:
        for lon, lat in iter_points(feature['geometry']):
            assert west <= lon <= east and south <= lat <= north, (
                f'{meta["areas"][feature["id"]]["n"]} has a point at '
                f'({lon}, {lat}) - check the reprojection in step 03')


def test_coordinates_are_rounded(lads):
    for feature in lads['features']:
        for point in iter_points(feature['geometry']):
            for value in point:
                assert round(value, COORD_DP) == value, f'{value} is not rounded'


####################
# places.geojson
#
# Unrelated to the price data and sharing none of its indexing, but the map
# draws it, so its own contract with map-canvas.js is worth holding to.


def test_places_are_a_feature_collection(places):
    assert places['type'] == 'FeatureCollection'
    assert places['features'], 'places.geojson has no features'


def test_place_ranks_are_within_the_zoom_cutoffs(places):
    # map-canvas.js turns 'r' into a zoom cutoff, so a rank it does not know
    # about is a label that never appears at all
    for feature in places['features']:
        rank = feature['properties']['r']
        assert isinstance(rank, int) and 0 <= rank <= MAX_PLACE_RANK, rank


def test_place_sort_keys_are_a_dense_population_order(places):
    """'s' is the collision sort key, so it has to be a total order with no ties.

    Step 07 writes it as the position in population order, which makes it
    0..n-1 in file order. If two labels shared a key, the larger settlement
    would no longer reliably keep its place where both cannot fit.
    """
    keys = [feature['properties']['s'] for feature in places['features']]
    assert keys == list(range(len(keys))), 'the place sort keys are not 0..n-1 in order'


def test_place_names_are_present(places):
    for feature in places['features']:
        assert feature['properties']['n'].strip(), 'a place has no name'


def test_places_are_points_inside_the_uk(places):
    west, south, east, north = UK_BBOX
    for feature in places['features']:
        assert feature['geometry']['type'] == 'Point'
        lon, lat = feature['geometry']['coordinates']
        assert west <= lon <= east and south <= lat <= north, (
            f'{feature["properties"]["n"]} is at ({lon}, {lat})')


def test_no_place_is_labelled_twice(places):
    """Step 07 drops the settlements GeoNames lists twice.

    Two labels at the same spot draw on top of each other, and the collision
    pass cannot help because neither one displaces the other.
    """
    seen = [(feature['properties']['n'],
             round(feature['geometry']['coordinates'][0], 1),
             round(feature['geometry']['coordinates'][1], 1))
            for feature in places['features']]
    duplicates = {key for key in seen if seen.count(key) > 1}
    assert not duplicates, f'duplicate places: {sorted(duplicates)[:5]}'


def test_every_series_without_a_boundary_has_a_tier(meta):
    """main.js groups the dropdown by reading the tier off the ONS code.

    K02 is the UK, a 9 in second place a country, E12 a region, and E10, E11 or
    E13 a county. A series arriving with a code outside that set falls into the
    catch-all group at the bottom of the list, under a heading that tells the
    reader nothing - which is the sort of thing nobody notices until somebody
    asks why 'Greater London Authority' is filed under 'Other series'.
    """
    import re

    def tier(code):
        if code.startswith('K02'):
            return 'uk'
        if re.match(r'^[EWSN]9', code):
            return 'country'
        if code.startswith('E12'):
            return 'region'
        if re.match(r'^E1[013]', code):
            return 'county'
        return None

    homeless = [area['n'] for area in meta['areas'][meta['geoAreas']:]
                if tier(area['c']) is None]
    assert not homeless, f'series with no tier for the dropdown: {homeless}'


####################
# postcodes.json
#
# The lookup behind the postcode box. It is written by step 09 from a source
# nothing else in the pipeline reads, and regenerated on its own schedule, so
# it is the one exported file that can drift away from the rest of web/data
# without a single other check noticing.


def _browser_pattern():
    """The regex web/js/postcode.js parses typed postcodes with.

    Read out of the module rather than copied here: the point of the test it
    serves is that the exporter and the parser agree about what a sector is,
    and a copy would go on agreeing with itself after one of them changed.
    """
    source = (WEB_DATA.parent / 'js' / 'postcode.js').read_text()
    found = re.search(r'const POSTCODE = /(.+)/;', source)
    assert found, 'no POSTCODE pattern in web/js/postcode.js'
    return re.compile(found.group(1))


def _district_of(postcodes, typed):
    """The district the box lands on for a typed postcode, by the route the page takes.

    postcode.js throws away everything that is not a letter or a digit, upper
    cases what is left and reads the sector off the front of it. Going the same
    way here is what makes the checks below about the path a visitor actually
    takes rather than about the keys of the file on their own. None is what the
    box finds nothing for: either it did not parse, or there is no such sector.
    """
    bare = re.sub('[^A-Z0-9]', '', typed.upper())
    match = _browser_pattern().match(bare)
    if not match:
        return None

    entry = postcodes['exceptions'].get(bare) or postcodes['sectors'].get(match.group(1) + match.group(2))
    return entry[0] if entry else None


def test_the_postcode_table_has_sectors_and_districts(postcodes):
    """A table that loaded but is empty fails as a box that never finds anything."""
    assert postcodes['shards'], 'no shards in web/data/postcodes'
    assert len(postcodes['sectors']) > 10000, \
        f"only {len(postcodes['sectors'])} sectors - the UK has around 11,000"
    assert len(postcodes['exceptions']) > 50000, \
        (f"only {len(postcodes['exceptions'])} postcodes written out in full - around 60,000 "
         f'disagree with their sector, and leaving them out is what the box got wrong before')


def test_every_sector_can_be_reached_by_the_browsers_parser(postcodes):
    """Every key in the file has to be something the box can actually produce.

    The exporter builds a sector by slicing the source's postcode; the browser
    builds one by matching what someone typed. If those two ever disagree -
    over a one-letter outward code, say - the file stays perfectly valid and
    the box stops finding anything, which is a failure nothing else here sees.
    """
    pattern = _browser_pattern()
    unreachable = []

    for sector in postcodes['sectors']:
        match = pattern.match(sector + 'AA')
        if not match or match.group(1) + match.group(2) != sector:
            unreachable.append(sector)

    assert not unreachable, f'sectors the browser cannot parse: {unreachable[:8]}'


def test_every_entry_points_at_a_district_in_its_own_shard(postcodes):
    """Each file indexes its own districts, so an entry can only name one of those.

    The browser fetches one shard and reads the code off it. An index past the
    end of that file's own list, or a code the list never held, is a lookup
    that throws rather than one that answers wrongly.
    """
    wrong = []
    malformed = []

    for area, shard in postcodes['shards'].items():
        districts = shard['districts']
        malformed += [code for code in districts if not AREA_CODE.match(code)]

        for key, entry in list(shard['sectors'].items()) + list(shard['exceptions'].items()):
            if not 0 <= entry[0] < len(districts):
                wrong.append(f'{area}.json: {key}')

    assert not wrong, f'entries with no district: {wrong[:8]}'
    assert not malformed, f'districts that are not ONS codes: {malformed[:5]}'


def test_almost_every_sector_resolves_to_an_area_with_prices(postcodes, meta):
    """The box can only select an area the price data has.

    A district in the directory with no series behind it leaves a postcode
    with nowhere to go, which is fine for the Isles of Scilly and a sign of a
    stale export if it starts happening to Birmingham. One percent is far
    wider than the handful this has ever been and still narrow enough to catch
    a geography release the price data has not caught up with.
    """
    mapped = {area['c'] for area in meta['areas'][:meta['geoAreas']]}
    stranded = [sector for sector, (code, _, _) in postcodes['sectors'].items()
                if code not in mapped]

    share = len(stranded) / len(postcodes['sectors'])
    assert share < 0.01, (f'{len(stranded)} sectors ({share:.1%}) resolve to a district '
                          f'with no price data: {sorted(stranded)[:8]}')


def test_sector_centres_are_in_the_uk_and_rounded(postcodes):
    """The detail map flies to these, so a bad one sends it into the sea."""
    west, south, east, north = UK_BBOX
    outside = []
    long_coords = []

    for sector, (_, latitude, longitude) in postcodes['sectors'].items():
        if not (south <= latitude <= north and west <= longitude <= east):
            outside.append((sector, latitude, longitude))
        if round(latitude, COORD_DP) != latitude or round(longitude, COORD_DP) != longitude:
            long_coords.append(sector)

    assert not outside, f'sector centres outside the UK: {outside[:5]}'
    assert not long_coords, f'sector centres carrying unrounded precision: {long_coords[:5]}'


def test_known_postcodes_land_where_they_should(postcodes, meta):
    """Five sectors whose district is not in any doubt, across all four countries.

    Sector keys are built by slicing strings in two languages, and an off-by-one
    there produces a file that passes every structural check above while sending
    every visitor to the wrong end of the country.
    """
    names = {area['c']: area['n'] for area in meta['areas']}
    expected = {'SW1A1': 'E09000033',    # Westminster
                'EH11': 'S12000036',     # City of Edinburgh
                'BT11': 'N09000003',     # Belfast
                'CF101': 'W06000015',    # Cardiff
                'S11': 'E08000039'}      # Sheffield

    wrong = {}
    for sector, code in expected.items():
        entry = postcodes['sectors'].get(sector)
        found = entry[0] if entry else None
        if found != code:
            wrong[sector] = f'{names.get(found, found)} rather than {names.get(code, code)}'

    assert not wrong, f'postcode sectors resolving to the wrong district: {wrong}'


# Everything below works from postcodes I checked at api.postcodes.io on 28
# December 2026. It answers to the individual postcode rather than to the
# sector and keeps its own copy of the geography, so it is the one thing here
# that does not come from the same place as the file being tested. What it said
# is written down below rather than asked for again, so none of these go near
# the network when they run.


def test_a_typed_postcode_reaches_the_right_district_in_each_country(postcodes, meta):
    """One postcode per country, each in a sector that sits in a single district.

    The sector trade has no part in these. Every live postcode in each of these
    sectors is in the district named, so the answer is either right or the
    lookup is broken, and there is nothing to argue about in between. Four
    countries because the codes, and the bodies that issue them, differ in all
    four.
    """
    expected = {'M1 1AD': 'E08000003',      # Manchester
                'SA1 1AA': 'W06000011',     # Swansea
                'G1 1AB': 'S12000049',      # Glasgow City
                'BT48 6AA': 'N09000005'}    # Derry City and Strabane

    names = {area['c']: area['n'] for area in meta['areas']}
    wrong = {}
    for typed, code in expected.items():
        found = _district_of(postcodes, typed)
        if found != code:
            wrong[typed] = f'{names.get(found, found)} rather than {names.get(code, code)}'

    assert not wrong, f'postcodes landing in the wrong district: {wrong}'


def test_the_box_reads_a_postcode_however_it_is_typed(postcodes):
    """People type their postcode in lower case, without the space, or half of it.

    All five of these are the same postcode as far as the box is concerned, and
    EH1 1AD is in the City of Edinburgh whichever way it arrives. The second
    half is the other side of the same parser: something that is not a postcode
    has to come back with nothing rather than be bent into a sector that
    happens to exist.
    """
    forms = ['EH1 1AD', 'eh1 1ad', 'EH11AD', '  eh1-1ad  ', 'EH1 1']
    found = {form: _district_of(postcodes, form) for form in forms}
    assert set(found.values()) == {'S12000036'}, f'one postcode, several answers: {found}'

    for junk in ['', 'hello', 'EH1', '123456', 'EH1 1ADD']:
        assert _district_of(postcodes, junk) is None, f'the box found a district for {junk!r}'


def test_a_sector_across_a_boundary_takes_the_district_most_of_it_is_in(postcodes, meta):
    """Five sectors that straddle, each typed from the side that should win.

    These are the ones a slip in the count or in the tie-break would move. BS16
    1 splits 189 postcodes to 178 and CH4 8 runs across the Welsh border, so
    the winner is a majority of a few dozen rather than the whole sector, and a
    vote taken even slightly wrong lands somewhere else. The splits are the
    directory's own; the district each of these postcodes is actually in is
    not.
    """
    expected = {'BS16 1AB': 'E06000025',    # South Gloucestershire, 189 to Bristol's 178
                'AB23 8AA': 'S12000033',    # City of Aberdeen, 207 to Aberdeenshire's 133
                'CH4 8AA': 'E06000050',     # Cheshire West and Chester, 153 to Flintshire's 95
                'LL16 5AA': 'W06000004',    # Denbighshire, 111 to Conwy's 108
                'BT44 8AA': 'N09000008'}    # Mid and East Antrim, 98 of a three way split

    names = {area['c']: area['n'] for area in meta['areas']}
    wrong = {}
    for typed, code in expected.items():
        found = _district_of(postcodes, typed)
        if found != code:
            wrong[typed] = f'{names.get(found, found)} rather than {names.get(code, code)}'

    assert not wrong, f'straddling sectors resolving against their own majority: {wrong}'


def test_a_postcode_on_the_minority_side_of_its_sector_still_lands_right(postcodes, meta):
    """Five postcodes whose own sector, left to itself, would get them wrong.

    Each sits in a sector most of which is somewhere else, so the sector's own
    answer is the district in the comment - which is what the box used to say.
    These are the postcodes the exceptions exist for, and two of them cross a
    national border, which is the version of being wrong that has no excuse on
    a site about how much prices differ by area.
    """
    expected = {'BS16 1AA': 'E06000023',    # sector would say South Gloucestershire
                'CH4 8BF': 'W06000005',     # sector would say Cheshire West and Chester, in England
                'LL16 5BL': 'W06000003',    # sector would say Denbighshire
                'TD12 4QA': 'E06000057',    # sector would say Scottish Borders, in Scotland
                'BT44 8PQ': 'N09000004'}    # sector would say Mid and East Antrim

    names = {area['c']: area['n'] for area in meta['areas']}
    wrong = {}
    for typed, code in expected.items():
        found = _district_of(postcodes, typed)
        if found != code:
            wrong[typed] = f'{names.get(found, found)} rather than {names.get(code, code)}'

    assert not wrong, f'postcodes sent to the wrong district: {wrong}'


def test_half_a_postcode_falls_back_to_its_sector(postcodes, meta):
    """The one inexactness left, pinned so it stays the only one.

    Somebody who types TD12 4 and stops has given nothing to be exact about -
    there is no postcode to look up, only a sector, and that sector is mostly
    in Scotland even though TD12 4QA is in England. The pages name the area
    they landed on, which is what lets a visitor see it and type the rest.
    """
    assert _district_of(postcodes, 'TD12 4') == 'S12000026', \
        'half a postcode should fall back to its sector'
    assert _district_of(postcodes, 'TD12 4QA') == 'E06000057', \
        'the whole postcode should not'


def test_every_exception_disagrees_with_the_sector_it_sits_in(postcodes):
    """An exception that agrees with its sector is one of two mistakes.

    Either the export is writing out postcodes it did not need to, which costs
    the visitor bytes for nothing, or the sector it was compared against is not
    the one it ends up under - and that second one is a postcode answering with
    somebody else's district.
    """
    pattern = _browser_pattern()
    pointless = []

    for unit, (code, _, _) in postcodes['exceptions'].items():
        match = pattern.match(unit)
        assert match, f'{unit} is not a postcode the box could parse'

        sector = postcodes['sectors'].get(match.group(1) + match.group(2))
        if sector and sector[0] == code:
            pointless.append(unit)

    assert not pointless, f'exceptions that say what their sector already said: {pointless[:8]}'


def test_every_entry_is_in_the_shard_the_browser_will_fetch(postcodes):
    """The file a postcode is written into has to be the file it is looked for in.

    postcode.js takes the letters off the front and fetches that one shard. An
    entry written into any other file is unreachable - and silently so, since
    the shard it should have been in answers perfectly well without it.
    """
    stray = []

    for area, shard in postcodes['shards'].items():
        for key in list(shard['sectors']) + list(shard['exceptions']):
            if re.match('^[A-Z]+', key).group(0) != area:
                stray.append(f'{key} in {area}.json')

    assert not stray, f'entries in the wrong shard: {stray[:8]}'


def test_every_shard_comes_from_the_same_release(postcodes):
    """121 files are 121 chances to half-finish a refresh.

    One file per postcode area means a run that dies part way through leaves a
    directory where Manchester is on this quarter's boundaries and Glasgow is
    on last quarter's, which no other check here would notice.
    """
    releases = {shard['source'] for shard in postcodes['shards'].values()}
    dates = {shard['generated'] for shard in postcodes['shards'].values()}

    assert len(releases) == 1, f'shards from more than one release: {sorted(releases)}'
    assert len(dates) == 1, f'shards written on different days: {sorted(dates)}'


def test_sector_centres_sit_among_the_postcodes_they_came_from(postcodes):
    """The point the detail map flies to, against positions from outside this repo.

    A sector is a few kilometres across, so its centre and any postcode in it
    should be within a few of each other. This is not a precision check, it is
    the one that notices a centre averaged over the wrong rows - which the
    bounds check above lets through quite happily as long as the result still
    lands somewhere in the UK.
    """
    expected = {'SW1A1': (51.50101, -0.141563),     # SW1A 1AA
                'M11': (53.483829, -2.244852),      # M1 1AD
                'G11': (55.860737, -4.244423),      # G1 1AB
                'SA11': (51.647989, -3.923604),     # SA1 1AA
                'BT486': (54.998023, -7.320242)}    # BT48 6AA

    far = {}
    for sector, (latitude, longitude) in expected.items():
        _, centre_lat, centre_lon = postcodes['sectors'][sector]
        km = np.hypot((centre_lat - latitude) * 111,
                      (centre_lon - longitude) * 111 * np.cos(np.radians(latitude)))
        if km > 8:
            far[sector] = f'{km:.0f} km from a postcode in it'

    assert not far, f'sector centres nowhere near their own postcodes: {far}'


def _inside(rings, x, y):
    """Even-odd ray cast, the same test map-canvas.js hits a feature with."""
    crossings = 0
    for ring, low, high in rings:
        if not (low[0] <= x <= high[0] and low[1] <= y <= high[1]):
            continue
        px, py = ring[:, 0], ring[:, 1]
        qx, qy = np.roll(px, -1), np.roll(py, -1)
        spans = (py > y) != (qy > y)
        if not spans.any():
            continue
        cuts = px[spans] + (y - py[spans]) * (qx[spans] - px[spans]) / (qy[spans] - py[spans])
        crossings += int((cuts > x).sum())
    return crossings % 2 == 1


def test_sector_centres_almost_always_land_in_the_district_they_resolve_to(postcodes, meta, lads):
    """The whole table against the boundaries, which were built from another source.

    A sector centre is the mean of its postcodes, so one that straddles can sit
    just outside the district that won its vote. That is the same trade again
    and it happens to under 2% of them today. What it cannot be is common: a
    districts list read off by one, or a vote that stopped going to the
    majority, puts centres in other people's areas wholesale, and the share
    here is what says so before anybody types their postcode in.
    """
    index = {area['c']: i for i, area in enumerate(meta['areas'])}

    outlines = {}
    for feature in lads['features']:
        rings = [np.asarray(ring, dtype = np.float64) for ring in iter_rings(feature['geometry'])]
        outlines[feature['id']] = [(ring, ring.min(axis = 0), ring.max(axis = 0)) for ring in rings]

    outside = []
    for sector, (district, latitude, longitude) in postcodes['sectors'].items():
        area = index.get(district)
        # The Isles of Scilly have no price series, so no boundary to test against
        if area not in outlines:
            continue
        if not _inside(outlines[area], longitude, latitude):
            outside.append(sector)

    share = len(outside) / len(postcodes['sectors'])
    assert share < 0.05, (f'{len(outside)} sector centres ({share:.1%}) are outside the district '
                          f'they resolve to: {sorted(outside)[:8]}')
