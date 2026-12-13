"""Refresh facts that change as discoveries are made (run by the "Update sky data" workflow).

Currently: the number of known moons of each planet and Pluto, read from JPL's
"Planetary Satellite Discovery Circumstances" list (https://ssd.jpl.nasa.gov/sats/discovery.html).
Writes data/facts.json. If the page can't be read or looks wrong, the existing file is kept.
"""
import html, json, os, re, sys, time, urllib.request

URL = 'https://ssd.jpl.nasa.gov/sats/discovery.html'
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'facts.json')
BODIES = ['Mars', 'Jupiter', 'Saturn', 'Uranus', 'Neptune']   # always on JPL's list
OPTIONAL = ['Pluto']                                          # listed as a dwarf planet; used when found

def main():
    old = json.load(open(OUT)) if os.path.exists(OUT) else {}
    try:
        req = urllib.request.Request(URL, headers={'User-Agent': 'night-sky-data-bot (GitHub Actions)'})
        page = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'replace')
    except Exception as e:
        print('Could not download the JPL list, keeping existing facts:', e); return
    text = html.unescape(re.sub(r'<[^>]+>', ' ', page))
    moons = {m.group(1): int(m.group(2)) for m in re.finditer(r'Satellites of\s+(?:\(\d+\)\s*)?([A-Z][a-z]+)\s*:\s*(\d+)', text)}
    missing = [b for b in BODIES if b not in moons]
    # sanity: every body present, Mars has 2, and no count fell below what we had (discoveries don't disappear)
    prev = (old.get('moons') or {})
    bad = missing or moons.get('Mars') != 2 or any(moons[b] < prev.get(b, 0) - 2 for b in BODIES)
    if bad:
        print('JPL list looks wrong (missing: %s, counts: %s); keeping existing facts' % (missing, moons)); return
    found = {b: moons[b] for b in BODIES + OPTIONAL if b in moons}
    for b in OPTIONAL:
        if b not in found and b in prev: found[b] = prev[b]
    facts = {'moons': found, 'source': 'JPL Solar System Dynamics: Planetary Satellite Discovery Circumstances',
             'url': URL, 'checked': time.strftime('%Y-%m-%d')}
    if facts['moons'] == prev:
        facts['checked'] = old.get('checked', facts['checked'])   # unchanged: don't create a commit just for the date
    json.dump(facts, open(OUT, 'w'), indent=1)
    print('Moon counts:', facts['moons'])

if __name__ == '__main__':
    main()
