# Synthetic lifestyle dataset

[health_lifestyle_dataset.csv](health_lifestyle_dataset.csv) is the AI-generated project dataset. The project owner identified Claude as the source. The generation prompt, generator implementation and original scoring rules are unavailable. The supplied snapshot is the reproducible starting point.

| Property | Value |
| --- | --- |
| Rows and columns | 90,000 × 44 |
| Profiles | 1,000 synthetic IDs, 90 consecutive rows each |
| Calendar | 2024-01-01 through 2024-03-30 |
| Primary key | `UserID` and `Date` |
| Daily target | `Health_Score`, the sum of physical, mental, diet, risk and chronic components within rounding tolerance |
| SHA-256 | `df7d38adc8e5345da9acc6d409c0d80f1936b4bf31304f918899dfcfe592c867` |

A user is a simulated profile. The dataset includes static attributes, lifestyle observations, dietary features, calendar variables and scores. The service expects the five component scores from the caller. It cannot infer their original formulas from these rows. Predicting the same day's score from its five components would expose the answer. The forecast therefore uses observations through day *t* to predict day *t + 1*.

All profiles share the same short calendar. The posture feature is constant, and synthetic relationships may be easier to learn than patterns in observed behavior. The TFT loader treats missing categorical entries, including strings interpreted as null by pandas, as a missing category. The scripts reject gaps in the synthetic reference histories. The personal API falls back to a shorter window after a gap.

The separate Fitbit experiments use public step counts. Their download cache is excluded from Git. Keep personal records and raw wearable archives outside the published tree.
