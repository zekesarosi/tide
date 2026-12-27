"""SurgeFormer v3 (deep3.py) in plain numpy, so the live feed needs no PyTorch: its inputs, and inference."""
from __future__ import annotations

import math

import numpy as np

from features import H, LEADS, rolling_mean, target_series
from ml_data import MET_CH, STATIONS, met_matrix, slow_channels, station_residuals, tide_channels

PATCH, PAST = 3, 72


def _gelu(x):
    # erf by Abramowitz & Stegun 7.1.26 (error < 1.5e-7), which is float32 precision here
    z = np.abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    e = 1 - t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * np.exp(-z * z)
    return x * 0.5 * (1 + np.sign(x) * e)


def _softplus(x):
    return np.logaddexp(0, x)


def _norm(x, w, b):
    m = x.mean(-1, keepdims=True)
    return (x - m) / np.sqrt(((x - m) ** 2).mean(-1, keepdims=True) + 1e-5) * w + b


class Former:
    """w: the model's state_dict as numpy arrays."""

    def __init__(self, w: dict, heads: int = 4):
        self.w = {k: np.asarray(v, np.float32) for k, v in w.items()}
        self.heads = heads
        self.layers = 1 + max(int(k.split(".")[2]) for k in w if k.startswith("enc.layers."))

    def _lin(self, name, x):
        return x @ self.w[name + ".weight"].T + self.w[name + ".bias"]

    def __call__(self, past, fut, static):
        """past [n, 72, cp], fut [n, 168, cf], static [n, cs] -> quantiles [n, 168, 9] (scaled)."""
        w, n = self.w, len(past)
        past, fut, static = (np.asarray(a, np.float32) for a in (past, fut, static))
        st = self._lin("static_in.2", _gelu(self._lin("static_in.0", static)))
        x = np.concatenate([self._lin("past_in", past.reshape(n, PAST // PATCH, -1)),
                            self._lin("fut_in", fut.reshape(n, fut.shape[1] // PATCH, -1))], 1) + w["pos"] + st[:, None]
        T, d = x.shape[1:]
        split = lambda a: a.reshape(n, T, self.heads, d // self.heads).transpose(0, 2, 1, 3)
        for i in range(self.layers):
            p = f"enc.layers.{i}."
            z = _norm(x, w[p + "norm1.weight"], w[p + "norm1.bias"])
            q, k, v = (split(a) for a in np.split(self._lin3(p, z), 3, -1))
            a = q @ k.transpose(0, 1, 3, 2) / math.sqrt(d // self.heads)
            a = np.exp(a - a.max(-1, keepdims=True))
            a /= a.sum(-1, keepdims=True)
            x = x + self._lin(p + "self_attn.out_proj", (a @ v).transpose(0, 2, 1, 3).reshape(n, T, d))
            z = _norm(x, w[p + "norm2.weight"], w[p + "norm2.bias"])
            x = x + self._lin(p + "linear2", _gelu(self._lin(p + "linear1", z)))
        o = self._lin("head", _norm(x[:, PAST // PATCH:], w["norm.weight"], w["norm.bias"])).reshape(n, fut.shape[1], -1)
        mid = o.shape[-1] // 2
        med = o[..., mid:mid + 1]
        if "skip.weight" in w:
            med = med + self._lin("skip", past[:, -24:, 0])[..., None]
        up = np.cumsum(_softplus(o[..., mid + 1:]), -1)
        dn = np.cumsum(_softplus(o[..., :mid][..., ::-1]), -1)[..., ::-1]
        return np.concatenate([med - dn, med, med + up], -1)

    def _lin3(self, p, z):
        return z @ self.w[p + "self_attn.in_proj_weight"].T + self.w[p + "self_attn.in_proj_bias"]


SF = STATIONS.index("9414290")
SCALE = 0.1     # target units (m)


def raw_inputs(df, refit) -> dict[str, np.ndarray]:
    """Hourly inputs before standardising. Gauges are relative to their trailing 90-day mean, so the rising sea and
    El Nino don't take the model out of the range it learned; San Francisco also loses the tide table's error."""
    n = len(df)
    R, r = station_residuals(df), target_series(df)
    tid = refit.at(np.arange(n), 3)
    slow = np.column_stack([rolling_mean(R[:, k], 2160, .3) for k in range(R.shape[1])])
    R = R - slow
    R[:, SF] -= tid
    r90, base, s = slow[:, SF], rolling_mean(r - tid, 3, .3), slow_channels(df)
    static = np.column_stack([base - r90, s["r7"] - r90, s["r30"] - r90, s["logq"], s["dlogq7"], s["doy_s"], s["doy_c"]])
    return {"gauges": R, "met": met_matrix(df), "tide": tide_channels(df), "static": static, "base": base}


class FormerModel:
    """The ensemble in feed/former_sf.npz: predict() gives the median residual (m) for issue hours."""

    def __init__(self, path):
        z = np.load(path)
        self.norm = {k: (z[f"mu_{k}"], z[f"sd_{k}"]) for k in ("gauges", "met", "tide", "static")}
        self.nets = [Former({k.split("/", 1)[1]: z[k] for k in z.files if k.startswith(f"s{i}/")}) for i in range(int(z["seeds"]))]

    def predict(self, df, refit, idx, fut, chunk=100):
        x = raw_inputs(df, refit)
        z = {k: np.nan_to_num((x[k] - mu) / sd) for k, (mu, sd) in self.norm.items()}
        past = np.column_stack([z["gauges"], np.isfinite(x["gauges"]), z["met"], z["tide"]])
        base = np.nan_to_num(x["base"])
        out = np.empty((len(idx), H))
        for s in range(0, len(idx), chunk):
            i = np.asarray(idx[s:s + chunk])
            f = np.concatenate([np.nan_to_num((fut[s:s + chunk] - self.norm["met"][0]) / self.norm["met"][1]),
                                z["tide"][i[:, None] + LEADS]], -1)
            p = past[i[:, None] + np.arange(-PAST + 1, 1)]
            q = np.mean([net(p, f, z["static"][i]) for net in self.nets], 0)
            out[s:s + chunk] = q[..., q.shape[-1] // 2] * SCALE + refit.ahead(i, 3) + base[i][:, None]
        return out
