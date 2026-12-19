import { AlertCircle, KeyRound, RefreshCw } from 'lucide-react';
import type { LoadError } from '../../utils/loadError';
import { StateMessage } from './StateMessage';

interface LoadFailureProps {
  error: LoadError;
  onRetry: () => void;
  onSignIn: () => void;
}

/** Shown instead of data that has never loaded, with the action that fixes it. */
export const LoadFailure: React.FC<LoadFailureProps> = ({ error, onRetry, onSignIn }) => (
  <StateMessage
    icon={error.needsSignIn ? KeyRound : AlertCircle}
    tone={error.needsSignIn ? 'info' : 'critical'}
    title={error.title}
    body={error.body}
    details={error.needsSignIn ? undefined : error.details}
    actions={
      error.needsSignIn ? (
        <button type="button" className="noc-btn-primary" onClick={onSignIn}>
          <KeyRound size={14} aria-hidden="true" /> Sign in
        </button>
      ) : (
        <button type="button" className="noc-btn-secondary" onClick={onRetry}>
          <RefreshCw size={14} aria-hidden="true" /> Try again
        </button>
      )
    }
  />
);
