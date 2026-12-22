import { useCallback, useEffect, useState } from "react";
import * as api from "../../api";
import type { FsNode } from "../../api";
import { Icon } from "../../lib/icons";

function fmtSize(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n}B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}KB`;
  return `${(n / 1024 / 1024).toFixed(1)}MB`;
}

function collectFiles(nodes: FsNode[], out: FsNode[] = [], limit = 60): FsNode[] {
  for (const n of nodes) {
    if (out.length >= limit) return out;
    if (n.type === "file") out.push(n);
    else if (n.children?.length) collectFiles(n.children, out, limit);
  }
  return out;
}

function TreeNode({
  node,
  depth,
  collapsed,
  selected,
  onToggle,
  onOpen,
}: {
  node: FsNode;
  depth: number;
  collapsed: Set<string>;
  selected: string | null;
  onToggle: (path: string) => void;
  onOpen: (path: string) => void;
}) {
  const isDir = node.type === "dir";
  const isCollapsed = collapsed.has(node.path);
  return (
    <>
      <button
        type="button"
        className={`wbf-row${selected === node.path ? " is-selected" : ""}${isDir ? " is-dir" : ""}`}
        style={{ paddingLeft: 6 + depth * 13 }}
        onClick={() => (isDir ? onToggle(node.path) : onOpen(node.path))}
        title={node.path}
      >
        <span className="wbf-caret">
          {isDir ? <Icon name={isCollapsed ? "chevronRight" : "chevronDown"} size={10} /> : null}
        </span>
        <Icon name={isDir ? "folder" : "code"} size={12} />
        <span className="wbf-name">{node.name}</span>
        {!isDir && node.size != null && <span className="wbf-size">{fmtSize(node.size)}</span>}
      </button>
      {isDir && !isCollapsed && node.children?.map((c) => (
        <TreeNode key={c.path} node={c} depth={depth + 1} collapsed={collapsed} selected={selected} onToggle={onToggle} onOpen={onOpen} />
      ))}
    </>
  );
}

export default function FilesTab({
  folder,
  toast,
  onQuoteToChat,
  onOpenView,
}: {
  folder?: string;
  toast: (msg: string, kind?: "ok" | "err" | "info") => void;
  onQuoteToChat?: (text: string) => void;
  onOpenView?: (view: "files" | "code") => void;
}) {
  const [tree, setTree] = useState<FsNode[]>([]);
  const [root, setRoot] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [file, setFile] = useState<{ path: string; content: string; language: string; size: number; truncated: boolean } | null>(null);
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [selection, setSelection] = useState("");
  const [modifyPrompt, setModifyPrompt] = useState("");

  const loadTree = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getFsTree(folder || "", 2);
      setTree(res.tree || []);
      setRoot(res.root || folder || "");
    } catch (err: any) {
      setError(String(err?.message || err));
      setTree([]);
    } finally {
      setLoading(false);
    }
  }, [folder]);

  useEffect(() => { void loadTree(); }, [loadTree]);

  const toggle = (path: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const openFile = async (path: string) => {
    setSelected(path);
    setEditing(false);
    setSelection("");
    setModifyPrompt("");
    setLoadingFile(true);
    try {
      const f = await api.readFile(path);
      setFile({ path: f.path, content: f.content || "", language: f.language || "text", size: f.size || 0, truncated: !!f.truncated });
      setDraft(f.content || "");
    } catch (err: any) {
      setFile(null);
      toast(`读取文件失败：${String(err?.message || err)}`, "err");
    } finally {
      setLoadingFile(false);
    }
  };

  const save = async () => {
    if (!file) return;
    setSaving(true);
    try {
      await api.writeFile(file.path, draft);
      setFile({ ...file, content: draft, truncated: false, size: new Blob([draft]).size });
      setEditing(false);
      toast("文件已保存", "ok");
    } catch (err: any) {
      toast(`保存失败：${String(err?.message || err)}`, "err");
    } finally {
      setSaving(false);
    }
  };

  const captureSelection = (e: React.SyntheticEvent<HTMLElement>) => {
    const target = e.currentTarget;
    if (target instanceof HTMLTextAreaElement) {
      const start = target.selectionStart;
      const end = target.selectionEnd;
      if (start !== end) setSelection(target.value.slice(start, end).trim().slice(0, 600));
      else setSelection("");
      return;
    }
    const sel = window.getSelection()?.toString().trim() || "";
    setSelection(sel.slice(0, 600));
  };

  const quote = (withInstruction: boolean) => {
    if (!file) return;
    const snippet = selection.trim() || (editing && draft !== file.content ? draft.slice(0, 600) : "");
    if (!snippet) {
      toast("先在预览或编辑区选中一段内容", "info");
      return;
    }
    const instruction = withInstruction ? (modifyPrompt.trim() || "请优化这段内容") : "请参考这段内容继续处理";
    onQuoteToChat?.(`关于文件 ${file.path} 的选中内容：\n> ${snippet}\n${withInstruction ? `修改要求：${instruction}` : instruction}`);
    toast("已引用到对话输入框", "ok");
  };

  const files = collectFiles(tree);

  return (
    <div className="wbf">
      <div className="wbf-toolbar">
        <span className="wbf-root" title={root}><Icon name="folder" size={12} /> {root || folder || "工作区"}</span>
        <span className="wbp-count">{files.length} 文件</span>
        <div className="wbf-toolbar__actions">
          <button type="button" className="wbp-iconbtn" onClick={() => void loadTree()} disabled={loading} title="刷新文件树" aria-label="刷新文件树">
            <Icon name="refresh" size={13} className={loading ? "spin" : ""} />
          </button>
          {onOpenView && (
            <button type="button" className="wbp-iconbtn" onClick={() => onOpenView("files")} title="打开完整文件浏览" aria-label="打开完整文件浏览">
              <Icon name="externalLink" size={13} />
            </button>
          )}
        </div>
      </div>

      {loading && <div className="wbp-state"><span className="spin" /> 正在读取文件树…</div>}
      {!loading && error && (
        <div className="wbp-state wbp-state--error">
          <Icon name="alert" size={20} />
          <strong>无法读取工作区文件</strong>
          <p>{error}</p>
          <button type="button" className="btn" onClick={() => void loadTree()}>重试</button>
        </div>
      )}
      {!loading && !error && tree.length === 0 && (
        <div className="wbp-state">
          <span className="wb-empty__ic"><Icon name="folder" size={20} /></span>
          <strong>工作区暂无可预览文件</strong>
          <p>{folder ? `当前目录：${folder}` : "选择项目文件夹后，可在这里浏览并编辑任务涉及的文件。"}</p>
          {onOpenView && (
            <button type="button" className="btn" onClick={() => onOpenView("files")}>打开文件浏览</button>
          )}
        </div>
      )}
      {!loading && !error && tree.length > 0 && (
        <div className="wbf-split">
          <div className="wbf-tree" aria-label="文件树">
            {tree.map((n) => (
              <TreeNode key={n.path} node={n} depth={0} collapsed={collapsed} selected={selected} onToggle={toggle} onOpen={(p) => void openFile(p)} />
            ))}
          </div>
          <div className="wbf-pane">
            {!file && !loadingFile && (
              <div className="wbf-hint">选择左侧文件以预览；支持预览 / 编辑切换、保存与引用选中内容到对话。</div>
            )}
            {loadingFile && <div className="wbp-state"><span className="spin" /> 正在读取文件…</div>}
            {file && !loadingFile && (
              <>
                <div className="wbf-filebar">
                  <div className="wbf-filemeta">
                    <strong title={file.path}>{file.path.split("/").pop()}</strong>
                    <span>{file.language} · {fmtSize(file.size)}{file.truncated ? " · 已截断" : ""}</span>
                  </div>
                  <div className="wbf-fileactions">
                    <button type="button" className="chip" onClick={() => setEditing((v) => !v)}>
                      <Icon name={editing ? "eye" : "penLine"} size={12} /> {editing ? "预览" : "编辑"}
                    </button>
                    {editing && (
                      <button type="button" className="chip chip--primary" onClick={() => void save()} disabled={saving}>
                        <Icon name="check" size={12} /> {saving ? "保存中…" : "保存"}
                      </button>
                    )}
                    <button type="button" className="chip" onClick={() => quote(false)}>
                      <Icon name="message" size={12} /> 引用选中
                    </button>
                  </div>
                </div>
                {editing ? (
                  <textarea
                    className="wbf-editor"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onMouseUp={captureSelection}
                    onKeyUp={captureSelection}
                    spellCheck={false}
                    aria-label={`编辑 ${file.path}`}
                  />
                ) : (
                  <pre className="wbf-preview" onMouseUp={captureSelection}>{file.content || "（空文件）"}</pre>
                )}
                {(editing || selection) && (
                  <div className="wb-selection-bar">
                    {selection ? (
                      <div className="wb-selection-bar__quote" title={selection}>已选：{selection.slice(0, 42)}{selection.length > 42 ? "…" : ""}</div>
                    ) : <div className="wb-selection-bar__hint">在文本中选中一段内容可局部修改</div>}
                    <input
                      className="wb-selection-bar__input"
                      value={modifyPrompt}
                      onChange={(e) => setModifyPrompt(e.target.value)}
                      placeholder="描述如何修改选中内容…"
                      aria-label="局部修改要求"
                    />
                    <button type="button" className="chip chip--primary" onClick={() => quote(true)}>局部修改</button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
