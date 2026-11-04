# The hosted rater tool (#74), built from the repository root (the build context):
#   fly deploy --config deploy/fly.toml --dockerfile deploy/Dockerfile --ha=false
# .dockerignore lets in only what the tool needs: no .env, no data, no git history.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Dependencies first, exactly as locked, so a code change doesn't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY docs/codebook.md ./docs/codebook.md
COPY sampling/rating_queue.csv ./sampling/rating_queue.csv
RUN uv sync --locked --no-dev
ENV PATH="/app/.venv/bin:$PATH" CA_STORAGE=/data PORT=8080
EXPOSE 8080
# The image has no /data: the server's disk is mounted there, and the tool won't start
# without it.
CMD ["rater-tool-server"]
