import {
  AlertTriangle,
  Ban,
  Check as CheckIcon,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Copy,
  Eye,
  FileQuestion,
  Info,
  LoaderCircle,
  Search,
  Upload,
  X,
} from "lucide-react";
import {
  type ButtonHTMLAttributes,
  type FormEvent,
  type InputHTMLAttributes,
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { CheckStatus, Page, Verdict } from "./types";

// --- words and dates ------------------------------------------------------------------------------

export const VERDICTS: Record<Verdict, { label: string; tone: "good" | "bad" | "unsure" | "neutral"; icon: typeof CheckIcon }> = {
  authentic: { label: "Confirmed", tone: "good", icon: CheckIcon },
  mismatch: { label: "Doesn't match", tone: "bad", icon: X },
  revoked: { label: "Revoked", tone: "bad", icon: Ban },
  not_on_record: { label: "Not on record", tone: "bad", icon: FileQuestion },
  needs_review: { label: "Needs review", tone: "unsure", icon: Eye },
  unverifiable: { label: "Can't verify", tone: "neutral", icon: CircleHelp },
};

const dateFormat = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const timeFormat = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  // A bare date has no time zone; parsing it as UTC would show the day before in the Americas.
  return dateFormat.format(new Date(value.length === 10 ? `${value}T00:00:00` : value));
}

export const formatTime = (value: string | null | undefined) => (value ? timeFormat.format(new Date(value)) : "");
export const plural = (n: number, word: string, many = `${word}s`) => `${n.toLocaleString()} ${n === 1 ? word : many}`;

export function useTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · Authenticity Validator` : "Authenticity Validator";
  }, [title]);
}

// --- basics -----------------------------------------------------------------------------------------

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  kind?: "primary" | "secondary" | "quiet" | "danger";
  busy?: boolean;
  icon?: ReactNode;
};

export function Button({ kind = "secondary", busy, icon, children, className = "", disabled, type = "button", ...rest }: ButtonProps) {
  return (
    <button type={type} className={`button ${kind} ${className}`} disabled={disabled || busy} {...rest}>
      {busy ? <LoaderCircle className="spin" aria-hidden /> : icon}
      {children}
    </button>
  );
}

export function VerdictBadge({ verdict }: { verdict: Verdict }) {
  const { label, tone, icon: Icon } = VERDICTS[verdict];
  return (
    <span className={`badge ${tone}`}>
      <Icon aria-hidden /> {label}
    </span>
  );
}

export function Badge({ tone = "neutral", children }: { tone?: "good" | "bad" | "unsure" | "neutral"; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

const STATUS_ICON = { pass: CheckIcon, warn: AlertTriangle, fail: X, info: Info };
const STATUS_WORD = { pass: "Passed", warn: "Caution", fail: "Failed", info: "Note" };

export function StatusIcon({ status }: { status: CheckStatus }) {
  const Icon = STATUS_ICON[status];
  return (
    <span className={`status ${status}`} role="img" aria-label={STATUS_WORD[status]}>
      <Icon aria-hidden />
    </span>
  );
}

export function Notice({ tone = "bad", children }: { tone?: "good" | "bad" | "unsure" | "neutral"; children: ReactNode }) {
  if (!children) return null;
  const Icon = tone === "good" ? CheckIcon : tone === "neutral" ? Info : AlertTriangle;
  return (
    <div className={`notice ${tone}`} role={tone === "bad" ? "alert" : "status"}>
      <Icon aria-hidden />
      <div>{children}</div>
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin" aria-hidden /> {label}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children}
    </div>
  );
}

export function PageHead({ title, children, intro }: { title: string; intro?: ReactNode; children?: ReactNode }) {
  useTitle(title);
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {intro && <p>{intro}</p>}
      </div>
      {children && <div className="actions">{children}</div>}
    </header>
  );
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  // Says so on the button itself: a toast would sit behind the dialog these appear in.
  const [state, setState] = useState<"" | "Copied" | "Select the text and copy it">("");
  return (
    <Button
      icon={state === "Copied" ? <CheckIcon aria-hidden /> : <Copy aria-hidden />}
      onClick={() =>
        navigator.clipboard.writeText(text).then(
          () => setState("Copied"),
          () => setState("Select the text and copy it"),
        )
      }
    >
      <span aria-live="polite">{state || label}</span>
    </Button>
  );
}

// --- forms --------------------------------------------------------------------------------------------

type FieldProps = { label: string; hint?: ReactNode; optional?: boolean };

export function Field({ label, hint, optional, ...input }: FieldProps & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>
        {label} {optional && <span className="soft">(optional)</span>}
      </label>
      <input id={id} required={!optional} aria-describedby={hint ? `${id}-hint` : undefined} {...input} />
      {hint && <small id={`${id}-hint`}>{hint}</small>}
    </div>
  );
}

export function TextArea({
  label,
  hint,
  optional,
  value,
  onChange,
  minLength,
}: FieldProps & { value: string; onChange: (value: string) => void; minLength?: number }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>
        {label} {optional && <span className="soft">(optional)</span>}
      </label>
      <textarea
        id={id}
        rows={3}
        maxLength={1000}
        minLength={minLength}
        required={!optional}
        value={value}
        aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {hint && <small id={`${id}-hint`}>{hint}</small>}
    </div>
  );
}

export function Select({
  label,
  value,
  onChange,
  options,
  hideLabel,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: [string, string][];
  hideLabel?: boolean;
  hint?: ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id} className={hideLabel ? "sr-only" : undefined}>
        {label}
      </label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
      {hint && <small>{hint}</small>}
    </div>
  );
}

export function SearchBox({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return (
    <div className="search">
      <Search aria-hidden />
      <input type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={label} aria-label={label} maxLength={100} />
    </div>
  );
}

export function Form({ onSubmit, children }: { onSubmit: () => void; children: ReactNode }) {
  return (
    <form
      className="form"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {children}
    </form>
  );
}

export function DropZone({
  onFiles,
  accept,
  multiple,
  busy,
  title,
  hint,
}: {
  onFiles: (files: File[]) => void;
  accept: string;
  multiple?: boolean;
  busy?: boolean;
  title: string;
  hint: string;
}) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const take = (list: FileList | null) => {
    const files = [...(list ?? [])];
    if (files.length && !busy) onFiles(multiple ? files : files.slice(0, 1));
  };
  return (
    <label
      className={`dropzone ${over ? "over" : ""} ${busy ? "busy" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        take(e.dataTransfer.files);
      }}
    >
      <input
        ref={input}
        type="file"
        accept={accept}
        multiple={multiple}
        disabled={busy}
        onChange={(e) => {
          take(e.target.files);
          e.target.value = ""; // so the same file can be chosen again
        }}
      />
      {busy ? <LoaderCircle className="spin" aria-hidden /> : <Upload aria-hidden />}
      <strong>{title}</strong>
      <span>{hint}</span>
    </label>
  );
}

