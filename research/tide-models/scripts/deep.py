"""Sequence model for the SF residual at leads 1..168 h ("SurgeFormer").

Tokens: 72 past hours (residuals at 20 gauges + availability masks, ERA5 met at 7
points, SF tide) and 168 future hours (met forcing + tide). A transformer
encoder attends over all 240 tokens; each future token emits 9 monotone
quantiles of y(t+h) - r3(t). Static context (30/90-day mean residual, river
flow, ONI, season) is added to every token. Trained with pinball loss; a deep
ensemble of seeds gives the members for spaghetti plots.

--aug adds a randomly drawn real GFS-minus-ERA5 error trajectory to the future
forcing of each training sample, so the model learns how far to trust it.

    python scripts/deep.py [fold] [--aug] [--seeds N] [--epochs E]
"""
from __future__ import annotations

import argparse
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from common import MODELS
from features import NWP_SOURCES, FOLDS, H, hour_index, LEADS, QUANTILES, issue_times, load, rolling_mean, save_forecast, target_series
from ml_data import (MET_CH, POINTS, error_library, future_met, gfs_issue_times, met_matrix, slow_channels,
                     station_residuals, tide_channels)

PAST = 72
SCALE = 0.1  # target units (m)
DEV = torch.device("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")


def standardize(x, rows):
    mu = np.nanmean(x[rows], 0)
    sd = np.nanstd(x[rows], 0)
    sd[~np.isfinite(sd) | (sd < 1e-6)] = 1
    return mu, sd


class Data:
    def __init__(self, df, fold, no_future_met=False, sf_only=False):
        self.df = df
        r = target_series(df)
        self.r = r
        self.r3 = rolling_mean(r, 3, 0.3)
        tr0, tr1 = hour_index(df, list(fold.train))
        rows = np.arange(tr0, tr1)
        R = station_residuals(df)
        if sf_only:  # ablation: only the San Francisco gauge
            from ml_data import STATIONS
            R[:, [k for k, c in enumerate(STATIONS) if c != "9414290"]] = np.nan
        mask = (~np.isnan(R)).astype(np.float32)
        mu, sd = standardize(R, rows)
        Rz = np.nan_to_num((R - mu) / sd)
        self.met = met_matrix(df)
        self.met_mu, self.met_sd = standardize(self.met, rows)
        metz = np.nan_to_num((self.met - self.met_mu) / self.met_sd)
        tide = tide_channels(df)
        self.tide_mu, self.tide_sd = standardize(tide, rows)
        tidez = np.nan_to_num((tide - self.tide_mu) / self.tide_sd)
        slow = slow_channels(df)
        S = np.column_stack([self.r3, slow["r7"], slow["r30"], slow["r90"], slow["logq"], slow["dlogq7"], slow["oni"],
                             slow["doy_s"], slow["doy_c"]])
        smu, ssd = standardize(S, rows)
        Sz = np.nan_to_num((S - smu) / ssd)
        f32 = lambda a: torch.tensor(np.asarray(a, np.float32), device=DEV)
        self.past = f32(np.column_stack([Rz, mask, metz, tidez]))
        self.tidez = f32(tidez)
        self.metz = f32(metz)
        self.static = f32(Sz)
        self.y = f32(np.nan_to_num(r, nan=np.nan))
        self.r3t = f32(np.nan_to_num(self.r3))
        self.met_mu_t, self.met_sd_t = f32(self.met_mu), f32(self.met_sd)
        self.cp, self.cf, self.cs = self.past.shape[1], len(MET_CH) + tidez.shape[1], Sz.shape[1]
        self.lib = None
        self.no_future_met = no_future_met

    def set_library(self, lib):
        self.lib = torch.tensor(lib.astype(np.float32), device=DEV)

    def perturb(self, fut_raw, idx_lib, scale):
        """fut_raw [B, H, MET] raw units; add library p/u/v errors and recompute stress."""
        err = self.lib[idx_lib]
        out = fut_raw.clone()
        for k in range(len(POINTS)):
            p = fut_raw[..., k * 5] + scale * err[..., k * 3]
            u = fut_raw[..., k * 5 + 1] + scale * err[..., k * 3 + 1]
            v = fut_raw[..., k * 5 + 2] + scale * err[..., k * 3 + 2]
            s = torch.sqrt(u * u + v * v)
            out[..., k * 5], out[..., k * 5 + 1], out[..., k * 5 + 2] = p, u, v
            out[..., k * 5 + 3], out[..., k * 5 + 4] = s * u, s * v
        return out

    def batch(self, idx, fut_raw=None, aug=False, gen=None):
        """idx: LongTensor [B] of issue hours. fut_raw: optional [B, H, MET] raw forcing (gfs)."""
        ar_p = torch.arange(-PAST + 1, 1, device=DEV)
        ar_f = torch.arange(1, H + 1, device=DEV)
        past = self.past[idx[:, None] + ar_p]
        fi = idx[:, None] + ar_f
        if fut_raw is None and not aug:
            metf = self.metz[fi]
        else:
            if fut_raw is None:
                fut_raw = self.metz[fi] * self.met_sd_t + self.met_mu_t
            if aug:
                B = len(idx)
                li = torch.randint(len(self.lib), (B,), device=DEV, generator=gen)
                sc = torch.rand((B, 1), device=DEV, generator=gen) + 0.5
                fut_raw = self.perturb(fut_raw, li, sc)
            metf = torch.nan_to_num((fut_raw - self.met_mu_t) / self.met_sd_t)
        if self.no_future_met:  # ablation: no weather forecast at all
            metf = torch.zeros_like(metf)
        fut = torch.cat([metf, self.tidez[fi]], -1)
        st = self.static[idx]
        y = self.y[fi]
        return past, fut, st, (y - self.r3t[idx][:, None]) / SCALE


