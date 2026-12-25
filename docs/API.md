# Running the API and chatbot

Run `make serve` after installation. Use [Swagger UI](http://127.0.0.1:8000/docs) to inspect request schemas. `GET /` shows whether local forecasting is ready and whether RAG credentials are configured. It does not ping external services.

## Forecasts and explanations

```sh
API=http://127.0.0.1:8000
curl -sS -H 'Content-Type: application/json' --data @docs/checkin.json "$API/predict"
curl -sS -H 'Content-Type: application/json' --data @docs/checkin.json "$API/recommend?mode=demo"
```

| Mode | History | Meaning |
| --- | --- | --- |
| `auto`, unsigned | Current check-in | One-day Ridge. A submitted ID alone cannot load history. |
| `auto`, signed or `personal` | Verified account | Fetch up to 27 earlier days and append today's check-in. At 1–2, 3–6, 7–27 and 28 complete days, choose Ridge windows of 1, 3, 7 and 28 days respectively. |
| `demo` | Bundled synthetic reference | Override the last observed row with check-in values, append the next calendar date and forecast with the full TFT. The reference date controls the forecast. No user history reads or writes. |

For `/predict`, `forecast_score` and `forecast_date` describe tomorrow. On the Ridge paths, `final_score` is today's supplied rule score or the sum of the five supplied components. In the original demo display convention, `final_score` blends 60% TFT with 40% of a supplied `rule_based_score`. Without that optional query parameter it equals the TFT forecast. Keep the forecast separate from the observed value in storage.

For `/recommend`, `baseline_score` is the unmodified forecast. A positive `delta` is a difference in model output. On the Ridge path, the service changes one component by up to one point within its allowed range. On the demo path, it changes one input over the last seven observed days and holds the others fixed. `current_value` refers to the check-in and `previous_seven_day_mean` summarizes the original window. `days_ago=0` is the latest observation. Weights are relative within their own attention or variable-selection layer. The list contains up to three positive simulated changes. An empty list is valid.

## Optional personal history and retrieval

1. Create an empty Supabase development project and a synthetic test account. Review and run [schema.sql](../supabase/schema.sql) once in the SQL editor. It expects pgvector in the `extensions` schema. For an existing project, compare table columns, unique keys, grants and RPC signatures before adapting the script.
2. Copy `.env.example` to `.env` in the project root. Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for authenticated history. For vector search and indexing, add `SUPABASE_SERVICE_KEY` and `GEMINI_API_KEY` on the server. Restart the API. Configure `GEMINI_CHAT_MODEL` and `GEMINI_EMBED_MODEL` for the models available to your account. The embedding output is 768-dimensional. Rebuild stored embeddings if the embedding model changes.
3. Sign in with your client. Export the signed-in user's Supabase access token as `ACCESS_TOKEN` and their account UUID as `ACCOUNT_ID` in the client shell. In Swagger, use **Authorize** and enter the access token alone. Never send the service-role key to a client.
4. For multi-day forecasts, the client saves each observed day to `daily_logs` under the signed-in account. The API reads these rows. It does not insert the check-in into `daily_logs`. The embedding table is separate. Dates are local calendar dates, with `Asia/Kolkata` as the default when `checkin_date` is absent.

```sh
API=http://127.0.0.1:8000
curl -sS "$API/predict?mode=personal" -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' --data @docs/checkin.json

# Save the synthetic sample's log and simulated recommendations as embeddings.
curl -sS "$API/recommend?mode=personal" -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' --data @docs/checkin.json

# After indexing completes, ask about a stored fact.
curl -sS "$API/chat/message" -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' \
  --data "{\"user_id\":\"$ACCOUNT_ID\",\"message\":\"How many steps were logged on 2026-04-30?\"}"
```

Check `retrieved_chunks` before interpreting the answer. Background indexing is best effort. Successful forecasting does not guarantee a successful embedding write. Repeated dates upsert the two document types. `POST /chat/embed/profile` replaces the verified user's profile. `POST /chat/embed/medication` replaces the record keyed by normalized medication name. Both require a matching user ID and bearer token.

### Retrieval and privacy

The server verifies the bearer token and rejects mismatched claimed IDs. A signed question is embedded for retrieval. PostgreSQL filters by the verified owner and orders by cosine distance. The server checks returned owners before sending up to five records, the submitted context and recent messages to Gemini. Unauthenticated chat requires a Gemini key and only uses supplied context. If retrieval fails, no stored snippets are included. Check the original records before relying on a summary. Similarity search does not establish a complete weekly history.

Use test data only. Signed recommendations may send log data for embedding. This sample lacks production controls such as rate limits, retention management and a credential rotation process. Before connecting a live database, verify isolation with two test accounts, including direct table access and cross-account requests. A 401 indicates missing or rejected authentication, 403 a mismatched account, 422 invalid input, 502 a generation failure and 503 an unavailable integration.

### Offline alternative

```sh
make chat-demo
.venv/bin/python -m machine_learning.inference.journal --interactive --user-id 100
```

This small TF-IDF lookup matches journal field names and prints dated synthetic observations. It has no external dependencies beyond installed Python packages. It cannot reason about a date range or generate free-form replies. The [chatbot contract tests](../tests/test_rag.py) exercise the Gemini and Supabase interfaces with test doubles.
