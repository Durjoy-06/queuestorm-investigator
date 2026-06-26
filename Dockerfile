FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# python:3.11-slim keeps bash (but not busybox sh). Use bash so we can expand
# ${PORT:-8000} for Render / Railway / Fly; falls back to 8000 for local runs.
# `exec` replaces the shell with uvicorn so SIGTERM reaches it cleanly.
CMD ["bash", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]