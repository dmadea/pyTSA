import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Simultaneous LPL & TL Modeling of 1% mMTDATA in PPT Thin Film (`20261203`)

    This notebook diagnoses why standard Arrhenius (`LPLModelSimple1D`) and Miller–Abrahams 2D (`LPLModelSimple2D`) models fail on the 1% mMTDATA:PPT thin-film dataset—especially on the **very slow TL onset** at 100, 200, and 300 K—and benchmarks a new physically grounded model class **`LPLModelBerthelotHurd`** (and its general parent **`LPLModelSimpleExtended`**) added to `pyTSA/kineticmodel/lplmodel.py`.

    ### Key Physical Findings
    1. **Laser heating is ruled out**: At $2\text{ mW}$ over $30\times 20\text{ mm}$ ($6\text{ cm}^2$), even a full $1\text{ s}$ exposure deposits only $0.33\text{ mJ/cm}^2$ ($\Delta T < 0.003\text{ K}$ at $100\text{ K}$, $\lesssim 0.1\text{ K}$ at $12\text{ K}$ even assuming 100% non-radiative conversion). Moreover, the superlinear deep-trap growth already occurs between $1\text{ ms}$ and $10\text{ ms}$ ($2\text{–}20\ \mu\text{J}$) with nearly identical slopes at $12\text{ K}$ and $100\text{ K}$ despite a $\sim 100\times$ change in substrate heat capacity.
    2. **Slow TL onset = Phonon-Assisted / Oscillating-Barrier Tunneling (Berthelot–Hurd Law)**: Model-independent initial-rise analysis of PLQY-corrected TL shows $d\ln I / dT \approx 0.063\text{ K}^{-1} \approx \text{const}$ across all four temperatures ($E_{\text{IR}} \propto T^2$!). Plotting $(I_{\text{TL}}/\text{PLQY})$ against $\Delta T = T - T_{\text{run}}$ collapses $100, 200, 300\text{ K}$ onto a **single master curve**, while $12\text{ K}$ is shifted right by $\sim 38\text{ K}$ due to zero-point intermolecular phonon motion:
       $$k(u, T) = \exp\!\left(-u + \frac{T_{\text{eff}}(T)}{T_B}\right), \qquad T_{\text{eff}}(T) = \frac{\theta_E}{2}\coth\!\left(\frac{\theta_E}{2T}\right)$$
       with $T_B \approx 14.8\text{ K}$ and $\theta_E \approx 158\text{ K}$ ($\hbar\omega_0 \approx 13.6\text{ meV}$, typical of intermolecular librational phonons in amorphous organic glasses).
    3. **Dose-dependent trapping & finite guest trap capacity**: Shallow host traps ($100\text{–}250\text{ K}$) grow linearly up to $1\text{ s}$, whereas deep traps ($350\text{–}420\text{ K}$) grow superlinearly at low dose (barrier collapse $\xi_{\text{eff}}(Q)$) and then **saturate** at $0.1\text{–}1\text{ s}$ with $\sim 100\times$ smaller capacity than the shallow host band (matching the 1% mMTDATA guest doping). At $300\text{ K}$, thermally activated **exciton–polaron quenching** ($E_{\text{aq}} \approx 0.24\text{ eV}$) produces the smooth 3-decade sublinear rollover.
    4. **Result**: Global $\chi^2$ across all 32 curves (16 LPL + 16 TL, 16,106 active log-weighted points) drops from **8,444** ($\chi^2_\nu = 0.523$, existing best `LPLModelSimple1D`) to **3,964** ($\chi^2_\nu = 0.246$, $>2.1\times$ reduction in $\chi^2$, $\Delta\text{BIC} \approx -12{,}000$), beating both free-$s_0$ Arrhenius ($\chi^2 = 5{,}216$) and Meyer–Neldel ($\chi^2 = 5{,}286$) under identical filling/quenching physics.
    """)


@app.cell
def _():
    import os
    import sys
    import time
    from glob import glob
    from os import path

    import lmfit
    import matplotlib.pyplot as plt
    import numpy as np
    import scipy.constants as sc
    import marimo as mo

    if sys.platform == "win32":
        repo_root = os.path.abspath(r"C:\Users\domin\Documents\Python + JS\pyTSA")
    else:
        repo_root = os.path.abspath("/Users/dominik/Documents/Programming/pyTSA")
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    from pyTSA import (
        Dataset,
        Datasets,
        LPLModelBerthelotHurd,
        LPLModelMeyerNeldel,
        LPLModelSimple1D,
        LPLModelSimpleExtended,
        WeightType,
    )

    KB_EV = sc.Boltzmann / sc.e

    def show_params(params):
        rows = [
            {
                "name": p.name,
                "value": round(float(p.value), 5) if p.value is not None else None,
                "stderr": round(float(p.stderr), 5) if p.stderr is not None else None,
                "vary": p.vary,
                "min": p.min,
                "max": p.max,
            }
            for p in params.values()
        ]
        return mo.ui.table(rows, selection=None)

    lmfit.Parameters._display_ = show_params
    return (
        Dataset,
        Datasets,
        KB_EV,
        LPLModelBerthelotHurd,
        LPLModelMeyerNeldel,
        LPLModelSimple1D,
        LPLModelSimpleExtended,
        WeightType,
        glob,
        mo,
        np,
        path,
        plt,
        show_params,
        time,
    )


@app.cell
def _(Dataset, Datasets, glob, np, path):
    dirpath = (
        "/Users/dominik/Library/CloudStorage/OneDrive-OIST/Projects/"
        "LPL model and chemiluminiescence project/LPL-PSL-TL/20261203/"
        "1% mMTDATA in PPT thin sample - daiso clips/LPLTLs 2mW/"
    )
    Ts = [12, 100, 200, 300]
    exp_times = [0.001, 0.01, 0.1, 1]
    window_length = 20
    tl_crop = slice(20, -600, 10)

    TQ_coefs = np.array([
        7.71827840e-22, -1.69255021e-18,  1.54876224e-15, -7.67867325e-13,
        2.24112441e-10, -3.91214479e-08,  3.96033165e-06, -2.19763672e-04,
        5.67703368e-03,  9.48457151e-01,
    ])
    PLQY_fun = np.poly1d(TQ_coefs)

    ds = Datasets()
    for T in Ts:
        folder_TL_blank = path.join(dirpath, f"Blank_TL_T={T:.1f}K")
        blank = Dataset.from_file(
            path.join(folder_TL_blank, "merged_data.csv"),
            skip_header=0,
            delimiter=",",
            log_resample=False,
            remove_negative_rows=True,
            dataset_type="TSL",
        )
        TTL_blank = blank.tempA.copy()
        yTL_blank = blank.matrix.squeeze().copy() + (-2e-08 if T == 200 else 0.0)

        for exp_time in exp_times:
            fname_lpl = glob(f"{dirpath}/LPLs_T={T:.1f}K/*exp_time={exp_time:g}s", recursive=False)[0]
            dlpl = Dataset.from_file(
                path.join(fname_lpl, "merged_data.csv"),
                skip_header=0,
                delimiter=",",
                log_resample=True,
                remove_negative_rows=True,
            )
            dlpl.crop(5, 100000)
            dlpl.exposure_time_s = exp_time
            dlpl.isLPL = True
            dlpl.start_T = T
            ds.append(dlpl)

            fname_tl = path.join(dirpath, f"TL_T={T:.1f}K_exp_time={exp_time:g}s", "merged_data.csv")
            dtsl = Dataset.from_file(
                fname_tl,
                skip_header=0,
                delimiter=",",
                log_resample=False,
                remove_negative_rows=True,
                dataset_type="TSL",
            )
            yTL = dtsl.matrix.squeeze().copy()
            TTL = dtsl.tempA.copy()
            y_shown = yTL - np.interp(TTL, TTL_blank, yTL_blank)
            pos = y_shown > 0
            y_shown = y_shown[pos]
            TTL = TTL[pos]
            times_tl = dtsl.times[pos].copy()
            if window_length > 1:
                y_shown = np.convolve(y_shown, np.ones(window_length), mode="same") / window_length

            dtsl.times = times_tl[tl_crop]
            dtsl.tempA = TTL[tl_crop].copy()
            dtsl.tempB = dtsl.tempB[tl_crop].copy()
            dtsl.matrix = y_shown[tl_crop].reshape(-1, 1).copy()
            dtsl.matrix_fac = dtsl.matrix
            dtsl.start_T = T
            dtsl.isLPL = False
            dtsl.exposure_time_s = 0
            dtsl.charge_exp_time_s = exp_time
            ds.append(dtsl)

    def _const_temp(T_val):
        return lambda t: T_val

    temp_funs = [
        _const_temp(d.start_T) if d.isLPL else np.polynomial.Polynomial.fit(d.times, d.tempA, deg=20)
        for d in ds
    ]
    total_active_pts = sum(int(np.sum(d.matrix.squeeze() > 1e-8)) for d in ds)
    return PLQY_fun, Ts, ds, exp_times, temp_funs, total_active_pts


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 1. Model-Independent Diagnostics: Why Arrhenius Fails and Why Berthelot–Hurd Emerges

    Before fitting any model, plotting the **PLQY-corrected TL onsets** (at $t_{\text{exp}} = 0.1\text{ s}$ and $1\text{ s}$) immediately reveals the true release kinetics:

    - Under **Arrhenius** detrapping ($k = s_0 e^{-E/k_B T}$), after an isothermal wait $t_{\text{end}}$ at $T_{\text{run}}$, all traps shallower than $E_{\text{cut}} = k_B T_{\text{run}} \ln(s_0 t_{\text{end}})$ have emptied. Therefore the onset should scale with **$T / T_{\text{run}}$** and its slope $d\ln I / dT \approx \ln(s_0 t_{\text{end}}) / T_{\text{run}}$ should be **$3\times$ steeper at $100\text{ K}$ than at $300\text{ K}$** (and **$25\times$ steeper at $12\text{ K}$!**).
    - In the experimental data, $d\ln I / dT \approx 0.063\text{ K}^{-1}$ is **constant across 12, 100, 200, and 300 K**, so $100, 200, 300\text{ K}$ collapse onto **one single master curve** when plotted vs $\Delta T = T - T_{\text{run}}$, while $12\text{ K}$ waits $\sim 38\text{ K}$ before rising with the exact same slope (the quantum zero-point floor $T_{\text{eff}}(12\text{ K}) \approx \theta_E / 2$).
    """)


