"""The one camera: projection between WGS84 and city pixels. See SPEC.md, "Coordinates".
Every constant here is part of the style pack; none of it is configurable."""
import math

MPP = 0.16666667          # metres per pixel
TILE = 1024               # px
PITCH_DEG = 30.0          # camera looks 30 degrees below horizontal, heading north
SIN_P, COS_P = math.sin(math.radians(PITCH_DEG)), math.cos(math.radians(PITCH_DEG))
A, E2, R_MEAN = 6378137.0, 6.69437999014e-3, 6371000.0


def _radii(lat0):
    s = math.sin(math.radians(lat0))
    return A * (1 - E2) / (1 - E2 * s * s) ** 1.5, A / math.sqrt(1 - E2 * s * s)      # meridional, prime vertical


def enu(lat0, lon0, lat, lon):
    """East and north metres of (lat, lon) from the camera target, in its tangent plane."""
    m, n = _radii(lat0)
    return math.radians(lon - lon0) * n * math.cos(math.radians(lat0)), math.radians(lat - lat0) * m


def latlon(lat0, lon0, e, n_):
    m, n = _radii(lat0)
    return lat0 + math.degrees(n_ / m), lon0 + math.degrees(e / (n * math.cos(math.radians(lat0))))


def drop(e, n):
    """How far the ellipsoid surface sits below the target's tangent plane at (e, n), in metres."""
    return (e * e + n * n) / (2 * R_MEAN)


def to_px(lat0, lon0, lat, lon, h=0.0):
    """City pixel of a point at ellipsoidal height h (metres)."""
    e, n = enu(lat0, lon0, lat, lon)
    z = h - drop(e, n)
    return e / MPP, -(n * SIN_P + z * COS_P) / MPP


def to_ground(lat0, lon0, x, y, z):
    """(lat, lon) of the point seen at city pixel (x, y) whose tangent-plane height is z (the height image's value)."""
    e = x * MPP
    n = (-y * MPP - z * COS_P) / SIN_P
    return latlon(lat0, lon0, e, n)


def tile_rect_px(x0, y0, x1, y1):
    return x0 * TILE, y0 * TILE, x1 * TILE, y1 * TILE
