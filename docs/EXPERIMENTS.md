# HealthAI model evaluation

Training and evaluation run locally. The synthetic project dataset has 90,000 daily rows, 1,000 profiles and 90 consecutive days per profile. Its target is the sum of five constructed component scores. MAE is the average absolute difference between forecast and observation. Lower is better.

## Forecasting from the first check-in

We reserved 800 profiles for fitting, 100 for validation and 100 for testing with seed 42. No profile occurs in more than one group. Short-window Ridge models use the component scores and weekday of the most recent observation, plus a trailing average. Model fitting uses targets up to day 54.

In the [signup replay](../machine_learning/reports/onboarding.json), each test profile starts on day 72. We discard its earlier rows. The next 18 forecasts use the last 1, 3 or 7 observations depending on availability. The baseline averages exactly the same number of prior scores. We use the rounded API predictions.

| Test | Forecasts | MAE in points |
| --- | ---: | ---: |
| First check-in, Ridge | 100 | 2.9710 |
| Repeat the current score | 1,800 | 3.1351 |
| Matched rolling mean | 1,800 | 2.6838 |
| Ridge across signup windows | 1,800 | 2.5885 |

The difference is 0.0954 points, a relative reduction of 3.55% in this replay. The short replay does not reach the 28-day model. The same signup date for all profiles limits what can be inferred about other seasons.

## Four-model comparison

The [comparison script](../machine_learning/experiments/compare.py) builds input windows from the preceding 28 days of component scores and calendar features. The four fitted models learn the difference between the next score and the trailing seven-day average. Feature scaling uses only training windows. The input for the first test forecast spans days 45–72 and the target is day 73. Each future observation becomes available only after its forecast.

| Split | Profiles | Target days | Forecasts |
| --- | ---: | --- | ---: |
| Training | 800 | 29–54 | 20,800 |
| Validation | 100 | 55–72 | 1,800 |
| Test | 100 | 73–90 | 1,800 |

| Method | Validation MAE | Test MAE | Test RMSE |
| --- | ---: | ---: | ---: |
| Ridge | 2.479 | 2.378 | 2.967 |
| LSTM | 2.486 | 2.393 | 2.994 |
| XGBoost | 2.601 | 2.442 | 3.069 |
| Compact TFT | 2.564 | 2.464 | 3.103 |
| Seven-day mean | 2.782 | 2.617 | 3.327 |

Ridge had the lowest validation MAE. Its margin over LSTM is small. The service uses the exported Ridge coefficients once 28 consecutive observations are available. The [full comparison](../machine_learning/reports/model_comparison.json) includes sample counts and data hashes. The two neural networks trained for up to five CPU epochs with validation-based checkpoint selection. This is a fixed-budget, single-seed comparison. It does not establish a universal winner.

The compact TFT was trained from scratch for the comparison. The original 4.69-million-parameter TFT uses different inputs and had already seen the synthetic profiles during training. It remains the demo model. Its fitted transforms map previously unseen categories such as the spring season to an unknown category. That limits this demonstration. The API puts the latest check-in at the end of the encoder, appends a separate forecast date, and uses the model's own feature order for explanation weights.

## Independent real-world step forecasting

