from __future__ import annotations
import os
import time
import warnings
from typing import Callable, Literal

import numpy as np
from lmfit import Parameters, Minimizer, conf_interval, conf_interval2d, report_ci
from lmfit.minimizer import MinimizerResult

from abc import abstractmethod
from enum import Enum, auto

from numba import njit
from scipy.integrate import solve_ivp
from scipy.special import ndtr


from ..dataset import Dataset


import matplotlib.pyplot as plt
import matplotlib.colors as mplcols
import matplotlib.gridspec as gridspec
from matplotlib.colors import LogNorm, Normalize

# import glob, os
import scipy.constants as sc
from copy import deepcopy
from dataclasses import dataclass, fields

from .kineticmodel import KineticModel

from scipy.constants import Boltzmann

KB_EV = Boltzmann / sc.e


def save_matrix(dim0: np.iterable, dim1: np.iterable, matrix: np.ndarray, fname="output.txt", delimiter="\t", encoding="utf8", transpose=False):
    mat = np.vstack((dim0, matrix.T)) if transpose else np.vstack((dim1, matrix))
    buffer = delimiter + delimiter.join(f"{num}" for num in (dim1 if transpose else dim0)) + "\n"
    buffer += "\n".join(delimiter.join(f"{num}" for num in row) for row in mat.T)

    with open(fname, "w", encoding=encoding) as f:
        f.write(buffer)


def _phi1(x: np.ndarray) -> np.ndarray:
    """(1 - exp(-x)) / x for x >= 0, with the x -> 0 limit."""
    x = np.asarray(x, dtype=float)
    small = x < 1e-8
    xs = np.where(small, 1.0, x)
    return np.where(small, 1 - 0.5 * x, -np.expm1(-xs) / xs)


def _phi2(x: np.ndarray) -> np.ndarray:
    """(x - 1 + exp(-x)) / x**2 for x >= 0, with the x -> 0 limit."""
    x = np.asarray(x, dtype=float)
    small = x < 1e-3
    xs = np.where(small, 1.0, x)
    series = 0.5 - x / 6 + x**2 / 24 - x**3 / 120
    return np.where(small, series, (xs + np.expm1(-xs)) / xs**2)


def _exp_convolution(lam: np.ndarray, kappa: np.ndarray, h: float) -> np.ndarray:
    """int_0^h exp(-lam (h - s)) exp(-kappa s) ds for all (lam, kappa) pairs, shape (n_lam, n_kappa).

    Uses the symmetric form exp(-min h) * h * phi1(|lam - kappa| h) so neither factor overflows.
    """
    lam = lam[:, None]
    kappa = kappa[None, :]
    return np.exp(-np.minimum(lam, kappa) * h) * h * _phi1(np.abs(lam - kappa) * h)


@njit(cache=True)
def _phi1_nb(x: float) -> float:
    if x < 1e-8:
        return 1.0 - 0.5 * x
    return -np.expm1(-x) / x


@njit(cache=True)
def _iso_charge_nb(rho0, k, gen, times, w, rho_out, flux_out, add_flux):
    n = rho0.shape[0]
    nt = times.shape[0]
    if not add_flux:
        for j in range(nt):
            flux_out[j] = 0.0
    # bin-major: rho_out[i, :] is contiguous in C order
    for i in range(n):
        rho_i = rho0[i]
        ki = k[i]
        gi = gen[i]
        wki = w[i] * ki
        for j in range(nt):
            t = times[j]
            kt = ki * t
            rho = rho_i * np.exp(-kt) + gi * t * _phi1_nb(kt)
            rho_out[i, j] = rho
            flux_out[j] += wki * rho


@njit(cache=True)
def _xi_eff_nb(Q: float, denom: float, xi_sep: float, p: float) -> float:
    """Effective filling barrier xi_sep / (1 + (Q / denom) ** p), overflow-safe."""
    if Q <= 0.0 or denom <= 0.0:
        return xi_sep
    log_term = p * np.log(Q / denom)
    if log_term > 700.0:
        return 0.0
    if log_term < -700.0:
        return xi_sep
    return xi_sep / (1.0 + np.exp(log_term))


@njit(cache=True)
def _iso_charge_Q_nb(rho, Es, k, base_gen, N_tot, T_iso, xi_sep, Q_c, p, times, w, rho_out, flux_out, add_flux):
    """Midpoint exponential-Euler isothermal charging with accumulated-charge-dependent xi_eff(Q).

    Advances ``rho`` in place. ``base_gen`` is ``phi_CS * I0 * rho0`` (without the xi_sep factor).
    """
    n = Es.shape[0]
    nt = times.shape[0]
    inv_kT = 1.0 / (KB_EV * T_iso)
    denom = N_tot * Q_c
    t_prev = 0.0
    rho_mid = np.empty(n, dtype=np.float64)

    for j in range(nt):
        t = times[j]
        dt = t - t_prev
        if dt > 0.0:
            Q0 = 0.0
            for i in range(n):
                Q0 += w[i] * rho[i]
            xi0 = _xi_eff_nb(Q0, denom, xi_sep, p)

            half = 0.5 * dt
            Q_mid = 0.0
            for i in range(n):
                kt = k[i] * half
                gi = base_gen[i] * np.exp(-xi0 * Es[i] * inv_kT)
                rho_mid[i] = rho[i] * np.exp(-kt) + gi * half * _phi1_nb(kt)
                Q_mid += w[i] * rho_mid[i]
            xi_mid = _xi_eff_nb(Q_mid, denom, xi_sep, p)

            for i in range(n):
                kt = k[i] * dt
                gi = base_gen[i] * np.exp(-xi_mid * Es[i] * inv_kT)
                rho[i] = rho[i] * np.exp(-kt) + gi * dt * _phi1_nb(kt)

        flux = 0.0
        for i in range(n):
            rho_out[i, j] = rho[i]
            flux += w[i] * k[i] * rho[i]
        if add_flux:
            flux_out[j] += flux
        else:
            flux_out[j] = flux
        t_prev = t


@njit(cache=True)
def _iso_decay_nb(rho0, k, times, w, rho_out, flux_out, add_flux):
    n = rho0.shape[0]
    nt = times.shape[0]
    if not add_flux:
        for j in range(nt):
            flux_out[j] = 0.0
    for i in range(n):
        rho_i = rho0[i]
        ki = k[i]
        wki = w[i] * ki
        for j in range(nt):
            rho = rho_i * np.exp(-ki * times[j])
            rho_out[i, j] = rho
            flux_out[j] += wki * rho


@njit(cache=True)
def _tl_decay_E_nb(rho, Es, s0, times, T_mid, w, rho_out, flux_out, add_flux):
    n = Es.shape[0]
    nt = times.shape[0]
    t_prev = 0.0
    inv_kb = 1.0 / KB_EV
    for j in range(nt):
        t = times[j]
        dt = t - t_prev
        inv_kT = inv_kb / T_mid[j]
        flux = 0.0
        for i in range(n):
            ki = s0 * np.exp(-Es[i] * inv_kT)
            rho[i] *= np.exp(-ki * dt)
            rho_out[i, j] = rho[i]
            flux += w[i] * ki * rho[i]
        if add_flux:
            flux_out[j] += flux
        else:
            flux_out[j] = flux
        t_prev = t


@njit(cache=True)
def _tl_decay_2d_nb(rho, k_tun, Es, times, T_mid, w, rho_out, flux_out):
    """Midpoint TL decay on a flattened (r, E) grid. k(r, E, T) = k_tun(r) exp(-E / k_B T)."""
    nr = k_tun.shape[0]
    nE = Es.shape[0]
    nt = times.shape[0]
    t_prev = 0.0
    inv_kb = 1.0 / KB_EV
    for j in range(nt):
        dt = times[j] - t_prev
        inv_kT = inv_kb / T_mid[j]
        flux = 0.0
        idx = 0
        for ir in range(nr):
            k_r = k_tun[ir]
            for ie in range(nE):
                ki = k_r * np.exp(-Es[ie] * inv_kT)
                rho[idx] *= np.exp(-ki * dt)
                rho_out[idx, j] = rho[idx]
                flux += w[idx] * ki * rho[idx]
                idx += 1
        flux_out[j] = flux
        t_prev = times[j]




