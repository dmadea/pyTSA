import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full")


@app.cell
def _():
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

    if sys.platform == 'win32':
        sys.path.append(os.path.abspath(r'C:\Users\domin\Documents\Python + JS\Lab-Sequencer'))  # append library path to 
    elif sys.platform == 'darwin':
        sys.path.append(os.path.abspath('/Users/dominik/Documents/Programming/Lab-Sequencer'))  # append library path to 

    from labsequencer import automerge_calculate, automerge, log_bin_reduction_average, fi

    def format_time_label(t: float) -> str:
        """Converts a time in seconds to a human-readable string with proper units."""
        if t < 1e-6:
            return f"{t * 1e9:.0f} ns"
        elif t < 1e-3:
            return f"{t * 1e6:.0f} \u00b5s"
        elif t < 1.0:
            return f"{t * 1e3:.0f} ms"
        else:
            return f"{t:.1f} s"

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

    def make_more_gray(rgba, factor=0.5):
        """Blends an RGB color (0-255) toward gray.

        factor: 0.0 leaves the color unchanged, 1.0 makes it fully gray.
        """
        r, g, b, a = rgba

        # Calculate the grayscale intensity using standard luma weights
        gray = float(0.299 * r + 0.587 * g + 0.114 * b)

        # Blend original channel with the gray value based on the factor
        new_r = float(r + (gray - r) * factor)
        new_g = float(g + (gray - g) * factor)
        new_b = float(b + (gray - b) * factor)

        return (new_r, new_g, new_b, a)

    return format_time_label, log_bin_reduction_average, mo, np, path, pd, plt


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 1% mMTDATA in PPT LPLs and TLs (20261203), thin sample

    The sandwitched-sample was prepared by putting a mixture 1% mMTDATA in PPT to a quartz plate (30 x 20 mm) , then mixing a bit and puting another plate on top and squeazing, making a thin later of the mixture. Then it was placed into a cold head with 2 clips so all quartz surface is placed on the metal gold-plated copper head. Then closed and vacuum established. From the 45 degree size, a 375 laser was attached through a window. The laser has a 400 short pass filter and a diffuser so it iluminates basically all sample surface. The laser energy for this experiment was set to 2mW and various exposure times were used: [1e-4, 1e-3, 1e-2, 1e-1, 1] s. From the front side of the sample through another window, there a is colimating lens, then a shutter, OD filter, then 400-750 nm band pass filter and then another focusing lens and PMT module which was cooled to 18 degrees C.

    The measurement was done as follows: First, sample was heated to 500K and kept there for some while to remove all stored charges. Then the run was started. The sample was set to [12, 100, 200, 300] K starting temperature and blank TL measurement was recorded: just TL run (no excitation). Then again cooled to starting temp and the exposure time as mentioned before were used, then LPL (isothermal luminecence) was measured for 2 hours as long the signal was above the threshold. Then TL run to 500K was recorded (5K/min ramp). The whole measurement took about 6 days. First, 200K measurement was done to check if everything was working. From the analysis if the data and then sample after the expperiment, it looks like part of the film crystallized, so maybe the sample may not behave the same way all the runs as the phase may have been changing.
    """)


@app.cell
def _(format_time_label, log_bin_reduction_average, np, path, pd, plt):
    dirpath = '/Users/dominik/Library/CloudStorage/OneDrive-OIST/Projects/LPL model and chemiluminiescence project/LPL-PSL-TL/20261203/1% mMTDATA in PPT thin sample - daiso clips/LPLTLs 2mW/'
    Ts = [12, 100, 200, 300]
    exp_times = [0.0001, 0.001, 0.01, 0.1, 1]
    _fig, _axes = plt.subplots(2, 4, figsize=(22, 10))
    _axes = _axes.ravel()
    _lpl_axes, axes_TL = (_axes[:len(Ts)], _axes[len(Ts):])
    for _ax in _lpl_axes[1:]:
        _ax.sharey(_lpl_axes[0])
    for _ax in axes_TL[1:]:
        _ax.sharey(axes_TL[0])
    _log_resample = True
    _cmap_exp = plt.get_cmap('cet_rainbow4', len(exp_times))
    cmap_T = plt.get_cmap('cet_rainbow4', len(Ts))
    window_length = 20
    displayed = {'lpl': {}, 'tl': {}}
    for _i, (_T, _ax, _ax_TL) in enumerate(zip(Ts, _lpl_axes, axes_TL)):
        _folder_LPL = path.join(dirpath, f'LPLs_T={_T:.1f}K')
        folder_TL_blank = path.join(dirpath, f'Blank_TL_T={_T:.1f}K')
        _df_TL = pd.read_csv(path.join(folder_TL_blank, 'merged_data.csv'))
        _df_TL = _df_TL[_df_TL.iloc[:, 1] >= 0]
        TTL_blank = _df_TL.iloc[:, 2].to_numpy()
        yTL_blank = _df_TL.iloc[:, 1].to_numpy().copy()
        coef = -2e-08 if _T == 200 else 0
        yTL_blank = yTL_blank + coef
        y_shown = yTL_blank
        if window_length > 1:
            y_shown = np.convolve(y_shown, np.ones(window_length), mode='same') / window_length
        for _j, _exp_time in enumerate(exp_times):
            _folder_exp = path.join(_folder_LPL, f'{_j + 1:02d}_exp_time={_exp_time:g}s')
            _df = pd.read_csv(path.join(_folder_exp, 'merged_data.csv'))
            _df = _df[_df >= 0]
            if _log_resample:
                _df = log_bin_reduction_average(_df, points_per_decade=150)
            _x = _df.iloc[:, 0].to_numpy()
            _y = _df.iloc[:, 1].to_numpy()
            displayed['lpl'][_T, _exp_time] = {'t': _x, 'I': _y}
            _ax.plot(_x, _y, label=f'$t_{{exp}}$ = {format_time_label(_exp_time)}', lw=1, color=_cmap_exp(_j))
            _folder_TL = path.join(dirpath, f'TL_T={_T:.1f}K_exp_time={_exp_time:g}s')
            _df_TL = pd.read_csv(path.join(_folder_TL, 'merged_data.csv'))
            _df_TL = _df_TL[_df_TL.iloc[:, 1] >= 0]
            _TTL = _df_TL.iloc[:, 2].to_numpy()
            _yTL = _df_TL.iloc[:, 1].to_numpy()
            y_blank_interp = np.interp(_TTL, TTL_blank, yTL_blank)
            y_shown = _yTL - y_blank_interp
            if window_length > 1:
                y_shown = np.convolve(y_shown, np.ones(window_length), mode='same') / window_length
            TTL_disp = _TTL[20:-600]
            y_disp = y_shown[20:-600]
            displayed['tl'][_T, _exp_time] = {'T': TTL_disp, 'I': y_disp}
            _ax_TL.plot(TTL_disp, y_disp, label=f'$t_{{exp}}$ = {format_time_label(_exp_time)}', lw=1, color=_cmap_exp(_j))
        _ax.set_title(f'LPL at T = {_T} K')
        _ax.set_xscale('log')
        _ax.set_yscale('log')
        _ax.set_xlabel('Time (s)')
        _ax.set_ylabel('Intensity (a.u.)')
        _ax.legend(frameon=False, loc='best', fontsize=8)
        _ax_TL.set_title('TL')
        _ax_TL.set_yscale('log')
        _ax_TL.set_xlabel('Temperature (K)')
        _ax_TL.set_ylabel('Intensity (a.u.)')
        _ax_TL.set_ylim(2e-09, 0.0005)
        _ax_TL.legend(frameon=False, loc='best')
    _fig.tight_layout()
    plt.show()
    return Ts, cmap_T, displayed, exp_times


@app.cell
def _(Ts, cmap_T, displayed, exp_times, format_time_label, plt):
    _fig, _axes = plt.subplots(2, 3, figsize=(14, 8), sharey=True)
    _axes = _axes.ravel()
    for _ax, _exp_time in zip(_axes, exp_times):
        for _i, _T in enumerate(Ts):
            _d = displayed['tl'][_T, _exp_time]
            _ax.plot(_d['T'], _d['I'], label=f'T = {_T} K', lw=1, color=cmap_T(_i))
        _ax.set_title(f'TL, $t_{{exp}}$ = {format_time_label(_exp_time)}')
        _ax.set_yscale('log')
        _ax.set_xlabel('Temperature (K)')
        _ax.set_ylabel('Intensity (a.u.)')
        _ax.set_ylim(2e-09, 0.0005)
        _ax.legend(frameon=False, loc='best', fontsize=8)
    for _ax in _axes[len(exp_times):]:
        _ax.set_visible(False)
    _fig.tight_layout()
    plt.show()


@app.cell
def _(Ts, displayed, exp_times, np, plt):
    _t_int_start, _t_int_end = (10, 7200)
    _n_fit = 4
    _exp_fit = np.array(exp_times[:_n_fit])
    _exp_line = np.logspace(np.log10(min(exp_times)), np.log10(max(exp_times)), 100)
    cmap_T_1 = plt.get_cmap('cet_rainbow4', len(Ts))
    lpl_results = []
    for _T in Ts:
        for _exp_time in exp_times:
            _d = displayed['lpl'][_T, _exp_time]
            _t, _y = (_d['t'], _d['I'])
            _m = (_t >= _t_int_start) & (_t <= _t_int_end) & np.isfinite(_y)
            _integral = np.trapezoid(np.clip(_y[_m], 0, None), _t[_m]) if _m.sum() > 1 else np.nan
            lpl_results.append((_T, _exp_time, _integral))
    lpl_results = np.array(lpl_results)
    tl_results = []
    for _T in Ts:
        for _exp_time in exp_times:
            _d = displayed['tl'][_T, _exp_time]
            _T_axis, _y = (_d['T'], _d['I'])
            _m = np.isfinite(_T_axis) & np.isfinite(_y)
            _integral = np.trapezoid(np.clip(_y, 0, None), _T_axis)
            tl_results.append((_T, _exp_time, _integral))
    tl_results = np.array(tl_results)

    def plot_integral_row(axes_row, results, ylabel):
        ax_pts, ax_fit = axes_row
        fits = {}
        for i, T in enumerate(Ts):
            sel = (results[:, 0] == T) & np.isfinite(results[:, 2])
            color = cmap_T_1(i)
            ax_pts.plot(results[sel, 1], results[sel, 2], 'o-', color=color, ms=4, lw=1, label=f'T = {T} K')
            fit_sel = sel & np.isin(results[:, 1], _exp_fit) & (results[:, 2] > 0)
            slope, intercept = np.polyfit(np.log10(results[fit_sel, 1]), np.log10(results[fit_sel, 2]), 1)
            fits[T] = (slope, intercept)
            ax_fit.scatter(results[sel, 1], results[sel, 2], color=color, s=15, label=f'T = {T} K, slope = {slope:.2f}, intercept = {intercept:.2f}')
            ax_fit.plot(_exp_line, 10 ** (intercept + slope * np.log10(_exp_line)), color=color, lw=0.8, ls='--')
        ylim = (0.5 * np.nanmin(results[:, 2]), 2 * np.nanmax(results[:, 2]))
        for ax in axes_row:
            ax.set_xscale('log')
            ax.set_yscale('log')
            ax.set_ylim(*ylim)
            ax.set_xlabel('Exposure time (s)')
            ax.set_ylabel(ylabel)
            ax.legend(frameon=False, loc='best', fontsize=8)
        return fits
    _fig, _axes = plt.subplots(2, 2, figsize=(11, 10))
    plot_integral_row(_axes[0], lpl_results, f'Integrated LPL {_t_int_start}–{_t_int_end} s (a.u. · s)')
    _axes[0, 0].set_title('LPL integrals')
    _axes[0, 1].set_title('LPL log–log fits')
    plot_integral_row(_axes[1], tl_results, 'Integrated TL (a.u. · K)')
    _axes[1, 0].set_title('TL integrals')
    _axes[1, 1].set_title('TL log–log fits')
    _fig.tight_layout()
    plt.show()


@app.cell
def _(displayed, exp_times, np, plt):
    # TL integrals in selected T windows for 12 K and 100 K runs
    window_sets = [{'T_run': 12, 'windows': [(100, 200), (300, 400)], 'title': 'TL integrals, T$_\\mathrm{run}$ = 12 K'}, {'T_run': 100, 'windows': [(150, 250), (350, 450)], 'title': 'TL integrals, T$_\\mathrm{run}$ = 100 K'}]
    _n_fit = 4
    _exp_fit = np.array(exp_times[:_n_fit])
    _exp_line = np.logspace(np.log10(min(exp_times)), np.log10(max(exp_times)), 100)
    cmap_win = plt.get_cmap('cet_rainbow4', 2)
    _fig, _axes = plt.subplots(1, 2, figsize=(10, 5))
    for _ax, cfg in zip(_axes, window_sets):
        T_run = cfg['T_run']
        for iw, (T_lo, T_hi) in enumerate(cfg['windows']):
            integrals = []
            for _exp_time in exp_times:
                _d = displayed['tl'][T_run, _exp_time]
                _T_axis, _y = (_d['T'], _d['I'])
                _m = (_T_axis >= T_lo) & (_T_axis <= T_hi) & np.isfinite(_T_axis) & np.isfinite(_y)
                integ = np.trapezoid(np.clip(_y[_m], 0, None), _T_axis[_m]) if _m.sum() > 1 else np.nan
                integrals.append(integ)
            integrals = np.asarray(integrals)
            _color = cmap_win(iw)
            label_win = f'{T_lo}–{T_hi} K'
            _ax.scatter(exp_times, integrals, color=_color, s=25, zorder=3, label=label_win)
            fit_m = np.isin(exp_times, _exp_fit) & np.isfinite(integrals) & (integrals > 0)
            _slope, _intercept = np.polyfit(np.log10(np.asarray(exp_times)[fit_m]), np.log10(integrals[fit_m]), 1)
            _ax.plot(_exp_line, 10 ** (_intercept + _slope * np.log10(_exp_line)), color=_color, lw=0.9, ls='--', label=f'{label_win}, slope = {_slope:.2f}')
        _ax.set_xscale('log')
        _ax.set_yscale('log')
        _ax.set_xlabel('Exposure time (s)')
        _ax.set_ylabel('Integrated TL (a.u. · K)')
        _ax.set_title(cfg['title'])
        _ax.legend(frameon=False, loc='best', fontsize=8)
    _fig.tight_layout()
    plt.show()


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
