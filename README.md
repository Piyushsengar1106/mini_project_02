# CPSID — restaurant and supplier procurement

CPSID is a shared procurement platform for restaurants and suppliers. The current application includes account registration and JWT login, role/ownership checks, business profiles, supplier catalogues, deterministic offer matching, supplier acceptance and delivery status tracking, and a central registry for future AI models.

The project folder was empty at the start, so this implementation initializes the application in `backend/` and `frontend/`.

## Requirements

- Python 3.11 or later (tested source compatibility target: Python 3.11+)
- Node.js 20 or later and npm
- PostgreSQL for shared/production use; SQLite is the local default

## Run locally

### Backend

```powershell
cd E:\mini-project-001cpsid\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set `JWT_SECRET` in `backend/.env` to a unique random secret of at least 32 characters before using the API. The application has no embedded signing secret and rejects login token creation until this is configured. For PostgreSQL, set `DATABASE_URL` to a SQLAlchemy URL such as `postgresql+psycopg://user:password@localhost:5432/cpsid`. The app creates database tables on startup; the initial project uses SQLAlchemy metadata initialization (Alembic migrations can be introduced as schema evolution begins).

```powershell
uvicorn app.main:app --reload
```

The API runs at `http://localhost:8000`; interactive API documentation is at `http://localhost:8000/docs`.

### Frontend

```powershell
cd E:\mini-project-001cpsid\frontend
npm install
npm run dev
```

Vite serves the app at `http://localhost:5173`. Set `VITE_API_URL` if the API is hosted elsewhere; its default is `http://localhost:8000/api`. CORS origins are configured by `CORS_ORIGINS` in `backend/.env`.

## Core workflow

1. Register as a restaurant or supplier. Passwords require at least 10 characters.
2. A supplier adds ingredients with stock, unit, price, minimum order quantity, lead time, optional delivery capacity, and an optional pooled-quantity discount target.
3. Restaurants submit requirements with quantities, units, optional whole-rupee budgets, and delivery dates. Matching keeps units exact and does not silently convert ingredients or quantities.
4. Model 2 groups matching requirements from nearby restaurants using DBSCAN and Haversine distance. It ranks real supplier listings by whether a configured discount target is reached, discounted pooled cost, supplier distance, and lead time.
5. Each participating restaurant confirms the same supplier deal independently. CPSID sends the pooled order only when all restaurants have opted in, while creating separate orders and preserving each restaurant's account ownership.
6. The supplier reviews and accepts those orders. Model 3 can optimize accepted orders into capacity-checked multi-stop routes through VROOM/OpenRouteService. The supplier updates each order through preparing, dispatched, and delivered.

Supplier ranking uses transparent feasibility checks and rules rather than another trained model. Model 2's DBSCAN clustering is an unsupervised ML algorithm. Model 3 produces route plans but does not operate couriers or confirm physical delivery.

The new `listing_volume_discounts` and `cooperative_pool_deals` tables are created by the existing SQLAlchemy metadata initialization. Existing tables and records are not replaced.

## AI model registry and installation

The YAML registry lives at `backend/model_configs/model_registry.yaml`. The designated artifact folders are:

- `backend/models/model_1_demand_forecasting/`
- `backend/models/model_2_order_pooling/`
- `backend/models/model_3_route_optimization/`
- `backend/models/model_4_future/`

The registry supports an explicit adapter per entry, cached in process after reload. Only adapters selected from the application's built-in allowlist are initialized; arbitrary Python files in `backend/models/` are never imported. `joblib` artifacts use pickle semantics, so only load artifacts from a trusted source.

### Model 1: demand forecasting

