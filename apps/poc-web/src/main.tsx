import { createRoot } from "react-dom/client";
import App from "./App";

// StrictMode off for POC — avoids double createRun on mount.
createRoot(document.getElementById("root")!).render(<App />);
