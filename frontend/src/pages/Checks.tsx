import { Download, LoaderCircle } from "lucide-react";
import { useCallback, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ResultView, VerdictBanner } from "../ResultView";
import { api, countsChanged, message, query, useAction, useApi, useDebounced } from "../api";
import { useUser } from "../auth";
import type { Page, Verification, VerificationSummary } from "../types";
import {
  Badge,
  Button,
  CERTIFICATE_FILES,
  Dialog,
  DropZone,
  Empty,
  Form,
  Loading,
  Notice,
  PageHead,
  Pager,
  SearchBox,
  Select,
  TextArea,
  VERDICTS,
  VerdictBadge,
  formatTime,
  plural,
  useTitle,
  useToast,
} from "../ui";

// --- verify ----------------------------------------------------------------------------------------------

interface Job {
  key: number;
  file: File;
  state: "waiting" | "checking" | "done" | "failed";
  result?: Verification;
  error?: string;
}

export function VerifyPage() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const queue = useRef<Job[]>([]);
  const working = useRef(false);
  const nextKey = useRef(0);

  const update = (key: number, change: Partial<Job>) => setJobs((all) => all.map((j) => (j.key === key ? { ...j, ...change } : j)));

  const work = useCallback(async () => {
    if (working.current) return;
    working.current = true;
    for (let job = queue.current.shift(); job; job = queue.current.shift()) {
      update(job.key, { state: "checking" });
      const form = new FormData();
      form.append("file", job.file);
      try {
        update(job.key, { state: "done", result: await api.post<Verification>("/verifications", form) });
      } catch (error) {
        update(job.key, { state: "failed", error: message(error) });
      }
    }
    working.current = false;
  }, []);

  const add = (files: File[]) => {
    const fresh = files.map((file): Job => ({ key: nextKey.current++, file, state: "waiting" }));
    queue.current.push(...fresh);
    setJobs((all) => [...fresh, ...all]);
    void work();
  };

  const left = jobs.filter((j) => j.state === "waiting" || j.state === "checking").length;
  return (
    <>
      <PageHead title="Verify certificates" intro="Add one certificate or a whole folder. Each is checked against the issuing institution's records." />
      <div className="stack">
        <DropZone accept={CERTIFICATE_FILES} multiple onFiles={add} title="Choose files or drop them here" hint="PDF, photo or scan. One certificate per file." />
        {jobs.length > 0 && (
          <section className="panel">
            <h2 style={{ paddingBottom: "0.5rem" }} role="status">
              {left ? `Checking, ${plural(left, "file")} to go` : `Finished ${plural(jobs.length, "file")}`}
            </h2>
            <ul className="queue">
              {jobs.map((job) => (
                <li key={job.key}>
                  <span className="name">
                    {job.result ? <Link to={`/app/checks/${job.result.id}`}>{job.file.name}</Link> : job.file.name}
                    <br />
                    <span className="soft">
                      {job.state === "waiting" && "Waiting"}
                      {job.state === "checking" && "Reading and checking records"}
                      {job.state === "failed" && job.error}
                      {job.result?.title}
                    </span>
                  </span>
                  {job.state === "checking" && <LoaderCircle className="spin" aria-hidden />}
                  {job.state === "failed" && <Badge tone="unsure">Not checked</Badge>}
                  {job.result && <VerdictBadge verdict={job.result.verdict} />}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </>
  );
}

// --- lists -------------------------------------------------------------------------------------------------

const REVIEW_LABEL = { none: "", open: "Awaiting institution", genuine: "Institution: genuine", forged: "Institution: forged" } as const;
const REVIEW_TONE = { none: "neutral", open: "unsure", genuine: "good", forged: "bad" } as const;

function ChecksTable({ items }: { items: VerificationSummary[] }) {
  return (
    <div className="panel table-wrap">
      <table>
        <thead>
          <tr>
            <th>Certificate</th>
            <th>Result</th>
            <th>Institution</th>
            <th>Checked</th>
          </tr>
        </thead>
        <tbody>
          {items.map((v) => (
            <tr key={v.id} className="linked">
              <td>
                <Link className="cover" to={`/app/checks/${v.id}`}>
                  {v.holder_name || v.filename || (v.channel === "public" ? "Public check" : v.reference)}
                </Link>
                <div className="soft">{v.serial || v.reference}</div>
              </td>
              <td>
                <VerdictBadge verdict={v.verdict} />
                {v.review_status !== "none" && (
                  <div style={{ marginTop: "0.25rem" }}>
                    <Badge tone={REVIEW_TONE[v.review_status]}>{REVIEW_LABEL[v.review_status]}</Badge>
                  </div>
                )}
              </td>
              <td>{v.institution?.name ?? <span className="soft">Not registered</span>}</td>
              <td className="nowrap">{formatTime(v.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Checks() {
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const search = useDebounced(q);
  const [page, setPage] = useState(1);
  const verdict = params.get("verdict") ?? "";
  const { data, error } = useApi<Page<VerificationSummary>>(`/verifications${query({ q: search, verdict, page })}`);
  return (
    <>
      <PageHead title="Past checks" />
      <div className="filters">
        <SearchBox
          label="Search by number, reference or file name"
          value={q}
          onChange={(v) => {
            setQ(v);
            setPage(1);
          }}
        />
        <Select
          label="Result"
          hideLabel
          value={verdict}
          onChange={(v) => {
            setParams(v ? { verdict: v } : {});
            setPage(1);
          }}
          options={[["", "Any result"], ...Object.entries(VERDICTS).map(([k, v]): [string, string] => [k, v.label])]}
        />
      </div>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data && data.items.length === 0 && (
        <div className="panel">
          <Empty title={search || verdict ? "Nothing matches" : "No checks yet"}>
            {search || verdict ? <p>Try a different search or result.</p> : <Link to="/app/verify">Verify a certificate</Link>}
          </Empty>
        </div>
      )}
      {data && data.items.length > 0 && (
        <>
          <ChecksTable items={data.items} />
          <Pager data={data} onPage={setPage} />
        </>
      )}
    </>
  );
}

export function Reviews() {
  const [page, setPage] = useState(1);
  const [state, setState] = useState("open");
  const { data, error } = useApi<Page<VerificationSummary>>(`/verifications${query({ review: state, page })}`);
  return (
    <>
      <PageHead title="Reviews" intro="Certificates that software couldn't settle, or that someone asked the institution to confirm." />
      <div className="filters">
        <Select
          label="Show"
          hideLabel
          value={state}
          onChange={(v) => {
            setState(v);
            setPage(1);
          }}
          options={[
            ["open", "Waiting for a decision"],
            ["genuine", "Decided genuine"],
            ["forged", "Decided forged"],
          ]}
        />
      </div>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data && data.items.length === 0 && (
        <div className="panel">
          <Empty title={state === "open" ? "Nothing waiting" : "None yet"}>{state === "open" && <p>New requests will appear here.</p>}</Empty>
        </div>
      )}
      {data && data.items.length > 0 && (
        <>
          <ChecksTable items={data.items} />
          <Pager data={data} onPage={setPage} />
        </>
      )}
    </>
  );
}

// --- one check -----------------------------------------------------------------------------------------------

export function CheckPage() {
  const { id } = useParams();
  const user = useUser();
  const { data: v, error, setData } = useApi<Verification>(`/verifications/${id}`);
  const [dialog, setDialog] = useState<"request" | "decide" | null>(null);
  useTitle(v ? v.title : "Check");
  if (error) return <Notice>{error}</Notice>;
  if (!v) return <Loading />;
  const decided = v.review_status === "genuine" || v.review_status === "forged";
  return (
    <div className="stack">
      <VerdictBanner verdict={v.verdict} title={v.title} summary={v.summary} />
      {decided && (
        <Notice tone={v.review_status === "genuine" ? "good" : "bad"}>
          <strong>
            {v.institution?.name} reviewed this copy and says it is {v.review_status}.
          </strong>{" "}
          {v.review_note}
          <div className="soft">
            {formatTime(v.reviewed_at)}
            {v.reviewed_by && `, ${v.reviewed_by}`}
          </div>
        </Notice>
      )}
      {v.review_status === "open" && (
        <Notice tone="unsure">
          {v.can_decide ? (
            <>
              <strong>Waiting for your decision.</strong> {v.requested_by && `Checked by ${v.requested_by}.`} {v.review_request && `“${v.review_request}”`}
            </>
          ) : (
            `Sent to ${v.institution?.name} for review. Their answer will appear here.`
          )}
        </Notice>
      )}
      <div className="actions">
        {v.can_decide && v.channel !== "public" && (
          <Button kind={v.review_status === "open" ? "primary" : "secondary"} onClick={() => setDialog("decide")}>
            {decided ? "Change decision" : "Record a decision"}
          </Button>
        )}
        {v.can_request_review && !v.can_decide && (
          <Button kind="primary" onClick={() => setDialog("request")}>
            Ask the institution
          </Button>
        )}
        <a className="button secondary" href={`/api/verifications/${v.id}/report.pdf`} download>
          <Download aria-hidden /> Report
        </a>
        {v.certificate_id && (
          <Link className="button secondary" to={`/app/certificates/${v.certificate_id}${user.role === "admin" ? `?institution=${v.institution?.id}` : ""}`}>
            Open official record
          </Link>
        )}
      </div>
      <ResultView checks={v.checks} pages={Array.from({ length: v.pages }, (_, i) => `/api/verifications/${v.id}/pages/${i}`)}>
        <section className="panel padded">
          <dl className="facts">
            <dt>Reference</dt>
            <dd className="mono">{v.reference}</dd>
            <dt>Checked</dt>
            <dd>{formatTime(v.created_at)}</dd>
            {v.filename && (
              <>
                <dt>File</dt>
                <dd>{v.filename}</dd>
              </>
            )}
            <dt>Fingerprint</dt>
            <dd className="mono">{v.file_hash}</dd>
          </dl>
        </section>
      </ResultView>
      {dialog === "request" && <RequestDialog v={v} onClose={() => setDialog(null)} onSaved={setData} />}
      {dialog === "decide" && <DecisionDialog v={v} onClose={() => setDialog(null)} onSaved={setData} />}
    </div>
  );
}

type DialogProps = { v: Verification; onClose: () => void; onSaved: (v: Verification) => void };

function RequestDialog({ v, onClose, onSaved }: DialogProps) {
  const toast = useToast();
  const [text, setText] = useState("");
  const send = useAction(async () => {
    onSaved(await api.post<Verification>(`/verifications/${v.id}/request-review`, { message: text }));
    toast("Sent for review");
    onClose();
  });
  return (
    <Dialog title={`Ask ${v.institution?.name}`} onClose={onClose}>
      <Form onSubmit={() => void send.run()}>
        <p className="soft">Their registrar will see this copy, your name and your organisation.</p>
        <TextArea label="Message" optional value={text} onChange={setText} />
        {send.error && <Notice>{send.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={send.busy}>
            Send
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}

function DecisionDialog({ v, onClose, onSaved }: DialogProps) {
  const toast = useToast();
  const [decision, setDecision] = useState("forged");
  const [note, setNote] = useState("");
  const [block, setBlock] = useState(true);
  const save = useAction(async () => {
    onSaved(await api.post<Verification>(`/verifications/${v.id}/decision`, { decision, note, block_file: block }));
    countsChanged();
    toast("Decision saved");
    onClose();
  });
  return (
    <Dialog title="Record a decision" onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <Select
          label="This copy is"
          value={decision}
          onChange={setDecision}
          options={[
            ["forged", "Forged or altered"],
            ["genuine", "Genuine"],
          ]}
        />
        <TextArea label="Explanation" hint="The person who checked this certificate will see it." value={note} onChange={setNote} minLength={5} />
        {decision === "forged" && (
          <label className="checkbox">
            <input type="checkbox" checked={block} onChange={(e) => setBlock(e.target.checked)} />
            <span>Flag this exact file if anyone uploads it again</span>
          </label>
        )}
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            Save decision
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </Form>
    </Dialog>
  );
}
