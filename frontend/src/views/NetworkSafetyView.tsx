import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Clock,
  Download,
  FileCode2,
  Globe,
  Lock,
  Network,
  Plus,
  Power,
  Route,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Unlock,
} from "lucide-react";
import { api } from "../api/client";
import type {
  BackupCapabilities,
  BackupResult,
  DhcpConfig,
  DmzConfig,
  DnsConfig,
  IdleRebootJob,
  ParentalControlRule,
  PortForwardRule,
  RouterStatus,
  WanSummary,
  WriteResult,
} from "../types/api";
import { ConfirmWriteDialog } from "../components/ConfirmWriteDialog";
import { ModalDialog } from "../components/ModalDialog";
import { StatusPill } from "../components/StatusPill";
import { CardSkeleton } from "../components/Skeleton";
import { formatBytes, formatLeaseRemaining } from "../utils/format";

interface NetworkSafetyViewProps {
  routers: RouterStatus[];
  onUpdated?: () => Promise<void>;
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

interface PendingNetworkWrite {
  title: string;
  subtitle: string;
  targetLabel: string;
  moduleName: string;
  actionLabel: string;
  dangerTone?: boolean;
  previewFn: () => Promise<WriteResult>;
  applyFn: () => Promise<WriteResult>;
  isBackup?: boolean;
}

function extractBackupResult(result: WriteResult): BackupResult | null {
  const raw = result.after as Record<string, unknown> | undefined;
  if (!raw || typeof raw.download_url !== "string") return null;
  return {
    backup_id: String(raw.backup_id ?? ""),
    router_id: String(raw.router_id ?? result.router_id ?? ""),
    filename: String(raw.filename ?? "router-backup.bin"),
    size_bytes: Number(raw.size_bytes ?? 0),
    download_url: raw.download_url,
    decrypted_xml_available: Boolean(raw.decrypted_xml_available),
    xml_preview: typeof raw.xml_preview === "string" ? raw.xml_preview : null,
  };
}

export function NetworkSafetyView({
  routers,
  onUpdated,
}: NetworkSafetyViewProps) {
  const primaryRouter =
    routers.find((r) => r.role === "primary_ont") ?? routers[0];
  const secondaryRouter =
    routers.find((r) => r.role === "secondary_ap") ?? routers[1];

  const [selectedRouterId, setSelectedRouterId] = useState<string>("");
  const activeRouterId = selectedRouterId || primaryRouter?.router_id || "";
  const activeRouter =
    routers.find((r) => r.router_id === activeRouterId) ?? primaryRouter;

  const [dhcps, setDhcps] = useState<Record<string, DhcpConfig>>({});
  const [wans, setWans] = useState<Record<string, WanSummary>>({});
  const [backupCaps, setBackupCaps] = useState<BackupCapabilities | null>(null);
  const [portForwards, setPortForwards] = useState<PortForwardRule[]>([]);
  const [dmz, setDmz] = useState<DmzConfig | null>(null);
  const [dns, setDns] = useState<DnsConfig | null>(null);
  const [parentalRules, setParentalRules] = useState<ParentalControlRule[]>([]);
  const [loading, setLoading] = useState(true);

  // DMZ form state
  const [dmzEnabled, setDmzEnabled] = useState(false);
  const [dmzIp, setDmzIp] = useState("");

  // DNS form state
  const [dnsPrimary, setDnsPrimary] = useState("");
  const [dnsSecondary, setDnsSecondary] = useState("");
  const [dnsDomain, setDnsDomain] = useState("");

  // DHCP Pool & DNS form state
  const [dhcpStartIp, setDhcpStartIp] = useState("");
  const [dhcpEndIp, setDhcpEndIp] = useState("");
  const [dhcpLeaseSec, setDhcpLeaseSec] = useState("86400");
  const [dhcpDnsServers, setDhcpDnsServers] = useState("");
  const [dhcpAllowOverlap, setDhcpAllowOverlap] = useState(false);

  // Add Static Lease dialog state
  const [staticModalOpen, setStaticModalOpen] = useState(false);
  const [staticMac, setStaticMac] = useState("");
  const [staticIp, setStaticIp] = useState("");
  const [staticHostname, setStaticHostname] = useState("");

  // Add Port Forward dialog state
  const [pfModalOpen, setPfModalOpen] = useState(false);
  const [pfName, setPfName] = useState("");
  const [pfProtocol, setPfProtocol] = useState<"TCP" | "UDP" | "TCP_UDP">("TCP");
  const [pfExtPort, setPfExtPort] = useState("8080");
  const [pfIntIp, setPfIntIp] = useState("192.168.1.50");
  const [pfIntPort, setPfIntPort] = useState("8080");
  const [pfEnabled, setPfEnabled] = useState(true);

  // Add Parental Control dialog state
  const [pcModalOpen, setPcModalOpen] = useState(false);
  const [pcName, setPcName] = useState("");
  const [pcMac, setPcMac] = useState("");
  const [pcSchedule, setPcSchedule] = useState("22:00-07:00");
  const [pcDays, setPcDays] = useState<string[]>([...WEEKDAYS]);
  const [pcEnabled, setPcEnabled] = useState(true);

  // Backup state
  const [backupRouterId, setBackupRouterId] = useState<string>("");
  const effectiveBackupRouterId =
    backupRouterId || primaryRouter?.router_id || routers[0]?.router_id || "";
  const [decryptXml, setDecryptXml] = useState(true);
  const [latestBackup, setLatestBackup] = useState<BackupResult | null>(null);
  const [xmlPreviewModal, setXmlPreviewModal] = useState<{
    filename: string;
    xml: string;
  } | null>(null);

  // Smart Idle Reboot state
  const [idleJobs, setIdleJobs] = useState<IdleRebootJob[]>([]);
  const [idleThresholdKbps, setIdleThresholdKbps] = useState("100");
  const [idleSustainSeconds, setIdleSustainSeconds] = useState("60");
  const [idleMaxWaitMinutes, setIdleMaxWaitMinutes] = useState("60");
  const [idleRouterId, setIdleRouterId] = useState("");
  const effectiveIdleRouterId =
    idleRouterId || routers[0]?.router_id || "";

  // Guarded ConfirmWriteDialog state
  const [pendingWrite, setPendingWrite] =
    useState<PendingNetworkWrite | null>(null);

  const loadBaseData = useCallback(async () => {
    if (routers.length === 0) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [dhcpRes, wanRes, backupRes, idleRes] = await Promise.all([
        Promise.allSettled(routers.map((r) => api.getDhcpConfig(r.router_id))),
        Promise.allSettled(routers.map((r) => api.getWanSummary(r.router_id))),
        api.getBackupCapabilities().catch(() => null),
        api.getIdleReboots().catch(() => [] as IdleRebootJob[]),
      ]);

      const nextDhcp: Record<string, DhcpConfig> = {};
      dhcpRes.forEach((res, idx) => {
        if (res.status === "fulfilled") {
          nextDhcp[routers[idx].router_id] = res.value;
        }
      });

      const nextWan: Record<string, WanSummary> = {};
      wanRes.forEach((res, idx) => {
        if (res.status === "fulfilled") {
          nextWan[routers[idx].router_id] = res.value;
        }
      });

      setDhcps(nextDhcp);
      setWans(nextWan);
      setBackupCaps(backupRes);
      setIdleJobs(idleRes);
    } finally {
      setLoading(false);
    }
  }, [routers]);

