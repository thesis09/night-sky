"""Rebuild the chart's main star and deep-sky catalogues from their upstream sources.

Runs in the "Rebuild star catalogues" GitHub Action (monthly), or locally:
    python tools/build_catalog.py --hyg path/to/hygdata_vNN.csv --ngc path/to/NGC.csv --addendum path/to/addendum.csv

Inputs
  HYG database (astronexus/HYG-Database, hyg/CURRENT)  - 119k stars, CC BY-SA 4.0
  OpenNGC (mattiaverga/OpenNGC)                         - deep-sky objects, CC BY-SA 4.0
  the existing data/catalog.json                        - constellation figures/boundaries (fixed by the IAU),
                                                          photo placements and the exoplanet fallback are kept as they are
Outputs (replacing the old ones)
  data/catalog.json   constellations, star names, deep-sky catalogue, photo placements
  data/stars.bin      star positions at the J2000 epoch, distance, spectral type, magnitude, colour, HIP number
  data/stars_pm.bin   proper motions (mas/yr) so the browser can place every star for the date being viewed
"""
import argparse, base64, csv, json, math, os, re, sys, time
import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DATA = os.path.join(ROOT, 'data')
BASE_EPOCH = 2000.0          # HYG positions are J2000; the browser adds proper motion for the viewed date


# HYG stores proper motion in a field that tops out at 9999.99 mas/yr. Stars faster than that need the real value.
# Source: Hipparcos, the new reduction (van Leeuwen 2007, A&A 474, 653), which HYG itself is built from.
PM_CAP = 9999.99
PM_FIX = {87937: (-798.58, 10328.12)}   # Barnard's Star: pmRA*cos(dec), pmDec in mas/yr


def build_stars(hyg_path, cons):
    con_idx = {c[0]: i for i, c in enumerate(cons)}

    def con_index(c):
        if c in con_idx:
            return con_idx[c]
        for k, i in con_idx.items():
            if k.startswith(c):
                return i
        return 255

    rows = [r for r in csv.DictReader(open(hyg_path, newline='', encoding='utf-8')) if r['proper'] != 'Sol']
    rows.sort(key=lambda r: float(r['mag']))
    N = len(rows)
    ra_a = np.zeros(N, np.float32); de_a = np.zeros(N, np.float32)
    mag_a = np.zeros(N, np.int16); ci_a = np.zeros(N, np.int8)
    dist_a = np.zeros(N, np.uint16); sp_a = np.zeros(N, np.uint16)
    hip_a = np.zeros(N, np.uint32); con_a = np.zeros(N, np.uint8)
    pmra_a = np.zeros(N, np.float32); pmde_a = np.zeros(N, np.float32)
    spect_tab, spect_idx, named = [], {}, []
    for i, r in enumerate(rows):
        ra_a[i] = math.radians(float(r['ra']) * 15) % (2 * math.pi)
        de_a[i] = math.radians(float(r['dec']))
        pmra_a[i] = float(r['pmra'] or 0)        # mas/yr, already multiplied by cos(dec)
        pmde_a[i] = float(r['pmdec'] or 0)
        if abs(pmra_a[i]) >= PM_CAP - 0.01 or abs(pmde_a[i]) >= PM_CAP - 0.01:
            hip = int(r['hip']) if r['hip'] else 0
            if hip in PM_FIX:
                pmra_a[i], pmde_a[i] = PM_FIX[hip]
            else:
                print(f"WARNING: star HIP {hip} {r['proper'] or r['gl']} has a capped proper motion ({r['pmra']}, {r['pmdec']}); add it to PM_FIX")
        mag_a[i] = int(round(float(r['mag']) * 100))
        ci = r['ci']
        ci_a[i] = -128 if ci == '' else max(-127, min(127, int(round(float(ci) * 50))))
        d = float(r['dist'] or 0)
        if 0 < d < 99999:
            dist_a[i] = max(1, min(65535, int(round((math.log10(d) + 1) / 6 * 65535))))
        s = r['spect'].strip()
        if s not in spect_idx:
            spect_idx[s] = len(spect_tab); spect_tab.append(s)
        sp_a[i] = spect_idx[s]
        hip_a[i] = int(r['hip']) if r['hip'] else 0
        con_a[i] = con_index(r['con']) if r['con'] else 255
        if r['proper'] or r['bayer'] or r['flam'] or r['var'] or r['gl']:
            rec = [i, r['proper'], r['bayer'], r['flam'], r['var']]
            if r['var'] and r['var_min'] and r['var_max']:
                rec += [round(float(r['var_max']), 2), round(float(r['var_min']), 2)]
            else:
                rec += [None, None]
            rec += [r['hd'] or '', r['gl'] or '']
            named.append(rec)
    buf = ra_a.tobytes() + de_a.tobytes() + dist_a.tobytes() + sp_a.tobytes() + mag_a.tobytes() + con_a.tobytes() + ci_a.tobytes()
    buf += b'\0' * ((4 - len(buf) % 4) % 4)
    buf += hip_a.tobytes()
    return N, buf, pmra_a.tobytes() + pmde_a.tobytes(), spect_tab, named


