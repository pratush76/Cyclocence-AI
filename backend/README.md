# Cyclone AI — Backend API (FastAPI)

Production-ready, scalable Python FastAPI backend for the **National Cyclone Monitoring & Prediction System** (IMD). Designed to power real-time weather feeds, cyclone telemetry, regional alerts, and future machine learning trajectory & intensity prediction models.

---

## Architecture Overview

```
backend/
├── .env                  # Local environment configuration (DO NOT commit secrets)
├── .env.example          # Environment template with documentation
├── requirements.txt      # Python dependencies
├── README.md             # This guide
└── app/
    ├── __init__.py
    ├── main.py           # FastAPI application entry point, CORS, and error handlers
    ├── api/
    │   ├── __init__.py
    │   ├── router.py     # Master router registering all /api endpoints
    │   └── routes/       # Endpoint controllers
    │       ├── __init__.py
    │       ├── health.py       # GET /api/health
    │       ├── weather.py      # GET /api/weather
    │       ├── cyclone.py      # GET /api/cyclone/current & /api/cyclone/track
    │       ├── alerts.py       # GET /api/alerts
    │       └── historical.py   # GET /api/historical
    ├── core/             # Configuration & exception handlers
    │   ├── __init__.py
    │   ├── config.py     # Pydantic Settings reading .env
    │   └── exceptions.py # Domain exception hierarchy
    ├── models/           # Database models (for future DB persistence)
    │   └── __init__.py
    ├── schemas/          # Pydantic request/response validation models
    │   ├── __init__.py
    │   ├── alerts.py
    │   ├── common.py
    │   ├── cyclone.py
    │   ├── historical.py
    │   └── weather.py
    ├── services/         # Business logic decoupled from routes
    │   ├── __init__.py
    │   ├── alert_service.py
    │   ├── cyclone_service.py
    │   ├── historical_service.py
    │   ├── weather_service.py
    │   └── windy_service.py   # Isolated Windy API client
    ├── ml/               # Machine learning prediction architecture
    │   ├── __init__.py
    │   └── prediction_service.py # Scaffolding for model inference & versioning
    └── utils/            # Helper utilities
        ├── __init__.py
        └── validation.py # Coordinate & input validators
```

---

## Setup & Quick Start

### Step 1: Open a Terminal in the `backend/` directory

```powershell
cd "c:\Users\DELL\Desktop\cycone AI souce code\backend"
```

### Step 2: Create a Python Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```
*(If script execution is disabled in PowerShell, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first).*

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### Step 3: Install Required Dependencies

```powershell
pip install -r requirements.txt
```

### Step 4: Configure the Environment (`.env`)

A default `.env` file is already created. You can customize settings or configure the Windy API key whenever you are ready:

```ini
APP_ENV=development
APP_DEBUG=true
APP_HOST=0.0.0.0
APP_PORT=8000
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173

# When you obtain a Windy API key, insert it here:
WINDY_API_KEY=
WINDY_API_BASE_URL=https://api.windy.com/api/point-forecast/v2

# Future ML models directory
ML_MODELS_DIR=./ml_models
ML_DEFAULT_MODEL=cyclone_track_v1
```

### Step 5: Start the Development Server

Using **Uvicorn** with automatic code reloading:

```powershell
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Once running, access:
* **Interactive OpenAPI Swagger Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)
* **ReDoc Documentation:** [http://localhost:8000/redoc](http://localhost:8000/redoc)
* **Health Check:** [http://localhost:8000/api/health](http://localhost:8000/api/health)

---

## Available API Endpoints

| Method | Endpoint | Description | Query Parameters |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | System health, environment, Windy status, ML status | None |
| `GET` | `/api/weather` | Current atmospheric conditions & ocean temperatures | `lat` (float), `lon` (float), `location` (str) |
| `GET` | `/api/cyclone/current` | List of all actively monitored storm systems | None |
| `GET` | `/api/cyclone/track` | Chronological forecast track points & cone polygon | `cyclone_id` (optional str) |
| `GET` | `/api/alerts` | Regional emergency directives & coastal warning levels | None |
| `GET` | `/api/historical` | Filterable archive of past storms & track accuracy | `region`, `category`, `year` |

---

## Future Machine Learning (ML) Integration

The `app/ml/prediction_service.py` module is architected specifically to support future model additions without changing route handlers or frontend contracts:

1. **Model Weights:** Store trained `.pt`, `.onnx`, or `.pkl` weight files in `backend/ml_models/`.
2. **Preprocessing Pipeline:** Implement `preprocess_dataset()` to normalize meteorological rasters and coordinate sequences.
3. **Inference Handlers:**
   * `predict_trajectory()`: Takes historical positions (T-0, T-6, T-12) and predicts 24h, 48h, 72h cones.
   * `predict_intensity()`: Predicts peak wind speeds and central pressure.
4. **Versioning:** The service exposes `model_version` in response metadata for auditable ensemble tracking.
