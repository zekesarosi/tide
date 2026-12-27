"""What NOAA's tide table gets wrong at San Francisco, refitted from the gauge.

The published constants are years old, so the residual keeps a tidal part (M2 about 1.3 cm). At each month
start the residual's faster-than-2-days part is fitted with 22 constituents over the trailing 1 and 3 years.
A forecast uses the fit of its issue month, so nothing after the issue time is needed.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from features import LEADS

PERIODS_H = np.array([
    12.4206012, 12.0, 12.65834751, 11.96723606, 23.93447213, 25.81933871, 24.06588766, 26.868350, 24.0, 6.210300601,
    6.103339275, 6.269173724, 4.140200401, 12.19162085, 12.62600509, 12.8717576, 8.177140247, 8.280400802,
    12.90537297, 22.30608083, 24.83248, 12.22177])
W = 2 * np.pi / PERIODS_H


def basis(t) -> np.ndarray:
    a = np.asarray(t, float)[..., None] * W
    return np.concatenate([np.cos(a), np.sin(a)], -1)


class TideRefit:
    """r: hourly residual on `index`, which may start years before the table forecasts are made on (`table_start`)."""

    YEARS = (1, 3)

    def __init__(self, r: np.ndarray, index: pd.DatetimeIndex, table_start=None, since=None):
        self.offset = 0 if table_start is None else int((pd.Timestamp(table_start) - index[0]) / pd.Timedelta(hours=1))
        self.months = np.flatnonzero((index.day == 1) & (index.hour == 0))
        if since is not None:               # only the fits that are needed
            self.months = self.months[max(np.searchsorted(index[self.months], pd.Timestamp(since), "right") - 1, 0):]
        lp = pd.Series(r).rolling(49, center=True, min_periods=24).mean().to_numpy()
        x = r - lp
        self.coef = {y: np.zeros((len(self.months), 2 * len(W))) for y in self.YEARS}
        for y in self.YEARS:
            for k, m in enumerate(self.months):
                s = np.arange(max(0, m - int(y * 8766)), max(m - 24, 0))   # the centred mean reaches 24 h ahead
                s = s[np.isfinite(x[s])]
                if len(s) >= 4000:
                    B = basis(s)
                    self.coef[y][k] = np.linalg.solve(B.T @ B + np.eye(B.shape[1]) * 200, B.T @ x[s])

    def month(self, t):
        return np.maximum(np.searchsorted(self.months, t, "right") - 1, 0)

    def ahead(self, idx, years):
        """[n, H]: the tide table's error at each lead, by the fit of the issue's month."""
        t = np.asarray(idx) + self.offset
        return np.einsum("ijk,ik->ij", basis(t[:, None] + LEADS), self.coef[years][self.month(t)])

    def at(self, idx, years, issue=None):
        """Its value at hours idx, by the fit of each hour's own month (or of `issue`'s)."""
        t = np.asarray(idx) + self.offset
        m = self.month(t if issue is None else np.asarray(issue) + self.offset)
        return np.einsum("ij,ij->i", basis(t), self.coef[years][m])

    def features(self, idx):
        """[n, H, 4] for the ridge, in units of 2 cm: at the lead and over the last 3 h, for each window."""
        out = []
        for y in self.YEARS:
            f = self.ahead(idx, y)
            now = np.mean([self.at(idx - d, y, idx) for d in range(3)], 0)
            out += [f, np.broadcast_to(now[:, None], f.shape)]
        return np.stack(out, -1) / 0.02
