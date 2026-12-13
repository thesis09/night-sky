"""Build Gaia star tiles for the Night Sky chart.

Runs in the "Build Gaia star tiles" GitHub Action (weekly, and by hand) or locally (pip install astroquery numpy).
Uses the newest Gaia release that the ESA archive can query (DR4, then DR3), downloads every star with
GMIN <= G < GLIM, and writes compact binary tiles plus data/gaia/index.json.

If the tiles on the site were already built from that release with the same limit, it does nothing,
so the weekly run only does real work when ESA publishes something new.

Tile layout, version 2 (little-endian):
  uint32 N, uint32 version (=2),
  uint64 source_id[N], float32 ra_rad[N], float32 dec_rad[N]   (at the catalogue's reference epoch)
  float32 parallax_mas[N] (NaN if none), float32 pmra_mas_yr[N] (includes cos dec), float32 pmdec_mas_yr[N],
  int16 G*1000[N], int16 BP-RP*1000[N] (-32768 if none)
Stars inside a tile are sorted by G. The browser moves each star to the date being viewed.
"""
import json, math, os, sys, time
import numpy as np

GLIM = float(os.environ.get('GLIM') or '12.0')
FORCE = os.environ.get('FORCE', '').lower() in ('1', 'true', 'yes')
GMIN = 8.0                      # brighter stars come from the main (HYG) catalogue already
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'gaia')
BAND = 10                       # degrees of declination per band
FORMAT_VERSION = 2
RELEASES = [('DR4', 'gaiadr4.gaia_source'), ('DR3', 'gaiadr3.gaia_source')]   # newest first


def gaia():
    from astroquery.gaia import Gaia
    Gaia.ROW_LIMIT = -1
    return Gaia


MISSING = ('does not exist', 'not found', 'unknown table', 'cannot find', 'no such table', 'not exist')


class ArchiveUnavailable(Exception):
    pass


def probe(table, tries=6):
    """Tiny asynchronous query. Returns the reference epoch, None if the table doesn't exist,
    or raises ArchiveUnavailable if the archive kept failing for other reasons (overload, maintenance)."""
    q = f"SELECT TOP 1 source_id, ra, dec, ref_epoch, phot_g_mean_mag, bp_rp, parallax, pmra, pmdec FROM {table}"
    for k in range(tries):
        try:
            t = gaia().launch_job_async(q).get_results()
            cols = {c.lower(): c for c in t.colnames}
            return float(t[cols['ref_epoch']][0])
        except Exception as e:
            msg = str(e).lower()
            if any(m in msg for m in MISSING):
                return None
            wait = 60 * (k + 1)
            print(f'  archive error for {table} ({str(e)[:160].strip()}); retrying in {wait} s', flush=True)
            time.sleep(wait)
    raise ArchiveUnavailable(table)


def pick_release():
    """Newest release that exists. A busy archive is never mistaken for a missing release."""
    for name, table in RELEASES:
        epoch = probe(table)
        if epoch is None:
            print(f'Gaia {name} is not in the archive yet', flush=True)
            continue
        print(f'Using Gaia {name} ({table}), reference epoch J{epoch}', flush=True)
        return name, table, epoch
    sys.exit('No Gaia release could be found in the archive')


def tiles_for_band(d0, d1):
    return max(1, round(36 * math.cos(math.radians((d0 + d1) / 2))))


def sep(a1, b1, a2, b2):
    a1, b1, a2, b2 = map(math.radians, (a1, b1, a2, b2))
    return math.degrees(math.acos(max(-1, min(1, math.sin(b1) * math.sin(b2) + math.cos(b1) * math.cos(b2) * math.cos(a1 - a2)))))