@app.cell
def _(KB_EV, PLQY_fun, Ts, ds, np, plt):
    _colors = plt.get_cmap("plasma", len(Ts))
    _fig, _axes = plt.subplots(1, 3, figsize=(16, 4.5))

    _ir_windows = {12: (72, 112), 100: (136, 170), 200: (237, 272), 300: (329, 362)}
    _ir_rows = []

    for _i, _T in enumerate(Ts):
        _tl_01 = [d for d in ds if (not d.isLPL) and d.start_T == _T and np.isclose(d.charge_exp_time_s, 0.1)][0]
        _T_ax = _tl_01.tempA
        _y_corr = _tl_01.matrix.squeeze() / np.clip(PLQY_fun(_T_ax), 1e-4, None)
        _y0 = float(np.median(_y_corr[:5]))
        _col = _colors(_i)

        # Initial-rise fits on background-subtracted rising component (y_corr - y0)
        _lo, _hi = _ir_windows[_T]
        _y_rise = _y_corr - 0.9 * _y0
        _m = (_T_ax >= _lo) & (_T_ax <= _hi) & (_y_rise > 0)
        _slope_T, _ = np.polyfit(_T_ax[_m], np.log(_y_rise[_m]), 1)
        _slope_invT, _ = np.polyfit(1.0 / (KB_EV * _T_ax[_m]), np.log(_y_rise[_m]), 1)
        _E_ir = -_slope_invT
        _ir_rows.append((_T, _slope_T, 1.0 / _slope_T, _E_ir))

        # Panel 0: Arrhenius scaling T / T_run (fails to collapse!)
        _m_plot = _T_ax <= min(_T + 140, 440)
        _axes[0].semilogy(_T_ax[_m_plot] / _T, _y_corr[_m_plot] / _y0, color=_col, lw=1.6, label=f"T = {_T} K")

        # Panel 1: Berthelot-Hurd scaling Delta T = T - T_run (100, 200, 300 K collapse!)
        _axes[1].semilogy(_T_ax[_m_plot] - _T, _y_corr[_m_plot] / _y0, color=_col, lw=1.6, label=f"T = {_T} K ($T_B \\approx {1/_slope_T:.1f}$ K)")

    # Reference Berthelot slope line on Panel 1
    _dT_ref = np.linspace(25, 95, 50)
    _axes[1].semilogy(_dT_ref, 0.35 * np.exp(_dT_ref / 15.5), "k--", lw=1.1, label=r"$\exp(\Delta T / 15.5\,\mathrm{K})$")

    _axes[0].set_xlim(1.0, 2.2)
    _axes[0].set_ylim(0.5, 80)
    _axes[0].set_xlabel(r"Arrhenius scaling: $T / T_{\mathrm{run}}$")
    _axes[0].set_ylabel(r"Normalized PLQY-corrected TL  $I_{\mathrm{corr}} / I_{\mathrm{corr}}(T_{\mathrm{run}})$")
    _axes[0].set_title("Arrhenius scaling (fails to collapse)")
    _axes[0].legend(frameon=False, fontsize=8)

    _axes[1].set_xlim(0, 130)
    _axes[1].set_ylim(0.5, 80)
    _axes[1].set_xlabel(r"Berthelot–Hurd scaling: $\Delta T = T - T_{\mathrm{run}}$ (K)")
    _axes[1].set_title(r"$\Delta T$ master curve (100–300 K collapse; 12 K ZPE shift)")
    _axes[1].legend(frameon=False, fontsize=8)

    # Panel 2: E_IR vs T^2 and d(ln I)/dT vs T
    _Ts_arr = np.array([r[0] for r in _ir_rows])
    _E_arr = np.array([r[3] for r in _ir_rows])
    _sl_arr = np.array([r[1] for r in _ir_rows])
    _mean_sl = float(np.mean(_sl_arr))
    _ax2b = _axes[2].twinx()
    _l1 = _axes[2].plot(_Ts_arr, _E_arr, "o-", color="tab:blue", lw=1.6, label=r"Apparent $E_{\mathrm{IR}}$ (eV)")
    _T_fine = np.linspace(10, 320, 100)
    _l2 = _axes[2].plot(_T_fine, KB_EV * _mean_sl * (_T_fine + 50) ** 2, ":", color="tab:blue", alpha=0.6, label=r"$k_B T_{\mathrm{IR}}^2 / T_B$ trend")
    _l3 = _ax2b.plot(_Ts_arr, _sl_arr, "s--", color="tab:red", lw=1.6, label=r"$d\ln(I - I_0) / dT$ (K$^{-1}$)")
    _axes[2].set_xlabel(r"Charging temperature $T_{\mathrm{run}}$ (K)")
    _axes[2].set_ylabel(r"Apparent Arrhenius $E_{\mathrm{IR}}$ (eV)", color="tab:blue")
    _ax2b.set_ylabel(r"Onset slope $d\ln(I - I_0) / dT$ (K$^{-1}$)", color="tab:red")
    _ax2b.set_ylim(0.0, 0.12)
    _axes[2].set_title("Constant $d\\ln(I - I_0) / dT$ $\\Rightarrow$ $E_{\\mathrm{IR}} \\propto T^2$")
    _lines = _l1 + _l2 + _l3
    _axes[2].legend(_lines, [l.get_label() for l in _lines], frameon=False, fontsize=8, loc="upper left")

    _fig.tight_layout()
    plt.show()