class SurgeFormer(nn.Module):
    """Transformer over 3-hour patches: 24 past tokens + 56 future tokens."""

    def __init__(self, cp, cf, cs, d=128, layers=4, heads=4, nq=len(QUANTILES), dropout=0.1, patch=3, skip=False):
        super().__init__()
        # v2: linear skip from the last 24 h of the SF residual (past channel 0) to every lead.
        self.skip = nn.Linear(24, H) if skip else None
        if skip:
            nn.init.zeros_(self.skip.weight)
            nn.init.zeros_(self.skip.bias)
        self.patch = patch
        self.np_, self.nf = PAST // patch, H // patch
        self.past_in = nn.Linear(cp * patch, d)
        self.fut_in = nn.Linear(cf * patch, d)
        self.static_in = nn.Sequential(nn.Linear(cs, d), nn.GELU(), nn.Linear(d, d))
        self.pos = nn.Parameter(torch.randn(self.np_ + self.nf, d) * 0.02)
        layer = nn.TransformerEncoderLayer(d, heads, 4 * d, dropout, activation="gelu", batch_first=True, norm_first=True)
        self.enc = nn.TransformerEncoder(layer, layers, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(d)
        self.head = nn.Linear(d, nq * patch)
        self.nq = nq
        self.mid = nq // 2

    def forward(self, past, fut, st):
        B = past.shape[0]
        p = self.past_in(past.reshape(B, self.np_, -1))
        f = self.fut_in(fut.reshape(B, self.nf, -1))
        x = torch.cat([p, f], 1) + self.pos + self.static_in(st)[:, None]
        x = self.enc(x)
        o = self.head(self.norm(x[:, self.np_:])).reshape(B, H, self.nq)
        # Monotone quantiles: median plus cumulative positive gaps either side.
        med = o[..., self.mid:self.mid + 1]
        if self.skip is not None:
            med = med + self.skip(past[:, -24:, 0])[..., None]
        up = torch.cumsum(F.softplus(o[..., self.mid + 1:]), -1)
        dn = torch.cumsum(F.softplus(o[..., :self.mid].flip(-1)), -1).flip(-1)
        return torch.cat([med - dn, med, med + up], -1)


QT = torch.tensor(QUANTILES, dtype=torch.float32, device=DEV)


def pinball(pred, y, lead_w=None):
    m = ~torch.isnan(y)
    yy = torch.nan_to_num(y)[..., None]
    e = yy - pred
    l = torch.maximum(QT * e, (QT - 1) * e).mean(-1)
    if lead_w is not None:  # v2: normalise each lead by its typical error so short leads count
        l = l * lead_w
    return (l * m).sum() / m.sum().clamp(min=1)


def lead_weights(data, tr_idx):
    """1 / (persistence RMSE by lead) on the training block, normalised to mean 1."""
    r, r3 = data.r, data.r3
    Y = r[tr_idx[:, None] + LEADS[None, :]] - r3[tr_idx][:, None]
    s = np.sqrt(np.nanmean(Y ** 2, 0))
    w = 1 / s
    return torch.tensor((w / w.mean()).astype(np.float32), device=DEV)


def train_one(data, tr_idx, va_idx, seed, epochs, aug, bs=1024, lr=1e-3, dropout=0.2, wd=0.05, static_drop=0.3, v2=False):
    torch.manual_seed(seed)
    gen = torch.Generator(device=DEV)
    gen.manual_seed(seed)
    model = SurgeFormer(data.cp, data.cf, data.cs, dropout=dropout, skip=v2).to(DEV)
    lw = lead_weights(data, tr_idx) if v2 else None
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=wd)
    steps = epochs * math.ceil(len(tr_idx) / bs)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps, pct_start=0.1)
    tr = torch.tensor(tr_idx, device=DEV)
    best, best_state = np.inf, None
    for ep in range(epochs):
        model.train()
        t0 = time.time()
        perm = tr[torch.randperm(len(tr), device=DEV, generator=gen)]
        tot, nb = 0.0, 0
        for s in range(0, len(perm), bs):
            past, fut, st, y = data.batch(perm[s:s + bs], aug=aug, gen=gen)
            if static_drop > 0:  # hide the slow context sometimes, so the model can't key on "which year"
                keep = (torch.rand((len(st), 1), device=DEV, generator=gen) > static_drop).float()
                st = st * keep
            loss = pinball(model(past, fut, st), y, lw)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            tot += loss.item()
            nb += 1
        vl = evaluate_loss(model, data, va_idx, aug)
        print(f"  seed {seed} ep {ep} train {tot / nb:.4f} val {vl:.4f} ({time.time() - t0:.0f}s)", flush=True)
        if vl < best:
            best = vl
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    model.load_state_dict(best_state)
    return model


