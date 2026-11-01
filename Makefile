.PHONY: data labels universe static behav features train eval app test figures

data:        ## download raw sources (cached; FORCE=1 to re-fetch)
	uv run vrisk data $(if $(FORCE),--force,)

labels:      ## Phase 1: listings, labels, first_designation
	uv run vrisk labels

universe:    ## Phase 2: tanker universe (needs GFW_API_TOKEN)
	uv run vrisk universe

static:      ## Phase 3: identity, PSC, company links, flag risk
	uv run vrisk static

behav:       ## Phase 4: GFW events + presence, DMA sample (cached), events table
	uv run vrisk behav --download

figures:
	uv run python -m vrisk.eval.label_figures

features:    ## Phase 5+ (not yet implemented)
	@echo "features: not implemented yet (Phase 5+)"; exit 1

train:
	@echo "train: not implemented yet (Phase 6)"; exit 1

eval:
	@echo "eval: not implemented yet (Phase 6)"; exit 1

app:
	@echo "app: not implemented yet (Phase 7)"; exit 1

test:
	uv run pytest -q
