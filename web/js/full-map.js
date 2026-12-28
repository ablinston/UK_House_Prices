/* Entry point for the full detail map at /map/.
 *
 * The same data and the same choropleth as the homepage, drawn over a street
 * basemap and zoomable down into it. There is no chart and no stats table:
 * this page is the map, and an area's own page is one link away from it.
 *
 * It carries its own controls rather than sharing main.js because what it
 * shows is a subset - main.js addresses a chart, a stats table and a data
 * table that are not on this page at all. */

import { loadMeta, loadType, isLoaded, price, growth, growthByArea, priceByArea, coverage } from './data.js';
import { createMap } from './map-canvas.js';
import { createChart } from './chart.js';
import { sectorOf, lookup, tidy } from './postcode.js';

const DEFAULT_AREA_CODE = 'K02000001';   // United Kingdom
const DEFAULT_START = '2005-01';
const THUMB = 16;                        // matches the slider thumb in style.css

/* One level finer again in tile terms, which is where street names appear.
 * Further in than this the boundaries are the limit: they are the generalised
 * release, drawn to a few hundred metres rather than to the kerb. */
const DETAIL_ZOOM = 16;

/* Where a postcode lands: close enough for the streets around it to be named,
 * far enough out to still show which district it is in. */
const POSTCODE_ZOOM = 14;

const el = {
	startSlider: document.getElementById('start-month'),
	endSlider: document.getElementById('end-month'),
	startLabel: document.getElementById('start-label'),
	endLabel: document.getElementById('end-label'),
	rangeFill: document.getElementById('range-fill'),
	houseType: document.getElementById('house-type'),
	priceBasis: document.getElementById('price-basis'),
	mapModes: document.querySelectorAll('input[name="map-mode"]'),
	mapEl: document.getElementById('map'),
	mapStatus: document.getElementById('map-status'),
	legend: document.getElementById('legend'),
	legendTitle: document.getElementById('legend-title'),
	legendRamp: document.querySelector('.legend-ramp'),
	legendMin: document.getElementById('legend-min'),
	legendMax: document.getElementById('legend-max'),
	chart: document.getElementById('chart'),
	chartTitle: document.getElementById('chart-title'),
	headline: document.getElementById('headline'),
	headlineArea: document.getElementById('headline-area'),
	headlineValue: document.getElementById('headline-value'),
	headlineLabel: document.getElementById('headline-label'),
	areaPageLink: document.getElementById('area-page-link'),
	areaPageHref: document.getElementById('area-page-href'),
	areaPageName: document.getElementById('area-page-name'),
	postcodeForms: document.querySelectorAll('form.postcode'),
	mapLink: document.getElementById('map-link'),
	chartLink: document.getElementById('chart-link'),
	topbarMeta: document.getElementById('topbar-meta'),
	basisNote: document.getElementById('basis-note'),
};

const state = { start: 0, end: 0, type: 0, real: true, area: 0, mapMode: 'change' };

let meta = null;
let mapView = null;
let chart = null;
let frame = null;
let requestedArea = false;
let areaPages = null;