@torch.no_grad()
def evaluate_loss(model, data, idx, aug, bs=1024):
    model.eval()
    gen = torch.Generator(device=DEV)
    gen.manual_seed(123)
    tot, n = 0.0, 0
    t = torch.tensor(idx, device=DEV)
    for s in range(0, len(t), bs):
        past, fut, st, y = data.batch(t[s:s + bs], aug=aug, gen=gen)
        tot += pinball(model(past, fut, st), y).item() * len(past)
        n += len(past)
    return tot / n


@torch.no_grad()
def predict(model, data, idx, fut_raw=None, aug=False, seed=0, bs=1024):
    """Residual quantiles [n, H, Q] (m)."""
    model.eval()
    gen = torch.Generator(device=DEV)
    gen.manual_seed(seed)
    out = []
    t = torch.tensor(idx, device=DEV)
    for s in range(0, len(t), bs):
        fr = None if fut_raw is None else torch.tensor(fut_raw[s:s + bs].astype(np.float32), device=DEV)
        past, fut, st, _ = data.batch(t[s:s + bs], fut_raw=fr, aug=aug, gen=gen)
        q = model(past, fut, st) * SCALE + data.r3t[t[s:s + bs]][:, None, None]
        out.append(q.cpu().numpy())
    return np.concatenate(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fold", nargs="?", default="main")
    ap.add_argument("--aug", action="store_true")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--step", type=int, default=2, help="training issue spacing (h)")
    ap.add_argument("--no-future-met", action="store_true", help="ablation: no weather after the issue time")
    ap.add_argument("--sf-only", action="store_true", help="ablation: no other tide gauges")
    ap.add_argument("--predict-only", action="store_true", help="load saved weights instead of training")
    ap.add_argument("--v2", action="store_true", help="lead-normalised loss + linear skip from recent SF residuals")
    ap.add_argument("--resume", action="store_true", help="reuse seeds whose weights are already saved")
    a = ap.parse_args()
    fold = FOLDS[a.fold]
    tag = "deep_aug" if a.aug else "deep"
    if a.no_future_met:
        tag += "_nowx"
    if a.sf_only:
        tag += "_sfonly"
    if a.v2:
        tag += "_v2"
    df = load()
    data = Data(df, fold, a.no_future_met, a.sf_only)
    if a.aug:
        data.set_library(error_library(df, data.met))
        print("error library", tuple(data.lib.shape), flush=True)
    tr = issue_times(df, *fold.train, step=a.step)
    va_fit = issue_times(df, *fold.val, step=12)
    va = issue_times(df, *fold.val)
    te = issue_times(df, *fold.test)
    nwp = {}
    for src in NWP_SOURCES if fold.name == "main" else ():
        gi = gfs_issue_times(df, te, src)
        if len(gi):
            nwp[src] = (gi, future_met(df, data.met, gi, src))
    print(f"{tag} {fold.name}: train {len(tr)} issues, val {len(va)}, test {len(te)}, "
          + ", ".join(f"{s} {len(v[0])}" for s, v in nwp.items()) + f"; device {DEV}", flush=True)
    preds = {"perfect": [], "perfect_val": [], **{s: [] for s in nwp}}
    for seed in range(a.seeds):
        wpath = MODELS / f"{tag}_{fold.name}_s{seed}.pt"
        if a.predict_only or (a.resume and wpath.exists()):
            print(f"  seed {seed}: loading {wpath.name}", flush=True)
            model = SurgeFormer(data.cp, data.cf, data.cs, dropout=0.2, skip=a.v2).to(DEV)
            model.load_state_dict(torch.load(wpath, map_location=DEV))
        else:
            model = train_one(data, tr, va_fit, seed, a.epochs, a.aug, v2=a.v2)
            torch.save(model.state_dict(), wpath)
        preds["perfect"].append(predict(model, data, te))
        preds["perfect_val"].append(predict(model, data, va))
        for src, (gi, fut) in nwp.items():
            preds[src].append(predict(model, data, gi, fut))
    for forcing, idx in (("perfect", te), ("perfect_val", va), *((s, v[0]) for s, v in nwp.items())):
        if not preds[forcing]:
            continue
        P = np.stack(preds[forcing])  # [S, n, H, Q]
        # Ensemble: average quantiles (Vincentization); members = each seed's median.
        save_forecast(tag, fold.name, forcing, idx, P.mean(0), members=P[..., len(QUANTILES) // 2])
        if a.seeds > 1:
            save_forecast(f"{tag}_s0", fold.name, forcing, idx, P[0])
    print("done", flush=True)


if __name__ == "__main__":
    main()
