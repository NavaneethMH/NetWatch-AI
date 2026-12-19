import { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { StateMessage } from './StateMessage';

interface ErrorBoundaryProps {
  /** Names what failed, e.g. "This page". */
  subject: string;
  children: ReactNode;
}

/**
 * Contains a crash, so one broken view does not blank the whole dashboard.
 * Give it a `key` that changes with the view, so moving on clears the error.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[ErrorBoundary] ${this.props.subject} failed:`, error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="noc-card">
        <StateMessage
          icon={AlertCircle}
          tone="critical"
          title={`${this.props.subject} couldn't be shown`}
          body="Reload to try again, which also loads the latest version after an update. If the backend is down, wait until it is back, or the whole dashboard will be unavailable."
          details={`${error.name}: ${error.message}`}
          actions={
            <button type="button" className="noc-btn-primary" onClick={() => window.location.reload()}>
              <RefreshCw size={14} aria-hidden="true" /> Reload
            </button>
          }
        />
      </div>
    );
  }
}
