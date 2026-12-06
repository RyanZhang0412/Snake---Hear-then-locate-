"""Registered-direction clap levels and loudness-weighted cooperative control.

This module uses raw (int32-scale) microphone amplitudes for force.  A PHAT
localization score is never interpreted as loudness.  Up to ten registered
players are supported.  Sparse, well-explained onsets use a waveform fit; dense
overlaps use a nonnegative broadband covariance-power model.  The latter assumes
independent broadband clap signals and deliberately reports level uncertainty.
It is a power estimator, not a claim to separate ten arbitrary waveforms from
eight microphones.
"""
from itertools import combinations
import math

import numpy as np

from algorithms.localization.localize import RATE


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
    """Return array axes [front, right, up]; azimuth is clockwise from front."""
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
    """Combine received linear RMS amplitudes without per-round normalization.

    A player's force is ``rms * gain / rms_reference``.  Repeated entries for a
    player retain the strongest clap, preventing duplicate delivery from adding
    artificial force.  ``rms_uncertainty`` is optional; exact/simulated inputs
    therefore retain ordinary vector algebra.  Dense-fit uncertainty is a
    heuristic uncertainty radius, not a statistically calibrated confidence
    interval.  A resultant within 1.5 times its combined radius is held still.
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


class RegisteredClapEstimator:
    """Estimate clap RMS at registered directions using a 512 x 8 onset frame.

    ``offset`` and ``phase`` are in samples, with the same convention as
    ``Localizer``.  Until cross-board timing is calibrated, all fitting uses
    independent four-channel boards, never cross-board phase.  Elevation omitted
    at enrollment means horizontal steering, not a measured vertical angle.
    """
    frame = 512
    defaults = {
        "min_rms": 1e-5, "min_source_fraction": .025, "min_residual_fraction": .14,
        "residual_floor": .025, "ridge": .01, "minimum_separation_deg": 12.,
        "max_active_sources": 7, "covariance_uncertainty_fraction": .25,
        "power_min_signal_fraction": .40,
    }

    def __init__(self, positions, config=None):
        self.positions = np.asarray(positions, dtype=float)
        if (self.positions.shape != (8, 3) or not np.isfinite(self.positions).all()
                or np.any(np.abs(self.positions) > 1000.)):
            raise ValueError("positions must be a finite 8 x 3 array in metres")
        if config is not None and not isinstance(config, dict):
            raise ValueError("estimator config must be an object")
        self.config = dict(self.defaults)
        if config:
            self.config.update({key: value for key, value in config.items() if key in self.defaults})
        for name, value in self.config.items():
            self.config[name] = _number(value, name, 0.)
        if not (1 <= self.config["max_active_sources"] <= 7
                and self.config["max_active_sources"] == int(self.config["max_active_sources"])
                and 0 < self.config["minimum_separation_deg"] < 90
                and 0 < self.config["ridge"] <= 1
                and all(0 <= self.config[key] <= 1 for key in (
                    "min_rms", "min_source_fraction", "min_residual_fraction", "residual_floor",
                    "covariance_uncertainty_fraction", "power_min_signal_fraction"))):
            raise ValueError("invalid registered-clap fit configuration")
        self.taper = np.hanning(self.frame)
        frequencies = np.fft.rfftfreq(self.frame, 1. / RATE)
        self.band = (frequencies >= 1000.) & (frequencies <= 6500.)
        self.frequencies = frequencies[self.band]
        self.omega = 2 * np.pi * self.frequencies
        self.level_scale = 2. / (self.frame * np.sum(self.taper ** 2) * FULL_SCALE ** 2)
        self.pairs = np.array(list(combinations(range(8), 2)))

    def _fit(self, atoms, spectrum, selected, groups):
        energy = 0.
        fits = []
        for channels in groups:
            observed = spectrum[:, channels]
            if not selected:
                fits.append((np.empty((len(spectrum), 0), complex), observed))
                energy += float(np.vdot(observed, observed).real)
                continue
            columns = np.moveaxis(atoms[selected][:, :, channels], 0, -1)
            adjoint = columns.conj().swapaxes(1, 2)
            gram = adjoint @ columns
            gram += self.config["ridge"] * len(channels) * np.eye(len(selected))
            fitted = np.linalg.solve(gram, (adjoint @ observed[..., None]))[..., 0]
            residual = observed - (columns @ fitted[..., None])[..., 0]
            energy += float(np.vdot(residual, residual).real)
            fits.append((fitted, residual))
        return energy, fits

    def _sparse(self, atoms, spectrum, weight, groups):
        weighted = spectrum * weight[:, None]
        original = float(np.vdot(weighted, weighted).real)
        selected, residual = [], original
        # Save one degree of freedom to detect unexplained data.  This cap applies
        # only to instantaneous waveform fitting; the power model can use all ten.
        singular = np.linalg.svd(atoms[:, ::8, groups[0]].transpose(1, 2, 0), compute_uv=False)
        rank = int(np.median(np.sum(singular > .03 * singular[:, :1], axis=1)))
        capacity = min(int(self.config["max_active_sources"]), max(1, rank - 1), len(atoms))
        for _ in range(capacity):
            if residual <= self.config["residual_floor"] * original:
                break
            best, best_energy = None, residual
            for candidate in range(len(atoms)):
                if candidate in selected:
                    continue
                error, _ = self._fit(atoms, weighted, [*selected, candidate], groups)
                if error < best_energy:
                    best, best_energy = candidate, error
            # Incoherent channel noise explains about 1 / remaining_channels by
            # chance.  Require a little more than that before adding a waveform.
            chance = 1. / max(1, len(groups[0]) - len(selected)) + .04
            threshold = max(self.config["min_source_fraction"] * original,
                            max(self.config["min_residual_fraction"], chance) * residual)
            if best is None or residual - best_energy < threshold:
                break
            selected.append(best)
            residual = best_energy
        return selected, residual / max(original, 1e-30), capacity

    @staticmethod
    def _nonnegative(gram, target):
        """Small nonnegative quadratic solve with cyclic coordinate descent."""
        diagonal = np.diag(gram)
        solution = np.zeros(len(target))
        gradient = -target.copy()
        for _ in range(600):
            largest = 0.
            for index in range(len(target)):
                if diagonal[index] <= 1e-20:
                    continue
                value = max(0., solution[index] - gradient[index] / diagonal[index])
                delta = value - solution[index]
                solution[index] = value
                gradient += delta * gram[:, index]
                largest = max(largest, abs(delta))
            if largest < 1e-8 * (1. + float(solution.max())):
                break
        return solution

    def _power(self, atoms, spectrum, calibrated, noise):
        pairs = self.pairs if calibrated else self.pairs[(self.pairs[:, 0] // 4) == (self.pairs[:, 1] // 4)]
        response = (atoms[:, :, pairs[:, 0]] * atoms[:, :, pairs[:, 1]].conj()).transpose(1, 2, 0)
        cross = spectrum[:, pairs[:, 0]] * spectrum[:, pairs[:, 1]].conj()
        diagonal = np.mean(np.abs(spectrum) ** 2, axis=1)
        if noise is not None:
            diagonal = np.maximum(0., diagonal - np.mean(noise[:, self.band], axis=0))
        # A separate diffuse-noise atom has zero expected off-diagonal power.
        diagonal_weight = math.sqrt(len(pairs))
        response = np.concatenate((response, np.ones((len(spectrum), 1, len(atoms))) * diagonal_weight), axis=1)
        response = np.concatenate((response, np.zeros((*response.shape[:2], 1))), axis=2)
        response[:, -1, -1] = diagonal_weight
        observed = np.column_stack((cross, diagonal * diagonal_weight))
        energies, conditions, residuals = [], [], []
        for lo, hi in ((1000., 2200.), (2200., 3500.), (3500., 4800.), (4800., 6501.)):
            use = (self.frequencies >= lo) & (self.frequencies < hi)
            scale = max(float(np.mean(diagonal[use])), 1.)
            matrix = response[use].reshape(-1, len(atoms) + 1)
            values = observed[use].ravel() / scale
            matrix = np.concatenate((matrix.real, matrix.imag), axis=0)
            values = np.r_[values.real, values.imag]
            gram = matrix.T @ matrix
            regularization = .003 * np.mean(np.diag(gram))
            solution = self._nonnegative(gram + regularization * np.eye(len(gram)), matrix.T @ values)
            energies.append(solution * scale * int(use.sum()))
            condition = float(np.linalg.cond(matrix))
            conditions.append(min(condition, 1e12) if math.isfinite(condition) else 1e12)
            prediction = matrix @ solution
            residuals.append(float(np.sum((values - prediction) ** 2) / max(1e-30, np.sum(values ** 2))))
        energy = np.asarray(energies)
        total = np.sum(energy, axis=0)
        rms = np.sqrt(np.maximum(0., self.level_scale * total[:-1]))
        band_shares = energy[:, :-1] / np.maximum(energy[:, :-1].sum(axis=1, keepdims=True), 1e-30)
        mean_share = np.maximum(band_shares.mean(axis=0), 1e-9)
        # Between-band disagreement includes both estimation error and true
        # spectral variation.  Keep a conservative finite-window floor, since
        # four band fits are not repeated independent real-world measurements.
        relative_error = .5 * np.std(band_shares, axis=0) / mean_share
        relative_error = np.maximum(self.config["covariance_uncertainty_fraction"], relative_error)
        uncertainty = rms * np.minimum(relative_error, 1.)
        signal_fraction = float(total[:-1].sum() / max(total.sum(), 1e-30))
        return rms, uncertainty, {
            "power_fit_residual": float(np.mean(residuals)),
            "power_condition_median": float(np.median(conditions)),
            "signal_fraction": signal_fraction,
            "uncertainty_model": ("between-band variation with a " +
                                  str(round(100 * self.config["covariance_uncertainty_fraction"], 1)) +
                                  "% RMS floor (heuristic)"),
        }

    def estimate(self, audio, registrations, phase=0., offset=None, noise=None):
        roster = _registrations(registrations)
        samples = np.asarray(audio, dtype=float)
        if (samples.shape != (self.frame, 8) or not np.isfinite(samples).all()
                or np.any(np.abs(samples) > FULL_SCALE)):
            raise ValueError("audio must contain a finite 512 x 8 int32-scale PCM frame")
        phase = _number(phase, "phase", -1e4, 1e4)
        if offset is not None:
            offset = _number(offset, "offset", -1e4, 1e4)
        if noise is not None:
            noise = np.asarray(noise, dtype=float)
            if (noise.shape != (8, self.frame // 2 + 1) or not np.isfinite(noise).all()
                    or np.any(noise < 0) or np.any(noise > (FULL_SCALE * self.frame) ** 2)):
                raise ValueError("noise must be a nonnegative 8 x 257 power profile")
        diagnostics = {
            "registered_players": len(roster), "calibrated": offset is not None,
            "board_mode": "eight_channel" if offset is not None else "independent_boards",
            "method": "none", "ambiguous": False, "warnings": [],
        }
        empty = {"contributions": [], "diagnostics": diagnostics}
        if not roster:
            diagnostics["reason"] = "no_registered_players"
            return empty
        directions = np.array([item["vector"] for item in roster])
        if any(not item["elevation_known"] for item in roster):
            diagnostics["warnings"].append("Unmeasured elevations use horizontal steering.")
        samples = samples - samples.mean(axis=0, keepdims=True)
        spectrum = np.fft.rfft(samples * self.taper[:, None], axis=0)[self.band]
        atoms = np.exp(1j * self.omega[None, :, None] * (directions @ self.positions.T)[:, None, :] / 343.)
        if offset is not None:
            spectrum[:, 4:] *= np.exp(1j * self.omega[:, None] * (offset - phase) / RATE)
            groups = [np.arange(8)]
        else:
            groups = [np.arange(4), np.arange(4, 8)]
        close = directions @ directions.T > math.cos(math.radians(self.config["minimum_separation_deg"]))
        # A planar board cannot distinguish mirrored elevations, even when those
        # angles are far apart numerically.  Check actual steering equivalence
        # in the timing groups available for this frame, not just angular gap.
        coherence = np.zeros((len(roster), len(roster)))
        for channels in groups:
            part = atoms[:, :, channels]
            inner = np.einsum("ifm,jfm->ijf", part.conj(), part)
            coherence += np.mean(np.abs(inner) ** 2, axis=-1) / (len(channels) ** 2 * len(groups))
        close |= coherence > .995
        np.fill_diagonal(close, False)
        ambiguous_indices = set(np.flatnonzero(close.any(axis=1)).tolist())
        if ambiguous_indices:
            diagnostics.update(ambiguous=True, ambiguous_player_ids=[roster[i]["id"] for i in sorted(ambiguous_indices)])
            diagnostics["warnings"].append("Some registered directions are too close or geometrically ambiguous for reliable attribution.")
        total_power = float(np.mean(np.sum(np.abs(spectrum) ** 2, axis=0)))
        if total_power * self.level_scale < self.config["min_rms"] ** 2:
            diagnostics["reason"] = "quiet"
            return empty
        weight = np.ones(len(spectrum))
        if noise is not None:
            raw_power = np.mean(np.abs(spectrum) ** 2, axis=1)
            ambient = np.median(noise[:, self.band], axis=0)
            weight = np.sqrt(np.clip(1. - 2. * ambient / np.maximum(raw_power, 1.), 0., 1.))
        if np.count_nonzero(weight > .4) < 14:
            diagnostics["reason"] = "below_noise_floor"
            return empty
        selected, residual, capacity = self._sparse(atoms, spectrum, weight, groups)
        diagnostics.update(sparse_residual_fraction=float(residual), waveform_fit_capacity=capacity)
        if selected and residual <= .07:
            _, fits = self._fit(atoms, spectrum, selected, groups)
            energies = np.mean([np.sum(np.abs(fitted) ** 2, axis=0) for fitted, _ in fits], axis=0)
            rms = np.zeros(len(roster))
            rms[selected] = np.sqrt(np.maximum(0., energies * self.level_scale))
            uncertainty = np.zeros(len(roster))
            uncertainty[selected] = rms[selected] * min(.20, math.sqrt(max(0., residual)))
            diagnostics["method"] = "sparse_waveform"
            confidence = np.full(len(roster), 1. - residual)
        else:
            rms, uncertainty, extra = self._power(atoms, spectrum, offset is not None, noise)
            diagnostics.update(extra, method="covariance_power")
            diagnostics["warnings"].append("Dense-overlap powers assume independent broadband claps; reverberation and coherent overlap can bias levels.")
            confidence = np.clip(1. - uncertainty / np.maximum(rms, 1e-30), 0., 1.)
            if (extra["signal_fraction"] < self.config["power_min_signal_fraction"]
                    or extra["power_condition_median"] > 1e4):
                diagnostics.update(ambiguous=True, reason="insufficient_spatial_evidence")
                return empty
        total_energy = float(np.sum(rms ** 2))
        threshold = max(self.config["min_rms"] ** 2, self.config["min_source_fraction"] * total_energy)
        contributions = []
        for index, person in enumerate(roster):
            if index in ambiguous_indices or rms[index] ** 2 < threshold or not 0. < rms[index] <= 1.:
                continue
            contributions.append({"player_id": person["id"], "rms": float(rms[index]),
                                  "rms_uncertainty": float(uncertainty[index]),
                                  "confidence": float(confidence[index])})
        diagnostics["active_players"] = len(contributions)
        if not contributions:
            diagnostics["reason"] = "no_reliable_registered_source"
        return {"contributions": contributions, "diagnostics": diagnostics}