def hms(s):
    h, m, sec = s.split(':'); return (float(h) + float(m) / 60 + float(sec) / 3600) * 15

def dms(s):
    sg = -1 if s.startswith('-') else 1
    d, m, sec = s.lstrip('+-').split(':'); return sg * (float(d) + float(m) / 60 + float(sec) / 3600)

def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None

PREFIX = [('NGC', 'NGC '), ('IC', 'IC '), ('B', 'Barnard '), ('C', 'Caldwell '), ('Mel', 'Melotte '), ('Cl', 'Collinder '),
          ('H', 'Harvard '), ('HCG', 'HCG '), ('PGC', 'PGC '), ('UGC', 'UGC '), ('ESO', 'ESO ')]

def nice(name):
    m = re.match(r'^([A-Za-z]+)(\d+)(.*)$', name)
    if not m: return name
    p, n, rest = m.groups()
    if p == 'ESO': return 'ESO ' + n + rest
    if p == 'MWSC': return 'MWSC ' + str(int(n))
    for a, b in PREFIX:
        if p == a: return b + str(int(n)) + rest
    return name


def load_dso(paths, prev):
    """prev: the current catalogue's deep-sky rows by id. Upstream corrections are accepted, but an object is
    never dropped, and a value is never blanked, just because the new upstream file left that field empty."""
    dso = []; stats = {'kept_prev': 0, 'filled': 0}
    for fn in paths:
        rows = list(csv.reader(open(fn, newline='', encoding='utf-8'), delimiter=';'))
        h = rows[0]
        for x in rows[1:]:
            d = dict(zip(h, x))
            t = d.get('Type', '')
            if t in ('Dup', 'NonEx', 'Nova', '*'): continue
            if t == 'Other' and not d.get('M'): continue
            if t == '**' and not d.get('M'): continue
            if not d.get('RA') or not d.get('Dec'): continue
            v = num(d.get('V-Mag')); b = num(d.get('B-Mag'))
            mag = v if v is not None else b
            maj = num(d.get('MajAx')); mi = num(d.get('MinAx')); pa = num(d.get('PosAng'))
            old = prev.get(nice(d['Name']))
            if old:
                filled = False
                if mag is None and old[8] is not None: mag = old[8]; filled = True
                if maj is None and old[5] is not None: maj = old[5]; filled = True
                stats['filled'] += filled
            M = int(d['M']) if d.get('M') else None
            common = d.get('Common names', '')
            keep = (M or common or (mag is not None and mag <= 12.0)
                    or (t in ('HII', 'EmN', 'RfN', 'Neb', 'SNR', 'Cl+N', 'DrkN', 'PN', 'OCl', 'GCl', '*Ass') and maj and maj >= 4)
                    or (t in ('PN', 'GCl', 'OCl') and mag is not None and mag <= 13))
            if not keep and old: keep = True; stats['kept_prev'] += 1
            if not keep: continue
            dso.append({'id': nice(d['Name']), 'raw': d['Name'], 'type': t, 'ra': hms(d['RA']), 'dec': dms(d['Dec']), 'con': d.get('Const', ''),
                        'maj': maj, 'min': mi, 'pa': pa, 'mag': mag, 'hub': d.get('Hubble', ''), 'M': M, 'common': common,
                        'z': num(d.get('Redshift')), 'rv': num(d.get('RadVel')), 'ngcx': d.get('NGC', ''), 'icx': d.get('IC', '')})
    print(f"deep-sky: kept {stats['kept_prev']} objects and refilled {stats['filled']} blank values from the previous catalogue")
    return dso


def sep(a1, d1, a2, d2):
    a1, d1, a2, d2 = map(math.radians, (a1, d1, a2, d2))
    return math.degrees(math.acos(max(-1, min(1, math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(a1 - a2)))))


