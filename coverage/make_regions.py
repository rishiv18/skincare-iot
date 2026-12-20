"""Builds coverage/face_map.js: evenly spaced skin sample points on the face, each tied to the face mesh.

    python coverage/make_regions.py                 # writes coverage/face_map.js
    python coverage/make_regions.py --plot out.png  # also draws the zones

MediaPipe's canonical face model gives the 468 mesh points a fixed 3-D position on an average face (x to the
person's left, y up, z towards the camera, roughly cm) and lists the mesh triangles. A regular grid
(SPACING apart, as seen from the front) is laid over it; each grid point is stored as a triangle + barycentric
weights, so its position on any tracked face is a weighted sum of three landmarks. Equal spacing means each
point stands for the same area of skin, so "% of points covered" is "% of skin covered".

Zones (canonical units). Areas to avoid are kept as their own points (touches there are flagged):
- eye: the eye opening itself (avoid); eyes: the ring around it, from the brow to the cheekbone
- lips (avoid)
- forehead: above the eye ring; nose: a wedge widening from the bridge to the nostrils
- chin: below the nose and round the mouth; left_cheek / right_cheek: the rest, split by side
Points far round the side of the head (z < -1) are dropped: a front camera hardly sees them.
"""
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
URL = ('https://raw.githubusercontent.com/google-ai-edge/mediapipe/master/'
       'mediapipe/modules/face_geometry/data/canonical_face_model.obj')
CACHE = HERE / 'models' / 'canonical_face_model.obj'
OUT = HERE / 'face_map.js'
SPACING = 0.5
ZONES = ['forehead', 'eyes', 'nose', 'left_cheek', 'right_cheek', 'chin']
AVOID = ['eye', 'lips']


def load():
    if not CACHE.exists():
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_bytes(urllib.request.urlopen(URL, timeout=60).read())
    verts, tris = [], []
    for line in CACHE.read_text().splitlines():
        if line.startswith('v '):
            verts.append(tuple(map(float, line.split()[1:4])))
        elif line.startswith('f '):
            tris.append(tuple(int(p.split('/')[0]) - 1 for p in line.split()[1:4]))
    return verts[:468], tris


def ellipse(x, y, cx, cy, ax, ay):
    return ((x - cx) / ax) ** 2 + ((y - cy) / ay) ** 2 <= 1


def zone_of(x, y, z):
    ax_ = abs(x)
    if z < -1.0:
        return None
    if ellipse(ax_, y, 3.15, 2.63, 1.45, 0.48):
        return 'eye'
    if ellipse(x, y, 0, -4.35, 2.6, 1.0):
        return 'lips'
    if ellipse(ax_, y, 3.15, 2.7, 2.3, 1.4):
        return 'eyes'
    if y >= 4.1:
        return 'forehead'
    if -2.3 <= y and ax_ <= 0.85 + (4.1 - y) * 0.2:
        return 'nose'
    if y < -2.3 and ax_ <= 3.4:
        return 'chin'
    return 'left_cheek' if x > 0 else 'right_cheek'


def barycentric(px, py, a, b, c):
    det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(det) < 1e-12:
        return None
    u = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / det
    v = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / det
    w = 1 - u - v
    return (u, v, w) if min(u, v, w) >= -1e-9 else None


def skin_area(a, b, c):
    """Skin area (cm²) one grid point stands for: the grid square seen from the front, stretched by how steeply
    the triangle under it slopes away from the camera (a cheek side is more skin than it looks). Capped at 3x,
    where the face turns edge-on."""
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    nz = abs(n[2]) / (sum(k * k for k in n) ** 0.5 or 1)
    return round(SPACING * SPACING / max(nz, 1 / 3), 4)


def samples():
    verts, tris = load()
    xs, ys = [v[0] for v in verts], [v[1] for v in verts]
    out = []
    y = min(ys)
    while y <= max(ys):
        x = min(xs)
        while x <= max(xs):
            best = None
            for t in tris:                       # front-most triangle under this grid point
                a, b, c = (verts[i] for i in t)
                bc = barycentric(x, y, a, b, c)
                if bc:
                    z = bc[0] * a[2] + bc[1] * b[2] + bc[2] * c[2]
                    if best is None or z > best[0]:
                        best = (z, t, bc)
            if best:
                zone = zone_of(x, y, best[0])
                if zone:
                    out.append({'t': best[1], 'w': [round(best[2][0], 4), round(best[2][1], 4)], 'zone': zone,
                                'canon': (x, y, best[0]), 'area': skin_area(*(verts[i] for i in best[1]))})
            x += SPACING
        y += SPACING
    return verts, out


def main():
    verts, pts = samples()
    names = ZONES + AVOID
    data = {
        'zones': ZONES, 'avoid': AVOID, 'spacing': SPACING,
        # [landmark a, b, c, weight a, weight b, zone index]; weight c = 1 - a - b
        'samples': [[*p['t'], *p['w'], names.index(p['zone'])] for p in pts],
        # skin area of each sample in cm² (the canonical model is life-size: ~15 cm cheek to cheek)
        'area': [p['area'] for p in pts],
        # canonical positions of the 468 landmarks (for tests and drawing); x left, y up, z towards camera
        'canon': [[round(c, 3) for c in v] for v in verts],
    }
    counts = {n: sum(p['zone'] == n for p in pts) for n in names}
    OUT.write_text('/* Generated by coverage/make_regions.py from MediaPipe\'s canonical face model. Do not edit. */\n'
                   '(function (root) {\n  const FACE_MAP = ' + json.dumps(data, separators=(',', ':')) + ';\n'
                   '  root.FACE_MAP = FACE_MAP;\n  if (typeof module !== \'undefined\') module.exports = FACE_MAP;\n'
                   '})(typeof window !== \'undefined\' ? window : globalThis);\n', encoding='utf-8')
    areas = {n: round(sum(p['area'] for p in pts if p['zone'] == n)) for n in names}
    print(f'{len(pts)} points: {counts} -> {OUT.name}')
    print(f'skin area cm2: {areas}, total {round(sum(areas.values()))}')
    if '--plot' in sys.argv:
        from PIL import Image, ImageDraw
        colours = {'forehead': (230, 145, 40), 'eyes': (0, 170, 170), 'nose': (220, 60, 60),
                   'left_cheek': (60, 120, 220), 'right_cheek': (50, 170, 90), 'chin': (150, 90, 200),
                   'eye': (40, 40, 40), 'lips': (200, 120, 150)}
        img = Image.new('RGB', (560, 640), 'white')
        d = ImageDraw.Draw(img)
        at = lambda x, y: (280 - x * 32, 320 - y * 32)   # mirrored, as on screen  # noqa: E731
        for v in verts:
            px, py = at(v[0], v[1]); d.ellipse((px - 1, py - 1, px + 1, py + 1), fill=(210, 210, 210))
        for p in pts:
            px, py = at(*p['canon'][:2]); d.ellipse((px - 3, py - 3, px + 3, py + 3), fill=colours[p['zone']])
        for k, n in enumerate(names):
            d.text((10, 10 + 14 * k), f'{n} ({counts[n]})', fill=colours[n])
        img.save(sys.argv[sys.argv.index('--plot') + 1])


if __name__ == '__main__':
    main()