  const loadRouterAdminModules = useCallback(async (routerId: string) => {
    if (!routerId) return;
    const [pfRes, dmzRes, dnsRes, pcRes] = await Promise.allSettled([
      api.getPortForwards(routerId),
      api.getDmz(routerId),
      api.getDns(routerId),
      api.getParentalControls(routerId),
    ]);

    if (pfRes.status === "fulfilled") {
      setPortForwards(pfRes.value);
    } else {
      setPortForwards([]);
    }

    if (dmzRes.status === "fulfilled") {
      setDmz(dmzRes.value);
      setDmzEnabled(dmzRes.value.enabled);
      setDmzIp(dmzRes.value.internal_ip ?? "");
    } else {
      setDmz(null);
    }

    if (dnsRes.status === "fulfilled") {
      setDns(dnsRes.value);
      setDnsPrimary(dnsRes.value.dns_servers[0] ?? "");
      setDnsSecondary(dnsRes.value.dns_servers[1] ?? "");
      setDnsDomain(dnsRes.value.domain_name ?? "");
    } else {
      setDns(null);
    }

    if (pcRes.status === "fulfilled") {
      setParentalRules(pcRes.value);
    } else {
      setParentalRules([]);
    }
  }, []);

  useEffect(() => {
    void loadBaseData();
  }, [loadBaseData]);

  useEffect(() => {
    if (activeRouterId) {
      void loadRouterAdminModules(activeRouterId);
    }
  }, [activeRouterId, loadRouterAdminModules]);

  const refreshAll = useCallback(async () => {
    await loadBaseData();
    if (activeRouterId) {
      await loadRouterAdminModules(activeRouterId);
    }
    await onUpdated?.();
  }, [activeRouterId, loadBaseData, loadRouterAdminModules, onUpdated]);

  const activeDhcp = activeRouterId ? dhcps[activeRouterId] : undefined;
  const secondaryDhcp = secondaryRouter
    ? dhcps[secondaryRouter.router_id]
    : undefined;
  const primaryWan = primaryRouter ? wans[primaryRouter.router_id] : undefined;

  const hasActiveDhcp = Boolean(activeDhcp);
  const activeDhcpStartIp = activeDhcp?.start_ip ?? "";
  const activeDhcpEndIp = activeDhcp?.end_ip ?? "";
  const activeDhcpLeaseSec =
    activeDhcp?.lease_time_seconds != null
      ? String(activeDhcp.lease_time_seconds)
      : "86400";
  const activeDhcpDnsStr = (activeDhcp?.dns_servers ?? []).join(", ");

  useEffect(() => {
    if (!hasActiveDhcp) return;
    setDhcpStartIp(activeDhcpStartIp);
    setDhcpEndIp(activeDhcpEndIp);
    setDhcpLeaseSec(activeDhcpLeaseSec);
    setDhcpDnsServers(activeDhcpDnsStr);
    setDhcpAllowOverlap(false);
  }, [
    activeRouterId,
    hasActiveDhcp,
    activeDhcpStartIp,
    activeDhcpEndIp,
    activeDhcpLeaseSec,
    activeDhcpDnsStr,
  ]);

  if (loading && Object.keys(dhcps).length === 0) {
    return (
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <CardSkeleton />
        <CardSkeleton />
      </div>
    );
  }

  const chipStyle = (active: boolean) => ({
    backgroundColor: active ? "var(--accent-primary)" : "var(--bg-surface-subtle)",
    color: active ? "var(--accent-primary-ink)" : "var(--text-secondary)",
    border: active
      ? "1px solid var(--accent-primary)"
      : "1px solid var(--border-hairline)",
  });

  const routerLabelFor = (r?: RouterStatus) =>
    r ? `${r.name} (${r.model})` : "Router";

