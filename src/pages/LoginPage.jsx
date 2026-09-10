import { useState } from 'react';
import { Link } from 'react-router-dom';

const IMD_LOGO = "https://lh3.googleusercontent.com/aida-public/AB6AXuBrdUc_GNkaUtXM8mvQCZ3GZBqk8PbLQET9NgLaRwYH7gdKs6KmKLHwPXwrXD5izvVQha-FwfXYOrQfTenzbKSD4SzKQG9AvKocv1F326Arj44gHK0Po_lUCY-6uHijqbG51Wb6BdN36M-27rJTHuMHYOvE3Yz6L7c5fjWycLVOIjCiJMC46-xT9sqzBGYzybSfwQCu5ahR9wB4UjPuuXNvAqSK57vp_KYYJzueAkmSe9hvrvKKYNut3A";
const CREST_LOGO = "https://lh3.googleusercontent.com/aida-public/AB6AXuBsikX5WZSgiC1qa_ouXctjN3Nd_Cdni-pQa_cpCqvWumlude9yQB3YRTjuEeaS4KEvQ_-FxSgx9RhVZrTwVxaVObyDYcvPIJ6wqN3tXDLLlg7GnA8j0VBGj612A6MI8LTvXARg6SBWeGGXRLgof1VR5vBkaoGbyTHJXcAa-eK0RqpdNonKReOQLpJ_cAQTS3pVZu3VykiXx5pKYV3oCFeycq1ISATjpWesSCTliyJOg8yux4B4q8UxSg";

