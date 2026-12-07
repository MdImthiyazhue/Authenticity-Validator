import {
  Activity,
  Award,
  Building2,
  ChartColumn,
  Fingerprint,
  History,
  Inbox,
  LogOut,
  Menu,
  ScanSearch,
  ShieldBan,
  UserRound,
  UsersRound,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, NavLink, Navigate, Outlet, Route, Routes, useLocation } from "react-router";
import { useApi } from "./api";
import { useAuth, useUser } from "./auth";
import { Account } from "./pages/Account";
import { ActivityLog, Blocklist, Institutions, People } from "./pages/Admin";
import { CertificateList, CertificatePage, ImportPage } from "./pages/Certificates";
import { CheckPage, Checks, Reviews, VerifyPage } from "./pages/Checks";
import { Home, Login, RequestAccess, ScanPage, SetPassword, SiteLayout } from "./pages/Public";
import { Overview } from "./pages/Overview";
import { Specimens } from "./pages/Specimens";
import type { Insights, Role } from "./types";
import { Button, Empty, Loading } from "./ui";

export function App() {
  return (
    <Routes>
      <Route element={<SiteLayout />}>
        <Route index element={<Home />} />
        <Route path="scan" element={<ScanPage />} />
        <Route path="login" element={<Login />} />
        <Route path="request-access" element={<RequestAccess />} />
        <Route path="set-password" element={<SetPassword />} />
        <Route path="*" element={<NotFound />} />
      </Route>
      <Route path="app" element={<Shell />}>
        <Route index element={<Overview />} />
        <Route path="verify" element={<VerifyPage />} />
        <Route path="checks" element={<Checks />} />
        <Route path="checks/:id" element={<CheckPage />} />
        <Route path="account" element={<Account />} />
        <Route element={<Only roles={["admin", "registrar"]} />}>
          <Route path="reviews" element={<Reviews />} />
          <Route path="certificates" element={<CertificateList />} />
          <Route path="certificates/import" element={<ImportPage />} />
          <Route path="certificates/:id" element={<CertificatePage />} />
          <Route path="specimens" element={<Specimens />} />
          <Route path="blocklist" element={<Blocklist />} />
          <Route path="activity" element={<ActivityLog />} />
        </Route>
        <Route element={<Only roles={["admin"]} />}>
          <Route path="institutions" element={<Institutions />} />
          <Route path="people" element={<People />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

function NotFound() {
  return (
    <Empty title="Page not found">
      <p>The address may be mistyped, or the page may have moved.</p>
      <Link to="/">Go to the start page</Link>
    </Empty>
  );
}

function Only({ roles }: { roles: Role[] }) {
  return roles.includes(useUser().role) ? <Outlet /> : <NotFound />;
}

function Shell() {
  const { user, checking, signOut } = useAuth();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    setOpen(false);
    window.scrollTo(0, 0);
  }, [location.pathname]);

  if (checking) return <Loading />;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;

  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <div className="top-bar">
        <Logo />
        <button type="button" className="icon-button" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(!open)}>
          {open ? <X aria-hidden /> : <Menu aria-hidden />}
        </button>
      </div>
      <div className={`side ${open ? "open" : ""}`}>
        <Logo />
        <Navigation role={user.role} />
        <div className="who">
          <strong>{user.name}</strong>
          <span className="soft">{user.institution?.name ?? user.organisation ?? user.email}</span>
          <Button kind="quiet" style={{ marginLeft: "-0.875rem" }} icon={<LogOut aria-hidden />} onClick={() => void signOut()}>
            Sign out
          </Button>
        </div>
      </div>
      <main id="main" className="main">
        <Outlet />
      </main>
    </div>
  );
}

export function Logo() {
  return (
    <Link className="logo" to="/">
      <img src="/icon.svg" alt="" /> Authenticity Validator
    </Link>
  );
}

function Navigation({ role }: { role: Role }) {
  const location = useLocation();
  const { data, reload } = useApi<Insights>("/insights?days=7");
  // Counts change as people work, so refresh them when moving between pages.
  useEffect(reload, [location.pathname, reload]);
  useEffect(() => {
    window.addEventListener("counts-changed", reload);
    return () => window.removeEventListener("counts-changed", reload);
  }, [reload]);
  const institution = role !== "verifier";
  return (
    <nav aria-label="Main">
      <Item to="/app/verify" icon={<ScanSearch aria-hidden />}>
        Verify
      </Item>
      <Item to="/app" end icon={<ChartColumn aria-hidden />}>
        Overview
      </Item>
      <Item to="/app/checks" icon={<History aria-hidden />}>
        Past checks
      </Item>
      {institution && (
        <>
          <Item to="/app/reviews" icon={<Inbox aria-hidden />} count={data?.open_reviews}>
            Reviews
          </Item>
          <Item to="/app/certificates" icon={<Award aria-hidden />}>
            Certificates
          </Item>
          <Item to="/app/specimens" icon={<Fingerprint aria-hidden />}>
            Seals and signatures
          </Item>
          <Item to="/app/blocklist" icon={<ShieldBan aria-hidden />}>
            Blocklist
          </Item>
          <Item to="/app/activity" icon={<Activity aria-hidden />}>
            Activity log
          </Item>
        </>
      )}
      {role === "admin" && (
        <>
          <Item to="/app/institutions" icon={<Building2 aria-hidden />}>
            Institutions
          </Item>
          <Item to="/app/people" icon={<UsersRound aria-hidden />} count={data?.pending_users}>
            People
          </Item>
        </>
      )}
      <Item to="/app/account" icon={<UserRound aria-hidden />}>
        Account
      </Item>
    </nav>
  );
}

function Item({ to, icon, children, count, end }: { to: string; icon: ReactNode; children: ReactNode; count?: number; end?: boolean }) {
  return (
    <NavLink to={to} end={end}>
      {icon} {children}
      {!!count && (
        <span className="count">
          {count}
          <span className="sr-only"> waiting</span>
        </span>
      )}
    </NavLink>
  );
}
