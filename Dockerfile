ARG MERIDIAN_MODEL_CACHE_IMAGE=python:3.11-slim-bookworm@sha256:f06d01d4ba3f8ad5af45a3ec87df19c1d317d8e8961edc0fabda61811af6f7cf
FROM ${MERIDIAN_MODEL_CACHE_IMAGE} AS pretrained
FROM python:3.11-slim-bookworm@sha256:f06d01d4ba3f8ad5af45a3ec87df19c1d317d8e8961edc0fabda61811af6f7cf
COPY --from=ghcr.io/astral-sh/uv:0.12.5@sha256:e85be844203885286c60ffad8a858d48afb6c5a5c237ca0e67f12e74b8f174b1 /uv /uvx /bin/
WORKDIR /app
ENV PYTHONPATH=/app/src \
    PATH=/app/.venv/bin:$PATH \
    HF_HOME=/opt/meridian-model-cache \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_SYNC=1 \
    PYTHONUNBUFFERED=1
COPY uv.lock pyproject.toml .python-version ./
# Reuse locked wheels across rebuilds without shipping a package cache.
RUN --mount=type=cache,id=meridian-uv,target=/root/.cache/uv,sharing=locked \
    uv sync --link-mode copy --frozen --no-dev --group maintenance --no-install-project
# Warm the pinned model separately from application changes. A prior local
# image may supply the exact cache to avoid a redundant external download.
COPY src/meridian/agents/policy/model_config.py src/meridian/agents/policy/chunking.py src/meridian/agents/policy/retrieval.py ./src/meridian/agents/policy/
RUN --mount=from=pretrained,source=/,target=/preloaded,readonly \
    if [ -d /preloaded/opt/meridian-model-cache/hub ]; then \
      mkdir -p "$HF_HOME" && cp -a /preloaded/opt/meridian-model-cache/hub "$HF_HOME/" && export HF_HUB_OFFLINE=1; \
    fi && python -c "from meridian.agents.policy.retrieval import embed_query; from meridian.agents.policy.chunking import tokenizer; assert len(embed_query('large_transaction')) == 384"
COPY . .
RUN useradd --create-home --uid 10001 meridian && chown -R meridian:meridian /opt/meridian-model-cache
ENV HF_HUB_OFFLINE=1
RUN install -d -o meridian -g meridian -m 700 /home/meridian/.meridian
USER meridian
CMD ["python", "-m", "uvicorn", "meridian.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