function formatPercent(value, digits = 1) {
	if (!Number.isFinite(value)) return '—';
	return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

function formatMoney(value, compact = false) {
	if (!Number.isFinite(value)) return '—';
	if (!compact) return `£${Math.round(value).toLocaleString('en-GB')}`;
	if (value >= 1e6) return `£${(value / 1e6).toFixed(1)}m`;
	if (value >= 1e3) return `£${Math.round(value / 1e3)}k`;
	return `£${Math.round(value)}`;
}

function typeLabel(type) {
	return type === 'SemiDetached' ? 'Semi-detached' : type;
}

function toneOf(value) {
	if (!Number.isFinite(value)) return 'none';
	return value >= 0 ? 'up' : 'down';
}

function basisLabel() {
	const measure = state.mapMode === 'price' ? 'average price' : 'change';
	return `${state.real ? 'Real' : 'Nominal'} ${measure} · ${typeLabel(meta.types[state.type])}`;
}

/* ---------- rendering ---------- */

function renderRange() {
	el.startLabel.textContent = meta.monthLabels[state.start];
	el.endLabel.textContent = meta.monthLabels[state.end];

	const last = Math.max(meta.nMonths - 1, 1);
	const from = (state.start / last) * 100;
	const to = (state.end / last) * 100;
	const span = to - from;

	el.rangeFill.style.left = `calc(${from}% + ${(0.5 - from / 100) * THUMB}px)`;
	el.rangeFill.style.width = `calc(${span}% - ${(span / 100) * THUMB}px)`;
}

function renderMap() {
	const showPrice = state.mapMode === 'price';
	const values = showPrice
		? priceByArea(state.type, state.end, state.real)
		: growthByArea(state.type, state.start, state.end, state.real);

	const domain = mapView.setValues(values, state.mapMode);
	el.legendTitle.textContent = basisLabel();

	if (domain !== null) {
		el.legend.hidden = false;
		el.legendRamp.classList.toggle('is-sequential', showPrice);
		el.legendMin.textContent = showPrice
			? formatMoney(domain.lo, true)
			: formatPercent(domain.lo, 0);
		el.legendMax.textContent = showPrice
			? formatMoney(domain.hi, true)
			: formatPercent(domain.hi, 0);
	}
}

function renderHeadline() {
	const loaded = isLoaded(state.type);
	const total = loaded ? growth(state.type, state.area, state.start, state.end, state.real) : NaN;

	el.headlineValue.className = `headline-value ${toneOf(total)}`;
	el.headlineArea.textContent = meta.areas[state.area].n;

	const basis = state.real ? 'Real' : 'Nominal';
	const period = `${meta.monthLabels[state.start]} to ${meta.monthLabels[state.end]}`;

	if (Number.isFinite(total)) {
		el.headlineValue.textContent = formatPercent(total);
		el.headlineLabel.textContent =
			`${basis} change · ${typeLabel(meta.types[state.type])} · ${period}`;
		return;
	}

	el.headlineValue.textContent = loaded ? 'No data for this period' : 'Loading…';

	const span = loaded ? coverage(state.type, state.area) : null;
	el.headlineLabel.textContent = span
		? `${meta.areas[state.area].n} records run from ${meta.monthLabels[span.first]} to ${meta.monthLabels[span.last]}`
		: `${basis} change · ${typeLabel(meta.types[state.type])} · ${period}`;
}

function renderChart() {
	const length = state.end - state.start + 1;
	const xs = meta.monthTimes.slice(state.start, state.end + 1);

	const series = meta.types.map((type, i) => {
		const column = new Array(length).fill(null);
		if (!isLoaded(i)) return column;

		for (let month = state.start; month <= state.end; month++) {
			const value = price(i, state.area, month, state.real);
			column[month - state.start] = Number.isFinite(value) ? value : null;
		}
		return column;
	});

	chart.update([xs, ...series]);

	el.chartTitle.textContent =
		`Average ${state.real ? 'real' : 'nominal'} price · ${meta.areas[state.area].n}`;
}

/* The other map, with whatever is selected here carried over. The markup
 * keeps the bare URL so a crawler still follows one link to one page; the
 * query is only ever added for a reader who has chosen something. */
function renderMapLink() {
	if (!meta) return;

	const area = encodeURIComponent(meta.areas[state.area].c);
	el.mapLink.href = `/?area=${area}`;
	el.chartLink.href = `/chart/?area=${area}`;
}

/* Which areas have a page of their own. Absent until the fetch lands, and
 * absent for good if it fails, in which case the link never appears. */
function renderAreaPageLink() {
	if (!meta || !areaPages) return;

	const page = areaPages[meta.areas[state.area].c];
	el.areaPageLink.hidden = !page;
	if (!page) return;

	el.areaPageHref.href = page;
	el.areaPageName.textContent = meta.areas[state.area].n;
}

function schedule(work) {
	return document.hidden ? setTimeout(work, 0) : requestAnimationFrame(work);
}

function render() {
	if (frame) return;
	frame = schedule(() => {
		frame = null;
		renderRange();
		renderMap();
		renderHeadline();
		renderChart();
		renderAreaPageLink();
	});
}

/* ---------- interaction ---------- */

function setArea(area, fromMap = false) {
	if (!meta) return;
	state.area = area;
	mapView.setSelected(area < meta.geoAreas ? area : null);
	renderHeadline();
	renderChart();
	renderAreaPageLink();
	renderMapLink();

	// The reading is below the map on a phone, so without this a tap can look
	// like it did nothing. 'nearest' does nothing at all on a wide screen,
	// where the panel is beside the map and already in view.
	if (!fromMap) return;
	el.headline.scrollIntoView({
		behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
		block: 'nearest',
	});
}


/* ---------- postcode ---------- */

/* The box says which area it landed on rather than just selecting it. That
 * matters here: the lookup is by postcode sector, and a sector that straddles
 * a boundary resolves to the district most of it sits in, so around one
 * postcode in thirty belongs to the area next door. Never to the wrong
 * country, though - those sectors are held postcode by postcode. */
async function findPostcode(event) {
	event.preventDefault();

	const form = event.currentTarget;
	const input = form.querySelector('input');
	const note = form.querySelector('.postcode-note');

	const typed = input.value.trim();
	const sector = sectorOf(typed);

	if (!sector) {
		note.textContent = typed ? 'That does not look like a UK postcode.' : '';
		return;
	}

	note.textContent = 'Looking up…';

	let found;
	try {
		found = await lookup(typed);
	} catch (error) {
		note.textContent = 'Could not load the postcode data. Please try again.';
		return;
	}

	const area = found ? meta.areas.findIndex((entry) => entry.c === found.code) : -1;

	if (area < 0) {
		note.textContent = found
			? 'There are no figures for that area.'
			: 'No match for that postcode.';
		return;
	}

	// Here the point itself is known, not just the area it falls in, so the
	// map goes to the postcode rather than to the middle of a district.
	mapView.flyTo(found.lat, found.lon, POSTCODE_ZOOM);

	setArea(area, true);
	note.textContent = `${tidy(typed)} is in ${meta.areas[area].n}`;
}

function describeArea(area) {
	if (!meta) return '';

	const reading = state.mapMode === 'price'
		? formatMoney(price(state.type, area, state.end, state.real))
		: formatPercent(growth(state.type, area, state.start, state.end, state.real));

	return `<b>${meta.areas[area].n}</b><br><span class="tip-value">${reading}</span>`;
}

function applyMapMode() {
	el.mapEl.setAttribute('aria-label', state.mapMode === 'price'
		? 'Street map of the UK with local authorities coloured by average house price'
		: 'Street map of the UK with local authorities coloured by house price change');
}

function wireControls() {
	for (const form of el.postcodeForms) form.addEventListener('submit', findPostcode);

	el.startSlider.addEventListener('input', () => {
		state.start = Math.min(Number(el.startSlider.value), state.end - 1);
		el.startSlider.value = String(state.start);
		render();
	});

	el.endSlider.addEventListener('input', () => {
		state.end = Math.max(Number(el.endSlider.value), state.start + 1);
		el.endSlider.value = String(state.end);
		render();
	});

	el.houseType.addEventListener('change', async () => {
		state.type = Number(el.houseType.value);
		await loadType(state.type);
		render();
	});

	el.priceBasis.addEventListener('change', () => {
		state.real = el.priceBasis.value === 'real';
		render();
	});

	for (const radio of el.mapModes) {
		radio.addEventListener('change', () => {
			if (!radio.checked) return;
			state.mapMode = radio.value;
			applyMapMode();
			renderMap();
		});
	}
}

/* ---------- startup ---------- */

function monthKey(index) {
	const [year, month] = meta.months.start.split('-').map(Number);
	const date = new Date(Date.UTC(year, month - 1 + index, 1));
	return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}`;
}

/* "Click any area" is wrong advice on a phone. The media query gets it right
 * up front; the touch listener then catches anything it misjudged, such as a
 * laptop with a touchscreen. */
function useTapWording() {
	// One of them sits mid-sentence, so the case has to survive the swap
	for (const node of document.querySelectorAll('.pointer-verb')) {
		node.textContent = node.textContent === 'Click' ? 'Tap' : 'tap';
	}
}

function applyPointerVerb() {
	if (window.matchMedia('(pointer: coarse)').matches) {
		useTapWording();
		return;
	}
	window.addEventListener('touchstart', useTapWording, { once: true, passive: true });
}

function populateControls() {
	el.houseType.innerHTML = meta.types
		.map((type, i) => `<option value="${i}">${typeLabel(type)}</option>`)
		.join('');

	const last = meta.nMonths - 1;
	for (const slider of [el.startSlider, el.endSlider]) {
		slider.min = '0';
		slider.max = String(last);
	}

	let defaultStart = 0;
	for (let i = 0; i <= last; i++) {
		if (monthKey(i) === DEFAULT_START) { defaultStart = i; break; }
	}

	state.start = defaultStart;
	state.end = last;
	el.startSlider.value = String(state.start);
	el.endSlider.value = String(state.end);

	// The homepage hands an area over the same way, so a link from there to
	// here keeps whatever was selected
	const requested = new URLSearchParams(location.search).get('area');
	const wanted = requested ? meta.areas.findIndex((area) => area.c === requested) : -1;
	requestedArea = wanted >= 0 && wanted < meta.geoAreas;
	const defaultArea = meta.areas.findIndex((area) => area.c === DEFAULT_AREA_CODE);
	state.area = wanted >= 0 ? wanted : defaultArea >= 0 ? defaultArea : 0;

	// Browsers restore checked radios across a reload, so the toggle is read
	// rather than assumed
	renderMapLink();

	const checked = Array.from(el.mapModes).find((radio) => radio.checked);
	if (checked) state.mapMode = checked.value;
	applyMapMode();

	el.topbarMeta.textContent = `House prices to ${meta.monthLabels[last]}`;
	el.basisNote.textContent =
		`House price data runs to ${meta.monthLabels[last]}, the most recent available. ` +
		`Real prices are shown in ${meta.cpiBase} money, the latest month of CPI data.`;
}

async function start() {
	mapView = createMap('map', {
		onSelect: (area) => setArea(area, true),
		describe: describeArea,
		basemap: true,
		maxZoom: DETAIL_ZOOM,
		onContextLost: () => {
			el.mapStatus.hidden = false;
			el.mapStatus.innerHTML =
				'<span>The map display was interrupted. Refresh the page to restore it.</span>';
		},
	});

	// The selected housing type first, so the map is usable as early as
	// possible; the rest follow once the page has settled.
	const pricesReady = loadType(state.type);
	pricesReady.catch(() => {});

	applyPointerVerb();

	meta = await loadMeta();
	populateControls();

	chart = createChart(el.chart, meta.types);

	await pricesReady;

	mapView.whenReady(() => {
		el.mapStatus.hidden = true;
		mapView.setSelected(state.area < meta.geoAreas ? state.area : null);

		// Handed an area by the homepage, this map opens on it. A street map
		// of the whole country is the one view it has no use for.
		if (requestedArea) mapView.fitArea(state.area);

		render();
	});

	wireControls();
	render();

	// The other housing types are only wanted by the chart, so they come in
	// behind the first paint rather than holding the map up for 1.1 MB.
	const loadRemaining = () => {
		meta.types.forEach((_, i) => {
			if (i === state.type) return;
			loadType(i).then(() => render()).catch((error) => console.error(error));
		});
	};

	if ('requestIdleCallback' in window) requestIdleCallback(loadRemaining, { timeout: 2500 });
	else setTimeout(loadRemaining, 500);

	// Last, and its rejection swallowed: a failure here costs the link through
	// to the area's own page rather than the map.
	fetch('/data/pages.json')
		.then((response) => (response.ok ? response.json() : null))
		.then((loaded) => {
			areaPages = loaded;
			renderAreaPageLink();
		})
		.catch(() => {});
}

start().catch((error) => {
	console.error(error);
	el.mapStatus.innerHTML = '<span>Could not load the data. Please refresh to try again.</span>';
});
