import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell
def _(COLORS, c):
    import marimo as mo
    import sys
    import numpy as np
    import os
    import matplotlib.pyplot as plt
    from math import fabs
    import csv
    from glob import glob
    from os import path
    import re
    import pandas as pd
    import matplotlib as mpl
    import cmasher as cmr
    import colorcet as cc
    from scipy.stats import skewnorm
    from matplotlib import colormaps as cmaps
    import matplotlib.colors as mcolors
    import lmfit

    def show_params(params):
        rows = [
            {
                "name": p.name,
                "value": p.value,
                "stderr": p.stderr,
                "vary": p.vary,
                "min": p.min,
                "max": p.max,
                "expr": p.expr,
            }
            for p in params.values()
        ]
        return mo.ui.table(rows, selection=None)

    # Optionally set this as the default display:
    lmfit.Parameters._display_ = show_params


    if sys.platform == 'win32':
        sys.path.append(os.path.abspath(r'C:\Users\domin\Documents\Python + JS\pyTSA')) 
    elif sys.platform == 'darwin':
        sys.path.append(os.path.abspath('/Users/dominik/Documents/Programming/pyTSA')) 

    from pyTSA import LPLModelSimple1D, LPLModelSimple2D, Dataset, Datasets, WeightType

    def load_exp_dep_sequence(dirpath: str):
        folders = glob(f"{dirpath}/*exp_time*", recursive=False)

        pattern = r"exp_time=([0-9a-zA-Z\.\-\+]+)s"
        exp_times = []

        for path in folders:
            folder_name = os.path.basename(path)

            match = re.search(pattern, folder_name)

            if match:
                exp_time = match.group(1)
                exp_times.append(float(exp_time))

        sorted_pairs = sorted(zip(exp_times, folders))
        return sorted_pairs

    def plot_decays(ds, x_scale: str = 'log', y_scale='log', labels = None, cmap=None, figsize=(6, 5)):

        fig, ax = plt.subplots(1, 1, figsize=figsize)

        if cmap is not None:
            _cmap = plt.colormaps[cmap]

        for i, d in enumerate(ds):
            idx = i % len(COLORS)
            color_points = c.to_rgb(COLORS[idx]) if cmap is  None else _cmap(i / (ds.length() - 1))
            color_line = np.asarray(color_points) * 0.7
            ax.plot(d.times, d.matrix.squeeze(), color=color_points, lw=1, label=labels[i] if labels is not None else "")
            ax.plot(d.times, d.model.matrix_opt.squeeze(), color=color_line, lw=1, ls='--')
            ax.set_xscale(x_scale)
            ax.set_yscale(y_scale)
            ax.set_xlabel('Time (s)')
            ax.set_ylabel('Radiance ($\\mu W$ / sr m$^2$)')

        ax.legend(frameon=False)

        plt.show()

    return (
        Dataset,
        Datasets,
        LPLModelSimple1D,
        LPLModelSimple2D,
        WeightType,
        glob,
        mo,
        np,
        path,
        plt,
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## Fitting of LPL-TL data of 1% mMTDATA in PPT thin film (2026-12-03)

    In this notebook, 5 variations are used for simple model (not looking at the early time scales which includes fluorescene and phosphorescence decays), so LPL data are staring from 5s:

    - only `r` manifold
    - only `E` manifold
    - independently decaying `r` and `E` manifolds (no dose-dependent trapping)
    - independently decaying `r` and `E` manifolds (with dose-dependent trapping)
    - full 2D model with both `r` and `E` manifolds
    """)


@app.cell
def _(np, plt):
    def _charge_exp(d):
        return getattr(d, 'charge_exp_time_s', d.exposure_time_s)


    def plot_results(ds, ncols=4):
        lpl = [d for d in ds if d.isLPL]
        tl = [d for d in ds if not d.isLPL]

        Ts_all = sorted({d.start_T for d in ds})
        exp_all = sorted({d.exposure_time_s for d in lpl} | {_charge_exp(d) for d in tl})
        cmap_exp = plt.get_cmap("cet_rainbow4", max(len(exp_all), 2))

        ncols = min(ncols, max(len(Ts_all), 1))
        fig, axes = plt.subplots(2, ncols, figsize=(5 * ncols, 9), squeeze=False)
        lpl_axes, tl_axes = axes[0], axes[1]

        for ax in lpl_axes[1:]:
            ax.sharey(lpl_axes[0])
        for ax in tl_axes[1:]:
            ax.sharey(tl_axes[0])

        for ax, T in zip(lpl_axes, Ts_all):
            for d in sorted((d for d in lpl if d.start_T == T), key=lambda d: d.exposure_time_s):
                color = np.asarray(cmap_exp(exp_all.index(d.exposure_time_s)))[:3]
                ax.plot(d.times, d.matrix.squeeze(), color=color, lw=1, label=f"$t_{{exp}}$ = {d.exposure_time_s:g} s")
                if getattr(d, 'model', None) is not None and getattr(d.model, 'matrix_opt', None) is not None:
                    ax.plot(d.times, d.model.matrix_opt.squeeze(), color=color * 0.7, lw=1, ls='--')

            ax.set_title(f"LPL at T = {T} K")
            ax.set_xscale('log')
            ax.set_yscale('log')
            ax.set_xlabel('Time (s)')
            ax.set_ylabel('Intensity (a.u.)')
            ax.legend(frameon=False, fontsize=8)

        for ax, T in zip(tl_axes, Ts_all):
            for d in sorted((d for d in tl if d.start_T == T), key=_charge_exp):
                t_exp = _charge_exp(d)
                color = np.asarray(cmap_exp(exp_all.index(t_exp)))[:3]
                ax.plot(d.tempA, d.matrix.squeeze(), color=color, lw=1, label=f"$t_{{exp}}$ = {t_exp:g} s")
                if getattr(d, 'model', None) is not None and getattr(d.model, 'matrix_opt', None) is not None:
                    ax.plot(d.tempA, d.model.matrix_opt.squeeze(), color=color * 0.7, lw=1, ls='--')

            ax.set_title(f"TL at T = {T} K")
            ax.set_yscale('log')
            ax.set_xlabel('Temperature (K)')
            ax.set_ylabel('Intensity (a.u.)')
            ax.legend(frameon=False, fontsize=8)
            # ax.set_ylim(1e-8, 1e-4)

        for ax in list(lpl_axes[len(Ts_all):]) + list(tl_axes[len(Ts_all):]):
            ax.axis('off')

        fig.tight_layout()
        plt.show()

    return (plot_results,)


@app.cell
def _(Dataset, Datasets, glob, np, path, plt):
    dirpath = '/Users/dominik/Library/CloudStorage/OneDrive-OIST/Projects/LPL model and chemiluminiescence project/LPL-PSL-TL/20261203/1% mMTDATA in PPT thin sample - daiso clips/LPLTLs 2mW/'
    Ts = [12, 100, 200, 300]
    # Ts = [12, 100]
    exp_times = [0.001, 0.01, 0.1, 1]
    window_length = 20
    tl_crop = slice(20, -600, 10)
    # exp_times = [1e-2, 1e-1]
    # exp_times = [1e-2, 1e-1, 1]
    ds = Datasets()
    for T in Ts:
        folder_TL_blank = path.join(dirpath, f'Blank_TL_T={T:.1f}K')
    # TL downsampling
        blank = Dataset.from_file(path.join(folder_TL_blank, 'merged_data.csv'), skip_header=0, delimiter=',', log_resample=False, remove_negative_rows=True, dataset_type='TSL')
        TTL_blank = blank.tempA.copy()
        yTL_blank = blank.matrix.squeeze().copy()
        # the blank at 200K was quite off due to external light and poor shielding, so I manually subtract some empiric value
        # next time, it will be done in a dark box
        yTL_blank = yTL_blank + (-2e-08 if T == 200 else 0)
        for exp_time in exp_times:
            fname_lpl = glob(f'{dirpath}/LPLs_T={T:.1f}K/*exp_time={exp_time:g}s', recursive=False)[0]  # blank TL for this charging temperature
            dlpl = Dataset.from_file(path.join(fname_lpl, 'merged_data.csv'), skip_header=0, delimiter=',', log_resample=True, remove_negative_rows=True)
            dlpl.crop(5, 100000)
            dlpl.exposure_time_s = exp_time
            dlpl.isLPL = True
            dlpl.start_T = T
            ds.append(dlpl)
            fname_tl = path.join(dirpath, f'TL_T={T:.1f}K_exp_time={exp_time:g}s', 'merged_data.csv')
            dtsl = Dataset.from_file(fname_tl, skip_header=0, delimiter=',', log_resample=False, remove_negative_rows=True, dataset_type='TSL')
            yTL = dtsl.matrix.squeeze().copy()
            TTL = dtsl.tempA.copy()
            y_blank_interp = np.interp(TTL, TTL_blank, yTL_blank)
            y_shown = yTL - y_blank_interp
            zero_mask = y_shown <= 0
            y_shown = y_shown[~zero_mask]
            TTL = TTL[~zero_mask]
            times = dtsl.times[~zero_mask].copy()
            if window_length > 1:
                y_shown = np.convolve(y_shown, np.ones(window_length), mode='same') / window_length
            dtsl.times = times[tl_crop]
            dtsl.tempA = TTL[tl_crop].copy()
            dtsl.tempB = dtsl.tempB[tl_crop].copy()
            dtsl.matrix = y_shown[tl_crop].reshape(-1, 1).copy()
            dtsl.matrix_fac = dtsl.matrix
            dtsl.start_T = T
            dtsl.isLPL = False  # TL for the same (T, exp_time), blank-corrected as in lpl.ipynb
            dtsl.exposure_time_s = 0
            dtsl.charge_exp_time_s = exp_time
            ds.append(dtsl)
    fig, axes = plt.subplots(1, 2, figsize=(12, 4))
    for d in ds:
        if d.isLPL:
            axes[0].plot(d.times, d.matrix.squeeze(), lw=1, label=f'T={d.start_T} K, $t_{{exp}}$={d.exposure_time_s:g}s')
        else:
            axes[1].plot(d.tempA, d.matrix.squeeze(), lw=1, label=f'T={d.start_T} K, $t_{{exp}}$={d.charge_exp_time_s:g}s')
    axes[0].set_xscale('log')
    axes[0].set_yscale('log')
    axes[0].set_title('LPL')
    axes[0].set_xlabel('Time (s)')
    axes[0].set_ylabel('Intensity (a.u.)')
    axes[0].legend(frameon=False, fontsize=7)
    axes[1].set_yscale('log')
    axes[1].set_title('TL (blank-corrected)')
    axes[1].set_xlabel('Temperature (K)')
    axes[1].set_ylabel('Intensity (a.u.)')
    axes[1].legend(frameon=False, fontsize=7)
    fig.tight_layout()
    plt.show()
    for d in ds:
        if d.isLPL:
            continue
        plt.plot(d.times, d.tempA)
        fun = np.polynomial.Polynomial.fit(d.times, d.tempA, deg=20)
        plt.plot(d.times, fun(d.times), ls='--')
    # '%matplotlib inline' command supported automatically in marimo
    # temperature ramp fits used later for TL models
    plt.show()  # no irradiation during TL readout
    return (ds,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## Fitting with simple 1D models no explicit excited state
    """)