def write_band(out, index, d0, d1, sid, ra, de, g, bprp, plx, pmra, pmde):
    """Split one declination band into RA tiles and write them. ra/de in degrees at the reference epoch."""
    n = tiles_for_band(d0, d1); added = 0
    rbin = np.minimum((ra / 360.0 * n).astype(int), n - 1)
    for k in range(n):
        m = rbin == k
        if not m.any():
            continue
        o = np.argsort(g[m])
        cnt = int(m.sum())
        bb = bprp[m][o]
        parts = [np.array([cnt, FORMAT_VERSION], dtype=np.uint32), sid[m][o].astype(np.uint64),
                 np.radians(ra[m][o]).astype(np.float32), np.radians(de[m][o]).astype(np.float32),
                 plx[m][o].astype(np.float32), pmra[m][o].astype(np.float32), pmde[m][o].astype(np.float32),
                 np.round(g[m][o] * 1000).astype(np.int16), np.where(np.isnan(bb), -32768, np.round(bb * 1000)).astype(np.int16)]
        name = f'b{d0 + 90:03d}_{k:02d}.bin'
        with open(os.path.join(out, name), 'wb') as f:
            for p in parts:
                f.write(p.tobytes())
        ra0, ra1 = k * 360.0 / n, (k + 1) * 360.0 / n
        cra, cde = (ra0 + ra1) / 2, (d0 + d1) / 2
        rad = max(sep(cra, cde, a, b) for a in (ra0, ra1) for b in (d0, d1)) + 0.2
        index['tiles'].append({'f': name, 'ra': round(cra, 4), 'dec': cde, 'r': round(rad, 3), 'n': cnt, 'gmin': round(float(g[m].min()), 2)})
        added += cnt
    return n, added


def band_query(table, d0, d1, tries=5):
    q = (f"SELECT source_id, ra, dec, phot_g_mean_mag, bp_rp, parallax, pmra, pmdec FROM {table} "
         f"WHERE phot_g_mean_mag >= {GMIN} AND phot_g_mean_mag < {GLIM} AND dec >= {d0} AND dec < {d1}")
    for k in range(tries):
        try:
            return gaia().launch_job_async(q).get_results()
        except Exception as e:
            print(f'  query failed ({str(e)[:200]}); retrying in {60 * (k + 1)} s', flush=True)
            time.sleep(60 * (k + 1))
    raise ArchiveUnavailable(f'{table} band {d0}..{d1}')


def main():
    try:
        release, table, epoch = pick_release()
    except ArchiveUnavailable as e:
        # ESA outage or overload: not our failure. Keep the current tiles; the next scheduled run tries again.
        print(f'::warning::The Gaia archive is unavailable right now ({e}); the existing tiles were kept. The next scheduled run will try again.')
        return
    idx_path = os.path.join(OUT, 'index.json')
    if os.path.exists(idx_path) and not FORCE:
        old = json.load(open(idx_path))
        if old.get('release') == release and old.get('glim') == GLIM and old.get('format') == FORMAT_VERSION:
            print(f'Tiles are already Gaia {release} to G {GLIM}: nothing to do.')
            return
    tmp = OUT + '.new'
    if os.path.exists(tmp):
        for f in os.listdir(tmp): os.remove(os.path.join(tmp, f))
    os.makedirs(tmp, exist_ok=True)
    index = {'source': f'Gaia {release} (ESA/Gaia/DPAC)', 'release': release, 'format': FORMAT_VERSION,
             'gmin': GMIN, 'glim': GLIM, 'epoch': epoch, 'built': time.strftime('%Y-%m-%d'), 'tiles': []}
    total = 0
    # tiles go into a scratch folder and replace the old set only when every band succeeded
    for d0 in range(-90, 90, BAND):
        d1 = d0 + BAND
        print(f'Dec {d0}..{d1}', flush=True)
        try:
            t = band_query(table, d0, d1)
        except ArchiveUnavailable as e:
            print(f'::warning::The Gaia archive stopped answering ({e}); the existing tiles were kept. The next scheduled run will try again.')
            return
        names = {c.lower(): c for c in t.colnames}

        def col(name, dtype=np.float64):
            c = t[names[name]]
            if dtype is np.float64 and hasattr(c, 'filled'):
                c = c.filled(np.nan)
            return np.array(c, dtype=dtype)
        pmra = np.nan_to_num(col('pmra')); pmde = np.nan_to_num(col('pmdec'))
        n, added = write_band(tmp, index, d0, d1, col('source_id', np.uint64), col('ra') % 360.0, col('dec'), col('phot_g_mean_mag'),
                              col('bp_rp'), col('parallax'), pmra, pmde)
        total += added
        print(f'  {added:,} stars in {n} tiles', flush=True)
    if total < 100000:
        sys.exit(f'Only {total:,} stars came back; keeping the existing tiles')
    index['count'] = total
    with open(os.path.join(tmp, 'index.json'), 'w') as f:
        json.dump(index, f, separators=(',', ':'))
    # swap the finished set in
    if os.path.isdir(OUT):
        for f in os.listdir(OUT): os.remove(os.path.join(OUT, f))
        os.rmdir(OUT)
    os.rename(tmp, OUT)
    print(f'Done: Gaia {release}, {total:,} stars in {len(index["tiles"])} tiles (reference epoch J{epoch})')


if __name__ == '__main__':
    main()
