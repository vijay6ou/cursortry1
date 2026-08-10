import React, { useEffect, useRef } from "react";

/**
 * Rolling dashboard activity log — every punch, mode change, reject, refresh.
 */
export default function ActivityLog({ entries, open, onToggle, onClear }) {
  const scroller = useRef(null);

  useEffect(() => {
    if (open && scroller.current) {
      scroller.current.scrollTop = 0;
    }
  }, [entries, open]);

  return (
    <div className={`activity-log ${open ? "open" : "closed"}`}>
      <div className="activity-log-head">
        <button type="button" className="btn btn-ghost activity-toggle" onClick={onToggle}>
          {open ? "▾" : "▴"} Activity
          <span className="pill tabular" style={{ marginLeft: 8 }}>
            {entries.length}
          </span>
        </button>
        {open && (
          <button type="button" className="btn btn-ghost" onClick={onClear} title="Clear log">
            Clear
          </button>
        )}
      </div>
      {open && (
        <div className="activity-log-body" ref={scroller}>
          {entries.length === 0 && (
            <div className="activity-empty muted">No activity yet — punches and events appear here.</div>
          )}
          {entries.map((e) => (
            <div key={e.id} className={`activity-row level-${e.level}`}>
              <span className="activity-ts mono">{e.ts}</span>
              <span className={`activity-lvl`}>{e.level}</span>
              <span className="activity-text">{e.text}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