@app.cell
def _(LPLModelSimple1D, WeightType, np):
    def prepare_simulate1D(ds, manifold: str = 'Er', dose_dependent_filling: bool = False, plot_individual_results: bool = False):

        ds_chosen = ds  #[idxs]
        models = [LPLModelSimple1D(d, set_model=True) for d in ds_chosen]

        def post_simulate_factory(idx: int):
            def post_sim(instance):
                if idx == len(models) - 1:
                    return
                if idx % 2 == 0:  # for LPL dataset, set next TL dataset initial state to previous LPL_dataset last state
                    models[idx + 1].initial_state = models[idx].lpl_phase_solution[:, -1]
            return post_sim

        def temp_fun_fac(T: float):
            return lambda t: T


        for i, model in enumerate(models):
            # model.simulation_method = 'semianalytical'  # 'ode' #  semianalytical
            model.manifold = manifold
            model.dose_dependent_filling = dose_dependent_filling
            model.update_options(n_species=1, n_gaussians_trap_depth=2, n_gaussians_tunneling=1, n_E = 150, n_r=150, E_max = 1.4, E_min=0.01, r_min=1, r_max=40)
            model.fitter_kwds = dict(ftol=1e-3, xtol=1e-8, gtol=1e-8, loss='linear', verbose=2, jac='2-point', x_scale='jac', diff_step=1e-4, max_nfev=100)

            model.post_simulate_callback = post_simulate_factory(i)   #post_simulate  #
            # model.initial_state = None
            # even numbers are LPL, odd are TL curves after LPL ones

            # add thermal quenching
            TQ_coefs = np.array([7.71827840e-22, -1.69255021e-18,  1.54876224e-15, -7.67867325e-13,
                2.24112441e-10, -3.91214479e-08,  3.96033165e-06, -2.19763672e-04,
                5.67703368e-03,  9.48457151e-01])
            model.PLQY_fun = np.poly1d(TQ_coefs)

            model.P_irr_mW = 2
            if model.dataset.isLPL:
                model.temp_fun = temp_fun_fac(model.dataset.start_T)
            else:  # TSL
                model.temp_fun = np.polynomial.Polynomial.fit(model.dataset.times, model.dataset.tempA, deg=20)
                # model.overall_weight = 10

            model.lambda_irr_nm = 375
            model.exposure_time_s = model.dataset.exposure_time_s
            model.weight_type = WeightType.LOG
            model.weighting_thresh = 1e-8

            # E - manifold

            if 'E' in manifold:
                model.params['log_rho_amp_E_0'].set(value=-0.2, vary=True)
                model.params['rho_loc_E_0'].set(value=1, vary=True)
                model.params['rho_scale_E_0'].set(value=0.15, vary=True)
                model.params['rho_skew_E_0'].set(value=2, vary=True)

                model.params['log_rho_amp_E_1'].set(value=0, vary=True)
                model.params['rho_loc_E_1'].set(value=0.49, vary=True)
                model.params['rho_scale_E_1'].set(value=0.24, vary=True)
                model.params['rho_skew_E_1'].set(value=-1, vary=True)

            # 3
            # model.params['log_rho_amp_E_2'].set(value=0.7, vary=True)
            # model.params['rho_loc_E_2'].set(value=0.35, vary=True)
            # model.params['rho_scale_E_2'].set(value=0.1, vary=True)
            # model.params['rho_skew_E_2'].set(value=0, vary=False)

            # r - manifold
            if 'r' in manifold:
                model.params['log_rho_amp_r_0'].set(value=1, vary=True)
                model.params['rho_loc_r_0'].set(value=15, vary=True)
                model.params['rho_scale_r_0'].set(value=8, vary=True)
                model.params['rho_skew_r_0'].set(value=0, vary=False)

            model.params['log_s0'].set(value=13)
            model.params['log_amp_LPL'].set(value=-16, vary=False)
            model.params['phi_CS'].set(value=1, vary=False)

            if 'E' in manifold:
                model.params['xi_sep'].set(value=0.002, vary=True)  # 0

            if dose_dependent_filling and 'E' in manifold:
                model.params['log_Q_c'].set(value=12.9, vary=True)
                model.params['p_Q'].set(value=1, vary=False)

            model.simulate()

            # mo.output.append(model.params)
            # mo.Html(lmfit.printfuncs.params_html_table(model.params))
            # display(model.params)

            if plot_individual_results:
                if model.manifold == 'E':
                    if model.dataset.isLPL:
                        model.plot("dist-acum-e", "decay-curve", "dist-decay-e", nrows=1, show_data=True)
                    else:
                        model.plot("decay-curve-r", "dist-decay-e", nrows=1, show_data=True, lin_x=True, T_x_axis=True)

                elif model.manifold == 'r':
                    if model.dataset.isLPL:
                        model.plot("dist-acum-r", "decay-curve-r", "dist-decay-r", nrows=1, show_data=True)
                    else:
                        model.plot("decay-curve-r", "dist-decay-r",  nrows=1, show_data=True, lin_x=True, T_x_axis=True)

                elif model.manifold == 'Er':

                    if model.dataset.isLPL:
                        model.plot("dist-acum-r", "dist-acum-e", "decay-curve", "dist-decay-r", "dist-decay-e", nrows=1, show_data=True)
                    else:
                        model.plot("decay-curve-r", "dist-decay-r", "dist-decay-e",  nrows=1, show_data=True, lin_x=True, T_x_axis=True)

            # print(model.weighted_residuals())


    # prepare_simulate1D(ds, 'r', False, False)
    # plot_results(ds)
    return (prepare_simulate1D,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # r manifold only
    """)


@app.cell(expand_output=True)
def _(ds, plot_results, prepare_simulate1D):
    # 
    prepare_simulate1D(ds, 'r', False, False)
    # plot_results(ds)

    # fit
    pars_r = list(ds[0].model.params.keys())
    res_r = ds.fit_augmented(global_param_names=pars_r)

    plot_results(ds)
    res_r


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # E manifold only
    """)


