# 🌪️ CycloSence-AI — National Cyclone Monitoring & Prediction System

[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688.svg?style=flat&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-19.2+-61DAFB.svg?style=flat&logo=react&logoColor=black)](https://react.dev/)
[![Vite](https://img.shields.io/badge/Vite-8.2+-646C99.svg?style=flat&logo=vite&logoColor=white)](https://vitejs.dev/)
[![TailwindCSS](https://img.shields.io/badge/TailwindCSS-3.4+-38B2AC.svg?style=flat&logo=tailwind-css&logoColor=white)](https://tailwindcss.com/)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**CycloSence-AI** is a state-of-the-art AI-driven meteorological tracking, cyclone trajectory forecasting, and real-time coastal alert intelligence platform. Designed to bridge official World Meteorological Organization (WMO) regional advisories with machine learning predictive modeling, CycloSence-AI delivers high-precision storm trajectory cones, atmospheric analysis, and actionable early warnings.

---

## 🌟 Key Features

* **🛰️ Multi-Source Observational Telemetry**: Ingests live storm fixes and meteorological advisories from leading global forecasting agencies including IMD, JTWC, JMA, RSMC La Réunion, BoM, and NHC/NOAA.
* **🧠 Machine Learning Trajectory Forecasting**: Multi-horizon predictive engine generating +6h, +12h, +24h, +48h, and +72h forecast coordinates and uncertainty cones trained on historical IBTrACS storm records.
* **🛡️ Dual-Track Integrity**: Seamlessly distinguishes and renders both official WMO RSMC agency advisory tracks and research ML ensemble tracks.
* **🗺️ Interactive Geospatial Weather Layers**: Built on Leaflet and Windy API, providing real-time visualization of wind vectors, sea surface temperature (SST), atmospheric pressure isobars, cloud radar, and storm eye coordinates.
* **🚨 Coastal Alert & Disaster Directives**: Real-time regional risk classification, storm surge probability indicators, and emergency evacuation guidelines.
* **📊 Historical Storm Replay & Model Validation**: Interactive archive for replaying historical cyclones and auditing forecasting accuracy against ground truth observations.

---

## 🏗️ System Architecture

```
                    ┌──────────────────────────────────────────────┐
                    │               React 19 Frontend              │
                    │   Vite • TailwindCSS • Leaflet • Windy API   │
                    └──────────────────────┬───────────────────────┘
                                           │ HTTP / REST Proxy
                                           ▼
                    ┌──────────────────────────────────────────────┐
                    │               FastAPI Backend                │
                    │      Uvicorn • Pydantic v2 • CORS API        │
                    └──────┬───────────────┬───────────────┬───────┘
                           │               │               │
       ┌───────────────────┴───┐   ┌───────┴───────┐   ┌───┴───────────────────┐
       │   Meteorology & API   │   │  ML Predictor │   │  Observational Feeds  │
       │  Windy Point Forecast │   │ Scikit-learn  │   │  IMD • JTWC • JMA     │
       │  Open-Meteo & NOAA    │   │ Multi-Horizon │   │  RSMC La Réunion      │
       └───────────────────────┘   └───────────────┘   └───────────────────────┘
```

---

## 📁 Repository Structure

```
.
├── backend/
│   ├── app/
│   │   ├── api/routes/          # API endpoints (health, cyclone, weather, alerts)
│   │   ├── core/                # App configuration, settings & error handlers
│   │   ├── ml/                  # Machine learning models, pipelines & inference
│   │   ├── schemas/             # Pydantic request/response models
│   │   ├── services/            # Meteorological services & cyclone detection
│   │   └── main.py              # FastAPI application entry point
│   ├── requirements.txt         # Python dependencies
│   └── run_backend.bat          # Backend startup script
├── src/
│   ├── components/              # UI components & weather controls
│   │   └── map/                 # Interactive cyclone maps & storm drawers
│   ├── pages/                   # Application pages (Live Map, Alerts, History)
│   ├── services/                # Axios API client integrations
│   ├── App.jsx                  # Main application router
│   └── main.jsx                 # React root entry point
├── public/                      # Static assets, icons, and sample data
├── .env.example                 # Environment configuration template
├── package.json                 # Node.js project manifest & scripts
├── tailwind.config.js           # Tailwind CSS styling configuration
└── vite.config.js               # Vite bundler configuration
```

---

## 🚀 Quick Start Guide

### Prerequisites
* **Node.js** v18+ and **npm**
* **Python** 3.10+
* **Git**

---

### 1. Clone the Repository
```bash
git clone https://github.com/phadtare185-svg/CycloSence-AI.git
cd CycloSence-AI
```

---

### 2. Backend Setup (FastAPI)

1. Open a terminal in the `backend/` directory:
   ```bash
   cd backend
   ```

2. Create and activate a Python virtual environment:
   * **Windows:**
     ```powershell
     python -m venv venv
     .\venv\Scripts\Activate.ps1
     ```
   * **macOS / Linux:**
     ```bash
     python3 -m venv venv
     source venv/bin/activate
     ```

3. Install required Python packages:
   ```bash
   pip install -r requirements.txt
   ```

4. Configure environment variables:
   ```bash
   cp .env.example .env
   ```

5. Start the backend development server:
   ```bash
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```

* **Interactive Swagger UI:** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
* **API Health Check:** [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)

---

### 3. Frontend Setup (React + Vite)

1. Open a new terminal in the project root:
   ```bash
   npm install
   ```

2. Start the Vite development server:
   ```bash
   npm run dev
   ```

3. Open your browser and navigate to:
   ```
   http://localhost:5173
   ```

---

## 📡 API Overview

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health status, environment, and ML engine readiness |
| `GET` | `/api/cyclone/current` | Active storm systems, current intensity, and eye coordinates |
| `GET` | `/api/cyclone/track` | Historical fixes, official forecasts, and ML predicted cones |
| `GET` | `/api/weather` | Live atmospheric parameters, sea surface temp, and wind speeds |
| `GET` | `/api/alerts` | Regional emergency directives and coastal risk classifications |
| `GET` | `/api/historical` | Filterable archive of historical storms and trajectory logs |

---

## 🛠️ Technology Stack

* **Frontend**: React 19, Vite, Tailwind CSS, Leaflet, Lucide Icons
* **Backend**: FastAPI, Uvicorn, Pydantic v2, HTTPX
* **Machine Learning**: Scikit-Learn, Joblib, NumPy, Pandas
* **Meteorological Data**: Windy Forecast API, Open-Meteo, IBTrACS Historical Dataset

---

## 🤝 Contributing

Contributions are welcome! Please feel free to submit a Pull Request or open an issue for feature suggestions and bug reports.

1. Fork the Project
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`)
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the Branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

---

## 📄 License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
