# mean-i: x402-Enabled Statistical Averaging API

Tested to work on Ubuntu 22.04 + NVIDIA RTX 2060 6GB. Needs additional testing for production use. 

Created with Perplexity Pro.

(C)Tsubasa Kato - Inspire Search Corp. 12/21/2026

`mean-i` is a two-service FastAPI application implementing the x402 v2 HTTP payment protocol (`PAYMENT-REQUIRED`, `PAYMENT-SIGNATURE`, `PAYMENT-RESPONSE`).

- **`gateway/`**: Public HTTP service handling x402 verification/settlement, free-tier CPU calculations, Ed25519 cryptographic attestations, and internal routing to the GPU worker.
- **`gpu_worker/`**: Internal CuPy/CUDA worker for large paid payloads (`>= 100,000` elements by default).

---

## Part 1: Local Deployment (Ubuntu 22.04 + NVIDIA RTX 2060 6GB)

### Step 1: Verify NVIDIA Driver
Ensure your Ubuntu 22.04 host has an NVIDIA driver supporting CUDA 12.x (`525+` recommended):
```bash
nvidia-smi
```
If not installed:
```bash
sudo apt-get update
sudo apt-get install -y nvidia-driver-535
sudo reboot
```

### Step 2: Configure Environment
```bash
cp .env.example .env
# Edit .env and set X402_PAY_TO to your Base USDC wallet address.
# For local testing without live USDC settlement, set X402_DEV_BYPASS=true.
```

### Option A: Docker Compose with NVIDIA Container Toolkit (Recommended)
1. Install Docker Engine and the NVIDIA Container Toolkit:
```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey |   sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list |   sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' |   sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```
2. Verify GPU passthrough:
```bash
docker run --rm --gpus all nvidia/cuda:12.4.1-runtime-ubuntu22.04 nvidia-smi
```
3. Launch `mean-i`:
```bash
docker compose up --build
```

### Option B: Native Python Virtual Environment (No Docker)
1. Start the GPU worker (Terminal 1):
```bash
cd gpu_worker
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export GPU_MEM_LIMIT_BYTES=4831838208   # 4.5 GiB cap for 6GB RTX 2060
uvicorn main:app --host 0.0.0.0 --port 8001
```
2. Start the x402 gateway (Terminal 2):
```bash
cd gateway
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export $(grep -v '^#' ../.env | xargs)
uvicorn main:app --host 0.0.0.0 --port 8080
```

### RTX 2060 (6GB VRAM) Tuning Notes
- `GPU_MEM_LIMIT_BYTES` defaults to `4831838208` (4.5 GiB) so CuPy leaves ~1.5 GiB headroom for Ubuntu desktop/display and CUDA context overhead.
- `mean-i` uses `float64` (`8 bytes/element`). A 10-million-element array uses ~80 MB raw (~240 MB during sorting for trimmed/auto means), which fits comfortably inside 6GB VRAM.
- After every request, `gpu_worker/main.py` calls `cp.get_default_memory_pool().free_all_blocks()` to prevent fragmentation.

### Step 3: Test Locally
```bash
chmod +x scripts/test_local.sh
./scripts/test_local.sh
```

---

## Part 2: Google Cloud Run Deployment

### Prerequisites
- Google Cloud CLI (`gcloud`) authenticated (`gcloud auth login`)
- A GCP project with billing enabled
- Choose a GPU-enabled Cloud Run region (e.g., `us-central1`, `europe-west1`, or `asia-southeast1`)

### Step 1: One-Command Automated Deployment
```bash
chmod +x scripts/deploy_cloudrun.sh
export PROJECT_ID="your-gcp-project-id"
export REGION="us-central1"
export X402_PAY_TO="0xYourBaseUSDCWallet"
./scripts/deploy_cloudrun.sh
```

### Step 2: What the Script Does
1. Enables Cloud Run, Artifact Registry, and Cloud Build APIs.
2. Creates a Docker Artifact Registry repository (`mean-i`).
3. Builds and pushes `mean-i-gpu` and `mean-i-gateway` images via Cloud Build.
4. Deploys `mean-i-gpu` with 1x NVIDIA L4 (`--gpu 1 --gpu-type nvidia-l4 --no-gpu-zonal-redundancy`), 4 vCPU, 16 GiB RAM, `--min-instances 0` (scales to zero when idle), and `--ingress internal`.
5. Deploys `mean-i-gateway` as a public CPU service (request-based billing) wired to `GPU_WORKER_URL`.
6. Grants `roles/run.invoker` on `mean-i-gpu` to the `mean-i-gateway` service account so internal calls authenticate automatically with Google OIDC ID tokens.

### Step 3: Verify Production Deployment
```bash
GW_URL=$(gcloud run services describe mean-i-gateway --region "$REGION" --format='value(status.url)')
curl -s "${GW_URL}/health"
```
