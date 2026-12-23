import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';
import type { ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';

export type Change = (update: (next: URLSearchParams) => void, keepPage?: boolean) => void;
export type Direction = 'asc' | 'desc';
export interface Column<T, S extends string> { title: string; sort?: S; cell: (item: T) => ReactNode }

/** Filters, order and page live in the URL. A new filter returns to the first page. */
export function useUrlFilters(): [URLSearchParams, Change] {
  const [params, setParams] = useSearchParams();
  return [params, (update, keepPage = false) => {
    // The router's updater sees the last rendered URL, so quick changes would undo each other.
    const next = new URLSearchParams(window.location.search);
    update(next);
    if (!keepPage) next.delete('page');
    setParams(next, { replace: !keepPage });
  }];
}

/** A server-sorted table that becomes labelled cards on small screens. */
export function SortableTable<T, S extends string>({ label, items, columns, names, sort, direction, change, rowKey, rowId }: {
  label: string; items: T[]; columns: Column<T, S>[]; names: Record<S, string>; sort: S; direction: Direction;
  change: Change; rowKey: (item: T) => string; rowId: (item: T) => string;
}) {
  const order = (key: S) => change((next) => {
    next.set('sort', key);
    next.set('dir', key === sort && direction === 'desc' ? 'asc' : 'desc');
  });
  return (
    <>
      <div className="inv-sort">
        <label>Sort by <select value={sort} onChange={(event) => change((next) => { next.set('sort', event.target.value); })}>
          {columns.flatMap((column) => column.sort ? [<option key={column.sort} value={column.sort}>{names[column.sort]}</option>] : [])}
        </select></label>
        <button type="button" className="button" onClick={() => order(sort)}>{direction === 'desc' ? 'Descending' : 'Ascending'}</button>
      </div>
      <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
        <table className="data-table inv-table">
          <thead><tr>{columns.map(({ title, sort: key }) => (
            <th key={title} scope="col" aria-sort={key && key === sort ? direction === 'desc' ? 'descending' : 'ascending' : undefined}>
              {key ? <button type="button" onClick={() => order(key)}>{title}
                {key !== sort ? <ArrowUpDown size={11} aria-hidden="true" /> : direction === 'desc' ? <ArrowDown size={11} aria-hidden="true" /> : <ArrowUp size={11} aria-hidden="true" />}
              </button> : title}
            </th>
          ))}</tr></thead>
          <tbody>{items.map((item) => (
            <tr key={rowKey(item)} data-event={rowId(item)}>
              {columns.map(({ title, cell }) => <td key={title} data-label={title}><div>{cell(item)}</div></td>)}
            </tr>
          ))}</tbody>
        </table>
      </div>
    </>
  );
}

export function Pager({ page, pages, change }: { page: number; pages: number; change: Change }) {
  const go = (target: number) => change((next) => { next.set('page', String(target)); }, true);
  return (
    <nav className="inv-pages" aria-label="Result pages">
      <button type="button" className="button" disabled={page <= 1} onClick={() => go(Math.min(page - 1, pages))}>Previous</button>
      <span>Page {page} of {pages}</span>
      <button type="button" className="button" disabled={page >= pages} onClick={() => go(page + 1)}>Next</button>
    </nav>
  );
}
