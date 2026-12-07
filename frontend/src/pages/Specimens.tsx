import { Trash2 } from "lucide-react";
import { type PointerEvent, useRef, useState } from "react";
import { api, useAction, useApi } from "../api";
import type { Mark, Specimen } from "../types";
import { Badge, Button, CERTIFICATE_FILES, Dialog, DropZone, Empty, Field, Form, Loading, Notice, PageHead, plural, useToast } from "../ui";
import { NoInstitution, useInstitution } from "./Certificates";

export function Specimens() {
  const inst = useInstitution();
  const { data, error, reload } = useApi<Specimen[]>(inst.ready ? inst.scoped("/registry/specimens") : null);
  const [editing, setEditing] = useState<Specimen | null>(null);
  const upload = useAction(async ([file]: File[]) => {
    const form = new FormData();
    form.append("file", file!);
    form.append("name", file!.name.replace(/\.\w+$/, "").slice(0, 120));
    setEditing(await api.post<Specimen>(inst.scoped("/registry/specimens"), form));
    reload();
  });
  if (inst.none) return <NoInstitution />;
  return (
    <>
      <PageHead
        title="Seals and signatures"
        intro="Add one genuine certificate for each design you use and mark its printed seal, signature and logo. Uploaded copies are compared with it."
      />
      <div className="stack">
        {inst.picker && <div className="filters">{inst.picker}</div>}
        <DropZone
          accept={CERTIFICATE_FILES}
          busy={upload.busy}
          onFiles={(files) => void upload.run(files)}
          title={upload.busy ? "Uploading" : "Add a genuine specimen"}
          hint="A clean scan or the original PDF"
        />
        {(upload.error || error) && <Notice>{upload.error || error}</Notice>}
        {!data && !error && <Loading />}
        {data?.length === 0 && (
          <div className="panel">
            <Empty title="No specimens yet">
              <p>Without one, seals and signatures aren't compared. Names, numbers and grades still are.</p>
            </Empty>
          </div>
        )}
        {!!data?.length && (
          <ul className="panel queue">
            {data.map((s) => (
              <li key={s.id}>
                <span className="name">
                  <strong>{s.name}</strong>
                  <br />
                  <span className="soft">{years(s)}</span>
                </span>
                {s.marks.length ? <span>{plural(s.marks.length, "area")} marked</span> : <Badge tone="unsure">Nothing marked, so not used</Badge>}
                <Button onClick={() => setEditing(s)}>Edit</Button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {editing && (
        <SpecimenDialog
          specimen={editing}
          image={`/api${inst.scoped(`/registry/specimens/${editing.id}/image`)}`}
          path={inst.scoped(`/registry/specimens/${editing.id}`)}
          onClose={() => setEditing(null)}
          onSaved={reload}
        />
      )}
    </>
  );
}

function years({ from_year, to_year }: Specimen): string {
  if (from_year && to_year) return `Awards from ${from_year} to ${to_year}`;
  if (from_year) return `Awards from ${from_year} onwards`;
  if (to_year) return `Awards up to ${to_year}`;
  return "All award years";
}

type Props = { specimen: Specimen; image: string; path: string; onClose: () => void; onSaved: () => void };

function SpecimenDialog({ specimen, image, path, onClose, onSaved }: Props) {
  const toast = useToast();
  const [name, setName] = useState(specimen.name);
  const [from, setFrom] = useState(String(specimen.from_year ?? ""));
  const [to, setTo] = useState(String(specimen.to_year ?? ""));
  const [marks, setMarks] = useState<Mark[]>(specimen.marks);
  const save = useAction(async () => {
    await api.put(path, { name, from_year: Number(from) || null, to_year: Number(to) || null, marks });
    toast("Saved");
    onSaved();
    onClose();
  });
  const remove = useAction(async () => {
    await api.delete(path);
    toast("Specimen removed");
    onSaved();
    onClose();
  });
  return (
    <Dialog title="Mark the fixed parts" wide onClose={onClose}>
      <Form onSubmit={() => void save.run()}>
        <p className="soft">
          Drag a box around each printed seal, signature or logo. Skip anything that differs between certificates, such as names, dates or signatures made
          by hand.
        </p>
        <Marker image={image} marks={marks} onAdd={(m) => setMarks((all) => (all.length < 10 ? [...all, m] : all))} />
        {marks.map((mark, i) => (
          <div key={`${mark.x}-${mark.y}`} className="actions">
            <input
              aria-label={`Name of area ${i + 1}`}
              style={{ flex: "1 1 12rem", width: "auto" }}
              value={mark.label}
              required
              maxLength={60}
              onChange={(e) => setMarks((all) => all.map((m, j) => (j === i ? { ...m, label: e.target.value } : m)))}
            />
            <Button icon={<Trash2 aria-hidden />} aria-label={`Remove ${mark.label}`} onClick={() => setMarks((all) => all.filter((_, j) => j !== i))} />
          </div>
        ))}
        <div className="row">
          <Field label="Design name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
          <Field label="First award year" optional type="number" min={1900} max={2100} value={from} onChange={(e) => setFrom(e.target.value)} />
          <Field label="Last award year" optional type="number" min={1900} max={2100} value={to} onChange={(e) => setTo(e.target.value)} />
        </div>
        {(save.error || remove.error) && <Notice>{save.error || remove.error}</Notice>}
        <div className="actions">
          <Button type="submit" kind="primary" busy={save.busy}>
            Save
          </Button>
          <Button onClick={onClose}>Cancel</Button>
          <Button kind="danger" busy={remove.busy} onClick={() => void remove.run()} style={{ marginLeft: "auto" }}>
            Remove specimen
          </Button>
        </div>
      </Form>
    </Dialog>
  );
}

function Marker({ image, marks, onAdd }: { image: string; marks: Mark[]; onAdd: (mark: Mark) => void }) {
  const area = useRef<HTMLDivElement>(null);
  const start = useRef<[number, number] | null>(null);
  const [draft, setDraft] = useState<Omit<Mark, "label"> | null>(null);

  const point = (e: PointerEvent): [number, number] => {
    const r = area.current!.getBoundingClientRect();
    const clamp = (n: number) => Math.min(1, Math.max(0, n));
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
  };
  const box = (e: PointerEvent) => {
    const [x0, y0] = start.current!;
    const [x1, y1] = point(e);
    return { x: Math.min(x0, x1), y: Math.min(y0, y1), w: Math.abs(x1 - x0), h: Math.abs(y1 - y0) };
  };
  const names = ["Signature", "Seal", "Logo"];
  return (
    <div
      ref={area}
      className="marker"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        start.current = point(e);
      }}
      onPointerMove={(e) => start.current && setDraft(box(e))}
      onPointerUp={(e) => {
        if (!start.current) return;
        const done = box(e);
        start.current = null;
        setDraft(null);
        if (done.w > 0.015 && done.h > 0.01) onAdd({ ...done, label: names[marks.length] ?? `Area ${marks.length + 1}` });
      }}
      onPointerCancel={() => {
        start.current = null;
        setDraft(null);
      }}
    >
      <img src={image} alt="Genuine specimen" draggable={false} />
      {[...marks, ...(draft ? [{ ...draft, label: "" }] : [])].map((m, i) => (
        <div key={i} className="box" style={{ left: `${m.x * 100}%`, top: `${m.y * 100}%`, width: `${m.w * 100}%`, height: `${m.h * 100}%` }}>
          {m.label && <span>{m.label}</span>}
        </div>
      ))}
    </div>
  );
}
