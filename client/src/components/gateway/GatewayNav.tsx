import { Icon } from "../../lib/icons";
import type { GatewayStatus } from "../../api";
import { BrandLogo, type BrandChannel } from "./gatewayShared";

type NavGroup = { name: string; ids: string[] };

type Props = {
  status: GatewayStatus | null;
  active: string;
  onActive: (id: string) => void;
  groups: NavGroup[];
  boundCount: number;
};

export default function GatewayNav({ status, active, onActive, groups, boundCount }: Props) {
  return (
        <div className="gw-nav">
          <div className="gw-nav-heading">
            <div className="gw-nav-heading__icon"><Icon name="radio" size={15} /></div>
            <div><strong>消息网关</strong><span>接入与通知</span></div>
          </div>
          <div className="gw-nav-overview">
            <div className="gw-nav-ov-item">
              <span className="gw-ov-ic"><Icon name="link" size={11} /></span>
              <strong>{boundCount}</strong>
              <span>已连接</span>
            </div>
            <div className="gw-nav-ov-item">
              <span className="gw-ov-ic"><Icon name="wechat" size={11} /></span>
              <strong>{status?.inbox_count || 0}</strong>
              <span>微信消息</span>
            </div>
            <div className="gw-nav-ov-item">
              <span className="gw-ov-ic"><Icon name="zap" size={11} /></span>
              <strong>{status?.log_count || 0}</strong>
              <span>通知</span>
            </div>
          </div>
          {groups.map((g) => (
            <div key={g.name}>
              <div className="gw-nav-group-t">{g.name}</div>
              {g.ids.map((id) => {
                const ch = status?.channels[id];
                if (!ch) return null;
                const isIlink = id === "ilink";
                return (
                  <button type="button"
                    key={id}
                    className={`gw-nav-item${active === id ? " sel" : ""}`}
                    onClick={() => onActive(id)}
                    title={ch.label}
                  >
                    <span className={`gw-nav-ic brand-${id}`}><BrandLogo channel={id as BrandChannel} size={17} /></span>
                    <span className="gw-nav-lbl">{ch.label}</span>
                    <span className={`gw-nav-dot${ch.bound ? " on" : ""}`} />
                    {isIlink && status && (status.inbox_count || 0) > 0 && (
                      <span className="gw-nav-badge">{status.inbox_count}</span>
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </div>
  );
}
