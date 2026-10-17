.PHONY: setup check lint test format smoke

# Install Python and every dependency into .venv, exactly as pinned in uv.lock.
setup:
	uv sync

# Lint and tests: the one command CI runs.
check: lint test

lint:
	uv run ruff check .
	uv run ruff format --check .

# pytest exits 5 when it finds no tests; that's fine until the first tests land.
test:
	uv run pytest || [ $$? -eq 5 ]

# Fix what the linter can fix and reformat the code.
format:
	uv run ruff check --fix .
	uv run ruff format .

# Reads the pinned SWE-chat release and checks the Docent connection. Needs .env.
smoke:
	uv run smoke-test
