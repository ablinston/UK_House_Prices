exec(open('global.py').read())

####################
# Export the postcode lookup behind the search box
#
# Writes web/data/postcodes/<AREA>.json - one file per postcode area, so SW1A
# 1AA is answered by SW.json and nothing else is fetched. Each file holds:
#
#   sectors     the outward code plus the first digit of the inward code
#               (SW1A1), the district most of that sector is in, and its centre
#   exceptions  every postcode in the area that is in a different district from
#               the rest of its sector, with its own district and its own point
#   districts   the ONS codes the two above index into
#
# Sectors alone would be far smaller - 11,000 entries against 72,000 - but one
# postcode in thirty sits in a different district from the rest of its sector,
# and on a site about how much prices differ by area, telling somebody the
# wrong area is the one thing the box must not do. Carrying the disagreements
# costs 2 MB across the whole country; sharding by area means a visitor
# downloads about 4 KB of it.
#
# Districts are written as ONS codes, not as indices into meta.json. Those
# indices move whenever the area list changes, and this file is regenerated
# only when ONS republish the directory, so an index here would silently point
# at the wrong area the first time a local authority was added.
#
# Source is the ONS Postcode Directory, which is a manual download pinned in
# config.yaml - a 250 MB zip published quarterly, so it has no place in the
# weekly run. This step is run by hand after a refresh, like step 03.
#
# ONSPD is Open Government Licence, but it carries OS and Royal Mail data that
# have to be acknowledged wherever it is used - see the footer.

print('Step 09: Export postcode lookup')

OUT_DIR = 'web/data/postcodes'
RAW_PATH = 'raw_data/' + config['UK_postcode_filename']
COORD_DP = 4          # matches the boundary precision in step 06
NO_GRID = 99.0        # ONSPD parks postcodes with no grid reference at 99.999999


def live_postcodes():
    """Every postcode still in use, as (sector, unit, district, latitude, longitude).

    Streamed rather than read in, and read more than once: the release is 1.5
    GB of CSV once unzipped, and no pass can start until the one before it has
    finished - the sectors have to be settled before a postcode can be called
    an exception to one.
    """
    # The release ships the whole country as one CSV and again split by
    # postcode area; the single file is the one worth reading.
    with zipfile.ZipFile(RAW_PATH) as archive:
        members = [name for name in archive.namelist()
                   if name.startswith('Data/') and name.endswith('.csv') and 'multi_csv' not in name]

        if len(members) != 1:
            raise SystemExit(f'expected one UK-wide CSV in {RAW_PATH}, found {members}')

        with archive.open(members[0]) as handle:
            reader = csv.reader(io.TextIOWrapper(handle, encoding = 'utf-8-sig'))
            header = next(reader)

            # The district column is named for the release it belongs to, so it
            # moves with the geography: oslaua once, lad24cd, now lad26cd.
            district_column = [c for c in header if re.fullmatch(r'lad\d\dcd', c)]
            if len(district_column) != 1:
                raise SystemExit(f'expected one local authority column, found {district_column}')

            postcode_at = header.index('pcds')
            terminated_at = header.index('doterm')
            district_at = header.index(district_column[0])
            lat_at = header.index('lat')
            lon_at = header.index('long')

            for row in reader:
                # A terminated postcode is one nobody lives at any more, and
                # several of them predate the districts they were last coded to
                if row[terminated_at]:
                    continue

                outward, inward = row[postcode_at].split()
                yield (outward + inward[0], outward + inward, row[district_at],
                       float(row[lat_at]), float(row[lon_at]))


def area_of(sector):
    """The letters a sector opens with, which is the shard it belongs to."""
    return re.match(r'^[A-Z]+', sector).group(0)


####################
# Which district is each sector in

counts = {}        # sector -> {district code: how many postcodes}
centres = {}       # sector -> [latitude total, longitude total, count]
live = 0
skipped = 0

for sector, unit, code, latitude, longitude in live_postcodes():
    live += 1
    if latitude > NO_GRID:
        skipped += 1
        continue

    tally = counts.setdefault(sector, {})
    tally[code] = tally.get(code, 0) + 1

    centre = centres.setdefault(sector, [0.0, 0.0, 0])
    centre[0] += latitude
    centre[1] += longitude
    centre[2] += 1

placed = live - skipped
print(f'  {live:,} live postcodes, {skipped:,} of them without a grid reference')

winners = {}
sectors = {}
misplaced = 0