@app.cell
def _(PLQY_fun, Ts, ds, exp_times, np, plt):
    # Dose-scaling diagnostic: shallow host traps vs deep guest traps vs LPL(10s)
    _fig, _axes = plt.subplots(1, 3, figsize=(16, 4.3))
    _colors = plt.get_cmap("plasma", len(Ts))
    _et_arr = np.array(exp_times, dtype=float)
    _mid_et = np.sqrt(_et_arr[:-1] * _et_arr[1:])

    for _i, _T in enumerate(Ts):
        _col = _colors(_i)
        _l10, _sh, _dp = [], [], []
        for _et in exp_times:
            _dl = [d for d in ds if d.isLPL and d.start_T == _T and np.isclose(d.exposure_time_s, _et)][0]
            _dt = [d for d in ds if (not d.isLPL) and d.start_T == _T and np.isclose(d.charge_exp_time_s, _et)][0]
            _l10.append(float(np.interp(10.0, _dl.times, _dl.matrix.squeeze())) / float(PLQY_fun(_T)))
            _Tax = _dt.tempA
            _yc = _dt.matrix.squeeze() / np.clip(PLQY_fun(_Tax), 1e-4, None)
            _m_sh = (_Tax >= _T + 80) & (_Tax <= _T + 160)
            _m_dp = (_Tax >= 350) & (_Tax <= 420)
            _sh.append(float(np.trapezoid(_yc[_m_sh], _Tax[_m_sh])) if _m_sh.sum() > 1 else np.nan)
            _dp.append(float(np.trapezoid(_yc[_m_dp], _Tax[_m_dp])) if _m_dp.sum() > 1 else np.nan)

        _l10, _sh, _dp = np.array(_l10), np.array(_sh), np.array(_dp)
        _axes[0].loglog(_et_arr, _sh, "o-", color=_col, lw=1.5, label=f"T = {_T} K")
        _axes[1].loglog(_et_arr, _dp, "o-", color=_col, lw=1.5, label=f"T = {_T} K")
        _axes[2].semilogx(_mid_et, np.diff(np.log10(_dp)), "o-", color=_col, lw=1.6, label=f"Deep 350–420 K ({_T} K)")
        if _T in (12, 100):
            _axes[2].semilogx(_mid_et, np.diff(np.log10(_sh)), "s--", color=_col, lw=1.2, alpha=0.7, label=f"Shallow ({_T} K)")

    _axes[0].set_title(r"Shallow TL ($T_{\mathrm{run}}+80$ to $+160$ K) / PLQY")
    _axes[0].set_xlabel("Exposure time (s)")
    _axes[0].set_ylabel("PLQY-corrected integral (a.u. · K)")
    _axes[0].legend(frameon=False, fontsize=8)

    _axes[1].set_title("Deep TL (350–420 K) / PLQY")
    _axes[1].set_xlabel("Exposure time (s)")
    _axes[1].set_ylabel("PLQY-corrected integral (a.u. · K)")
    _axes[1].legend(frameon=False, fontsize=8)

    _axes[2].axhline(1.0, color="k", ls=":", lw=1.0, label="Linear (slope = 1)")
    _axes[2].set_title("Local log–log dose slope (superlinear $\\to$ saturating)")
    _axes[2].set_xlabel("Geometric midpoint exposure time (s)")
    _axes[2].set_ylabel(r"Local slope $d\log_{10} I / d\log_{10} t_{\mathrm{exp}}$")
    _axes[2].set_ylim(0.3, 1.65)
    _axes[2].legend(frameon=False, fontsize=7.5, ncol=2)

    _fig.tight_layout()
    plt.show()


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 2. Systematic Model Benchmark via `pyTSA` (`Datasets.fit_augmented`)

    All models below are fit to the **exact same 32 curves** (16 LPL + 16 blank-corrected TL, `WeightType.LOG`, `weighting_thresh = 1e-8`, 16,106 active weighted points) using `Datasets.fit_augmented`:

    1. **Baseline (`LPLModelSimple1D`, `Er`, fixed $s_0 = 10^{13}$, `dose_dependent_filling=True`)** — existing best model.
    2. **Ablation A (`LPLModelBerthelotHurd`, bare — no `Q-xi`, no saturation, no `EPQ`)** — isolates the Berthelot–Hurd release law alone.
    3. **Ablation B (`LPLModelBerthelotHurd`, + `Q-xi` + deep saturation, no `EPQ`)** — isolates dose-dependent trapping + finite deep-trap capacity.
    4. **Recommended (`LPLModelBerthelotHurd`, full)** — `r` + 2-band Berthelot–Hurd + `Q-xi` + finite band capacity + thermally activated exciton–polaron quenching `EPQ(T)`.
    5. **Control 1 (`LPLModelSimpleExtended`, `arrhenius` with free $s_0$)** — identical filling/capacity/quenching, Arrhenius release law.
    6. **Control 2 (`LPLModelMeyerNeldel`)** — identical filling/capacity/quenching, Meyer–Neldel compensation release law.
    7. **Extended (`LPLModelBerthelotHurd`, full + `thermal_bleaching=True`)** — tests whether adding optical/thermal bleaching improves beyond `EPQ(T)`.

    > **Fitting speed note**: `Datasets.fit_augmented` reads `ds.fitter_kwds` (not `model.fitter_kwds`). Setting `ds.fitter_kwds = dict(jac='2-point', x_scale='jac', diff_step=1e-4, ftol=1e-7, xtol=1e-7, gtol=1e-7, max_nfev=2000)` converges each 32-curve global fit in **~5–10 s** with full `lmfit` covariance uncertainties.
    """)


@app.cell
def _(
    LPLModelBerthelotHurd,
    LPLModelMeyerNeldel,
    LPLModelSimple1D,
    LPLModelSimpleExtended,
    PLQY_fun,
    Ts,
    WeightType,
    ds,
    np,
    temp_funs,
    time,
    total_active_pts,
):
    def run_variant(label, factory, configure_fn=None, max_nfev=2000):
        models = [factory(d) for d in ds]

        def _post_factory(idx):
            def _post(inst):
                if idx % 2 == 0 and idx + 1 < len(models):
                    models[idx + 1].initial_state = models[idx].lpl_phase_solution[:, -1]
            return _post

        for i, m in enumerate(models):
            m.P_irr_mW = 2.0
            m.lambda_irr_nm = 375.0
            m.exposure_time_s = m.dataset.exposure_time_s
            m.temp_fun = temp_funs[i]
            m.PLQY_fun = PLQY_fun
            m.weight_type = WeightType.LOG
            m.weighting_thresh = 1e-8
            m.post_simulate_callback = _post_factory(i)
            if configure_fn is not None:
                configure_fn(m)
            m.simulate()

        ds.fitter_kwds = dict(
            ftol=1e-7,
            xtol=1e-7,
            gtol=1e-7,
            loss="linear",
            verbose=0,
            jac="2-point",
            x_scale="jac",
            diff_step=1e-4,
            max_nfev=max_nfev,
        )
        pars = list(ds[0].model.params.keys())
        t0 = time.perf_counter()
        res = ds.fit_augmented(global_param_names=pars)
        elapsed = time.perf_counter() - t0

        lpl_c2 = sum(float(np.sum(d.model.weighted_residuals() ** 2)) for d in ds if d.isLPL)
        tl_c2 = sum(float(np.sum(d.model.weighted_residuals() ** 2)) for d in ds if not d.isLPL)
        lpl_n = sum(int(np.sum(d.matrix.squeeze() > 1e-8)) for d in ds if d.isLPL)
        tl_n = sum(int(np.sum(d.matrix.squeeze() > 1e-8)) for d in ds if not d.isLPL)

        by_T = {}
        for T in Ts:
            c2_T = sum(float(np.sum(d.model.weighted_residuals() ** 2)) for d in ds if d.start_T == T)
            n_T = sum(int(np.sum(d.matrix.squeeze() > 1e-8)) for d in ds if d.start_T == T)
            by_T[T] = c2_T / n_T

        bic = total_active_pts * np.log(res.chisqr / total_active_pts) + res.nvarys * np.log(total_active_pts)
        curves = [d.model.matrix_opt.squeeze().copy() for d in ds]

        return dict(
            label=label,
            nvarys=res.nvarys,
            chisqr=float(res.chisqr),
            redchi=float(res.redchi),
            lpl_red=lpl_c2 / lpl_n,
            tl_red=tl_c2 / tl_n,
            by_T=by_T,
            bic=float(bic),
            elapsed=elapsed,
            nfev=res.nfev,
            params=res.params.copy(),
            curves=curves,
            result=res,
        )

    # 1. Existing best baseline: LPLModelSimple1D (Er + dose-dependent trapping, fixed s0 = 1e13)
    def _cfg_baseline(m):
        m.manifold = "Er"
        m.dose_dependent_filling = True
        m.update_options(
            n_species=1,
            n_gaussians_trap_depth=2,
            n_gaussians_tunneling=1,
            n_E=150,
            n_r=150,
            E_max=1.4,
            E_min=0.01,
            r_min=1,
            r_max=40,
        )
        p = m.params
        p["log_rho_amp_E_0"].set(value=-0.2, vary=True)
        p["rho_loc_E_0"].set(value=1.0, vary=True)
        p["rho_scale_E_0"].set(value=0.15, vary=True)
        p["rho_skew_E_0"].set(value=2.0, vary=True)
        p["log_rho_amp_E_1"].set(value=0.0, vary=True)
        p["rho_loc_E_1"].set(value=0.49, vary=True)
        p["rho_scale_E_1"].set(value=0.24, vary=True)
        p["rho_skew_E_1"].set(value=-1.0, vary=True)
        p["log_rho_amp_r_0"].set(value=1.0, vary=True)
        p["rho_loc_r_0"].set(value=15.0, vary=True)
        p["rho_scale_r_0"].set(value=8.0, vary=True)
        p["rho_skew_r_0"].set(value=0.0, vary=False)
        p["log_s0"].set(value=13.0, vary=False)
        p["log_amp_LPL"].set(value=-16.0, vary=False)
        p["phi_CS"].set(value=1.0, vary=False)
        p["xi_sep"].set(value=0.002, vary=True)
        p["log_Q_c"].set(value=12.9, vary=True)
        p["p_Q"].set(value=1.0, vary=False)

    # 2. Ablation A: Bare Berthelot-Hurd (no Q-xi, no sat, no EPQ)
    def _cfg_bh_bare(m):
        m.dose_dependent_filling = False
        m.exciton_polaron_quenching = False
        m.saturable_bands = False
        m.params = m.init_params()
        p = m.params
        p["log_rho_amp_E_0"].set(value=0.2)
        p["rho_loc_E_0"].set(value=20.0)
        p["rho_scale_E_0"].set(value=5.0)
        p["log_rho_amp_E_1"].set(value=0.2)
        p["rho_loc_E_1"].set(value=33.0)
        p["rho_scale_E_1"].set(value=4.5)
        p["rho_skew_E_1"].set(value=-6.0)
        p["log_rho_amp_r_0"].set(value=1.0)
        p["rho_loc_r_0"].set(value=8.0)
        p["rho_scale_r_0"].set(value=6.0)
        p["xi_sep"].set(value=0.0, vary=False)
        p["x_ref"].set(value=0.0, vary=False)

    # 3. Ablation B: BH + Q-xi + finite deep capacity (no EPQ)
    def _cfg_bh_no_epq(m):
        m.dose_dependent_filling = True
        m.exciton_polaron_quenching = False
        m.saturable_bands = True
        m.params = m.init_params()
        p = m.params
        p["log_rho_amp_E_0"].set(value=0.2)
        p["rho_loc_E_0"].set(value=21.0)
        p["rho_scale_E_0"].set(value=5.0)
        p["log_rho_amp_E_1"].set(value=0.7)
        p["rho_loc_E_1"].set(value=34.0)
        p["rho_scale_E_1"].set(value=4.5)
        p["rho_skew_E_1"].set(value=-8.0)
        p["log_g_sat_E_1"].set(value=1.0)
        p["log_rho_amp_r_0"].set(value=1.2)
        p["rho_loc_r_0"].set(value=8.0)
        p["rho_scale_r_0"].set(value=6.0)
        p["log_g_sat_r_0"].set(value=0.3)

    # 4. Full recommended model: LPLModelBerthelotHurd (full)
    def _cfg_bh_full(m):
        p = m.params
        p["log_rho_amp_E_0"].set(value=0.2)
        p["rho_loc_E_0"].set(value=21.0)
        p["rho_scale_E_0"].set(value=5.2)
        p["log_rho_amp_E_1"].set(value=0.7)
        p["rho_loc_E_1"].set(value=34.0)
        p["rho_scale_E_1"].set(value=4.3)
        p["rho_skew_E_1"].set(value=-10.0)
        p["log_g_sat_E_1"].set(value=1.15)
        p["log_rho_amp_r_0"].set(value=1.5)
        p["rho_loc_r_0"].set(value=8.0)
        p["rho_scale_r_0"].set(value=6.5)
        p["log_g_sat_r_0"].set(value=0.3)

    # 5. Control 1: Free-s0 Arrhenius with identical filling/capacity/EPQ
    def _cfg_arr_full(m):
        p = m.params
        p["log_rho_amp_E_0"].set(value=0.2)
        p["rho_loc_E_0"].set(value=0.25)
        p["rho_scale_E_0"].set(value=0.12)
        p["log_rho_amp_E_1"].set(value=0.6)
        p["rho_loc_E_1"].set(value=0.60)
        p["rho_scale_E_1"].set(value=0.18)
        p["rho_skew_E_1"].set(value=-5.0)
        p["log_g_sat_E_1"].set(value=1.0)
        p["log_rho_amp_r_0"].set(value=1.5)
        p["rho_loc_r_0"].set(value=8.0)
        p["rho_scale_r_0"].set(value=6.0)
        p["log_g_sat_r_0"].set(value=0.3)

    # 6. Control 2: Meyer-Neldel with identical filling/capacity/EPQ
    def _cfg_mn_full(m):
        p = m.params
        p["log_rho_amp_E_0"].set(value=0.2)
        p["rho_loc_E_0"].set(value=0.15)
        p["rho_scale_E_0"].set(value=0.08)
        p["log_rho_amp_E_1"].set(value=0.6)
        p["rho_loc_E_1"].set(value=0.45)
        p["rho_scale_E_1"].set(value=0.15)
        p["rho_skew_E_1"].set(value=-5.0)
        p["log_g_sat_E_1"].set(value=1.0)
        p["log_rho_amp_r_0"].set(value=1.5)
        p["rho_loc_r_0"].set(value=8.0)
        p["rho_scale_r_0"].set(value=6.0)
        p["log_g_sat_r_0"].set(value=0.3)

    # 7. Extended: BH full + thermal bleaching b(T)
    def _cfg_bh_bleach(m):
        m.thermal_bleaching = True
        m.params = m.init_params()
        _cfg_bh_full(m)

    results = {}
    results["baseline_1D"] = run_variant(
        "1. Existing best: Simple1D (Er, s0=1e13, Q-xi)",
        lambda d: LPLModelSimple1D(d, set_model=True),
        _cfg_baseline,
    )
    results["bh_bare"] = run_variant(
        "2. Berthelot-Hurd bare (no Q-xi / sat / EPQ)",
        lambda d: LPLModelBerthelotHurd(d, set_model=True),
        _cfg_bh_bare,
    )
    results["bh_no_epq"] = run_variant(
        "3. Berthelot-Hurd + Q-xi + finite capacity",
        lambda d: LPLModelBerthelotHurd(d, set_model=True),
        _cfg_bh_no_epq,
    )
    results["arr_full"] = run_variant(
        "4. Control: Arrhenius (free s0) + Q-xi + sat + EPQ",
        lambda d: LPLModelSimpleExtended(d, set_model=True, release_law="arrhenius"),
        _cfg_arr_full,
    )
    results["mn_full"] = run_variant(
        "5. Control: Meyer-Neldel + Q-xi + sat + EPQ",
        lambda d: LPLModelMeyerNeldel(d, set_model=True),
        _cfg_mn_full,
    )
    results["bh_bleach"] = run_variant(
        "6. Berthelot-Hurd full + thermal bleaching b(T)",
        lambda d: LPLModelBerthelotHurd(d, set_model=True),
        _cfg_bh_bleach,
    )
    # Run the recommended headline model LAST so ds[*].model holds its fitted state!
    results["bh_full"] = run_variant(
        "7. Recommended: Berthelot-Hurd full (Q-xi + sat + EPQ)",
        lambda d: LPLModelBerthelotHurd(d, set_model=True),
        _cfg_bh_full,
    )
    return (results,)


@app.cell
def _(mo, results):
    _base_bic = results["baseline_1D"]["bic"]
    _order = ["baseline_1D", "bh_bare", "bh_no_epq", "arr_full", "mn_full", "bh_full", "bh_bleach"]
    _rows = []
    for _k in _order:
        _r = results[_k]
        _rows.append({
            "Model": _r["label"],
            "k": _r["nvarys"],
            "chi2": round(_r["chisqr"], 1),
            "red_chi2": round(_r["redchi"], 4),
            "LPL_red": round(_r["lpl_red"], 3),
            "TL_red": round(_r["tl_red"], 3),
            "12K": round(_r["by_T"][12], 3),
            "100K": round(_r["by_T"][100], 3),
            "200K": round(_r["by_T"][200], 3),
            "300K": round(_r["by_T"][300], 3),
            "dBIC vs base": round(_r["bic"] - _base_bic, 0),
            "time (s)": round(_r["elapsed"], 1),
        })

    mo.vstack([
        mo.md("### Model Comparison Table (all 32 curves, 16,106 active weighted points)"),
        mo.ui.table(_rows, selection=None),
    ])


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 3. Global Fit Results of `LPLModelBerthelotHurd` (Recommended Model)
    """)


