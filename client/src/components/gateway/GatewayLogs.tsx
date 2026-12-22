import { Icon } from "../../lib/icons";
import type { GatewayStatus } from "../../api";
import { fmtAgo } from "./gatewayShared";

export default function GatewayLogs({ status }: { status: GatewayStatus | null }) {
  if (!status || status.logs.length === 0) return null;
  return (
            <details className="gw-logs">
              <summary>
                通知记录（{status.log_count}）
                <span className="browser-text-chevron"><Icon name="chevronDown" size={12} /></span>
              </summary>
              <div className="gw-logs-list">
                {status.logs.map((l) => (
                  <div key={l.id} className="gw-log">
                    <span className={`gw-log-dot${l.ok ? " ok" : " err"}`} />
                    <span className="gw-log-time">{fmtAgo(l.at)}</span>
                    <span className="gw-log-ch">{status.channels[l.channel]?.label || l.channel}</span>
                    <span className="gw-log-title">{l.title}</span>
                    <span className={`gw-log-status${l.ok ? " ok" : " err"}`}>
                      {l.ok ? "成功" : l.error ? l.error.slice(0, 40) : "失败"}
                    </span>
                  </div>
                ))}
              </div>
    </details>
  );
}
