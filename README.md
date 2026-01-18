# Local RAG v1 (Qdrant + Llama.cpp + Open WebUI)

## Requirements
- Docker Desktop
- llama.cpp server running on host at http://127.0.0.1:8080

## Setup
1) Copy env:
   - copy `.env.example` -> `.env`
   - set `LLAMA_MODEL` path

## Start
docker compose up -d --build

## Stop
docker compose down

## URLs
- Open WebUI: http://localhost:3000
- RAG API (OpenAI compatible): http://localhost:8000/v1/models
- Qdrant dashboard: http://localhost:6333/dashboard