@app.cell
def _(Ts, ds, exp_times, np, plt, results):
    _curves = results["bh_full"]["curves"]
    _cmap = plt.get_cmap("viridis", len(exp_times))

    _fig, _axes = plt.subplots(2, len(Ts), figsize=(18, 8.2))
    for _ci, _T in enumerate(Ts):
        _ax_l, _ax_t = _axes[0, _ci], _axes[1, _ci]
        for _ei, _et in enumerate(exp_times):
            _col = _cmap(_ei)
            _idx_l = [i for i, d in enumerate(ds) if d.isLPL and d.start_T == _T and np.isclose(d.exposure_time_s, _et)][0]
            _idx_t = [i for i, d in enumerate(ds) if (not d.isLPL) and d.start_T == _T and np.isclose(d.charge_exp_time_s, _et)][0]
            _dl, _dt = ds[_idx_l], ds[_idx_t]

            _ax_l.plot(_dl.times, _dl.matrix.squeeze(), color=_col, lw=1.3, label=f"$t_{{\\mathrm{{exp}}}}={_et:g}$ s")
            _ax_l.plot(_dl.times, _curves[_idx_l], color=_col, lw=1.1, ls="--")

            _ax_t.plot(_dt.tempA, _dt.matrix.squeeze(), color=_col, lw=1.3, label=f"$t_{{\\mathrm{{exp}}}}={_et:g}$ s")
            _ax_t.plot(_dt.tempA, _curves[_idx_t], color=_col, lw=1.1, ls="--")

        _ax_l.set_xscale("log")
        _ax_l.set_yscale("log")
        _ax_l.set_ylim(2e-8, 5e-2)
        _ax_l.set_title(f"LPL at T = {_T} K")
        _ax_l.set_xlabel("Time (s)")
        if _ci == 0:
            _ax_l.set_ylabel("Intensity (a.u.)")
            _ax_l.legend(frameon=False, fontsize=8)

        _ax_t.set_yscale("log")
        _ax_t.set_ylim(5e-9, 5e-4)
        _ax_t.set_title(f"TL at T = {_T} K")
        _ax_t.set_xlabel("Temperature (K)")
        if _ci == 0:
            _ax_t.set_ylabel("Intensity (a.u.)")
            _ax_t.legend(frameon=False, fontsize=8)

    _r = results["bh_full"]
    _fig.suptitle(
        f"LPLModelBerthelotHurd global fit — $\\chi^2 = {_r['chisqr']:.0f}$, "
        f"$\\chi^2_\\nu = {_r['redchi']:.4f}$ (LPL = {_r['lpl_red']:.3f}, TL = {_r['tl_red']:.3f})",
        fontsize=13,
    )
    _fig.tight_layout()
    plt.show()


