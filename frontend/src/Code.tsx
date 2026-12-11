import { useGet } from "./api";
import type { CodeExcerpt } from "./types";

export function Code({ name }: { name: string }) {
  const { data, failed } = useGet<CodeExcerpt>(`/api/code/${name}`);
  if (failed) return <p className="quiet">Koden kunne ikke hentes. Genindlæs siden for at prøve igen.</p>;
  if (!data) return <div className="code code-wait" aria-busy="true" />;
  return (
    <figure className="code">
      <figcaption>
        <code>{data.symbol}</code>
        <a href={data.url} target="_blank" rel="noreferrer">{data.path}, linje {data.start}</a>
      </figcaption>
      <pre tabIndex={0} aria-label={`Kode fra ${data.path}`}>
        {data.lines.map((line, i) => (
          <span key={i} className={/^\s*#/.test(line) ? "line note" : "line"} data-n={data.start + i}>{line + "\n"}</span>
        ))}
      </pre>
    </figure>
  );
}
