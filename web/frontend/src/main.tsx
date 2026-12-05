import React from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { applyTheme, storedTheme } from "./hooks/useTheme";
// Inter, self-hosted: Vite emits the woff2 files into dist/assets. Never fetched from a CDN.
import "@fontsource-variable/inter";
import "./tokens.css";
import "./styles.css";

// Apply a stored theme before the first render so the page never flashes the other theme.
applyTheme(storedTheme());

// retry: false — a failed read is SHOWN as stale, not silently retried behind the
// operator's back. The 2 s poll is the retry.
const client = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false, staleTime: 0, gcTime: 60_000 },
    mutations: { retry: false },
  },
});

const container = document.getElementById("root");
if (!container) {
  throw new Error("#root is missing from index.html");
}
createRoot(container).render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </React.StrictMode>,
);