for sector, tally in counts.items():
    winner = max(tally, key = lambda code: (tally[code], code))
    winners[sector] = winner
    misplaced += sum(tally.values()) - tally[winner]
    latitude, longitude, count = centres[sector]
    sectors[sector] = (winner,
                       round(latitude / count, COORD_DP),
                       round(longitude / count, COORD_DP))

print(f'  {len(sectors):,} sectors, of which {sum(1 for t in counts.values() if len(t) > 1):,} '
      f'cross a district boundary')
print(f'  {misplaced:,} postcodes ({misplaced / placed:.1%}) are in a district other than '
      f'their sector\'s, and are written out one by one')


####################
# The postcodes their own sector would get wrong

exceptions = {}

for sector, unit, code, latitude, longitude in live_postcodes():
    if latitude > NO_GRID or code == winners[sector]:
        continue

    # The postcode's own point as well as its own district: a reading that says
    # Northumberland while the map flies into Scotland is no better than the
    # wrong district on its own.
    exceptions[unit] = (code, round(latitude, COORD_DP), round(longitude, COORD_DP))


####################
# Write one file per postcode area

os.makedirs(OUT_DIR, exist_ok = True)

shards = {}
for sector, entry in sectors.items():
    shards.setdefault(area_of(sector), {'sectors': {}, 'exceptions': {}})['sectors'][sector] = entry
for unit, entry in exceptions.items():
    shards.setdefault(area_of(unit), {'sectors': {}, 'exceptions': {}})['exceptions'][unit] = entry

release = os.path.basename(RAW_PATH).replace('.zip', '')
generated = datetime.now().strftime('%Y-%m-%d')
written = set()
total_bytes = 0

for area, shard in sorted(shards.items()):
    # Codes are listed once per file and referenced by position. Per file
    # rather than across all of them, because a shard nobody has fetched is a
    # shard the browser knows nothing about - each has to stand on its own.
    code_list = []
    code_index = {}

    def indexed(entry):
        code, latitude, longitude = entry
        if code not in code_index:
            code_index[code] = len(code_list)
            code_list.append(code)
        return [code_index[code], latitude, longitude]

    body = {'generated': generated,
            'source': release,
            'districts': code_list,
            'sectors': {k: indexed(v) for k, v in sorted(shard['sectors'].items())},
            'exceptions': {k: indexed(v) for k, v in sorted(shard['exceptions'].items())}}

    path = f'{OUT_DIR}/{area}.json'
    with open(path, 'w') as f:
        j.dump(body, f, separators = (',', ':'))

    written.add(f'{area}.json')
    total_bytes += os.path.getsize(path)

# A postcode area that disappears between releases would otherwise go on being
# served from a file nothing writes any more
for name in os.listdir(OUT_DIR):
    if name.endswith('.json') and name not in written:
        os.remove(f'{OUT_DIR}/{name}')
        print(f'  removed {name}, which this release has no postcodes for')

print(f'  wrote {len(written)} files to {OUT_DIR} '
      f'({total_bytes / 1024:,.0f} KB, {total_bytes / 1024 / len(written):.1f} KB average), '
      f'from {release}')


####################
# Read it all back and check it answers correctly

# The exactness above is by construction, which is exactly the kind of claim
# that stays true right up until it isn't. This reads the written files the way
# the browser does and puts every postcode in the country through them.

loaded = {}
for name in sorted(written):
    loaded[name[:-5]] = j.load(open(f'{OUT_DIR}/{name}'))

checked = 0
wrong = []

for sector, unit, code, latitude, longitude in live_postcodes():
    if latitude > NO_GRID:
        continue

    checked += 1
    shard = loaded.get(area_of(sector))
    entry = shard['exceptions'].get(unit) or shard['sectors'].get(sector) if shard else None
    answer = shard['districts'][entry[0]] if entry else None

    if answer != code:
        wrong.append((unit, answer, code))

if wrong:
    raise SystemExit(f'{len(wrong):,} of {checked:,} postcodes resolve to the wrong '
                     f'district, which should not be possible: {wrong[:5]}')

print(f'  checked all {checked:,} postcodes against the files just written, none misplaced')


####################
# Check the districts against the areas the site actually has

meta = j.load(open('web/data/meta.json'))
known = {area['c'] for area in meta['areas'][:meta['geoAreas']]}

unknown = sorted({code for code, _, _ in sectors.values()} - known)
if unknown:
    stranded = sum(1 for code, _, _ in sectors.values() if code in unknown)
    print(f'  WARNING: {len(unknown)} districts have no price data, '
          f'so {stranded} sectors will not resolve: {unknown[:8]}')
