import { StrictMode, Suspense, lazy, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import { Spinner, ToastProvider } from "./components/ui";
import { AppShell } from "./layouts/AppShell";

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 15_000, refetchOnWindowFocus: false, retry: 1 } } });

const p = (loader: () => Promise<any>, name: string) => lazy(() => loader().then((m) => ({ default: m[name] })));
// public
const Login = p(() => import("./pages/public/Auth"), "Login");
const AcceptInvite = p(() => import("./pages/public/Auth"), "AcceptInvite");
const Forgot = p(() => import("./pages/public/Auth"), "Forgot");
const Reset = p(() => import("./pages/public/Auth"), "Reset");
const Register = p(() => import("./pages/public/Register"), "Register");
const CustomerCard = p(() => import("./pages/public/CustomerCard"), "CustomerCard");
const Unsubscribe = p(() => import("./pages/public/CustomerCard"), "Unsubscribe");
// platform
const Overview = p(() => import("./pages/platform/Overview"), "Overview");
const Businesses = p(() => import("./pages/platform/Businesses"), "Businesses");
const CreateBusiness = p(() => import("./pages/platform/CreateBusiness"), "CreateBusiness");
const BusinessDetail = p(() => import("./pages/platform/BusinessDetail"), "BusinessDetail");
const Plans = p(() => import("./pages/platform/Ops"), "Plans");
const Costs = p(() => import("./pages/platform/Ops"), "Costs");
const Health = p(() => import("./pages/platform/Ops"), "Health");
const Audit = p(() => import("./pages/platform/Ops"), "Audit");
const Admins = p(() => import("./pages/platform/Ops"), "Admins");
const PlatformSupport = p(() => import("./pages/platform/Ops"), "PlatformSupport");
// business
const Dashboard = p(() => import("./pages/business/Dashboard"), "Dashboard");
const Scanner = p(() => import("./pages/business/Scanner"), "Scanner");
const Customers = p(() => import("./pages/business/Customers"), "Customers");
const CustomerDetail = p(() => import("./pages/business/Customers"), "CustomerDetail");
const Activity = p(() => import("./pages/business/Customers"), "Activity");
const Program = p(() => import("./pages/business/Program"), "Program");
const Campaigns = p(() => import("./pages/business/Marketing"), "Campaigns");
const Automations = p(() => import("./pages/business/Marketing"), "Automations");
const Team = p(() => import("./pages/business/Settings"), "Team");
const BusinessSettings = p(() => import("./pages/business/Settings"), "BusinessSettings");
const Billing = p(() => import("./pages/business/Settings"), "Billing");
const Support = p(() => import("./pages/business/Settings"), "Support");

function Guard({ children, platform }: { children: ReactNode; platform?: boolean }) {
  const { me, loading, inBusiness } = useAuth();
  const loc = useLocation();
  if (loading) return <Spinner />;
  if (!me) return <Navigate to={`/login?next=${encodeURIComponent(loc.pathname)}`} replace />;
  if (platform && !me.is_superadmin) return <Navigate to="/app" replace />;
  if (!platform && !inBusiness) return <Navigate to={me.is_superadmin ? "/admin" : "/login"} replace />;
  return <>{children}</>;
}

function Home() {
  const { me, loading, inBusiness } = useAuth();
  if (loading) return <Spinner />;
  if (!me) return <Navigate to="/login" replace />;
  return <Navigate to={inBusiness ? "/app" : me.is_superadmin ? "/admin" : "/login"} replace />;
}

function StartPage() {
  const { can } = useAuth();
  return can("stats.view") ? <Dashboard /> : <Navigate to="/app/escanear" replace />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <AuthProvider>
          <BrowserRouter>
            <Suspense fallback={<Spinner />}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/login" element={<Login />} />
                <Route path="/aceptar-invitacion" element={<AcceptInvite />} />
                <Route path="/recuperar" element={<Forgot />} />
                <Route path="/restablecer" element={<Reset />} />
                <Route path="/r/:slug" element={<Register />} />
                <Route path="/tarjeta/:serial" element={<CustomerCard />} />
                <Route path="/baja" element={<Unsubscribe />} />

                <Route path="/admin" element={<Guard platform><AppShell mode="platform" /></Guard>}>
                  <Route index element={<Overview />} />
                  <Route path="negocios" element={<Businesses />} />
                  <Route path="negocios/nuevo" element={<CreateBusiness />} />
                  <Route path="negocios/:id" element={<BusinessDetail />} />
                  <Route path="planes" element={<Plans />} />
                  <Route path="costes" element={<Costs />} />
                  <Route path="salud" element={<Health />} />
                  <Route path="actividad" element={<Audit />} />
                  <Route path="administradores" element={<Admins />} />
                  <Route path="soporte" element={<PlatformSupport />} />
                </Route>

                <Route path="/app" element={<Guard><AppShell mode="business" /></Guard>}>
                  <Route index element={<StartPage />} />
                  <Route path="escanear" element={<Scanner />} />
                  <Route path="clientes" element={<Customers />} />
                  <Route path="clientes/:id" element={<CustomerDetail />} />
                  <Route path="movimientos" element={<Activity />} />
                  <Route path="programa" element={<Program />} />
                  <Route path="campanas" element={<Campaigns />} />
                  <Route path="automatizaciones" element={<Automations />} />
                  <Route path="equipo" element={<Team />} />
                  <Route path="ajustes" element={<BusinessSettings />} />
                  <Route path="facturacion" element={<Billing />} />
                  <Route path="soporte" element={<Support />} />
                </Route>
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </BrowserRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
