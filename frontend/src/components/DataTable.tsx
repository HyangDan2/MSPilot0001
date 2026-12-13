import { useMemo, useState, type ReactNode } from "react";

export interface Column<T> {
  key: string;
  label: string;
  num?: boolean;
  sortable?: boolean; // default true
  /** Raw value for sort + search. */
  value: (row: T) => string | number | null | undefined;
  render?: (row: T) => ReactNode;
  cellClass?: (row: T) => string | undefined;
  title?: (row: T) => string | undefined;
}

interface Props<T> {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  searchPlaceholder?: string;
  /** Extra filter controls rendered in the table toolbar. */
  filters?: ReactNode;
  emptyText?: string;
  initialSort?: { key: string; dir: 1 | -1 };
  onRowClick?: (row: T) => void;
  selectedKey?: string | null;
  maxHeight?: number;
  hideSearch?: boolean;
}

/** Shared high-density table: text search, column sort, filter slot. */
export function DataTable<T>(props: Props<T>) {
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(
    props.initialSort ?? null,
  );

  const visible = useMemo(() => {
    let rows = props.rows;
    const q = query.trim().toLowerCase();
    if (q) {
      rows = rows.filter((r) =>
        props.columns.some((c) => {
          const v = c.value(r);
          return v !== null && v !== undefined && String(v).toLowerCase().includes(q);
        }),
      );
    }
    if (sort) {
      const col = props.columns.find((c) => c.key === sort.key);
      if (col) {
        rows = [...rows].sort((a, b) => {
          const va = col.value(a);
          const vb = col.value(b);
          if (va === null || va === undefined) return 1;
          if (vb === null || vb === undefined) return -1;
          const cmp =
            typeof va === "number" && typeof vb === "number"
              ? va - vb
              : String(va).localeCompare(String(vb));
          return cmp * sort.dir;
        });
      }
    }
    return rows;
  }, [props.rows, props.columns, query, sort]);

  const toggleSort = (key: string) =>
    setSort((s) =>
      s?.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: 1 },
    );

  return (
    <div>
      <div className="row table-tools">
        {!props.hideSearch && (
          <input
            className="search"
            placeholder={props.searchPlaceholder ?? "Search…"}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        )}
        {props.filters}
        <span className="spacer" />
        <span className="muted">
          {visible.length}
          {visible.length !== props.rows.length ? ` / ${props.rows.length}` : ""} rows
        </span>
      </div>
      {visible.length === 0 ? (
        <p className="muted empty">{props.emptyText ?? "No rows."}</p>
      ) : (
        <div
          className="table-wrap"
          style={props.maxHeight ? { maxHeight: props.maxHeight } : undefined}
        >
          <table>
            <thead>
              <tr>
                {props.columns.map((c) => {
                  const sortable = c.sortable !== false;
                  const active = sort?.key === c.key;
                  return (
                    <th
                      key={c.key}
                      className={`${c.num ? "num" : ""} ${sortable ? "sortable" : ""}`}
                      onClick={sortable ? () => toggleSort(c.key) : undefined}
                      title={sortable ? "Click to sort" : undefined}
                    >
                      {c.label}
                      {active ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const k = props.rowKey(r);
                return (
                  <tr
                    key={k}
                    className={`${props.onRowClick ? "clickable" : ""} ${
                      props.selectedKey === k ? "selected" : ""
                    }`}
                    onClick={props.onRowClick ? () => props.onRowClick!(r) : undefined}
                  >
                    {props.columns.map((c) => (
                      <td
                        key={c.key}
                        className={`${c.num ? "num" : ""} ${c.cellClass?.(r) ?? ""}`}
                        title={c.title?.(r)}
                      >
                        {c.render ? c.render(r) : (c.value(r) ?? "—")}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
