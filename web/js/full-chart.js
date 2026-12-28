/* Entry point for the full chart at /chart/.
 *
 * The same series as the chart on the two map pages, given the whole page
 * instead of a panel, and zoomable: dragging across it narrows the period,
 * which is the one thing the date sliders on the homepage cannot do well once
 * somebody wants a single year out of thirty.
 *
 * There is no housing type control here on purpose. All five are drawn at
 * once, which is the point of the page, and uPlot's own key hides a line when
 * its name is clicked. */

import { loadMeta, loadType, isLoaded, price, areaOptions } from './data.js';
import { createChart } from './chart.js';

const DEFAULT_AREA_CODE = 'K02000001';   // United Kingdom

const el = {
	areaSelect: document.getElementById('area-select'),
	priceBasis: document.getElementById('price-basis'),
	resetZoom: document.getElementById('reset-zoom'),
	chartBack: document.getElementById('chart-back'),
	chart: document.getElementById('chart'),
	chartTitle: document.getElementById('chart-title'),
	chartStatus: document.getElementById('chart-status'),
	topbarMeta: document.getElementById('topbar-meta'),
	basisNote: document.getElementById('basis-note'),
};

const state = { area: 0, real: true };

let meta = null;
let chart = null;

function typeLabel(type) {
	return type === 'SemiDetached' ? 'Semi-detached' : type;
}

function renderChart() {
	const series = meta.types.map((type, i) => {
		const column = new Array(meta.nMonths).fill(null);
		if (!isLoaded(i)) return column;

		for (let month = 0; month < meta.nMonths; month++) {
			const value = price(i, state.area, month, state.real);
			column[month] = Number.isFinite(value) ? value : null;
		}
		return column;
	});

	chart.update([meta.monthTimes, ...series]);

	el.chartTitle.textContent =
		`Average ${state.real ? 'real' : 'nominal'} price · ${meta.areas[state.area].n}`;

	// The area travels with the link, the same way it does between the maps
	el.chartBack.href = `/?area=${encodeURIComponent(meta.areas[state.area].c)}`;
}

function wireControls() {
	el.areaSelect.addEventListener('change', () => {
		state.area = Number(el.areaSelect.value);
		renderChart();
	});

	el.priceBasis.addEventListener('change', () => {
		state.real = el.priceBasis.value === 'real';
		renderChart();
	});

	el.resetZoom.addEventListener('click', () => chart.resetZoom());
}

async function start() {
	// All five, because all five are drawn. The first one is awaited so the
	// chart appears as soon as there is a line to draw; the rest fill in.
	const first = loadType(0);
	first.catch(() => {});

	meta = await loadMeta();

	el.areaSelect.innerHTML = areaOptions();

	// Handed over from a map, or from an area's own page
	const requested = new URLSearchParams(location.search).get('area');
	const wanted = requested ? meta.areas.findIndex((area) => area.c === requested) : -1;
	const fallback = meta.areas.findIndex((area) => area.c === DEFAULT_AREA_CODE);
	state.area = wanted >= 0 ? wanted : fallback >= 0 ? fallback : 0;
	el.areaSelect.value = String(state.area);

	const last = meta.nMonths - 1;
	el.topbarMeta.textContent = `House prices to ${meta.monthLabels[last]}`;
	el.basisNote.textContent =
		`House price data runs to ${meta.monthLabels[last]}, the most recent available. ` +
		`Real prices are shown in ${meta.cpiBase} money, the latest month of CPI data.`;

	chart = createChart(el.chart, meta.types, { zoom: true, fill: true });

	await first;
	el.chartStatus.hidden = true;
	renderChart();
	wireControls();

	meta.types.forEach((_, i) => {
		if (i === 0) return;
		loadType(i).then(renderChart).catch((error) => console.error(error));
	});
}

start().catch((error) => {
	console.error(error);
	el.chartStatus.innerHTML = '<span>Could not load the prices. Please refresh to try again.</span>';
});
