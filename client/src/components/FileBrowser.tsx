import { useCallback, useEffect, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import type { FsNode } from "../api";
import DiffView from "./DiffView";
import PanelShell from "./PanelShell";
import { t, tf, useLocale } from "../i18n/strings";

function fmtSize(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n}B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}KB`;
  return `${(n / 1024 / 1024).toFixed(1)}MB`;
}

function TreeNode({
  node,
  depth,
  expanded,
  selected,
  onToggle,
  onOpen,
}: {
  node: FsNode;
  depth: number;
  expanded: Set<string>;
  selected: string | null;
  onToggle: (p: string) => void;
  onOpen: (p: string) => void;
}) {
  const isDir = node.type === "dir";
  const open = expanded.has(node.path);
  return (
    <div className="tree-node">
      <div
        className={`tree-row ${selected === node.path ? "sel" : ""} ${isDir ? "dir" : "file"}`}
        style={{ paddingLeft: 6 + depth * 14 }}
        onClick={() => (isDir ? onToggle(node.path) : onOpen(node.path))}
      >
        <span className="tree-caret">
          {isDir ? <Icon name={open ? "chevronDown" : "chevronRight"} size={11} /> : null}
        </span>
        <span className="tree-ico">
          <Icon name={isDir ? "folder" : "code"} size={13} />
        </span>
        <span className="tree-name">{node.name}</span>
        {!isDir && node.size != null && <span className="tree-size">{fmtSize(node.size)}</span>}
      </div>
      {isDir && open && node.children?.map((c) => (
        <TreeNode
          key={c.path}
          node={c}
          depth={depth + 1}
          expanded={expanded}
          selected={selected}
          onToggle={onToggle}
          onOpen={onOpen}
        />
      ))}
    </div>
  );
}

export default function FileBrowser({ onClose, rootPath = "" }: { onClose: () => void; rootPath?: string }) {
  useLocale();
  const [tree, setTree] = useState<FsNode[] | null>(null);
  const [root, setRoot] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [file, setFile] = useState<{ path: string; content: string; language: string; size?: number } | null>(null);
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState<null | { dir: string; kind: "file" | "dir" }>(null);

  const loadTree = useCallback(async (path: string) => {
    setLoading(true);
    setError(null);
    try {
      const d = await api.getFsTree(path, 3);
      setTree(d.tree);
      setRoot(d.root);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadTree(rootPath);
  }, [loadTree, rootPath]);

  const toggle = (p: string) =>
    setExpanded((prev) => {
      const n = new Set(prev);
      n.has(p) ? n.delete(p) : n.add(p);
      return n;
    });

  const openFile = useCallback(async (p: string) => {
    setSelected(p);
    setEditing(false);
    setLoading(true);
    setError(null);
    try {
      const f = await api.readFile(p);
      setFile({ path: f.path, content: f.content, language: f.language, size: f.size });
      setDraft(f.content);
      setSaved(false);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  }, []);

  const save = async () => {
    if (!file) return;
    setLoading(true);
    try {
      await api.writeFile(file.path, draft);
      setFile({ ...file, content: draft });
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  };

  const _doCreate = async () => {
    if (!creating || !newName.trim()) return;
    const target = `${creating.dir}/${newName.trim()}`;
    setLoading(true);
    try {
      if (creating.kind === "dir") await api.mkdir(target);
      else await api.writeFile(target, "");
      setCreating(null);
      setNewName("");
      await loadTree(root);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  };

  const doDelete = async () => {
    if (!selected) return;
    if (!window.confirm(tf("fb.confirmDelete", { path: selected }))) return;
    setLoading(true);
    try {
      await api.deleteFs(selected);
      setSelected(null);
      setFile(null);
      await loadTree(root);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setLoading(false);
    }
  };

  const dirty = file ? draft !== file.content : false;

  return (
    <PanelShell
      className="fb-panel"
      leading={(
        <button type="button" className="iconbtn" onClick={onClose} title={t("fb.close")}>
          <Icon name="x" />
        </button>
      )}
      icon="folder"
      title={t("fb.title")}
      subtitle={loading ? t("fb.loading") : (root || t("fb.noProject"))}
      actions={(
        <div className="fb-head-ops">
          <button type="button" className="chip" title={t("fb.refresh")} onClick={() => loadTree(root)}>
            <Icon name="refresh" size={12} /> {t("fb.refresh")}
          </button>
          {selected && !file && (
            <button type="button" className="chip" title={t("fb.deleteSelected")} onClick={doDelete}>
              <Icon name="trash" size={12} /> {t("fb.delete")}
            </button>
          )}
        </div>
      )}
    >
      <div className="fb-body">
        <div className="fb-tree">
          {selected && file && (
            <div className="fb-tree-ops">
              <button type="button" className="chip" title={t("fb.deleteCurrent")} onClick={doDelete}>
                <Icon name="trash" size={12} /> {t("fb.delete")}
              </button>
            </div>
          )}
          {loading && <div className="fb-loading">{t("fb.loading")}</div>}
          {error && <div className="fb-error">{error}</div>}
          {!loading && !error && tree && tree.length === 0 && (
            <div className="fb-tree-empty">
              {rootPath ? t("fb.emptyFiles") : t("fb.noFolder")}
            </div>
          )}
          {tree?.map((n) => (
            <TreeNode
              key={n.path}
              node={n}
              depth={0}
              expanded={expanded}
              selected={selected}
              onToggle={toggle}
              onOpen={openFile}
            />
          ))}
        </div>

        <div className="fb-editor">
          {!file && (
            <div className="fb-empty">
              <Icon name="folder" size={28} />
              <span>{t("fb.pickFile")}</span>
            </div>
          )}
          {file && (
            <>
              <div className="fb-filebar">
                <span className="fb-filename">{file.path.split("/").pop()}</span>
                <span className="fb-lang">{file.language}</span>
                {file.size != null && <span className="fb-size">{fmtSize(file.size)}</span>}
                <span className="fb-fpath" title={file.path}>{file.path}</span>
                <div className="fb-filebar-ops">
                  {!editing ? (
                    <button type="button" className="btn-sm" onClick={() => setEditing(true)}>
                      <Icon name="code" size={12} /> {t("fb.edit")}
                    </button>
                  ) : (
                    <>
                      <button type="button" className="btn-sm primary" onClick={save} disabled={!dirty && !saved}>
                        {saved ? t("fb.saved") : t("fb.save")}
                      </button>
                      <button type="button" className="btn-sm" onClick={() => { setDraft(file.content); setEditing(false); }}>
                        {t("fb.cancel")}
                      </button>
                    </>
                  )}
                </div>
              </div>
              {editing ? (
                <textarea
                  className="fb-textarea"
                  value={draft}
                  spellCheck={false}
                  onChange={(e) => setDraft(e.target.value)}
                />
              ) : dirty ? (
                <DiffView original={file.content} modified={draft} />
              ) : (
                <pre className="fb-view">{file.content}</pre>
              )}
            </>
          )}
        </div>
      </div>
    </PanelShell>
  );
}
