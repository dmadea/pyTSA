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


    return glob, mo, mpl, np, path, pd, plt, re


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 1% mMTDATA in PPT (thin sample 20261203)

    Analysis of thermal quenching. The sample was first discharged by heating it to 500K and then from 12K, it was irradiated with 375 nm laser for 50ms (4mW) and spectra were recorded (cca 8 s exposure time). So all of the emission was recorded on one flash, including longer-lived phosphorescence at lower T (<100K). This was recorded every 5 K during temperature ramp. Then, spectra were plotted, integrated and integrated curve was fitted with a polynomial to use it for PLQY (thermal quenching) for fitting.
    """)


@app.cell
def _(glob, mpl, np, path, pd, plt, re):
    _dirpath = '/Users/dominik/Library/CloudStorage/OneDrive-OIST/Projects/LPL model and chemiluminiescence project/LPL-PSL-TL/20261203/1% mMTDATA in PPT thin sample - daiso clips/PLTempDep_4mW_50ms/'
    # files as 001_PL_10.417K_exposure_8000ms.csv … one spectrum per file
    file_pattern = re.compile('PL_([0-9.]+)K_exposure_')
    # '%matplotlib inline' command supported automatically in marimo
    _wl1, _wl2 = (400, 800)
    min_integral = 20000.0
    files = sorted(glob(path.join(_dirpath, '*_PL_*_exposure_*.csv')))
    _spectra, Ts = ([], [])  # drop empty / mistimed spectra (raw counts; ~1e6 typical)
    _wavelengths = None
    for _f in files:
        _match = file_pattern.search(path.basename(_f))
        if _match is None:
            continue
        _df = pd.read_csv(_f, index_col=0)
        _wavelengths = _df.index.to_numpy(dtype=float)
        _spectra.append(_df.to_numpy(dtype=float).ravel())
        Ts.append(float(_match.group(1)))
    Ts = np.asarray(Ts)
    _spectra = np.asarray(_spectra)
    _band = (_wavelengths >= _wl1) & (_wavelengths <= _wl2)
    integrated = np.trapezoid(_spectra[:, _band], _wavelengths[_band], axis=1)
    keep = integrated >= min_integral
    Ts, _spectra, integrated = (Ts[keep], _spectra[keep], integrated[keep])
    _fig, (_ax_spec, _ax_norm, _ax_int) = plt.subplots(1, 3, figsize=(16, 4))
    _cmap = plt.get_cmap('cet_rainbow4')
    _norm = mpl.colors.Normalize(vmin=Ts.min(), vmax=Ts.max())
    for _i, (_T, _spec) in enumerate(zip(Ts, _spectra)):
        _color = _cmap(_norm(_T))
        if _i % 5 == 0:
            _ax_spec.plot(_wavelengths, _spec, color=_color, lw=0.8)
            _ax_norm.plot(_wavelengths, _spec / _spec.max(), color=_color, lw=1)
    _sm = mpl.cm.ScalarMappable(norm=_norm, cmap=_cmap)
    _sm.set_array([])
    _cbar = _fig.colorbar(_sm, ax=_ax_spec, fraction=0.046, pad=0.04)
    _cbar.set_label('Temperature (K)')
    _ax_int.plot(Ts, integrated, color='C0')
    _ax_spec.set_title(path.basename(_dirpath))
    _ax_spec.set_ylabel('Intensity (counts)')
    _ax_norm.set_ylabel('Normalized intensity')
    _ax_int.set_ylabel(f'Integrated counts ({_wl1}–{_wl2} nm)')
    _ax_spec.set_xlabel('Wavelength (nm)')
    _ax_norm.set_xlabel('Wavelength (nm)')
    _ax_int.set_xlabel('Temperature (K)')
    _fig.tight_layout()
    plt.show()
    return Ts, integrated


@app.cell
def _(Ts, integrated, np, plt):
    integrated_1 = integrated / integrated.max()
    mask = np.ones_like(integrated_1, dtype=bool)
    mask[[5, 8, 15]] = False
    Im = integrated_1[mask]
    Tsm = Ts[mask]
    _degree = 9
    _coeffs = np.polyfit(Tsm, Im, _degree)
    _poly = np.poly1d(_coeffs)
    plt.plot(Tsm, Im, 'o', label='Data')
    plt.plot(Tsm, _poly(Tsm), '-', label=f'Polyfit (deg {_degree})')
    plt.xlabel('Temperature (K)')
    plt.ylabel('Integrated counts')
    plt.legend()
    plt.show()
    _coeffs


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
