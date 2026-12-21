#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?Set PROJECT_ID}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-mean-i}"
PAY_TO="${X402_PAY_TO:?Set X402_PAY_TO}"

gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com

gcloud artifacts repositories describe "$REPO" --location="$REGION" >/dev/null 2>&1 ||   gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION"

GPU_IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/mean-i-gpu:latest"
GW_IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/mean-i-gateway:latest"

gcloud builds submit ./gpu_worker --tag "$GPU_IMAGE"
gcloud builds submit ./gateway --tag "$GW_IMAGE"

gcloud run deploy mean-i-gpu   --image "$GPU_IMAGE"   --region "$REGION"   --gpu 1 --gpu-type nvidia-l4   --no-gpu-zonal-redundancy   --cpu 4 --memory 16Gi   --min-instances 0 --max-instances 3   --no-cpu-throttling   --ingress internal   --no-allow-unauthenticated

GPU_URL=$(gcloud run services describe mean-i-gpu --region "$REGION" --format='value(status.url)')

gcloud run deploy mean-i-gateway   --image "$GW_IMAGE"   --region "$REGION"   --cpu 2 --memory 2Gi   --min-instances 0 --max-instances 10   --allow-unauthenticated   --set-env-vars "X402_PAY_TO=${PAY_TO},GPU_WORKER_URL=${GPU_URL}"

GW_SA=$(gcloud run services describe mean-i-gateway --region "$REGION" --format='value(spec.template.spec.serviceAccountName)')
if [ -z "$GW_SA" ]; then
  PROJECT_NUM=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
  GW_SA="${PROJECT_NUM}-compute@developer.gserviceaccount.com"
fi

gcloud run services add-iam-policy-binding mean-i-gpu   --region "$REGION"   --member="serviceAccount:${GW_SA}"   --role="roles/run.invoker"

echo "Deployed mean-i-gateway at:"
gcloud run services describe mean-i-gateway --region "$REGION" --format='value(status.url)'
