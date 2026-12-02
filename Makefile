.PHONY: data labels universe static behav features train eval app test figures \
        pull-data pull-raw push-data push-archive archive-os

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

# --- Data in S3 (#16) -------------------------------------------------------------------------------------------
# data/raw and data/processed are not in git; the full copy lives in a private S3 bucket (us-east-2 only).
# Credentials come from 1Password via `op run`; without 1Password, export AWS_* yourself and pass OP= .
S3_DATA    ?= s3://vessel-sanctions-risk-data-032798695459/maritime-analysis/data
OP         ?= op run --env-file=ops/aws.env --
AWS        := $(OP) aws --region us-east-2
SYNC_UP    := s3 sync --storage-class INTELLIGENT_TIERING --exclude "*.part" --exclude "*.tmp" --no-progress
PULL       ?= processed

pull-data:   ## download data/processed (≈0.4 GB) from S3; PULL="processed raw/opensanctions" for more
	@for p in $(PULL); do echo "pull $$p"; $(AWS) s3 sync --no-progress $(S3_DATA)/$$p data/$$p; done

pull-raw:    ## download one raw source, e.g. make pull-raw SRC=gfw (dma is ~126 GB: think twice)
	@test -n "$(SRC)" || (echo "usage: make pull-raw SRC=<opensanctions|gfw|dma|ofac_changes|wayback|imo|parismou|opensanctions_archive>"; exit 2)
	$(AWS) s3 sync --no-progress $(S3_DATA)/raw/$(SRC) data/raw/$(SRC)

push-data:   ## upload new raw/processed files to S3 (never deletes remote files)
	$(AWS) $(SYNC_UP) data/raw $(S3_DATA)/raw
	$(AWS) $(SYNC_UP) data/processed $(S3_DATA)/processed

push-archive: ## upload the dated OpenSanctions archive only
	$(AWS) $(SYNC_UP) data/raw/opensanctions_archive $(S3_DATA)/raw/opensanctions_archive

archive-os:  ## save today's dated OpenSanctions copy (daily timer runs scripts/archive_opensanctions.sh)
	uv run vrisk archive-os
