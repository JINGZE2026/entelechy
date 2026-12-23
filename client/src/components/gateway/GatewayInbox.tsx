import { Icon } from "../../lib/icons";
import { t, useLocale } from "../../i18n/strings";
import type { InboxItem } from "../../api";
import { fmtAgo, fmtClock } from "./gatewayShared";

type Props = {
  chId: string;
  label: string;
  items: InboxItem[];
  busyId: string | null;
  replyOpen: Record<string, boolean>;
  replyDraft: Record<string, string>;
  onClear: () => void;
  onReply: (it: InboxItem) => void;
  onToggleReply: (id: string) => void;
  onDraftChange: (id: string, value: string) => void;
};

/** Reusable WeChat-style inbox (used by ilink / wecom / feishu bot channels). */
export default function GatewayInbox({
  chId,
  label,
  items,
  busyId,
  replyOpen,
  replyDraft,
  onClear,
  onReply,
  onToggleReply,
  onDraftChange,
}: Props) {
  useLocale();
  return (
    <div className="gw-inbox">
      <div className="gw-inbox-head">
        <span className="gw-section-t">{label}</span>
        <span className="gw-inbox-count">{items.length}</span>
        {items.length > 0 && (
          <button type="button" className="chip gw-inbox-clear" onClick={onClear}>
            <Icon name="trash" size={11} /> {t("gw.inbox.clear")}
          </button>
        )}
      </div>
      {items.length === 0 ? (
        <div className="gw-inbox-empty">
          <Icon name="message" size={20} />
          <div>
            <strong>{t("gw.inbox.emptyTitle")}</strong>
            <p>{t("gw.inbox.emptyDesc")}</p>
          </div>
        </div>
      ) : (
        <div className="gw-inbox-list">
          {items.map((it) => (
            <div key={it.id} className={`gw-msg-item${it.replied ? " replied" : ""}`}>
              {/* user message — left bubble + channel avatar */}
              <div className="gw-chat-row in">
                <span className={`gw-chat-avatar av-${it.channel || chId}`}>
                  {it.channel === "wecom" ? t("gw.inbox.avatarWecom") : it.channel === "feishu" ? t("gw.inbox.avatarFeishu") : t("gw.inbox.avatarWechat")}
                </span>
                <div className="gw-chat-bubble in">{it.text}</div>
              </div>
              <div className="gw-chat-meta">
                <span className="gw-chat-from">{it.from || t("gw.inbox.user")}</span>
                {it.channel && it.channel !== chId && (
                  <span className="gw-chat-ch">{it.channel_label || it.channel}</span>
                )}
                <span className="gw-chat-time">{fmtClock(it.created_at)} · {fmtAgo(it.created_at)}</span>
                {it.replied && <span className="gw-chat-replied">{t("gw.inbox.replied")}</span>}
              </div>
              {/* bot reply — right bubble */}
              {it.replied && it.reply_text && (
                <div className="gw-chat-row out">
                  <div className="gw-chat-bubble out">{it.reply_text}</div>
                  <span className="gw-chat-avatar av-out">E</span>
                </div>
              )}
              {/* reply action */}
              {!it.replied && (
                <div className="gw-chat-actions">
                  <button type="button"
                    className="chip"
                    disabled={busyId === it.id}
                    onClick={() => onToggleReply(it.id)}
                  >
                    <Icon name="send" size={12} /> {t("gw.inbox.reply")}
                  </button>
                </div>
              )}
              {replyOpen[it.id] && (
                <div className="gw-reply-box">
                  <input
                    className="gw-input"
                    placeholder={t("gw.inbox.replyPlaceholder")}
                    value={replyDraft[it.id] || ""}
                    onChange={(e) => onDraftChange(it.id, e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && onReply(it)}
                  />
                  <button type="button" className="btn primary" disabled={busyId === it.id || !(replyDraft[it.id] || "").trim()} onClick={() => onReply(it)}>
                    {busyId === it.id ? t("gw.inbox.sending") : t("gw.inbox.send")}
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
