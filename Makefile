.PHONY: serve test

serve: export LLM_ARCHIVE_DIR ?= $(CURDIR)/llm-archive
serve:
	uv run --locked --env-file .env python -m src.server

test:
	uv run --locked python -m unittest discover -s tests -v