const LoginPage = () => {
  const [showPassword, setShowPassword] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');

  const handleLogin = (e) => {
    e.preventDefault();
    setErrorMessage('This is a demo portal. Authentication is not implemented in this prototype.');
  };

  const togglePwd = () => {
    setShowPassword(!showPassword);
  };

  return (
    <div className="min-h-screen flex flex-col text-on-surface" style={{ background: 'linear-gradient(135deg, #f2f4f6 0%, #e6e8ea 100%)' }}>
      <header className="bg-surface-container-lowest border-b border-outline-variant px-6 py-4 flex items-center justify-between z-10 sticky top-0">
        <div className="flex items-center gap-4">
          <img alt="IMD Logo" className="w-10 h-10 object-contain" src={IMD_LOGO} />
          <h1 className="text-headline-md font-headline-md text-primary hidden md:block">IMD Portal</h1>
        </div>
        <nav className="hidden lg:flex gap-6 opacity-30 pointer-events-none select-none">
          <span className="text-body-md font-body-md text-on-surface-variant flex items-center gap-1"><span className="material-symbols-outlined text-[20px]">dashboard</span> Dashboard</span>
          <span className="text-body-md font-body-md text-on-surface-variant flex items-center gap-1"><span className="material-symbols-outlined text-[20px]">analytics</span> Analytics</span>
          <span className="text-body-md font-body-md text-on-surface-variant flex items-center gap-1"><span className="material-symbols-outlined text-[20px]">map</span> Maps</span>
        </nav>
        <Link to="/" className="text-label-bold font-label-bold text-primary hover:underline flex items-center gap-1">
          <span className="material-symbols-outlined text-[18px]">arrow_back</span> Public Portal
        </Link>
      </header>

      <div className="flex-1 flex items-center justify-center p-4 relative">
        {/* Background graphic */}
        <div className="absolute inset-0 pointer-events-none z-[1] opacity-5 flex items-center justify-center">
          <span className="material-symbols-outlined text-[400px] text-primary">public</span>
        </div>

        <main className="w-full max-w-md bg-surface-container-lowest border border-outline-variant rounded-lg p-panel-padding md:p-8 flex flex-col gap-container-margin z-10 shadow-sm">
          <header className="flex flex-col items-center gap-component-gap-sm text-center mb-4">
            <div className="w-20 h-20 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-2 overflow-hidden">
              <img alt="Government of India Crest" className="w-16 h-16 object-contain" src={CREST_LOGO} />
            </div>
            <h1 className="text-headline-md font-headline-md text-primary">India Meteorological Department</h1>
            <h2 className="text-body-lg font-body-lg text-on-surface-variant">Staff Login</h2>
            <div className="w-full mt-2 py-2 px-3 bg-error-container border border-error rounded text-[12px] text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-error text-[16px]" style={{ fontVariationSettings: "'FILL' 1" }}>lock</span>
              <span className="text-label-mono font-label-mono">Authorised Personnel Only</span>
            </div>
          </header>

          <form className="flex flex-col gap-component-gap-md" onSubmit={handleLogin}>
            <div className="flex flex-col gap-unit">
              <label className="text-label-bold font-label-bold text-on-surface" htmlFor="email">Email Address or Staff ID</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
                  <span className="material-symbols-outlined text-outline text-[20px]">person</span>
                </div>
                <input className="w-full pl-10 pr-3 py-2 bg-surface-container-lowest border border-outline-variant rounded text-body-md font-body-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary transition-shadow" id="email" name="email" placeholder="Enter your credential" required type="text" />
              </div>
            </div>

            <div className="flex flex-col gap-unit">
              <label className="text-label-bold font-label-bold text-on-surface" htmlFor="password">Password</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
                  <span className="material-symbols-outlined text-outline text-[20px]">lock</span>
                </div>
                <input
                  className="w-full pl-10 pr-10 py-2 bg-surface-container-lowest border border-outline-variant rounded text-body-md font-body-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary transition-shadow"
                  id="password"
                  name="password"
                  placeholder="••••••••"
                  required
                  type={showPassword ? 'text' : 'password'}
                />
                <button type="button" onClick={togglePwd} className="absolute inset-y-0 right-0 pr-3 flex items-center text-on-surface-variant hover:text-primary">
                  <span className="material-symbols-outlined text-[20px]">{showPassword ? 'visibility' : 'visibility_off'}</span>
                </button>
              </div>
            </div>

            <div className="flex flex-col gap-unit">
              <label className="text-label-bold font-label-bold text-on-surface" htmlFor="role">Select Role</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
                  <span className="material-symbols-outlined text-outline text-[20px]">badge</span>
                </div>
                <select className="w-full pl-10 pr-3 py-2 bg-surface-container-lowest border border-outline-variant rounded text-body-md font-body-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary transition-shadow appearance-none" id="role" name="role">
                  <option value="">Select your role...</option>
                  <option>Meteorologist</option>
                  <option>Senior Scientist</option>
                  <option>Emergency Coordinator</option>
                  <option>Data Analyst</option>
                  <option>Administrator</option>
                </select>
                <div className="absolute inset-y-0 right-0 pr-3 flex items-center pointer-events-none">
                  <span className="material-symbols-outlined text-outline text-[20px]">expand_more</span>
                </div>
              </div>
            </div>

            {errorMessage && (
              <div className="py-2 px-3 bg-error-container border border-error rounded text-label-mono font-label-mono text-on-surface text-[11px]">
                {errorMessage}
              </div>
            )}

            <button className="mt-4 w-full bg-primary-container text-on-primary py-3 rounded text-label-bold font-label-bold flex items-center justify-center gap-2 hover:opacity-90 transition-opacity active:scale-[0.98]" type="submit">
              Secure Login
              <span className="material-symbols-outlined text-[18px]">login</span>
            </button>

            <div className="mt-2 flex justify-between items-center text-body-md font-body-md text-primary">
              <a className="hover:underline" href="#">Forgot Password?</a>
              <a className="hover:underline flex items-center gap-1" href="#">
                <span className="material-symbols-outlined text-[16px]">help</span> Help
              </a>
            </div>
          </form>
        </main>
      </div>

      <footer className="bg-primary text-on-primary w-full py-3 px-6 flex justify-between items-center">
        <span className="text-label-mono font-label-mono text-primary-fixed-dim">© 2024 India Meteorological Department</span>
        <Link to="/" className="text-primary-fixed-dim hover:opacity-80 text-label-mono font-label-mono">← Back to Public Portal</Link>
      </footer>
    </div>
  );
};

export default LoginPage;
