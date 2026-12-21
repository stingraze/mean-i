#!/usr/bin/env bash
set -euo pipefail

echo "1) Health checks:"
curl -s http://localhost:8080/health && echo
curl -s http://localhost:8001/health && echo

echo "2) Free tier request:"
curl -s -X POST http://localhost:8080/v1/mean-i   -H "Content-Type: application/json"   -d '{"data":[10,20,30,40,50],"mean_type":"arithmetic"}' && echo

echo "3) Premium request without payment (expect HTTP 402 + PAYMENT-REQUIRED):"
curl -i -s -X POST http://localhost:8080/v1/mean-i   -H "Content-Type: application/json"   -d '{"data":[10,20,30,40,5000],"mean_type":"auto","tier":"premium"}' | head -n 15
