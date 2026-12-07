import { type ReactNode, useEffect, useState } from "react";
import { Link, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { Logo } from "../App";
import { ResultView, VerdictBanner } from "../ResultView";
import { api, useAction, useApi } from "../api";
import { useAuth } from "../auth";
import type { PublicResult, Verdict } from "../types";
import { Button, CERTIFICATE_FILES, DropZone, Field, Form, Loading, Notice, Select, TextArea, VerdictBadge, formatDate, formatTime, useTitle } from "../ui";

interface Config {
  public_verification: boolean;
  max_upload_mb: number;
  retention_days: number;
}

export function SiteLayout() {
  const { user, checking } = useAuth();
  const { pathname } = useLocation();
  return (
    <>
      <header className="site-head">
        <Logo />
        {!checking && pathname !== "/login" && (
          <nav className="actions" aria-label="Account">
            {user ? (
              <Link className="button secondary" to="/app/verify">
                Open workspace
              </Link>
            ) : (
              <>
                <Link className="button quiet" to="/request-access">
                  Request access
                </Link>
                <Link className="button secondary" to="/login">
                  Sign in
                </Link>
              </>
            )}
          </nav>
        )}
      </header>
      <main className={`site ${["/login", "/request-access", "/set-password", "/scan"].includes(pathname) ? "narrow" : ""}`}>
        <Outlet />
      </main>
    </>
  );
}

// --- checking without an account ---------------------------------------------------------------------

const MEANINGS: [Verdict, string][] = [
  ["authentic", "The institution issued it, and the details are the same."],
  ["mismatch", "The number is real, but something on this copy was changed."],
  ["not_on_record", "The institution has no certificate with this number."],
  ["revoked", "It was issued, then withdrawn. It is no longer valid."],
  ["needs_review", "Something is unclear, so a person at the institution should look."],
  ["unverifiable", "The institution doesn't keep its records here, so we can't say either way."],
];

export function Home() {
  useTitle("");
  const config = useApi<Config>("/public/config");
  const [result, setResult] = useState<PublicResult | null>(null);
  const [mode, setMode] = useState<"file" | "number">("file");
  const check = useAction(async ([file]: File[]) => {
    const form = new FormData();
    form.append("file", file!);
    setResult(await api.post<PublicResult>("/public/verify", form));
    window.scrollTo(0, 0);
  });

  if (result) {
    return (
      <div className="stack">
        <VerdictBanner {...result} />
        <div className="actions">
          <Button kind="primary" onClick={() => setResult(null)}>
            Check another
          </Button>
          <span className="soft">
            Reference {result.reference}, {formatTime(result.created_at)}. Your file was not kept.
          </span>
        </div>
        <ResultView checks={result.checks} pages={[result.preview]} />
      </div>
    );
  }

  const open = config.data?.public_verification !== false;
  return (
    <>
      <div className="hero">
        <div>
          <h1>Check a certificate with the institution that issued it</h1>
          <p>Upload a degree or certificate. Its details are read from the page and compared with the issuing institution's own records.</p>
        </div>
        <div>
          {open ? (
            <>
              <div className="tabs" role="tablist" aria-label="How to check">
                <button type="button" role="tab" aria-selected={mode === "file"} onClick={() => setMode("file")}>
                  Upload a copy
                </button>
                <button type="button" role="tab" aria-selected={mode === "number"} onClick={() => setMode("number")}>
                  Enter its number
                </button>
              </div>
              {mode === "file" ? (
                <div className="stack">
                  <DropZone
                    accept={CERTIFICATE_FILES}
                    busy={check.busy}
                    onFiles={(files) => void check.run(files)}
                    title={check.busy ? "Reading the certificate and checking records" : "Choose a file or drop it here"}
                    hint={check.busy ? "This takes a few seconds" : `PDF, photo or scan, up to ${config.data?.max_upload_mb ?? 15} MB. The file isn't kept.`}
                  />
                  {check.error && <Notice>{check.error}</Notice>}
                </div>
              ) : (
                <NumberLookup />
              )}
            </>
          ) : (
            <Notice tone="neutral">
              Checking is open to approved organisations. <Link to="/login">Sign in</Link> or <Link to="/request-access">request access</Link>.
            </Notice>
          )}
        </div>
      </div>

      <section className="explain">
        <div>
          <h2>What the answer means</h2>
          <p>
            Only the institution's record can confirm a certificate. Software that judges by appearance alone will pass a careful forgery, so this
            service never does.
          </p>
          <p>When there is no record to compare with, you are told that plainly instead of being given a guess.</p>
        </div>
        <dl className="meanings">
          {MEANINGS.map(([verdict, text]) => (
            <div key={verdict}>
              <dt>
                <VerdictBadge verdict={verdict} />
              </dt>
              <dd>{text}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}

function NumberLookup() {
  const institutions = useApi<{ id: string; name: string }[]>("/public/institutions");
  const [values, setValues] = useState({ institution_id: "", serial: "", holder_name: "" });
  const [reply, setReply] = useState<{ result: string; institution?: string } | null>(null);
  const look = useAction(async () => {
    setReply(null);
    setReply(await api.post("/public/lookup", values));
  });
  const set = (key: string) => (e: { target: { value: string } }) => {
    setReply(null);
    setValues((v) => ({ ...v, [key]: e.target.value }));
  };
  return (
    <Form onSubmit={() => (values.institution_id ? void look.run() : look.setError("Choose the institution."))}>
      <Select
        label="Institution"
        value={values.institution_id}
        onChange={(v) => set("institution_id")({ target: { value: v } })}
        options={[["", "Choose an institution"], ...(institutions.data ?? []).map((i): [string, string] => [i.id, i.name])]}
      />
      <div className="row">
        <Field label="Certificate number" value={values.serial} onChange={set("serial")} minLength={3} maxLength={80} autoComplete="off" />
        <Field label="Holder's full name" value={values.holder_name} onChange={set("holder_name")} minLength={2} maxLength={160} autoComplete="off" />
      </div>
      <div className="actions">
        <Button type="submit" kind="primary" busy={look.busy}>
          Check records
        </Button>
      </div>
      {look.error && <Notice>{look.error}</Notice>}
      {reply?.result === "valid" && (
        <Notice tone="good">{reply.institution} issued this number to this person. Upload the copy to check the qualification and grade as well.</Notice>
      )}
      {reply?.result === "revoked" && <Notice>{reply.institution} issued this certificate and has since withdrawn it.</Notice>}
      {reply?.result === "no_match" && (
        <Notice tone="unsure">No certificate has this number and name together. Check the spelling, exactly as printed.</Notice>
      )}
      {reply?.result === "unavailable" && <Notice tone="unsure">This record is being investigated and can't be confirmed right now.</Notice>}
    </Form>
  );
}

// --- arriving from a QR code ---------------------------------------------------------------------------

interface Scan {
  result: "valid" | "revoked" | "superseded" | "suspended" | "unavailable" | "forged";
  institution: string | null;
  details: Record<string, string | number | null> | null;
}

const SCAN_TEXT: Record<Scan["result"], { verdict: Verdict; title: string; text: string }> = {
  valid: { verdict: "authentic", title: "Genuine security code", text: "Now compare these details with the certificate in your hand. They must be identical." },
  revoked: { verdict: "revoked", title: "Revoked by the institution", text: "This certificate was issued and has since been withdrawn. It is no longer valid." },
  superseded: {
    verdict: "needs_review",
    title: "The record has changed",
    text: "The institution has corrected this record since the certificate was printed. Ask the holder for the current version.",
  },
  suspended: { verdict: "unverifiable", title: "Registry suspended", text: "This institution's records are suspended, so they can't be relied on." },
  unavailable: { verdict: "needs_review", title: "Can't be confirmed right now", text: "This record is being investigated. Contact the institution." },
  forged: { verdict: "mismatch", title: "The QR code is not genuine", text: "It was not signed by a registered institution. Don't rely on this certificate." },
};

const DETAIL_LABELS: [string, string][] = [
  ["holder_name", "Name"],
  ["course", "Qualification"],
  ["grade", "Grade"],
  ["serial", "Certificate number"],
  ["roll_number", "Roll number"],
  ["issue_date", "Date"],
  ["award_year", "Award year"],
];

export function ScanPage() {
  useTitle("Scan result");
  const { hash } = useLocation();
  const [scan, setScan] = useState<Scan | null>(null);
  const load = useAction(async (token: string) => setScan(await api.post<Scan>("/public/scan", { token })));
  const { run } = load;
  useEffect(() => {
    if (hash.length > 1) void run(hash.slice(1));
  }, [hash, run]);

  if (hash.length < 2) {
    return (
      <Notice tone="neutral">
        Point your phone's camera at the QR code on a certificate, or <Link to="/">upload a copy</Link>.
      </Notice>
    );
  }
  if (load.error) return <Notice>{load.error}</Notice>;
  if (!scan) return <Loading label="Checking the code" />;
  const { verdict, title, text } = SCAN_TEXT[scan.result];
  return (
    <div className="stack">
      <VerdictBanner verdict={verdict} title={title} summary={text} />
      {scan.details && (
        <div className="panel padded">
          <dl className="facts">
            <dt>Institution</dt>
            <dd>{scan.institution}</dd>
            {DETAIL_LABELS.map(([key, label]) =>
              scan.details![key] ? (
                <FactRow key={key} label={label}>
                  {key === "issue_date" ? formatDate(String(scan.details![key])) : scan.details![key]}
                </FactRow>
              ) : null,
            )}
          </dl>
        </div>
      )}
      <p className="soft">A QR code can be copied onto someone else's certificate, so matching details matter as much as the code.</p>
    </div>
  );
}

function FactRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  );
}

// --- accounts -----------------------------------------------------------------------------------------

export function Login() {
  useTitle("Sign in");
  const { user, signIn } = useAuth();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/app/verify";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const submit = useAction(() => signIn(email, password));
  if (user) return <Navigate to={from} replace />;
  return (
    <div className="stack">
      <h1>Sign in</h1>
      <Form onSubmit={() => void submit.run()}>
        <Field label="Email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
        <Field label="Password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        {submit.error && <Notice>{submit.error}</Notice>}
        <Button type="submit" kind="primary" busy={submit.busy}>
          Sign in
        </Button>
      </Form>
      <p className="soft">
        No account? <Link to="/request-access">Request access</Link>. Forgotten your password? Ask your platform administrator for a new link.
      </p>
    </div>
  );
}

export function RequestAccess() {
  useTitle("Request access");
  const [values, setValues] = useState({ kind: "verifier", name: "", email: "", password: "", organisation: "", reason: "" });
  const [sent, setSent] = useState(false);
  const submit = useAction(async () => {
    await api.post("/auth/request-access", values);
    setSent(true);
  });
  const set = (key: string) => (e: { target: { value: string } }) => setValues((v) => ({ ...v, [key]: e.target.value }));
  if (sent) {
    return (
      <div className="stack">
        <h1>Request received</h1>
        <p>An administrator will check who you are before approving it. You can then sign in with the email and password you chose.</p>
        <Link to="/">Back to the start page</Link>
      </div>
    );
  }
  return (
    <div className="stack">
      <h1>Request access</h1>
      <Form onSubmit={() => void submit.run()}>
        <Select
          label="What will you use it for?"
          value={values.kind}
          onChange={(v) => set("kind")({ target: { value: v } })}
          options={[
            ["verifier", "Checking certificates (employer, agency, admissions)"],
            ["registrar", "Keeping our institution's records"],
          ]}
        />
        <Field
          label={values.kind === "registrar" ? "Institution" : "Organisation"}
          value={values.organisation}
          onChange={set("organisation")}
          minLength={2}
          maxLength={200}
          autoComplete="organization"
        />
        <Field label="Your name" value={values.name} onChange={set("name")} minLength={2} maxLength={120} autoComplete="name" />
        <Field label="Work email" type="email" value={values.email} onChange={set("email")} maxLength={200} autoComplete="email" />
        <Field label="Password" type="password" value={values.password} onChange={set("password")} minLength={12} maxLength={200} autoComplete="new-password" hint="At least 12 characters" />
        <TextArea label="Anything that helps us confirm who you are" optional value={values.reason} onChange={(v) => set("reason")({ target: { value: v } })} />
        {submit.error && <Notice>{submit.error}</Notice>}
        <Button type="submit" kind="primary" busy={submit.busy}>
          Send request
        </Button>
      </Form>
    </div>
  );
}

export function SetPassword() {
  useTitle("Set password");
  const token = useLocation().hash.slice(1);
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const submit = useAction(async () => {
    await api.post("/auth/reset", { token, password });
    navigate("/login", { replace: true });
  });
  if (!token) return <Notice>This link is incomplete. Copy the whole address from your administrator's message.</Notice>;
  return (
    <div className="stack">
      <h1>Choose your password</h1>
      <Form onSubmit={() => void submit.run()}>
        <Field label="New password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={12} maxLength={200} autoComplete="new-password" hint="At least 12 characters" autoFocus />
        {submit.error && <Notice>{submit.error}</Notice>}
        <Button type="submit" kind="primary" busy={submit.busy}>
          Save password
        </Button>
      </Form>
    </div>
  );
}
