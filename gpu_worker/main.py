import os
from typing import Literal, Optional

import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

try:
    import cupy as cp
    HAS_GPU = cp.cuda.is_available()
    if HAS_GPU:
        limit = int(os.getenv("GPU_MEM_LIMIT_BYTES", str(int(4.5 * 1024**3))))
        cp.get_default_memory_pool().set_limit(size=limit)
except Exception:
    cp = None
    HAS_GPU = False

app = FastAPI(title="mean-i GPU Worker", version="1.0.0")

MeanType = Literal["arithmetic", "geometric", "harmonic", "rms", "trimmed", "weighted", "auto"]


class ComputeRequest(BaseModel):
    data: list[float] = Field(..., min_length=1)
    weights: Optional[list[float]] = None
    mean_type: MeanType = "arithmetic"
    trim_ratio: float = Field(0.1, ge=0.0, lt=0.5)


@app.get("/health")
def health():
    gpu_name = None
    if HAS_GPU:
        gpu_name = cp.cuda.runtime.getDeviceProperties(0)["name"].decode()
    return {"status": "ok", "has_gpu": HAS_GPU, "gpu_name": gpu_name}


@app.post("/compute")
def compute(req: ComputeRequest):
    xp = cp if HAS_GPU else np
    arr = xp.asarray(req.data, dtype=xp.float64)

    try:
        if req.mean_type == "arithmetic":
            val = xp.mean(arr)
            chosen = "arithmetic"
        elif req.mean_type == "geometric":
            if bool(xp.any(arr <= 0)):
                raise HTTPException(status_code=400, detail="Geometric mean requires positive values")
            val = xp.exp(xp.mean(xp.log(arr)))
            chosen = "geometric"
        elif req.mean_type == "harmonic":
            if bool(xp.any(arr <= 0)):
                raise HTTPException(status_code=400, detail="Harmonic mean requires positive values")
            val = arr.size / xp.sum(1.0 / arr)
            chosen = "harmonic"
        elif req.mean_type == "rms":
            val = xp.sqrt(xp.mean(arr ** 2))
            chosen = "rms"
        elif req.mean_type == "weighted":
            if not req.weights or len(req.weights) != len(req.data):
                raise HTTPException(status_code=400, detail="Weights must match data length")
            w = xp.asarray(req.weights, dtype=xp.float64)
            val = xp.sum(arr * w) / xp.sum(w)
            chosen = "weighted"
        elif req.mean_type == "trimmed":
            s = xp.sort(arr)
            k = int(arr.size * req.trim_ratio)
            val = xp.mean(s[k : arr.size - k] if k > 0 else s)
            chosen = f"trimmed_{req.trim_ratio}"
        else:
            med = xp.median(arr)
            mad = xp.median(xp.abs(arr - med)) + 1e-12
            outlier_ratio = float(xp.mean(xp.abs(arr - med) > 3.5 * mad))
            if outlier_ratio > 0.05:
                s = xp.sort(arr)
                k = int(arr.size * 0.1)
                val = xp.mean(s[k : arr.size - k])
                chosen = "trimmed_0.1"
            else:
                val = xp.mean(arr)
                chosen = "arithmetic"
            return {
                "mean": float(val),
                "selected_method": chosen,
                "outlier_ratio": outlier_ratio,
                "backend": "gpu" if HAS_GPU else "cpu-fallback",
            }
        return {"mean": float(val), "selected_method": chosen, "backend": "gpu" if HAS_GPU else "cpu-fallback"}
    finally:
        if HAS_GPU:
            cp.get_default_memory_pool().free_all_blocks()
