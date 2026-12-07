import { Download, FileSpreadsheet, Plus, QrCode, ShieldCheck } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { api, query, useAction, useApi, useDebounced } from "../api";
import { useUser } from "../auth";
import type { Certificate, CertificateDetail, Institution, Page } from "../types";
import {
  Badge,
  Button,
  Dialog,
  DropZone,
  Empty,
  Field,
  Form,
  Loading,
  Notice,
  PageHead,
  Pager,
  SearchBox,
  Select,
  TextArea,
  formatDate,
  formatTime,
  plural,
  useTitle,
  useToast,
} from "../ui";

/** Registrars always work on their own institution. Administrators pick one, kept in the address. */
export function useInstitution() {
  const user = useUser();
  const admin = user.role === "admin";
  const [params, setParams] = useSearchParams();
  const list = useApi<Institution[]>(admin ? "/admin/institutions" : null);
  const chosen = params.get("institution") ?? "";
  const first = list.data?.[0]?.id;
  useEffect(() => {
    if (admin && !chosen && first) setParams((p) => ({ ...Object.fromEntries(p), institution: first }), { replace: true });
  }, [admin, chosen, first, setParams]);

  const id = admin ? chosen : user.institution?.id;
  const picker =
    admin && list.data?.length ? (
      <Select
        label="Institution"
        hideLabel
        value={chosen}
        onChange={(v) => setParams({ institution: v })}
        options={list.data.map((i): [string, string] => [i.id, i.name])}
      />
    ) : null;
  return {
    ready: Boolean(id),
    none: admin && list.data?.length === 0,
    /** Adds the chosen institution to an API path. */
    scoped: (path: string, params: Record<string, string | number | undefined | null> = {}) =>
      `${path}${query({ ...params, institution_id: admin ? chosen : undefined })}`,
    /** Adds it to a page link. */
    link: (path: string) => (admin ? `${path}?institution=${chosen}` : path),
    picker,
  };
}

export function NoInstitution() {
  return (
    <div className="panel">
      <Empty title="No institutions yet">
        <p>Add an institution before working with its records.</p>
        <Link to="/app/institutions">Go to institutions</Link>
      </Empty>
    </div>
  );
}

// --- list ------------------------------------------------------------------------------------------------

