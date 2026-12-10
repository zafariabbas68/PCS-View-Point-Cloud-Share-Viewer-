"""Highway geometry formulas (metric). Defaults follow AASHTO-style practice but
side-friction limits and design constants differ between national standards;
they are parameters so the user can match the governing standard."""
from __future__ import annotations

import math

from .errors import PcsError

# Indicative maximum side-friction factors by design speed (km/h), AASHTO Green Book metric table.
# Verify against the standard that governs your project before relying on these.
F_MAX = {20: 0.18, 30: 0.28, 40: 0.23, 50: 0.19, 60: 0.17, 70: 0.15, 80: 0.14,
         90: 0.13, 100: 0.12, 110: 0.11, 120: 0.09, 130: 0.08}


def f_max_for(speed_kmh: float) -> float:
    ks = sorted(F_MAX)
    if speed_kmh <= ks[0]:
        return F_MAX[ks[0]]
    if speed_kmh >= ks[-1]:
        return F_MAX[ks[-1]]
    for a, b in zip(ks[:-1], ks[1:]):
        if a <= speed_kmh <= b:
            t = (speed_kmh - a) / (b - a)
            return F_MAX[a] + t * (F_MAX[b] - F_MAX[a])
    return F_MAX[ks[-1]]


def _check(**kw):
    for k, v in kw.items():
        if v is None or not math.isfinite(v) or v <= 0:
            raise PcsError(f"{k} must be a positive number")


def minimum_radius(speed_kmh: float, e_max: float = 0.06, f_max: float | None = None) -> dict:
    """R_min = V^2 / (127 (e_max + f_max))."""
    _check(speed_kmh=speed_kmh, e_max=e_max)
    f = f_max_for(speed_kmh) if f_max is None else f_max
    r = speed_kmh ** 2 / (127.0 * (e_max + f))
    return {"min_radius_m": r, "speed_kmh": speed_kmh, "e_max": e_max, "f_max": f,
            "formula": "R = V^2 / (127 (e + f))"}


def required_superelevation(speed_kmh: float, radius_m: float, f: float | None = None) -> dict:
    """e = V^2/(127 R) - f  (clamped at 0 = normal crown). f = side friction assumed."""
    _check(speed_kmh=speed_kmh, radius_m=radius_m)
    f = f_max_for(speed_kmh) if f is None else f
    total = speed_kmh ** 2 / (127.0 * radius_m)
    e = total - f
    return {"superelevation": max(e, 0.0), "superelevation_pct": max(e, 0.0) * 100.0,
            "e_plus_f_required": total, "side_friction_used": f,
            "friction_alone_sufficient": e <= 0,
            "formula": "e + f = V^2 / (127 R)"}


def stopping_sight_distance(speed_kmh: float, reaction_s: float = 2.5, decel_ms2: float = 3.4,
                            grade: float = 0.0) -> dict:
    """SSD = 0.278 V t + V^2 / (254 (a/9.81 +/- G)); grade positive uphill (decimal)."""
    _check(speed_kmh=speed_kmh, reaction_s=reaction_s, decel_ms2=decel_ms2)
    den = 254.0 * (decel_ms2 / 9.81 + grade)
    if den <= 0:
        raise PcsError("Downgrade is too steep for the assumed deceleration")
    reaction = 0.278 * speed_kmh * reaction_s
    braking = speed_kmh ** 2 / den
    return {"ssd_m": reaction + braking, "reaction_distance_m": reaction, "braking_distance_m": braking,
            "formula": "SSD = 0.278 V t + V^2 / (254 (a/9.81 + G))"}


def horizontal_curve(radius_m: float, deflection_deg: float) -> dict:
    """Circular curve elements from radius and deflection angle."""
    _check(radius_m=radius_m, deflection_deg=deflection_deg)
    if deflection_deg >= 180:
        raise PcsError("Deflection angle must be below 180 degrees")
    d = math.radians(deflection_deg)
    return {
        "tangent_length": radius_m * math.tan(d / 2),
        "curve_length": radius_m * d,
        "long_chord": 2 * radius_m * math.sin(d / 2),
        "external": radius_m * (1 / math.cos(d / 2) - 1),
        "middle_ordinate": radius_m * (1 - math.cos(d / 2)),
    }
