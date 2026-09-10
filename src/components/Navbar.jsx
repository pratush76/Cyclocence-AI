import { NavLink, Link } from 'react-router-dom';
import LiveClock from './LiveClock';
import DataFeedStatus from './DataFeedStatus';

const IMD_LOGO = "https://lh3.googleusercontent.com/aida-public/AB6AXuBrdUc_GNkaUtXM8mvQCZ3GZBqk8PbLQET9NgLaRwYH7gdKs6KmKLHwPXwrXD5izvVQha-FwfXYOrQfTenzbKSD4SzKQG9AvKocv1F326Arj44gHK0Po_lUCY-6uHijqbG51Wb6BdN36M-27rJTHuMHYOvE3Yz6L7c5fjWycLVOIjCiJMC46-xT9sqzBGYzybSfwQCu5ahR9wB4UjPuuXNvAqSK57vp_KYYJzueAkmSe9hvrvKKYNut3A";

const navItems = [
  { to: '/', label: 'Home' },
  { to: '/live-map', label: 'Live Map' },
  { to: '/track-cyclone', label: 'Track Cyclone' },
  { to: '/historical-data', label: 'Historical Data' },
  { to: '/alerts', label: 'Alerts' },
  { to: '/about', label: 'About' },
];

const Navbar = () => {
  return (
    <header className="bg-surface-container-low border-b border-outline-variant w-full sticky top-0 z-40 shadow-sm shrink-0">
      <div className="max-w-[1440px] mx-auto px-gutter flex flex-col md:flex-row items-center justify-between py-3">
        <div className="flex items-center space-x-4 mb-3 md:mb-0">
          <img alt="IMD Official Logo" className="w-12 h-12 object-contain" src={IMD_LOGO} />
          <div className="flex flex-col">
            <h1 className="text-headline-md font-headline-md font-bold text-primary leading-tight">India Meteorological Department</h1>
            <span className="text-label-mono font-label-mono text-on-surface-variant">Ministry of Earth Sciences</span>
          </div>
        </div>
        <nav className="hidden md:flex items-center space-x-1 flex-wrap justify-center">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              className={({ isActive }) =>
                `px-3 py-2 rounded-DEFAULT text-label-bold font-label-bold border-b-2 transition-colors ${
                  isActive
                    ? 'bg-surface-variant text-primary border-primary'
                    : 'text-on-surface hover:bg-surface-variant border-transparent'
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center space-x-4 mt-3 md:mt-0">
          <LiveClock />
          <Link
            to="/login"
            className="bg-error text-on-error px-4 py-2 rounded-DEFAULT text-label-bold font-label-bold uppercase tracking-wide whitespace-nowrap hover:opacity-90 transition-opacity"
          >
            Staff Login
          </Link>
        </div>
      </div>
      <DataFeedStatus />
    </header>
  );
};

export default Navbar;
