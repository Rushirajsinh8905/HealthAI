# HealthAI — Explainable Health Score Forecasting

HealthAI forecasts tomorrow’s lifestyle score from the first daily check-in. It combines a FastAPI forecasting service, an explainable Temporal Fusion Transformer (TFT) demo and a chatbot that answers questions about a user’s journal.

The service selects a model based on how much history is available. With 28 days of data, Ridge regression reduced mean absolute error by **9.14%** against a seven-day average across **1,800 held-out synthetic forecasts**.

[Quick start](#quick-start) · [Model results](#model-results) · [API and chatbot](docs/API.md) · [Experiments](docs/EXPERIMENTS.md) · [Dataset](data/README.md)

> [!NOTE]
> The dataset contains 90,000 synthetic daily records from 1,000 simulated profiles. The score combines five supplied components. Neither the score nor the recommendations have been clinically validated.

## Quick start

Use Python 3.11, Git and Make. The repository includes the dataset and trained weights. After installation, the demo runs locally on CPU without API keys or a database.

```sh
git clone https://github.com/Rushirajsinh8905/HealthAI.git
cd HealthAI
make install
make demo
```

Without Make, activate a Python 3.11 virtual environment, run `python -m pip install -r requirements-dev.txt`, then run `python -m machine_learning.demo`.

### Read a forecast

The demo runs one [sample check-in](docs/checkin.json) through two models. It saves the [full response](docs/example_output.json) to `machine_learning/results/demo.json`.

| Input available to the model | Model | Next-day forecast |
| --- | --- | ---: |
| One check-in with a current score of 74.00 | One-day Ridge | 76.62 |
| The check-in overlaid on synthetic profile 100’s 28-day history | Full TFT | 81.94 |

The two forecasts use different histories and calendar dates. To compare models on the **same** held-out example, run `make benchmark`.

## How it works

```mermaid
flowchart LR
    A[Daily check-in] --> B[FastAPI]
    B --> C[Consecutive history]
    C --> D["Ridge (1, 3, 7 or 28 days)"]
    D --> E[Next-day forecast]
    B --> F[28-day synthetic demo]
    F --> G[Full TFT]
    G --> H[Feature weights and attention]
    G --> I[Ranked what-if scenarios]
    B --> J[Authenticated chat]
    J --> K[Journal search with pgvector]
    K --> L[Gemini response]
```

### Forecasting with limited history

The [forecasting service](backend/forecasting.py) selects the longest available window ending on the check-in date. A gap breaks the sequence. An anonymous request uses today’s check-in. For a signed-in user, the [history service](backend/history.py) can retrieve up to 27 prior days from Supabase.

The model uses physical, mental, dietary, risk and chronic component scores. The caller supplies these scores because the original scoring formulas and synthetic data generator are unavailable.

### Explainability and counterfactuals

The [PyTorch TFT](machine_learning/inference/complete_what_if.py) uses 28 observed days and a separate next-day prediction row. Variable Selection Networks (VSNs) assign weights to input features. Temporal attention assigns weights to past days.

The [recommendation endpoint](backend/prediction_api.py) simulates changes to sleep, steps, exercise, water intake, stress, mood and social media use. It changes one input at a time, reruns the TFT and ranks up to three scenarios by predicted improvement.

For example, setting sleep to eight hours on each of those seven days changes the sample forecast by **+0.51 points**. This measures the model’s sensitivity. It cannot establish the effect of changing someone’s sleep.

### Retrieval-augmented generation (RAG)

The [chatbot](backend/chat_router.py) uses [Gemini embeddings](backend/rag_service.py) and Supabase pgvector to retrieve relevant logs, recommendations, profile details and medication entries for the authenticated account. Gemini uses the retrieved context to answer the question.

Run `make chat-demo` for a local keyword search over synthetic journal entries. Live vector search and answer generation require the [Supabase schema](supabase/schema.sql), server-side credentials and a valid user session. Follow the [integration guide](docs/API.md) and use synthetic test accounts. Live chat sends context to an external model.

## Model results

The [28-day benchmark](machine_learning/reports/model_comparison.json) uses distinct groups of 800 training, 100 validation and 100 test profiles. Each test profile contributes 18 next-day forecasts, for **1,800 test forecasts**. Lower mean absolute error (MAE) and root mean squared error (RMSE) are better. Both are measured in score points.

| Model | Validation MAE | Test MAE | Test RMSE |
| --- | ---: | ---: | ---: |
| **Ridge regression** | **2.479** | **2.378** | **2.967** |
| LSTM | 2.486 | 2.393 | 2.994 |
| XGBoost | 2.601 | 2.442 | 3.069 |
| Compact TFT | 2.564 | 2.464 | 3.103 |
| Seven-day average | 2.782 | 2.617 | 3.327 |

Ridge had the lowest validation MAE, so the API uses it for 28-day forecasts. Its test MAE was only 0.015 points lower than the LSTM’s in this single-seed experiment.

### Separate evaluations

- **Cold start.** In a [new-user simulation](machine_learning/reports/onboarding.json), the 1-, 3- and 7-day models reduced MAE by **3.55%** relative to a rolling average with the same available history.
- **Full TFT.** The [explainability model](machine_learning/reports/original_tft.json) used a chronological split within the same profiles. Across 18,000 test forecasts, it recorded an MAE of 3.181 points and an R² of 0.878. The seven-day average performed better on this split, with an MAE of 2.627.
- **Fitbit.** A [separate study](machine_learning/reports/fitbit_steps.json) forecast recorded step counts. The seven-day average performed best across 183 forecasts. The Fitbit data contains no equivalent of the synthetic lifestyle score.

See the [experiment notes](docs/EXPERIMENTS.md) for split dates, model configurations, leakage checks and limitations.

## Run the API

Start FastAPI with `make serve` or run the inference container with `docker compose up --build`. Open [interactive API documentation](http://127.0.0.1:8000/docs) or try the bundled sample from another terminal.

```sh
curl -sS 'http://127.0.0.1:8000/recommend?mode=demo' \
  -H 'Content-Type: application/json' \
  --data @docs/checkin.json
```

| Endpoint | Purpose |
| --- | --- |
| `POST /predict` | Return the next-day score, forecast date, model and history length. |
| `POST /recommend` | Compare component changes, or run TFT explanations with `mode=demo`. |
| `POST /chat/message` | Retrieve context and answer a signed-in user’s question. |

For personal history, send a Supabase access token in the `Authorization: Bearer <token>` header. A user ID alone cannot load history. Keep service keys in the server’s local `.env` file. See the [configuration template](.env.example) and [request examples](docs/API.md).

## Reproduce the experiments

Run these commands from the repository root after installation. The [Makefile](Makefile) lists the Python commands. See [training](machine_learning/training/), [inference](machine_learning/inference/) and [experiments](machine_learning/experiments/) for the implementations.

| Command | What it runs |
| --- | --- |
| `make lint test` | Ruff and offline tests for forecasting, model loading, evaluation and chat. |
| `make smoke` | Short CPU training runs for the LSTM autoencoder and TFT, followed by a demo. |
| `make pipeline` | Train the full TFT, export the best validation checkpoint and run explanations and scenarios. |
| `make explain` / `make what-if` | Inspect feature weights, temporal attention and simulated changes. |
| `make compare` / `make cold` | Refit the benchmark or short-history models and refresh their saved weights and reports. |
| `make eval-tft` | Evaluate the bundled full TFT on the original chronological split. |
| `make autoencoder` / `make embed` | Train a 30-day LSTM autoencoder or create a 128-dimensional profile embedding. |
| `make windows` / `make dense` | Compare history lengths or fit a dense regressor on the LSTM embeddings. |
| `make fitbit` / `make transfer` | Download the public Fitbit archive on first use and run step-count experiments. |
| `make runs` | List locally tracked MLflow experiments. |

For a shorter full-model run, use `make pipeline TFT_EPOCHS=2 ACCELERATOR=auto`. Training exports go to `machine_learning/results/`. Run `make demo-trained` to reuse the exported TFT. Only load checkpoints from trusted sources.