def _exp_convolutions(lam: np.ndarray, kappa: np.ndarray, h: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Broadcast K0 = int_0^h exp(-lam (h - s)) exp(-kappa s) ds and K1 = int_0^h exp(-lam (h - s)) (s / h) exp(-kappa s) ds."""
    d = np.abs(lam - kappa) * h
    e_lo_h = np.exp(-np.minimum(lam, kappa) * h) * h
    p1, p2 = _phi1(d), _phi2(d)
    return e_lo_h * p1, e_lo_h * np.where(lam >= kappa, p2, p1 - p2)


@dataclass
class EmitterSystem:
    """Linear dynamics of the fast (emissive) species used by the semi-analytical simulation.

    dn/dt = -M n + g I(t) + f R(t),  R(t) = int k(E, T) rho(E, t) dE   (trap release)
    capture flux into traps = k_sep * (c . n) * (rho_0 - rho) / N_tot  (charging only); the states with
    c != 0 lose population at rate int k_sep (rho_0 - rho) dE / N_tot while charging.

    ``k_sep`` may be a scalar or an array over the (flattened) trap bins.
    """

    M: np.ndarray
    g: np.ndarray
    f: np.ndarray
    c: np.ndarray
    k_sep: float | np.ndarray


class LPLModel(KineticModel):
    """

    Attributes
    ----------

    Methods
    -------

    """

    name = "LPL model"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):

        self.exposure_time_s: float = 1
        self.lambda_irr_nm = 365
        self.P_irr_mW = 2
        self.I0 = self.P_irr_mW * 1e-3 * self.lambda_irr_nm * 1e-9 / (sc.h * sc.c)  # light intensity in photons / s
        self.data_type: Literal["LPL", "PMA"] = "LPL"
        # self.temp_dep_rates: list[str] = []
        self.n_E: int = 80  # number of points to simulate the gaussian distribution of trap depths
        self.n_r: int = 50  # number of points to simulate the radial distribution for tunneling
        self.E_min = 0.01  #  minimum trap depth in eV
        self.E_max = 2  #  maximum trap depth in eV
        self.r_min = 0.1  #  minimum tunneling distance in nm
        self.r_max = 25  #  maximum tunneling distance in nm

        # trap-depth distribution (all models) and tunneling-distance distribution (2D (r, E) models)
        self.n_gaussians_trap_depth: int = 1
        self.n_gaussians_tunneling: int = 1
        self.add_exp_distribution_trap_depth: bool = False
        self.add_exp_distribution_tunneling: bool = False
        self.post_simulate_callback: Callable | None = None
        self.penalize_failed_integration: bool = True  # during fitting, failed ODE solves give penalty residuals instead of raising
        # 'ode': stiff BDF integration of the full model; 'semianalytical': exact propagation assuming negligible
        # retrapping during the decay (see build_semianalytical_emitter)
        self.simulation_method: Literal["ode", "semianalytical"] = "ode"
        self.semianalytical_n_steps: int = 2000  # uniform sub-steps added to the time grid when T(t) is not constant

        self.Es: np.ndarray = None
        self.rs: np.ndarray = None
        self.t_acum: np.ndarray = None
        self.t_lpl: np.ndarray = None  # time points for lpl decay phase/TL phase
        self.accum_phase_solution: None | np.ndarray = None
        self.lpl_phase_solution: None | np.ndarray = None

        self.pair_conc: None | np.ndarray = None

        self.initial_state: None | np.ndarray = None
        self.temp_fun: Callable | None = None  # takes time as argument
        self.PLQY_fun: Callable | None = None  # takes temperature as argument and returns the PLQY

        super(LPLModel, self).__init__(dataset, n_species, set_model)

    @property
    def n_ode_states(self) -> int:
        """Number of ODE state variables (species + trap bins)."""
        return self.n_E + self.n_species

    def init_params(self) -> Parameters:
        params = super(LPLModel, self).init_params()

        self._add_distribution_params(params, "E")

        params.add("log_s0", value=13, min=5, max=20, vary=False)
        params.add("beta", value=1, min=0, max=np.inf, vary=False)  # for Miller-Abraham rate constant

        # trap filling k_sep(E, T) = k_sep_0 exp(-xi_sep E / k_B T); xi_sep = 0 gives a constant k_sep_0
        params.add("k_sep_0", value=1e5, min=0, max=1e10, vary=True)
        params.add("xi_sep", value=0, min=0, max=np.inf, vary=False)

        return params

    @staticmethod
    def arrhenius(E: np.ndarray, T: np.ndarray) -> np.ndarray:
        """Boltzmann factor exp(-E / kB*T); E in eV, T in K."""
        return np.exp(-E / (KB_EV * T))

    @staticmethod
    def tunneling_rate(r: np.ndarray, beta: float = 1, s0: float = 1e13) -> np.ndarray:
        """Tunneling rate exp(-2 beta r) exp(-E / kB*T); r in nm, T in K, s0 is the prefactor."""
        return s0 * np.exp(-2 * beta * r)

    @staticmethod
    def arrhenius_rate(E: np.ndarray, T: np.ndarray | float, s0: float = 1e13) -> np.ndarray:
        """Arrhenius rate exp(-E / kB*T); E in eV, T in K, s0 is the prefactor."""
        return s0 * np.exp(-E / (KB_EV * T))

    @staticmethod
    def miller_abraham_rate(r: np.ndarray, E: np.ndarray, T: float, beta: float = 1, s0: float = 1e13) -> np.ndarray:
        # r is in nm, E is in eV, T is in K, beta is the tunneling factor, s0 is the prefactor
        return s0 * np.exp(-2 * beta * r - E / (KB_EV * T))

    @staticmethod
    def gaussian(Es: np.ndarray, mu: float, sigma: float) -> np.ndarray:
        return np.exp(-((Es - mu) ** 2) / (2 * sigma**2)) / (sigma * np.sqrt(2 * np.pi))

    @staticmethod
    def trapezoid_weights(xs: np.ndarray) -> np.ndarray:
        w = np.full(len(xs), xs[1] - xs[0])
        w[0] /= 2
        w[-1] /= 2
        return w

    @staticmethod
    def trapezoid_weights_2D(axis_0: np.ndarray, axis_1: np.ndarray) -> np.ndarray:
        dx = axis_0[1] - axis_0[0]
        dy = axis_1[1] - axis_1[0]
        x = np.full(axis_0.size, dx)
        y = np.full(axis_1.size, dy)
        x[0] /= 2
        y[0] /= 2
        x[-1] /= 2
        y[-1] /= 2
        return np.outer(x, y)

    def _distribution_options(self, axis: Literal["E", "r"]) -> tuple[int, bool]:
        if axis == "E":
            return self.n_gaussians_trap_depth, self.add_exp_distribution_trap_depth
        return self.n_gaussians_tunneling, self.add_exp_distribution_tunneling

    def _add_distribution_params(self, params: Parameters, axis: Literal["E", "r"]):
        """Skew-normal components (+ optional exponential) of the trap-depth ('E') or tunneling ('r') distribution."""
        n_gaussians, add_exp = self._distribution_options(axis)
        if axis == "E":
            loc, scale, x_min, x_max = 1, 0.2, 0.3, self.E_max
        else:
            loc, scale, x_min, x_max = 5, 2, self.r_min, self.r_max

        for i in range(n_gaussians):
            params.add(f"log_rho_amp_{axis}_{i}", value=0, min=-30, max=30, vary=True)
            params.add(f"rho_loc_{axis}_{i}", value=loc, min=x_min, max=x_max, vary=True)
            params.add(f"rho_scale_{axis}_{i}", value=scale, min=0.001, max=x_max, vary=True)
            params.add(f"rho_skew_{axis}_{i}", value=0, min=-20, max=20, vary=True)

        if add_exp:
            params.add(f"rho_exp_amp_{axis}", value=1, min=0, max=np.inf, vary=True)
            params.add(f"rho_exp_lambda_{axis}", value=10, min=0, max=np.inf, vary=True)

    def _distribution(self, params: Parameters, axis: Literal["E", "r"], xs: np.ndarray) -> np.ndarray:
        n_gaussians, add_exp = self._distribution_options(axis)
        rho = np.zeros(xs.size)
        inv_sqrt_2pi = 0.3989422804014327
        for i in range(n_gaussians):
            scale = params[f"rho_scale_{axis}_{i}"].value
            z = (xs - params[f"rho_loc_{axis}_{i}"].value) / scale
            rho += (
                (10 ** params[f"log_rho_amp_{axis}_{i}"].value)
                * (2.0 / scale)
                * inv_sqrt_2pi
                * np.exp(-0.5 * z * z)
                * ndtr(params[f"rho_skew_{axis}_{i}"].value * z)
            )

        if add_exp:
            rho += params[f"rho_exp_amp_{axis}"].value * np.exp(-xs / params[f"rho_exp_lambda_{axis}"].value)

        return rho

    def capture_rates(self, params: Parameters, T: float) -> np.ndarray:
        """Thermally activated trap-filling rate k_sep(E, T) on the trap-depth grid ``self.Es``."""
        return params["k_sep_0"].value * self.arrhenius(params["xi_sep"].value * self.Es, T)

    def get_xs(self, params: Parameters, axis: Literal["E", "r"]) -> np.ndarray:
        params = self.params if params is None else params

    def get_rho_0_1D(self, params: Parameters, axis: Literal["E", "r"]) -> tuple[np.ndarray, np.ndarray]:
        params = self.params if params is None else params

        if axis == "E":
            xs = np.linspace(self.E_min, self.E_max, self.n_E)
        elif axis == "r":
            xs = np.linspace(self.r_min, self.r_max, self.n_r)
        else:
            raise ValueError(f"Unknown axis {axis!r}; use one of 'E', 'r'.")

        return xs, self._distribution(params, axis, xs)

    def get_rho_0(self, params: Parameters | None = None) -> np.ndarray:
        params = self.params if params is None else params
        self.Es = np.linspace(self.E_min, self.E_max, self.n_E)
        return self._distribution(params, "E", self.Es)

    def get_rho_0_2D(self, params: Parameters | None = None) -> tuple[np.ndarray, np.ndarray]:
        params = self.params if params is None else params
        self.Es = np.linspace(self.E_min, self.E_max, self.n_E)
        self.rs = np.linspace(self.r_min, self.r_max, self.n_r)
        return self._distribution(params, "r", self.rs), self._distribution(params, "E", self.Es)

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        raise NotImplementedError("This method is not implemented for the base LPLModel class.")

    def build_semianalytical_emitter(self, params: Parameters, T: float) -> EmitterSystem:
        """Linear system of the emissive species at temperature ``T`` for ``simulation_method='semianalytical'``.

        The state layout of ``n`` must match the first ``n_species`` ODE states of ``build_saturable_rhs_jac``.
        Capture (trapping) is only applied while illuminated; during the decay released pairs never retrap, which
        is accurate when ``k_sep`` is small compared to the emitter decay rates.
        """
        raise NotImplementedError(f"{type(self).__name__} does not implement the semi-analytical simulation.")

    def semianalytical_traps(self, params: Parameters) -> tuple[np.ndarray, np.ndarray]:
        """Empty-trap density and quadrature weights of the trap bins, flattened in the ODE state order."""
        rho_0 = self.get_rho_0(params)
        return rho_0, self.trapezoid_weights(self.Es)

    def trap_release_rates(self, params: Parameters, T: float | np.ndarray) -> np.ndarray:
        """Release rate of each trap bin at temperature ``T``; ``T`` may be a column (n, 1) giving (n, n_bins)."""
        return 10 ** params["log_s0"].value * self.arrhenius(self.Es, T)

    def simulate(self, params: Parameters | None = None, times: np.ndarray | None = None) -> np.ndarray:
        params = self.params if params is None else params

        # if exposure_time_s is 0 or None, accumulation phase is skipped

        if self.initial_state is None:
            u0 = np.zeros(self.n_ode_states)
        else:
            u0 = self.initial_state

        self.I0 = self.P_irr_mW * 1e-3 * self.lambda_irr_nm * 1e-9 / (sc.h * sc.c)  # light intensity in photons / s

        do_acc = self.exposure_time_s is not None and self.exposure_time_s > 0

        self.t_lpl = self.dataset.times if self.dataset is not None else times
        if self.t_lpl is None:
            raise ValueError("times are not provided")

        simulators = {"ode": self._simulate_ode, "semianalytical": self._simulate_semianalytical}
        if self.simulation_method not in simulators:
            raise ValueError(f"Unknown simulation_method {self.simulation_method!r}; use one of {list(simulators)}.")

        try:
            acc_solution, dec_solution = simulators[self.simulation_method](params, u0, do_acc)
        except RuntimeError as e:
            if isinstance(e, NotImplementedError) or not self.penalize_failed_integration or self.dataset is None:
                raise
            # large finite residual lets the optimizer reject the step instead of aborting the whole fit
            warnings.warn(f"{e}; returning penalty residuals.")
            data = self.dataset.matrix_fac
            self.matrix_opt = np.full_like(data, -1e3 * np.nanmax(np.abs(data)))
            return

        if acc_solution is not None:
            self.accum_phase_solution = acc_solution
        self.lpl_phase_solution = dec_solution

        if self.post_simulate_callback is not None:
            self.post_simulate_callback(self)

        self.process_solution(params)

    def _simulate_ode(self, params: Parameters, u0: np.ndarray, do_acc: bool) -> tuple[np.ndarray | None, np.ndarray]:
        ivp_kw = dict(method="BDF", rtol=1e-7, atol=1e-10)  # , first_step=1e-14

        acc_solution = None
        if do_acc:
            # --- accumulation phase: constant illumination I0 at temperature T ---
            rhs_acc, jac_acc = self.build_saturable_rhs_jac(params, T_fun=lambda t: self.temp_fun(t), I_fun=lambda t: self.I0)
            self.t_acum = np.linspace(0, self.exposure_time_s, 100)
            sol_acc = solve_ivp(rhs_acc, (0, self.exposure_time_s), u0, **ivp_kw, jac=jac_acc, t_eval=self.t_acum)
            if not sol_acc.success:
                raise RuntimeError(f"accumulation integration failed: {sol_acc.message}")
            acc_solution = sol_acc.y
            u0 = sol_acc.y[:, -1]

        # --- LPL decay phase: light off ---
        rhs_dec, jac_dec = self.build_saturable_rhs_jac(params, T_fun=lambda t: self.temp_fun(t), I_fun=lambda t: 0.0)
        sol_dec = solve_ivp(rhs_dec, (0, self.t_lpl[-1]), u0, **ivp_kw, jac=jac_dec, t_eval=self.t_lpl)
        if not sol_dec.success:
            raise RuntimeError(f"LPL integration failed: {sol_dec.message}")

        return acc_solution, sol_dec.y

    def _simulate_semianalytical(self, params: Parameters, u0: np.ndarray, do_acc: bool) -> tuple[np.ndarray | None, np.ndarray]:
        """Charging and decay without retrapping during the decay; trap bins then evolve independently.

        The decay is exact for isothermal phases on any time grid; non-isothermal phases (TL ramps) are refined
        with ``semianalytical_n_steps`` uniform steps.
        """
        n_sp = self.n_species
        rho_0, w = self.semianalytical_traps(params)
        if self.n_ode_states != n_sp + rho_0.size:
            raise NotImplementedError(f"semianalytical_traps of {type(self).__name__} does not match its ODE states.")

        N_tot = np.dot(w, rho_0)
        if not np.isfinite(N_tot) or N_tot <= 0:
            raise RuntimeError(f"trap distribution integrates to {N_tot}; peak is probably narrower than the trap grid")

        n, rho = u0[:n_sp], u0[n_sp:]
        acc_solution = None
        if do_acc:
            self.t_acum = np.linspace(0, self.exposure_time_s, 100)
            acc_solution = self._charge_semianalytical(params, self.t_acum, n, rho, rho_0, w, N_tot)
            n, rho = acc_solution[:n_sp, -1], acc_solution[n_sp:, -1]

        dec_solution = self._decay_semianalytical(params, self.t_lpl, n, rho, w)
        return acc_solution, dec_solution

    def _eval_temperature(self, t: np.ndarray) -> np.ndarray:
        if self.temp_fun is None:
            raise ValueError("temp_fun must be set before simulating")
        try:
            T = np.asarray(self.temp_fun(t), dtype=float)
        except (TypeError, ValueError):
            T = None
        if T is None or T.shape not in (t.shape, ()):
            T = np.array([float(self.temp_fun(ti)) for ti in t])
        return np.broadcast_to(T, t.shape).astype(float)

    def _semianalytical_grid(self, t_record: np.ndarray, refine: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Integration grid starting at 0 containing all ``t_record`` points, its temperatures, and record indices.

        With ``refine``, ``semianalytical_n_steps`` uniform points are added when the temperature is not constant.
        """
        t_record = np.asarray(t_record, dtype=float)
        t_grid = np.union1d(0.0, t_record)
        if refine:
            t_fine = np.linspace(0.0, t_grid[-1], self.semianalytical_n_steps)
            if np.ptp(self._eval_temperature(np.union1d(t_grid, t_fine))) > 0:
                t_grid = np.union1d(t_grid, t_fine)
        return t_grid, self._eval_temperature(t_grid), np.searchsorted(t_grid, t_record)

    @staticmethod
    def _emitter_eigensystem(M: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Eigenvalues, eigenvectors and inverse eigenvectors of one or a stack (..., m, m) of rate matrices."""
        lam, V = np.linalg.eig(M)
        V_norm = np.max(np.sum(np.abs(V), axis=-1), axis=-1)
        V_inv_norm = np.max(np.sum(np.abs(np.linalg.inv(V)), axis=-1), axis=-1)
        defective = V_norm * V_inv_norm > 1e8  # infinity-norm condition number
        if np.any(defective):
            # (nearly) defective rate matrix, e.g. two equal total decay rates; split the degenerate eigenvalues
            m = M.shape[-1]
            scale = np.max(np.abs(np.diagonal(M, axis1=-2, axis2=-1)), axis=-1, keepdims=True)
            split = np.where(scale > 0, scale, 1.0)[..., None] * 1e-7 * np.diag(np.arange(m))
            lam_s, V_s = np.linalg.eig(M + split)
            lam = np.where(defective[..., None], lam_s, lam)
            V = np.where(defective[..., None, None], V_s, V)
        if np.iscomplexobj(lam):
            if np.max(np.abs(lam.imag)) > 1e-9 * np.max(np.abs(lam)):
                raise ValueError("Emitter rate matrix has complex eigenvalues; not supported by the semi-analytical simulation.")
            lam, V = lam.real, V.real
        return np.maximum(lam, 0.0), V, np.linalg.inv(V)

    def _charge_semianalytical(
        self, params: Parameters, t_record: np.ndarray, n_start: np.ndarray, rho_start: np.ndarray, rho_0: np.ndarray, w: np.ndarray, N_tot: float
    ) -> np.ndarray:
        """Charging under constant illumination I0; returns states (n_species + n_bins, len(t_record)).

        Emitter states are propagated in the eigenbasis of M (including their capture loss), so their own decay
        and the convolution with the trap release are exact within a step. Each bin relaxes towards
        a rho_0 / (a + k) at rate a + k, a = k_sep (c . n) / N_tot, using the step-averaged emitter population.
        The temperature of each step of the ``t_record`` grid is its midpoint value (no refinement).
        """
        t_grid, T_nodes, rec_idx = self._semianalytical_grid(t_record, refine=False)
        T_steps = 0.5 * (T_nodes[1:] + T_nodes[:-1])
        n_sp = self.n_species
        I = self.I0

        states = np.empty((n_sp + rho_0.size, t_grid.size))
        rho = np.array(rho_start, dtype=float)
        n = np.array(n_start, dtype=float)
        states[:n_sp, 0], states[n_sp:, 0] = n, rho

        T_prev = M_prev = None
        for i in range(1, t_grid.size):
            h = t_grid[i] - t_grid[i - 1]
            T = T_steps[i - 1]
            new_system = T != T_prev
            if new_system:
                k = self.trap_release_rates(params, T)
                system = self.build_semianalytical_emitter(params, T)
                capturing = system.c != 0
                T_prev = T

            # capture loss of the capturing states, with the vacancies at the start of the step
            vacant = np.dot(w, system.k_sep * np.maximum(rho_0 - rho, 0.0)) / N_tot
            M = system.M + np.diag(vacant * capturing)
            if M_prev is None or not np.array_equal(M, M_prev):
                if M_prev is not None:
                    n = V @ y
                lam, V, V_inv = self._emitter_eigensystem(M)
                y = V_inv @ n
                M_prev = M
                new_system = True
            if new_system:
                gm, fm, cm = V_inv @ system.g, V_inv @ system.f, system.c @ V

            x = lam * h
            p1 = _phi1(x)
            wk = w * k

            src = gm * I + fm * np.dot(wk, rho)
            y_mean = y * p1 + src * h * _phi2(x)
            a = system.k_sep * max(np.dot(cm, y_mean), 0.0) / N_tot
            kappa = a + k
            rho_eq = np.divide(a * rho_0, kappa, out=np.zeros_like(rho_0), where=kappa > 0)

            delta = rho - rho_eq
            release = h * p1 * np.dot(wk, rho_eq) + _exp_convolution(lam, kappa, h) @ (wk * delta)
            y = np.exp(-x) * y + gm * I * h * p1 + fm * release
            rho = rho_eq + delta * np.exp(-kappa * h)

            states[:n_sp, i] = V @ y
            states[n_sp:, i] = rho

        return states[:, rec_idx]

    def _decay_emitters(self, params: Parameters, T_steps: np.ndarray):
        """Eigensystems and return vectors f of the emitters for each step, broadcastable over steps.

        Emitter rates are treated as temperature independent when the systems at the lowest and highest step
        temperature coincide; otherwise one system is built per step.
        """
        lo = self.build_semianalytical_emitter(params, T_steps.min())
        hi = self.build_semianalytical_emitter(params, T_steps.max())
        if np.array_equal(lo.M, hi.M) and np.array_equal(lo.f, hi.f):
            lam, V, V_inv = self._emitter_eigensystem(lo.M)
            return lam[None], V[None], V_inv[None], lo.f[None]
        systems = [self.build_semianalytical_emitter(params, T) for T in T_steps]
        lam, V, V_inv = self._emitter_eigensystem(np.stack([s.M for s in systems]))
        return lam, V, V_inv, np.stack([s.f for s in systems])

    def _decay_semianalytical(self, params: Parameters, t_record: np.ndarray, n_start: np.ndarray, rho_start: np.ndarray, w: np.ndarray) -> np.ndarray:
        """Light-off decay without retrapping; returns states (n_species + n_bins, len(t_record)).

        Trap bins decay independently, rho(t) = rho(0) exp(-int k dt), with the midpoint rate per step.
        The release flux k rho is linear in k within a step and convolved exactly with the emitter eigenmodes,
        which gives the (mono-/multi-exponential) decay of the emitter states. Exact for isothermal decays and
        second order in the step for temperature ramps. Steps are processed in chunks to bound memory.
        """
        t_grid, T_nodes, rec_idx = self._semianalytical_grid(t_record)
        T_steps = 0.5 * (T_nodes[1:] + T_nodes[:-1])
        h = np.diff(t_grid)
        n_steps = h.size

        lam, V, V_inv, f = self._decay_emitters(params, T_steps)
        n_modes = lam.shape[-1]
        const = lam.shape[0] == 1

        # release convolved with each eigenmode over each step, (n_steps, n_modes)
        release = np.empty((n_steps, n_modes))
        rho_rec = np.empty((rec_idx.size, rho_start.size))
        rho_rec[rec_idx == 0] = rho_start
        log_surv_a = np.zeros(rho_start.size)
        k_a0 = self.trap_release_rates(params, T_nodes[0])
        chunk = max(1, int(4e6 // (n_modes * rho_start.size)))
        for s in range(0, n_steps, chunk):
            sl = slice(s, s + chunk)
            k_b = self.trap_release_rates(params, T_nodes[s + 1 : s + 1 + chunk, None])  # (c, n_bins) at step ends
            k_a = np.vstack((k_a0, k_b[:-1]))
            k_mid = self.trap_release_rates(params, T_steps[sl, None])
            log_surv_b = log_surv_a + np.cumsum(k_mid * h[sl, None], axis=0)
            wr = w * rho_start * np.exp(-np.vstack((log_surv_a, log_surv_b[:-1])))  # weighted bins at step starts

            lam_c = lam if const else lam[sl]
            K0, K1 = _exp_convolutions(lam_c[:, :, None], k_mid[:, None, :], h[sl][:, None, None])
            release[sl] = np.einsum("ce,cme->cm", wr * k_a, K0)
            if np.ptp(T_nodes[s : s + 1 + chunk]) > 0:
                release[sl] += np.einsum("ce,cme->cm", wr * (k_b - k_a), K1)

            in_chunk = (rec_idx > s) & (rec_idx <= s + k_b.shape[0])
            rho_rec[in_chunk] = rho_start * np.exp(-log_surv_b[rec_idx[in_chunk] - s - 1])
            log_surv_a, k_a0 = log_surv_b[-1], k_b[-1]

        decay = np.exp(-lam * h[:, None])
        n_nodes = np.empty((n_steps + 1, n_modes))
        n_nodes[0] = n_start
        if const:
            src = (V_inv[0] @ f[0]) * release
            y = V_inv[0] @ n_start
            Y = np.empty_like(n_nodes)
            Y[0] = y
            for j in range(n_steps):
                y = decay[j] * y + src[j]
                Y[j + 1] = y
            n_nodes = Y @ V[0].T
        else:
            fm = np.einsum("jmn,jn->jm", V_inv, f)
            n = np.array(n_start, dtype=float)
            for j in range(n_steps):
                n = V[j] @ (decay[j] * (V_inv[j] @ n) + fm[j] * release[j])
                n_nodes[j + 1] = n

        return np.vstack((n_nodes[rec_idx].T, rho_rec.T))

    def compare_simulation_methods(self, params: Parameters | None = None, times: np.ndarray | None = None) -> dict:
        """Simulate with the stiff ODE and the semi-analytical method; returns both signals and the deviation.

        ``max_rel_dev`` is max |semi - ode| / max |ode| over the simulated signal. The model is left in the
        state of the semi-analytical simulation.
        """
        method = self.simulation_method
        result = {}
        try:
            for m in ("ode", "semianalytical"):
                self.simulation_method = m
                t0 = time.perf_counter()
                self.simulate(params, times)
                result[f"{m}_time_s"] = time.perf_counter() - t0
                result[m] = np.array(self.matrix_opt, copy=True)
        finally:
            self.simulation_method = method

        result["t"] = self.t_lpl
        result["max_rel_dev"] = np.max(np.abs(result["semianalytical"] - result["ode"])) / np.max(np.abs(result["ode"]))
        return result

    def process_solution(self, params: Parameters | None = None):
        raise NotImplementedError("This method is not implemented for the base LPLModel class.")

    def _is_2d_trap_grid(self, rho_flat: np.ndarray) -> bool:
        return rho_flat.size == self.n_E * self.n_r

    def get_trap_marginal(self, rho_flat: np.ndarray, dim: Literal["E", "r"]):
        """Marginalize a flattened trap density onto ``E`` or ``r``.

        A 1-D ``E`` or ``r`` manifold is returned on that axis. Separate ``Er``
        manifolds are stored as ``[E bins..., r bins...]``. For 2-D ``(r, E)``
        grids, ``dim='E'`` integrates over ``r`` and ``dim='r'`` integrates over ``E``.

        Returns
        -------
        x, rho_m, rho0_m : axis values, marginal density, and empty-trap marginal
        """
        rho_flat = np.asarray(rho_flat)
        manifold = getattr(self, "manifold", None)

        if manifold == "r" or (manifold is None and dim == "r" and rho_flat.size == self.n_r and not self._is_2d_trap_grid(rho_flat)):
            if dim != "r":
                raise ValueError("An r-only trap manifold has no E marginal.")
            self.rs, rho0_r = self.get_rho_0_1D(self.params, axis="r")
            return self.rs, rho_flat, rho0_r

        if manifold == "Er":
            if dim == "E":
                self.Es, rho0_E = self.get_rho_0_1D(self.params, axis="E")
                return self.Es, rho_flat[: self.n_E], rho0_E
            if dim == "r":
                self.rs, rho0_r = self.get_rho_0_1D(self.params, axis="r")
                return self.rs, rho_flat[self.n_E : self.n_E + self.n_r], rho0_r
            raise ValueError(f"Unknown trap marginal dimension {dim!r}; use 'E' or 'r'.")

        if manifold == "E" or not self._is_2d_trap_grid(rho_flat):
            if dim != "E":
                raise ValueError("Radial trap marginals require an r manifold or a 2D (r, E) trap grid.")
            if self.Es is None:
                self.get_rho_0()
            return self.Es, rho_flat, self.get_rho_0()

        if self.rs is None or self.Es is None:
            self.get_rho_0_2D()

        rho = rho_flat.reshape(self.n_r, self.n_E)
        wr = self.trapezoid_weights(self.rs)
        wE = self.trapezoid_weights(self.Es)
        rho0 = np.outer(*self.get_rho_0_2D())

        if dim == "E":
            return self.Es, np.sum(wr[:, None] * rho, axis=0), np.sum(wr[:, None] * rho0, axis=0)
        if dim == "r":
            return self.rs, np.sum(wE[None, :] * rho, axis=1), np.sum(wE[None, :] * rho0, axis=1)
        raise ValueError(f"Unknown trap marginal dimension {dim!r}; use 'E' or 'r'.")

    def _require_simulation(self) -> None:
        if self.lpl_phase_solution is None:
            if self.params is None:
                raise RuntimeError("Call simulate() or fit() before plotting.")
            self.simulate()

    def plot(
        self,
        *what: str,
        nrows: int | None = None,
        ncols: int | None = None,
        hspace=0.2,
        wspace=0.2,
        X_SIZE=5.5,
        Y_SIZE=4.5,
        add_figure_labels=False,
        figure_labels_font_size=17,
        fig_labels_offset=0,
        transparent=True,
        dpi=300,
        filepath=None,
        **kwargs,
    ):

        n = len(what)
        if n == 0:
            return

        # if self.dataset is None:
        #     raise TypeError("There is no dataset assigned to the model")

        if nrows is None and ncols is None:
            ncols = int(np.floor(n**0.5))
            nrows = int(np.ceil(n / ncols))
        elif nrows is not None and ncols is None:
            ncols = int(np.ceil(n / nrows))
        elif nrows is None and ncols is not None:
            nrows = int(np.ceil(n / ncols))

        fig = plt.figure(figsize=kwargs.get("figsize", (X_SIZE * ncols, Y_SIZE * nrows)))
        outer_grid = gridspec.GridSpec(1, 1, figure=fig)

        self._plot_gs(
            fig,
            outer_grid[0],
            what,
            nrows,
            ncols,
            hspace=hspace,
            wspace=wspace,
            add_figure_labels=add_figure_labels,
            figure_labels_font_size=figure_labels_font_size,
            fig_labels_offset=fig_labels_offset,
            **kwargs,
        )

        if filepath:
            ext = os.path.splitext(filepath)[1].lower()[1:]
            plt.savefig(fname=filepath, format=ext, bbox_inches="tight", transparent=transparent, dpi=dpi)
        else:
            plt.show()

    def _plot_gs(
        self,
        fig: plt.Figure,
        grid_spec: gridspec.GridSpec | gridspec.GridSpecFromSubplotSpec,
        what: tuple[str],
        nrows: int,
        ncols: int,
        hspace=0.2,
        wspace=0.2,
        add_figure_labels=False,
        figure_labels_font_size=17,
        fig_labels_offset=0,
        **kwargs,
    ):

        inner_grid = gridspec.GridSpecFromSubplotSpec(nrows, ncols, wspace=wspace, hspace=hspace, subplot_spec=grid_spec)

        def update_kwargs(prefix: str, kws: dict):
            for key, value in kws.copy().items():
                if key.startswith(prefix.lower()):
                    _key = key[len(prefix) + 1 :]
                    kws[_key] = value

        f_labels = list("abcdefghijklmnopqrstuvwxyz")
        f_labels += [s + s for s in f_labels]
        cmap = plt.cm.jet

        for i, (p, ig) in enumerate(zip(what, inner_grid)):
            if i >= nrows * ncols:
                break

            ax_res = None
            if p.lower() == "decay-curve-r":
                ii_grid = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=ig, hspace=0.1, height_ratios=(3, 1))
                ax = fig.add_subplot(ii_grid[0])  # ax is necessary for potential figure label
                ax_res = fig.add_subplot(ii_grid[1], sharex=ax)
            else:
                ax = fig.add_subplot(ig)
            kws = kwargs.copy()

            n = self.n_species

            match p.lower():
                case "decay-curve" | "decay-curve-r":
                    self._require_simulation()
                    update_kwargs("decay-curve", kws)
                    if ax_res is not None:
                        update_kwargs("decay-curve-r", kws)

                    assert self.t_lpl is not None, "t_lpl must be provided either in dataset or in simulate() method"

                    x = self.t_lpl
                    y_fit = self.matrix_opt[:, 0] if self.matrix_opt.ndim > 1 else self.matrix_opt

                    T_x_axis = kws.pop("T_x_axis", False)
                    lin_x = kws.pop("lin_x", False)

                    if T_x_axis:
                        # if True, the x-axis is the temperature instead of time
                        # only for TL-ramp type data
                        assert self.temp_fun is not None, "temp_fun must be provided in simulate() method"
                        x = self.temp_fun(self.t_lpl)
                        assert np.abs(np.diff(x)).min() > 0, "Temperature values must be changing"

                    ax.plot(x, y_fit, label="Fit", color="r", lw=1, ls="--")

                    if kws.pop("show_data", True):
                        single_dim = self.dataset.matrix_fac.shape[1] == 1
                        y_data = self.dataset.matrix_fac[:, 0] if single_dim else self.dataset.matrix_fac.sum(axis=1)
                        ax.plot(x, y_data, ls="-", label="Data", color="k", lw=1)

                    if kws.pop("show_trap_integral", False):
                        ax_t = ax.twinx()
                        pair = self.pair_conc[:, 0] if self.pair_conc.ndim > 1 else self.pair_conc
                        ax_t.plot(x, pair, ls="--", color="C1")
                        ax_t.set_yscale("log")
                        ax_t.set_ylabel(r"$\int\rho\,dE$ (dashed)")

                    if T_x_axis:
                        ax.set_xscale("linear")
                        ax.set_yscale("linear")
                        x_label = "Temperature (K)"
                    else:
                        ax.set_xscale("log")
                        ax.set_yscale("log")
                        x_label = "Time (s)"

                    if lin_x:
                        ax.set_xscale("linear")

                    ax.set_ylabel(r"$n_{CT*}$")
                    ax.set_title(kws.pop("title", "Recombination (LPL)"))
                    ax.legend(frameon=False)

                    if ax_res is None:
                        ax.set_xlabel(x_label)
                    else:
                        res = self.weighted_residuals()
                        res = res[:, 0] if res.shape[1] == 1 else res.sum(axis=1)
                        ax_res.axhline(0, ls="--", color="black", lw=0.5)
                        ax_res.plot(x, res, lw=1, color="black")
                        ax_res.set_ylim(*kws.pop("y_lim_residuals", (None, None)))
                        ax_res.set_ylabel("res.")
                        ax_res.set_xlabel(x_label)
                        ax.tick_params(labelbottom=False)

                case "dist-acum-e" | "dist-acum-r" | "dist-decay-e" | "dist-decay-r":
                    self._require_simulation()
                    update_kwargs(p.lower(), kws)
                    lin_x = kws.pop("lin_x", False)

                    dim: Literal["E", "r"] = "r" if p.lower().endswith("-r") else "E"
                    is_acum = "acum" in p.lower()
                    times = self.t_acum if is_acum else self.t_lpl
                    sol = self.accum_phase_solution if is_acum else self.lpl_phase_solution
                    step = kws.pop("step", 5)
                    idxs = np.arange(0, len(times), step)
                    norm = Normalize(times[0], times[-1]) if is_acum or lin_x else LogNorm(times[0], times[-1])
                    is_2d = getattr(self, "manifold", None) is None and self._is_2d_trap_grid(sol[n:, 0])

                    x, _, rho0_m = self.get_trap_marginal(sol[n:, 0], dim)
                    for j in idxs:
                        _, rho_m, _ = self.get_trap_marginal(sol[n:, j], dim)
                        ax.plot(x, rho_m, color=cmap(norm(times[j])), lw=1)
                    ax.plot(x, rho0_m, color="black", lw=1, ls="--")

                    phase = "Charging" if is_acum else "Recombination"
                    if getattr(self, "iso_rate_axis", False) and dim == "E":
                        ax.set_xlabel(r"$\log_{10} k$ [s$^{-1}$]")
                        ax.set_ylabel(r"$N(k)$")
                        expr = r"N(k,t)"
                    elif dim == "E":
                        ax.set_xlabel("E [eV]")
                        ax.set_ylabel(r"$\int\rho(r,E)\,dr$" if is_2d else r"$\rho(E)$")
                        expr = r"\int\rho(r,E,t)\,dr" if is_2d else r"\rho(E,t)"
                    else:
                        ax.set_xlabel("r (nm)")
                        ax.set_ylabel(r"$\int\rho(r,E)\,dE$" if is_2d else r"$\rho(r)$")
                        expr = r"\int\rho(r,E,t)\,dE" if is_2d else r"\rho(r,t)"
                    ax.set_title(kws.pop("title", rf"{phase}: ${expr}$"))
                    cbar_label = "Time (s)"
                    fig.colorbar(plt.cm.ScalarMappable(cmap=cmap, norm=norm), ax=ax, label=cbar_label)

                case "dist-decay-2d" | "dist-acum-2d":
                    self._require_simulation()
                    update_kwargs(p.lower(), kws)

                    is_acum = "acum" in p.lower()
                    times = self.t_acum if is_acum else self.t_lpl
                    sol = self.accum_phase_solution if is_acum else self.lpl_phase_solution
                    if not self._is_2d_trap_grid(sol[n:, 0]):
                        raise ValueError("2D trap heatmap requires a 2D (r, E) trap grid.")

                    t_plot = kws.pop("t_2D", None)
                    j = int(np.argmin(np.abs(times - t_plot))) if t_plot is not None else -1
                    if self.rs is None or self.Es is None:
                        self.get_rho_0_2D()

                    rho = sol[n:, j].reshape(self.n_r, self.n_E)
                    cmap_hm = kws.pop("cmap", plt.cm.viridis)
                    use_log = kws.pop("log", False)
                    vmin = kws.pop("vmin", None)
                    vmax = kws.pop("vmax", None)
                    if use_log:
                        pos = rho[rho > 0]
                        if vmin is None:
                            vmin = float(pos.min()) if pos.size else 1e-30
                        if vmax is None:
                            vmax = float(rho.max()) if np.any(rho > 0) else 1.0
                        norm_hm = LogNorm(vmin=vmin, vmax=max(vmax, vmin * 1.0001))
                    else:
                        norm_hm = Normalize(vmin=vmin, vmax=vmax)

                    mesh = ax.pcolormesh(self.Es, self.rs, rho, shading="auto", cmap=cmap_hm, norm=norm_hm)
                    ax.set_xlabel("E (eV)")
                    ax.set_ylabel("r (nm)")
                    phase = "Charging" if is_acum else "Recombination"
                    ax.set_title(kws.pop("title", rf"{phase}: $\rho(r,E)$ at $t={times[j]:.3g}$ s"))
                    fig.colorbar(mesh, ax=ax, label=r"$\rho(r,E)$")

                case "empty":
                    ax.set_axis_off()
                    continue

                case _:
                    raise ValueError(f"Plot {p} is not defined.")

            if add_figure_labels:
                ax.text(
                    -0.05,
                    1.05,
                    f_labels[i + fig_labels_offset],
                    color="black",
                    transform=ax.transAxes,
                    fontstyle="normal",
                    fontweight="bold",
                    fontsize=figure_labels_font_size,
                )

    def residuals(self, params: Parameters):
        self.simulate(params)
        return self.weighted_residuals()

    def fit(self):
        self.minimizer = Minimizer(self.residuals, self.params, nan_policy="omit")

        self.fit_result = self.minimizer.minimize(method=self.fit_algorithm, **self.fitter_kwds)  # minimize the residuals
        self.params = self.fit_result.params


@dataclass
class _TrapBlock:
    """One 1-D trap manifold of :class:`LPLModelSimple1D`.

    ``kind`` decides how the release rate follows the temperature: ``"E"`` traps have
    ``k = s0 exp(-E / kB T)`` and are re-evaluated on a temperature ramp, ``"r"`` traps have the
    temperature-independent tunneling rate ``k = s0 exp(-2 beta r)``.
    """

    kind: Literal["E", "r"]
    axis: np.ndarray  # trap energies [eV] or tunneling distances [nm]
    weights: np.ndarray  # trapezoid quadrature weights of ``axis``
    rho0: np.ndarray  # trap capacity (empty-trap density) of each bin
    k: np.ndarray  # release rate of each bin at the isothermal temperature
    gen: np.ndarray  # filling rate of each bin (light on, constant xi_sep)
    s0: float  # attempt frequency, needed to rebuild ``k`` at another temperature
    base_gen: np.ndarray | None = None  # phi_CS * I0 * rho0 (without the xi_sep factor)
    N_tot: float = 0.0  # integral of rho0 over axis
    xi_sep: float = 0.0
    Q_c: float = np.inf
    p_Q: float = 1.0

    @property
    def size(self) -> int:
        return self.axis.size


class LPLModelSimple1D(LPLModel):
    """No excited state, just traps and the quantum yield of charge separation.

    ``rho_0`` is the trap capacity. The trap manifold is 1-D in energy (``E``), in tunneling
    distance (``r``), or both as two independent blocks (``Er``). Charging of trap bin ``i``
    with light on, and recombination with light off:

        d rho_i / dt = -k_i rho_i(t) + phi_CS * I * rho_0_i * exp(-xi_eff E_i / k_B T)

    release rates:

        k_i = s0 * exp(-E_i / k_B T)      E manifold (Arrhenius)
        k_i = s0 * exp(-2 beta r_i)       r manifold (tunneling, temperature independent)

    ``xi_sep = 0`` fills every trap at the same rate ``phi_CS * I``; ``xi_sep > 0`` suppresses
    deep traps at low temperature. When ``self.dose_dependent_filling`` is ``False`` (default),
    ``xi_eff = xi_sep`` is constant. When ``True``, ``xi_eff`` decreases with the normalized
    accumulated charge ``Q_norm = int rho(E) dE / int rho_0(E) dE``:

        xi_eff(Q) = xi_sep / (1 + (Q_norm / Q_c) ** p_Q)

    so shallow traps fill first at low dose and deeper traps open up at higher accumulated charge
    without introducing a trap-capacity clamp.

        tc = sum(rho_i(t)),    LPL(t) = amp_LPL * (-d tc / dt)
    """

    name = "LPL model with no excited state, just traps"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):
        self.manifold: Literal["E", "r", "Er"] = "E"
        self.dose_dependent_filling: bool = False
        self.n_acum_steps: int = 200
        self._blocks: tuple[_TrapBlock, ...] = ()
        super().__init__(dataset, n_species, set_model)

    def init_params(self) -> Parameters:
        params = Parameters()

        for kind in self._block_kinds:
            self._add_distribution_params(params, kind)

        params.add("log_s0", value=13, min=5, max=20, vary=False)
        params.add("beta", value=1, min=0, max=np.inf, vary=False)  # for Miller-Abraham rate constant

        # quantum yield of charge separation
        params.add("phi_CS", value=0.1, min=0, max=1, vary=True)
        params.add("log_amp_LPL", value=5, min=-20, max=20, vary=True)

        # trap filling ~ exp(-xi_eff E / k_B T); xi_sep = 0 fills all traps equally
        if "E" in self.manifold:
            params.add("xi_sep", value=0, min=0, max=np.inf, vary=False)
            if self.dose_dependent_filling:
                # xi_eff(Q) = xi_sep / (1 + (Q_norm / 10**log_Q_c) ** p_Q), Q_norm = Q / N_tot
                params.add("log_Q_c", value=15, min=-20, max=40, vary=True)
                params.add("p_Q", value=1, min=0.05, max=10, vary=False)

        return params

    @property
    def _block_kinds(self) -> tuple[Literal["E", "r"], ...]:
        """Trap manifolds that are simulated, in ODE state order."""
        return tuple(kind for kind in ("E", "r") if kind in self.manifold)

    @property
    def n_ode_states(self) -> int:
        """Number of ODE state variables (free carrier + trap bins)."""
        return 1 + sum(getattr(self, f"n_{kind}") for kind in self._block_kinds)

    def _trap_axes(self) -> None:
        """Cache the trap axes of the simulated manifolds."""
        key = (self.manifold, self.n_E, self.n_r, self.E_min, self.E_max, self.r_min, self.r_max)
        if self.__dict__.get("_axes_key") == key:
            return
        if "E" in self.manifold:
            self.Es = np.linspace(self.E_min, self.E_max, self.n_E)
        if "r" in self.manifold:
            self.rs = np.linspace(self.r_min, self.r_max, self.n_r)
        self._axes_key = key

    def _prepare(self, params: Parameters) -> None:
        """Build one trap block per simulated manifold at the isothermal temperature ``self._T_iso``."""
        self._trap_axes()
        self.I0 = self.P_irr_mW * 1e-3 * self.lambda_irr_nm * 1e-9 / (sc.h * sc.c)
        s0 = 10 ** params["log_s0"].value
        beta = params["beta"].value
        # photons absorbed per second, shared by every trap bin
        fill_pref = params["phi_CS"].value * self.I0
        xi_sep = params["xi_sep"].value if "E" in self.manifold else 0.0
        if self.dose_dependent_filling and "E" in self.manifold:
            if "log_Q_c" not in params:
                raise ValueError("Parameter 'log_Q_c' is missing; call init_params()/set_model() after enabling dose_dependent_filling.")
            Q_c = 10.0 ** params["log_Q_c"].value
            p_Q = params["p_Q"].value if "p_Q" in params else 1.0
        else:
            Q_c = np.inf
            p_Q = 1.0

        blocks = []
        for kind in self._block_kinds:
            axis = self.Es if kind == "E" else self.rs
            weights = self.trapezoid_weights(axis)
            rho0 = self._distribution(params, kind, axis)
            base_gen = fill_pref * rho0
            N_tot = float(weights @ rho0)
            if kind == "E":
                k = s0 * np.exp(-axis / (KB_EV * self._T_iso))
                # Boltzmann filling: low T favours shallow traps, xi_sep = 0 fills all equally
                fill = self.arrhenius(xi_sep * axis, self._T_iso)
                block_xi, block_Qc, block_pQ = xi_sep, Q_c, p_Q
            else:
                # tunneling is temperature independent
                k = s0 * np.exp(-2.0 * beta * axis)
                fill = np.ones_like(axis)
                block_xi, block_Qc, block_pQ = 0.0, np.inf, 1.0
            blocks.append(
                _TrapBlock(kind, axis, weights, rho0, k, base_gen * fill, s0, base_gen, N_tot, block_xi, block_Qc, block_pQ)
            )
        self._blocks = tuple(blocks)

    def _iter_blocks(self):
        """Yield ``(block, trap_slice, state_slice)``; the state carries the flux in row 0."""
        start = 0
        for block in self._blocks:
            yield block, slice(start, start + block.size), slice(start + 1, start + 1 + block.size)
            start += block.size

    def _initial_traps(self) -> np.ndarray:
        """Starting trap population of the accumulation phase."""
        n_traps = self.n_ode_states - 1
        if self.initial_state is None:
            return np.zeros(n_traps)
        return np.asarray(self.initial_state[1 : 1 + n_traps], dtype=np.float64)

    def _fill_isothermal(self, rho_start: np.ndarray, times: np.ndarray, sol: np.ndarray, charge: bool) -> None:
        """Isothermal charging (light on) or decay (light off) of every trap block."""
        flux = sol[0]
        flux[:] = 0.0
        for block, trap_slice, state_slice in self._iter_blocks():
            rho = np.asarray(rho_start[trap_slice], dtype=np.float64)
            if charge:
                if self.dose_dependent_filling and block.kind == "E" and block.xi_sep > 0.0 and np.isfinite(block.Q_c):
                    rho_work = np.array(rho, dtype=np.float64, copy=True)
                    _iso_charge_Q_nb(
                        rho_work,
                        block.axis,
                        block.k,
                        block.base_gen,
                        block.N_tot,
                        self._T_iso,
                        block.xi_sep,
                        block.Q_c,
                        block.p_Q,
                        times,
                        block.weights,
                        sol[state_slice],
                        flux,
                        True,
                    )
                else:
                    _iso_charge_nb(rho, block.k, block.gen, times, block.weights, sol[state_slice], flux, True)
            else:
                _iso_decay_nb(rho, block.k, times, block.weights, sol[state_slice], flux, True)

    def _fill_tl(self, rho_start: np.ndarray, t_lpl: np.ndarray, sol: np.ndarray) -> None:
        """Decay on a temperature ramp, using the midpoint temperature of each time step."""
        t_mid = np.empty_like(t_lpl)
        t_mid[0] = 0.5 * t_lpl[0]
        t_mid[1:] = 0.5 * (t_lpl[1:] + t_lpl[:-1])
        T_mid = self._eval_temperature(t_mid)

        flux = sol[0]
        flux[:] = 0.0
        for block, trap_slice, state_slice in self._iter_blocks():
            if block.kind == "E":
                rho = np.array(rho_start[trap_slice], dtype=np.float64)  # the kernel advances it in place
                _tl_decay_E_nb(rho, block.axis, block.s0, t_lpl, T_mid, block.weights, sol[state_slice], flux, True)
            else:
                # the tunneling rate does not follow the temperature ramp
                _iso_decay_nb(rho_start[trap_slice], block.k, t_lpl, block.weights, sol[state_slice], flux, True)

    def isothermal_solution(self, u0: np.ndarray, times: np.ndarray, T: float, params: Parameters, irradiation: bool = True) -> np.ndarray:
        self._T_iso = float(T)
        self._prepare(params)
        times = np.asarray(times, dtype=np.float64)
        sol = np.empty((self.n_ode_states, times.size), dtype=np.float64)
        self._fill_isothermal(np.asarray(u0[1:], dtype=np.float64), times, sol, irradiation)
        return sol

    def TL_solution_decay(self, u0: np.ndarray, params: Parameters) -> np.ndarray:
        t_lpl = np.asarray(self.t_lpl, dtype=np.float64)
        self._T_iso = float(self._eval_temperature(t_lpl[:1])[0])
        self._prepare(params)
        sol = np.empty((self.n_ode_states, t_lpl.size), dtype=np.float64)
        self._fill_tl(np.asarray(u0[1:], dtype=np.float64), t_lpl, sol)
        return sol

    def simulate(self, params: Parameters | None = None, times: np.ndarray | None = None) -> np.ndarray:
        params = self.params if params is None else params

        self.t_lpl = self.dataset.times if self.dataset is not None else times
        t_lpl = np.asarray(self.t_lpl, dtype=np.float64)
        self.t_lpl = t_lpl
        T_lpl = self._eval_temperature(t_lpl)
        # charging happens at the temperature where the recorded window starts
        self._T_iso = float(T_lpl[0])
        self._prepare(params)

        rho_start = self._initial_traps()
        if self.exposure_time_s is not None and self.exposure_time_s > 0:
            n_steps = max(int(self.n_acum_steps), 2)
            self.t_acum = np.concatenate(([0.0], np.geomspace(1e-6 * self.exposure_time_s, self.exposure_time_s, n_steps - 1)))
            acc = np.empty((self.n_ode_states, self.t_acum.size), dtype=np.float64)
            self._fill_isothermal(rho_start, self.t_acum, acc, True)
            self.accum_phase_solution = acc
            rho_start = np.ascontiguousarray(acc[1:, -1])
        else:
            self.accum_phase_solution = None

        dec = np.empty((self.n_ode_states, t_lpl.size), dtype=np.float64)
        if np.ptp(T_lpl) < 1e-6:
            self._fill_isothermal(rho_start, t_lpl, dec, False)
        else:
            self._fill_tl(rho_start, t_lpl, dec)
        self.lpl_phase_solution = dec

        if self.post_simulate_callback is not None:
            self.post_simulate_callback(self)

        self.process_solution(params)

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params
        sol = self.lpl_phase_solution

        # total trap population, i.e. the charge available for recombination
        pair = np.zeros(sol.shape[1], dtype=np.float64)
        for block, _, state_slice in self._iter_blocks():
            pair += block.weights @ sol[state_slice]
        self.pair_conc = pair[:, None]

        amp = 10 ** params["log_amp_LPL"].value
        if self.PLQY_fun is None:
            PLQY = np.ones(sol.shape[1])
        else:
            PLQY = np.atleast_1d(self.PLQY_fun(self._eval_temperature(self.t_lpl)))
        self.matrix_opt = amp * sol[0][:, None] * PLQY[:, None]


@dataclass
class _TrapGrid2D:
    """The (r, E) trap grid of :class:`LPLModelSimple2D`, flattened in C order.

    The flat index runs over ``r`` first and ``E`` second, matching the ``reshape(n_r, n_E)``
    used by the plots. Traps are labelled by tunneling distance ``r`` and depth ``E`` with the
    Miller-Abrahams rate ``k = s0 exp(-2 beta r) exp(-E / kB T)``, so only the ``E`` part
    follows a temperature ramp.
    """

    r_axis: np.ndarray  # tunneling distances [nm]
    E_axis: np.ndarray  # trap energies [eV]
    k_tun: np.ndarray  # s0 exp(-2 beta r) of each r bin
    weights: np.ndarray  # trapezoid quadrature weights of the flattened grid
    rho0: np.ndarray  # trap capacity (empty-trap density) of each bin
    k: np.ndarray  # release rate of each bin at the isothermal temperature
    gen: np.ndarray  # filling rate of each bin (light on)

    @property
    def size(self) -> int:
        return self.weights.size


class LPLModelSimple2D(LPLModel):
    """No excited state, just traps on a 2D (r, E) grid and the quantum yield of charge separation.

    No charge capacity, so every trap bin charges at the same relative rate and may overshoot
    ``rho_0``; charging with light on, recombination with light off:

        rho_ij(t) = -k_ij rho_ij(t) + phi_CS * I * rho_0_ij

    Miller-Abrahams release rate:

        k_ij(r, E, T) = s0 * exp(-2 beta r_i) * exp(-E_j / k_B T)

        tc = sum(rho_ij(t)),    LPL(t) = amp_LPL * (-d tc / dt)
    """

    name = "LPL model with no excited state, just traps"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):
        self._grid: _TrapGrid2D | None = None
        super().__init__(dataset, n_species, set_model)

    def init_params(self) -> Parameters:
        params = Parameters()

        for axis in ("E", "r"):
            self._add_distribution_params(params, axis)

        params.add("log_s0", value=13, min=5, max=20, vary=False)
        params.add("beta", value=1, min=0, max=np.inf, vary=False)  # for Miller-Abraham rate constant

        # quantum yield of charge separation
        params.add("phi_CS", value=0.1, min=0, max=1, vary=True)
        params.add("log_amp_LPL", value=5, min=-20, max=20, vary=True)

        return params

    @property
    def n_ode_states(self) -> int:
        """Number of ODE state variables (free carrier + trap bins)."""
        return 1 + self.n_E * self.n_r

    def _trap_axes(self) -> None:
        """Cache the (r, E) grid axes."""
        key = (self.n_E, self.n_r, self.E_min, self.E_max, self.r_min, self.r_max)
        if self.__dict__.get("_axes_key") == key:
            return
        self.Es = np.linspace(self.E_min, self.E_max, self.n_E)
        self.rs = np.linspace(self.r_min, self.r_max, self.n_r)
        self._axes_key = key

    def _prepare(self, params: Parameters) -> None:
        """Build the trap grid with rates at the isothermal temperature ``self._T_iso``."""
        self._trap_axes()
        self.I0 = self.P_irr_mW * 1e-3 * self.lambda_irr_nm * 1e-9 / (sc.h * sc.c)
        s0 = 10 ** params["log_s0"].value
        beta = params["beta"].value
        rho0 = np.outer(self._distribution(params, "r", self.rs), self._distribution(params, "E", self.Es))
        k_tun = s0 * np.exp(-2.0 * beta * self.rs)
        arrhenius = np.exp(-self.Es / (KB_EV * self._T_iso))
        self._grid = _TrapGrid2D(
            r_axis=self.rs,
            E_axis=self.Es,
            k_tun=k_tun,
            weights=np.outer(self.trapezoid_weights(self.rs), self.trapezoid_weights(self.Es)).ravel(),
            rho0=rho0.ravel(),
            k=np.outer(k_tun, arrhenius).ravel(),
            gen=(params["phi_CS"].value * self.I0 * rho0).ravel(),
        )

    def _initial_traps(self) -> np.ndarray:
        """Starting trap population of the accumulation phase."""
        n_traps = self.n_ode_states - 1
        if self.initial_state is None:
            return np.zeros(n_traps)
        return np.asarray(self.initial_state[1 : 1 + n_traps], dtype=np.float64)

    def _fill_isothermal(self, rho_start: np.ndarray, times: np.ndarray, sol: np.ndarray, charge: bool) -> None:
        """Exact isothermal charging (light on) or decay (light off) on the whole grid."""
        flux = sol[0]
        flux[:] = 0.0
        grid = self._grid
        if charge:
            _iso_charge_nb(rho_start, grid.k, grid.gen, times, grid.weights, sol[1:], flux, True)
        else:
            _iso_decay_nb(rho_start, grid.k, times, grid.weights, sol[1:], flux, True)

    def _fill_tl(self, rho_start: np.ndarray, t_lpl: np.ndarray, sol: np.ndarray) -> None:
        """Decay on a temperature ramp, using the midpoint temperature of each time step."""
        t_mid = np.empty_like(t_lpl)
        t_mid[0] = 0.5 * t_lpl[0]
        t_mid[1:] = 0.5 * (t_lpl[1:] + t_lpl[:-1])
        T_mid = self._eval_temperature(t_mid)

        grid = self._grid
        rho = np.array(rho_start, dtype=np.float64)  # the kernel advances it in place
        _tl_decay_2d_nb(rho, grid.k_tun, grid.E_axis, t_lpl, T_mid, grid.weights, sol[1:], sol[0])

    def simulate(self, params: Parameters | None = None, times: np.ndarray | None = None) -> np.ndarray:
        params = self.params if params is None else params

        self.t_lpl = self.dataset.times if self.dataset is not None else times
        t_lpl = np.asarray(self.t_lpl, dtype=np.float64)
        self.t_lpl = t_lpl
        T_lpl = self._eval_temperature(t_lpl)
        # charging happens at the temperature where the recorded window starts
        self._T_iso = float(T_lpl[0])
        self._prepare(params)

        rho_start = self._initial_traps()
        if self.exposure_time_s is not None and self.exposure_time_s > 0:
            if self.__dict__.get("_acc_exposure") != self.exposure_time_s:
                self.t_acum = np.linspace(0.0, self.exposure_time_s, 100)
                self._acc_exposure = self.exposure_time_s
            acc = np.empty((self.n_ode_states, self.t_acum.size), dtype=np.float64)
            self._fill_isothermal(rho_start, self.t_acum, acc, True)
            self.accum_phase_solution = acc
            rho_start = np.ascontiguousarray(acc[1:, -1])
        else:
            self.accum_phase_solution = None

        dec = np.empty((self.n_ode_states, t_lpl.size), dtype=np.float64)
        if np.ptp(T_lpl) < 1e-6:
            self._fill_isothermal(rho_start, t_lpl, dec, False)
        else:
            self._fill_tl(rho_start, t_lpl, dec)
        self.lpl_phase_solution = dec

        if self.post_simulate_callback is not None:
            self.post_simulate_callback(self)

        self.process_solution(params)

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params
        sol = self.lpl_phase_solution

        # total trap population, i.e. the charge available for recombination
        self.pair_conc = (self._grid.weights @ sol[1:])[:, None]

        amp = 10 ** params["log_amp_LPL"].value
        if self.PLQY_fun is None:
            PLQY = np.ones(sol.shape[1])
        else:
            PLQY = np.atleast_1d(self.PLQY_fun(self._eval_temperature(self.t_lpl)))
        self.matrix_opt = amp * sol[0][:, None] * PLQY[:, None]


class LPLModelCT(LPLModel):
    """

    Attributes
    ----------

    Methods
    -------

    """

    name = "LPL model with single CT state 1D"

    def init_params(self) -> Parameters:
        params = super().init_params()

        # global amplitude for multi-experiment fit
        params.add("log_amp_CT", value=-10, min=-30, max=30, vary=True)
        params.add("k_CT_rnr", value=1e7, min=0, max=1e10, vary=True)

        return params

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        """RHS and analytic Jacobian of the arrowhead system with a
        *saturable* trapping term (Pauli blocking).

        T_fun(t), I_fun(t): temperature and generation-rate protocols, which
        lets the same system serve isothermal charging, LPL decay, and TL ramps.
        """

        # simulate the current distribution of trap depths
        rho_0 = self.get_rho_0(params)

        NE = len(self.Es)
        idx = np.arange(1, NE + 1)
        N_tot = np.trapezoid(rho_0, self.Es)
        if not np.isfinite(N_tot) or N_tot <= 0:
            raise RuntimeError(f"trap distribution integrates to {N_tot}; peak is probably narrower than the E grid")
        w_E = self.trapezoid_weights(self.Es)

        s0 = 10 ** params["log_s0"].value
        k_rnr = params["k_CT_rnr"].value

        def rhs(t, u):
            T = T_fun(t)
            k_sep = self.capture_rates(params, T)
            kE = s0 * self.arrhenius(self.Es, T)
            nS, rho = u[0], u[1:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot  # vacant fraction density; int q in [0, 1]
            CS = k_sep * nS * q
            CR = kE * rho
            dn = I_fun(t) - k_rnr * nS - np.sum(w_E * (CS - CR))
            return np.concatenate(([dn], CS - CR))

        def jac(t, u):
            T = T_fun(t)
            k_sep = self.capture_rates(params, T)
            kE = s0 * self.arrhenius(self.Es, T)
            nS, rho = u[0], u[1:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot
            # d(capture)/d(rho) = -k_sep*nS/N_tot, only where not clipped full
            blocking = np.where(q > 0, k_sep * nS / N_tot, 0.0)
            J = np.zeros((NE + 1, NE + 1))
            J[0, 0] = -k_rnr - np.sum(w_E * k_sep * q)
            J[0, 1:] = w_E * (kE + blocking)
            J[1:, 0] = k_sep * q
            J[idx, idx] = -kE - blocking
            return J

        return rhs, jac

    def build_semianalytical_emitter(self, params: Parameters, T: float) -> EmitterSystem:
        # dn/dt = I - k_rnr n + R; mono-exponential decay of the CT state
        one = np.ones(1)
        return EmitterSystem(M=np.array([[params["k_CT_rnr"].value]]), g=one, f=one, c=one, k_sep=self.capture_rates(params, T))

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params

        exc_state = self.lpl_phase_solution[0, :][:, None]
        self.pair_conc = np.trapezoid(self.lpl_phase_solution[1:, :], self.Es, axis=0)[:, None]

        # fill matrix_opt
        amp = 10 ** params["log_amp_CT"].value
        PLQY = 1
        if self.PLQY_fun is not None and self.temp_fun is not None:
            Ts = self.temp_fun(self.dataset.times)
            PLQY = np.atleast_1d(self.PLQY_fun(Ts))[:, None]  # column, else (n,1)*(n,) broadcasts to (n,n)
            # print("working here", PLQY)

        self.matrix_opt = amp * exc_state * PLQY


class LPLModelCT2D(LPLModel):
    """

    Attributes
    ----------

    Methods
    -------

    """

    name = "LPL model with single CT state 2D"

    @property
    def n_ode_states(self) -> int:
        return self.n_E * self.n_r + self.n_species

    def init_params(self) -> Parameters:
        # trap-depth params, log_s0, beta from LPLModel; separable (r, E) distribution
        params = super().init_params()
        self._add_distribution_params(params, "r")
        params["beta"].vary = True

        params.add("log_amp_CT", value=-10, min=-30, max=30, vary=True)
        params.add("k_CT_rnr", value=1e7, min=0, max=1e10, vary=True)

        return params

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        """RHS and analytic Jacobian of the arrowhead system with a
        *saturable* trapping term (Pauli blocking) on a (r, E) grid.

        Recombination uses the Miller–Abrahams rate
        ``k(r,E,T) = 10**log_s0 * exp(-2 β r - E / k_B T)``.

        T_fun(t), I_fun(t): temperature and generation-rate protocols, which
        lets the same system serve isothermal charging, LPL decay, and TL ramps.
        """

        rho_0_r, rho_0_E = self.get_rho_0_2D(params)
        rho_0 = np.outer(rho_0_r, rho_0_E)

        NE = self.n_E
        NR = self.n_r
        N = NR * NE
        idx = np.arange(1, N + 1)
        w = self.trapezoid_weights_2D(self.rs, self.Es)
        N_tot = np.sum(w * rho_0)
        if not np.isfinite(N_tot) or N_tot <= 0:
            raise RuntimeError(f"trap distribution integrates to {N_tot}; peak is probably narrower than the (r, E) grid")

        s0 = 10 ** params["log_s0"].value
        beta = params["beta"].value
        k_rnr = params["k_CT_rnr"].value

        def rhs(t, u):
            T = T_fun(t)
            k_CR = self.miller_abraham_rate(self.rs[:, None], self.Es[None, :], T, beta, s0)
            k_sep = self.capture_rates(params, T)[None, :]  # depends on E only
            nS, rho = u[0], u[1:]
            _rho = rho.reshape(NR, NE)
            q = np.maximum(rho_0 - _rho, 0.0) / N_tot  # vacant fraction density; int q in [0, 1]
            CS = k_sep * nS * q
            CR = k_CR * _rho
            dn = I_fun(t) - k_rnr * nS - np.sum(w * (CS - CR))
            return np.concatenate(([dn], (CS - CR).ravel()))

        def jac(t, u):
            T = T_fun(t)
            k_CR = self.miller_abraham_rate(self.rs[:, None], self.Es[None, :], T, beta, s0)
            k_sep = self.capture_rates(params, T)[None, :]
            nS, rho = u[0], u[1:]
            _rho = rho.reshape(NR, NE)
            q = np.maximum(rho_0 - _rho, 0.0) / N_tot
            # d(capture)/d(rho) = -k_sep*nS/N_tot, only where not clipped full
            blocking = np.where(q > 0, k_sep * nS / N_tot, 0.0)
            J = np.zeros((N + 1, N + 1))
            J[0, 0] = -k_rnr - np.sum(w * k_sep * q)
            J[0, 1:] = (w * (k_CR + blocking)).ravel()
            J[1:, 0] = (k_sep * q).ravel()
            J[idx, idx] = -(k_CR + blocking).ravel()
            return J

        return rhs, jac

    def build_semianalytical_emitter(self, params: Parameters, T: float) -> EmitterSystem:
        # dn/dt = I - k_rnr n + R; mono-exponential decay of the CT state
        one = np.ones(1)
        k_sep = np.broadcast_to(self.capture_rates(params, T), (self.n_r, self.n_E)).ravel()
        return EmitterSystem(M=np.array([[params["k_CT_rnr"].value]]), g=one, f=one, c=one, k_sep=k_sep)

    def semianalytical_traps(self, params: Parameters) -> tuple[np.ndarray, np.ndarray]:
        rho_0_r, rho_0_E = self.get_rho_0_2D(params)
        return np.outer(rho_0_r, rho_0_E).ravel(), self.trapezoid_weights_2D(self.rs, self.Es).ravel()

    def trap_release_rates(self, params: Parameters, T: float | np.ndarray) -> np.ndarray:
        # Miller–Abrahams k(r, E, T) = s0 exp(-2 β r) exp(-E / k_B T), flattened r-major like the ODE states
        tunneling = 10 ** params["log_s0"].value * np.exp(-2 * params["beta"].value * self.rs)  # (n_r,)
        thermal = self.arrhenius(self.Es, T)  # (..., n_E)
        k = tunneling[:, None] * thermal[..., None, :]  # (..., n_r, n_E)
        return k.reshape(*thermal.shape[:-1], -1)

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params

        exc_state = self.lpl_phase_solution[0, :][:, None]
        w = self.trapezoid_weights_2D(self.rs, self.Es)
        rho = self.lpl_phase_solution[1:, :].reshape(self.n_r, self.n_E, -1)
        self.pair_conc = np.sum(w[..., None] * rho, axis=(0, 1))[:, None]

        amp = 10 ** params["log_amp_CT"].value
        PLQY = 1
        if self.PLQY_fun is not None and self.temp_fun is not None:
            Ts = self.temp_fun(self.dataset.times)
            PLQY = np.atleast_1d(self.PLQY_fun(Ts))[:, None]  # column, else (n,1)*(n,) broadcasts to (n,n)
            # print("working here", PLQY)

        self.matrix_opt = amp * exc_state * PLQY


class LPLModelCTiso2D(LPLModelCT2D):
    """Isothermal 2D trap model collapsed onto a 1D Miller–Abrahams rate grid.

    Uses the same separable ``(r, E)`` distribution parameters as
    ``LPLModelCT2D``. At the temperature ``T_fun(0)`` the 2D capacity
    ``w ρ0(r,E)`` is histogrammed onto ``n_k`` log-spaced rate bins
    ``k = 10**log_s0 exp(-2 β r - E / k_B T)``. The ODE then has ``n_k + 1``
    states (CT + iso-k groups) instead of ``n_r n_E + 1``.

    Valid only for isothermal charging/decay: group rates are frozen at
    the grouping temperature. ``dist-*-E`` plots show capacity vs
    ``log10 k``.
    """

    name = "LPL model with single CT state, isothermal 2D (rate-binned)"
    iso_rate_axis = True

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):
        self.n_k: int = 80
        self.ks: np.ndarray | None = None
        self.T_iso: float | None = None
        super().__init__(dataset, n_species, set_model)

    @property
    def n_ode_states(self) -> int:
        return self.n_k + self.n_species

    def _project_iso_rate(self, params: Parameters, T: float):
        """Push ``w ρ0(r,E)`` onto ``n_k`` log-``k`` bins at temperature ``T``.

        Returns bin capacities, capacity-weighted release and trap-filling rates per bin, and the total capacity.
        """
        rho_0_r, rho_0_E = self.get_rho_0_2D(params)
        rho_0 = np.outer(rho_0_r, rho_0_E)
        cap = self.trapezoid_weights_2D(self.rs, self.Es) * rho_0
        N_tot = float(cap.sum())

        s0 = 10 ** params["log_s0"].value
        beta = params["beta"].value
        k = np.maximum(
            self.miller_abraham_rate(self.rs[:, None], self.Es[None, :], T, beta, s0),
            1e-300,
        )
        k_flat = k.ravel()
        cap_flat = cap.ravel()
        k_sep_flat = np.broadcast_to(self.capture_rates(params, T), k.shape).ravel()

        k_min = float(k_flat.min())
        k_max = float(k_flat.max())
        if not np.isfinite(k_max) or k_max <= k_min:
            edges = np.array([k_min, k_min * 10.0])
            n_k = 1
        else:
            edges = np.logspace(np.log10(k_min), np.log10(k_max), self.n_k + 1)
            n_k = self.n_k

        bin_idx = np.clip(np.digitize(k_flat, edges, right=True) - 1, 0, n_k - 1)
        N0 = np.zeros(n_k)
        k_wsum = np.zeros(n_k)
        k_sep_wsum = np.zeros(n_k)
        np.add.at(N0, bin_idx, cap_flat)
        np.add.at(k_wsum, bin_idx, cap_flat * k_flat)
        np.add.at(k_sep_wsum, bin_idx, cap_flat * k_sep_flat)

        ks = np.sqrt(edges[:-1] * edges[1:])
        k_seps = np.full(n_k, params["k_sep_0"].value)
        occupied = N0 > 0
        ks[occupied] = k_wsum[occupied] / N0[occupied]
        k_seps[occupied] = k_sep_wsum[occupied] / N0[occupied]
        return N0, ks, k_seps, N_tot

    def get_rho_0(self, params: Parameters | None = None) -> np.ndarray:
        params = self.params if params is None else params
        T = self.T_iso
        if T is None:
            T = float(self.temp_fun(0.0)) if self.temp_fun is not None else 300.0
        N0, ks, _, _ = self._project_iso_rate(params, T)
        self.ks = ks
        self.Es = np.log10(ks)
        return N0

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        """Same saturable CT / trap system as ``LPLModelCT``, on iso-``k`` bins.

        Rates are frozen at ``T_fun(0)`` (isothermal grouping).
        """
        T = float(T_fun(0.0))
        self.T_iso = T
        N0, ks, k_sep, N_tot = self._project_iso_rate(params, T)
        self.ks = ks
        self.Es = np.log10(ks)

        if N_tot <= 0:
            raise ValueError("Projected trap capacity N_tot is zero; check (r, E) distributions.")

        NK = self.n_k
        idx = np.arange(1, NK + 1)
        k_rnr = params["k_CT_rnr"].value

        def rhs(t, u):
            nS, N = u[0], u[1:]
            q = np.maximum(N0 - N, 0.0) / N_tot
            CS = k_sep * nS * q
            CR = ks * N
            dn = I_fun(t) - k_rnr * nS - np.sum(CS - CR)
            return np.concatenate(([dn], CS - CR))

        def jac(t, u):
            nS, N = u[0], u[1:]
            q = np.maximum(N0 - N, 0.0) / N_tot
            blocking = np.where(q > 0, k_sep * nS / N_tot, 0.0)
            J = np.zeros((NK + 1, NK + 1))
            J[0, 0] = -k_rnr - np.sum(k_sep * q)
            J[0, 1:] = ks + blocking
            J[1:, 0] = k_sep * q
            J[idx, idx] = -ks - blocking
            return J

        return rhs, jac

    def semianalytical_traps(self, params: Parameters) -> tuple[np.ndarray, np.ndarray]:
        raise NotImplementedError("Use LPLModelCT2D with simulation_method='semianalytical' instead of the rate-binned model.")

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params

        exc_state = self.lpl_phase_solution[0, :][:, None]
        self.pair_conc = np.sum(self.lpl_phase_solution[1:, :], axis=0)[:, None]
        amp = 10 ** params["log_amp_CT"].value
        self.matrix_opt = amp * exc_state


class LPLModelST(LPLModel):
    """

    Attributes
    ----------

    Methods
    -------

    """

    name = "LPL model with singlet and triplet states"

    def init_params(self) -> Parameters:
        params = super().init_params()

        # global amplitude for multi-experiment fit
        params.add("amp_S", value=1, min=0, max=np.inf, vary=True)
        params.add("amp_T", value=1, min=0, max=np.inf, vary=True)
        params.add("k_S_rnr", value=1e5, min=0, max=1e10, vary=True)
        params.add("k_T_rnr", value=1, min=0, max=1e10, vary=True)
        params.add("k_isc", value=1e2, min=0, max=1e10, vary=True)
        params.add("k_risc", value=0, min=0, max=1e10, vary=True)

        return params

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        """RHS and analytic Jacobian of the arrowhead system with a
        *saturable* trapping term (Pauli blocking).

        T_fun(t), I_fun(t): temperature and generation-rate protocols, which
        lets the same system serve isothermal charging, LPL decay, and TL ramps.
        """

        # simulate the current distribution of trap depths
        rho_0 = self.get_rho_0(params)

        NE = len(self.Es)
        n = self.n_species
        idx = np.arange(n, NE + n)
        N_tot = np.trapezoid(rho_0, self.Es)
        if not np.isfinite(N_tot) or N_tot <= 0:
            raise RuntimeError(f"trap distribution integrates to {N_tot}; peak is probably narrower than the E grid")
        w_E = self.trapezoid_weights(self.Es)

        s0 = 10 ** params["log_s0"].value
        k_S_rnr = params["k_S_rnr"].value
        k_T_rnr = params["k_T_rnr"].value
        k_isc = params["k_isc"].value
        k_risc = params["k_risc"].value
        fS = 1 / 4
        fT = 3 / 4

        def rhs(t, u):
            T = T_fun(t)
            kE = s0 * self.arrhenius(self.Es, T)
            k_sep = self.capture_rates(params, T)
            nS, nT, rho = u[0], u[1], u[2:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot  # vacant fraction density; int q in [0, 1]
            CS = k_sep * nS * q
            CR = kE * rho
            rec_sum = (w_E * CR).sum()
            dnS = I_fun(t) - (k_S_rnr + k_isc) * nS - np.sum(w_E * CS) + fS * rec_sum + k_risc * nT
            dnT = k_isc * nS - (k_T_rnr + k_risc) * nT + fT * rec_sum

            return np.concatenate(([dnS, dnT], CS - CR))

        def jac(t, u):
            T = T_fun(t)
            kE = s0 * self.arrhenius(self.Es, T)
            k_sep = self.capture_rates(params, T)
            nS, nT, rho = u[0], u[1], u[2:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot
            # d(capture)/d(rho) = -k_sep*nS/N_tot where not clipped
            blocking = np.where(q > 0, k_sep * nS / N_tot, 0.0)

            J = np.zeros((NE + 2, NE + 2))
            # dnS row
            J[0, 0] = -(k_S_rnr + k_isc) - np.sum(w_E * k_sep * q)
            J[0, 1] = k_risc
            J[0, 2:] = w_E * (fS * kE + blocking)
            # dnT row
            J[1, 0] = k_isc
            J[1, 1] = -(k_T_rnr + k_risc)
            J[1, 2:] = fT * w_E * kE
            # drho rows
            J[2:, 0] = k_sep * q
            J[idx, idx] = -kE - blocking
            return J

        return rhs, jac

    def build_semianalytical_emitter(self, params: Parameters, T: float) -> EmitterSystem:
        # singlet/triplet with ISC/RISC; bi-exponential decay of the emitter states
        k_S = params["k_S_rnr"].value + params["k_isc"].value
        k_T = params["k_T_rnr"].value + params["k_risc"].value
        M = np.array([[k_S, -params["k_risc"].value], [-params["k_isc"].value, k_T]])
        return EmitterSystem(M=M, g=np.array([1.0, 0.0]), f=np.array([1 / 4, 3 / 4]), c=np.array([1.0, 0.0]), k_sep=self.capture_rates(params, T))

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params

        exc_state_S = self.lpl_phase_solution[0, :][:, None]
        exc_state_T = self.lpl_phase_solution[1, :][:, None]
        self.pair_conc = np.trapezoid(self.lpl_phase_solution[2:, :], self.Es, axis=0)[:, None]

        # fill matrix_opt
        amp_S = params["amp_S"].value
        amp_T = params["amp_T"].value
        self.matrix_opt = amp_S * exc_state_S + amp_T * exc_state_T


class LPLModelSTDispersion(LPLModel):
    """Singlet/triplet LPL model with a 1-D correlated rate dispersion.

    Each quadrature node ``z`` is a molecular subpopulation. Generation,
    trapping, and recombination return are weighted by the truncated
    Gaussian density ``p(z)``; each node has its own (lognormally mapped)
    rates, coupled through the shared latent coordinate ``z``.

    ``rate_z_corr`` sets how each rate tracks ``z``: ``+1`` (default) is
    fully correlated, ``-1`` is anticorrelated, ``0`` ignores ``z``.
    Example:: ``model.rate_z_corr['k_isc'] = -1``.
    """

    name = "LPL model with singlet and triplet states with rate constant dispersion"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):

        self.n_disp = 30  # number of dispersion points for singlet and triplet state
        self.n_species = 2 * self.n_disp
        self.kST_points = np.linspace(-3, 3, self.n_disp)
        self.kST_weights = self.trapezoid_weights(self.kST_points)
        self.rate_z_corr = dict(k_S_rnr=1, k_T_rnr=1, k_isc=1, k_risc=1)

        super().__init__(dataset, 2 * self.n_disp, set_model)

    def init_params(self) -> Parameters:
        params = super().init_params()

        # global amplitude for multi-experiment fit
        params.add("amp_S", value=1, min=0, max=np.inf, vary=True)
        params.add("amp_T", value=1, min=0, max=np.inf, vary=True)
        params.add("k_S_rnr", value=1e5, min=0, max=1e10, vary=True)
        params.add("k_S_rnr_sigma", value=0, min=0, max=np.inf, vary=True)
        params.add("k_T_rnr", value=1, min=0, max=1e10, vary=True)
        params.add("k_T_rnr_sigma", value=0, min=0, max=np.inf, vary=True)
        params.add("k_isc", value=1e2, min=0, max=1e10, vary=True)
        params.add("k_isc_sigma", value=0, min=0, max=np.inf, vary=True)
        params.add("k_risc", value=0, min=0, max=1e10, vary=True)
        params.add("k_risc_sigma", value=0, min=0, max=np.inf, vary=True)

        return params

    def _lognormal_rates(self, rate: float, sigma: float, corr: float = 1) -> np.ndarray:
        """Map the shared latent coordinate ``z`` to a strictly positive rate.

        ``rate`` and ``sigma`` are the arithmetic mean and standard
        deviation of the implied lognormal. ``corr`` is the coupling to
        ``z`` (``+1`` correlated, ``-1`` anticorrelated, ``0`` constant).
        ``sigma == 0`` recovers a constant rate; ``rate <= 0`` returns
        zeros (e.g. disabled RISC).

        # sigma is relative to the rate, so it can be [0, 1] typically but can be larger
        """

        sigma = sigma * rate

        z = self.kST_points
        if rate <= 0:
            return np.zeros_like(z)
        if sigma <= 0 or corr == 0:
            return np.full_like(z, rate)

        log_sigma = np.sqrt(np.log1p((sigma / rate) ** 2))
        a = corr * log_sigma
        return rate * np.exp(a * z - 0.5 * a**2)

    def _population_pdf(self) -> np.ndarray:
        p = self.gaussian(self.kST_points, 0, 1)
        return p / np.dot(self.kST_weights, p)

    def build_saturable_rhs_jac(self, params: Parameters, T_fun: Callable, I_fun: Callable):
        """RHS and analytic Jacobian of the arrowhead system with a
        *saturable* trapping term (Pauli blocking).

        T_fun(t), I_fun(t): temperature and generation-rate protocols, which
        lets the same system serve isothermal charging, LPL decay, and TL ramps.
        """

        rho_0 = self.get_rho_0(params)

        NE = len(self.Es)
        n = self.n_species
        n_disp = self.n_disp
        N_tot = np.trapezoid(rho_0, self.Es)
        if not np.isfinite(N_tot) or N_tot <= 0:
            raise RuntimeError(f"trap distribution integrates to {N_tot}; peak is probably narrower than the E grid")
        w_E = self.trapezoid_weights(self.Es)
        w_z = self.kST_weights
        p = self._population_pdf()

        s0 = 10 ** params["log_s0"].value
        fS = 1 / 4
        fT = 3 / 4

        corr = self.rate_z_corr
        k_S_rnr_points = self._lognormal_rates(params["k_S_rnr"].value, params["k_S_rnr_sigma"].value, corr["k_S_rnr"])
        k_T_rnr_points = self._lognormal_rates(params["k_T_rnr"].value, params["k_T_rnr_sigma"].value, corr["k_T_rnr"])
        k_isc_points = self._lognormal_rates(params["k_isc"].value, params["k_isc_sigma"].value, corr["k_isc"])
        k_risc_points = self._lognormal_rates(params["k_risc"].value, params["k_risc_sigma"].value, corr["k_risc"])

        def rhs(t, u):
            T = T_fun(t)
            kE = s0 * self.arrhenius(self.Es, T)
            k_sep = self.capture_rates(params, T)
            nS = u[:n_disp]
            nT = u[n_disp:n]
            rho = u[n:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot  # vacant fraction density; int q in [0, 1]
            nS_tot = np.dot(w_z, nS)
            capture_rate = np.dot(w_E, k_sep * q)  # total trap-filling rate of each singlet
            CS = k_sep * nS_tot * q
            CR = kE * rho
            rec_sum = np.dot(w_E, CR)

            dnS = p * I_fun(t) - (k_S_rnr_points + k_isc_points) * nS + fS * rec_sum * p + k_risc_points * nT - capture_rate * nS
            dnT = k_isc_points * nS - (k_T_rnr_points + k_risc_points) * nT + fT * rec_sum * p

            return np.concatenate((dnS, dnT, CS - CR))

        def jac(t, u):
            T = T_fun(t)
            kE = s0 * self.arrhenius(self.Es, T)
            k_sep = self.capture_rates(params, T)
            nS = u[:n_disp]
            rho = u[n:]
            q = np.maximum(rho_0 - rho, 0.0) / N_tot
            blocking = q > 0
            capture_rate = np.dot(w_E, k_sep * q)
            nS_tot = np.dot(w_z, nS)
            rec_grad = w_E * kE
            Q_grad = np.where(blocking, -w_E * k_sep / N_tot, 0.0)

            J = np.zeros((n + NE, n + NE))
            np.fill_diagonal(J[:n_disp, :n_disp], -(k_S_rnr_points + k_isc_points + capture_rate))
            np.fill_diagonal(J[:n_disp, n_disp:n], k_risc_points)
            J[:n_disp, n:] = fS * p[:, None] * rec_grad[None, :] - nS[:, None] * Q_grad[None, :]

            np.fill_diagonal(J[n_disp:n, :n_disp], k_isc_points)
            np.fill_diagonal(J[n_disp:n, n_disp:n], -(k_T_rnr_points + k_risc_points))
            J[n_disp:n, n:] = fT * p[:, None] * rec_grad[None, :]

            J[n:, :n_disp] = (k_sep * q)[:, None] * w_z[None, :]
            np.fill_diagonal(J[n:, n:], -kE - np.where(blocking, k_sep * nS_tot / N_tot, 0.0))
            return J

        return rhs, jac

    def build_semianalytical_emitter(self, params: Parameters, T: float) -> EmitterSystem:
        nd = self.n_disp
        p = self._population_pdf()
        corr = self.rate_z_corr
        k_S_rnr = self._lognormal_rates(params["k_S_rnr"].value, params["k_S_rnr_sigma"].value, corr["k_S_rnr"])
        k_T_rnr = self._lognormal_rates(params["k_T_rnr"].value, params["k_T_rnr_sigma"].value, corr["k_T_rnr"])
        k_isc = self._lognormal_rates(params["k_isc"].value, params["k_isc_sigma"].value, corr["k_isc"])
        k_risc = self._lognormal_rates(params["k_risc"].value, params["k_risc_sigma"].value, corr["k_risc"])

        # per-node singlet/triplet blocks; states ordered [nS_0..nS_nd-1, nT_0..nT_nd-1]
        i = np.arange(nd)
        M = np.zeros((2 * nd, 2 * nd))
        M[i, i] = k_S_rnr + k_isc
        M[i, nd + i] = -k_risc
        M[nd + i, i] = -k_isc
        M[nd + i, nd + i] = k_T_rnr + k_risc
        zeros = np.zeros(nd)
        return EmitterSystem(
            M=M,
            g=np.concatenate((p, zeros)),
            f=np.concatenate((p / 4, 3 * p / 4)),
            c=np.concatenate((self.kST_weights, zeros)),
            k_sep=self.capture_rates(params, T),
        )

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params

        nS = self.lpl_phase_solution[: self.n_disp, :]
        nT = self.lpl_phase_solution[self.n_disp : 2 * self.n_disp, :]
        exc_state_S = np.dot(self.kST_weights, nS)[:, None]
        exc_state_T = np.dot(self.kST_weights, nT)[:, None]
        self.pair_conc = np.trapezoid(self.lpl_phase_solution[2 * self.n_disp :, :], self.Es, axis=0)[:, None]

        amp_S = params["amp_S"].value
        amp_T = params["amp_T"].value
        self.matrix_opt = amp_S * exc_state_S + amp_T * exc_state_T


# =============================================================================
# Extended 1D trap models: Berthelot-Hurd phonon-assisted tunneling,
# Meyer-Neldel compensation, multi-band finite trap capacity, dose-dependent
# activated trapping, and thermally activated exciton-polaron quenching.
# =============================================================================


@njit(cache=True)
def _t_eff_nb(T: float, theta_E: float) -> float:
    """Quantum effective temperature (theta_E / 2) * coth(theta_E / (2 T))."""
    T_safe = T if T > 1.0 else 1.0
    if theta_E < 1e-4:
        return T_safe
    x = theta_E / (2.0 * T_safe)
    if x > 50.0:
        return 0.5 * theta_E
    return (0.5 * theta_E) / np.tanh(x)


@njit(cache=True)
def _xi_eff_obs_nb(Q_obs: float, Q_c: float, xi: float, p_Q: float) -> float:
    """Overflow-safe dose-dependent barrier xi / (1 + (Q_obs / Q_c) ** p_Q)."""
    if xi <= 0.0 or Q_obs <= 0.0 or Q_c <= 0.0 or not np.isfinite(Q_c):
        return xi
    log_term = p_Q * np.log(Q_obs / Q_c)
    if log_term > 700.0:
        return 0.0
    if log_term < -700.0:
        return xi
    return xi / (1.0 + np.exp(log_term))


@njit(cache=True)
def _step_pop_nb(n_cur: float, G: float, g_sat: float, k_loss: float, dt: float) -> float:
    """Exact exponential-integrator step for dn/dt = G - (g_sat + k_loss) * n."""
    rate = g_sat + k_loss
    rt = rate * dt
    if rt < 1e-7:
        return n_cur + (G - rate * n_cur) * dt
    neq = G / rate
    return neq + (n_cur - neq) * np.exp(-rt)


@njit(cache=True)
def _iso_charge_multiband_nb(
    pops,
    axis,
    k_iso,
    G_bands,
    gsat_bands,
    weights,
    amp_obs: float,
    T_bar: float,
    xi: float,
    x_ref: float,
    Q_c: float,
    p_Q: float,
    alpha_q: float,
    b_T: float,
    times,
    rho_out,
    flux_out,
    add_flux: bool,
):
    """Midpoint exponential-Euler charging for multi-band traps with distinct capacities.

    Advances ``pops`` of shape ``(n_bands, n_bins)`` in place and writes the total
    populated density ``sum_b pops[b, :]`` to ``rho_out`` and recombination flux to
    ``flux_out``.
    """
    nb = pops.shape[0]
    n = pops.shape[1]
    nt = times.shape[0]
    t_prev = 0.0
    use_bar = xi > 0.0

    for j in range(nt):
        t = times[j]
        dt = t - t_prev
        if dt > 0.0:
            half = 0.5 * dt
            Q0 = 0.0
            for b in range(nb):
                for i in range(n):
                    Q0 += weights[i] * pops[b, i]
            Q0_obs = amp_obs * Q0
            xi0 = _xi_eff_obs_nb(Q0_obs, Q_c, xi, p_Q) if use_bar else 0.0
            qf0 = 1.0 / (1.0 + alpha_q * Q0_obs) if alpha_q > 0.0 else 1.0

            Q_mid = 0.0
            for i in range(n):
                bar0 = 1.0
                if use_bar and xi0 > 0.0:
                    dx = axis[i] - x_ref
                    if dx > 0.0:
                        bar0 = np.exp(-xi0 * dx / T_bar)
                fac0 = qf0 * bar0
                ki = k_iso[i] + b_T
                for b in range(nb):
                    pm = _step_pop_nb(pops[b, i], G_bands[b, i] * fac0, gsat_bands[b] * fac0, ki, half)
                    Q_mid += weights[i] * pm

            Qm_obs = amp_obs * Q_mid
            xi_m = _xi_eff_obs_nb(Qm_obs, Q_c, xi, p_Q) if use_bar else 0.0
            qfm = 1.0 / (1.0 + alpha_q * Qm_obs) if alpha_q > 0.0 else 1.0

            for i in range(n):
                barm = 1.0
                if use_bar and xi_m > 0.0:
                    dx = axis[i] - x_ref
                    if dx > 0.0:
                        barm = np.exp(-xi_m * dx / T_bar)
                facm = qfm * barm
                ki = k_iso[i] + b_T
                for b in range(nb):
                    pops[b, i] = _step_pop_nb(pops[b, i], G_bands[b, i] * facm, gsat_bands[b] * facm, ki, dt)

        flux = 0.0
        for i in range(n):
            tot = 0.0
            for b in range(nb):
                tot += pops[b, i]
            rho_out[i, j] = tot
            flux += weights[i] * k_iso[i] * tot
        if add_flux:
            flux_out[j] += flux
        else:
            flux_out[j] = flux
        t_prev = t


@njit(cache=True)
def _tl_decay_bh_nb(rho, us, T_B: float, theta_E: float, times, T_mid, w, rho_out, flux_out, add_flux: bool):
    """Midpoint TL decay under Berthelot-Hurd phonon-assisted tunneling.

    k(u, T) = exp(-u + T_eff(T, theta_E) / T_B).
    """
    n = us.shape[0]
    nt = times.shape[0]
    t_prev = 0.0
    exp_neg_u = np.exp(-us)
    for j in range(nt):
        t = times[j]
        dt = t - t_prev
        th_fac = np.exp(_t_eff_nb(T_mid[j], theta_E) / T_B)
        flux = 0.0
        for i in range(n):
            ki = th_fac * exp_neg_u[i]
            rho[i] *= np.exp(-ki * dt)
            rho_out[i, j] = rho[i]
            flux += w[i] * ki * rho[i]
        if add_flux:
            flux_out[j] += flux
        else:
            flux_out[j] = flux
        t_prev = t


@njit(cache=True)
def _tl_decay_mn_nb(rho, Es, s00: float, T_MN: float, times, T_mid, w, rho_out, flux_out, add_flux: bool):
    """Midpoint TL decay under Meyer-Neldel compensation (or Arrhenius when T_MN <= 0).

    k(E, T) = s00 * exp(E * (1 / (k_B T_MN) - 1 / (k_B T))).
    """
    n = Es.shape[0]
    nt = times.shape[0]
    t_prev = 0.0
    inv_kb = 1.0 / KB_EV
    inv_kTMN = (inv_kb / T_MN) if T_MN > 1.0 else 0.0
    for j in range(nt):
        t = times[j]
        dt = t - t_prev
        T_safe = T_mid[j] if T_mid[j] > 1.0 else 1.0
        inv_kT = inv_kb / T_safe
        flux = 0.0
        for i in range(n):
            ki = s00 * np.exp(Es[i] * (inv_kTMN - inv_kT))
            rho[i] *= np.exp(-ki * dt)
            rho_out[i, j] = rho[i]
            flux += w[i] * ki * rho[i]
        if add_flux:
            flux_out[j] += flux
        else:
            flux_out[j] = flux
        t_prev = t


@dataclass
class _ExtTrapBlock:
    """One 1-D trap manifold block of :class:`LPLModelSimpleExtended`."""

    kind: Literal["E", "r"]
    axis: np.ndarray
    weights: np.ndarray
    G_bands: np.ndarray       # shape (n_bands, n_bins): bare trapping rate density phi_CS * I0 * rho_{0,b}
    gsat_bands: np.ndarray    # shape (n_bands,): per-band saturation rate [s^-1]
    k_iso: np.ndarray         # isothermal release rate at _T_iso
    T_bar: float              # denominator of barrier exponent (Te_iso for BH, k_B T_iso for MN/Arr)
    xi: float
    x_ref: float
    Q_c: float
    p_Q: float
    alpha_q: float
    b_T: float

    @property
    def size(self) -> int:
        return self.axis.size


class LPLModelSimpleExtended(LPLModel):
    """Extended 1-D trap model for simultaneous LPL and TL across temperatures and doses.

    Supports three thermally assisted release laws on the ``E`` manifold (optionally paired
    with an independent temperature-independent tunneling ``r`` manifold via ``manifold='Er'``):

    - ``release_law='berthelot_hurd'`` (phonon-assisted / oscillating-barrier tunneling):
      The ``E`` axis represents the dimensionless tunneling action ``u = 2 beta r - ln(nu_0 * 1 s)``
      with release rate

          k(u, T) = exp(-u + T_eff(T) / T_B),   T_eff(T) = (theta_E / 2) * coth(theta_E / (2 T)).

      This produces a temperature-independent logarithmic TL onset slope ``d(ln I)/dT ~ 1/T_B``
      and a quantum zero-point plateau for ``T << theta_E / 2``.

    - ``release_law='meyer_neldel'`` (multi-excitation entropy compensation):
      The ``E`` axis is trap depth ``E`` [eV] with release rate

          k(E, T) = s00 * exp(E / (k_B T_MN) - E / (k_B T)).

    - ``release_law='arrhenius'`` (standard thermal detrapping with free prefactor ``s0``):
      The ``E`` axis is trap depth ``E`` [eV] with release rate

          k(E, T) = s0 * exp(-E / (k_B T)).

    During illumination, each Gaussian/skew-normal trap band ``b`` evolves with its own
    finite capacity controlled by saturation rate ``g_sat_b`` (``g_sat_b -> 0`` recovers
    unsaturating linear trapping), dose-dependent activated trapping ``xi_eff(Q_obs)``,
    thermally activated exciton-polaron quenching ``1 / (1 + alpha_q(T) * Q_obs)``, and
    optional thermal bleaching ``b(T)``:

        dn_b/dt = G_b(x) * F(x, T, Q_obs) - [g_sat_b * F(x, T, Q_obs) + k(x, T) + b(T)] * n_b

    where ``Q_obs(t) = amp_LPL * sum_b int n_b(x, t) dx`` is the observable stored charge
    (in luminescence-integral units). After illumination, all bands on the same manifold
    share the exact same release rate ``k(x, T)``, so their populations sum exactly into
    a single state vector of length ``1 + n_E + n_r``, preserving full compatibility with
    :class:`LPLModelSimple1D` callbacks, ``Datasets.fit_augmented``, and ``LPLModel.plot``.
    """

    name = "Extended 1D LPL/TL trap model"

    def __init__(
        self,
        dataset: Dataset | None = None,
        n_species: int = 1,
        set_model: bool = False,
        release_law: Literal["berthelot_hurd", "meyer_neldel", "arrhenius"] = "berthelot_hurd",
    ):
        self.manifold: Literal["E", "r", "Er"] = "Er"
        self.release_law: Literal["berthelot_hurd", "meyer_neldel", "arrhenius"] = release_law
        self.dose_dependent_filling: bool = True
        self.exciton_polaron_quenching: bool = True
        self.saturable_bands: bool = True
        self.thermal_bleaching: bool = False
        self.n_acum_steps: int = 80
        self._blocks: tuple[_ExtTrapBlock, ...] = ()

        super().__init__(dataset, n_species, set_model=False)

        # Apply clean axis and band defaults for the selected release law
        self.n_gaussians_trap_depth = 2
        self.n_gaussians_tunneling = 1
        self.r_min = 1.0
        self.r_max = 35.0
        self.n_r = 120
        if self.release_law == "berthelot_hurd":
            self.E_min = 0.0
            self.E_max = 48.0
            self.n_E = 180
        else:
            self.E_min = 0.01
            self.E_max = 1.5
            self.n_E = 150

        self.params = self.init_params()
        if set_model and dataset is not None:
            dataset.model = self

    @property
    def _block_kinds(self) -> tuple[Literal["E", "r"], ...]:
        return tuple(kind for kind in ("E", "r") if kind in self.manifold)

    @property
    def n_ode_states(self) -> int:
        return 1 + sum(getattr(self, f"n_{kind}") for kind in self._block_kinds)

    def _add_ext_distribution_params(self, params: Parameters, axis: Literal["E", "r"]) -> None:
        n_gaussians, add_exp = self._distribution_options(axis)
        if axis == "E":
            if self.release_law == "berthelot_hurd":
                default_locs = [20.0, 34.0, 27.0]
                default_scales = [5.0, 4.5, 4.0]
                default_skews = [0.0, -8.0, 0.0]
                x_min, x_max, sc_min = self.E_min, self.E_max, 0.2
            else:
                default_locs = [0.20, 0.55, 0.35]
                default_scales = [0.10, 0.18, 0.12]
                default_skews = [0.0, -4.0, 0.0]
                x_min, x_max, sc_min = self.E_min, self.E_max, 0.01
        else:
            default_locs = [8.0, 16.0]
            default_scales = [6.0, 5.0]
            default_skews = [0.0, 0.0]
            x_min, x_max, sc_min = self.r_min, self.r_max, 0.2

        for i in range(n_gaussians):
            loc_v = default_locs[i] if i < len(default_locs) else 0.5 * (x_min + x_max)
            sc_v = default_scales[i] if i < len(default_scales) else 0.15 * (x_max - x_min)
            sk_v = default_skews[i] if i < len(default_skews) else 0.0
            params.add(f"log_rho_amp_{axis}_{i}", value=0.0, min=-30.0, max=30.0, vary=True)
            params.add(f"rho_loc_{axis}_{i}", value=loc_v, min=x_min, max=x_max, vary=True)
            params.add(f"rho_scale_{axis}_{i}", value=sc_v, min=sc_min, max=x_max, vary=True)
            params.add(f"rho_skew_{axis}_{i}", value=sk_v, min=-20.0, max=20.0, vary=(axis == "E" and i > 0))
            if self.saturable_bands:
                if axis == "E" and i == 0:
                    # Shallow host band typically does not saturate; user can set vary=True if needed
                    params.add(f"log_g_sat_{axis}_{i}", value=-10.0, min=-12.0, max=5.0, vary=False)
                else:
                    params.add(f"log_g_sat_{axis}_{i}", value=0.5, min=-6.0, max=5.0, vary=True)

        if add_exp:
            params.add(f"rho_exp_amp_{axis}", value=1.0, min=0.0, max=np.inf, vary=True)
            params.add(f"rho_exp_lambda_{axis}", value=10.0, min=0.0, max=np.inf, vary=True)

    def init_params(self) -> Parameters:
        params = Parameters()

        for kind in self._block_kinds:
            self._add_ext_distribution_params(params, kind)

        # Shared irradiance / detection scale (matching LPLModelSimple1D)
        params.add("phi_CS", value=1.0, min=0.0, max=1.0, vary=False)
        params.add("log_amp_LPL", value=-16.0, min=-30.0, max=20.0, vary=False)

        # Tunneling manifold constants
        if "r" in self.manifold:
            params.add("log_s0_r", value=13.0, min=5.0, max=20.0, vary=False)
            params.add("beta", value=1.0, min=0.0, max=np.inf, vary=False)

        # Thermally assisted release law parameters
        if "E" in self.manifold:
            if self.release_law == "berthelot_hurd":
                params.add("T_B", value=15.0, min=4.0, max=50.0, vary=True)
                params.add("theta_E", value=150.0, min=1.0, max=350.0, vary=True)
            elif self.release_law == "meyer_neldel":
                params.add("log_s0", value=-0.5, min=-8.0, max=14.0, vary=True)
                params.add("T_MN", value=490.0, min=320.0, max=3000.0, vary=True)
            elif self.release_law == "arrhenius":
                params.add("log_s0", value=5.0, min=-4.0, max=18.0, vary=True)
            else:
                raise ValueError(f"Unknown release_law {self.release_law!r}")

            # Activated trap filling barrier
            if self.release_law == "berthelot_hurd":
                params.add("xi_sep", value=80.0, min=0.0, max=600.0, vary=self.dose_dependent_filling)
                params.add("x_ref", value=15.5, min=0.0, max=35.0, vary=self.dose_dependent_filling)
            else:
                params.add("xi_sep", value=0.02, min=0.0, max=2.0, vary=self.dose_dependent_filling)
                params.add("x_ref", value=0.05, min=0.0, max=0.6, vary=self.dose_dependent_filling)

            if self.dose_dependent_filling:
                params.add("log_Q_c", value=-4.8, min=-10.0, max=4.0, vary=True)
                params.add("p_Q", value=0.3, min=0.05, max=5.0, vary=True)

        # Thermally activated exciton-polaron quenching and optional bleaching
        if self.exciton_polaron_quenching or self.thermal_bleaching:
            params.add("E_aq", value=0.20, min=0.0, max=1.0, vary=True)
        if self.exciton_polaron_quenching:
            if "E" in self.manifold:
                params.add("log_alpha_q", value=2.2, min=-6.0, max=8.0, vary=True)
            if "r" in self.manifold:
                params.add("log_alpha_q_r", value=0.0, min=-6.0, max=8.0, vary=True)
        if self.thermal_bleaching:
            params.add("log_b_300", value=-0.5, min=-6.0, max=4.0, vary=True)

        return params

    def _trap_axes(self) -> None:
        key = (self.manifold, self.release_law, self.n_E, self.n_r, self.E_min, self.E_max, self.r_min, self.r_max)
        if self.__dict__.get("_axes_key") == key:
            return
        if "E" in self.manifold:
            self.Es = np.linspace(self.E_min, self.E_max, self.n_E)
        if "r" in self.manifold:
            self.rs = np.linspace(self.r_min, self.r_max, self.n_r)
        self._axes_key = key

    def _band_distributions(
        self, params: Parameters, axis: Literal["E", "r"], xs: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(rho_bands, gsat_bands)`` with shapes ``(n_bands, xs.size)`` and ``(n_bands,)``."""
        n_gaussians, add_exp = self._distribution_options(axis)
        inv_sqrt_2pi = 0.3989422804014327
        bands = []
        gsats = []
        for i in range(n_gaussians):
            scale = params[f"rho_scale_{axis}_{i}"].value
            z = (xs - params[f"rho_loc_{axis}_{i}"].value) / scale
            rho_b = (
                (10.0 ** params[f"log_rho_amp_{axis}_{i}"].value)
                * (2.0 / scale)
                * inv_sqrt_2pi
                * np.exp(-0.5 * z * z)
                * ndtr(params[f"rho_skew_{axis}_{i}"].value * z)
            )
            bands.append(rho_b)
            g_name = f"log_g_sat_{axis}_{i}"
            if self.saturable_bands and g_name in params:
                gv = params[g_name].value
                gsats.append(0.0 if gv <= -9.5 else 10.0**gv)
            else:
                gsats.append(0.0)

        if add_exp:
            rho_e = params[f"rho_exp_amp_{axis}"].value * np.exp(-xs / params[f"rho_exp_lambda_{axis}"].value)
            bands.append(rho_e)
            gsats.append(0.0)

        return np.ascontiguousarray(np.vstack(bands), dtype=np.float64), np.asarray(gsats, dtype=np.float64)

    @staticmethod
    def effective_temperature(T: float | np.ndarray, theta_E: float) -> np.ndarray:
        """Quantum effective temperature ``(theta_E / 2) * coth(theta_E / (2 T))``."""
        T_arr = np.maximum(np.asarray(T, dtype=np.float64), 1.0)
        if theta_E < 1e-4:
            return T_arr
        x = np.minimum(theta_E / (2.0 * T_arr), 50.0)
        return (0.5 * theta_E) / np.tanh(x)

    def release_rate(self, x: np.ndarray, T: float | np.ndarray, params: Parameters | None = None) -> np.ndarray:
        """Evaluate the thermally assisted release rate ``k(x, T)`` on the ``E`` manifold."""
        params = self.params if params is None else params
        x_arr = np.asarray(x, dtype=np.float64)
        if self.release_law == "berthelot_hurd":
            T_eff = self.effective_temperature(T, params["theta_E"].value)
            return np.exp(-x_arr + T_eff / params["T_B"].value)
        if self.release_law == "meyer_neldel":
            s00 = 10.0 ** params["log_s0"].value
            T_MN = params["T_MN"].value
            T_safe = np.maximum(np.asarray(T, dtype=np.float64), 1.0)
            return s00 * np.exp(x_arr * (1.0 / (KB_EV * T_MN) - 1.0 / (KB_EV * T_safe)))
        s0 = 10.0 ** params["log_s0"].value
        T_safe = np.maximum(np.asarray(T, dtype=np.float64), 1.0)
        return s0 * np.exp(-x_arr / (KB_EV * T_safe))

    def get_band_distributions(self, params: Parameters | None = None, axis: Literal["E", "r"] = "E"):
        """Return ``(axis_values, rho_bands, gsat_bands)`` for inspecting individual trap bands."""
        params = self.params if params is None else params
        self._trap_axes()
        xs = self.Es if axis == "E" else self.rs
        rho_bands, gsat_bands = self._band_distributions(params, axis, xs)
        return xs, rho_bands, gsat_bands

    def _prepare(self, params: Parameters) -> None:
        self._trap_axes()
        self.I0 = self.P_irr_mW * 1e-3 * self.lambda_irr_nm * 1e-9 / (sc.h * sc.c)
        fill_pref = params["phi_CS"].value * self.I0
        self._amp_obs = 10.0 ** params["log_amp_LPL"].value

        # Temperature activation factor anchored at 300 K
        if (self.exciton_polaron_quenching or self.thermal_bleaching) and "E_aq" in params:
            E_aq = params["E_aq"].value
            T_clamped = max(self._T_iso, 10.0)
            t_fac = float(np.exp(-E_aq / (KB_EV * T_clamped) + E_aq / (KB_EV * 300.0)))
        else:
            t_fac = 1.0

        b_T = (10.0 ** params["log_b_300"].value) * t_fac if (self.thermal_bleaching and "log_b_300" in params) else 0.0

        blocks = []
        for kind in self._block_kinds:
            axis = self.Es if kind == "E" else self.rs
            weights = self.trapezoid_weights(axis)
            rho_bands, gsat_bands = self._band_distributions(params, kind, axis)
            G_bands = np.ascontiguousarray(fill_pref * rho_bands, dtype=np.float64)

            if kind == "E":
                k_iso = np.ascontiguousarray(self.release_rate(axis, self._T_iso, params), dtype=np.float64)
                if self.release_law == "berthelot_hurd":
                    Te = float(self.effective_temperature(self._T_iso, params["theta_E"].value))
                    T_bar = max(Te, 10.0)
                else:
                    T_bar = KB_EV * max(self._T_iso, 1.0)
                xi = params["xi_sep"].value if "xi_sep" in params else 0.0
                x_ref = params["x_ref"].value if "x_ref" in params else 0.0
                if self.dose_dependent_filling and "log_Q_c" in params:
                    Q_c = 10.0 ** params["log_Q_c"].value
                    p_Q = params["p_Q"].value if "p_Q" in params else 1.0
                else:
                    Q_c = np.inf
                    p_Q = 1.0
                alpha_q = (
                    (10.0 ** params["log_alpha_q"].value) * t_fac
                    if (self.exciton_polaron_quenching and "log_alpha_q" in params)
                    else 0.0
                )
            else:
                s0_r = 10.0 ** params["log_s0_r"].value
                beta = params["beta"].value
                k_iso = np.ascontiguousarray(s0_r * np.exp(-2.0 * beta * axis), dtype=np.float64)
                T_bar = 1.0
                xi, x_ref, Q_c, p_Q = 0.0, 0.0, np.inf, 1.0
                alpha_q = (
                    (10.0 ** params["log_alpha_q_r"].value) * t_fac
                    if (self.exciton_polaron_quenching and "log_alpha_q_r" in params)
                    else 0.0
                )

            blocks.append(
                _ExtTrapBlock(kind, axis, weights, G_bands, gsat_bands, k_iso, T_bar, xi, x_ref, Q_c, p_Q, alpha_q, b_T)
            )
        self._blocks = tuple(blocks)

    def _iter_blocks(self):
        start = 0
        for block in self._blocks:
            yield block, slice(start, start + block.size), slice(start + 1, start + 1 + block.size)
            start += block.size

    def _initial_traps(self) -> np.ndarray:
        n_traps = self.n_ode_states - 1
        if self.initial_state is None:
            return np.zeros(n_traps, dtype=np.float64)
        return np.asarray(self.initial_state[1 : 1 + n_traps], dtype=np.float64)

    def _fill_isothermal(self, rho_start: np.ndarray, times: np.ndarray, sol: np.ndarray, charge: bool) -> None:
        flux = sol[0]
        flux[:] = 0.0
        for block, trap_slice, state_slice in self._iter_blocks():
            rho = np.asarray(rho_start[trap_slice], dtype=np.float64)
            if charge:
                nb = block.G_bands.shape[0]
                pops = np.zeros((nb, block.size), dtype=np.float64)
                if np.any(rho != 0.0):
                    # Distribute any pre-existing trap population proportionally across bands
                    g_sum = np.sum(block.G_bands, axis=0)
                    for b in range(nb):
                        pops[b] = np.where(g_sum > 0.0, rho * block.G_bands[b] / np.where(g_sum > 0.0, g_sum, 1.0), 0.0)
                _iso_charge_multiband_nb(
                    pops,
                    block.axis,
                    block.k_iso,
                    block.G_bands,
                    block.gsat_bands,
                    block.weights,
                    self._amp_obs,
                    block.T_bar,
                    block.xi,
                    block.x_ref,
                    block.Q_c,
                    block.p_Q,
                    block.alpha_q,
                    block.b_T,
                    times,
                    sol[state_slice],
                    flux,
                    True,
                )
            else:
                _iso_decay_nb(rho, block.k_iso, times, block.weights, sol[state_slice], flux, True)

    def _fill_tl(self, rho_start: np.ndarray, t_lpl: np.ndarray, sol: np.ndarray, params: Parameters) -> None:
        t_mid = np.empty_like(t_lpl)
        t_mid[0] = 0.5 * t_lpl[0]
        t_mid[1:] = 0.5 * (t_lpl[1:] + t_lpl[:-1])
        T_mid = np.clip(self._eval_temperature(t_mid), 1.0, None)

        flux = sol[0]
        flux[:] = 0.0
        for block, trap_slice, state_slice in self._iter_blocks():
            if block.kind == "E":
                rho = np.array(rho_start[trap_slice], dtype=np.float64)
                if self.release_law == "berthelot_hurd":
                    _tl_decay_bh_nb(
                        rho,
                        block.axis,
                        params["T_B"].value,
                        params["theta_E"].value,
                        t_lpl,
                        T_mid,
                        block.weights,
                        sol[state_slice],
                        flux,
                        True,
                    )
                elif self.release_law == "meyer_neldel":
                    _tl_decay_mn_nb(
                        rho,
                        block.axis,
                        10.0 ** params["log_s0"].value,
                        params["T_MN"].value,
                        t_lpl,
                        T_mid,
                        block.weights,
                        sol[state_slice],
                        flux,
                        True,
                    )
                else:
                    _tl_decay_mn_nb(
                        rho,
                        block.axis,
                        10.0 ** params["log_s0"].value,
                        0.0,
                        t_lpl,
                        T_mid,
                        block.weights,
                        sol[state_slice],
                        flux,
                        True,
                    )
            else:
                _iso_decay_nb(rho_start[trap_slice], block.k_iso, t_lpl, block.weights, sol[state_slice], flux, True)

    def isothermal_solution(self, u0: np.ndarray, times: np.ndarray, T: float, params: Parameters, irradiation: bool = True) -> np.ndarray:
        self._T_iso = float(T)
        self._prepare(params)
        times = np.asarray(times, dtype=np.float64)
        sol = np.empty((self.n_ode_states, times.size), dtype=np.float64)
        self._fill_isothermal(np.asarray(u0[1:], dtype=np.float64), times, sol, irradiation)
        return sol

    def TL_solution_decay(self, u0: np.ndarray, params: Parameters) -> np.ndarray:
        t_lpl = np.asarray(self.t_lpl, dtype=np.float64)
        self._T_iso = float(self._eval_temperature(t_lpl[:1])[0])
        self._prepare(params)
        sol = np.empty((self.n_ode_states, t_lpl.size), dtype=np.float64)
        self._fill_tl(np.asarray(u0[1:], dtype=np.float64), t_lpl, sol, params)
        return sol

    def simulate(self, params: Parameters | None = None, times: np.ndarray | None = None) -> np.ndarray:
        params = self.params if params is None else params

        self.t_lpl = self.dataset.times if self.dataset is not None else times
        t_lpl = np.asarray(self.t_lpl, dtype=np.float64)
        self.t_lpl = t_lpl
        T_lpl = self._eval_temperature(t_lpl)
        self._T_iso = float(T_lpl[0])
        self._prepare(params)

        rho_start = self._initial_traps()
        if self.exposure_time_s is not None and self.exposure_time_s > 0:
            n_steps = max(int(self.n_acum_steps), 2)
            self.t_acum = np.concatenate(([0.0], np.geomspace(1e-4 * self.exposure_time_s, self.exposure_time_s, n_steps - 1)))
            acc = np.empty((self.n_ode_states, self.t_acum.size), dtype=np.float64)
            self._fill_isothermal(rho_start, self.t_acum, acc, True)
            self.accum_phase_solution = acc
            rho_start = np.ascontiguousarray(acc[1:, -1])
        else:
            self.accum_phase_solution = None

        dec = np.empty((self.n_ode_states, t_lpl.size), dtype=np.float64)
        if np.ptp(T_lpl) < 1e-6:
            self._fill_isothermal(rho_start, t_lpl, dec, False)
        else:
            self._fill_tl(rho_start, t_lpl, dec, params)
        self.lpl_phase_solution = dec

        if self.post_simulate_callback is not None:
            self.post_simulate_callback(self)

        self.process_solution(params)

    def process_solution(self, params: Parameters | None = None):
        params = self.params if params is None else params
        sol = self.lpl_phase_solution

        pair = np.zeros(sol.shape[1], dtype=np.float64)
        for block, _, state_slice in self._iter_blocks():
            pair += block.weights @ sol[state_slice]
        self.pair_conc = pair[:, None]

        amp = 10.0 ** params["log_amp_LPL"].value
        if self.PLQY_fun is None:
            PLQY = np.ones(sol.shape[1])
        else:
            PLQY = np.atleast_1d(self.PLQY_fun(self._eval_temperature(self.t_lpl)))
        self.matrix_opt = amp * sol[0][:, None] * PLQY[:, None]


class LPLModelBerthelotHurd(LPLModelSimpleExtended):
    """Phonon-assisted / oscillating-barrier tunneling (Berthelot-Hurd) LPL + TL model.

    Convenience subclass of :class:`LPLModelSimpleExtended` with
    ``release_law='berthelot_hurd'`` preset:

        k(u, T) = exp(-u + T_eff(T) / T_B),   T_eff(T) = (theta_E / 2) * coth(theta_E / (2 T)).
    """

    name = "Berthelot-Hurd phonon-assisted tunneling LPL/TL model"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):
        super().__init__(dataset=dataset, n_species=n_species, set_model=set_model, release_law="berthelot_hurd")


class LPLModelMeyerNeldel(LPLModelSimpleExtended):
    """Meyer-Neldel compensation thermal-detrapping LPL + TL model.

    Convenience subclass of :class:`LPLModelSimpleExtended` with
    ``release_law='meyer_neldel'`` preset:

        k(E, T) = s00 * exp(E / (k_B T_MN) - E / (k_B T)).
    """

    name = "Meyer-Neldel compensation LPL/TL model"

    def __init__(self, dataset: Dataset | None = None, n_species: int = 1, set_model: bool = False):
        super().__init__(dataset=dataset, n_species=n_species, set_model=set_model, release_law="meyer_neldel")

