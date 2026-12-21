FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends     python3.11 python3-pip &&     rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN python3.11 -m pip install --no-cache-dir -r requirements.txt

COPY main.py .
ENV PORT=8001
EXPOSE 8001

CMD ["sh", "-c", "python3.11 -m uvicorn main:app --host 0.0.0.0 --port ${PORT}"]
