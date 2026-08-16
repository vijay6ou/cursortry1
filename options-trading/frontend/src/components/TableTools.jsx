import { useMemo, useState } from "react";

/** Filter + multi-column sort for table rows. */
export function useTableQuery(rows, { searchKeys = [], defaultSort = null, defaultDir = "asc" } = {}) {
  const [q, setQ] = useState("");
  const [sortKey, setSortKey] = useState(defaultSort);
  const [sortDir, setSortDir] = useState(defaultDir);

  const toggleSort = (key) => {
    if (sortKey === key) setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else {
      setSortKey(key);
      setSortDir("asc");
    }
  };

  const filtered = useMemo(() => {
    let out = Array.isArray(rows) ? [...rows] : [];
    const needle = q.trim().toLowerCase();
    if (needle) {
      out = out.filter((row) =>
        searchKeys.some((k) => {
          const v = typeof k === "function" ? k(row) : row?.[k];
          return String(v ?? "").toLowerCase().includes(needle);
        })
      );
    }
    if (sortKey) {
      out.sort((a, b) => {
        const av = typeof sortKey === "function" ? sortKey(a) : a?.[sortKey];
        const bv = typeof sortKey === "function" ? sortKey(b) : b?.[sortKey];
        const an = typeof av === "number" ? av : Number(av);
        const bn = typeof bv === "number" ? bv : Number(bv);
        let cmp;
        if (!Number.isNaN(an) && !Number.isNaN(bn) && av !== "" && bv !== "" && av != null && bv != null) {
          cmp = an - bn;
        } else {
          cmp = String(av ?? "").localeCompare(String(bv ?? ""), undefined, {
            numeric: true,
            sensitivity: "base",
          });
        }
        return sortDir === "asc" ? cmp : -cmp;
      });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, q, sortKey, sortDir]);

  return { q, setQ, sortKey, sortDir, toggleSort, rows: filtered, total: rows?.length || 0 };
}

export function TableToolbar({
  q,
  setQ,
  placeholder = "Filter…",
  total,
  shown,
  children,
}) {
  return (
    <div className="table-toolbar">
      <input
        className="table-filter"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={placeholder}
      />
      <span className="table-count mono">
        {shown}/{total}
      </span>
      {children}
    </div>
  );
}

export function SortTh({ label, colKey, sortKey, sortDir, onSort, className = "" }) {
  const active = sortKey === colKey;
  return (
    <th
      className={`sortable ${className} ${active ? "sorted" : ""}`}
      onClick={() => onSort(colKey)}
      title="Click to sort"
    >
      {label}
      <span className="sort-ind">{active ? (sortDir === "asc" ? " ▲" : " ▼") : " ▾"}</span>
    </th>
  );
}

export const PCT_CHIPS = ["25%", "50%", "75%", "100%"];
