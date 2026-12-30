import { useState, useEffect } from 'react';
import { getHistoricalCyclones } from '../services/api';

const AMPHAN_ACTUAL = "https://lh3.googleusercontent.com/aida-public/AB6AXuDSXmdVYLCaRLaneGzUnTRUeFREYjFThA2x-l_vzq2GlvP2nXRDPKLsya23357sKUN84IFzq9JmXjIvw4yC2ZJLeiG06LE4uDWN2yZ_4qqK7XFAWKvu2Ztl2eBOGUGzOJwDjHoOxIiYS-XY7mmAMa6hRTa2xpsxiEI9ZspRBuqkzxblQyH09ryb888gojEuMxEGF1DjB_Mc5I6E4Th5clQVdHEMpaIr1-20D3YLTR2Oq3UkJUoEgu5Vbw";
const FANI_ACTUAL = "https://lh3.googleusercontent.com/aida-public/AB6AXuB5GbdjAexCM97rMpj76vgcxIpMtTx_PUvxAnxPzojEefgqBS_2z61u1P9x24yQv5OLAz2Fq_u-T6wfv7hF4mb9iLI-2Gz4hIBWUoaYYoliOq3K4618VBlj8iaW13qqMhAONqOJEAxuI1de2VpJEYNCKccZFtXLZPdp4tXF6QfiaK_bjXKZ4Oec0Yp600ewiPlCYicg1QddmULlylGPQE-DkJh9gjcZPX_TW9rGdWbBeU9qrig0x0IoJw";

// Legitimate historical storm archive records preserved as reference dataset
const FALLBACK_ARCHIVE = [
  {
    id: 'amphan-2020',
    name: 'Amphan',
    categoryCode: 'SuCS',
    categoryName: 'Super Cyclonic Storm (SuCS)',
    dates: 'May 16 - 21, 2020 • Bay of Bengal',
    region: 'Bay of Bengal',
    year: 2020,
    maxWind: '240 km/h',
    lowestPressure: '920 hPa',
    landfall: 'Bakkhali, West Bengal',
    actualTrack: AMPHAN_ACTUAL,
    modelVersion: 'Pending Training',
    predictionStatus: 'Awaiting ML Evaluation',
    predictionError: 'Not evaluated',
    borderPrimary: true,
  },
  {
    id: 'fani-2019',
    name: 'Fani',
    categoryCode: 'ESCS',
    categoryName: 'Extremely Severe (ESCS)',
    dates: 'April 26 - May 4, 2019 • Bay of Bengal',
    region: 'Bay of Bengal',
    year: 2019,
    maxWind: '215 km/h',
    lowestPressure: '932 hPa',
    landfall: 'Puri, Odisha',
    actualTrack: FANI_ACTUAL,
    modelVersion: 'Pending Training',
    predictionStatus: 'Awaiting ML Evaluation',
    predictionError: 'Not evaluated',
    borderPrimary: false,
  },
];

