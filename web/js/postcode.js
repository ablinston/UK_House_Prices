/* The postcode box: turns whatever gets typed into one of the areas the site
 * has figures for.
 *
 * The lookup is split by postcode area - SW1A 1AA is answered by
 * /data/postcodes/SW.json and nothing else is fetched - which is what keeps a
 * search to about 4 KB rather than the 2 MB the whole country comes to. Each
 * file holds the sectors in that area, the district most of each sector sits
 * in, and then every postcode in the area that is in a different district from
 * the rest of its sector, carrying its own district and its own point.
 *
 * So a postcode typed in full resolves to exactly the district ONS puts it in,
 * boundary or no boundary. Half a postcode - 'SW1A 1' - has no such entry to
 * find and falls back to its sector, which is right about 97 times in a
 * hundred; the pages name the area either way, so a visitor can see it. */

/* Lenient on purpose. The inward code is the last three characters of a
 * postcode, but only its first digit is needed to find a sector, so half a
 * postcode is enough - 'SW1A 1' and 'sw1a1aa' both land on the same one. */
const POSTCODE = /^([A-Z]{1,2}\d[A-Z\d]?)(\d)[A-Z]{0,2}$/;

/* One promise per area, kept so a second search in the same place costs
 * nothing. A failure is not kept: somebody who tries again after their
 * connection comes back should get the lookup rather than the first error for
 * ever. A 404 is kept, because an area that does not exist will not start to. */
const shards = new Map();

/* Whatever was typed, reduced to the letters and digits of a postcode. */
function normalise(text) {
	return String(text).toUpperCase().replace(/[^A-Z\d]/g, '');
}

/** The sector a typed postcode belongs to, or null if it is not one. */
export function sectorOf(text) {
	const match = POSTCODE.exec(normalise(text));
	return match ? match[1] + match[2] : null;
}

function load(area) {
	if (!shards.has(area)) {
		shards.set(area, fetch(`/data/postcodes/${area}.json`)
			.then((response) => {
				// Nothing in the country starts with those letters
				if (response.status === 404) return null;
				if (!response.ok) throw new Error(`postcodes/${area}.json: ${response.status}`);
				return response.json();
			})
			.catch((error) => {
				shards.delete(area);
				throw error;
			}));
	}
	return shards.get(area);
}

/** Resolve a typed postcode to { code, lat, lon }, or null if it is not in
 *  the data. `code` is an ONS district code, which is what meta.json keys
 *  areas by. */
export async function lookup(text) {
	const bare = normalise(text);
	const sector = sectorOf(bare);
	if (!sector) return null;

	const shard = await load(sector.match(/^[A-Z]+/)[0]);
	if (!shard) return null;

	// The whole postcode first: these are the ones their own sector would
	// place in the district next door, or over a national border.
	const entry = shard.exceptions[bare] || shard.sectors[sector];
	if (!entry) return null;

	return { code: shard.districts[entry[0]], lat: entry[1], lon: entry[2] };
}

/** The typed postcode, spaced the way one is written, for reading back. */
export function tidy(text) {
	const bare = normalise(text);
	const match = POSTCODE.exec(bare);
	if (!match) return String(text).trim();

	return `${match[1]} ${bare.slice(match[1].length)}`;
}
