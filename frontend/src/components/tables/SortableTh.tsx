import React from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';

interface SortableThProps {
  label: string;
  active: boolean;
  dir: 'asc' | 'desc';
  onSort: () => void;
  style?: React.CSSProperties;
}

/**
 * A column header that sorts on click, Enter or Space, and tells assistive
 * technology which way the column is sorted.
 */
export const SortableTh: React.FC<SortableThProps> = ({ label, active, dir, onSort, style }) => (
  <th
    className="sortable"
    style={style}
    aria-sort={active ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}
  >
    <button type="button" className="sortable-header" onClick={onSort}>
      {label}
      {active ? (
        dir === 'asc' ? <ArrowUp size={12} aria-hidden="true" /> : <ArrowDown size={12} aria-hidden="true" />
      ) : (
        <ArrowUpDown size={12} style={{ opacity: 0.3 }} aria-hidden="true" />
      )}
    </button>
  </th>
);
