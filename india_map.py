"""Dotted India map (inline SVG) used on the front page and the Operations dashboard.

The outline follows the official map of India (including all of Jammu & Kashmir and Ladakh), simplified:
it is drawn as a grid of dots, so small coastline details do not matter. No external files or requests.
"""

# (longitude, latitude), clockwise from the Rann of Kutch
OUTLINE = [
    (68.2, 23.7), (68.8, 24.3), (70.0, 24.3), (71.0, 24.4), (70.6, 25.7), (70.1, 26.6), (69.5, 27.0), (70.6, 28.0),
    (71.9, 27.9), (72.9, 29.0), (73.4, 29.9), (74.5, 30.9), (74.6, 31.8), (75.0, 32.4), (73.7, 32.7), (73.4, 33.7),
    (73.6, 34.4), (72.6, 35.3), (73.1, 36.1), (74.0, 36.8), (74.9, 37.1), (75.9, 36.7), (76.8, 35.9), (77.8, 35.6),
    (78.9, 35.6), (79.6, 35.7), (80.3, 35.4), (80.2, 34.4), (79.0, 32.5), (78.8, 31.4), (79.5, 30.9), (80.2, 30.4),
    (81.0, 30.2), (80.1, 28.8), (81.2, 28.4), (82.0, 27.7), (83.3, 27.4), (84.6, 27.3), (85.8, 26.7), (86.8, 26.4),
    (88.0, 26.4), (88.1, 27.0), (88.0, 27.9), (88.8, 28.1), (88.9, 27.3), (89.7, 26.8), (91.0, 26.8), (92.0, 26.9),
    (92.1, 27.5), (91.7, 27.8), (92.5, 28.0), (93.8, 28.6), (94.6, 29.3), (95.4, 29.0), (96.2, 29.4), (97.1, 28.4),
    (97.4, 27.9), (96.6, 27.4), (95.2, 26.6), (95.0, 25.5), (94.6, 24.6), (94.2, 23.9), (93.4, 23.9), (93.3, 22.5),
    (92.6, 21.9), (92.3, 23.7), (91.9, 24.2), (91.4, 24.1), (91.2, 23.2), (91.0, 24.4), (92.2, 24.6), (92.4, 25.0),
    (90.0, 25.2), (89.8, 25.3), (89.8, 26.0), (89.0, 26.3), (88.4, 26.5), (88.1, 25.5), (88.6, 24.9), (88.0, 24.4),
    (88.7, 24.2), (88.6, 23.2), (89.1, 22.1), (88.9, 21.6), (87.5, 21.5), (87.0, 20.6), (86.4, 19.9), (85.0, 19.3),
    (84.1, 18.3), (82.3, 16.6), (81.3, 16.3), (80.3, 15.8), (80.1, 13.5), (80.3, 13.0), (79.9, 11.0), (79.8, 10.3),
    (79.3, 10.3), (78.9, 9.4), (78.2, 8.9), (77.5, 8.1), (77.0, 8.4), (76.4, 9.5), (75.8, 11.4), (74.9, 12.8),
    (74.4, 14.5), (73.8, 15.6), (73.3, 17.0), (72.9, 18.9), (72.8, 20.4), (72.6, 21.3), (72.5, 22.3), (72.2, 21.6),
    (71.0, 20.8), (70.0, 21.2), (69.0, 22.3), (70.0, 22.6), (69.7, 22.8), (68.6, 23.2),
]
LON0, LAT0, SCALE = 67.5, 37.6, 12.0          # SVG units per degree
STEP = 0.5                                     # grid spacing in degrees
WIDTH = round((97.8 - LON0) * SCALE)
HEIGHT = round((LAT0 - 7.7) * SCALE)


def xy(lat, lon):
    return round((lon - LON0) * SCALE, 1), round((LAT0 - lat) * SCALE, 1)