Copy your trusted pipeline to `backend/models/model_1_demand_forecasting/model_1_random_forest.joblib`. The path is already registered and stable. The configured feature names and order are `Outlet`, `ProductId`, `Lag_1`, `Lag_7`, `Rolling_Mean_7`, `Rolling_Mean_14`, `DayOfWeek`, `Month`, `DayOfYear`; the target is `Units_Sold`. The forecasting adapter validates every field, rejects extra fields, preserves the feature names/order in a DataFrame, and returns the pipeline's actual prediction. It does not train or fabricate predictions. `model_metadata.json` and `evaluation_results.csv` may be stored beside the artifact for reference; the live adapter does not infer production accuracy from those files.

Historical evaluation values displayed in CPSID (MAE 0.5866, RMSE 0.7535, WAPE 39.94%) are historical only and do not guarantee production accuracy. A product forecast does not produce ingredient demand. Recipe-based ingredient calculations require a separate implementation with validated recipes and unit conversions.

### Model 2: cooperative order pooling

Model 2 clusters nearby restaurant requirements using DBSCAN and Haversine distance, then uses explicit stock, unit, MOQ, capacity, budget, due-date, distance, and supplier discount rules to rank real supplier offers. This combines unsupervised ML clustering with transparent business-rule ranking; supplier ranking is not a separate trained model artifact. Each restaurant opts in independently before the pooled order is sent.

### Model 3: delivery route optimization

Model 3 assigns supplier orders to configured vehicles and delegates route optimization to the configured VROOM/OpenRouteService service. Provider credentials/configuration can be loaded while the external service is unreachable; a successful live route request still depends on valid credentials and network access. The registry state is not a live ORS connectivity guarantee.

Model 4 remains future/unimplemented and unavailable until a genuine implementation and required artifacts exist.

### Cooperative purchasing presentation walkthrough

1. Create two Restaurant accounts and one or more Supplier accounts. Set latitude and longitude in each business profile.
2. As a Supplier, publish the same standardized ingredient and unit, sufficient stock/capacity, delivery lead time, and a pooled quantity discount target.
3. As each Restaurant, post an open requirement for that ingredient and delivery date. Choose quantities that together meet the supplier's target.
4. Open **Model status → Location-based ingredient pooling**, set a radius containing both restaurants, then run pooling. The screen displays pooled totals and ranked eligible supplier options.
5. Each restaurant separately chooses **Choose & confirm** for the same supplier. The first sees pending confirmations; only after all participants confirm does CPSID create account-specific orders and send them to the supplier at the target discount.
6. The supplier accepts the orders in **Orders**, configures vehicles, and runs route optimization when VROOM/OpenRouteService is reachable. Update each order's delivery status as fulfilment progresses.

### Adding or reloading a model

1. Copy a trusted trained artifact into its designated model folder.
2. Register its stable name, purpose, path, version, enabled flag, adapter, and input/output schemas in `backend/model_configs/model_registry.yaml`.
3. Implement or select a built-in adapter in `backend/app/services/ai/` that validates inputs and outputs and loads the relevant trusted format. Do not add a user-controlled import path to YAML.
4. Restart the API if its registry/adapter code changed, then sign in and call `POST /api/ai/models/reload` (or use **Reload & health check** on the AI model status page).
5. Check `GET /api/ai/models` and confirm `Available` with a passed adapter health check before calling a prediction endpoint.

Reload is explicit; models are not retrained automatically. Loaded instances are reused until reload or process restart. Registry statuses are `Available`, `Not Installed`, `Disabled`, or `Error`.

## Tests

From `backend/`, install dependencies and run:

```powershell
pytest
```

The test suite exercises authentication, role controls, procurement matching/order transitions, registry status/reload, missing artifacts, and forecasting input validation. Local SQLite defaults to `backend/cpsid.db`; use a separate test database for isolated runs.

### Catalogue administrator

Public registration intentionally permits only Restaurant and Supplier roles. After initializing the database and configuring `backend/.env`, create a catalogue reviewer from the backend directory with `python create_admin.py`. The script prompts for credentials without putting the password in shell history. Sign in using the Administrator account type; it can access the catalogue review screen and the existing admin-only verification endpoints.
