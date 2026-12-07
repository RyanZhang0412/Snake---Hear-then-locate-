"""Loudness-weighted 3D direction vector addition for multiplayer Snake.

Force scales linearly with full-scale normalized RMS (0 to 1) along each
registered player's unit vector in array coordinates.
"""
import math

import numpy as np


FULL_SCALE = float(2 ** 31)
MAX_PLAYERS = 10


def _number(value, name, minimum=None, maximum=None):
    if isinstance(value, (bool, str)):
        raise ValueError(f"{name} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if (not math.isfinite(result) or (minimum is not None and result < minimum)
            or (maximum is not None and result > maximum)):
        raise ValueError(f"invalid {name}")
    return result


def direction_vector(azimuth, elevation=0.):
    """Return array axes [front, right, up] with azimuth clockwise from front."""
    az = math.radians(_number(azimuth, "azimuth") % 360.)
    el = math.radians(_number(0. if elevation is None else elevation,
                              "elevation", -90., 90.))
    return np.array([math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el)])


def _registrations(registrations):
    if not isinstance(registrations, (list, tuple)) or len(registrations) > MAX_PLAYERS:
        raise ValueError("registrations must contain at most ten players")
    result, seen = [], set()
    for item in registrations:
        if not isinstance(item, dict):
            raise ValueError("each registration must be an object")
        player = item.get("id")
        if not isinstance(player, str) or not player or len(player) > 64 or player in seen:
            raise ValueError("registered player IDs must be nonempty and unique")
        vector = direction_vector(item.get("azimuth"), item.get("elevation"))
        gain = _number(item.get("gain", 1.), "player gain", .01, 100.)
        result.append({"id": player, "vector": vector, "gain": gain,
                       "elevation_known": item.get("elevation") is not None})
        seen.add(player)
    return result


def combine_vectors(contributions, registrations, rms_reference=.02, max_speed=1.8, dead_zone=.03):
    """Sum per-player vectors weighted by ``rms * gain / rms_reference``.

    Only the strongest entry per player in the batch is kept so duplicate
    triggers do not stack. Stops the snake if the sum falls inside ``dead_zone``
    or within 1.5x the combined ``rms_uncertainty`` radius.
    """
    roster = {item["id"]: item for item in _registrations(registrations)}
    reference = _number(rms_reference, "rms_reference", 1e-9)
    limit = _number(max_speed, "max_speed", 0., 100.)
    zone = _number(dead_zone, "dead_zone", 0., 1.)
    if not isinstance(contributions, (list, tuple)):
        raise ValueError("contributions must be a list")
    strongest = {}
    for item in contributions:
        if not isinstance(item, dict):
            raise ValueError("each contribution must be an object")
        player = item.get("player_id")
        if not isinstance(player, str) or player not in roster:
            raise ValueError("contribution belongs to an unregistered player")
        rms = _number(item.get("rms"), "rms", 0., 1.)
        uncertainty = _number(item.get("rms_uncertainty", 0.), "rms_uncertainty", 0., 1.)
        confidence = _number(item.get("confidence", 1.), "confidence", 0., 1.)
        if player not in strongest or rms > strongest[player][0]:
            strongest[player] = (rms, uncertainty, confidence)
    vector = np.zeros(3)
    total = uncertainty_squared = 0.
    accepted = []
    for player, (rms, uncertainty, confidence) in strongest.items():
        person = roster[player]
        weight = rms * person["gain"] / reference
        force = weight * person["vector"]
        vector += force
        total += weight
        uncertainty_squared += (uncertainty * person["gain"] / reference) ** 2
        accepted.append({"player_id": player, "rms": rms, "weight": weight,
                         "confidence": confidence, "rms_uncertainty": uncertainty,
                         "vector": force.tolist()})
    magnitude = float(np.linalg.norm(vector))
    uncertainty = math.sqrt(uncertainty_squared)
    if total <= zone:
        reason = "quiet"
    elif magnitude <= max(zone, zone * total):
        reason = "cancelled"
    elif uncertainty > 0. and magnitude <= 1.5 * uncertainty:
        reason = "uncertain_resultant"
    else:
        reason = None
    stopped = reason is not None or limit == 0.
    return {"vector": vector.tolist(), "dir": [0., 0., 0.] if stopped else (vector / magnitude).tolist(),
            "speed": 0. if stopped else min(limit, magnitude), "stop": stopped,
            "magnitude": magnitude, "uncertainty": uncertainty, "stop_reason": reason,
            "contributors": accepted}
