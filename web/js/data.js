/* Loading and decoding of the exported price data.
 *
 * Prices are stored per housing type as a uint16 matrix of [area][month],
 * holding an index relative to that area's first observation (x meta.scale).
 * 0 marks a missing observation. Absolute prices are recovered as
 *   base[type][area] * index / scale
 * and deflated by the CPI series when real prices are requested. */

const MISSING = 0;

/* Built once and reused. toLocaleDateString() with an options object builds a
 * formatter per call, and this runs 378 times - once per month on the axis -
 * during startup. */
const MONTH_LABEL = new Intl.DateTimeFormat('en-GB', {
	month: 'short', year: 'numeric', timeZone: 'UTC',
});

let meta = null;
const matrices = [];   // type index -> Uint16Array
const inflight = [];   // type index -> Promise

/** Build the month axis from the compact {start, count} representation. */
function buildMonths(start, count) {
	const [year, month] = start.split('-').map(Number);
	const times = new Array(count);
	const labels = new Array(count);

	for (let i = 0; i < count; i++) {
		const d = new Date(Date.UTC(year, month - 1 + i, 1));
		times[i] = d.getTime() / 1000;                       // uPlot wants seconds
		labels[i] = MONTH_LABEL.format(d);
	}

	return { times, labels };
}

export async function loadMeta() {
	const response = await fetch('/data/meta.json');
	if (!response.ok) throw new Error(`meta.json: ${response.status}`);

	meta = await response.json();
	meta.nAreas = meta.areas.length;
	meta.nMonths = meta.months.count;
	// Areas [0, geoAreas) have boundaries; the rest are national/regional series
	if (typeof meta.geoAreas !== 'number') meta.geoAreas = meta.nAreas;

	const { times, labels } = buildMonths(meta.months.start, meta.nMonths);
	meta.monthTimes = times;
	meta.monthLabels = labels;

	return meta;
}

export function getMeta() {
	return meta;
}

/** Fetch one housing type's matrix, de-duplicating concurrent requests. */
export function loadType(type) {
	if (matrices[type]) return Promise.resolve(matrices[type]);

	if (!inflight[type]) {
		inflight[type] = fetch(`/data/prices-${type}.bin`)
			.then((response) => {
				if (!response.ok) throw new Error(`prices-${type}.bin: ${response.status}`);
				return response.arrayBuffer();
			})
			.then((buffer) => {
				matrices[type] = new Uint16Array(buffer);
				return matrices[type];
			});
	}

	return inflight[type];
}

export function isLoaded(type) {
	return Boolean(matrices[type]);
}

function rawIndex(type, area, month) {
	const matrix = matrices[type];
	if (!matrix) return MISSING;
	return matrix[area * meta.nMonths + month];
}

/** Absolute price for one area/month, or NaN when not recorded. */
export function price(type, area, month, real) {
	const index = rawIndex(type, area, month);
	if (index === MISSING) return NaN;

	let value = meta.base[type][area] * index / meta.scale;
	if (real) value /= meta.cpi[month];
	return value;
}

/** Percentage price change between two months, or NaN when either is missing.
 *  The base price cancels out, so this works directly on the stored indices. */
export function growth(type, area, start, end, real) {
	const from = rawIndex(type, area, start);
	const to = rawIndex(type, area, end);
	if (from === MISSING || to === MISSING) return NaN;

	let ratio = to / from;
	if (real) ratio *= meta.cpi[start] / meta.cpi[end];
	return (ratio - 1) * 100;
}

/** Growth for every mappable area — the array the choropleth is built from.
 *  Stops at geoAreas: the national and regional series that follow have no
 *  boundary, and asking the map to colour them would address missing features. */
export function growthByArea(type, start, end, real) {
	const values = new Float64Array(meta.geoAreas);
	for (let area = 0; area < meta.geoAreas; area++) {
		values[area] = growth(type, area, start, end, real);
	}
	return values;
}

/** Absolute price for every mappable area in one month — the array behind the
 *  average-price choropleth. Stops at geoAreas for the same reason growthByArea
 *  does: the national and regional series that follow it have no boundary. */
export function priceByArea(type, month, real) {
	const values = new Float64Array(meta.geoAreas);
	for (let area = 0; area < meta.geoAreas; area++) {
		values[area] = price(type, area, month, real);
	}
	return values;
}

/** First and last months for which an area has an observation, or null if it
 *  has none at all. Scotland and Northern Ireland start well after England and
 *  Wales, so this is what explains an empty reading rather than a broken one. */
export function coverage(type, area) {
	const matrix = matrices[type];
	if (!matrix) return null;

	const offset = area * meta.nMonths;
	let first = -1;
	let last = -1;

	for (let month = 0; month < meta.nMonths; month++) {
		if (matrix[offset + month] !== MISSING) {
			if (first < 0) first = month;
			last = month;
		}
	}

	return first < 0 ? null : { first, last };
}

/** The area dropdown, grouped by tier, as one block of <option> markup.
 *
 *  Grouped so that four hundred names read as a hierarchy rather than as one
 *  run the eye has to search. The ONS code says which tier a series belongs
 *  to: K02 the UK, a 9 in second place a country, E12 a region, and E10, E11
 *  or E13 a county - shire, metropolitan, and the two halves of London. The
 *  option's value stays the area's own index, so reordering what is on screen
 *  cannot pull it out of step with the data behind it.
 */
export function areaOptions() {
	const option = (area, i) => `<option value="${i}">${area.n}</option>`;

	const tierOf = (code) => {
		if (code.startsWith('K02')) return 'uk';
		if (/^[EWSN]9/.test(code)) return 'country';
		if (code.startsWith('E12')) return 'region';
		if (/^E1[013]/.test(code)) return 'county';
		return 'other';
	};

	const indexed = meta.areas.map((area, i) => ({ area, i }));
	const inTier = (tier) => indexed
		.slice(meta.geoAreas)
		.filter((entry) => tierOf(entry.area.c) === tier)
		.sort((a, b) => a.area.n.localeCompare(b.area.n, 'en-GB'));

	// The UK leads its group rather than sorting into the middle of it: it is
	// the default selection and the whole of which the rest are parts, so a
	// reader looking for it should not have to hunt past Scotland.
	const countries = [...inTier('uk'), ...inTier('country')];

	const group = (label, entries) => (entries.length
		? `<optgroup label="${label}">` +
		  entries.map((entry) => option(entry.area, entry.i)).join('') +
		  `</optgroup>`
		: '');

	return group('Countries', countries) +
		group('Regions of England', inTier('region')) +
		group('Counties', inTier('county')) +
		group('Other series', inTier('other')) +
		`<optgroup label="Local authorities">` +
		indexed.slice(0, meta.geoAreas).map((entry) => option(entry.area, entry.i)).join('') +
		`</optgroup>`;
}

/** Convert a total percentage change into an annualised rate.
 *  Mirrors the original Shiny app, which measured years as days / 365. */
export function annualise(total, startMonth, endMonth) {
	const days = (meta.monthTimes[endMonth] - meta.monthTimes[startMonth]) / 86400;
	const years = days / 365;
	if (!Number.isFinite(total) || years <= 0) return NaN;
	return ((total / 100 + 1) ** (1 / years) - 1) * 100;
}