@app.cell(expand_output=True)
def _(ds, plot_results, prepare_simulate1D):
    # 
    prepare_simulate1D(ds, 'E', False, False)
    # plot_results(ds)

    # fit
    pars_E = list(ds[0].model.params.keys())
    res_E = ds.fit_augmented(global_param_names=pars_E)

    plot_results(ds)
    res_E


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Er manifold, no dose-dependent trapping
    """)


@app.cell(expand_output=True)
def _(ds, plot_results, prepare_simulate1D):

    # 
    prepare_simulate1D(ds, 'Er', False, False)

    # fit
    pars_Er = list(ds[0].model.params.keys())
    res_Er = ds.fit_augmented(global_param_names=pars_Er)

    plot_results(ds)
    res_Er


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Er manifold, dose-dependent trapping
    """)


@app.cell(expand_output=True)
def _(ds, plot_results, prepare_simulate1D):

    prepare_simulate1D(ds, 'Er', True, False) # TODO fix some params - cannot fit properly

    # fit
    pars_Erd = list(ds[0].model.params.keys())
    res_Erd = ds.fit_augmented(global_param_names=pars_Erd)

    plot_results(ds)
    res_Erd


@app.cell
def _():
    # plot_results(ds_chosen)
    # for i_1, m in enumerate(models):
    #     if m.manifold == 'E':
    #         if m.dataset.isLPL:
    #             m.plot('dist-acum-e', 'decay-curve', 'dist-decay-e', nrows=1, show_data=True)
    #         else:
    #             m.plot('decay-curve-r', 'dist-decay-e', nrows=1, show_data=True, lin_x=True, T_x_axis=True)
    #     elif m.manifold == 'r':
    #         if m.dataset.isLPL:
    #             m.plot('dist-acum-r', 'decay-curve', 'dist-decay-r', nrows=1, show_data=True)
    #         else:
    #             m.plot('decay-curve-r', 'dist-decay-r', nrows=1, show_data=True, lin_x=True, T_x_axis=True)
    #     elif m.manifold == 'Er':
    #         if m.dataset.isLPL:
    #             m.plot('dist-acum-r', 'dist-acum-e', 'decay-curve-r', 'dist-decay-r', 'dist-decay-e', nrows=1, show_data=True)
    #         else:
    #             m.plot('decay-curve-r', 'dist-decay-r', 'dist-decay-e', nrows=1, show_data=True, lin_x=True, T_x_axis=True)
    return


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Fit with simple 2D model
    """)


@app.cell
def _(LPLModelSimple2D, WeightType, ds, np, plot_results):
    ds_chosen_1 = ds  #[idxs]
    models_1 = [LPLModelSimple2D(d, set_model=True) for d in ds_chosen_1]

    def post_simulate_factory_1(idx: int):

        def post_sim(instance):
            if idx == len(models_1) - 1:
                return  # for LPL dataset, set next TL dataset initial state to previous LPL_dataset last state
            if idx % 2 == 0:
                models_1[idx + 1].initial_state = models_1[idx].lpl_phase_solution[:, -1]
        return post_sim

    def temp_fun_fac_1(T: float):
        return lambda t: T
    for i_2, model_2 in enumerate(models_1):
        model_2.update_options(n_species=1, n_gaussians_trap_depth=1, n_gaussians_tunneling=1, n_E=40, n_r=40, E_max=1.4, E_min=0.01, r_min=1, r_max=35)
        model_2.fitter_kwds = dict(ftol=0.1, xtol=1e-01, gtol=1e-01, loss='linear', verbose=2, jac='1-point', x_scale='jac', max_nfev=100)  # model.simulation_method = 'semianalytical'  # 'ode' #  semianalytical
        model_2.post_simulate_callback = post_simulate_factory_1(i_2)
        TQ_coefs_1 = np.array([7.7182784e-22, -1.69255021e-18, 1.54876224e-15, -7.67867325e-13, 2.24112441e-10, -3.91214479e-08, 3.96033165e-06, -0.000219763672, 0.00567703368, 0.948457151])
        model_2.PLQY_fun = np.poly1d(TQ_coefs_1)
        model_2.P_irr_mW = 2  #post_simulate  #
        if model_2.dataset.isLPL:  # model.initial_state = None
            model_2.temp_fun = temp_fun_fac_1(model_2.dataset.start_T)  # even numbers are LPL, odd are TL curves after LPL ones
        else:
            model_2.temp_fun = np.polynomial.Polynomial.fit(model_2.dataset.times, model_2.dataset.tempA, deg=20)  # add thermal quenching
            # model_2.overall_weight = 10
        model_2.lambda_irr_nm = 375
        model_2.exposure_time_s = model_2.dataset.exposure_time_s
        model_2.weight_type = WeightType.LOG
        model_2.weighting_thresh = 1e-08
        model_2.params['log_rho_amp_E_0'].set(value=0.3, vary=True)
        model_2.params['rho_loc_E_0'].set(value=0.7, vary=True)  # TSL
        model_2.params['rho_scale_E_0'].set(value=0.3, vary=True)
        model_2.params['rho_skew_E_0'].set(value=0, vary=False)

        # model_2.params['log_rho_amp_E_1'].set(value=0.4, vary=True)
        # model_2.params['rho_loc_E_1'].set(value=0.5, vary=True)
        # model_2.params['rho_scale_E_1'].set(value=0.3, vary=True)  # E - manifold
        # model_2.params['rho_skew_E_1'].set(value=0, vary=False)

        model_2.params['log_rho_amp_r_0'].set(value=2, vary=True)
        model_2.params['rho_loc_r_0'].set(value=10, vary=True)
        model_2.params['rho_scale_r_0'].set(value=8, vary=True)
        model_2.params['rho_skew_r_0'].set(value=0, vary=False)

        model_2.params['log_s0'].set(value=13)
        model_2.params['log_amp_LPL'].set(value=-16, vary=False)
        model_2.params['phi_CS'].set(value=1, vary=False)
        model_2.simulate()

    plot_results(ds_chosen_1)  # r - manifold  # display(model.params)  # if model.dataset.isLPL:  #     model.plot("dist-acum-r", "dist-acum-e", "decay-curve", "dist-decay-r", "dist-decay-e", nrows=1, show_data=True)  # else:  #     model.plot("decay-curve-r", "dist-decay-r", "dist-decay-e", "dist-decay-2d", t_2D=1000, nrows=1, show_data=True, lin_x=True, T_x_axis=True, cmap='hot_r')
    return ds_chosen_1, model_2, models_1


@app.cell
def _(ds_chosen_1, model_2):
    pars = list(model_2.params.keys())
    # pars.remove('k_CT_rnr')
    # indexes = np.asarray(range((len(Ts)) * (len(exp_times) + 1)))
    # group_params_indexes = np.array_split(indexes, len(Ts))
    # ds_chosen.fit_augmented(global_param_names=pars, group_params={'k_CT_rnr': group_params_indexes})
    ds_chosen_1.fit_augmented(global_param_names=pars)
    # model_2.params


@app.cell
def _(ds_chosen_1, models_1, plot_results):
    plot_results(ds_chosen_1)
    for i_3, model_3 in enumerate(models_1):
        if model_3.dataset.isLPL:
            model_3.plot('dist-acum-r', 'dist-acum-e', 'decay-curve', 'dist-decay-r', 'dist-decay-e', nrows=1, show_data=True)
        else:
            model_3.plot('decay-curve-r', 'dist-decay-r', 'dist-decay-e', 'dist-decay-2d', t_2D=5, nrows=1, show_data=True, lin_x=True, T_x_axis=True, cmap='hot_r')


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
