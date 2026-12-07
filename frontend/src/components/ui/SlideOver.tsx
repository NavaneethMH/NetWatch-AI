import React, { useEffect, useId, useRef } from 'react';
import { X } from 'lucide-react';

interface SlideOverProps {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  /** Shown beside the title, e.g. a severity badge. */
  badge?: React.ReactNode;
  footer?: React.ReactNode;
  children: React.ReactNode;
}

/**
 * Right-hand panel for quick inspection without leaving the page. Traps Tab,
 * closes on Escape or backdrop click, and returns focus to the opener.
 */
export const SlideOver: React.FC<SlideOverProps> = ({ open, onClose, title, badge, footer, children }) => {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    panelRef.current?.querySelector<HTMLElement>('[data-autofocus]')?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;
      const focusable = panelRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      opener?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="slide-over-backdrop" onClick={onClose}>
      <div
        ref={panelRef}
        className="slide-over"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={e => e.stopPropagation()}
      >
        <div className="slide-over__header">
          <div className="slide-over__title-group">
            {badge}
            <h2 className="slide-over__title" id={titleId}>{title}</h2>
          </div>
          <button type="button" className="noc-btn-icon" onClick={onClose} aria-label="Close panel" data-autofocus>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className="slide-over__body">{children}</div>
        {footer && <div className="slide-over__footer">{footer}</div>}
      </div>
    </div>
  );
};
