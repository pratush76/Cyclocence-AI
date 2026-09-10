const IMD_LOGO = "https://lh3.googleusercontent.com/aida-public/AB6AXuBrdUc_GNkaUtXM8mvQCZ3GZBqk8PbLQET9NgLaRwYH7gdKs6KmKLHwPXwrXD5izvVQha-FwfXYOrQfTenzbKSD4SzKQG9AvKocv1F326Arj44gHK0Po_lUCY-6uHijqbG51Wb6BdN36M-27rJTHuMHYOvE3Yz6L7c5fjWycLVOIjCiJMC46-xT9sqzBGYzybSfwQCu5ahR9wB4UjPuuXNvAqSK57vp_KYYJzueAkmSe9hvrvKKYNut3A";

const AboutPage = () => {
  return (
    <main className="flex-grow w-full max-w-5xl mx-auto px-gutter py-container-margin space-y-10">
      {/* Hero */}
      <div className="bg-primary-container text-on-primary rounded-DEFAULT p-8 flex flex-col md:flex-row gap-8 items-center">
        <div className="flex-1">
          <p className="text-label-mono font-label-mono text-primary-fixed-dim uppercase tracking-widest mb-2">Ministry of Earth Sciences</p>
          <h1 className="text-headline-lg font-headline-lg text-on-primary mb-4">National Cyclone Monitoring &amp; Prediction System</h1>
          <p className="text-body-lg font-body-lg text-primary-fixed-dim">An integrated, AI-powered platform for real-time cyclone tracking, early warning, and disaster coordination — protecting millions of lives along India's coastline.</p>
        </div>
        <div className="w-32 h-32 flex-shrink-0">
          <img alt="IMD Logo" className="w-full h-full object-contain" src={IMD_LOGO} />
        </div>
      </div>

      {/* Key Stats */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-gutter">
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-4 text-center">
          <p className="text-headline-md font-headline-md text-primary font-bold">In Training</p>
          <p className="text-label-mono font-label-mono text-on-surface-variant mt-1">AI Model Architecture</p>
        </div>
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-4 text-center">
          <p className="text-headline-lg font-headline-lg text-primary">48h</p>
          <p className="text-label-mono font-label-mono text-on-surface-variant mt-1">Advance Warning Time</p>
        </div>
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-4 text-center">
          <p className="text-headline-lg font-headline-lg text-primary">24/7</p>
          <p className="text-label-mono font-label-mono text-on-surface-variant mt-1">Monitoring Coverage</p>
        </div>
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-4 text-center">
          <p className="text-headline-lg font-headline-lg text-primary">7500+</p>
          <p className="text-label-mono font-label-mono text-on-surface-variant mt-1">km Coastline Covered</p>
        </div>
      </div>

      {/* Mission */}
      <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-panel-padding">
        <h2 className="text-headline-md font-headline-md text-primary mb-4 border-b border-outline-variant pb-3">Our Mission</h2>
        <p className="text-body-lg font-body-lg text-on-surface-variant leading-relaxed">
          The India Meteorological Department (IMD) has been operational since 1875, providing meteorological services to India and neighboring countries. The National Cyclone Monitoring &amp; Prediction System is our flagship platform, combining INSAT-3D satellite data, Doppler Weather Radars, and cutting-edge AI/ML models to deliver life-saving early warnings.
        </p>
        <p className="text-body-lg font-body-lg text-on-surface-variant leading-relaxed mt-4">
          Our system processes over 2 million data points per hour from 550+ weather stations, 25 Doppler radars, and 3 active satellites, producing cyclone track and intensity forecasts every 3 hours.
        </p>
      </div>

      {/* Technology */}
      <div>
        <h2 className="text-headline-md font-headline-md text-primary mb-4">Technology Stack</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-gutter">
          <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-panel-padding">
            <span className="material-symbols-outlined text-primary text-3xl mb-3 block" style={{ fontVariationSettings: "'FILL' 1" }}>satellite_alt</span>
            <h3 className="text-label-bold font-label-bold text-primary uppercase tracking-wider mb-2">Satellite Systems</h3>
            <ul className="text-body-md font-body-md text-on-surface-variant space-y-1">
              <li>• INSAT-3D &amp; INSAT-3DR</li>
              <li>• Scatterometer Winds</li>
              <li>• SSMIS Microwave Imagery</li>
              <li>• GPS Radio Occultation</li>
            </ul>
          </div>
          <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-panel-padding">
            <span className="material-symbols-outlined text-primary text-3xl mb-3 block" style={{ fontVariationSettings: "'FILL' 1" }}>psychology</span>
            <h3 className="text-label-bold font-label-bold text-primary uppercase tracking-wider mb-2">AI/ML Models</h3>
            <ul className="text-body-md font-body-md text-on-surface-variant space-y-1">
              <li>• GFS &amp; ECMWF Ensemble</li>
              <li>• Deep Learning Track Models</li>
              <li>• HWRF Intensity Prediction</li>
              <li>• Multi-model Consensus</li>
            </ul>
          </div>
          <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-panel-padding">
            <span className="material-symbols-outlined text-primary text-3xl mb-3 block" style={{ fontVariationSettings: "'FILL' 1" }}>radar</span>
            <h3 className="text-label-bold font-label-bold text-primary uppercase tracking-wider mb-2">Ground Networks</h3>
            <ul className="text-body-md font-body-md text-on-surface-variant space-y-1">
              <li>• 25 Doppler Weather Radars</li>
              <li>• 550+ Surface Stations</li>
              <li>• Coastal Buoy Network</li>
              <li>• Ship &amp; Aircraft Reports</li>
            </ul>
          </div>
        </div>
      </div>

      {/* Contact */}
      <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-panel-padding">
        <h2 className="text-headline-md font-headline-md text-primary mb-4 border-b border-outline-variant pb-3">Emergency Contacts</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-gutter">
          <div>
            <p className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider">Emergency Helpline</p>
            <p className="text-headline-md font-headline-md text-primary mt-1">1070</p>
          </div>
          <div>
            <p className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider">NDMA Hotline</p>
            <p className="text-headline-md font-headline-md text-primary mt-1">1078</p>
          </div>
          <div>
            <p className="text-label-bold font-label-bold text-on-surface uppercase tracking-wider">IMD Headquarters</p>
            <p className="text-body-md font-body-md text-on-surface-variant mt-1">Mausam Bhavan, Lodi Road<br/>New Delhi - 110003</p>
          </div>
        </div>
      </div>
    </main>
  );
};

export default AboutPage;
