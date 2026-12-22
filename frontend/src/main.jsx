import React, { lazy, Suspense } from "react";
import ReactDOM from "react-dom/client";
import { createHashRouter, RouterProvider } from "react-router-dom";
import { AppCrashBoundary, RouteCrashPage } from "./components/AppCrashBoundary.jsx";
import { installGoferApiFetchAuth } from "./lib/api.js";
import "./styles/index.css";

// App.jsx exports helpers beside its component, so React Fast Refresh rejected every
// update to it (or to a module only it reaches), passed the update here, rejected it again
// because this file has no exports, and Vite reloaded the whole window. Nothing in the app
// imports those helpers but App itself (tests do, outside Vite), so the refresh can skip
// them and swap the new App in place, keeping what the studio has open.
let appHelperExports = [];
const App = lazy(() => import("./pages/App.jsx").then((module) => {
  appHelperExports = Object.keys(module).filter((name) => name !== "default");
  return module;
}));
if (import.meta.hot) {
  window.__getReactRefreshIgnoredExports = ({ id }) => (String(id).endsWith("/src/pages/App.jsx") ? appHelperExports : []);
}

installGoferApiFetchAuth();

const router = createHashRouter([
  {
    path: "/",
    element: (
      <AppCrashBoundary>
        <Suspense fallback={null}>
          <App />
        </Suspense>
      </AppCrashBoundary>
    ),
    errorElement: <RouteCrashPage />,
  },
]);

// Vite re-runs this entry during hot updates. Reuse the existing React root so an
// edit never leaves an old copy of the app running against the same page.
const root = import.meta.hot?.data.root ?? ReactDOM.createRoot(document.getElementById("root"));
if (import.meta.hot) {
  import.meta.hot.data.root = root;
  import.meta.hot.dispose(() => router.dispose());
}

root.render(
  <React.StrictMode>
    <AppCrashBoundary>
      <RouterProvider router={router} />
    </AppCrashBoundary>
  </React.StrictMode>,
);