def _inside(lon, lat, poly=OUTLINE):
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def _dots():
    parts = []
    lat = 37.5
    while lat > 7.8:
        lon = 68.0
        while lon < 97.6:
            if _inside(lon, lat):
                x, y = xy(lat, lon)
                parts.append(f"M{x} {y}h0")
            lon = round(lon + STEP, 2)
        lat = round(lat - STEP, 2)
    return "".join(parts)


DOTS = _dots()      # one <path> with round caps draws every dot

# Approximate centre of each state / UT (lat, lon) for the station map
STATE_POS = {
    "Andhra Pradesh": (15.9, 79.7), "Arunachal Pradesh": (28.2, 94.7), "Assam": (26.2, 92.9), "Bihar": (25.9, 85.6),
    "Chhattisgarh": (21.3, 81.9), "Goa": (15.3, 74.1), "Gujarat": (22.6, 71.6), "Haryana": (29.1, 76.1),
    "Himachal Pradesh": (31.9, 77.2), "Jharkhand": (23.6, 85.3), "Karnataka": (14.8, 75.7), "Kerala": (10.4, 76.4),
    "Madhya Pradesh": (23.5, 78.3), "Maharashtra": (19.4, 75.7), "Manipur": (24.7, 93.9), "Meghalaya": (25.5, 91.4),
    "Mizoram": (23.4, 92.8), "Nagaland": (26.1, 94.5), "Odisha": (20.5, 84.3), "Punjab": (30.9, 75.4),
    "Rajasthan": (26.6, 73.8), "Sikkim": (27.5, 88.5), "Tamil Nadu": (11.0, 78.4), "Telangana": (17.9, 79.0),
    "Tripura": (23.8, 91.6), "Uttar Pradesh": (26.9, 80.9), "Uttarakhand": (30.1, 79.2), "West Bengal": (23.4, 87.9),
    "Delhi": (28.6, 77.2), "Jammu & Kashmir": (33.7, 75.0), "Jammu and Kashmir": (33.7, 75.0), "Ladakh": (34.4, 77.6),
    "Chandigarh": (30.7, 76.8), "Puducherry": (11.9, 79.8), "Andaman & Nicobar": (11.7, 92.7),
    "Dadra & Nagar Haveli and Daman & Diu": (20.4, 72.9), "Lakshadweep": (10.6, 72.6),
}

# Heritage places shown on the public front page (no business data there)
HERITAGE = [
    ("Kedarnath", 30.73, 79.07), ("Amritsar", 31.62, 74.88), ("Vrindavan", 27.58, 77.70), ("Kashi", 25.32, 83.01),
    ("Ujjain", 23.18, 75.78), ("Dwarka", 22.24, 68.97), ("Puri", 19.81, 85.83), ("Shirdi", 19.77, 74.48),
    ("Tirupati", 13.63, 79.42), ("Madurai", 9.92, 78.12), ("Bodh Gaya", 24.70, 84.99), ("Kamakhya", 26.17, 91.70),
]


def heritage_pins():
    left = {"Kashi", "Vrindavan"}      # label on the left so neighbouring names don't overlap
    return [dict(name=n, x=xy(la, lo)[0], y=xy(la, lo)[1], left=n in left) for n, la, lo in HERITAGE]


def state_pins(counts):
    """counts: {state: dict(total=.., open=..)} -> pins with radius by station count."""
    out = []
    top = max([c["total"] for c in counts.values()] or [1])
    for st, c in counts.items():
        pos = STATE_POS.get(st)
        if not pos or not c["total"]:
            continue
        x, y = xy(*pos)
        out.append(dict(state=st, x=x, y=y, total=c["total"], open=c.get("open", 0),
                        r=round(6 + 12 * (c["total"] / top) ** 0.5, 1)))
    return sorted(out, key=lambda p: -p["total"])


def register(app):
    app.context_processor(lambda: dict(
        INDIA_DOTS=DOTS, INDIA_W=WIDTH, INDIA_H=HEIGHT, heritage_pins=heritage_pins,
        state_pins_for=lambda rows: state_pins({r["state"]: dict(total=r["n"], open=r["open"]) for r in rows})))