export function CertificateList() {
  const inst = useInstitution();
  const [params] = useSearchParams();
  const batch = params.get("batch") ?? "";
  const [q, setQ] = useState("");
  const search = useDebounced(q);
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [dialog, setDialog] = useState<"add" | "integrity" | null>(null);
  const path = inst.ready ? inst.scoped("/registry/certificates", { q: search, status, batch, page }) : null;
  const { data, error, reload } = useApi<Page<Certificate>>(path);
  if (inst.none) return <NoInstitution />;
  return (
    <>
      <PageHead title="Certificates" intro="The official record. Verifications are answered from here.">
        <Button icon={<ShieldCheck aria-hidden />} onClick={() => setDialog("integrity")}>
          Check integrity
        </Button>
        <Link className="button secondary" to={inst.link("/app/certificates/import")}>
          <FileSpreadsheet aria-hidden /> Import
        </Link>
        <Button kind="primary" icon={<Plus aria-hidden />} onClick={() => setDialog("add")}>
          Add certificate
        </Button>
      </PageHead>
      <div className="filters">
        {inst.picker}
        <SearchBox
          label="Search by name, number or roll number"
          value={q}
          onChange={(v) => {
            setQ(v);
            setPage(1);
          }}
        />
        <Select
          label="Status"
          hideLabel
          value={status}
          onChange={(v) => {
            setStatus(v);
            setPage(1);
          }}
          options={[
            ["", "Any status"],
            ["active", "Active"],
            ["revoked", "Revoked"],
          ]}
        />
      </div>
      {batch && (
        <div className="actions" style={{ marginBottom: "1rem" }}>
          <span>Showing one import.</span>
          <a className="button secondary" href={`/api${inst.scoped(`/registry/batches/${batch}/certificates.zip`)}`} download>
            <Download aria-hidden /> Download all as PDF
          </a>
          <Link to={inst.link("/app/certificates")}>Show everything</Link>
        </div>
      )}
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data && data.items.length === 0 && (
        <div className="panel">
          {search || status ? (
            <Empty title="Nothing matches">
              <p>Try a different search.</p>
            </Empty>
          ) : (
            <Empty title="No certificates yet">
              <p>Import your existing records from a spreadsheet, or add one by hand.</p>
              <Link to={inst.link("/app/certificates/import")}>Import a spreadsheet</Link>
            </Empty>
          )}
        </div>
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="panel table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Holder</th>
                  <th>Number</th>
                  <th>Qualification</th>
                  <th>Year</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((c) => (
                  <tr key={c.id} className="linked">
                    <td>
                      <Link className="cover" to={inst.link(`/app/certificates/${c.id}`)}>
                        {c.holder_name}
                      </Link>
                      {c.roll_number && <div className="soft">{c.roll_number}</div>}
                    </td>
                    <td className="nowrap">{c.serial}</td>
                    <td>{c.course}</td>
                    <td>{c.award_year}</td>
                    <td>{c.status === "active" ? <Badge tone="good">Active</Badge> : <Badge tone="bad">Revoked</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager data={data} onPage={setPage} />
        </>
      )}
      {dialog === "add" && (
        <RecordDialog
          title="Add certificate"
          onClose={() => setDialog(null)}
          onSave={async (values) => {
            await api.post(inst.scoped("/registry/certificates"), values);
            reload();
          }}
        />
      )}
      {dialog === "integrity" && <IntegrityDialog path={inst.scoped("/registry/integrity-check")} onClose={() => setDialog(null)} />}
    </>
  );
}

interface Integrity {
  ok: boolean;
  entries: number;
  records: number;
  head: string;
  problems: string[];
}

function IntegrityDialog({ path, onClose }: { path: string; onClose: () => void }) {
  const [result, setResult] = useState<Integrity | null>(null);
  const [seal, setSeal] = useState("");
  const check = useAction(async () => setResult(await api.post<Integrity>(path, { seal })));
  const { run } = check;
  useEffect(() => void run(), [run]);
  return (
    <Dialog title="Registry integrity" onClose={onClose}>
      <div className="stack">
        <p className="soft">
          Every change is signed and linked to the one before it. This walks the whole history and compares it with the records, so edits made directly
          in the database show up.
        </p>
        {check.error && <Notice>{check.error}</Notice>}
        {!result && !check.error && <Loading label="Checking every entry" />}
        {result?.ok && (
          <Notice tone="good">
            All {plural(result.records, "record")} and {plural(result.entries, "entry", "entries")} are intact.
          </Notice>
        )}
        {result && !result.ok && (
          <Notice>
            <strong>Tampering detected.</strong>
            <ul>
              {result.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          </Notice>
        )}
        {result && (
          <dl className="facts">
            <dt>Latest seal</dt>
            <dd className="mono">{result.head}</dd>
          </dl>
        )}
        {result && (
          <Form onSubmit={() => void run()}>
            <Field
              label="Compare with a seal you saved earlier"
              optional
              value={seal}
              onChange={(e) => setSeal(e.target.value)}
              maxLength={64}
              hint="Note the latest seal somewhere outside this system now and then. A rewritten history can't contain it."
            />
            <div className="actions">
              <Button type="submit" busy={check.busy}>
                Check again
              </Button>
            </div>
          </Form>
        )}
      </div>
    </Dialog>
  );
}

// --- add and edit ---------------------------------------------------------------------------------------------

type Values = { serial: string; holder_name: string; roll_number: string; course: string; grade: string; award_year: number | null; issue_date: string | null };

function RecordDialog({
  title,
  initial,
  amending,
  onSave,
  onClose,
}: {
  title: string;
  initial?: Certificate;
  amending?: boolean;
  onSave: (values: Values & { reason?: string }) => Promise<void>;
  onClose: () => void;
}) {
  const toast = useToast();
  const [v, setV] = useState({
    serial: initial?.serial ?? "",
    holder_name: initial?.holder_name ?? "",
    roll_number: initial?.roll_number ?? "",
    course: initial?.course ?? "",
    grade: initial?.grade ?? "",
    award_year: String(initial?.award_year ?? new Date().getFullYear()),
    issue_date: initial?.issue_date ?? "",
  });
  const [reason, setReason] = useState("");
  const set = (key: keyof typeof v) => (e: { target: { value: string } }) => setV((old) => ({ ...old, [key]: e.target.value }));
  const save = useAction(async () => {
    await onSave({ ...v, award_year: Number(v.award_year) || null, issue_date: v.issue_date || null, ...(amending ? { reason } : {}) });
    toast("Saved");
    onClose();
  });
  return (
    <Dialog title={title} onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <Field label="Holder's name" value={v.holder_name} onChange={set("holder_name")} maxLength={160} autoComplete="off" hint="As printed on the certificate" />
        <Field label="Qualification" value={v.course} onChange={set("course")} maxLength={200} placeholder="B.Sc. Physics" />
        <div className="row">
          <Field label="Certificate number" value={v.serial} onChange={set("serial")} minLength={3} maxLength={80} />
          <Field label="Roll number" optional value={v.roll_number} onChange={set("roll_number")} maxLength={60} />
        </div>
        <div className="row">
          <Field label="Grade" optional value={v.grade} onChange={set("grade")} maxLength={60} />
          <Field label="Award year" type="number" min={1900} max={2100} value={v.award_year} onChange={set("award_year")} />
        </div>
        <Field label="Date of issue" optional type="date" value={v.issue_date} onChange={set("issue_date")} />
        {amending && <TextArea label="Reason for the change" hint="Kept permanently in this record's history." value={reason} onChange={setReason} minLength={5} />}
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            Save
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}

// --- one record --------------------------------------------------------------------------------------------------

const ACTIONS: Record<string, string> = { add: "Added", amend: "Corrected", revoke: "Revoked", reinstate: "Reinstated" };

export function CertificatePage() {
  const { id } = useParams();
  const inst = useInstitution();
  const base = `/registry/certificates/${id}`;
  const { data: c, error, reload } = useApi<CertificateDetail>(inst.ready ? inst.scoped(base) : null);
  const [dialog, setDialog] = useState<"edit" | "status" | null>(null);
  useTitle(c?.holder_name ?? "Certificate");
  if (error) return <Notice>{error}</Notice>;
  if (!c) return <Loading />;
  const revoked = c.status === "revoked";
  const usable = c.intact && !revoked;
  return (
    <>
      <PageHead title={c.holder_name} intro={c.course}>
        {usable && (
          <>
            <a className="button primary" href={`/api${inst.scoped(`${base}/certificate.pdf`)}`} download>
              <Download aria-hidden /> Certificate PDF
            </a>
            <a className="button secondary" href={`/api${inst.scoped(`${base}/qr.png`)}`} download>
              <QrCode aria-hidden /> QR code only
            </a>
          </>
        )}
        {c.intact && <Button onClick={() => setDialog("edit")}>Correct details</Button>}
        {c.intact && (
          <Button kind={revoked ? "secondary" : "danger"} onClick={() => setDialog("status")}>
            {revoked ? "Reinstate" : "Revoke"}
          </Button>
        )}
      </PageHead>
      <div className="stack">
        {!c.intact && (
          <Notice>
            <strong>This record was changed outside the application.</strong> It no longer matches what the institution signed, so verifications won't
            confirm it. Restore the database from a backup and find out who has access.
          </Notice>
        )}
        {revoked && (
          <Notice>
            <strong>Revoked.</strong> {c.revoked_reason}
          </Notice>
        )}
        <div className="split">
          <section className="panel padded">
            <dl className="facts">
              <Fact label="Number">{c.serial}</Fact>
              <Fact label="Roll number">{c.roll_number}</Fact>
              <Fact label="Grade">{c.grade}</Fact>
              <Fact label="Award year">{c.award_year}</Fact>
              <Fact label="Date of issue">{formatDate(c.issue_date)}</Fact>
              <Fact label="Last changed">{formatTime(c.updated_at)}</Fact>
            </dl>
          </section>
          <section className="panel history">
            <h2 style={{ paddingBottom: "0.75rem" }}>History</h2>
            <ol>
              {c.history.map((h) => (
                <li key={h.seq}>
                  <strong>{ACTIONS[h.action] ?? h.action}</strong> <span className="soft">{formatTime(h.at)}</span>
                  <div className="soft">{h.actor}</div>
                  {h.note && <div>{h.note}</div>}
                </li>
              ))}
            </ol>
          </section>
        </div>
      </div>
      {dialog === "edit" && (
        <RecordDialog
          title="Correct details"
          initial={c}
          amending
          onClose={() => setDialog(null)}
          onSave={async (values) => {
            await api.put(inst.scoped(base), values);
            reload();
          }}
        />
      )}
      {dialog === "status" && (
        <StatusDialog
          revoked={revoked}
          onClose={() => setDialog(null)}
          onSave={async (reason) => {
            await api.post(inst.scoped(`${base}/${revoked ? "reinstate" : "revoke"}`), { reason });
            reload();
          }}
        />
      )}
    </>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children || <span className="soft">Not recorded</span>}</dd>
    </>
  );
}

function StatusDialog({ revoked, onSave, onClose }: { revoked: boolean; onSave: (reason: string) => Promise<void>; onClose: () => void }) {
  const toast = useToast();
  const [reason, setReason] = useState("");
  const save = useAction(async () => {
    await onSave(reason);
    toast(revoked ? "Reinstated" : "Revoked");
    onClose();
  });
  return (
    <Dialog title={revoked ? "Reinstate certificate" : "Revoke certificate"} onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <p>{revoked ? "Verifications will confirm this certificate again." : "From now on, anyone who checks this certificate is told it was withdrawn."}</p>
        <TextArea label="Reason" hint="Visible to your institution only. Kept permanently." value={reason} onChange={setReason} minLength={5} />
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind={revoked ? "primary" : "danger"} busy={save.busy}>
            {revoked ? "Reinstate" : "Revoke certificate"}
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}

// --- import ---------------------------------------------------------------------------------------------------------

interface ImportResult {
  total: number;
  new: number;
  unchanged: number;
  error_count: number;
  errors: { row: number; serial: string; problems: string[] }[];
  preview: Certificate[];
  batch_id: string | null;
}

export function ImportPage() {
  const inst = useInstitution();
  const navigate = useNavigate();
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const send = (chosen: File, commit: boolean) => {
    const form = new FormData();
    form.append("file", chosen);
    form.append("commit", String(commit));
    form.append("skip_errors", String(commit));
    return api.post<ImportResult>(inst.scoped("/registry/import"), form);
  };
  const preview = useAction(async ([chosen]: File[]) => {
    setResult(null);
    setFile(chosen!);
    setResult(await send(chosen!, false));
  });
  const commit = useAction(async () => {
    const done = await send(file!, true);
    toast(`${plural(done.new, "certificate")} added`);
    const link = inst.link("/app/certificates");
    navigate(`${link}${link.includes("?") ? "&" : "?"}batch=${done.batch_id}`);
  });
  if (inst.none) return <NoInstitution />;
  return (
    <>
      <PageHead title="Import certificates" intro="Nothing is saved until you have seen what was found.">
        <a className="button secondary" href="/api/registry/import/template.csv" download>
          <Download aria-hidden /> Template
        </a>
      </PageHead>
      <div className="stack">
        {inst.picker && <div className="filters">{inst.picker}</div>}
        <DropZone
          accept=".csv,.xlsx"
          busy={preview.busy}
          onFiles={(files) => void preview.run(files)}
          title={preview.busy ? "Checking each row" : file ? `${file.name}. Choose another file` : "Choose a spreadsheet or drop it here"}
          hint="Excel (.xlsx) or CSV, with column headings in the first row"
        />
        {preview.error && <Notice>{preview.error}</Notice>}
        {result && (
          <>
            <dl className="tiles">
              <Tile label="Ready to add" value={result.new} />
              <Tile label="Already on record" value={result.unchanged} />
              <Tile label="With problems" value={result.error_count} />
            </dl>
            {result.errors.length > 0 && (
              <section className="panel">
                <h2 style={{ paddingBottom: "0.75rem" }}>Rows with problems</h2>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Row</th>
                        <th>Number</th>
                        <th>Problem</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.errors.map((e) => (
                        <tr key={e.row}>
                          <td>{e.row}</td>
                          <td>{e.serial || <span className="soft">Missing</span>}</td>
                          <td>{e.problems.join(". ")}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {result.error_count > result.errors.length && <p className="soft">Showing the first {result.errors.length}.</p>}
              </section>
            )}
            {result.preview.length > 0 && (
              <section className="panel">
                <h2 style={{ paddingBottom: "0.75rem" }}>How the first rows were read</h2>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Holder</th>
                        <th>Number</th>
                        <th>Roll number</th>
                        <th>Qualification</th>
                        <th>Grade</th>
                        <th>Year</th>
                        <th>Date</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.preview.map((c) => (
                        <tr key={c.serial}>
                          <td>{c.holder_name}</td>
                          <td className="nowrap">{c.serial}</td>
                          <td>{c.roll_number}</td>
                          <td>{c.course}</td>
                          <td>{c.grade}</td>
                          <td>{c.award_year}</td>
                          <td className="nowrap">{formatDate(c.issue_date)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
            {commit.error && <Notice>{commit.error}</Notice>}
            {result.new > 0 ? (
              <div className="actions">
                <Button kind="primary" busy={commit.busy} onClick={() => void commit.run()}>
                  Add {plural(result.new, "certificate")}
                </Button>
                {result.error_count > 0 && <span className="soft">Rows with problems will be left out.</span>}
              </div>
            ) : (
              <Notice tone="neutral">There is nothing new to add from this file.</Notice>
            )}
          </>
        )}
      </div>
    </>
  );
}

function Tile({ label, value }: { label: string; value: number }) {
  return (
    <div className="tile">
      <dt>{label}</dt>
      <dd>{value.toLocaleString()}</dd>
    </div>
  );
}
