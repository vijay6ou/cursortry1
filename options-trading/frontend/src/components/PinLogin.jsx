import React, { useEffect, useRef, useState } from "react";
import { api, setAuthToken, clearAuthToken } from "../api/client";

/**
 * Full-viewport 6-digit PIN gate. Brand-first composition for Apex FO.
 */
export default function PinLogin({ onUnlocked }) {
  const [digits, setDigits] = useState(["", "", "", "", "", ""]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [shake, setShake] = useState(false);
  const inputs = useRef([]);

  useEffect(() => {
    inputs.current[0]?.focus();
  }, []);

  const pin = digits.join("");

  const setDigit = (idx, raw) => {
    const ch = String(raw).replace(/\D/g, "").slice(-1);
    const next = [...digits];
    next[idx] = ch;
    setDigits(next);
    setError("");
    if (ch && idx < 5) inputs.current[idx + 1]?.focus();
    if (ch && idx === 5 && next.every((d) => d)) {
      submit(next.join(""));
    }
  };

  const onKeyDown = (idx, e) => {
    if (e.key === "Backspace" && !digits[idx] && idx > 0) {
      inputs.current[idx - 1]?.focus();
    }
    if (e.key === "Enter" && pin.length === 6) submit(pin);
  };

  const onPaste = (e) => {
    e.preventDefault();
    const text = (e.clipboardData.getData("text") || "").replace(/\D/g, "").slice(0, 6);
    if (!text) return;
    const next = ["", "", "", "", "", ""];
    for (let i = 0; i < text.length; i++) next[i] = text[i];
    setDigits(next);
    inputs.current[Math.min(text.length, 5)]?.focus();
    if (text.length === 6) submit(text);
  };

  const submit = async (code) => {
    if (busy || code.length !== 6) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.login(code);
      if (res.token) setAuthToken(res.token);
      onUnlocked?.();
    } catch (err) {
      clearAuthToken();
      setShake(true);
      setError(err.message || "Incorrect access code");
      setDigits(["", "", "", "", "", ""]);
      setTimeout(() => {
        setShake(false);
        inputs.current[0]?.focus();
      }, 420);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pin-gate">
      <div className="pin-gate-bg" aria-hidden="true" />
      <div className="pin-gate-orb pin-gate-orb-a" aria-hidden="true" />
      <div className="pin-gate-orb pin-gate-orb-b" aria-hidden="true" />

      <main className="pin-gate-panel">
        <p className="pin-gate-brand">Apex FO</p>
        <h1 className="pin-gate-title">Enter access code</h1>
        <p className="pin-gate-sub">
          Six-digit gate for this trading desk. Sessions stay signed in on this browser.
        </p>

        <form
          className={`pin-form ${shake ? "is-shake" : ""}`}
          onSubmit={(e) => {
            e.preventDefault();
            submit(pin);
          }}
        >
          <div className="pin-boxes" onPaste={onPaste}>
            {digits.map((d, i) => (
              <input
                key={i}
                ref={(el) => {
                  inputs.current[i] = el;
                }}
                className="pin-box"
                inputMode="numeric"
                autoComplete={i === 0 ? "one-time-code" : "off"}
                maxLength={1}
                value={d}
                aria-label={`Digit ${i + 1}`}
                disabled={busy}
                onChange={(e) => setDigit(i, e.target.value)}
                onKeyDown={(e) => onKeyDown(i, e)}
              />
            ))}
          </div>

          {error ? <p className="pin-error">{error}</p> : <p className="pin-hint">••••••</p>}

          <button
            type="submit"
            className="btn btn-primary pin-submit"
            disabled={busy || pin.length !== 6}
          >
            {busy ? "Unlocking…" : "Unlock desk"}
          </button>
        </form>
      </main>
    </div>
  );
}
