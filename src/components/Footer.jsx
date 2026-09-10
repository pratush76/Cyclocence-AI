const Footer = ({ variant = 'default' }) => {
  if (variant === 'login') {
    return (
      <footer className="bg-primary text-on-primary w-full py-3 px-6 flex justify-between items-center">
        <span className="text-label-mono font-label-mono text-primary-fixed-dim">© 2024 India Meteorological Department</span>
        <a href="/" className="text-primary-fixed-dim hover:opacity-80 text-label-mono font-label-mono">← Back to Public Portal</a>
      </footer>
    );
  }

  if (variant === 'alerts') {
    return (
      <footer className="bg-primary w-full py-4 px-6 flex justify-between items-center text-on-primary">
        <div>
          <span className="text-label-bold font-label-bold uppercase tracking-widest text-primary-fixed-dim">IMD</span>
          <span className="text-body-md font-body-md ml-4">© 2024 India Meteorological Department. All Rights Reserved.</span>
        </div>
        <div className="flex gap-6">
          <a className="text-label-mono font-label-mono text-primary-fixed-dim hover:opacity-80 transition-opacity underline" href="#">Emergency Helpline: 1070</a>
          <a className="text-label-mono font-label-mono text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">National Disaster Management Authority</a>
          <a className="text-label-mono font-label-mono text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">Contact Us</a>
        </div>
      </footer>
    );
  }

  if (variant === 'minimal') {
    return (
      <footer className="w-full py-4 px-6 flex justify-between items-center bg-primary shrink-0">
        <div className="text-label-bold font-label-bold uppercase tracking-widest text-on-primary">© 2024 India Meteorological Department. All Rights Reserved.</div>
        <div className="flex gap-component-gap-md text-label-mono font-label-mono text-primary-fixed-dim">
          <a className="hover:opacity-80 transition-opacity" href="#">Emergency Helpline: 1070</a>
          <span className="opacity-50">|</span>
          <a className="hover:opacity-80 transition-opacity" href="#">NDMA</a>
          <span className="opacity-50">|</span>
          <a className="hover:opacity-80 transition-opacity" href="#">Contact Us</a>
        </div>
      </footer>
    );
  }

  if (variant === 'compact') {
    return (
      <footer className="w-full py-4 px-6 flex justify-between items-center bg-primary text-on-primary shrink-0">
        <span className="text-label-bold font-label-bold uppercase tracking-widest">© 2024 India Meteorological Department. All Rights Reserved.</span>
        <div className="flex gap-6 text-label-mono font-label-mono">
          <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">Emergency Helpline: 1070</a>
          <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">NDMA</a>
          <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">Contact Us</a>
        </div>
      </footer>
    );
  }

  // default (used by index, about)
  return (
    <footer className="bg-primary text-on-primary w-full py-4 px-6 flex flex-col md:flex-row justify-between items-center mt-auto">
      <span className="text-label-bold font-label-bold uppercase tracking-widest mb-2 md:mb-0">© 2024 India Meteorological Department. All Rights Reserved.</span>
      <div className="flex flex-wrap gap-4 text-body-md">
        <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">Emergency Helpline: 1070</a>
        <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">National Disaster Management Authority</a>
        <a className="text-primary-fixed-dim hover:opacity-80 transition-opacity" href="#">Contact Us</a>
      </div>
    </footer>
  );
};

export default Footer;