The additional step study uses the public [Fitbit Fitness Tracker Data](https://www.kaggle.com/datasets/arashnic/fitbit). The [original study archive](https://zenodo.org/records/53894) describes its collection. The April–May file contains 940 daily totals and 33 distinct tracker IDs. ID counts refer to file identifiers. The file has no HealthAI component scores. The measured target here is **next-day steps**. This experiment cannot validate the synthetic lifestyle score.

The [step experiment](../machine_learning/experiments/fitbit.py) checks the daily file hash, retains zero-step days, and excludes windows that span missing dates. A recorded zero may reflect non-wear. Each forecast uses seven consecutive observations. Five disjoint ID folds rotate through training, validation and test roles. Within each rotation, training targets precede the final 14 days. The next seven days are for validation and the last seven for testing. Each eligible ID contributes to the pooled test result once.

| Method | Test MAE in steps |
| --- | ---: |
| Seven-day mean | 2,944.64 |
| Ridge | 3,024.63 |
| Repeat today | 3,292.35 |

The [pooled test](../machine_learning/reports/fitbit_steps.json) covers 183 forecasts across 29 eligible IDs. The seven-day mean performed best. The small cohort and short observation period limit generalization. No private Supabase records were used.

## Reproducibility

Run `make experiments` and `make runs` from the project root. MLflow stores local runs under `mlruns/` with parameters, dataset digests and metrics. The names are `healthai-onboarding`, `healthai-28-day` and `healthai-fitbit-steps`. Use the run named `steps-5-fold` for the published Fitbit result. The JSON reports are versionable. The raw wearable archive, local tracking directory and secrets are excluded from Git and the container. For offline reproduction with a predownloaded archive, run `.venv/bin/python -m machine_learning.experiments.fitbit --archive /path/to/fitbit.zip`.

## Original TFT and the effect of the split

The [bundled TFT evaluation](../machine_learning/reports/original_tft.json) uses the original checkpoint and its fitted encoders. It uses a chronological split within the same 1,000 profiles. Days 1–54 are the training period, 55–72 validation and 73–90 test. On each forecast date the preceding 28 days are observed. The decoder receives calendar variables. The new target is a placeholder during inference.

| Model | Validation MAE | Test MAE |
| --- | ---: | ---: |
| Original TFT | 2.534 | 3.181 |
| Previous day | 3.189 | 3.087 |
| Prior seven-day average | 2.744 | 2.627 |

Each column covers 18,000 forecasts. The original TFT beats the weekly mean in validation and falls behind it in testing. The new season is one possible source of distribution shift. These results alone do not establish why performance changed. This is a different protocol from the compact TFT comparison.

The [training entry point](../machine_learning/training/tft_training.py) uses two LSTM layers, hidden size 256, four attention heads, MAE loss and early stopping on validation loss. It exports the best checkpoint from the new run. The bundled checkpoint retains its original learned parameters and transforms. A retraining run can produce different weights.

## Two LSTM tasks

The [autoencoder](../machine_learning/training/lstm_autoencoder.py) adapts the team's early Keras architecture. Three encoder LSTMs compress a 30-day window into a 128-dimensional vector. A repeat layer and three decoder LSTMs reconstruct the sequence. Training uses standardized inputs, MSE, Adam, early stopping and a learning-rate schedule. Keras uses its PyTorch backend here.

The old CSV used User_Id and Calories_Intake. The current columns are UserID and final_calories. Sleep_Quality and Work_Hours have no current equivalent, so the current encoder uses nine features. For an original-schema CSV, pass `--original-schema --csv path/to/file.csv` to the training module. It accepts User_Id and the original 11 measurements. This adaptation requires 30 complete days per profile, removes padding and fits the scaler using training profiles only. Use `--latest` to encode the latest window at export time.

The included encoder was trained anew on the first 30 days of 800 simulated profiles. Reconstruction used another 200 for validation. The [training metadata](../machine_learning/models/profile_encoder/preprocessing.json) records 20 epochs with the best validation MSE of 0.4052 at epoch 19. This is standardized reconstruction error. The original historical weights are unavailable.

The original dense head was missing. The [reconstruction](../machine_learning/experiments/embedding_regressor.py) freezes the encoder and fits a dense 64–32–1 regression network. It uses day 31 for fitting, day 55 for validation and day 73 for testing for the same profiles. Each input is the preceding 30 days. On 1,000 day-73 targets its [MAE was 4.700](../machine_learning/reports/embedding_regressor.json), versus 2.685 for the weekly average. The result is exploratory and does not reproduce the missing historical model.

The supervised 28-day LSTM in the four-model comparison has 32 hidden units and learns the residual over a weekly average. It uses a separate dataset split, loss and target. Neither the 128-value profile representation nor the supervised LSTM is used for semantic search. Chat uses 768-value text embeddings.

## Transfer to Fitbit

Run `make transfer` for a separate [28-day transfer study](../machine_learning/reports/fitbit_transfer.json). It changes the target to recorded steps and trains on synthetic profiles only. The inputs are past steps and weekday features. The resulting models are evaluated on 71 eligible windows from 26 external tracker IDs. Ridge MAE was 3,186.91 steps, compact TFT 3,220.39 and the rolling average 3,260.36. The small sample, ten zero targets and different history length limit comparisons to the seven-day Fitbit study. Neither step study validates the lifestyle score.
