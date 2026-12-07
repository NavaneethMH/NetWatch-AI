import React from 'react';

interface PageHeaderProps {
  icon: React.ElementType;
  title: string;
  subtitle?: React.ReactNode;
  /** Page-level actions, right-aligned (wrap under the title on narrow). */
  actions?: React.ReactNode;
}

/** The one page header every page uses: icon, h1, one-line subtitle, actions. */
export const PageHeader: React.FC<PageHeaderProps> = ({ icon: Icon, title, subtitle, actions }) => (
  <header className="page-header">
    <div className="page-header__left">
      <Icon size={20} className="page-icon" aria-hidden="true" />
      <div>
        <h1 className="page-title">{title}</h1>
        {subtitle && <p className="page-subtitle">{subtitle}</p>}
      </div>
    </div>
    {actions && <div className="page-header__actions">{actions}</div>}
  </header>
);
