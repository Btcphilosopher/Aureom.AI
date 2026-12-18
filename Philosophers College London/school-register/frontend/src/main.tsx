import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Layout, NAV, navAllowed } from "./components/Layout";
import { Loading, Notice } from "./components/ui";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import { AcademicRecords } from "./pages/AcademicRecords";
import { AcademicYears } from "./pages/AcademicYears";
import { Administration } from "./pages/Administration";
import { Admissions } from "./pages/Admissions";
import { Alumni } from "./pages/Alumni";
import { Attendance } from "./pages/Attendance";
import { Classes } from "./pages/Classes";
import { Dashboard } from "./pages/Dashboard";
import { Documents } from "./pages/Documents";
import { Guardians } from "./pages/Guardians";
import { Journey } from "./pages/Journey";
import { Login } from "./pages/Login";
import { Register } from "./pages/Register";
import { Reports } from "./pages/Reports";
import { Search } from "./pages/Search";
import { Security } from "./pages/Security";
import { Transfers } from "./pages/Transfers";
import { StudentProfile } from "./pages/student/Profile";

function RequireAuth({ children }: { children: ReactNode }) {
  const { me, ready } = useAuth();
  const loc = useLocation();
  if (!ready) return <div className="p-8"><Loading /></div>;
  if (!me) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
  return <>{children}</>;
}

/** Blocks a section the user's roles do not cover, rather than letting its API calls fail. */
function Guard({ to, children }: { to: string; children: ReactNode }) {
  const { can } = useAuth();
  const item = NAV.find((n) => n.to === to);
  if (item && !navAllowed(item, can)) {
    return (
      <div className="max-w-xl">
        <Notice tone="warning">
          <strong className="block">No access to this section.</strong>
          Your roles do not include access to {item.label}. Ask your institution's administrator if you need it for your work.
        </Notice>
      </div>
    );
  }
  return <>{children}</>;
}

/** Landing page: the dashboard if permitted, otherwise the first section the user may open. */
function Home() {
  const { can } = useAuth();
  if (can("stats.read")) return <Dashboard />;
  const first = NAV.find((n) => n.to !== "/" && navAllowed(n, can));
  return <Navigate to={first?.to ?? "/security"} replace />;
}

function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Home />} />
        <Route path="register" element={<Guard to="/register"><Register /></Guard>} />
        <Route path="search" element={<Guard to="/search"><Search /></Guard>} />
        <Route path="students/:sid" element={<Guard to="/search"><StudentProfile /></Guard>} />
        <Route path="admissions" element={<Guard to="/admissions"><Admissions /></Guard>} />
        <Route path="journey" element={<Guard to="/journey"><Journey /></Guard>} />
        <Route path="academic-years" element={<Guard to="/academic-years"><AcademicYears /></Guard>} />
        <Route path="classes" element={<Guard to="/classes"><Classes /></Guard>} />
        <Route path="attendance" element={<Guard to="/attendance"><Attendance /></Guard>} />
        <Route path="academic" element={<Guard to="/academic"><AcademicRecords /></Guard>} />
        <Route path="guardians" element={<Guard to="/guardians"><Guardians /></Guard>} />
        <Route path="transfers" element={<Guard to="/transfers"><Transfers /></Guard>} />
        <Route path="alumni" element={<Guard to="/alumni"><Alumni /></Guard>} />
        <Route path="reports" element={<Guard to="/reports"><Reports /></Guard>} />
        <Route path="documents" element={<Guard to="/documents"><Documents /></Guard>} />
        <Route path="admin" element={<Guard to="/admin"><Administration /></Guard>} />
        <Route path="security" element={<Security />} />
        <Route path="*" element={<p className="text-sm text-graphite-500">Page not found.</p>} />
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthProvider>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </AuthProvider>
  </StrictMode>,
);