@app.cell
def _(mo, results, show_params):
    mo.vstack([
        mo.md("### Fitted Parameters of `LPLModelBerthelotHurd` (with $1\\sigma$ standard errors)"),
        show_params(results["bh_full"]["params"]),
    ])


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 4. Direct Comparison of Release Laws on the TL Onset

    Comparing the four release laws head-to-head on the $0.1\text{ s}$ and $1\text{ s}$ TL curves makes clear why the release law—not just the filling function—is decisive:

    - **Existing `LPLModelSimple1D` ($s_0 = 10^{13}$ fixed)** produces an unphysically sharp cliff at every TL onset.
    - **Free-$s_0$ Arrhenius** ($\log_{10} s_0 \approx 5$) and **Meyer–Neldel** ($T_{\text{MN}} \approx 485\text{ K}$) soften the onset, yet both still rise too early at $12\text{ K}$ (missing the zero-point phonon plateau) and too steeply at $100\text{–}200\text{ K}$.
    - **Berthelot–Hurd** matches both the $12\text{ K}$ zero-point delay and the uniform $d\ln I / dT$ onset across $100, 200, 300\text{ K}$.
    """)


@app.cell
def _(Ts, ds, np, plt, results):
    _fig, _axes = plt.subplots(1, len(Ts), figsize=(18, 4.4))
    _models_cmp = [
        ("baseline_1D", "Existing Simple1D ($s_0=10^{13}$)", "tab:gray", ":"),
        ("arr_full", "Arrhenius (free $s_0$)", "tab:orange", "-."),
        ("mn_full", "Meyer–Neldel", "tab:green", "--"),
        ("bh_full", "Berthelot–Hurd (ours)", "tab:red", "-"),
    ]

    for _ci, _T in enumerate(Ts):
        _ax = _axes[_ci]
        for _et, _alpha in [(0.1, 0.55), (1.0, 1.0)]:
            _idx = [i for i, d in enumerate(ds) if (not d.isLPL) and d.start_T == _T and np.isclose(d.charge_exp_time_s, _et)][0]
            _d = ds[_idx]
            _ax.plot(
                _d.tempA,
                _d.matrix.squeeze(),
                color="black",
                lw=2.0 if _et == 1.0 else 1.2,
                alpha=_alpha,
                label=f"Data ({_et:g} s)" if _ci == 0 else None,
            )
            for _key, _lbl, _col, _ls in _models_cmp:
                _ax.plot(
                    _d.tempA,
                    results[_key]["curves"][_idx],
                    color=_col,
                    lw=1.5 if _et == 1.0 else 1.0,
                    ls=_ls,
                    alpha=_alpha,
                    label=_lbl if (_ci == 0 and _et == 1.0) else None,
                )

        _ax.set_yscale("log")
        _ax.set_ylim(2e-7, 4e-4)
        _ax.set_title(f"TL comparison at T = {_T} K ($0.1$ s & $1$ s)")
        _ax.set_xlabel("Temperature (K)")
        if _ci == 0:
            _ax.set_ylabel("Intensity (a.u.)")
            _ax.legend(frameon=False, fontsize=7.5, loc="lower right")

    _fig.tight_layout()
    plt.show()


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 5. Physical Interpretation & Experimental Test for Early LPL (`5–1000 s`)

    Below we decompose the fitted `LPLModelBerthelotHurd` into its physical components:
    1. **Two trap bands on the $u$ manifold**: a broad, high-capacity **shallow/host band** ($u_0 \approx 20.9$, $\sigma \approx 5.2$) and a **scarce deep/guest band** ($u_1 \approx 34.0$, sharp cutoff at the $\sim 450\text{ K}$ softening/melting cliff, saturation rate $g_{\text{sat}} \approx 15\text{ s}^{-1}$).
    2. **What drives early LPL (`5–1000 s`)?** Separating the `r`-manifold (athermal tunneling) from the `u`-manifold (phonon-assisted tunneling) reveals that **both channels contribute**, with athermal tunneling dominating at $12\text{ K}$ (where $T_{\text{eff}}$ is frozen at $\theta_E / 2 \approx 79\text{ K}$) and the phonon-assisted `u`-manifold contributing a growing fraction at $100\text{–}300\text{ K}$.
    3. **Direct experimental test (Temperature-Jump LPL)**: Excite at $100\text{ K}$ (or $200\text{ K}$) for $0.1\text{ s}$, record LPL for $t_{\text{jump}} = 60\text{ s}$, then step the sample temperature upward by $+40\text{ K}$. Panel C shows the **predicted step-jump ratio** (including PLQY) for pure athermal tunneling ($1.0\times$ flat) vs the fitted Berthelot–Hurd + `r` model ($\sim 1.03\times$ at $12\to 52\text{ K}$, $\sim 1.8\times$ at $100\to 140\text{ K}$, and $\sim 2.9\times$ at $200\to 240\text{ K}$).
    """)


