// Model Management, Catalog: add a model or change one (ADR-041). A page of its own in the tab, not an overlay.
// The server checks every field again and answers with what is wrong per field.
import { ReactNode, useState } from "react";
import { ArrowLeft, Loader2 } from "lucide-react";
import { api, ApiError, fmt, ModelFields, ModelInfo, ModelOptions } from "../api";
import { announce } from "./a11y";
import { Card } from "./Page";
import { btn, ErrorNotice } from "./ui";

const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const number = (v: string) => (v.trim() === "" ? null : Number(v));
const STATUS_HELP: Record<string, string> = {
  approved: "can be chosen everywhere",
  candidate: "can be chosen, still being tried out",
  unavailable: "listed, but not offered",
  retired: "no longer used",
};

type State = Omit<
  ModelFields,
  "input_usd_per_1m" | "output_usd_per_1m" | "embedding_dimensions" | "register_id" | "model_version" | "platform"
> & {
  register_id: string;
  model_version: string;
  platform: string;
  input_usd_per_1m: string;
  output_usd_per_1m: string;
  embedding_dimensions: string;
};

const start = (m: ModelInfo | null): State => ({
  key: m?.key ?? "",
  model_service: m?.catalog_service ?? "",
  task: m?.task ?? "chat",
  roles: m?.roles ?? ["app"],
  status: m?.status ?? "candidate",
  family: m?.family ?? "",
  provider: m?.provider ?? "",
  notes: m?.notes ?? "",
  gateway_route: m?.gateway_route ?? "",
  gateway_model: m?.upstream_model ?? "",
  register_id: m?.register_id ?? "",
  model_version: m?.model_version ?? "",
  platform: m?.platform ?? "",
  embedding_dimensions: m?.embedding_dimensions?.toString() ?? "",
  price_source: m?.price_source ?? "list",
  input_usd_per_1m: m?.input_usd_per_1m?.toString() ?? "",
  output_usd_per_1m: m?.output_usd_per_1m?.toString() ?? "",
});

