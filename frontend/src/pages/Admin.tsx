import { Plus } from "lucide-react";
import { useState } from "react";
import { api, countsChanged, query, useAction, useApi, useDebounced } from "../api";
import { useUser } from "../auth";
import type { Institution, Page, Role, User } from "../types";
import {
  Badge,
  Button,
  CopyButton,
  Dialog,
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
  formatTime,
  useToast,
} from "../ui";

// --- institutions ---------------------------------------------------------------------------------------

export function Institutions() {
  const { data, error, reload } = useApi<Institution[]>("/admin/institutions");
  const [editing, setEditing] = useState<Institution | "new" | null>(null);
  return (
    <>
      <PageHead title="Institutions" intro="Only add an institution after confirming who you are dealing with. Verifiers trust whatever it records.">
        <Button kind="primary" icon={<Plus aria-hidden />} onClick={() => setEditing("new")}>
          Add institution
        </Button>
      </PageHead>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && (
        <div className="panel">
          <Empty title="No institutions yet">
            <p>Add the first one, then give its registrar an account under People.</p>
          </Empty>
        </div>
      )}
      {!!data?.length && (
        <div className="panel table-wrap">
          <table>
            <thead>
              <tr>
                <th>Institution</th>
                <th>Code</th>
                <th className="number">Certificates</th>
                <th>Complete from</th>
                <th>Status</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.map((i) => (
                <tr key={i.id}>
                  <td>
                    <strong>{i.name}</strong>
                    <div className="soft">{i.location}</div>
                  </td>
                  <td>{i.code}</td>
                  <td className="number">{i.certificates.toLocaleString()}</td>
                  <td>{i.complete_from_year ?? <span className="soft">Not stated</span>}</td>
                  <td>{i.status === "active" ? <Badge tone="good">Active</Badge> : <Badge tone="bad">Suspended</Badge>}</td>
                  <td className="number">
                    <Button onClick={() => setEditing(i)}>Edit</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && <InstitutionDialog institution={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={reload} />}
    </>
  );
}

function InstitutionDialog({ institution: i, onClose, onSaved }: { institution: Institution | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [v, setV] = useState({
    name: i?.name ?? "",
    code: i?.code ?? "",
    aliases: i?.aliases.join("\n") ?? "",
    location: i?.location ?? "",
    contact_email: i?.contact_email ?? "",
    complete_from_year: String(i?.complete_from_year ?? ""),
    status: i?.status ?? "active",
  });
  const set = (key: keyof typeof v) => (e: { target: { value: string } }) => setV((old) => ({ ...old, [key]: e.target.value }));
  const save = useAction(async () => {
    const body = { ...v, aliases: v.aliases.split("\n").filter((a) => a.trim()), complete_from_year: Number(v.complete_from_year) || null };
    await (i ? api.put(`/admin/institutions/${i.id}`, body) : api.post("/admin/institutions", body));
    toast("Saved");
    onSaved();
    onClose();
  });
  return (
    <Dialog title={i ? "Edit institution" : "Add institution"} onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <Field label="Name" value={v.name} onChange={set("name")} minLength={3} maxLength={200} hint="Exactly as printed on its certificates" />
        <TextArea label="Other names used on certificates" optional hint="One per line" value={v.aliases} onChange={(t) => set("aliases")({ target: { value: t } })} />
        <div className="row">
          <Field
            label="Short code"
            value={v.code}
            onChange={(e) => set("code")({ target: { value: e.target.value.toUpperCase() } })}
            pattern="[A-Z0-9]{2,16}"
            title="2 to 16 letters and digits"
            hint="Goes inside QR codes. Can't change after the first certificate."
          />
          <Field
            label="Records complete from"
            optional
            type="number"
            min={1900}
            max={2100}
            value={v.complete_from_year}
            onChange={set("complete_from_year")}
            hint="Older certificates go to review instead of being rejected."
          />
        </div>
        <div className="row">
          <Field label="Location" optional value={v.location} onChange={set("location")} maxLength={200} />
          <Field label="Contact email" optional type="email" value={v.contact_email} onChange={set("contact_email")} maxLength={200} />
        </div>
        {i && (
          <Select
            label="Status"
            value={v.status}
            onChange={(s) => set("status")({ target: { value: s } })}
            options={[
              ["active", "Active"],
              ["suspended", "Suspended: stop answering from its records"],
            ]}
          />
        )}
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

// --- people -------------------------------------------------------------------------------------------------

const ROLES: [Role, string][] = [
  ["verifier", "Verifier: checks certificates"],
  ["registrar", "Registrar: keeps an institution's records"],
  ["admin", "Administrator: runs the platform"],
];
const ROLE_LABEL: Record<Role, string> = { verifier: "Verifier", registrar: "Registrar", admin: "Administrator" };
const STATUS_TONE = { pending: "unsure", active: "good", disabled: "neutral" } as const;
const STATUS_LABEL = { pending: "Waiting for approval", active: "Active", disabled: "Disabled" } as const;

export function People() {
  const me = useUser();
  const [q, setQ] = useState("");
  const search = useDebounced(q);
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const { data, error, reload } = useApi<Page<User>>(`/admin/users${query({ q: search, status, page })}`);
  const institutions = useApi<Institution[]>("/admin/institutions");
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [link, setLink] = useState("");
  return (
    <>
      <PageHead title="People">
        <Button kind="primary" icon={<Plus aria-hidden />} onClick={() => setEditing("new")}>
          Add person
        </Button>
      </PageHead>
      <div className="filters">
        <SearchBox
          label="Search by name, email or organisation"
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
          options={[["", "Any status"], ...Object.entries(STATUS_LABEL)]}
        />
      </div>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.items.length === 0 && (
        <div className="panel">
          <Empty title="Nobody matches" />
        </div>
      )}
      {!!data?.items.length && (
        <>
          <div className="panel table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Person</th>
                  <th>Role</th>
                  <th>Organisation</th>
                  <th>Status</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((u) => (
                  <tr key={u.id}>
                    <td>
                      <strong>{u.name}</strong>
                      <div className="soft">{u.email}</div>
                    </td>
                    <td>{ROLE_LABEL[u.role]}</td>
                    <td>{u.institution?.name ?? u.organisation}</td>
                    <td>
                      <Badge tone={STATUS_TONE[u.status]}>{STATUS_LABEL[u.status]}</Badge>
                    </td>
                    <td className="number">
                      {u.id !== me.id && (
                        <Button kind={u.status === "pending" ? "primary" : "secondary"} onClick={() => setEditing(u)}>
                          {u.status === "pending" ? "Decide" : "Edit"}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager data={data} onPage={setPage} />
        </>
      )}
      {editing === "new" && <NewPersonDialog institutions={institutions.data ?? []} onClose={() => setEditing(null)} onSaved={reload} onLink={setLink} />}
      {editing && editing !== "new" && (
        <PersonDialog user={editing} institutions={institutions.data ?? []} onClose={() => setEditing(null)} onSaved={reload} onLink={setLink} />
      )}
      {link && (
        <Dialog title="Password link" onClose={() => setLink("")}>
          <div className="stack">
            <p>Send this to the person yourself, through a channel you trust. It works once, within 48 hours, and won't be shown again.</p>
            <p className="mono">{link}</p>
            <div className="actions">
              <CopyButton text={link} label="Copy link" />
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}

function InstitutionSelect({ institutions, value, onChange }: { institutions: Institution[]; value: string; onChange: (v: string) => void }) {
  return (
    <Select
      label="Institution"
      value={value}
      onChange={onChange}
      hint={institutions.length ? undefined : "Add the institution first, under Institutions."}
      options={[["", "Choose an institution"], ...institutions.map((i): [string, string] => [i.id, i.name])]}
    />
  );
}

type PersonProps = { institutions: Institution[]; onClose: () => void; onSaved: () => void; onLink: (link: string) => void };

function NewPersonDialog({ institutions, onClose, onSaved, onLink }: PersonProps) {
  const [v, setV] = useState({ name: "", email: "", organisation: "", role: "verifier", institution_id: "" });
  const set = (key: string) => (e: { target: { value: string } }) => setV((old) => ({ ...old, [key]: e.target.value }));
  const save = useAction(async () => {
    const made = await api.post<{ link: string }>("/admin/users", { ...v, institution_id: v.institution_id || null });
    onSaved();
    onClose();
    onLink(made.link);
  });
  return (
    <Dialog title="Add person" onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <Field label="Name" value={v.name} onChange={set("name")} minLength={2} maxLength={120} />
        <Field label="Email" type="email" value={v.email} onChange={set("email")} maxLength={200} />
        <Select label="Role" value={v.role} onChange={(r) => set("role")({ target: { value: r } })} options={ROLES} />
        {v.role === "registrar" ? (
          <InstitutionSelect institutions={institutions} value={v.institution_id} onChange={(id) => set("institution_id")({ target: { value: id } })} />
        ) : (
          <Field label="Organisation" optional value={v.organisation} onChange={set("organisation")} maxLength={200} />
        )}
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            Add and get password link
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}

function PersonDialog({ user, institutions, onClose, onSaved, onLink }: PersonProps & { user: User }) {
  const toast = useToast();
  const pending = user.status === "pending";
  const [role, setRole] = useState<string>(user.role);
  const [institution, setInstitution] = useState(user.institution?.id ?? "");
  const finish = (text: string) => {
    countsChanged();
    toast(text);
    onSaved();
    onClose();
  };
  const save = useAction(async (status: "active" | "disabled", text: string) => {
    await api.put(`/admin/users/${user.id}`, { role, status, institution_id: institution || null });
    finish(text);
  });
  const reject = useAction(async () => {
    await api.delete(`/admin/users/${user.id}`);
    finish("Request rejected");
  });
  const reset = useAction(async () => {
    const { link } = await api.post<{ link: string }>(`/admin/users/${user.id}/reset-link`);
    onClose();
    onLink(link);
  });
  const error = save.error || reject.error || reset.error;
  const current = user.status === "disabled" ? "disabled" : "active";
  return (
    <Dialog title={pending ? "Access request" : user.name} onClose={onClose}>
      <Form onSubmit={() => void save.run(current, pending ? "Approved" : "Saved")}>
        <dl className="facts">
          <dt>Name</dt>
          <dd>{user.name}</dd>
          <dt>Email</dt>
          <dd>{user.email}</dd>
          <dt>Organisation</dt>
          <dd>{user.organisation || <span className="soft">Not given</span>}</dd>
          <dt>{pending ? "Requested" : "Last signed in"}</dt>
          <dd>{formatTime(pending ? user.created_at : user.last_login) || <span className="soft">Never</span>}</dd>
        </dl>
        {user.reason && <p>“{user.reason}”</p>}
        {pending && <Notice tone="neutral">Nothing here has been checked. Contact the organisation through its official number or website before approving.</Notice>}
        <Select label="Role" value={role} onChange={setRole} options={ROLES} />
        {role === "registrar" && <InstitutionSelect institutions={institutions} value={institution} onChange={setInstitution} />}
        {error && <Notice>{error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            {pending ? "Approve" : "Save"}
          </Button>
          {user.status === "active" && (
            <Button busy={reset.busy} onClick={() => void reset.run()}>
              New password link
            </Button>
          )}
          {pending && (
            <Button kind="danger" busy={reject.busy} onClick={() => void reject.run()}>
              Reject
            </Button>
          )}
          {user.status === "active" && (
            <Button kind="danger" onClick={() => void save.run("disabled", "Account disabled")}>
              Disable account
            </Button>
          )}
          {user.status === "disabled" && <Button onClick={() => void save.run("active", "Account enabled")}>Enable account</Button>}
        </div>
      </Form>
    </Dialog>
  );
}

// --- blocklist --------------------------------------------------------------------------------------------------

interface Block {
  id: string;
  kind: "file" | "serial" | "issuer";
  label: string;
  reason: string;
  added_by: string;
  institution: string | null;
  created_at: string;
}
const KINDS = { file: "File", serial: "Certificate number", issuer: "Unrecognised issuer" };

export function Blocklist() {
  const user = useUser();
  const { data, error, reload } = useApi<Block[]>("/blocklist");
  const [adding, setAdding] = useState(false);
  const toast = useToast();
  const remove = useAction(async (id: string) => {
    await api.delete(`/blocklist/${id}`);
    toast("Removed");
    reload();
  });
  return (
    <>
      <PageHead title="Blocklist" intro="Known forged files, numbers that forgers copy, and bodies with no right to award degrees. People are never listed, because names are shared.">
        <Button kind="primary" icon={<Plus aria-hidden />} onClick={() => setAdding(true)}>
          Add entry
        </Button>
      </PageHead>
      {(error || remove.error) && <Notice>{error || remove.error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && (
        <div className="panel">
          <Empty title="Nothing blocked">
            <p>Files are added here when a review ends in “forged”.</p>
          </Empty>
        </div>
      )}
      {!!data?.length && (
        <div className="panel table-wrap">
          <table>
            <thead>
              <tr>
                <th>Entry</th>
                <th>Type</th>
                <th>Reason</th>
                <th>Added</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.map((b) => (
                <tr key={b.id}>
                  <td style={{ overflowWrap: "anywhere" }}>
                    {b.label}
                    {b.institution && <div className="soft">{b.institution}</div>}
                  </td>
                  <td>{KINDS[b.kind]}</td>
                  <td>{b.reason}</td>
                  <td className="nowrap">
                    {formatTime(b.created_at)}
                    <div className="soft">{b.added_by}</div>
                  </td>
                  <td className="number">
                    <Button onClick={() => void remove.run(b.id)}>Remove</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {adding && <BlockDialog admin={user.role === "admin"} onClose={() => setAdding(false)} onSaved={reload} />}
    </>
  );
}

function BlockDialog({ admin, onClose, onSaved }: { admin: boolean; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const institutions = useApi<Institution[]>(admin ? "/admin/institutions" : null);
  const [kind, setKind] = useState<string>(admin ? "issuer" : "serial");
  const [value, setValue] = useState("");
  const [institution, setInstitution] = useState("");
  const [reason, setReason] = useState("");
  const save = useAction(async () => {
    await api.post("/blocklist", { kind, value, institution_id: institution || null, reason });
    toast("Added");
    onSaved();
    onClose();
  });
  const label = { issuer: "Name of the issuer", serial: "Certificate number", file: "File fingerprint" }[kind]!;
  const hint = {
    issuer: "Certificates naming it will be rejected.",
    serial: "Genuine holders are sent to review, so their identity can be confirmed.",
    file: "The 64-character code shown on the check's page.",
  }[kind];
  return (
    <Dialog title="Add to blocklist" onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <Select
          label="Type"
          value={kind}
          onChange={setKind}
          options={[...(admin ? [["issuer", KINDS.issuer] as [string, string]] : []), ["serial", KINDS.serial], ["file", KINDS.file]]}
        />
        {admin && kind === "serial" && <InstitutionSelect institutions={institutions.data ?? []} value={institution} onChange={setInstitution} />}
        <Field label={label} hint={hint} value={value} onChange={(e) => setValue(e.target.value)} minLength={3} maxLength={200} />
        <TextArea label="Reason" value={reason} onChange={setReason} minLength={5} hint="Shown to people who check a matching certificate." />
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            Add
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}

// --- activity ------------------------------------------------------------------------------------------------------

interface Entry {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string;
  detail: string;
  ip: string;
}

const ACTION_TEXT: Record<string, string> = {
  login: "Signed in",
  "login.failed": "Failed sign-in",
  "access.requested": "Requested access",
  "access.rejected": "Rejected access request",
  "password.changed": "Changed password",
  "password.reset": "Set password from link",
  "apikey.created": "Created API key",
  "apikey.revoked": "Revoked API key",
  "certificate.added": "Added certificate",
  "certificate.imported": "Imported certificates",
  "certificate.synced": "Synced certificates",
  "certificate.amended": "Corrected certificate",
  "certificate.revoked": "Revoked certificate",
  "certificate.reinstated": "Reinstated certificate",
  "ledger.checked": "Checked registry integrity",
  "specimen.added": "Added specimen",
  "specimen.updated": "Updated specimen",
  "specimen.removed": "Removed specimen",
  "verification.run": "Verified certificate",
  "review.requested": "Asked for review",
  "review.genuine": "Decided genuine",
  "review.forged": "Decided forged",
  "institution.added": "Added institution",
  "institution.updated": "Updated institution",
  "user.added": "Added person",
  "user.updated": "Updated person",
  "user.reset_link": "Created password link",
  "blocklist.added": "Added to blocklist",
  "blocklist.removed": "Removed from blocklist",
};

export function ActivityLog() {
  const [q, setQ] = useState("");
  const search = useDebounced(q);
  const [page, setPage] = useState(1);
  const { data, error } = useApi<Page<Entry>>(`/audit${query({ q: search, page })}`);
  return (
    <>
      <PageHead title="Activity log" />
      <div className="filters">
        <SearchBox
          label="Search by person or item"
          value={q}
          onChange={(v) => {
            setQ(v);
            setPage(1);
          }}
        />
      </div>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.items.length === 0 && (
        <div className="panel">
          <Empty title="Nothing found" />
        </div>
      )}
      {!!data?.items.length && (
        <>
          <div className="panel table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Who</th>
                  <th>What</th>
                  <th>Item</th>
                  <th>Address</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((e) => (
                  <tr key={e.id}>
                    <td className="nowrap">{formatTime(e.at)}</td>
                    <td>{e.actor}</td>
                    <td>{ACTION_TEXT[e.action] ?? e.action}</td>
                    <td>
                      {e.target}
                      {e.detail && <div className="soft">{e.detail}</div>}
                    </td>
                    <td className="soft">{e.ip}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager data={data} onPage={setPage} />
        </>
      )}
    </>
  );
}
