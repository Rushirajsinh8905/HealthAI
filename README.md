# HealthAI — Explainable Health Score Forecasting

[![Offline model and API checks](https://github.com/Rushirajsinh8905/HealthAI/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/Rushirajsinh8905/HealthAI/actions/workflows/checks.yml)

HealthAI forecasts tomorrow’s lifestyle score from a single check-in or up to 28 days of history. You can also explore which features and days a Temporal Fusion Transformer (TFT) weighted most, simulate changes to a past week, and ask a chatbot about your saved journal entries.

On **1,800 held-out synthetic forecasts**, Ridge regression reduced mean absolute error by **9.14%** compared with a seven-day average. The API uses Ridge for personal forecasts and the full TFT for a separate explainability demo.

[Quick start](#quick-start) · [Pipeline](#how-it-works) · [Results](#model-results) · [Explainability](#explainable-ai) · [Chatbot](#rag-chatbot) · [API](#run-the-api) · [Training](#reproduce-the-experiments)

> [!NOTE]
> This research prototype uses **90,000 AI-generated records from 1,000 simulated profiles**. The score is a constructed index. The forecasts and simulated recommendations have no clinical validation.

## Quick start

Use Git, Python 3.11 and Make. The repository includes the dataset and trained weights. After installation, the examples run locally on CPU without a database or API credentials.

```sh
git clone https://github.com/Rushirajsinh8905/HealthAI.git
cd HealthAI
make install
make demo
```

Without Make, activate a Python 3.11 virtual environment and run `python -m pip install -r requirements-dev.txt` followed by `python -m machine_learning.demo`.

### Follow one check-in

The [sample request](docs/checkin.json) reports 30 physical, 12 mental, 18 dietary, 10 risk and 4 chronic points. These add up to **74.00 today**. The demo sends the same check-in through two paths.

| Path | History used | Forecast date | Predicted score |
| --- | --- | --- | ---: |
| One-day Ridge | The submitted check-in only | 1 May 2026 | **76.62** |
| Full TFT demo | Check-in fields overlaid on the latest day of synthetic profile 100 | 31 March 2024 | **81.94** |

The TFT demo uses the synthetic profile’s 28-day history and calendar, which explains the different dates. Run `make benchmark` to compare models on the **same** history and target date.

Inspect the [sample response](docs/example_output.json) or open `machine_learning/results/demo.json` after running the demo.

## How it works

FastAPI handles requests. The forecasting code uses scikit-learn and PyTorch, while the chatbot uses Gemini and Supabase pgvector. The diagram follows a check-in through the two forecast paths.

```mermaid
flowchart TD
    A["Daily check-in"] --> B{"FastAPI request mode"}
    B -->|"Auto or personal"| C["Count consecutive observations"]
    H["Verified Supabase history"] -->|"Up to 27 prior days"| C
    C --> D["Ridge · 1, 3, 7 or 28 days"]
    D --> E["Forecast and component sensitivity"]
    B -->|"Demo"| F["28-day synthetic history"]
    F --> G["Full Temporal Fusion Transformer"]
    G --> I["Feature weights and temporal attention"]
    G --> J["Ranked what-if scenarios"]
```

### 1. Prepare the data

The [dataset](data/README.md) contains 44 columns and 90 consecutive days per profile, from 1 January to 30 March 2024. Each row represents one profile on one date. The five supplied component scores sum to `Health_Score`, with a maximum of 100 points under the API schema.

The [data loader](machine_learning/inference/complete_what_if.py) sorts observations by user and date, checks for gaps and duplicate dates, and builds a time index within each profile. It assigns missing categories a separate label and rejects missing numeric observations. Calendar features include weekday, weekend status and month.

The original generator and formulas for deriving component scores from raw habits are unavailable. The pipeline starts from the supplied CSV, and the personal API expects callers to supply those five scores.

### 2. Build next-day training examples

A sliding window turns each timeline into supervised examples.

```text
Observed days  1–28  →  Predict day 29
Observed days  2–29  →  Predict day 30
Observed days 45–72  →  Predict day 73  (first test target)
```

Tomorrow’s component scores would reveal the target by simple addition. The pipeline uses measurements only through today. The TFT decoder receives a separate row for tomorrow with known calendar information.

A [leakage test](tests/test_benchmarks.py) changes a target-day component and its total score. It checks that the label changes while the input window and seven-day baseline stay identical.

### 3. Train and compare the models

The [comparison script](machine_learning/experiments/compare.py) gives all four models the same 28 × 7 input window. Each day contains five component scores standardized using training data and two weekday features. Encoding the weekday as sine and cosine preserves the weekly cycle, keeping Sunday close to Monday.

Each model learns a **correction to the previous seven-day average**. At inference, the service adds the predicted correction to that average.

| Model | How it processes the history |
| --- | --- |
| Ridge regression | Fits a regularized linear model to 196 values from the flattened window. |
| XGBoost | Fits boosted decision trees to the same 196 values. |
| Long Short-Term Memory (LSTM) | Reads the sequence with 32 hidden units and predicts from the final hidden state. |
| Compact TFT | Combines recurrent processing and attention using a hidden size of 16 and two attention heads. |

The [full TFT](machine_learning/training/tft_training.py) also receives static attributes such as age and height, past observations such as sleep and stress, and calendar features known in advance. Variable Selection Networks weight the inputs, LSTM layers process the sequence, and attention combines information from earlier days to predict the next score.

<details>
<summary>Full TFT training settings and the separate LSTM autoencoder</summary>

The PyTorch Forecasting training script uses a 28-day encoder, a one-day prediction horizon, hidden size 256, two LSTM layers, four attention heads and 0.1 dropout. It minimizes mean absolute error with a learning rate of 0.001 and batches of 128. Training runs for up to 50 epochs with early stopping. The export contains the best validation weights and the fitted preprocessing settings.

A separate [LSTM autoencoder](machine_learning/training/lstm_autoencoder.py) compresses 30 days of nine numeric features into a 128-dimensional profile vector. It learns by reconstructing its input. The supervised LSTM above predicts a score, while the chatbot uses Gemini text embeddings.

</details>

### 4. Handle cold starts and gaps

The [history service](backend/history.py) verifies a signed-in account and reads up to 27 prior days from Supabase. The [forecasting service](backend/forecasting.py) adds today’s check-in, stops at the first missing date and selects the longest supported window.

| Consecutive days available | Selected model |
| --- | --- |
| 1–2 | 1-day Ridge |
| 3–6 | 3-day Ridge |
| 7–27 | 7-day Ridge |
| 28 or more | 28-day Ridge |

With ten consecutive days, the API uses the most recent seven. If yesterday is missing, only today counts. Unsigned requests in `auto` mode also use today alone.

The [short-history models](machine_learning/experiments/train_cold.py) predict the score directly from a rolling average, today’s five components and seven weekday indicators. In a [simulated signup](machine_learning/reports/onboarding.json) with 1,800 forecasts, they reduced mean absolute error by **3.55%** against a rolling average with the same available history.

## Model results

The [28-day benchmark](machine_learning/reports/model_comparison.json) separates profiles and target dates. Each test profile contributes 18 forecasts. After each forecast, the newly observed day becomes available for the next prediction.

| Split | Distinct profiles | Target days | Forecasts |
| --- | ---: | --- | ---: |
| Training | 800 | 29–54 | 20,800 |
| Validation | 100 | 55–72 | 1,800 |
| Test | 100 | 73–90 | 1,800 |

Mean absolute error (MAE) measures the average size of a miss in score points. Root mean squared error (RMSE) gives larger misses more weight. Lower values are better for both.

| Model | Validation MAE | Test MAE | Test RMSE |
| --- | ---: | ---: | ---: |
| **Ridge regression** | **2.479** | **2.378** | **2.967** |
| LSTM | 2.486 | 2.393 | 2.994 |
| XGBoost | 2.601 | 2.442 | 3.069 |
| Compact TFT | 2.564 | 2.464 | 3.103 |
| Seven-day average | 2.782 | 2.617 | 3.327 |

**Why serve Ridge?** It had the lowest validation MAE. On the test set it missed by 2.378 points on average, compared with 2.617 for the weekly baseline. Its advantage over LSTM was just 0.015 points. This experiment used one random seed and a five-epoch limit for the neural models.

<details>
<summary>Why the full TFT has different results</summary>

The [full TFT evaluation](machine_learning/reports/original_tft.json) forecasts later dates for the same 1,000 profiles seen during training. It uses more features and a larger model. Its 18,000 test forecasts yielded **3.181 MAE** and **0.878 R²**. The seven-day average performed better on that split, with an MAE of 2.627.

This experiment asks how well the model forecasts future dates for familiar profiles. The compact TFT benchmark tests different profiles as well as later dates. See the [experiment notes](docs/EXPERIMENTS.md) for both protocols.

</details>

## Explainable AI

The [explainable AI (XAI) code](machine_learning/inference/complete_what_if.py) reads the full TFT’s internal weights for each forecast. Here is what it reports for the sample prediction of **81.94**.

| Question | Mechanism | Result for the sample |
| --- | --- | --- |
| Which inputs received the most weight? | Variable Selection Networks (VSNs) | Sleep hours ranked first with a relative encoder weight of 13.40%. |
| Which historical days received the most attention? | Temporal attention | The observation eight days before the last check-in ranked first with a weight of 10.40%. |

Weights describe how the model processed this example. To measure how the forecast changes, the [recommendation endpoint](backend/prediction_api.py) runs counterfactual simulations.

### What if the past week had been different?

The demo tests sleep, steps, exercise, water intake, stress, mood and social media use. For each candidate value, it changes one feature across the last seven observed days, holds other inputs fixed and runs the TFT again. It keeps the best positive change per feature and returns up to three, ranked by the change in predicted score.

| Scenario applied separately | Change from 81.94 |
| --- | ---: |
| Set sleep to 8 hours per day | +0.51 |
| Set exercise to 30 minutes per day | +0.32 |
| Set stress to 3 out of 10 | +0.17 |

In the sleep scenario, the original weekly mean was 6.94 hours. Replacing those seven values with eight hours moves the forecast to approximately **82.45**. Related variables stay fixed, so some combinations may be unrealistic. These simulations measure model sensitivity and cannot establish a health benefit.

On the personal Ridge path, the API instead tests a change of up to one point in the physical, mental or diet component. The synthetic TFT demo never writes to a personal journal.

## RAG chatbot

The chatbot uses **retrieval-augmented generation (RAG)** to answer questions about saved records. For example, a user might ask, “How many steps did I log on 30 April?”

```mermaid
sequenceDiagram
    participant U as Signed-in user
    participant A as FastAPI
    participant S as Supabase
    participant G as Gemini
    U->>A: Question and access token
    A->>S: Verify session
    S-->>A: Account ID
    A->>G: Embed question
    G-->>A: Query vector
    A->>S: Search this account's records
    S-->>A: Up to five matching records
    A->>G: Question and retrieved context
    G-->>A: Answer
    A-->>U: Reply and retrieved record count
```

1. **Index records.** With retrieval configured, a verified `/recommend` request queues the daily log and simulated recommendations for indexing. Profile and medication updates use separate endpoints. The [embedding service](backend/rag_service.py) converts each text record into a 768-dimensional Gemini vector and stores it with the text and account ID in Supabase pgvector.
2. **Retrieve context.** The backend verifies the session and embeds the question. The [database function](supabase/schema.sql) filters by account ID and ranks records by cosine distance. The backend checks that every returned record belongs to that account.
3. **Generate an answer.** The [chat endpoint](backend/chat_router.py) passes the question, retrieved text and available conversation context to Gemini. It returns the reply and `retrieved_chunks`. If the matching sample entry is available, the answer can cite the 1,000 steps recorded on 30 April 2026.

Run `make chat-demo` for a local TF-IDF search over synthetic entries. Live retrieval uses Supabase and Gemini and sends context to an external model. Use synthetic test accounts and follow the [integration guide](docs/API.md).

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
| `POST /chat/message` | Answer a question with available context. Saved records require a verified session. |

For `mode=personal`, send a Supabase access token in the `Authorization: Bearer <token>` header. A user ID alone cannot load history. The client saves observed scores to `daily_logs`. The forecasting API reads those rows. Keep service keys in the server’s local `.env` file. See the [configuration template](.env.example) and [request examples](docs/API.md).

## Reproduce the experiments

Run these commands from the repository root after installation. Retraining with `make compare` or `make cold` replaces the associated model exports and reports. The [Makefile](Makefile) lists the Python commands. See [training](machine_learning/training/), [inference](machine_learning/inference/) and [experiments](machine_learning/experiments/) for the implementations.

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

## Limitations and next steps

- **Generalization.** The dataset covers only 90 days. Testing the same score on independent observations requires documented scoring rules and an appropriate dataset.
- **External evaluation.** The [Fitbit study](machine_learning/reports/fitbit_steps.json) evaluated next-day steps across 183 forecasts. The weekly mean performed best. Fitbit has no equivalent of the composite score, so its results apply only to step counts.
- **Journal coverage.** A handful of relevant entries can omit dates. Exact weekly totals would require a structured query over complete dated observations.
