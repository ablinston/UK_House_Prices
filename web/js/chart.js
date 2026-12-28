/* Price history chart for the selected area — one line per housing type.
 * uPlot is small enough to vendor and redraws fast enough to follow the
 * date sliders without dropping frames.
 *
 * Series colours come from the --series-N CSS tokens so the chart matches the
 * active theme; on a theme change the plot is rebuilt, since uPlot bakes series
 * strokes in at construction. */

const LABELS = {
	Overall: 'Overall',
	Detached: 'Detached',
	SemiDetached: 'Semi-detached',
	Terraced: 'Terraced',
	Flat: 'Flat',
};

/* One style resolution per rebuild, read eight times, rather than a separate
 * getComputedStyle call for every token. */
function themeTokens() {
	const style = getComputedStyle(document.documentElement);
	return (name, fallback) => style.getPropertyValue(name).trim() || fallback;
}

export function formatPrice(value) {
	if (!Number.isFinite(value)) return '—';
	return '£' + Math.round(value).toLocaleString('en-GB');
}

function formatAxis(value) {
	if (!Number.isFinite(value)) return '';
	if (Math.abs(value) >= 1e6) return '£' + (value / 1e6).toFixed(1) + 'm';
	return '£' + Math.round(value / 1000) + 'k';
}

/* `zoom` lets the reader drag across the plot to zoom into a period, and
 * `fill` takes the height from the container rather than fixing it - both for
 * the full chart at /chart/, where the plot is the page rather than one panel
 * on it. The two map pages ask for neither and are unchanged. */
export function createChart(container, types, { zoom = false, fill = false } = {}) {
	let plot = null;
	let lastData = null;

	function size() {
		// uPlot puts its key inside the container, under the canvas, and sizes
		// only the canvas. Taking the full height of a container with a height
		// of its own therefore pushes the key out of the bottom of it.
		const legend = container.querySelector('.u-legend');
		// Margins and all: the key has a top margin of its own, and leaving it
		// out is six pixels of the plot hanging over the edge.
		const used = legend
			? legend.offsetHeight
				+ parseFloat(getComputedStyle(legend).marginTop || 0)
				+ parseFloat(getComputedStyle(legend).marginBottom || 0)
			: 0;
		const spare = fill ? container.clientHeight - used : 0;

		return {
			width: Math.max(container.clientWidth, 240),
			height: fill ? Math.max(spare, 240) : 250,
		};
	}

	function buildOptions() {
		const token = themeTokens();
		const grid = token('--border', '#e5e8ee');
		const tick = token('--border-strong', '#d4dae3');
		const label = token('--text-subtle', '#868e9d');

		return {
			...size(),
			cursor: { drag: { x: zoom, y: false }, points: { size: 6 } },
			legend: { live: true },
			scales: { x: { time: true } },
			axes: [
				{
					stroke: label,
					grid: { stroke: grid, width: 1 },
					ticks: { stroke: tick, width: 1 },
					font: '11px Inter, system-ui, sans-serif',
				},
				{
					stroke: label,
					grid: { stroke: grid, width: 1 },
					ticks: { stroke: tick, width: 1 },
					size: 56,
					font: '11px Inter, system-ui, sans-serif',
					values: (self, splits) => splits.map(formatAxis),
				},
			],
			series: [
				{ label: 'Date' },
				...types.map((type, i) => ({
					label: LABELS[type] || type,
					stroke: token(`--series-${i}`, '#2563eb'),
					width: type === 'Overall' ? 2.2 : 1.3,
					dash: type === 'Overall' ? undefined : [4, 3],
					value: (self, raw) => formatPrice(raw),
					points: { show: false },
					spanGaps: false,
				})),
			],
		};
	}

	function build(data) {
		if (plot) plot.destroy();
		plot = new uPlot(buildOptions(), data, container);

		// There was no key to measure until it had been built once
		if (fill) plot.setSize(size());
	}

	const observer = new ResizeObserver(() => {
		if (plot) plot.setSize(size());
	});
	observer.observe(container);

	// uPlot cannot restyle in place, so rebuild when the theme flips
	window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
		if (lastData) build(lastData);
	});

	return {
		update(data) {
			lastData = data;
			if (plot) plot.setData(data);
			else build(data);
		},

		/** Back to the whole period, for the button beside a zoomable chart.
		 *  uPlot resets on a double click of its own accord; this is the same
		 *  thing for anyone who does not know that. */
		resetZoom() {
			if (!plot || !lastData) return;
			const months = lastData[0];
			plot.setScale('x', { min: months[0], max: months[months.length - 1] });
		},
	};
}
