import { useEffect, useMemo, useRef, type ReactNode } from "react";

const KW = new Set(["import", "from", "as", "def", "return", "for", "in", "if", "elif", "else", "while", "with", "try",
  "except", "finally", "raise", "class", "lambda", "and", "or", "not", "is", "None", "True", "False", "del", "pass",
  "break", "continue", "global", "yield", "assert"]);

// Minimal Python tokenizer for display: comments, strings, numbers, keywords, function calls.
function highlight(line: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(#.*$)|("""[^]*?"""|'''[^]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(\b\d+(?:\.\d+)?(?:e[-+]?\d+)?\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)(?=\s*\()|(\b[A-Za-z_][A-Za-z0-9_]*\b)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(line))) {
    if (m.index > last) out.push(line.slice(last, m.index));
    const [tok] = m;
    if (m[1]) {
      const ev = /\[(stated|supplement|inferred)[^\]]*\]/.exec(tok);
      if (ev) {
        out.push(<span key={k++} className="tok-com">{tok.slice(0, ev.index)}</span>);
        out.push(<span key={k++} className="tok-com tok-ev">{ev[0]}</span>);
        out.push(<span key={k++} className="tok-com">{tok.slice(ev.index + ev[0].length)}</span>);
      } else out.push(<span key={k++} className="tok-com">{tok}</span>);
    } else if (m[2]) out.push(<span key={k++} className="tok-str">{tok}</span>);
    else if (m[3]) out.push(<span key={k++} className="tok-num">{tok}</span>);
    else if (m[4]) out.push(KW.has(tok) ? <span key={k++} className="tok-kw">{tok}</span> : <span key={k++} className="tok-fn">{tok}</span>);
    else if (m[5] && KW.has(tok)) out.push(<span key={k++} className="tok-kw">{tok}</span>);
    else out.push(tok);
    last = m.index + tok.length;
  }
  if (last < line.length) out.push(line.slice(last));
  return out;
}

export function CodeView({ code, highlightLine, highlightRange, maxHeight, label }: { code: string; highlightLine?: number; highlightRange?: [number, number]; maxHeight?: number; label?: string }) {
  const lines = useMemo(() => code.replace(/\n$/, "").split("\n"), [code]);
  const ref = useRef<HTMLTableRowElement>(null);
  useEffect(() => { ref.current?.scrollIntoView({ block: "center" }); }, [highlightLine]);
  return (
    <div className="code-view" data-label={label} style={maxHeight ? { maxHeight } : undefined}>
      <table>
        <tbody>
          {lines.map((ln, i) => (
            <tr key={i} className={highlightLine === i + 1 ? "hl" : highlightRange && i + 1 >= highlightRange[0] && i + 1 <= highlightRange[1] ? "hl-soft" : undefined} ref={highlightLine === i + 1 ? ref : undefined}>
              <td className="ln">{i + 1}</td>
              <td className="src">{highlight(ln)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
