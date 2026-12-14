"use client";

export type NarrativeSection = {
  title: string;
  body?: string | null;
  items?: string[];
  ordered?: boolean;
  tone?: "default" | "warn";
  layout?: "list" | "cards";
};

export type NarrativeMeta = {
  model?: string | null;
  fallback?: boolean;
  stale?: boolean;
  updated_at?: string | null;
  created_at?: string | null;
} | null;

export default function ReportNarrative({
  title,
  subtitle,
  headline,
  sections,
  disclaimer,
  meta,
  cached,
  loading,
  error,
  hasNarrative,
  onGenerate,
  emptyHint,
}: {
  title: string;
  subtitle: string;
  headline?: string | null;
  sections: NarrativeSection[];
  disclaimer?: string | null;
  meta?: NarrativeMeta;
  cached?: boolean;
  loading: boolean;
  error: string;
  hasNarrative: boolean;
  onGenerate: () => void;
  emptyHint: string;
}) {
  return (
    <div className="mb-6 w-full rounded-2xl bg-white p-6 shadow-sm ring-1 ring-gray-100">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h3 className="text-base font-semibold text-gray-900">{title}</h3>
          <p className="mt-1 text-xs leading-5 text-gray-400">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {meta?.fallback && (
            <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[11px] text-amber-700 ring-1 ring-amber-100">
              规则文案（模型未通过校验）
            </span>
          )}
          {meta?.stale && (
            <span className="rounded-full bg-sky-50 px-2.5 py-1 text-[11px] text-sky-700 ring-1 ring-sky-100">
              数据已变化
            </span>
          )}
          {cached && (
            <span className="rounded-full bg-gray-100 px-2.5 py-1 text-[11px] text-gray-500">
              已复用上次结果
            </span>
          )}
          <button
            onClick={onGenerate}
            disabled={loading}
            className="rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600 disabled:opacity-50"
          >
            {loading ? "生成中…" : hasNarrative ? "重新生成" : "生成报告"}
          </button>
        </div>
      </div>

      {loading && <p className="mt-4 text-sm text-gray-400">模型正在读这期数据，通常 10~60 秒…</p>}
      {error && (
        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-700">
          {error}
        </p>
      )}

      {hasNarrative ? (
        <article className="mt-5 border-t border-gray-100 pt-5">
          {headline && (
            <h2 className="text-xl font-semibold leading-8 text-gray-900">{headline}</h2>
          )}
          {sections.map((section) => (
            <section key={section.title} className="mt-5">
              <h3 className="mb-2 text-sm font-semibold text-gray-800">{section.title}</h3>
              {section.body && (
                <p className="whitespace-pre-wrap text-[15px] leading-7 text-gray-700">
                  {section.body}
                </p>
              )}
              {section.items && section.items.length > 0 && (
                section.layout === "cards" ? (
                  <div className="grid gap-2 md:grid-cols-2">
                    {section.items.map((item, i) => (
                      <div
                        key={i}
                        className="rounded-xl bg-gray-50 px-4 py-3 text-sm leading-6 text-gray-700 ring-1 ring-gray-100"
                      >
                        {item}
                      </div>
                    ))}
                  </div>
                ) : section.ordered ? (
                  <ol className="list-decimal space-y-1.5 pl-5 text-[15px] leading-7 text-gray-700">
                    {section.items.map((item, i) => (
                      <li key={i}>{item}</li>
                    ))}
                  </ol>
                ) : (
                  <ul className={`space-y-1.5 text-[15px] leading-7 ${
                    section.tone === "warn"
                      ? "rounded-xl bg-amber-50 px-4 py-3 text-amber-900"
                      : "list-disc pl-5 text-gray-700"
                  }`}>
                    {section.items.map((item, i) => (
                      <li key={i} className={section.tone === "warn" ? "list-none" : ""}>
                        {section.tone === "warn" ? `· ${item}` : item}
                      </li>
                    ))}
                  </ul>
                )
              )}
            </section>
          ))}
          <p className="mt-6 border-t border-gray-100 pt-4 text-xs leading-5 text-gray-400">
            {disclaimer}
            {meta?.model && ` · 模型 ${meta.model}`}
            {meta?.updated_at && ` · 生成于 ${meta.updated_at}`}
          </p>
        </article>
      ) : (
        !loading && <p className="mt-4 text-sm leading-7 text-gray-500">{emptyHint}</p>
      )}
    </div>
  );
}
