# Local RAG

Локальный RAG-сервис для загрузки PDF, DOCX, PPTX, TXT и Markdown-документов, индексации внутри программы и поиска/ответов через веб-интерфейс.

Проект рассчитан на разработку на RTX 4070 и перенос на машину с двумя Tesla T4. Базовый режим работает с SQLite-векторным индексом без отдельной БД, production-режим может использовать Qdrant и vLLM.

## Что уже входит

- веб-интерфейс без авторизации;
- загрузка нескольких документов;
- извлечение текста из PDF, Word и PowerPoint;
- разбиение на фрагменты;
- embeddings через `sentence-transformers`;
- локальный векторный поиск в SQLite;
- опциональный Qdrant;
- опциональная генерация ответа через OpenAI-compatible API, например vLLM;
- Docker Compose;
- скрипты для подготовки офлайн-переноса.

## Быстрый старт на ПК

```powershell
Copy-Item .env.dev.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts\download_models.py --embeddings
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Откройте `http://localhost:8080`.

Если LLM еще не поднята, сервис вернет найденные фрагменты вместо сгенерированного ответа. Для первого запуска можно поставить в `.env`:

```env
RAG_ENABLE_LLM=false
```

## Docker Compose

```powershell
Copy-Item .env.t4.example .env
docker compose up --build
```

С Qdrant:

```env
RAG_VECTOR_BACKEND=qdrant
RAG_QDRANT_URL=http://qdrant:6333
```

С vLLM:

```powershell
docker compose --profile llm up --build
```

По умолчанию compose ожидает модель в `models/qwen2.5-7b-instruct-awq`.

## Рекомендуемое GPU-разделение

Для двух Tesla T4:

- GPU 0: vLLM с 7B/8B AWQ/GPTQ-моделью;
- GPU 1: embeddings и reranker, либо вторая vLLM-реплика при большой нагрузке.

В `.env.t4.example` это задано как `VLLM_GPU_DEVICE=0` и `RAG_GPU_DEVICE=1`.

Для RTX 4070 во время разработки:

- можно держать embeddings на `cuda`;
- LLM можно отключить или поднять vLLM отдельно;
- если VRAM не хватает, поставьте `RAG_EMBEDDING_DEVICE=cpu`.

## Офлайн-перенос

На машине с интернетом:

```powershell
.\scripts\prepare-online.ps1
```

Скрипт скачает модели и сохранит Docker-образы в папку `offline`. После этого можно скопировать всю папку проекта на флешку.

Если нужно подготовить только поиск без локальной LLM:

```powershell
.\scripts\prepare-online.ps1 -SkipLlm
```

Проверить, что полный бандл готов:

```powershell
.\scripts\check-bundle.ps1 -RequireLlm
```

На целевой машине:

```powershell
.\scripts\install-offline.ps1
```

Если бандл был подготовлен без LLM:

```powershell
.\scripts\install-offline.ps1 -SkipLlm
```

Требования на целевой машине:

- Windows или Linux с Docker;
- NVIDIA Driver;
- NVIDIA Container Toolkit для GPU внутри Docker;
- достаточно места под модели и Docker-образы.

## Переменные окружения

Основные настройки лежат в `.env`:

- `RAG_VECTOR_BACKEND=sqlite|qdrant`
- `RAG_EMBEDDING_MODEL=models/bge-m3`
- `RAG_EMBEDDING_DEVICE=cuda|cpu`
- `RAG_ENABLE_RERANKER=true|false`
- `RAG_ENABLE_LLM=true|false`
- `RAG_LLM_BASE_URL=http://vllm:8000/v1`
- `RAG_LLM_MODEL=Qwen/Qwen2.5-7B-Instruct-AWQ`
- `RAG_MAX_CONTEXT_CHARS=10000`

## Проверки

```powershell
pytest
```
