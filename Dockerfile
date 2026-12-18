FROM python:3.12.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv==0.9.18
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --python /usr/local/bin/python
ENV PATH="/app/.venv/bin:$PATH" HF_HOME=/app/.nimbusdesk/huggingface
COPY *.py config.json ./
COPY data/ data/
RUN mkdir -p .nimbusdesk
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8082"]