const HistoricalDataPage = () => {
  const [yearRange, setYearRange] = useState('Last 10 Years');
  const [region, setRegion] = useState('All Regions');
  const [category, setCategory] = useState('All');
  const [records, setRecords] = useState(FALLBACK_ARCHIVE);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let isCancelled = false;

    const loadRecords = async () => {
      setLoading(true);
      try {
        const data = await getHistoricalCyclones({ region, category });
        if (!isCancelled && Array.isArray(data) && data.length > 0) {
          // Normalize backend records
          setRecords(
            data.map((r) => ({
              id: r.id,
              name: r.name,
              categoryCode: r.category_code,
              categoryName: r.category_name,
              dates: r.dates,
              region: r.region,
              year: r.year,
              maxWind: r.max_wind_kmh,
              lowestPressure: r.lowest_pressure_hpa,
              landfall: r.landfall_point,
              actualTrack: r.actual_track_url || AMPHAN_ACTUAL,
              modelVersion: 'Pending Training',
              predictionStatus: 'Awaiting ML Evaluation',
              predictionError: 'Not evaluated',
              borderPrimary: r.border_primary,
            }))
          );
        }
      } catch (_) {
        // Kept on fallback archive
      } finally {
        if (!isCancelled) setLoading(false);
      }
    };

    loadRecords();
    return () => {
      isCancelled = true;
    };
  }, [region, category]);

  const currentYear = new Date().getFullYear();

  const filteredRecords = records.filter((record) => {
    const recYear = Number(record.year);
    if (yearRange === 'Last 10 Years' && !Number.isNaN(recYear)) {
      if (recYear < currentYear - 10) return false;
    } else if (yearRange === '2010 - 2020' && !Number.isNaN(recYear)) {
      if (recYear < 2010 || recYear > 2020) return false;
    }
    if (category && category !== 'All' && category !== 'All Categories') {
      if (record.categoryName !== category && record.categoryCode !== category) {
        return false;
      }
    }
    if (region && region !== 'All Regions' && region !== 'All') {
      if (record.region !== region) {
        return false;
      }
    }
    return true;
  });

  return (
    <main className="flex-1 overflow-y-auto p-container-margin">
      <div className="max-w-7xl mx-auto space-y-container-margin">
        <div>
          <h2 className="text-headline-lg font-headline-lg text-primary">National Cyclone Monitoring &amp; Prediction System</h2>
          <p className="text-body-lg font-body-lg text-on-surface-variant mt-1">
            Historical Archive &amp; Ground Truth Evaluation
          </p>
        </div>

        {/* Filter Panel */}
        <div className="bg-surface-container-lowest border border-outline-variant p-panel-padding rounded-DEFAULT flex flex-col md:flex-row gap-component-gap-md items-end">
          <div className="flex-1 w-full space-y-unit">
            <label className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider block text-xs">Year Range</label>
            <select
              value={yearRange}
              onChange={(e) => setYearRange(e.target.value)}
              className="w-full bg-surface-bright border border-outline-variant rounded p-2 text-body-md font-body-md focus:border-primary focus:ring-1 focus:ring-primary outline-none"
            >
              <option value="Last 10 Years">Last 10 Years</option>
              <option value="2010 - 2020">2010 - 2020</option>
              <option value="All Time">All Time</option>
            </select>
          </div>
          <div className="flex-1 w-full space-y-unit">
            <label className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider block text-xs">Region</label>
            <select
              value={region}
              onChange={(e) => setRegion(e.target.value)}
              className="w-full bg-surface-bright border border-outline-variant rounded p-2 text-body-md font-body-md focus:border-primary focus:ring-1 focus:ring-primary outline-none"
            >
              <option value="All Regions">All Regions</option>
              <option value="Bay of Bengal">Bay of Bengal</option>
              <option value="Arabian Sea">Arabian Sea</option>
            </select>
          </div>
          <div className="flex-1 w-full space-y-unit">
            <label className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider block text-xs">Category</label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full bg-surface-bright border border-outline-variant rounded p-2 text-body-md font-body-md focus:border-primary focus:ring-1 focus:ring-primary outline-none"
            >
              <option value="All">All Categories</option>
              <option value="Super Cyclonic Storm (SuCS)">Super Cyclonic Storm (SuCS)</option>
              <option value="Extremely Severe (ESCS)">Extremely Severe (ESCS)</option>
              <option value="Very Severe (VSCS)">Very Severe (VSCS)</option>
              <option value="Severe Cyclonic Storm (SCS)">Severe Cyclonic Storm (SCS)</option>
            </select>
          </div>
        </div>

        {/* Data List */}
        <div className="space-y-component-gap-md">
          {filteredRecords.length === 0 ? (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-8 text-center">
              <span className="material-symbols-outlined text-4xl text-on-surface-variant mb-2">filter_alt_off</span>
              <p className="text-headline-md font-headline-md text-primary">No Historical Records Found</p>
              <p className="text-body-md font-body-md text-on-surface-variant mt-1">
                No recorded cyclones matched the applied filter criteria. Try adjusting the category or region.
              </p>
            </div>
          ) : (
            filteredRecords.map((record) => (
              <div
                key={record.id}
                className={`bg-surface-container-lowest border border-outline-variant rounded-DEFAULT flex flex-col xl:flex-row overflow-hidden hover:border-primary transition-colors ${
                  record.borderPrimary ? 'border-l-2 border-l-primary' : ''
                }`}
              >
                <div className="flex-1 p-panel-padding border-b xl:border-b-0 xl:border-r border-outline-variant">
                  <div className="flex justify-between items-start mb-4">
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <h3 className="text-headline-md font-headline-md text-primary font-bold">{record.name}</h3>
                        <span className="px-2 py-0.5 bg-surface-variant text-on-surface-variant border border-outline-variant text-label-mono font-label-mono text-[10px] rounded">
                          {record.categoryCode}
                        </span>
                      </div>
                      <p className="text-body-md font-body-md text-on-surface-variant">{record.dates}</p>
                    </div>
                    <div className="text-right">
                      <p className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider text-xs">Peak Sustained Wind</p>
                      <p className="text-body-lg font-body-lg font-bold text-on-surface">
                        {record.maxWind}
                      </p>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-4 mt-6">
                    <div className="bg-surface-bright p-3 border border-outline-variant rounded">
                      <p className="text-label-mono font-label-mono text-on-surface-variant uppercase text-xs">Central Pressure</p>
                      <p className="text-body-md font-body-md text-on-surface mt-1 font-semibold">{record.lowestPressure}</p>
                    </div>
                    <div className="bg-surface-bright p-3 border border-outline-variant rounded">
                      <p className="text-label-mono font-label-mono text-on-surface-variant uppercase text-xs">Landfall Point</p>
                      <p className="text-body-md font-body-md text-on-surface mt-1 font-semibold">{record.landfall}</p>
                    </div>
                  </div>
                  <div className="mt-4 pt-3 border-t border-outline-variant/60 flex items-center justify-between text-xs font-label-mono text-on-surface-variant">
                    <span>Model Version: <strong className="text-secondary">{record.modelVersion}</strong></span>
                    <span>Prediction Error: <strong className="text-secondary">{record.predictionError}</strong></span>
                  </div>
                </div>

                <div className="xl:w-[500px] bg-surface-container-low p-panel-padding flex flex-col justify-between">
                  <div>
                    <div className="flex justify-between items-center mb-3">
                      <h4 className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider text-xs">
                        Evaluation Telemetry
                      </h4>
                      <div className="flex items-center gap-1 bg-surface-bright border border-outline-variant px-2 py-0.5 rounded text-xs font-label-mono text-secondary">
                        <span className="material-symbols-outlined text-[14px]">psychology</span>
                        <span>{record.predictionStatus}</span>
                      </div>
                    </div>
                    <div className="border border-outline-variant rounded overflow-hidden relative group h-[160px]">
                      <div className="absolute inset-0 z-10 bg-gradient-to-t from-black/70 via-transparent to-transparent flex items-end p-2">
                        <span className="text-label-mono font-label-mono text-white text-[11px] uppercase">
                          Observed Ground Truth Track ({record.name} {record.year})
                        </span>
                      </div>
                      <div className="w-full h-full bg-cover bg-center" style={{ backgroundImage: `url('${record.actualTrack}')` }}></div>
                    </div>
                  </div>

                  <p className="text-xs font-label-mono text-on-surface-variant mt-3">
                    Model evaluation and trajectory validation error scores will be calculated automatically upon completion of ML training.
                  </p>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </main>
  );
};

export default HistoricalDataPage;
