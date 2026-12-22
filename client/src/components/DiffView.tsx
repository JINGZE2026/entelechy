type Line = { type: "same" | "add" | "del"; text: string };

/** Minimal LCS line diff (no external dependency). */
function diffLines(a: string, b: string): Line[] {
  const al = a.split("\n");
  const bl = b.split("\n");
  const n = al.length;
  const m = bl.length;
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = al[i] === bl[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out: Line[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (al[i] === bl[j]) {
      out.push({ type: "same", text: al[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ type: "del", text: al[i] });
      i++;
    } else {
      out.push({ type: "add", text: bl[j] });
      j++;
    }
  }
  while (i < n) out.push({ type: "del", text: al[i++] });
  while (j < m) out.push({ type: "add", text: bl[j++] });
  return out;
}

export default function DiffView({ original, modified }: { original: string; modified: string }) {
  const lines = diffLines(original, modified);
  let adds = 0;
  let dels = 0;
  for (const l of lines) {
    if (l.type === "add") adds++;
    else if (l.type === "del") dels++;
  }
  return (
    <div className="diff">
      <div className="diff-summary">
        <span className="diff-add">+{adds}</span>
        <span className="diff-del">−{dels}</span>
      </div>
      <div className="diff-body">
        {lines.map((l, idx) => (
          <div key={idx} className={`diff-line diff-${l.type}`}>
            <span className="diff-gutter">
              {l.type === "add" ? "+" : l.type === "del" ? "−" : " "}
            </span>
            <code>{l.text || " "}</code>
          </div>
        ))}
      </div>
    </div>
  );
}
