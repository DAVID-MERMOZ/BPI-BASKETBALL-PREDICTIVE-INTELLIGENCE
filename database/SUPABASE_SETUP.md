# BPI central database — Supabase setup

This is the first infrastructure step for the shared BPI prediction/result ledger.

## What the schema stores

- Every prediction as an immutable row in `bpi_predictions`, including its fixture ID, halftime inputs, statistics, raw model output and model version.
- One provider result per fixture in `bpi_match_results`, separately from the prediction.
- The `bpi_learning_progress` view counts **distinct fixtures** only when a prediction exists and the final result is marked `verified`.
- The learning gate is fixed at 100 verified fixtures. Reaching 100 only unlocks an evaluation stage; it does not automatically retrain or deploy a model.

## Create the database

1. Create a Supabase project in the user's own account.
2. Open **SQL Editor** in that project.
3. Paste and run the complete contents of `database/schema.sql`.
4. Confirm that the tables `bpi_predictions`, `bpi_match_results` and view `bpi_learning_progress` exist.

## Connection secret (do not publish it)

The application and GitHub Actions will need a server-side PostgreSQL connection string named `DATABASE_URL`. Add it only to the relevant secret stores:
- GitHub repository: **Settings → Secrets and variables → Actions → New repository secret**.
- Streamlit app: **App settings → Secrets**.

Never commit the connection string, database password, service-role key, or API keys. Never paste them into a public issue or chat.

## Current implementation status

The schema and gate definition are groundwork only. The LIVE monitor is not yet writing to this database, and final-result polling is not yet enabled. Those integrations must be implemented and tested after the database has been created and a connection secret is configured. The DataSportsAPI fixture detail endpoint `GET /v2/fixtures/{id}` provides status and score; the collector must accept a score only when the provider marks the fixture finished and must retain the raw response for audit.

The model remains exploratory and uncalibrated. No learning or model update may occur before 100 verified fixtures and a separate chronological validation.
