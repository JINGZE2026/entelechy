import { useState } from "react";
import { Icon } from "../lib/icons";
import { t, useLocale } from "../i18n/strings";

interface Props {
  onOpenFolder: () => void;
  onNewFile: () => void;
  onOpenTerminal: () => void;
  /** 地址栏回车：地址或搜索词交给网页标签处理。 */
  onSearch: (query: string) => void;
}

/** 新标签页：搜索/地址栏 + 三个入口（打开项目文件夹 / 新建文件 / 打开终端）。 */
export default function NewTabPage({ onOpenFolder, onNewFile, onOpenTerminal, onSearch }: Props) {
  useLocale();
  const [query, setQuery] = useState("");

  const submit = () => {
    const value = query.trim();
    if (!value) return;
    onSearch(value);
    setQuery("");
  };

  return (
    <div className="ws-newtab">
      <div className="ws-newtab__inner">
        <form
          className="ws-newtab__search"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <Icon name="search" size={19} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("ws.newtab.search")}
            aria-label={t("ws.newtab.search")}
            spellCheck={false}
            autoFocus
          />
        </form>
        <button type="button" className="ws-newtab__action" onClick={onOpenFolder}>
          <Icon name="folderOpen" size={19} />
          <span>{t("ws.newtab.folder")}</span>
        </button>
        <button type="button" className="ws-newtab__action" onClick={onNewFile}>
          <Icon name="plus" size={19} />
          <span>{t("ws.newtab.newFile")}</span>
        </button>
        <button type="button" className="ws-newtab__action" onClick={onOpenTerminal}>
          <Icon name="terminal" size={19} />
          <span>{t("ws.newtab.terminal")}</span>
        </button>
      </div>
    </div>
  );
}
