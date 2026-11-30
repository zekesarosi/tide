"""Feasibility check: export one SurgeFormer seed to Core ML and compare outputs with PyTorch.

Writes models/SurgeFormer_SF.mlpackage (git-ignored) and results/coreml_export.json.

    python scripts/export_coreml.py [model tag, default deep] [seed]
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
import torch

import deep
from common import MODELS, RESULTS
from features import FOLDS, issue_times, load


def main():
    import coremltools as ct
    tag = sys.argv[1] if len(sys.argv) > 1 else "deep"
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    df = load()
    data = deep.Data(df, FOLDS["main"])
    model = deep.SurgeFormer(data.cp, data.cf, data.cs)
    model.load_state_dict(torch.load(MODELS / f"{tag}_main_s{seed}.pt", map_location="cpu"))
    model = model.float().eval().to("cpu")
    idx = torch.tensor(issue_times(df, *FOLDS["main"].test)[:64], device=deep.DEV)
    past, fut, st, _ = data.batch(idx)
    past, fut, st = past.cpu(), fut.cpu(), st.cpu()
    with torch.no_grad():
        ref = model(past, fut, st).numpy()
        traced = torch.jit.trace(model, (past[:1], fut[:1], st[:1]))
    ml = ct.convert(traced, inputs=[ct.TensorType(name="past", shape=tuple(past[:1].shape)),
                                    ct.TensorType(name="future", shape=tuple(fut[:1].shape)),
                                    ct.TensorType(name="static", shape=tuple(st[:1].shape))],
                    outputs=[ct.TensorType(name="quantiles")], convert_to="mlprogram",
                    compute_precision=ct.precision.FLOAT16, minimum_deployment_target=ct.target.iOS17)
    path = MODELS / "SurgeFormer_SF.mlpackage"
    ml.save(str(path))
    size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    errs, t0 = [], time.time()
    for k in range(len(past)):
        out = ml.predict({"past": past[k:k + 1].numpy(), "future": fut[k:k + 1].numpy(), "static": st[k:k + 1].numpy()})
        errs.append(np.abs(out["quantiles"] - ref[k:k + 1]).max())
    dt = (time.time() - t0) / len(past)
    res = {"params": sum(p.numel() for p in model.parameters()), "mlpackage_bytes": size,
           "max_abs_diff_m": float(np.max(errs) * deep.SCALE), "mean_predict_ms_mac": dt * 1000,
           "inputs": {"past": list(past[:1].shape), "future": list(fut[:1].shape), "static": list(st[:1].shape)}}
    (RESULTS / "coreml_export.json").write_text(json.dumps(res, indent=1))
    print(res)


if __name__ == "__main__":
    main()