@app.cell
def _(PLQY_fun, Ts, ds, np, plt, results):
    _params = results["bh_full"]["params"]
    _m0 = ds[0].model
    _u, _rho_bands, _gsat_bands = _m0.get_band_distributions(_params, axis="E")
    _T_B = _params["T_B"].value
    _theta_E = _params["theta_E"].value

    _fig, _axes = plt.subplots(1, 3, figsize=(17, 4.6))

    # Panel A: Decomposed trap bands on u axis (+ approximate TL peak T on top axis)
    _axes[0].plot(_u, _rho_bands[0], color="tab:blue", lw=1.8, label="Band 0: shallow/host (unsaturating)")
    _axes[0].plot(_u, _rho_bands[1], color="tab:red", lw=1.8, label=f"Band 1: deep/guest ($g_{{sat}} = {_gsat_bands[1]:.1f}\\,\\mathrm{{s}}^{{-1}}$)")
    _axes[0].fill_between(_u, _rho_bands[0], color="tab:blue", alpha=0.12)
    _axes[0].fill_between(_u, _rho_bands[1], color="tab:red", alpha=0.12)
    _axes[0].set_xlabel(r"Dimensionless tunneling action $u = 2\beta r - \ln(\nu_0 \cdot 1\,\mathrm{s})$")
    _axes[0].set_ylabel(r"Bare trapping rate density $\rho_{0,b}(u)$ (arb.)")
    _axes[0].set_xlim(5, 42)
    _axes[0].legend(frameon=False, fontsize=8)

    # Top axis showing approximate TL peak temperature T_peak ~ T_B * (u - ln(tau_ramp)), tau_ramp ~ 180 s -> ln(tau) ~ 5.2
    _ax0_top = _axes[0].twiny()
    _ax0_top.set_xlim(5, 42)
    _T_ticks = [100, 200, 300, 400, 500]
    _u_ticks = [5.2 + float(_m0.effective_temperature(Tt, _theta_E)) / _T_B for Tt in _T_ticks]
    _ax0_top.set_xticks(_u_ticks)
    _ax0_top.set_xticklabels([f"{Tt} K" for Tt in _T_ticks], fontsize=8)
    _ax0_top.set_xlabel("Decomposed trap bands — approx. TL release $T$ (5 K/min)", fontsize=9.5, labelpad=8)

    # Panel B: Fraction of LPL(t) coming from u-manifold (BH) vs r-manifold (athermal tunneling) at 0.1 s
    _colors = plt.get_cmap("plasma", len(Ts))
    for _i, _T in enumerate(Ts):
        _idx_l = [i for i, d in enumerate(ds) if d.isLPL and d.start_T == _T and np.isclose(d.exposure_time_s, 0.1)][0]
        _m = ds[_idx_l].model
        _m.simulate(_params)
        _sol = _m.lpl_phase_solution
        _blk_u, _blk_r = _m._blocks[0], _m._blocks[1]
        _flux_u = (_blk_u.weights * _blk_u.k_iso) @ _sol[1 : 1 + _blk_u.size]
        _flux_r = (_blk_r.weights * _blk_r.k_iso) @ _sol[1 + _blk_u.size :]
        _frac_u = _flux_u / np.maximum(_flux_u + _flux_r, 1e-300)
        _axes[1].semilogx(_m.t_lpl, 100.0 * _frac_u, color=_colors(_i), lw=1.8, label=f"T = {_T} K")

    _axes[1].set_xlabel("LPL decay time (s)")
    _axes[1].set_ylabel("Berthelot–Hurd share of LPL (%)")
    _axes[1].set_ylim(0, 105)
    _axes[1].set_title(r"Phonon-assisted ($u$) vs athermal ($r$) share of LPL (0.1 s)")
    _axes[1].legend(frameon=False, fontsize=8)

    # Panel C: Predicted Temperature-Jump LPL test (+40 K step at t = 60 s after 0.1 s exposure)
    _t_jump = 60.0
    _dT_step = 40.0
    _t_grid = np.geomspace(5.0, 600.0, 200)
    for _i, _T in enumerate([12, 100, 200]):
        _idx_l = [i for i, d in enumerate(ds) if d.isLPL and d.start_T == _T and np.isclose(d.exposure_time_s, 0.1)][0]
        _m = ds[_idx_l].model
        _m.simulate(_params)
        _rho_after_acc = _m.accum_phase_solution[1:, -1].copy()
        _blk_u, _blk_r = _m._blocks[0], _m._blocks[1]
        _rho_u0 = _rho_after_acc[: _blk_u.size]
        _rho_r0 = _rho_after_acc[_blk_u.size :]

        # Baseline isothermal at T
        _k_u_base = _blk_u.k_iso
        _k_r = _blk_r.k_iso
        _I_base = (
            (_blk_u.weights * _k_u_base * _rho_u0) @ np.exp(-np.outer(_k_u_base, _t_grid))
            + (_blk_r.weights * _k_r * _rho_r0) @ np.exp(-np.outer(_k_r, _t_grid))
        ) * float(PLQY_fun(_T))

        # Step T -> T + dT_step at t = t_jump
        _k_u_hi = _m.release_rate(_blk_u.axis, _T + _dT_step, _params)
        _I_step = _I_base.copy()
        _after = _t_grid >= _t_jump
        _dt_after = _t_grid[_after] - _t_jump
        _rho_u_j = _rho_u0 * np.exp(-_k_u_base * _t_jump)
        _rho_r_j = _rho_r0 * np.exp(-_k_r * _t_jump)
        _I_step[_after] = (
            (_blk_u.weights * _k_u_hi * _rho_u_j) @ np.exp(-np.outer(_k_u_hi, _dt_after))
            + (_blk_r.weights * _k_r * _rho_r_j) @ np.exp(-np.outer(_k_r, _dt_after))
        ) * float(PLQY_fun(_T + _dT_step))

        _ratio = _I_step / np.maximum(_I_base, 1e-300)
        _axes[2].plot(_t_grid, _ratio, color=_colors(_i), lw=1.8, label=f"{_T} K $\\to$ {_T + int(_dT_step)} K")

    _axes[2].axhline(1.0, color="k", ls=":", lw=1.0, label="Pure athermal tunneling")
    _axes[2].axvline(_t_jump, color="gray", ls="--", lw=1.0)
    _axes[2].set_xscale("log")
    _axes[2].set_xlabel("Time after excitation (s)")
    _axes[2].set_ylabel(r"Step-jump intensity ratio $I_{\mathrm{step}}(t) / I_{\mathrm{iso}}(t)$")
    _axes[2].set_title(r"Predicted $+40$ K T-jump LPL diagnostic ($t_{\mathrm{jump}} = 60$ s)")
    _axes[2].legend(frameon=False, fontsize=8)

    _fig.tight_layout()
    plt.show()


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 6. Summary & Recommended Next Experiments

    - **Do you need to abandon the 1D fast-fitting paradigm?** **No.** Replacing Arrhenius detrapping with **Berthelot–Hurd phonon-assisted tunneling** plus **distinct shallow/deep trap capacities** and **thermally activated exciton–polaron quenching** stays fast (~8 s for all 32 curves via `Datasets.fit_augmented`) and solves the core structural failures without needing a stiff excited-state ODE or 2D $(r, E)$ grid.
    - **Recommended experiment #1 (Temperature-Jump LPL)**: Measure LPL at $100\text{ K}$ (and $12\text{ K}$) for $60\text{ s}$ after a $0.1\text{ s}$ pulse, then step $T$ by $+40\text{ K}$ (keeping PLQY correction in mind). As predicted in Panel C above:
      - At $12\text{ K} \to 52\text{ K}$, the quantum zero-point plateau predicts almost **no jump** ($\sim 1.03\times$)!
      - At $100\text{ K} \to 140\text{ K}$ and $200\text{ K} \to 240\text{ K}$, the fitted model predicts a clear, moderate **$\sim 1.8\times$ to $2.9\times$ step jump** followed by accelerated decay, directly quantifying the phonon-assisted ($u$) vs athermal ($r$) shares of early LPL (`5–1000 s`)!
    - **Recommended experiment #2 (Irradiance vs Exposure Time at Constant Dose $P \times t_{\text{exp}}$)**: Compare $2\text{ mW} \times 0.1\text{ s}$ against $0.2\text{ mW} \times 1\text{ s}$ at $12\text{ K}$ and $300\text{ K}$. Pure accumulated-charge effects ($\xi_{\text{eff}}(Q)$, finite capacity, exciton–polaron quenching) depend primarily on total stored charge $Q$, whereas thermal heating or two-photon excited-state absorption depends strongly on instantaneous irradiance $P$.
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    I simulated all three variations with your fitted `LPLModelBerthelotHurd` (and the free-$s_0$ Arrhenius control) so you can see the exact trade-offs before putting cryostat time into them:

    ![Simulated variable ramp-rate, immediate-ramp early-LPL, and multi-flash TL ramp experiments](./0a828235-7445-474a-aa71-82909e50060f.png)

    Here is my honest recommendation—split cleanly into the **two distinct pieces** of your idea, because one is **outstanding** and the other comes with a real **interpretation trap**.

    ---

    ### 1. Variable Heating-Rate TL + Immediate Ramp (NO fast $T$-jump needed) — **Strongly Recommended**

    You actually **do not need a fast temperature jump at all** to measure the temperature response of early LPL (`5–1000 s`) or to test Berthelot–Hurd vs. Arrhenius! Your cold head's normal ramp rates already give you two clean, fast, model-independent tests:

    1. **Immediate-ramp early-LPL test (Panel B — takes < 1 hour total!)**:
       - Excite for `0.1 s` at `100 K` (and optionally `200 K`), then compare:
         - **Run 1**: Isothermal hold at `100 K` for `15–20 min` (`0 K/min`).
         - **Run 2**: Start a **`10–15 K/min`** ramp immediately at `t = 5 s` (no LPL wait).
       - Plot both curves vs. time on log–log after dividing by $\text{PLQY}(T(t))$:
         - If early LPL (`5–1000 s`) were **100% thermally/phonon-assisted** (red dashed), a `15 K/min` ramp peels sharply upward already at `t = 10–30 s` ($\sim 10\times$ above isothermal by `100 s`).
         - If early LPL were **100% athermal `r`-tunneling** (gray dotted), it sits right on top of the isothermal black curve all the way to `1000 s`.
         - Under the fitted **mixed `r + BH` model** (red solid), it follows the isothermal curve up to `~80–100 s` and then lifts cleanly to `~2–5×` above isothermal at `300–800 s`.
       - This directly answers what drives `5–1000 s` LPL using only your standard ramp!

    2. **Variable ramp-rate TL after a short `10–15 min` wait (Panel A — `< 1 day` total!)**:
       - You don't need 2-hour LPL holds or `0.1 K/min` ramps. Just **`0.5`, `2.5`, and `15 K/min`** (a **30×** span) after a `10 min` (`600 s`) wait at `100 K` (or `200 K`) already creates a massive, clean **`+50 K` shift** of the high-$T$ cutoff edge (`399 K → 423 K → 450 K`):
         - **Berthelot–Hurd** predicts a **constant** shift $\Delta T = T_B \ln(\beta_2 / \beta_1) \approx 14.8 \times \ln 30 \approx \mathbf{+50\text{ K}}$, independent of peak temperature $T_m$.
         - **Arrhenius** predicts $\Delta T \propto T_m$, so at high $T$ (`400–450 K`) free-$s_0$ Arrhenius overshoots (`>70 K` shift, red dashed in Panel A) while fixed-$s_0$ ($10^{13}$) undershoots (`~25–35 K` shift).
       - **Two practical caveats on extreme ramp rates**:
         - **Avoid `0.1 K/min` over the full 500 K range**: $12 \to 500\text{ K}$ at `0.1 K/min` takes **81 hours (3.4 days)** per curve, drops raw TL intensity by **$50\times$** relative to `5 K/min` (since $I_{\text{TL}} \propto \beta$), and holds the film at $350\text{–}480\text{ K}$ for ~20 hours—almost guaranteed to crystallize/anneal the film! Stick to **`0.5 K/min`** as your slowest rate (12.6 h overnight from `100 → 480 K`), or use `0.2 K/min` only over a short $100\text{ K}$ sub-window.
         - **Watch thermal lag at `15 K/min`**: On a quartz sandwich in vacuum, `15 K/min` (`0.25 K/s`) can introduce a $5\text{–}10\text{ K}$ lag between `TempA` and the film. Comparing `0.5, 2.5, 10 K/min` (or calibrating lag with a sharp phase/melting feature or cooling/heating hysteresis) keeps thermal lag small compared to the `~45–50 K` kinetic shift.

    ---

    ### 2. Multiple Laser Flashes During One Continuous TL Ramp — **Use With Caution (Yes, Interpretation Is Significantly Harder)**

    Panel C shows exactly what happens at `5 K/min` with `0.1 s` flashes every `20 K` vs. every `100 K`:

    - **Flashing every `20 K` (gray) — Not recommended**: At `5 K/min`, `20 K` is only **4 minutes (`240 s`)**. Each fresh LPL decay completely buries the TL onset before it has a chance to rise (a Berthelot–Hurd onset needs `~60–100 K` to turn around and peak). You mostly record overlapping `r`-LPL spikes on an unknown rising background.
    - **Flashing every `100 K` (blue vs. red dashed) — Usable, *but* nonlinear carryover complicates interpretation**:
      - Look at the gap between the **blue solid curve** (actual multi-flash ramp) and the **red dashed curve** (what each segment would look like if the sample were emptied before each flash): from `150 K` to `400 K`, the signal is **$2\times\text{–}5\times$ higher** because every earlier flash loads deep traps (`300–430 K`) that stay trapped until the end of the ramp.
      - Worse, because your sample has **nonlinear** deep-trap filling ($\xi_{\text{eff}}(Q)$), **finite guest capacity** ($1 - n_b / N_b$), and **exciton–polaron quenching** ($1/(1 + \alpha_q(T) Q)$), those leftover charges from Flash #1 don't merely add linearly—they **change how Flash #2 and Flash #3 fill traps**!
      - That means you **lose clean model-independent diagnostics** (you can no longer read off a $\Delta T$ master curve or a clean dose slope by eye), and when fitting, an error in the release law becomes partially entangled with errors in the nonlinear carryover/filling law.
    - **How to make a multi-flash ramp work *if* you want it as a fast survey**:
      1. Space flashes by **$\ge 100\text{ K}$** (e.g., `12, 112, 212, 312 K`) so each window has room for the LPL→TL turnaround.
      2. Use a **low dose (`1–10 ms`)** where $Q$ stays far below capacity saturation and quenching, so carryover is much closer to linear superposition.
      3. Always record **one single-flash baseline ramp** (flash only at `12 K`, same $\beta$) alongside it so you can directly see how much deep-trap background carried over.
      4. **Fitting in `pyTSA` is straightforward**: `LPLModelBerthelotHurd` can fit a multi-flash ramp directly by splitting the ramp at each flash into segments and chaining `models[k+1].initial_state = models[k].lpl_phase_solution[:, -1]` in `post_simulate_callback` (the exact same mechanism you already use to chain LPL → TL).

    ---

    ### Bottom-Line Suggested Protocol (Fast + Clean, ~1 Day Total Instead of 6 Days)
    If your goal is to **save cryostat time while getting maximally diagnostic, easy-to-interpret data**, the sweet spot is **cutting the 2-hour isothermal LPL waits down to `10–15 min`** (you still capture $5\text{–}900\text{ s}$, $>2.2$ decades of LPL!) rather than stacking flashes on top of each other:
    1. **Early-LPL ramp test (`~1 h`)**: At `100 K` (`0.1 s` flash), run one `15 min` isothermal LPL + one immediate `10–15 K/min` ramp from `t = 5 s` (repeat at `200 K` if time allows).
    2. **Variable ramp-rate TL (`~15 h` total, mostly overnight)**: At `100 K` (`0.1 s` flash, `10 min` wait), run `15 K/min` (25 min), `2.5 K/min` (2.5 h), and `0.5 K/min` (12.6 h overnight) to `480 K`.
    3. **Repeat the first condition (`15 K/min`) once at the very end (`25 min`)**: Directly measures whether crystallization/annealing shifted the sample over the run!
    """)


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
