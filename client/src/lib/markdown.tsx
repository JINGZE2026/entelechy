import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import { Icon } from "./icons";
import { copy } from "./util";
import { getApiBase } from "../api";

function extractText(node: any): string {
  if (node == null) return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (node?.props?.children) return extractText(node.props.children);
  return "";
}

function CodeBlock({ lang, code, raw }: { lang: string; code: string; raw: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const onCopy = async () => {
    if (await copy(code)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className="codeblk">
      <div className="codeblk__bar">
        <span className="codeblk__lang">{lang || "code"}</span>
        <span className="codeblk__file">{extractText(raw).split("\n")[0].slice(0, 60) || ""}</span>
        <button type="button" className="codeblk__copy" onClick={onCopy}>
          <Icon name={copied ? "check" : "copy"} size={12} />
          {copied ? "已复制" : "复制"}
        </button>
      </div>
      <pre>{raw}</pre>
    </div>
  );
}

export function Markdown({ children }: { children: string }) {
  return (
    <div className="answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeHighlight, { detect: true, ignoreMissing: true }]]}
        components={{
          pre: (props: any) => {
            const codeEl = props.children;
            const raw = codeEl?.props?.children;
            const cls = codeEl?.props?.className || "";
            const m = /language-(\w+)/.exec(cls);
            return <CodeBlock lang={m?.[1] || ""} code={extractText(raw)} raw={codeEl} />;
          },
          a: ({ href, children }: any) => {
            const h = href || "";
            if (/\.(glb|gltf|obj|stl|mp4|webm)$/i.test(h)) {
              const resolved = h.startsWith("/generated/") ? `${getApiBase()}${h}` : h;
              const isVideo = /\.(mp4|webm)$/i.test(h);
              if (isVideo) {
                return (
                  <video src={resolved} controls style={{ maxWidth: "100%", borderRadius: "10px", margin: "8px 0", border: "1px solid var(--border)" }} />
                );
              }
              return (
                <a className="gen-card" href={resolved} target="_blank" rel="noreferrer noopener">
                  <Icon name={/\.(glb|gltf)$/i.test(h) ? "cube" : "download"} size={16} />
                  <span>{h.split("/").pop()}</span>
                </a>
              );
            }
            return (
              <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>
            );
          },
          img: ({ src, alt }: any) => {
            // Generated artifacts are served by the backend under /generated/.
            // Rewrite bare /generated/... paths to the actual backend origin.
            let resolved = src || "";
            if (resolved.startsWith("/generated/")) {
              resolved = `${getApiBase()}${resolved}`;
            }
            if (/\.(mp4|webm)$/i.test(resolved)) {
              return (
                <video
                  src={resolved}
                  controls
                  style={{
                    maxWidth: "100%",
                    borderRadius: "10px",
                    margin: "8px 0",
                    border: "1px solid var(--border)",
                  }}
                />
              );
            }
            return (
              <img
                src={resolved}
                alt={alt || "图片"}
                style={{
                  maxWidth: "100%",
                  borderRadius: "10px",
                  margin: "8px 0",
                  border: "1px solid var(--border)",
                }}
              />
            );
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
