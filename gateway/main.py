import base64
import hashlib
import json
import os
import time
from typing import Literal, Optional

import httpx
import numpy as np
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

app = FastAPI(title="mean-i x402 Gateway", version="1.0.0")

FACILITATOR_URL = os.getenv("X402_FACILITATOR_URL", "https://x402.org/facilitator")
PAY_TO = os.getenv("X402_PAY_TO", "0xYourWalletAddress")
NETWORK = os.getenv("X402_NETWORK", "eip155:8453")
ASSET = os.getenv("X402_ASSET", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
FREE_MAX_LEN = int(os.getenv("FREE_MAX_LEN", "1000"))
GPU_THRESHOLD = int(os.getenv("GPU_THRESHOLD", "100000"))
GPU_WORKER_URL = os.getenv("GPU_WORKER_URL", "").rstrip("/")
DEV_BYPASS = os.getenv("X402_DEV_BYPASS", "false").lower() == "true"

# Ephemeral attestation key (replace with Secret Manager key in production)
ATTEST_KEY = Ed25519PrivateKey.generate()
ATTEST_PUB_B64 = base64.b64encode(
    ATTEST_KEY.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
).decode()

MeanType = Literal["arithmetic", "geometric", "harmonic", "rms", "trimmed", "weighted", "auto"]


class MeanRequest(BaseModel):
    data: list[float] = Field(..., min_length=1)
    weights: Optional[list[float]] = None
    mean_type: MeanType = "arithmetic"
    trim_ratio: float = Field(0.1, ge=0.0, lt=0.5)
    tier: Literal["free", "premium"] = "free"
    attest: bool = False


def build_payment_required(amount_atomic: str, description: str) -> str:
    payload = {
        "x402Version": 2,
        "accepts": [
            {
                "scheme": "exact",
                "network": NETWORK,
                "amount": amount_atomic,
                "asset": ASSET,
                "payTo": PAY_TO,
                "maxTimeoutSeconds": 60,
                "description": description,
            }
        ],
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


async def verify_and_settle(payment_sig: str, required_b64: str) -> dict:
    if DEV_BYPASS and payment_sig == "dev-bypass":
        return {"success": True, "transaction": "0xdevbypass", "network": NETWORK}

    async with httpx.AsyncClient(timeout=15.0) as client:
        v = await client.post(
            f"{FACILITATOR_URL}/verify",
            json={"paymentPayload": payment_sig, "paymentRequirements": required_b64},
        )
        if v.status_code != 200 or not v.json().get("isValid"):
            raise HTTPException(status_code=402, detail="Invalid x402 payment signature")

        s = await client.post(
            f"{FACILITATOR_URL}/settle",
            json={"paymentPayload": payment_sig, "paymentRequirements": required_b64},
        )
        if s.status_code != 200 or not s.json().get("success"):
            raise HTTPException(status_code=402, detail="x402 payment settlement failed")
        return s.json()


def get_cloudrun_id_token(audience: str) -> Optional[str]:
    if not audience.startswith("https://"):
        return None
    try:
        import google.auth.transport.requests
        import google.oauth2.id_token

        auth_req = google.auth.transport.requests.Request()
        return google.oauth2.id_token.fetch_id_token(auth_req, audience)
    except Exception:
        return None


def compute_cpu(req: MeanRequest) -> dict:
    arr = np.asarray(req.data, dtype=np.float64)
    if req.mean_type == "arithmetic":
        val = np.mean(arr)
        chosen = "arithmetic"
    elif req.mean_type == "geometric":
        if np.any(arr <= 0):
            raise HTTPException(status_code=400, detail="Geometric mean requires positive values")
        val = np.exp(np.mean(np.log(arr)))
        chosen = "geometric"
    elif req.mean_type == "harmonic":
        if np.any(arr <= 0):
            raise HTTPException(status_code=400, detail="Harmonic mean requires positive values")
        val = arr.size / np.sum(1.0 / arr)
        chosen = "harmonic"
    elif req.mean_type == "rms":
        val = np.sqrt(np.mean(arr ** 2))
        chosen = "rms"
    elif req.mean_type == "weighted":
        if not req.weights or len(req.weights) != len(req.data):
            raise HTTPException(status_code=400, detail="Weights must match data length")
        w = np.asarray(req.weights, dtype=np.float64)
        val = np.sum(arr * w) / np.sum(w)
        chosen = "weighted"
    elif req.mean_type == "trimmed":
        s = np.sort(arr)
        k = int(arr.size * req.trim_ratio)
        val = np.mean(s[k : arr.size - k] if k > 0 else s)
        chosen = f"trimmed_{req.trim_ratio}"
    else:
        med = np.median(arr)
        mad = np.median(np.abs(arr - med)) + 1e-12
        outlier_ratio = float(np.mean(np.abs(arr - med) > 3.5 * mad))
        if outlier_ratio > 0.05:
            s = np.sort(arr)
            k = int(arr.size * 0.1)
            val = np.mean(s[k : arr.size - k])
            chosen = "trimmed_0.1"
        else:
            val = np.mean(arr)
            chosen = "arithmetic"
        return {"mean": float(val), "selected_method": chosen, "outlier_ratio": outlier_ratio, "backend": "cpu"}

    return {"mean": float(val), "selected_method": chosen, "backend": "cpu"}


def sign_result(req: MeanRequest, result: dict) -> dict:
    ts = int(time.time())
    input_hash = hashlib.sha256(json.dumps(req.data).encode()).hexdigest()
    msg = f"{input_hash}:{result['selected_method']}:{result['mean']:.12g}:{ts}".encode()
    sig = base64.b64encode(ATTEST_KEY.sign(msg)).decode()
    return {"input_sha256": input_hash, "timestamp": ts, "ed25519_sig": sig, "public_key": ATTEST_PUB_B64}


@app.get("/health")
def health():
    return {"status": "ok", "service": "mean-i-gateway", "gpu_worker_configured": bool(GPU_WORKER_URL)}


@app.post("/v1/mean-i")
async def mean_i(
    req: MeanRequest,
    response: Response,
    payment_signature: Optional[str] = Header(default=None, alias="PAYMENT-SIGNATURE"),
):
    needs_premium = (
        req.tier == "premium"
        or len(req.data) > FREE_MAX_LEN
        or req.mean_type == "auto"
        or req.attest
    )

    if needs_premium:
        price = "2000" if len(req.data) >= GPU_THRESHOLD else "500"
        req_header = build_payment_required(price, f"mean-i premium ({len(req.data)} items)")
        if not payment_signature:
            return Response(
                content=json.dumps(
                    {
                        "error": "payment_required",
                        "free_limit": FREE_MAX_LEN,
                        "hint": "Retry with PAYMENT-SIGNATURE header per x402 v2 spec.",
                    }
                ),
                status_code=402,
                media_type="application/json",
                headers={"PAYMENT-REQUIRED": req_header},
            )
        settlement = await verify_and_settle(payment_signature, req_header)
        response.headers["PAYMENT-RESPONSE"] = base64.b64encode(json.dumps(settlement).encode()).decode()

    use_gpu = needs_premium and bool(GPU_WORKER_URL) and len(req.data) >= GPU_THRESHOLD
    if use_gpu:
        headers = {}
        token = get_cloudrun_id_token(GPU_WORKER_URL)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(f"{GPU_WORKER_URL}/compute", json=req.model_dump(), headers=headers)
            if r.status_code != 200:
                raise HTTPException(status_code=502, detail=f"GPU worker error: {r.text}")
            result = r.json()
    else:
        result = compute_cpu(req)

    payload = {
        **result,
        "count": len(req.data),
        "tier": "premium" if needs_premium else "free",
    }
    if req.attest:
        payload["attestation"] = sign_result(req, result)
    if not needs_premium and len(req.data) > int(FREE_MAX_LEN * 0.7):
        payload["_meta"] = {
            "upgrade_hint": "Approaching free tier limit. Use tier='premium' with x402 for GPU scaling, auto outlier detection, and Ed25519 attestations."
        }
    return payload
