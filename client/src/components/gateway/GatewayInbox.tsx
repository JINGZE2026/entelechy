import { Icon } from "../../lib/icons";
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
  return (
    <div className="gw-inbox">
      <div className="gw-inbox-head">
        <span className="gw-section-t">{label}</span>
        <span className="gw-inbox-count">{items.length}</span>
        {items.length > 0 && (
          <button type="button" className="chip gw-inbox-clear" onClick={onClear}>
            <Icon name="trash" size={11} /> 清空
          </button>
        )}
      </div>
      {items.length === 0 ? (
        <div className="gw-inbox-empty">
          <Icon name="message" size={20} />
          <div>
            <strong>暂无消息</strong>
            <p>绑定后，用户在该 App 给 Bot 发消息，会实时出现在这里。</p>
          </div>
        </div>
      ) : (
        <div className="gw-inbox-list">
          {items.map((it) => (
            <div key={it.id} className={`gw-msg-item${it.replied ? " replied" : ""}`}>
              {/* user message — left bubble + channel avatar */}
              <div className="gw-chat-row in">
                <span className={`gw-chat-avatar av-${it.channel || chId}`}>
                  {it.channel === "wecom" ? "企" : it.channel === "feishu" ? "飞" : "微"}
                </span>
                <div className="gw-chat-bubble in">{it.text}</div>
              </div>
              <div className="gw-chat-meta">
                <span className="gw-chat-from">{it.from || "用户"}</span>
                {it.channel && it.channel !== chId && (
                  <span className="gw-chat-ch">{it.channel_label || it.channel}</span>
                )}
                <span className="gw-chat-time">{fmtClock(it.created_at)} · {fmtAgo(it.created_at)}</span>
                {it.replied && <span className="gw-chat-replied">✓ 已回复</span>}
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
                    <Icon name="send" size={12} /> 回复
                  </button>
                </div>
              )}
              {replyOpen[it.id] && (
                <div className="gw-reply-box">
                  <input
                    className="gw-input"
                    placeholder="回复内容…（将发送到对方 App）"
                    value={replyDraft[it.id] || ""}
                    onChange={(e) => onDraftChange(it.id, e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && onReply(it)}
                  />
                  <button type="button" className="btn primary" disabled={busyId === it.id || !(replyDraft[it.id] || "").trim()} onClick={() => onReply(it)}>
                    {busyId === it.id ? "发送中…" : "发送"}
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
