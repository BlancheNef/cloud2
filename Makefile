.PHONY: serve test deploy

serve: export LLM_ARCHIVE_DIR ?= $(CURDIR)/llm-archive
serve:
	uv run --locked --env-file .env python -m src.server

test:
	uv run --locked python -m unittest discover -s tests -v

deploy: .env test
	tmux new-session -d -s cloud2 -c "$(CURDIR)" 'CLOUD2_HOST=0.0.0.0 make serve'
