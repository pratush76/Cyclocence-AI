import React from 'react';

/**
 * LiveMapErrorBoundary
 *
 * Catches any unexpected rendering errors within Live Map subcomponents
 * and ensures the application displays a graceful fallback instead of a white screen.
 */
class LiveMapErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error('[LiveMapErrorBoundary] Caught error:', error, errorInfo);
  }

  handleRetry = () => {
    this.setState({ hasError: false, error: null });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex-1 w-full h-full flex flex-col items-center justify-center bg-[#041b39] text-white p-6 relative">
          <div className="bg-surface/95 backdrop-blur-md border border-outline-variant rounded-xl p-8 max-w-md w-full shadow-2xl text-center">
            <div className="w-14 h-14 rounded-full bg-error-container/20 flex items-center justify-center mx-auto mb-4 border border-error">
              <span className="material-symbols-outlined text-error text-3xl">warning</span>
            </div>
            <h2 className="text-headline-md font-headline-md font-bold text-primary mb-2">
              Live Map service temporarily unavailable.
            </h2>
            <p className="text-xs font-label-mono text-on-surface-variant mb-6">
              An unexpected issue occurred while rendering the map components. You can retry loading the Live Map below.
            </p>
            <button
              onClick={this.handleRetry}
              className="bg-primary text-on-primary px-6 py-2.5 rounded text-label-bold font-label-bold text-sm hover:opacity-90 transition-opacity flex items-center justify-center gap-2 mx-auto"
            >
              <span className="material-symbols-outlined text-[18px]">refresh</span>
              Retry
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

export default LiveMapErrorBoundary;