export const CERTIFICATE_FILES = ".pdf,.jpg,.jpeg,.png,.webp,.tif,.tiff,application/pdf,image/*";

// --- tables ---------------------------------------------------------------------------------------------

export function Pager({ data, onPage }: { data: Page<unknown>; onPage: (page: number) => void }) {
  if (data.total <= data.size) return <p className="pager soft">{data.total > 0 && `${data.total.toLocaleString()} in total`}</p>;
  const last = Math.ceil(data.total / data.size);
  const first = (data.page - 1) * data.size + 1;
  return (
    <nav className="pager" aria-label="Pages">
      <span className="soft">
        {first.toLocaleString()} to {Math.min(data.total, first + data.size - 1).toLocaleString()} of {data.total.toLocaleString()}
      </span>
      <Button aria-label="Previous page" disabled={data.page <= 1} onClick={() => onPage(data.page - 1)} icon={<ChevronLeft aria-hidden />} />
      <Button aria-label="Next page" disabled={data.page >= last} onClick={() => onPage(data.page + 1)} icon={<ChevronRight aria-hidden />} />
    </nav>
  );
}

// --- dialog and toast --------------------------------------------------------------------------------------

export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={wide ? "wide" : undefined}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <header>
        <h2 id={id}>{title}</h2>
        <button type="button" className="icon-button" aria-label="Close" onClick={onClose}>
          <X aria-hidden />
        </button>
      </header>
      {children}
    </dialog>
  );
}

const ToastContext = createContext<(text: string) => void>(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [text, setText] = useState("");
  const timer = useRef(0);
  const show = useCallback((next: string) => {
    clearTimeout(timer.current);
    setText(next);
    timer.current = window.setTimeout(() => setText(""), 4000);
  }, []);
  return (
    <ToastContext value={show}>
      {children}
      <div className="toast-area" role="status" aria-live="polite">
        {text && <div className="toast">{text}</div>}
      </div>
    </ToastContext>
  );
}
