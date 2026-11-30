# The hosted rater tool (#74, #107) as a Lambda container image, built from the repository
# root (the build context):
#   docker build --platform linux/arm64 --provenance=false -f deploy/Dockerfile -t rater-tool .
# The Lambda Web Adapter passes the function URL's requests to the app on port 8080.
# .dockerignore lets in only what the tool needs: no .env, no data, no git history.
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 /lambda-adapter /opt/extensions/lambda-adapter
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
# Lambda's disk is read-only but /tmp, so caches go there. Lambda gives a function 10 seconds
# to start and starts it over if it takes longer, as the first start after a deploy does (Lambda
# is still fetching the image): with AWS_LWA_ASYNC_INIT the adapter lets the start run on into
# the first request instead.
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 HOME=/tmp \
    PORT=8080 AWS_LWA_PORT=8080 AWS_LWA_READINESS_CHECK_PATH=/healthz AWS_LWA_ASYNC_INIT=true
CMD ["rater-tool-server"]
