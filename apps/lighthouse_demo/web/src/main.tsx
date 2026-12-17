import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "@fontsource-variable/open-sans";     // served by the app itself: no request to a font host
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
