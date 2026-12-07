import { Plus } from "lucide-react";
import { useState } from "react";
import { api, useAction, useApi } from "../api";
import { useUser } from "../auth";
import { Button, CopyButton, Dialog, Field, Form, Notice, PageHead, formatTime, useToast } from "../ui";

interface Key {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used: string | null;
}

export function Account() {
  const user = useUser();
  return (
    <>
      <PageHead title="Account" intro={`${user.name}, ${user.email}`} />
      <div className="split">
        <PasswordPanel />
        <KeysPanel />
      </div>
    </>
  );
}

function PasswordPanel() {
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const save = useAction(async () => {
    await api.post("/auth/password", { current, new: next });
    setCurrent("");
    setNext("");
    toast("Password changed. Other devices were signed out.");
  });
  return (
    <section className="panel padded stack">
      <h2 style={{ padding: 0 }}>Change password</h2>
      <Form onSubmit={() => void save.run()}>
        <Field label="Current password" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        <Field
          label="New password"
          type="password"
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
          minLength={12}
          maxLength={200}
          hint="At least 12 characters"
        />
        {save.error && <Notice>{save.error}</Notice>}
        <div className="actions">
          <Button type="submit" busy={save.busy}>
            Change password
          </Button>
        </div>
      </Form>
    </section>
  );
}

function KeysPanel() {
  const toast = useToast();
  const { data, error, reload } = useApi<Key[]>("/auth/keys");
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const create = useAction(async () => {
    const key = await api.post<Key & { secret: string }>("/auth/keys", { name });
    setSecret(key.secret);
    setAdding(false);
    setName("");
    reload();
  });
  const revoke = useAction(async (id: string) => {
    await api.delete(`/auth/keys/${id}`);
    toast("Key revoked");
    reload();
  });
  return (
    <section className="panel">
      <header className="actions" style={{ justifyContent: "space-between" }}>
        <h2>API keys</h2>
        <Button icon={<Plus aria-hidden />} onClick={() => setAdding(true)}>
          New key
        </Button>
      </header>
      <p className="soft" style={{ padding: "0.5rem 1.25rem 1rem" }}>
        Connect a student information system or HR software. A key can do what you can do with records and checks. See the{" "}
        <a href="/api/docs" target="_blank" rel="noreferrer">
          API reference
        </a>
        .
      </p>
      {(error || revoke.error) && <Notice>{error || revoke.error}</Notice>}
      {!!data?.length && (
        <ul className="queue" style={{ borderTop: "1px solid var(--line)" }}>
          {data.map((k) => (
            <li key={k.id}>
              <span className="name">
                <strong>{k.name}</strong> <span className="mono soft">{k.prefix}…</span>
                <br />
                <span className="soft">{k.last_used ? `Last used ${formatTime(k.last_used)}` : "Never used"}</span>
              </span>
              <Button onClick={() => void revoke.run(k.id)}>Revoke</Button>
            </li>
          ))}
        </ul>
      )}
      {adding && (
        <Dialog title="New API key" onClose={() => setAdding(false)}>
          <Form onSubmit={() => void create.run()}>
            <Field label="Name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} hint="Which system will use it?" autoFocus />
            {create.error && <Notice>{create.error}</Notice>}
            <div className="actions">
              <Button type="submit" kind="primary" busy={create.busy}>
                Create key
              </Button>
              <Button onClick={() => setAdding(false)}>Cancel</Button>
            </div>
          </Form>
        </Dialog>
      )}
      {secret && (
        <Dialog title="Copy your key now" onClose={() => setSecret("")}>
          <div className="stack">
            <p>It won't be shown again. Store it like a password.</p>
            <p className="mono">{secret}</p>
            <div className="actions">
              <CopyButton text={secret} label="Copy key" />
            </div>
          </div>
        </Dialog>
      )}
    </section>
  );
}
