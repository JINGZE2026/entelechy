import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import type { GatewayChannelInfo, GatewayStatus, InboxItem } from "../api";
import { logIgnored } from "../lib/log";
import { t, tf, useLocale } from "../i18n/strings";
import { BrandLogo, QR_TTL_MS, type BrandChannel, type QrState } from "./gateway/gatewayShared";
import GatewayInbox from "./gateway/GatewayInbox";
import GatewayQrCard from "./gateway/GatewayQrCard";
import GatewayNav from "./gateway/GatewayNav";
import GatewayLogs from "./gateway/GatewayLogs";
import PanelShell from "./PanelShell";

interface Props {
  onClose: () => void;
}

// ilink first (WeChat conversation), then official push channels.
const CHANNEL_ORDER = ["ilink", "wecom", "feishu", "dingtalk", "qq"];

export default function GatewayPanel({ onClose }: Props) {
  useLocale();
  const [status, setStatus] = useState<GatewayStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [active, setActive] = useState("ilink");

  // per-channel form values (push channels)
  const [form, setForm] = useState<Record<string, Record<string, string>>>({});
  const [showForm, setShowForm] = useState<Record<string, boolean>>({});

  // manual send
  const [sendTitle, _setSendTitle] = useState("");
  const [sendMsgText, _setSendMsgText] = useState("");
  const [sendChannel, setSendChannel] = useState("");

  // ilink
  const [qr, setQr] = useState<QrState | null>(null);
  const [inbox, setInbox] = useState<InboxItem[]>([]);
  const [replyOpen, setReplyOpen] = useState<Record<string, boolean>>({});
  const [replyDraft, setReplyDraft] = useState<Record<string, string>>({});
  const qrTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // wecom scan bind
  const [wecomQr, setWecomQr] = useState<QrState | null>(null);
  const [wecomManual, setWecomManual] = useState(false);
  const wecomQrTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const s = await api.getGatewayStatus();
      setStatus(s);
      const def = s.default;
      setSendChannel((prev) => (prev && s.channels[prev]?.bound ? prev : def || ""));
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.backendUnreachable") });
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshInbox = useCallback(async () => {
    try {
      const r = await api.getGatewayInbox();
      setInbox(r.items);
    } catch (err) {
      logIgnored("gateway", err);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Poll inbox every 5s while iLink is bound.
  const ilinkBound = status?.channels?.ilink?.bound ?? false;
  useEffect(() => {
    if (!ilinkBound) return;
    refreshInbox();
    const t = setInterval(refreshInbox, 5000);
    return () => clearInterval(t);
  }, [ilinkBound, refreshInbox]);

  // Poll QR status every 2s while a QR is displayed and not finished.
  useEffect(() => {
    if (!qr || qr.status === "confirmed" || qr.status === "expired") return;
    qrTimerRef.current = setInterval(async () => {
      try {
        const r = await api.pollIlinkQr(qr.qrcode);
        setQr((prev) => (prev ? { ...prev, status: r.status } : prev));
        if (r.status === "confirmed") {
          setStatus(r as GatewayStatus);
          setMsg({ ok: true, text: t("gw.wechatBound") });
          refreshInbox();
        }
      } catch (err) {
        logIgnored("gateway", err);
      }
    }, 2000);
    return () => {
      if (qrTimerRef.current) clearInterval(qrTimerRef.current);
      qrTimerRef.current = null;
    };
  }, [qr, refreshInbox]);

  const channels = status?.channels ?? {};
  const bound = status ? CHANNEL_ORDER.filter((id) => channels[id]?.bound) : [];

  // ---------------- wecom scan handlers ----------------
  const doWecomScan = async () => {
    setBusyId("wecom");
    setMsg(null);
    try {
      const r = await api.startWecomScan();
      if (r.ok) {
        setWecomQr({ qrcode: r.scode, dataUri: r.qr_data_uri, status: "wait", startedAt: Date.now() });
        setWecomManual(false);
      } else {
        setMsg({ ok: false, text: r.error || t("gw.qrFailed") });
      }
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.qrFailed") });
    } finally {
      setBusyId(null);
    }
  };

  // Poll WeCom scan every 2s.
  useEffect(() => {
    if (!wecomQr || wecomQr.status === "confirmed" || wecomQr.status === "expired") return;
    wecomQrTimerRef.current = setInterval(async () => {
      try {
        const r = await api.pollWecomScan(wecomQr.qrcode);
        setWecomQr((prev) => (prev ? { ...prev, status: r.status } : prev));
        if (r.status === "success") {
          setWecomQr((prev) => (prev ? { ...prev, status: "confirmed" } : prev));
          setStatus(r as GatewayStatus);
          setMsg({ ok: true, text: t("gw.wecomCreated") });
        } else if (r.status === "expired") {
          setWecomQr((prev) => (prev ? { ...prev, status: "expired" } : prev));
        }
      } catch (err) {
        logIgnored("gateway", err);
      }
    }, 2000);
    return () => {
      if (wecomQrTimerRef.current) clearInterval(wecomQrTimerRef.current);
      wecomQrTimerRef.current = null;
    };
  }, [wecomQr]);

  // ---------------- push channel handlers ----------------
  const setField = (cid: string, key: string, v: string) =>
    setForm((f) => ({ ...f, [cid]: { ...(f[cid] || {}), [key]: v } }));

  const doBind = async (ch: GatewayChannelInfo) => {
    const vals = form[ch.id] || {};
    if (!Object.values(vals).some((v) => v.trim())) return;
    setBusyId(ch.id);
    setMsg(null);
    try {
      const r = await api.configureGateway(ch.id, vals);
      if (r.ok) {
        setStatus(r);
        setForm((f) => ({ ...f, [ch.id]: {} }));
        setShowForm((s) => ({ ...s, [ch.id]: false }));
        setMsg({ ok: true, text: tf("gw.bound", { label: ch.label }) });
      } else {
        setMsg({ ok: false, text: r.error || t("gw.bindFailed") });
      }
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.bindFailed") });
    } finally {
      setBusyId(null);
    }
  };

  const doTest = async (ch: GatewayChannelInfo) => {
    setBusyId(ch.id);
    setMsg(null);
    try {
      const r = await api.testGateway(ch.id);
      setMsg(r.ok ? { ok: true, text: tf("gw.testSent", { label: ch.label }) } : { ok: false, text: r.error || t("gw.sendFailed") });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.testFailed") });
    } finally {
      setBusyId(null);
    }
  };

  const doRemove = async (ch: GatewayChannelInfo) => {
    setBusyId(ch.id);
    try {
      const r = await api.removeGatewayChannel(ch.id);
      if (r.ok) {
        setStatus(r);
        setMsg({ ok: true, text: tf("gw.removed", { label: ch.label }) });
        if (ch.id === "ilink") {
          setQr(null);
          setInbox([]);
        }
      }
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.removeFailed") });
    } finally {
      setBusyId(null);
    }
  };

  const doDefault = async (ch: GatewayChannelInfo) => {
    setBusyId(ch.id);
    try {
      const r = await api.setGatewayDefault(ch.id);
      if (r.ok) setStatus(r);
      else if (r.error) setMsg({ ok: false, text: r.error });
    } finally {
      setBusyId(null);
    }
  };

  const doSend = async () => {
    if (!sendMsgText.trim()) return;
    setBusyId("send");
    setMsg(null);
    try {
      const r = await api.sendGateway(sendMsgText.trim(), sendTitle.trim() || t("gw.defaultTitle"), sendChannel);
      setMsg(r.ok ? { ok: true, text: t("gw.sentCheck") } : { ok: false, text: r.error || t("gw.sendFailed") });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.sendFailed") });
    } finally {
      setBusyId(null);
    }
  };

  // ---------------- ilink handlers ----------------
  const doIlinkQr = async () => {
    setBusyId("ilink");
    setMsg(null);
    try {
      const r = await api.startIlinkQr();
      if (r.ok) {
        setQr({ qrcode: r.qrcode, dataUri: r.qr_data_uri, status: "wait", startedAt: Date.now() });
      } else {
        setMsg({ ok: false, text: r.error || t("gw.qrFailed") });
      }
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.qrFailed") });
    } finally {
      setBusyId(null);
    }
  };

  const doReply = async (it: InboxItem) => {
    const text = (replyDraft[it.id] || "").trim();
    if (!text) return;
    setBusyId(it.id);
    setMsg(null);
    try {
      const r = await api.replyGatewayInbox(it.id, text);
      if (r.ok) {
        setMsg({ ok: true, text: t("gw.replied") });
        setReplyDraft((d) => ({ ...d, [it.id]: "" }));
        setReplyOpen((o) => ({ ...o, [it.id]: false }));
        await refreshInbox();
      } else {
        setMsg({ ok: false, text: r.error || t("gw.replyFailed") });
        if (r.error?.includes("过期")) await refresh();
      }
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || t("gw.replyFailed") });
    } finally {
      setBusyId(null);
    }
  };

  const doClearInbox = async () => {
    try {
      await api.clearGatewayInbox();
      setInbox([]);
    } catch (err) {
      logIgnored("gateway", err);
    }
  };

  const qrSecondsLeft = qr ? Math.max(0, Math.floor((QR_TTL_MS - (Date.now() - qr.startedAt)) / 1000)) : 0;

  const ilink = status?.channels?.ilink;
  const sessionExpired = ilink?.session_expired;

  const renderIlink = () => {
    if (!ilink) return null;
    if (!ilink.bound) {
      return (
        <div className="gw-hero">
          <span className="gw-hero-ic">
            <BrandLogo channel="ilink" size={28} />
            <span className="gw-official-tag">{t("gw.official")}</span>
          </span>
          <h3>{t("gw.wechat")}</h3>
          <p className="gw-hero-desc">
            {t("gw.ilinkDesc1")}<code>ilinkai.weixin.qq.com</code>{t("gw.ilinkDesc2")}
            <strong>{t("gw.ilinkDescStrong")}</strong>{t("gw.ilinkDesc3")}
          </p>
          <ul className="gw-hero-points">
            <li><Icon name="check" size={12} /> {t("gw.ilinkPoint1")}</li>
            <li><Icon name="check" size={12} /> {t("gw.ilinkPoint2")}</li>
            <li><Icon name="check" size={12} /> {t("gw.ilinkPoint3")}</li>
          </ul>
          <div className="gw-hero-extra">
            <a className="gw-docs" href={ilink.docs_url || ilink.bind_url} target="_blank" rel="noreferrer">
              <Icon name="externalLink" size={12} /> {t("gw.docs")}
            </a>
          </div>
          {qr && qr.status !== "expired" ? (
            <GatewayQrCard
              badge={<><Icon name="wechat" size={11} /> {t("gw.qrBadgeWechat")}</>}
              dataUri={qr.dataUri}
              alt={t("gw.qr.altWechat")}
              status={qr.status}
              statusText={qr.status === "confirmed"
                ? t("gw.qr.confirmed")
                : qr.status === "scaned"
                  ? t("gw.qr.scaned")
                  : t("gw.qr.wait")}
              ttlText={tf("gw.qr.ttl", { seconds: qrSecondsLeft })}
              onCancel={() => setQr(null)}
            />
          ) : (
            <button type="button" className="btn primary gw-btn-grad gw-hero-btn" disabled={busyId === "ilink"} onClick={doIlinkQr}>
              <Icon name="qrcode" size={16} />
              {busyId === "ilink" ? t("gw.qr.generating") : t("gw.qr.bindBtn")}
            </button>
          )}
        </div>
      );
    }
    // bound state
    return (
      <>
        <div className="gw-card bound ilink-bound">
          <div className="gw-card-head">
            <span className="gw-ic brand-ilink"><Icon name="wechat" size={16} /></span>
            <div className="gw-card-title">
              <strong>{t("gw.ilink.connected")}</strong>
              <div className="gw-card-desc">
                {t("gw.ilink.botId")} <code>{ilink.config?.bot_id || "—"}</code> · {t("gw.ilink.userId")} <code>{ilink.config?.user_id || "—"}</code>
              </div>
            </div>
            <div className="gw-badges">
              <span className={`gw-badge${status?.ilink_polling ? " ok" : ""}`}>
                {status?.ilink_polling ? t("gw.ilink.receiving") : t("gw.ilink.paused")}
              </span>
            </div>
          </div>
          {sessionExpired && (
            <div className="gw-session-err">
              <Icon name="alert" size={13} /> {t("gw.ilink.expired")}
            </div>
          )}
          <div className="gw-ops">
            <button type="button" className="chip" onClick={doIlinkQr}>
              <Icon name="qrcode" size={12} /> {t("gw.ilink.rebind")}
            </button>
            <button type="button" className="chip danger" disabled={busyId === "ilink"} onClick={() => doRemove(ilink)}>
              <Icon name="trash" size={12} /> {t("gw.unbind")}
            </button>
          </div>
        </div>

        {/* WeChat inbox */}
        <GatewayInbox
            chId="ilink"
            label={t("gw.inboxLabel")}
            items={inbox.filter((it) => !it.channel || it.channel === "ilink")}
            busyId={busyId}
            replyOpen={replyOpen}
            replyDraft={replyDraft}
            onClear={doClearInbox}
            onReply={doReply}
            onToggleReply={(id) => setReplyOpen((o) => ({ ...o, [id]: !o[id] }))}
            onDraftChange={(id, value) => setReplyDraft((d) => ({ ...d, [id]: value }))}
          />
      </>
    );
  };

  const renderPushChannel = (ch: GatewayChannelInfo) => {
    const isBusy = busyId === ch.id;
    const isDefault = status?.default === ch.id;
    const editing = showForm[ch.id];
    const docs = ch.docs_url || ch.bind_url;
    const isWecom = ch.id === "wecom";
    const isBot = !!ch.bot_flow; // wecom / feishu: bidirectional + inbox
    const chInbox = isBot ? inbox.filter((it) => (it.channel || "ilink") === ch.id) : [];

    return (
      <div key={ch.id} className={`gw-hero hero-${ch.id}`}>
        <span className="gw-hero-ic">
          <BrandLogo channel={ch.id as BrandChannel} size={28} />
          <span className="gw-official-tag">{t("gw.official")}</span>
        </span>
        <h3>{ch.label}</h3>
        <p className="gw-hero-desc">{ch.desc}</p>
        {ch.features && ch.features.length > 0 && (
          <ul className="gw-hero-points">
            {ch.features.map((f) => (
              <li key={f}><Icon name="check" size={12} /> {f}</li>
            ))}
          </ul>
        )}
        <div className="gw-hero-extra">
          <a className="gw-docs" href={docs} target="_blank" rel="noreferrer">
            <Icon name="externalLink" size={12} /> {t("gw.docsTutorial")}
          </a>
        </div>

        {!ch.bound ? (
          <>
            {isWecom ? (
              wecomQr && wecomQr.status !== "expired" ? (
                <GatewayQrCard
                  badge={<><Icon name="briefcase" size={11} /> {t("gw.qrBadgeWecom")}</>}
                  badgeClass="wecom"
                  dataUri={wecomQr.dataUri}
                  alt={t("gw.qr.altWecom")}
                  status={wecomQr.status}
                  statusText={wecomQr.status === "confirmed"
                    ? t("gw.wecom.creating")
                    : wecomQr.status === "scaned"
                      ? t("gw.wecom.scaned")
                      : t("gw.wecom.wait")}
                  ttlText={t("gw.wecom.ttl")}
                  onCancel={() => setWecomQr(null)}
                />
              ) : (
                <>
                  <button type="button" className="btn primary gw-btn-grad gw-wecom-scan-btn" disabled={busyId === "wecom"} onClick={doWecomScan}>
                    <Icon name="qrcode" size={15} /> {busyId === "wecom" ? t("gw.qr.generating") : t("gw.wecom.createBtn")}
                  </button>
                  <div className="gw-wecom-alt">
                    <span className="gw-wecom-alt-line" />
                    <span className="gw-wecom-alt-t">{t("gw.wecom.or")}</span>
                    <span className="gw-wecom-alt-line" />
                  </div>
                  <button type="button" className="btn" onClick={() => setWecomManual((v) => !v)}>
                    {wecomManual ? t("gw.wecom.collapse") : t("gw.wecom.manual")}
                  </button>
                  {wecomManual && (
                    <>
                      <div className="gw-form">
                        {ch.fields.map((f) => (
                          <div key={f.key} className="gw-field">
                            <label>{f.label}</label>
                            <input
                              type={f.secret ? "password" : "text"}
                              placeholder={f.placeholder}
                              value={form[ch.id]?.[f.key] || ""}
                              onChange={(e) => setField(ch.id, f.key, e.target.value)}
                            />
                          </div>
                        ))}
                      </div>
                      <div className="gw-ops">
                        <a className="btn" href={docs} target="_blank" rel="noreferrer">
                          <Icon name="externalLink" size={13} /> {t("gw.docsTutorial")}
                        </a>
                        <button type="button" className="btn primary" disabled={isBusy} onClick={() => doBind(ch)}>
                          {isBusy ? t("gw.bindInProgress") : t("gw.confirmBind")}
                        </button>
                      </div>
                    </>
                  )}
                </>
              )
            ) : !editing ? (
              <>
                <div className="gw-hero-cta">
                  {ch.create_url && (
                    <a className="btn primary gw-btn-grad" href={ch.create_url} target="_blank" rel="noreferrer">
                      <Icon name="externalLink" size={14} /> {t("gw.createEntry")}
                    </a>
                  )}
                  <button type="button" className="btn" onClick={() => setShowForm((s) => ({ ...s, [ch.id]: true }))}>
                    <Icon name="plus" size={14} /> {t("gw.bind")}
                  </button>
                </div>
                {ch.scan_note && (
                  <div className="gw-scan-note">
                    <Icon name="alert" size={12} /> {ch.scan_note}
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="gw-form">
                  {ch.fields.map((f) => (
                    <div key={f.key} className="gw-field">
                      <label>{f.label}</label>
                      <input
                        type={f.secret ? "password" : "text"}
                        placeholder={f.placeholder}
                        value={form[ch.id]?.[f.key] || ""}
                        onChange={(e) => setField(ch.id, f.key, e.target.value)}
                      />
                    </div>
                  ))}
                </div>
                <div className="gw-ops">
                  <a className="btn" href={docs} target="_blank" rel="noreferrer">
                    <Icon name="externalLink" size={13} /> {t("gw.docsTutorial")}
                  </a>
                  <button type="button" className="btn primary" disabled={isBusy} onClick={() => doBind(ch)}>
                    {isBusy ? t("gw.bindInProgress") : t("gw.confirmBind")}
                  </button>
                  <button type="button" className="btn" onClick={() => setShowForm((s) => ({ ...s, [ch.id]: false }))}>{t("gw.cancel")}</button>
                </div>
              </>
            )}
          </>
        ) : (
          <>
            {/* connected status card */}
            <div className="gw-card bound">
              <div className="gw-card-head">
                <span className={`gw-ic brand-${ch.id}`}><BrandLogo channel={ch.id as BrandChannel} size={18} /></span>
                <div className="gw-card-title">
                  <strong>{tf("gw.connected", { label: ch.label })}</strong>
                  <div className="gw-card-desc">
                    {isBot ? t("gw.botConnectedDesc") : t("gw.pushConnectedDesc")}
                  </div>
                </div>
                <div className="gw-badges">
                  <span className="gw-badge ok">{t("gw.badge.connected")}</span>
                  {ch.tested_ok && <span className="gw-badge">{t("gw.badge.verified")}</span>}
                  {isDefault && <span className="gw-badge def">{t("gw.badge.default")}</span>}
                </div>
              </div>
              <div className="gw-bound">
                <div className="gw-config">
                  {Object.entries(ch.config).map(([k, v]) => (
                    <span key={k} className="gw-config-chip">{k}: {v}</span>
                  ))}
                </div>
                <div className="gw-ops">
                  {!isDefault && (
                    <button type="button" className="chip" disabled={isBusy} onClick={() => doDefault(ch)}>{t("gw.setDefault")}</button>
                  )}
                  {!isBot && (
                    <button type="button" className="chip" disabled={isBusy} onClick={() => doTest(ch)}>
                      {isBusy ? <Icon name="spinner" size={12} className="spin" /> : <Icon name="zap" size={12} />}
                      {t("gw.testSend")}
                    </button>
                  )}
                  <button type="button" className="chip danger" disabled={isBusy} onClick={() => doRemove(ch)}>
                    <Icon name="trash" size={12} /> {t("gw.unbind")}
                  </button>
                </div>
              </div>
            </div>
            {/* bot channels: WeChat-style inbox */}
            {isBot && (
              <GatewayInbox
            chId={ch.id}
            label={tf("gw.inboxLabelOf", { label: ch.label })}
            items={chInbox}
            busyId={busyId}
            replyOpen={replyOpen}
            replyDraft={replyDraft}
            onClear={doClearInbox}
            onReply={doReply}
            onToggleReply={(id) => setReplyOpen((o) => ({ ...o, [id]: !o[id] }))}
            onDraftChange={(id, value) => setReplyDraft((d) => ({ ...d, [id]: value }))}
          />
            )}
          </>
        )}
      </div>
    );
  };

  const activeCh = status?.channels?.[active];

  // dynamic nav groups from backend channel metadata
  const navGroups: { name: string; ids: string[] }[] = [];
  if (status) {
    for (const id of CHANNEL_ORDER) {
      const ch = status.channels?.[id];
      if (!ch) continue;
      const g = ch.group || t("gw.group.push");
      const found = navGroups.find((x) => x.name === g);
      if (found) found.ids.push(id);
      else navGroups.push({ name: g, ids: [id] });
    }
  }

  return (
    <PanelShell
      className="gw-panel"
      leading={(
        <button type="button" className="iconbtn" onClick={onClose} title={t("gw.close")} aria-label={t("gw.close")}>
          <Icon name="x" />
        </button>
      )}
      icon="bell"
      title={t("gw.title")}
      subtitle={t("gw.subtitle")}
      extra={(
        <span className={`gw-head-pill${bound.length > 0 ? " on" : ""}`}>
          {tf("gw.connectedCount", { bound: bound.length, total: CHANNEL_ORDER.length })}
        </span>
      )}
      actions={bound.length > 0 && active !== "ilink" ? (
        <button type="button" className="btn primary gw-btn-grad" disabled={busyId !== null} onClick={doSend}>
          <Icon name="send" size={15} /> {t("gw.sendTest")}
        </button>
      ) : undefined}
    >
      <div className="gw-shell">
        {/* left nav */}
        <GatewayNav status={status} active={active} onActive={setActive} groups={navGroups} boundCount={bound.length} />

        {/* right detail */}
        <div className="gw-main">
          <div className="gw-main-intro">
            <div>
              <span className="gw-main-kicker">MESSAGE CONTROL PLANE</span>
              <h2>{t("gw.hero.title")}</h2>
              <p>{t("gw.hero.desc")}</p>
            </div>
            <button type="button" className="gw-refresh" onClick={() => { setLoading(true); refresh(); }} disabled={loading} title={t("gw.refreshTitle")}>
              <Icon name="refresh" size={14} className={loading ? "spin" : ""} /> {t("gw.refresh")}
            </button>
          </div>
          {msg && (
            <div className={`gw-msg${msg.ok ? " ok" : " err"}`} role="status">
              <Icon name={msg.ok ? "check" : "alert"} size={13} /> {msg.text}
            </div>
          )}

          {loading ? (
            <div className="muted auto-loading">{t("gw.loading")}</div>
          ) : active === "ilink" ? (
            renderIlink()
          ) : activeCh ? (
            renderPushChannel(activeCh)
          ) : (
            <div className="muted auto-loading">{t("gw.channelMissing")}</div>
          )}

          <GatewayLogs status={status} />
        </div>
      </div>
    </PanelShell>
  );
}