export default function ModelForm({
  model,
  from,
  options,
  onBack,
  onSaved,
}: {
  model: ModelInfo | null;
  from?: ModelInfo | null;
  options: ModelOptions;
  onBack: () => void;
  onSaved: (key: string) => void;
}) {
  // ``from``: a model routed by the profile only, added to the catalog with what is known of it
  const [form, setForm] = useState<State>(() =>
    model
      ? start(model)
      : from
        ? {
            ...start(null),
            key: from.key,
            model_service: from.upstream_model ?? "",
            gateway_route: from.gateway_route ?? "",
            gateway_model: from.upstream_model ?? "",
            roles: from.default_judge || from.key.includes("judge") ? ["judge"] : ["app"],
          }
        : start(null),
  );
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const kong = options.gateway === "kong",
    judge = form.roles.includes("judge"),
    embeddings = form.task === "embeddings";
  // a wrong choice would make another model count as approved: say so when the providers differ (MM8 review)
  const chosen = options.register.find((r) => r.register_id === form.register_id);
  const registerHelp =
    chosen && form.provider?.trim() && chosen.provider.trim().toLowerCase() !== form.provider.trim().toLowerCase()
      ? `Check this choice: the register entry is by ${chosen.provider}, and this model by ${form.provider.trim()}.`
      : "The entry of the model register that allows this model. Without one, it is not allowed once the register is checked.";
  const set = <K extends keyof State>(key: K, value: State[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setFields(({ [key]: _, ...rest }) => rest);
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    setFields({});
    try {
      const body: ModelFields = {
        ...form,
        input_usd_per_1m: number(form.input_usd_per_1m),
        output_usd_per_1m: number(form.output_usd_per_1m),
        embedding_dimensions: number(form.embedding_dimensions),
        register_id: form.register_id || null,
        model_version: form.model_version.trim() || null,
        platform: form.platform.trim() || null,
      };
      const { key } = await (model ? api.editModel(model.key, body) : api.addModel(body));
      announce(model ? "The model was saved" : "The model was added");
      onSaved(key);
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError) {
        try {
          const d = JSON.parse(e.detail);
          if (d.fields) {
            setFields(d.fields);
            return;
          }
        } catch {
          /* a notice */
        }
      }
      setError(e);
    }
  };
  const row = (label: string, key: keyof State, control: (id: string, describedBy?: string) => ReactNode, help?: string) => {
    const id = `model-${key}`,
      wrong = fields[key];
    return (
      <div>
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        {control(id, wrong || help ? `${id}-note` : undefined)}
        {wrong ? (
          <p id={`${id}-note`} role="alert" className="text-xs text-bad mt-1">
            {label} {wrong}.
          </p>
        ) : (
          help && (
            <p id={`${id}-note`} className="text-xs text-muted mt-1">
              {help}
            </p>
          )
        )}
      </div>
    );
  };
  const text = (
    label: string,
    key:
      | "key"
      | "model_service"
      | "family"
      | "provider"
      | "gateway_route"
      | "gateway_model"
      | "model_version"
      | "platform"
      | "input_usd_per_1m"
      | "output_usd_per_1m"
      | "embedding_dimensions",
    help?: string,
    extra: { disabled?: boolean; numeric?: boolean; placeholder?: string } = {},
  ) =>
    row(
      label,
      key,
      (id, note) => (
        <input
          id={id}
          aria-describedby={note}
          aria-invalid={!!fields[key]}
          value={form[key] ?? ""}
          disabled={extra.disabled}
          placeholder={extra.placeholder}
          inputMode={extra.numeric ? "decimal" : undefined}
          type={extra.numeric ? "number" : "text"}
          min={extra.numeric ? 0 : undefined}
          step="any"
          onChange={(e) => set(key, e.target.value)}
          className={`${input} disabled:text-muted disabled:bg-sunken`}
        />
      ),
      help,
    );
  const choice = (label: string, key: "task" | "status" | "price_source", items: string[], help?: string) =>
    row(
      label,
      key,
      (id, note) => (
        <select id={id} aria-describedby={note} value={form[key]} onChange={(e) => set(key, e.target.value)} className={input}>
          {items.map((i) => (
            <option key={i} value={i}>
              {i}
            </option>
          ))}
        </select>
      ),
      help,
    );

  return (
    <>
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> All models
      </button>
      <Card className="p-4 mt-3 max-w-4xl">
        <h2 className="font-medium">{model ? `Edit ${model.key}` : from ? `Add ${from.key} to the catalog` : "Add a model"}</h2>
        {model?.changed_at && (
          <p className="text-xs text-muted mt-0.5">
            Last saved {fmt.when(model.changed_at)}
            {model.changed_by ? ` by ${model.changed_by}` : ""}
          </p>
        )}
        <div className="grid md:grid-cols-2 gap-x-6 gap-y-4 mt-4">
          {text(
            "Name",
            "key",
            model
              ? "Agents and records use this name, so it stays."
              : "Agents and evaluations choose the model by this name, for example claude-fast.",
            { disabled: !!model },
          )}
          {text("Model", "model_service", "The provider's name for the model.", { placeholder: "provider model name" })}
          {text("Provider", "provider")}
          {text("Family", "family", "Models of one family should not judge each other.")}
          {choice("Type", "task", options.tasks)}
          {choice(
            "Status",
            "status",
            options.statuses.filter((s) => s !== "retired" || model?.status === "retired"),
            STATUS_HELP[form.status],
          )}
          {embeddings ? (
            text("Dimensions", "embedding_dimensions", "Length of the vectors it returns.", { numeric: true })
          ) : (
            <fieldset>
              <legend className="text-sm font-medium">Used for</legend>
              <div className="flex gap-4 mt-2 text-sm">
                {(
                  [
                    ["app", "Answers"],
                    ["judge", "Judging evaluations"],
                  ] as const
                ).map(([r, label]) => (
                  <label key={r} className="inline-flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.roles.includes(r)}
                      onChange={(e) => set("roles", e.target.checked ? [...form.roles, r] : form.roles.filter((x) => x !== r))}
                    />
                    {label}
                  </label>
                ))}
              </div>
              {fields.roles && (
                <p role="alert" className="text-xs text-bad mt-1">
                  Used for {fields.roles}.
                </p>
              )}
            </fieldset>
          )}
          {kong
            ? text(
                "Gateway route",
                "gateway_route",
                "The route in Kong that reaches the model, for example small. Empty: not offered here.",
              )
            : text("Gateway model", "gateway_model", "The model's name or endpoint in the gateway. Empty: not offered here.")}
          {kong &&
            (judge || !!fields.gateway_model) &&
            text(
              "Model name in Kong",
              "gateway_model",
              "Must equal the model name of the route in Kong. After a change, earlier scores are not comparable.",
            )}
          {(options.register.length > 0 || options.register_mode !== "off") && (
            <>
              {row(
                "Register entry",
                "register_id",
                (id, note) => (
                  <select
                    id={id}
                    aria-describedby={note}
                    value={form.register_id ?? ""}
                    onChange={(e) => set("register_id", e.target.value)}
                    className={input}
                  >
                    <option value="">None named</option>
                    {options.register
                      .filter((r) => r.type === (embeddings ? "embeddings" : "chat"))
                      .map((r) => (
                        <option key={r.register_id} value={r.register_id}>
                          {r.label} ({r.status})
                        </option>
                      ))}
                  </select>
                ),
                registerHelp,
              )}
              {text("Model version", "model_version", "The version of this model, such as 4.6. It must be one the entry allows.")}
              {text("Platform", "platform", "Where it runs, such as bedrock or local. It must be one the entry allows.")}
            </>
          )}
          {text("Input price", "input_usd_per_1m", "US dollars per 1 million tokens.", { numeric: true })}
          {text(
            "Output price",
            "output_usd_per_1m",
            model?.price_from ? `Current price since ${model.price_from}. A new price counts from today.` : "Counts from today.",
            { numeric: true },
          )}
          {choice("Price source", "price_source", options.price_sources)}
          <div className="md:col-span-2">
            {row("Notes", "notes", (id) => (
              <textarea
                id={id}
                value={form.notes ?? ""}
                rows={2}
                maxLength={1000}
                onChange={(e) => set("notes", e.target.value)}
                className={input}
              />
            ))}
          </div>
        </div>
        <ErrorNotice error={error} className="mt-4" />
        <div className="flex gap-2 mt-5">
          <button onClick={save} disabled={busy} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />}
            {model ? "Save changes" : "Add model"}
          </button>
          <button onClick={onBack} disabled={busy} className={btn.secondary}>
            Cancel
          </button>
        </div>
      </Card>
    </>
  );
}
