import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import PinLogin from "./components/PinLogin.jsx";
import { api, clearAuthToken } from "./api/client";
import "./styles.css";

function Root() {
  const [ready, setReady] = useState(false);
  const [authed, setAuthed] = useState(false);

  const check = async () => {
    try {
      const st = await api.authStatus();
      setAuthed(!!st.authenticated);
    } catch {
      setAuthed(false);
    } finally {
      setReady(true);
    }
  };

  useEffect(() => {
    check();
    const onLost = () => {
      clearAuthToken();
      setAuthed(false);
    };
    window.addEventListener("apex-fo-auth-lost", onLost);
    return () => window.removeEventListener("apex-fo-auth-lost", onLost);
  }, []);

  if (!ready) {
    return (
      <div className="pin-gate pin-gate-loading">
        <p className="pin-gate-brand">Apex FO</p>
        <p className="pin-hint">Opening desk…</p>
      </div>
    );
  }

  if (!authed) {
    return <PinLogin onUnlocked={() => setAuthed(true)} />;
  }

  return <App onLock={async () => {
    try {
      await api.logout();
    } catch {
      /* ignore */
    }
    clearAuthToken();
    setAuthed(false);
  }} />;
}

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>
);
