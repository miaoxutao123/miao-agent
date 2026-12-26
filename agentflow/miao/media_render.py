"""Bounded procedural landscape renderer. No code, filenames or free text in the scene language."""
import asyncio
import math
import random
from .media import png_rgb

PALETTES = {
    "dusk": ("302963", "ec8491", "ffd693", "fff5bf", "bf6786", "171837"),
    "alpine": ("213b59", "88c8c2", "ffdfaf", "fff8d4", "6da6a1", "102c36"),
    "ocean": ("09224a", "376dad", "a5e3eb", "dffaff", "448eb0", "071e3b"),
    "ember": ("713558", "ed7346", "ffd272", "ffefbd", "c3583a", "331834")}


def blend(a, b, t):
    return bytes(round(x + (y - x) * t) for x, y in zip(a, b))


async def landscape(spec, progress):
    width, height = 800, 500

    def number(key, default, low, high):
        value = spec.get(key, default)
        if type(value) not in (float, int) or not low <= value <= high:
            raise ValueError("invalid landscape parameter")
        return value

    rng = random.Random(number("seed", 0, 0, 2**31-1))
    palette = spec.get("palette", rng.choice(tuple(PALETTES)))
    top, middle, horizon, disc, far, near = map(bytes.fromhex, PALETTES[palette])
    sx = int(width * number("sun_x", rng.uniform(.25, .75), .15, .85))
    sy = int(height * number("sun_y", .31, .15, .5))
    radius = int(height * number("sun_radius", .116, .05, .19))
    layers = int(number("layers", 5, 3, 8))
    stars = int(number("stars", 62, 0, 120))
    trees = int(number("trees", 20, 0, 36))
    rows = []
    for y in range(height):
        t = min(y / 300, 1)
        sky = blend(top, middle, t / .65) if t < .65 else blend(middle, horizon, (t-.65)/.35)
        row = bytearray(sky * width)
        if abs(y-sy) <= radius:
            dx = int(math.sqrt(radius**2 - (y-sy)**2))
            row[3*(sx-dx):3*(sx+dx)] = blend(disc, horizon, .35*(y-sy+radius)/radius) * (2*dx)
        rows.append(row)
    for _ in range(stars):
        x, y = rng.randrange(2, width-2), rng.randrange(1, 155)
        if (x-sx)**2 + (y-sy)**2 < (radius+6)**2:
            continue
        rows[y][3*x:3*x+3] = disc
        if rng.random() < .12:
            for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                start = 3 * (x+dx)
                rows[y+dy][start:start+3] = blend(rows[y+dy][start:start+3], disc, .5)
    progress(12)
    for i in range(layers):
        t = i / (layers - 1)
        color = blend(far, near, t**.85)
        ridge = [height*(.47+.39*t) + 35*math.cos((x-sx)*.009 + i*1.2) for x in range(width)]
        # Interpolate seeded ridges at progressively finer scales.
        for step in (140, 60, 22, 8, 3):
            points = [rng.uniform(-1, 1)*step*.34 for _ in range(width//step+2)]
            for x in range(width):
                k, frac = divmod(x, step)
                ridge[x] += points[k] + (points[k+1]-points[k])*frac/step
        ridge = [max(0, min(height-1, int(y))) for y in ridge]
        for x, y in enumerate(ridge):
            for line in range(y, height):
                rows[line][3*x:3*x+3] = color
        if i == layers-1:
            for _ in range(trees):
                x = rng.randrange(24, width-24)
                h = rng.randrange(18, 105)
                for v in range(h):
                    half = int(v*.13 * (1.0 - .3*((v*7/h)%1)))
                    y = ridge[x]-h+v
                    rows[y][3*(x-half):3*(x+half+1)] = color * (2*half+1)
        progress(15+int(74*t))
        await asyncio.sleep(0)
    return png_rgb(width, height, b"".join(b"\0" + row for row in rows))