def match_photos(dso, tex):
    """Link each deep-sky object to one of the existing photos (tex = catalog.json 'tex': [corners, credit, maxBrightness, name])."""
    names = [t[3] for t in tex]
    by_name = {n: k for k, n in enumerate(names)}

    def key(stem):
        return re.sub(r'(-vasey|-trev|-dss|-sdss2?|-2mass|-darkskies|dumont|oleg|spano|h)$', '', stem)

    nm = {}
    for k, n in enumerate(names):
        s = key(n)
        m = re.match(r'^m(\d+)$', s)
        if m: nm.setdefault(('M', int(m.group(1))), k); continue
        m = re.match(r'^n(\d+)(?:-(\d+))?', s)
        if m:
            nm.setdefault(('NGC', int(m.group(1))), k)
            if m.group(2):
                a, b = m.group(1), m.group(2)
                nm.setdefault(('NGC', int(a[:len(a) - len(b)] + b)), k)
            continue
        m = re.match(r'^ic(\d+)', s)
        if m: nm.setdefault(('IC', int(m.group(1))), k)
    if 'pleiades' in by_name: nm[('M', 45)] = by_name['pleiades']
    if 'etaCarinae' in by_name: nm[('NGC', 3372)] = by_name['etaCarinae']

    def contains(c, ra, dec):
        cra = math.degrees(math.atan2(sum(math.sin(math.radians(p[0])) for p in c), sum(math.cos(math.radians(p[0])) for p in c)))
        cde = sum(p[1] for p in c) / 4
        rad = max(sep(cra, cde, p[0], p[1]) for p in c)
        return sep(cra, cde, ra, dec) < rad * 0.62, rad

    for o in dso:
        k = nm.get(('M', o['M'])) if o['M'] else None
        m = re.match(r'^(NGC|IC)(\d+)', o['raw'])
        if k is None and m: k = nm.get((m.group(1), int(m.group(2))))
        if k is None and o['raw'] == 'ESO056-115': k = by_name.get('lmc_01')
        if k is None and o['M'] == 87: k = by_name.get('virgo_cluster')
        if k is None and (o['M'] or o['common']):
            best = None
            for j, t in enumerate(tex):
                ok, rad = contains(t[0], o['ra'], o['dec'])
                if ok and (best is None or rad < best[1]): best = (j, rad)
            if best and best[1] < 3.5: k = best[0]
        o['tex'] = k


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--hyg', required=True); ap.add_argument('--ngc', required=True); ap.add_argument('--addendum', required=True)
    ap.add_argument('--hyg-version', default='')
    a = ap.parse_args()
    cat = json.load(open(os.path.join(DATA, 'catalog.json'), encoding='utf-8'))

    N, buf, pmbuf, spect, named = build_stars(a.hyg, cat['cons'])
    if N < 100000 or N > 200000:
        sys.exit(f'Refusing to write: HYG gave {N} stars, expected about 119,000')
    dso = load_dso([a.ngc, a.addendum], {r[0]: r for r in cat['dso']})
    if len(dso) < 1500:
        sys.exit(f'Refusing to write: OpenNGC gave only {len(dso)} kept objects')
    match_photos(dso, cat['tex'])

    cat['starCount'] = N; cat['spect'] = spect; cat['named'] = named; cat['epoch'] = BASE_EPOCH
    cat['dso'] = [[o['id'], o['type'], round(o['ra'], 5), round(o['dec'], 5), o['con'], o['maj'], o['min'], o['pa'], o['mag'], o['hub'], o['M'],
                   o['common'], o['z'], o['rv'], o['tex'], o['ngcx'], o['icx']] for o in dso]
    cat['sources'] = {'stars': 'HYG database ' + (a.hyg_version or os.path.basename(a.hyg)), 'dso': 'OpenNGC', 'built': time.strftime('%Y-%m-%d')}

    json.dump(cat, open(os.path.join(DATA, 'catalog.json'), 'w', encoding='utf-8'), separators=(',', ':'))
    open(os.path.join(DATA, 'stars.bin'), 'wb').write(buf)
    open(os.path.join(DATA, 'stars_pm.bin'), 'wb').write(pmbuf)
    print(f'{N:,} stars, {len(named):,} named, {len(dso):,} deep-sky objects, '
          f'{sum(1 for o in dso if o["tex"] is not None)} with photos, epoch J{BASE_EPOCH}')


if __name__ == '__main__':
    main()