  // Handlers launching ConfirmWriteDialog
  const handleSubmitStaticLease = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId || !staticMac.trim() || !staticIp.trim()) return;
    const mac = staticMac.trim();
    const ip = staticIp.trim();
    const hostname = staticHostname.trim();
    setStaticModalOpen(false);
    setPendingWrite({
      title: "Add Static DHCP Reservation",
      subtitle: `${mac} → ${ip}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "dhcp",
      actionLabel: "Confirm & Reserve IP",
      previewFn: () =>
        api.setStaticLease(activeRouterId, {
          mac,
          ip,
          hostname,
          action: "add",
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setStaticLease(activeRouterId, {
          mac,
          ip,
          hostname,
          action: "add",
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleDeleteStaticLease = (mac: string, ip: string, hostname: string) => {
    if (!activeRouterId) return;
    setPendingWrite({
      title: "Delete Static DHCP Reservation",
      subtitle: `${mac} (${ip})`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "dhcp",
      actionLabel: "Confirm & Delete",
      dangerTone: true,
      previewFn: () =>
        api.setStaticLease(activeRouterId, {
          mac,
          ip,
          hostname,
          action: "delete",
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setStaticLease(activeRouterId, {
          mac,
          ip,
          hostname,
          action: "delete",
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleSubmitPortForward = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId || !pfName.trim() || !pfIntIp.trim()) return;
    const payloadBase = {
      name: pfName.trim(),
      protocol: pfProtocol,
      external_port: Number(pfExtPort),
      internal_ip: pfIntIp.trim(),
      internal_port: Number(pfIntPort),
      enabled: pfEnabled,
      action: "add" as const,
    };
    setPfModalOpen(false);
    setPendingWrite({
      title: `Add Port Forward (${payloadBase.name})`,
      subtitle: `${payloadBase.protocol} :${payloadBase.external_port} → ${payloadBase.internal_ip}:${payloadBase.internal_port}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "port_forwards",
      actionLabel: "Confirm & Add Rule",
      previewFn: () =>
        api.setPortForward(activeRouterId, {
          ...payloadBase,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setPortForward(activeRouterId, {
          ...payloadBase,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleDeletePortForward = (rule: PortForwardRule) => {
    if (!activeRouterId) return;
    const payloadBase = {
      name: rule.name,
      protocol: rule.protocol,
      external_port: rule.external_port,
      internal_ip: rule.internal_ip,
      internal_port: rule.internal_port,
      enabled: rule.enabled,
      action: "delete" as const,
    };
    setPendingWrite({
      title: `Delete Port Forward (${rule.name})`,
      subtitle: `${rule.protocol} :${rule.external_port} → ${rule.internal_ip}:${rule.internal_port}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "port_forwards",
      actionLabel: "Confirm & Delete Rule",
      dangerTone: true,
      previewFn: () =>
        api.setPortForward(activeRouterId, {
          ...payloadBase,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setPortForward(activeRouterId, {
          ...payloadBase,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleSubmitDmz = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId) return;
    const trimmedIp = dmzIp.trim() || null;
    setPendingWrite({
      title: dmzEnabled ? "Enable DMZ Host" : "Disable DMZ Host",
      subtitle: dmzEnabled
        ? `Forward unsolicited WAN traffic to ${trimmedIp || "unset"}`
        : "Disable DMZ host forwarding",
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "dmz",
      actionLabel: "Confirm & Apply DMZ",
      dangerTone: dmzEnabled,
      previewFn: () =>
        api.setDmz(activeRouterId, {
          enabled: dmzEnabled,
          internal_ip: trimmedIp,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setDmz(activeRouterId, {
          enabled: dmzEnabled,
          internal_ip: trimmedIp,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleSubmitDns = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId) return;
    const servers = [dnsPrimary.trim(), dnsSecondary.trim()].filter(Boolean);
    const domain = dnsDomain.trim() || null;
    setPendingWrite({
      title: "Update LAN DNS Settings",
      subtitle: `Servers: ${servers.join(", ") || "None"}${domain ? ` · Domain: ${domain}` : ""}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "dns",
      actionLabel: "Confirm & Apply DNS",
      previewFn: () =>
        api.setDns(activeRouterId, {
          dns_servers: servers,
          domain_name: domain,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setDns(activeRouterId, {
          dns_servers: servers,
          domain_name: domain,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleSubmitDhcpPool = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId) return;
    const parsedLease = Number.parseInt(dhcpLeaseSec.trim(), 10);
    const servers = dhcpDnsServers
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const basePayload = {
      start_ip: dhcpStartIp.trim() || null,
      end_ip: dhcpEndIp.trim() || null,
      lease_time_seconds: Number.isFinite(parsedLease) ? parsedLease : null,
      dns_servers: dhcpDnsServers.trim() ? servers : null,
      allow_peer_ip_overlap: dhcpAllowOverlap,
    };
    setPendingWrite({
      title: "Update DHCP Pool & LAN DNS",
      subtitle: `Pool ${basePayload.start_ip ?? "—"}–${basePayload.end_ip ?? "—"} · Lease ${basePayload.lease_time_seconds ?? "—"}s`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "dhcp",
      actionLabel: "Confirm & Apply DHCP Pool",
      previewFn: () =>
        api.updateDhcpConfig(activeRouterId, {
          ...basePayload,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.updateDhcpConfig(activeRouterId, {
          ...basePayload,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleSubmitParentalControl = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRouterId || !pcName.trim() || !pcMac.trim()) return;
    const payloadBase = {
      name: pcName.trim(),
      mac: pcMac.trim(),
      enabled: pcEnabled,
      schedule: pcSchedule.trim() || "00:00-23:59",
      days: pcDays,
      action: "add" as const,
    };
    setPcModalOpen(false);
    setPendingWrite({
      title: `Add Parental Control (${payloadBase.name})`,
      subtitle: `${payloadBase.mac} · ${payloadBase.schedule}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "parental_controls",
      actionLabel: "Confirm & Add Rule",
      previewFn: () =>
        api.setParentalControl(activeRouterId, {
          ...payloadBase,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setParentalControl(activeRouterId, {
          ...payloadBase,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleDeleteParentalControl = (rule: ParentalControlRule) => {
    if (!activeRouterId) return;
    const payloadBase = {
      name: rule.name,
      mac: rule.mac,
      enabled: rule.enabled,
      schedule: rule.schedule,
      days: rule.days,
      action: "delete" as const,
    };
    setPendingWrite({
      title: `Delete Parental Control (${rule.name})`,
      subtitle: `${rule.mac} · ${rule.schedule}`,
      targetLabel: routerLabelFor(activeRouter),
      moduleName: "parental_controls",
      actionLabel: "Confirm & Delete Rule",
      dangerTone: true,
      previewFn: () =>
        api.setParentalControl(activeRouterId, {
          ...payloadBase,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.setParentalControl(activeRouterId, {
          ...payloadBase,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleRebootSingle = (router: RouterStatus) => {
    setPendingWrite({
      title: `Reboot ${router.name}`,
      subtitle: `${router.model} (${router.router_id}) · Temporarily interrupts connected clients`,
      targetLabel: `${router.name} (${router.model})`,
      moduleName: "reboot",
      actionLabel: `Confirm Reboot ${router.model}`,
      dangerTone: true,
      previewFn: () =>
        api.rebootRouter(router.router_id, {
          router_id: router.router_id,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.rebootRouter(router.router_id, {
          router_id: router.router_id,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleRebootBoth = () => {
    setPendingWrite({
      title: "Reboot Both Routers",
      subtitle: "Restarts all enabled router nodes sequentially",
      targetLabel: "Both Routers (All Nodes)",
      moduleName: "reboot",
      actionLabel: "Confirm Reboot Both",
      dangerTone: true,
      previewFn: () =>
        api.rebootAllRouters({
          router_id: null,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.rebootAllRouters({
          router_id: null,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleScheduleIdleReboot = (e: React.FormEvent) => {
    e.preventDefault();
    if (!effectiveIdleRouterId) return;
    const r = routers.find((x) => x.router_id === effectiveIdleRouterId);
    const threshold = Number(idleThresholdKbps) || 100;
    const sustain = Number(idleSustainSeconds) || 60;
    const maxWait = Number(idleMaxWaitMinutes) || 60;
    setPendingWrite({
      title: "Schedule Smart Idle Reboot",
      subtitle: `${routerLabelFor(r)} · Wait for traffic < ${threshold} KB/s for ${sustain}s`,
      targetLabel: routerLabelFor(r),
      moduleName: "reboot",
      actionLabel: "Confirm & Schedule Idle Reboot",
      dangerTone: true,
      previewFn: () =>
        api.scheduleIdleReboot(effectiveIdleRouterId, {
          threshold_kbps: threshold,
          sustain_seconds: sustain,
          max_wait_minutes: maxWait,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.scheduleIdleReboot(effectiveIdleRouterId, {
          threshold_kbps: threshold,
          sustain_seconds: sustain,
          max_wait_minutes: maxWait,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleCancelIdleReboot = async (routerId: string) => {
    await api.cancelIdleReboot(routerId);
    const next = await api.getIdleReboots().catch(() => [] as IdleRebootJob[]);
    setIdleJobs(next);
  };

  const handleTriggerBackup = () => {
    if (!effectiveBackupRouterId) return;
    const r = routers.find((x) => x.router_id === effectiveBackupRouterId);
    setPendingWrite({
      title: "Download Router Config Backup",
      subtitle: `${routerLabelFor(r)}${decryptXml ? " · With zcu XML preview" : " · Raw .bin archive"}`,
      targetLabel: routerLabelFor(r),
      moduleName: "backup",
      actionLabel: "Confirm & Capture Backup",
      isBackup: true,
      previewFn: () =>
        api.backupConfig(effectiveBackupRouterId, {
          decrypt_xml: decryptXml,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.backupConfig(effectiveBackupRouterId, {
          decrypt_xml: decryptXml,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const togglePcDay = (day: string) => {
    setPcDays((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day],
    );
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Top Grid: Secondary AP DHCP status + Reboot & Config Backup + Protected Danger Zone */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Secondary AP DHCP Card */}
        <section
          className="rounded-xl p-5 flex flex-col gap-3"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              className="text-sm font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Secondary AP DHCP Guard
            </h2>
            {secondaryDhcp ? (
              secondaryDhcp.enabled ? (
                <StatusPill
                  tone="warn"
                  icon={<AlertTriangle className="w-3 h-3" aria-hidden="true" />}
                >
                  DHCP Enabled
                </StatusPill>
              ) : (
                <StatusPill
                  tone="ok"
                  icon={<CheckCircle2 className="w-3 h-3" aria-hidden="true" />}
                >
                  DHCP Disabled
                </StatusPill>
              )
            ) : (
              <StatusPill tone="neutral">Unavailable</StatusPill>
            )}
          </div>

          <p
            className="text-xs m-0 leading-relaxed"
            style={{ color: "var(--text-muted)" }}
          >
            {secondaryRouter
              ? `${secondaryRouter.name} (${secondaryRouter.model}) acts as a bridged AP. Its DHCP server must remain disabled to prevent split-subnet IP conflicts.`
              : "Secondary AP node not configured."}
          </p>

          {secondaryDhcp && (
            <div
              className="mt-auto pt-3 border-t text-xs font-mono-tabular flex justify-between"
              style={{
                borderColor: "var(--border-hairline)",
                color: "var(--text-secondary)",
              }}
            >
              <span>Active Leases</span>
              <strong>{secondaryDhcp.leases.length}</strong>
            </div>
          )}
        </section>

        {/* Reboot & Config Backup Card */}
        <section
          className="rounded-xl p-5 flex flex-col gap-3"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              className="text-sm font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Reboot &amp; Config Backup
            </h2>
            <Archive
              className="w-4 h-4"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {routers[0] && (
              <button
                type="button"
                onClick={() => handleRebootSingle(routers[0])}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                <Power className="w-3 h-3" aria-hidden="true" />
                <span>Reboot Router 1</span>
              </button>
            )}
            {routers[1] && (
              <button
                type="button"
                onClick={() => handleRebootSingle(routers[1])}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                <Power className="w-3 h-3" aria-hidden="true" />
                <span>Reboot Router 2</span>
              </button>
            )}
            {routers.length > 0 && (
              <button
                type="button"
                onClick={handleRebootBoth}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                style={{
                  backgroundColor: "var(--status-err-bg)",
                  color: "var(--status-err-text)",
                  border: "1px solid var(--status-err-border)",
                }}
              >
                <Power className="w-3 h-3" aria-hidden="true" />
                <span>Reboot Both</span>
              </button>
            )}
          </div>

          {/* Smart Idle Reboot Controls */}
          <form
            onSubmit={handleScheduleIdleReboot}
            className="pt-3 border-t flex flex-col gap-2 text-xs"
            style={{ borderColor: "var(--border-hairline)" }}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold inline-flex items-center gap-1" style={{ color: "var(--text-secondary)" }}>
                <Clock className="w-3.5 h-3.5" aria-hidden="true" />
                Smart Idle Reboot
              </span>
              <select
                value={effectiveIdleRouterId}
                onChange={(e) => setIdleRouterId(e.target.value)}
                aria-label="Select router for idle reboot"
                className="rounded-lg px-2 py-1 text-xs font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                {routers.map((r) => (
                  <option key={r.router_id} value={r.router_id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <label className="flex flex-col gap-0.5 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>Max KB/s</span>
                <input
                  type="number"
                  min={1}
                  value={idleThresholdKbps}
                  onChange={(e) => setIdleThresholdKbps(e.target.value)}
                  className="rounded px-2 py-1 text-xs font-mono-tabular"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-primary)",
                    border: "1px solid var(--border-hairline)",
                  }}
                />
              </label>
              <label className="flex flex-col gap-0.5 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>Sustain (s)</span>
                <input
                  type="number"
                  min={5}
                  value={idleSustainSeconds}
                  onChange={(e) => setIdleSustainSeconds(e.target.value)}
                  className="rounded px-2 py-1 text-xs font-mono-tabular"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-primary)",
                    border: "1px solid var(--border-hairline)",
                  }}
                />
              </label>
              <label className="flex flex-col gap-0.5 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>Timeout (m)</span>
                <input
                  type="number"
                  min={1}
                  value={idleMaxWaitMinutes}
                  onChange={(e) => setIdleMaxWaitMinutes(e.target.value)}
                  className="rounded px-2 py-1 text-xs font-mono-tabular"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-primary)",
                    border: "1px solid var(--border-hairline)",
                  }}
                />
              </label>
            </div>

            <button
              type="submit"
              disabled={!effectiveIdleRouterId}
              className="rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50 text-left inline-flex items-center justify-center gap-1.5"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--accent-text)",
                border: "1px solid var(--accent-soft-border)",
              }}
            >
              <Clock className="w-3 h-3" aria-hidden="true" />
              <span>Schedule Smart Idle Reboot</span>
            </button>

            {idleJobs
              .filter((j) => j.status === "waiting" || j.status === "rebooting")
              .map((job) => (
                <div
                  key={job.router_id}
                  className="rounded-lg px-2.5 py-2 flex items-center justify-between gap-2 text-[11px] font-mono-tabular"
                  style={{
                    backgroundColor: "var(--status-warn-bg)",
                    border: "1px solid var(--status-warn-border)",
                    color: "var(--status-warn-text)",
                  }}
                >
                  <span>
                    {job.router_id}: {job.status} ·{" "}
                    {job.current_kbps != null ? `${job.current_kbps} KB/s` : "—"} (
                    {job.idle_elapsed_seconds}/{job.sustain_seconds}s)
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCancelIdleReboot(job.router_id)}
                    className="rounded px-2 py-0.5 text-[11px] font-semibold cursor-pointer"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    Cancel
                  </button>
                </div>
              ))}
          </form>

          <div
            className="pt-3 border-t flex flex-col gap-2.5 text-xs"
            style={{ borderColor: "var(--border-hairline)" }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-2">
                <span style={{ color: "var(--text-muted)" }}>Backup node</span>
                <select
                  value={effectiveBackupRouterId}
                  onChange={(e) => setBackupRouterId(e.target.value)}
                  className="rounded-lg px-2 py-1 text-xs font-mono-tabular"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-primary)",
                    border: "1px solid var(--border-hairline)",
                  }}
                >
                  {routers.map((r) => (
                    <option key={r.router_id} value={r.router_id}>
                      {r.name} ({r.model})
                    </option>
                  ))}
                </select>
              </label>

              <StatusPill tone={backupCaps?.zcu_available ? "ok" : "neutral"} mono>
                zcu: {backupCaps?.zcu_available ? "Ready" : "Raw .bin"}
              </StatusPill>
            </div>

            {backupCaps && !backupCaps.raw_download_supported && (
              <p
                className="text-[11px] m-0 rounded-lg px-2.5 py-1.5 leading-relaxed"
                style={{
                  backgroundColor: "var(--status-warn-bg)",
                  color: "var(--status-warn-text)",
                  border: "1px solid var(--status-warn-border)",
                }}
              >
                Firmware config archive download is disabled on this node (<code>defCfgMgr</code> returns 404). Configuration Snapshots remain available.
              </p>
            )}

            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={decryptXml}
                onChange={(e) => setDecryptXml(e.target.checked)}
                className="w-3.5 h-3.5"
              />
              <span style={{ color: "var(--text-secondary)" }}>
                Attempt XML decryption (<code className="font-mono-tabular">decrypt_xml</code>)
              </span>
            </label>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleTriggerBackup}
                disabled={!effectiveBackupRouterId}
                className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                <Download className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Download Config Backup</span>
              </button>

              {latestBackup && (
                <>
                  <a
                    href={latestBackup.download_url}
                    download={latestBackup.filename}
                    className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium no-underline"
                    style={{
                      backgroundColor: "var(--bg-surface-subtle)",
                      color: "var(--accent-text)",
                      border: "1px solid var(--accent-soft-border)",
                    }}
                  >
                    <Download className="w-3 h-3" aria-hidden="true" />
                    <span>{latestBackup.filename}</span>
                  </a>
                  {latestBackup.decrypted_xml_available &&
                    latestBackup.xml_preview && (
                      <button
                        type="button"
                        onClick={() =>
                          setXmlPreviewModal({
                            filename: latestBackup.filename,
                            xml: latestBackup.xml_preview!,
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                        style={{
                          backgroundColor: "var(--bg-surface-subtle)",
                          color: "var(--text-primary)",
                          border: "1px solid var(--border-hairline)",
                        }}
                      >
                        <FileCode2 className="w-3 h-3" aria-hidden="true" />
                        <span>Preview XML</span>
                      </button>
                    )}
                </>
              )}
            </div>
          </div>
        </section>

        {/* Protected Danger Zone (Strictly Read-Only) */}
        <section
          className="rounded-xl p-5 flex flex-col gap-3"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--status-warn-border)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              className="text-sm font-semibold m-0 flex items-center gap-1.5"
              style={{ color: "var(--text-primary)" }}
            >
              <ShieldAlert
                className="w-4 h-4"
                style={{ color: "var(--status-warn-text)" }}
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Protected Danger Zone</span>
            </h2>
            {primaryWan?.danger_zone_unlocked ? (
              <StatusPill
                tone="warn"
                icon={<Unlock className="w-3 h-3" aria-hidden="true" />}
              >
                Unlocked
              </StatusPill>
            ) : (
              <StatusPill
                tone="ok"
                icon={<Lock className="w-3 h-3" aria-hidden="true" />}
              >
                Read-Only Locked
              </StatusPill>
            )}
          </div>

          <p
            className="text-xs m-0 leading-relaxed"
            style={{ color: "var(--text-muted)" }}
          >
            WAN, GPON/PLOAM, VLAN, and TR-069 edits are blocked by default to protect fiber provisioning unless manually enabled in{" "}
            <code className="font-mono-tabular">data/config.yaml</code>.
          </p>

          {primaryWan && (
            <dl
              className="mt-1 pt-3 border-t grid grid-cols-2 gap-x-3 gap-y-2 m-0 text-xs font-mono-tabular"
              style={{ borderColor: "var(--border-hairline)" }}
            >
              <div>
                <dt style={{ color: "var(--text-muted)" }}>WAN IP</dt>
                <dd
                  className="m-0 font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {primaryWan.wan_ip || "—"}
                </dd>
              </div>
              <div>
                <dt style={{ color: "var(--text-muted)" }}>Gateway</dt>
                <dd
                  className="m-0 font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {primaryWan.gateway || "—"}
                </dd>
              </div>
              <div>
                <dt style={{ color: "var(--text-muted)" }}>VLAN ID</dt>
                <dd
                  className="m-0 font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {primaryWan.vlan_id ?? "—"}
                </dd>
              </div>
              <div>
                <dt style={{ color: "var(--text-muted)" }}>TR-069</dt>
                <dd
                  className="m-0 font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {primaryWan.tr069_enabled === null
                    ? "—"
                    : primaryWan.tr069_enabled
                      ? "Enabled"
                      : "Disabled"}
                </dd>
              </div>
            </dl>
          )}
        </section>
      </div>

      {/* Target Router Selector for Admin Controls */}
      {routers.length > 0 && (
        <div
          className="rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>
              Managed Router Scope:
            </span>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Select router to configure">
              {routers.map((r) => (
                <button
                  key={r.router_id}
                  type="button"
                  onClick={() => setSelectedRouterId(r.router_id)}
                  className="rounded-full px-3 py-1 font-medium cursor-pointer"
                  style={chipStyle(activeRouterId === r.router_id)}
                >
                  {r.name} ({r.model})
                </button>
              ))}
            </div>
          </div>
          <StatusPill tone="accent" icon={<ShieldCheck className="w-3 h-3" aria-hidden="true" />}>
            All writes previewed via Dry-Run
          </StatusPill>
        </div>
      )}

      {/* DHCP Leases & Static Reservations */}
      <section className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Network
              className="w-4 h-4"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <h2
              className="text-base font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              DHCP Leases &amp; Static Reservations
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs font-mono-tabular">
            {activeDhcp?.encrypted && (
              <StatusPill tone="warn" mono>
                Encrypted ({activeDhcp.encrypted_fields?.join(", ") || "fields"})
              </StatusPill>
            )}
            {activeDhcp && (
              <StatusPill tone="neutral" mono>
                Pool: {activeDhcp.start_ip || "—"} – {activeDhcp.end_ip || "—"}
              </StatusPill>
            )}
            <button
              type="button"
              onClick={() => {
                setStaticMac("");
                setStaticIp("");
                setStaticHostname("");
                setStaticModalOpen(true);
              }}
              className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              <Plus className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Add Static Reservation</span>
            </button>
          </div>
        </div>

        {/* Guarded DHCP Pool & LAN DNS Form */}
        {activeDhcp && (
          <form
            onSubmit={handleSubmitDhcpPool}
            className="rounded-xl p-4 grid grid-cols-1 md:grid-cols-5 gap-3 items-end text-xs"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              boxShadow: "var(--shadow-card)",
            }}
          >
            <div>
              <label
                htmlFor="dhcp-start-ip"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Pool Start IP
              </label>
              <input
                id="dhcp-start-ip"
                type="text"
                value={dhcpStartIp}
                onChange={(e) => setDhcpStartIp(e.target.value)}
                placeholder="192.168.1.10"
                className="w-full rounded-lg px-2.5 py-1.5 font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="dhcp-end-ip"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Pool End IP
              </label>
              <input
                id="dhcp-end-ip"
                type="text"
                value={dhcpEndIp}
                onChange={(e) => setDhcpEndIp(e.target.value)}
                placeholder="192.168.1.254"
                className="w-full rounded-lg px-2.5 py-1.5 font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="dhcp-lease-sec"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Lease Time (sec)
              </label>
              <input
                id="dhcp-lease-sec"
                type="number"
                min={60}
                value={dhcpLeaseSec}
                onChange={(e) => setDhcpLeaseSec(e.target.value)}
                className="w-full rounded-lg px-2.5 py-1.5 font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="dhcp-dns-list"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                DHCP LAN DNS
              </label>
              <input
                id="dhcp-dns-list"
                type="text"
                value={dhcpDnsServers}
                onChange={(e) => setDhcpDnsServers(e.target.value)}
                placeholder="1.1.1.1, 8.8.8.8"
                className="w-full rounded-lg px-2.5 py-1.5 font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div className="flex flex-col gap-2">
              <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                <input
                  type="checkbox"
                  checked={dhcpAllowOverlap}
                  onChange={(e) => setDhcpAllowOverlap(e.target.checked)}
                  className="w-3.5 h-3.5"
                />
                <span style={{ color: "var(--text-muted)" }}>
                  Allow peer router IP overlap
                </span>
              </label>
              <button
                type="submit"
                className="rounded-lg px-3 py-1.5 font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                Update DHCP Pool
              </button>
            </div>
          </form>
        )}

        {!activeDhcp || activeDhcp.leases.length === 0 ? (
          <div
            className="rounded-xl p-8 text-center text-xs"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-muted)",
            }}
          >
            No DHCP leases returned from {activeRouter?.name ?? "router"}.
          </div>
        ) : (
          <div
            tabIndex={0}
            role="region"
            aria-labelledby="dhcp-leases-caption"
            className="table-wrapper"
          >
            <table className="text-xs">
              <caption
                id="dhcp-leases-caption"
                className="text-left px-4 py-2.5 text-xs font-medium border-b"
                style={{
                  color: "var(--text-muted)",
                  borderColor: "var(--border-hairline)",
                  backgroundColor: "var(--bg-surface)",
                }}
              >
                {activeDhcp.leases.length} DHCP entries on{" "}
                {activeRouter?.name ?? "Router"}
              </caption>
              <thead>
                <tr style={{ color: "var(--text-secondary)" }}>
                  <th scope="col">Hostname</th>
                  <th scope="col">IP Address</th>
                  <th scope="col">MAC Address</th>
                  <th scope="col">Type</th>
                  <th scope="col">Expires In</th>
                  <th scope="col" className="text-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {activeDhcp.leases.map((lease) => (
                  <tr key={`${lease.mac}-${lease.ip}`}>
                    <th
                      scope="row"
                      className="font-semibold"
                      style={{ color: "var(--text-primary)" }}
                    >
                      {lease.hostname || "Unnamed"}
                    </th>
                    <td className="font-mono-tabular">{lease.ip}</td>
                    <td
                      className="font-mono-tabular"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {lease.mac}
                    </td>
                    <td>
                      <StatusPill tone={lease.is_static ? "accent" : "neutral"}>
                        {lease.is_static ? "Static" : "Dynamic"}
                      </StatusPill>
                    </td>
                    <td
                      className="font-mono-tabular"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {lease.is_static
                        ? "Reserved"
                        : formatLeaseRemaining(lease.expires_seconds)}
                    </td>
                    <td className="text-right">
                      {lease.is_static ? (
                        <button
                          type="button"
                          onClick={() =>
                            handleDeleteStaticLease(
                              lease.mac,
                              lease.ip,
                              lease.hostname,
                            )
                          }
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: "var(--status-err-bg)",
                            color: "var(--status-err-text)",
                            border: "1px solid var(--status-err-border)",
                          }}
                        >
                          <Trash2 className="w-3 h-3" aria-hidden="true" />
                          <span>Delete</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            setStaticMac(lease.mac);
                            setStaticIp(lease.ip);
                            setStaticHostname(lease.hostname || "");
                            setStaticModalOpen(true);
                          }}
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: "var(--bg-surface-subtle)",
                            color: "var(--accent-text)",
                            border: "1px solid var(--border-hairline)",
                          }}
                        >
                          <Plus className="w-3 h-3" aria-hidden="true" />
                          <span>Reserve</span>
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Port Forwarding & DMZ */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <section className="xl:col-span-2 flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Route
                className="w-4 h-4"
                style={{ color: "var(--accent-text)" }}
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <h2
                className="text-base font-semibold m-0"
                style={{ color: "var(--text-primary)" }}
              >
                Port Forwarding Rules ({portForwards.length})
              </h2>
            </div>

            <button
              type="button"
              onClick={() => {
                setPfName("");
                setPfProtocol("TCP");
                setPfExtPort("8080");
                setPfIntIp("192.168.1.50");
                setPfIntPort("8080");
                setPfEnabled(true);
                setPfModalOpen(true);
              }}
              className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              <Plus className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Add Port Forward</span>
            </button>
          </div>

          {portForwards.length === 0 ? (
            <div
              className="rounded-xl p-6 text-center text-xs"
              style={{
                backgroundColor: "var(--bg-surface)",
                border: "1px solid var(--border-hairline)",
                color: "var(--text-muted)",
              }}
            >
              No port forwarding rules configured on {activeRouter?.name ?? "router"}.
            </div>
          ) : (
            <div className="table-wrapper">
              <table className="text-xs">
                <thead>
                  <tr style={{ color: "var(--text-secondary)" }}>
                    <th scope="col">Name</th>
                    <th scope="col">Protocol</th>
                    <th scope="col">Ext Port</th>
                    <th scope="col">Internal Target</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="text-right">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {portForwards.map((rule) => (
                    <tr key={rule.id || `${rule.name}-${rule.external_port}`}>
                      <th
                        scope="row"
                        className="font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {rule.name}
                      </th>
                      <td className="font-mono-tabular">{rule.protocol}</td>
                      <td className="font-mono-tabular">{rule.external_port}</td>
                      <td className="font-mono-tabular">
                        {rule.internal_ip}:{rule.internal_port}
                      </td>
                      <td>
                        <StatusPill tone={rule.enabled ? "ok" : "neutral"}>
                          {rule.enabled ? "Enabled" : "Disabled"}
                        </StatusPill>
                      </td>
                      <td className="text-right">
                        <button
                          type="button"
                          onClick={() => handleDeletePortForward(rule)}
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: "var(--status-err-bg)",
                            color: "var(--status-err-text)",
                            border: "1px solid var(--status-err-border)",
                          }}
                        >
                          <Trash2 className="w-3 h-3" aria-hidden="true" />
                          <span>Delete</span>
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* DMZ Host Form Card */}
        <section
          className="rounded-xl p-5 flex flex-col gap-4"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              className="text-sm font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              DMZ Host
            </h2>
            <StatusPill tone={dmz?.enabled ? "warn" : "neutral"}>
              {dmz?.enabled ? "Active" : "Disabled"}
            </StatusPill>
          </div>

          <form onSubmit={handleSubmitDmz} className="flex flex-col gap-3.5 text-xs">
            <label className="flex items-center justify-between gap-2 cursor-pointer">
              <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>
                Enable DMZ Forwarding
              </span>
              <input
                type="checkbox"
                checked={dmzEnabled}
                onChange={(e) => setDmzEnabled(e.target.checked)}
                className="w-4 h-4"
              />
            </label>

            <div>
              <label
                htmlFor="dmz-internal-ip"
                className="block font-semibold mb-1.5"
                style={{ color: "var(--text-secondary)" }}
              >
                DMZ Internal IP
              </label>
              <input
                id="dmz-internal-ip"
                type="text"
                value={dmzIp}
                onChange={(e) => setDmzIp(e.target.value)}
                placeholder="e.g. 192.168.1.100"
                className="w-full rounded-lg px-3 py-2 text-xs font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <button
              type="submit"
              className="mt-auto rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Apply DMZ Settings
            </button>
          </form>
        </section>
      </div>

      {/* DNS Settings & Parental Controls */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        {/* DNS Settings Card */}
        <section
          className="rounded-xl p-5 flex flex-col gap-4"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2
              className="text-sm font-semibold m-0 flex items-center gap-1.5"
              style={{ color: "var(--text-primary)" }}
            >
              <Globe
                className="w-4 h-4"
                style={{ color: "var(--accent-text)" }}
                aria-hidden="true"
              />
              <span>DNS Settings</span>
            </h2>
            {dns && (
              <StatusPill tone="neutral" mono>
                {dns.dns_servers.length} servers
              </StatusPill>
            )}
          </div>

          <form onSubmit={handleSubmitDns} className="flex flex-col gap-3 text-xs">
            <div>
              <label
                htmlFor="dns-primary"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Primary DNS
              </label>
              <input
                id="dns-primary"
                type="text"
                required
                value={dnsPrimary}
                onChange={(e) => setDnsPrimary(e.target.value)}
                placeholder="e.g. 1.1.1.1"
                className="w-full rounded-lg px-3 py-2 text-xs font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="dns-secondary"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Secondary DNS
              </label>
              <input
                id="dns-secondary"
                type="text"
                value={dnsSecondary}
                onChange={(e) => setDnsSecondary(e.target.value)}
                placeholder="e.g. 9.9.9.9"
                className="w-full rounded-lg px-3 py-2 text-xs font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="dns-domain"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Local Domain Name
              </label>
              <input
                id="dns-domain"
                type="text"
                value={dnsDomain}
                onChange={(e) => setDnsDomain(e.target.value)}
                placeholder="e.g. lan"
                className="w-full rounded-lg px-3 py-2 text-xs font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <button
              type="submit"
              className="mt-1 rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Save DNS Settings
            </button>
          </form>
        </section>

        {/* Parental Controls Table */}
        <section className="xl:col-span-2 flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2
              className="text-base font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Parental Controls ({parentalRules.length})
            </h2>

            <button
              type="button"
              onClick={() => {
                setPcName("");
                setPcMac("");
                setPcSchedule("22:00-07:00");
                setPcDays([...WEEKDAYS]);
                setPcEnabled(true);
                setPcModalOpen(true);
              }}
              className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              <Plus className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Add Parental Rule</span>
            </button>
          </div>

          {parentalRules.length === 0 ? (
            <div
              className="rounded-xl p-6 text-center text-xs"
              style={{
                backgroundColor: "var(--bg-surface)",
                border: "1px solid var(--border-hairline)",
                color: "var(--text-muted)",
              }}
            >
              No parental control schedules configured on {activeRouter?.name ?? "router"}.
            </div>
          ) : (
            <div className="table-wrapper">
              <table className="text-xs">
                <thead>
                  <tr style={{ color: "var(--text-secondary)" }}>
                    <th scope="col">Rule</th>
                    <th scope="col">MAC Address</th>
                    <th scope="col">Schedule</th>
                    <th scope="col">Days</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="text-right">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {parentalRules.map((rule) => (
                    <tr key={rule.id || `${rule.name}-${rule.mac}`}>
                      <th
                        scope="row"
                        className="font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {rule.name}
                      </th>
                      <td className="font-mono-tabular">{rule.mac}</td>
                      <td className="font-mono-tabular">{rule.schedule}</td>
                      <td
                        className="font-mono-tabular"
                        style={{ color: "var(--text-muted)" }}
                      >
                        {rule.days.length > 0 ? rule.days.join(", ") : "Daily"}
                      </td>
                      <td>
                        <StatusPill tone={rule.enabled ? "ok" : "neutral"}>
                          {rule.enabled ? "Enabled" : "Disabled"}
                        </StatusPill>
                      </td>
                      <td className="text-right">
                        <button
                          type="button"
                          onClick={() => handleDeleteParentalControl(rule)}
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: "var(--status-err-bg)",
                            color: "var(--status-err-text)",
                            border: "1px solid var(--status-err-border)",
                          }}
                        >
                          <Trash2 className="w-3 h-3" aria-hidden="true" />
                          <span>Delete</span>
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* Add Static Lease Form <dialog> */}
      <ModalDialog
        open={staticModalOpen}
        onClose={() => setStaticModalOpen(false)}
        title="Add DHCP Static Reservation"
        subtitle={`Target: ${routerLabelFor(activeRouter)}`}
      >
        <form onSubmit={handleSubmitStaticLease} className="flex flex-col gap-3.5 text-xs">
          <div>
            <label
              htmlFor="static-mac"
              className="block font-semibold mb-1"
              style={{ color: "var(--text-secondary)" }}
            >
              MAC Address
            </label>
            <input
              id="static-mac"
              type="text"
              required
              value={staticMac}
              onChange={(e) => setStaticMac(e.target.value)}
              placeholder="02:00:00:00:00:01"
              className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>
          <div>
            <label
              htmlFor="static-ip"
              className="block font-semibold mb-1"
              style={{ color: "var(--text-secondary)" }}
            >
              Reserved IPv4 Address
            </label>
            <input
              id="static-ip"
              type="text"
              required
              value={staticIp}
              onChange={(e) => setStaticIp(e.target.value)}
              placeholder="192.168.1.50"
              className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>
          <div>
            <label
              htmlFor="static-hostname"
              className="block font-semibold mb-1"
              style={{ color: "var(--text-secondary)" }}
            >
              Hostname (optional)
            </label>
            <input
              id="static-hostname"
              type="text"
              value={staticHostname}
              onChange={(e) => setStaticHostname(e.target.value)}
              placeholder="workstation-01"
              className="w-full rounded-lg px-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setStaticModalOpen(false)}
              className="rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Preview Reservation
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Add Port Forward Form <dialog> */}
      <ModalDialog
        open={pfModalOpen}
        onClose={() => setPfModalOpen(false)}
        title="Add Port Forwarding Rule"
        subtitle={`Target: ${routerLabelFor(activeRouter)}`}
      >
        <form onSubmit={handleSubmitPortForward} className="flex flex-col gap-3.5 text-xs">
          <div>
            <label
              htmlFor="pf-name"
              className="block font-semibold mb-1"
              style={{ color: "var(--text-secondary)" }}
            >
              Rule Name
            </label>
            <input
              id="pf-name"
              type="text"
              required
              value={pfName}
              onChange={(e) => setPfName(e.target.value)}
              placeholder="e.g. Web-Proxy"
              className="w-full rounded-lg px-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="pf-proto"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Protocol
              </label>
              <select
                id="pf-proto"
                value={pfProtocol}
                onChange={(e) =>
                  setPfProtocol(e.target.value as "TCP" | "UDP" | "TCP_UDP")
                }
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              >
                <option value="TCP">TCP</option>
                <option value="UDP">UDP</option>
                <option value="TCP_UDP">TCP + UDP</option>
              </select>
            </div>
            <div>
              <label
                htmlFor="pf-ext-port"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                External Port
              </label>
              <input
                id="pf-ext-port"
                type="number"
                min={1}
                max={65535}
                required
                value={pfExtPort}
                onChange={(e) => setPfExtPort(e.target.value)}
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="pf-int-ip"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Internal IP
              </label>
              <input
                id="pf-int-ip"
                type="text"
                required
                value={pfIntIp}
                onChange={(e) => setPfIntIp(e.target.value)}
                placeholder="192.168.1.50"
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>
            <div>
              <label
                htmlFor="pf-int-port"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Internal Port
              </label>
              <input
                id="pf-int-port"
                type="number"
                min={1}
                max={65535}
                required
                value={pfIntPort}
                onChange={(e) => setPfIntPort(e.target.value)}
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>
          </div>

          <label className="flex items-center justify-between gap-2 cursor-pointer">
            <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>
              Rule Enabled
            </span>
            <input
              type="checkbox"
              checked={pfEnabled}
              onChange={(e) => setPfEnabled(e.target.checked)}
              className="w-4 h-4"
            />
          </label>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setPfModalOpen(false)}
              className="rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Preview Rule
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Add Parental Control Rule <dialog> */}
      <ModalDialog
        open={pcModalOpen}
        onClose={() => setPcModalOpen(false)}
        title="Add Parental Control Schedule"
        subtitle={`Target: ${routerLabelFor(activeRouter)}`}
      >
        <form onSubmit={handleSubmitParentalControl} className="flex flex-col gap-3.5 text-xs">
          <div>
            <label
              htmlFor="pc-name"
              className="block font-semibold mb-1"
              style={{ color: "var(--text-secondary)" }}
            >
              Rule Name
            </label>
            <input
              id="pc-name"
              type="text"
              required
              value={pcName}
              onChange={(e) => setPcName(e.target.value)}
              placeholder="e.g. Bedtime-Tablet"
              className="w-full rounded-lg px-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="pc-mac"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Device MAC
              </label>
              <input
                id="pc-mac"
                type="text"
                required
                value={pcMac}
                onChange={(e) => setPcMac(e.target.value)}
                placeholder="02:00:00:00:00:02"
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="pc-schedule"
                className="block font-semibold mb-1"
                style={{ color: "var(--text-secondary)" }}
              >
                Block Window (HH:MM-HH:MM)
              </label>
              <input
                id="pc-schedule"
                type="text"
                required
                value={pcSchedule}
                onChange={(e) => setPcSchedule(e.target.value)}
                placeholder="22:00-07:00"
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              />
            </div>
          </div>

          <div>
            <span
              className="block font-semibold mb-1.5"
              style={{ color: "var(--text-secondary)" }}
            >
              Active Days
            </span>
            <div className="flex flex-wrap gap-1.5">
              {WEEKDAYS.map((day) => (
                <button
                  key={day}
                  type="button"
                  onClick={() => togglePcDay(day)}
                  className="rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                  style={chipStyle(pcDays.includes(day))}
                >
                  {day}
                </button>
              ))}
            </div>
          </div>

          <label className="flex items-center justify-between gap-2 cursor-pointer">
            <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>
              Rule Enabled
            </span>
            <input
              type="checkbox"
              checked={pcEnabled}
              onChange={(e) => setPcEnabled(e.target.checked)}
              className="w-4 h-4"
            />
          </label>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setPcModalOpen(false)}
              className="rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Preview Schedule
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Guarded Dry-Run -> Confirm Dialog */}
      {pendingWrite && (
        <ConfirmWriteDialog
          open={pendingWrite !== null}
          onClose={() => setPendingWrite(null)}
          title={pendingWrite.title}
          subtitle={pendingWrite.subtitle}
          targetLabel={pendingWrite.targetLabel}
          moduleName={pendingWrite.moduleName}
          actionLabel={pendingWrite.actionLabel}
          dangerTone={pendingWrite.dangerTone}
          previewFn={pendingWrite.previewFn}
          applyFn={pendingWrite.applyFn}
          onApplied={async (res) => {
            if (pendingWrite.isBackup) {
              const b = extractBackupResult(res);
              if (b) setLatestBackup(b);
            }
            await refreshAll();
          }}
          renderSuccessExtra={
            pendingWrite.isBackup
              ? (res) => {
                  const b = extractBackupResult(res);
                  if (!b) return null;
                  return (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <a
                        href={b.download_url}
                        download={b.filename}
                        className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold no-underline"
                        style={{
                          backgroundColor: "var(--accent-primary)",
                          color: "var(--accent-primary-ink)",
                        }}
                      >
                        <Download className="w-3.5 h-3.5" aria-hidden="true" />
                        <span>
                          Download {b.filename} ({formatBytes(b.size_bytes)})
                        </span>
                      </a>
                      {b.decrypted_xml_available && b.xml_preview && (
                        <button
                          type="button"
                          onClick={() =>
                            setXmlPreviewModal({
                              filename: b.filename,
                              xml: b.xml_preview!,
                            })
                          }
                          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
                          style={{
                            backgroundColor: "var(--bg-surface)",
                            color: "var(--text-primary)",
                            border: "1px solid var(--border-strong)",
                          }}
                        >
                          <FileCode2 className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>Preview Decrypted XML</span>
                        </button>
                      )}
                    </div>
                  );
                }
              : undefined
          }
        />
      )}

      {/* Inline Decrypted XML Preview <dialog> */}
      <ModalDialog
        open={xmlPreviewModal !== null}
        onClose={() => setXmlPreviewModal(null)}
        title="Decrypted Router Configuration XML"
        subtitle={xmlPreviewModal?.filename}
        maxWidthClass="dialog-wide"
      >
        {xmlPreviewModal && (
          <div className="flex flex-col gap-3">
            <pre
              className="m-0 p-3.5 rounded-xl text-[11px] font-mono-tabular overflow-auto max-h-96"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
                color: "var(--text-primary)",
              }}
            >
              {xmlPreviewModal.xml}
            </pre>
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setXmlPreviewModal(null)}
                className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                Close
              </button>
            </div>
          </div>
        )}
      </ModalDialog>
    </div>
  );
}
