import React, { useId, useState } from "react";

/**
 * Dimmed instructional hover/focus popup — exclusive how-to for a control.
 * Wrap a button/input or place next to a label.
 */
export default function HelpTip({
  title,
  children,
  how,
  steps,
  tone = "note",
  placement = "below",
  className = "",
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const body = how || (Array.isArray(steps) ? null : children);
  const list = Array.isArray(steps) ? steps : null;

  return (
    <span
      className={`help-tip ${className} ${open ? "is-open" : ""} place-${placement}`}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
    >
      {children ? (
        <span className="help-tip-anchor" aria-describedby={open ? id : undefined}>
          {children}
        </span>
      ) : (
        <button
          type="button"
          className="help-tip-q"
          aria-label={title ? `How to use: ${title}` : "How to use"}
          aria-describedby={open ? id : undefined}
        >
          ?
        </button>
      )}
      {open && (
        <span id={id} role="tooltip" className={`help-tip-pop tone-${tone}`}>
          {title && <strong className="help-tip-title">{title}</strong>}
          {body && <span className="help-tip-body">{body}</span>}
          {list && (
            <ol className="help-tip-steps">
              {list.map((s, i) => (
                <li key={i}>{s}</li>
              ))}
            </ol>
          )}
        </span>
      )}
    </span>
  );
}

/** Compact label + help affordance for form fields */
export function HelpLabel({ label, title, how, steps }) {
  return (
    <label className="help-label">
      <span>{label}</span>
      <HelpTip title={title || label} how={how} steps={steps} />
    </label>
  );
}
