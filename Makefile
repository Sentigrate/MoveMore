PY = .venv/bin/python
RUN = uv run --no-sync

.PHONY: setup app dashboard check test
setup:
	uv sync --package movemore --extra device

app:
	$(RUN) --package movemore imm-movemore --workspace .local/workspace --recordings recordings

dashboard:
	$(RUN) --package movemore imm-dashboard --workspace .local/workspace --recordings recordings

check:
	uv sync --all-packages --extra device
	$(PY) -m ruff check packages apps
	$(PY) -m ruff format --check packages apps

test:
	uv sync --all-packages --extra device
	$(PY) -m pytest packages/mobility-index/tests -o addopts='' -q -m "not data"
	$(PY) -m pytest apps/movemore/tests -o addopts='' -q
