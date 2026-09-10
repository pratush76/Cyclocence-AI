import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import AlertStrip from './components/AlertStrip';
import Navbar from './components/Navbar';
import Footer from './components/Footer';
import HomePage from './pages/HomePage';
import LiveMapPage from './pages/LiveMapPage';
import TrackCyclonePage from './pages/TrackCyclonePage';
import HistoricalDataPage from './pages/HistoricalDataPage';
import AlertsPage from './pages/AlertsPage';
import AboutPage from './pages/AboutPage';
import LoginPage from './pages/LoginPage';
import LiveMapErrorBoundary from './components/LiveMapErrorBoundary';

/* Scroll to top on route change */
function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);
  return null;
}

/* Main layout for most pages (with shared navbar/footer) */
function MainLayout({ children, footerVariant = 'default', bodyClass = '' }) {
  return (
    <div className={`bg-background text-on-background min-h-screen flex flex-col antialiased ${bodyClass}`}>
      <AlertStrip />
      <Navbar />
      {children}
      <Footer variant={footerVariant} />
    </div>
  );
}

/* Live Map has a special full-height layout */
function LiveMapLayout() {
  return (
    <div className="bg-surface text-on-surface font-body-md h-screen flex flex-col overflow-hidden">
      <AlertStrip />
      <Navbar />
      <LiveMapErrorBoundary>
        <LiveMapPage />
      </LiveMapErrorBoundary>
    </div>
  );
}

/* Track Cyclone has a full-height overflow-hidden layout */
function TrackCycloneLayout() {
  return (
    <div className="bg-surface text-on-surface font-body-md text-body-md h-screen overflow-hidden flex flex-col">
      <AlertStrip />
      <Navbar />
      <TrackCyclonePage />
      <Footer variant="compact" />
    </div>
  );
}

function App() {
  return (
    <BrowserRouter>
      <ScrollToTop />
      <div className="page-enter">
        <Routes>
          {/* Home */}
          <Route path="/" element={
            <MainLayout>
              <HomePage />
            </MainLayout>
          } />

          {/* Live Map — full-height layout */}
          <Route path="/live-map" element={<LiveMapLayout />} />

          {/* Track Cyclone — full-height layout */}
          <Route path="/track-cyclone" element={<TrackCycloneLayout />} />

          {/* Historical Data */}
          <Route path="/historical-data" element={
            <MainLayout footerVariant="minimal">
              <HistoricalDataPage />
            </MainLayout>
          } />

          {/* Alerts */}
          <Route path="/alerts" element={
            <MainLayout footerVariant="alerts">
              <AlertsPage />
            </MainLayout>
          } />

          {/* About */}
          <Route path="/about" element={
            <MainLayout>
              <AboutPage />
            </MainLayout>
          } />

          {/* Login — completely different layout */}
          <Route path="/login" element={<LoginPage />} />
        </Routes>
      </div>
    </BrowserRouter>
  );
}

export default App;
