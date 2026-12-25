PYTHON ?= .venv/bin/python
PORT ?= 8000
export OMP_NUM_THREADS ?= 2
export OPENBLAS_NUM_THREADS ?= 2

.PHONY: install serve test compare cold fitbit experiments lint

install:
	python3.11 -m venv .venv
	$(PYTHON) -m pip install -r requirements-dev.txt

serve:
	$(PYTHON) -m uvicorn backend.prediction_api:app --host 127.0.0.1 --port $(PORT)

test:
	$(PYTHON) -m pytest -q tests

compare:
	$(PYTHON) -m machine_learning.experiments.compare

cold:
	$(PYTHON) -m machine_learning.experiments.train_cold

fitbit:
	$(PYTHON) -m machine_learning.experiments.fitbit

experiments:
	$(MAKE) compare
	$(MAKE) cold
	$(MAKE) fitbit

lint:
	$(PYTHON) -m ruff check backend machine_learning tests

.PHONY: runs
runs:
	$(PYTHON) -m machine_learning.experiments.runs

.PHONY: demo pipeline demo-trained train-tft eval-tft explain what-if autoencoder embed benchmark transfer smoke

demo:
	$(PYTHON) -m machine_learning.demo

benchmark:
	$(PYTHON) -m machine_learning.inference.benchmark

autoencoder:
	$(PYTHON) -m machine_learning.training.lstm_autoencoder --epochs $(EPOCHS)

embed:
	$(PYTHON) -m machine_learning.training.lstm_autoencoder --encode-only --encoder-dir machine_learning/models/profile_encoder --output machine_learning/results/embeddings --user-id 100 --latest

EPOCHS ?= 20
TFT_EPOCHS ?= 50
ACCELERATOR ?= cpu

train-tft:
	$(PYTHON) -m machine_learning.training.tft_training --epochs $(TFT_EPOCHS) --accelerator $(ACCELERATOR)

demo-trained:
	HEALTHAI_TFT_CHECKPOINT=machine_learning/results/tft/inference.ckpt $(PYTHON) -m machine_learning.demo

pipeline: train-tft
	$(MAKE) demo-trained

eval-tft:
	$(PYTHON) -m machine_learning.experiments.evaluate_tft

explain:
	$(PYTHON) -m machine_learning.training.user_weights

what-if:
	$(PYTHON) -m machine_learning.inference.complete_what_if

transfer:
	$(PYTHON) -m machine_learning.experiments.fitbit_transfer

smoke:
	$(PYTHON) -m machine_learning.training.lstm_autoencoder --smoke
	$(PYTHON) -m machine_learning.training.tft_training --smoke
	HEALTHAI_TFT_CHECKPOINT=machine_learning/results/tft_smoke/inference.ckpt $(PYTHON) -m machine_learning.demo

.PHONY: windows
windows:
	$(PYTHON) -m machine_learning.experiments.window_study

.PHONY: dense
dense:
	$(PYTHON) -m machine_learning.experiments.embedding_regressor

.PHONY: chat-demo
chat-demo:
	$(PYTHON) -m machine_learning.inference.journal
