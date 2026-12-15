import type {
  AuditEntry,
  AutomationConfig,
  AutomationConfigUpdate,
  BackupCapabilities,
  BackupRequest,
  BssidClassificationRequest,
  ConnectedDevice,
  CredentialsResponse,
  CredentialsUpdate,
  DeviceNicknameUpdate,
  DhcpConfig,
  DhcpUpdateRequest,
  DmzConfig,
  DmzUpdateRequest,
  DnsConfig,
  DnsUpdateRequest,
  ErrorResponse,
  GuestWifiEnableRequest,
  GuestWifiTimer,
  HealthResponse,
  IdleRebootJob,
  IdleRebootRequest,
  MacFilterRequest,
  MergedDeviceList,
  NetworkHealthAuditResponse,
  NetworkTopologyResponse,
  ParentalControlRequest,
  ParentalControlRule,
  PollingActionResponse,
  PortForwardRequest,
  PortForwardRule,
  RebootRequest,
  RouterConfigItem,
  RouterConfigUpdate,
  RouterStatus,
  SnapshotDiffResponse,
  SnapshotMeta,
  StaticLeaseRequest,
  StoredBackupItem,
  SuggestedFix,
  UnknownDeviceRecord,
  WanSummary,
  WifiChannelRecommendationsResponse,
  WifiConfig,
  WifiQrResponse,
  WifiScanResponse,
  WifiUpdateRequest,
  WriteGuard,
  WriteResult,
} from "../types/api";

export class ApiError extends Error {
  status: number;
  code: string;
  routerId?: string | null;
  retryAfterSeconds?: number | null;

  constructor(
    message: string,
    status: number,
    code = "REQUEST_FAILED",
    routerId?: string | null,
    retryAfterSeconds?: number | null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.routerId = routerId;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-ZTE-Actor": "ui",
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let parsed: ErrorResponse | null = null;
    try {
      parsed = (await res.json()) as ErrorResponse;
    } catch {
      parsed = null;
    }
    if (parsed?.error) {
      throw new ApiError(
        parsed.error.message,
        res.status,
        parsed.error.code,
        parsed.error.router_id,
        parsed.error.retry_after_seconds,
      );
    }
    throw new ApiError(`HTTP ${res.status}: ${res.statusText}`, res.status);
  }

  return (await res.json()) as T;
}

export const api = {
  getHealth: () => requestJson<HealthResponse>("/api/v1/health"),

  getRouters: () => requestJson<RouterStatus[]>("/api/v1/routers"),

  getRouterStatus: (routerId: string, fresh = false) =>
    requestJson<RouterStatus>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/status?fresh=${fresh}`,
    ),

  getWifiConfig: (routerId: string, fresh = false) =>
    requestJson<WifiConfig>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wifi?fresh=${fresh}`,
    ),

  getWifiQr: (routerId: string, ssidIndex: number) =>
    requestJson<WifiQrResponse>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wifi/${ssidIndex}/qr`,
    ),

  getDhcpConfig: (routerId: string, fresh = false) =>
    requestJson<DhcpConfig>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dhcp?fresh=${fresh}`,
    ),

  getWanSummary: (routerId: string, fresh = false) =>
    requestJson<WanSummary>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wan?fresh=${fresh}`,
    ),

  pausePolling: (routerId?: string) =>
    requestJson<PollingActionResponse>("/api/v1/polling/pause", {
      method: "POST",
      body: JSON.stringify(routerId ? { router_id: routerId } : {}),
    }),

  resumePolling: (routerId?: string) =>
    requestJson<PollingActionResponse>("/api/v1/polling/resume", {
      method: "POST",
      body: JSON.stringify(routerId ? { router_id: routerId } : {}),
    }),

  getDevices: (params?: {
    search?: string;
    router_id?: string;
    band?: string;
    status?: string;
    include_uplinks?: boolean;
  }) => {
    const query = new URLSearchParams();
    if (params?.search) query.set("search", params.search);
    if (params?.router_id) query.set("router_id", params.router_id);
    if (params?.band) query.set("band", params.band);
    if (params?.status) query.set("status", params.status);
    if (params?.include_uplinks) query.set("include_uplinks", "true");
    const qs = query.toString();
    return requestJson<MergedDeviceList>(
      `/api/v1/devices${qs ? `?${qs}` : ""}`,
    );
  },

  getUnknownDevices: () =>
    requestJson<UnknownDeviceRecord[]>("/api/v1/devices/unknown"),

  trustDevice: (mac: string, trusted = true) =>
    requestJson<UnknownDeviceRecord>(
      `/api/v1/devices/${encodeURIComponent(mac)}/trust`,
      {
        method: "POST",
        body: JSON.stringify({ trusted }),
      },
    ),

  updateDeviceMetadata: (mac: string, payload: DeviceNicknameUpdate) =>
    requestJson<ConnectedDevice>(
      `/api/v1/devices/${encodeURIComponent(mac)}/metadata`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  getAudit: (params?: { limit?: number; router_id?: string; actor?: string }) => {
    const query = new URLSearchParams();
    query.set("limit", String(params?.limit ?? 50));
    if (params?.router_id) query.set("router_id", params.router_id);
    if (params?.actor) query.set("actor", params.actor);
    return requestJson<AuditEntry[]>(`/api/v1/audit?${query.toString()}`);
  },

  getSnapshots: (routerId?: string) => {
    const query = new URLSearchParams();
    if (routerId) query.set("router_id", routerId);
    const qs = query.toString();
    return requestJson<SnapshotMeta[]>(
      `/api/v1/snapshots${qs ? `?${qs}` : ""}`,
    );
  },

  getRouterConfigs: () =>
    requestJson<RouterConfigItem[]>("/api/v1/config/routers"),

  updateRouterConfig: (routerId: string, payload: RouterConfigUpdate) =>
    requestJson<RouterConfigItem>(
      `/api/v1/config/routers/${encodeURIComponent(routerId)}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  updateRouterCredentials: (routerId: string, payload: CredentialsUpdate) =>
    requestJson<CredentialsResponse>(
      `/api/v1/config/routers/${encodeURIComponent(routerId)}/credentials`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  getBackupCapabilities: () =>
    requestJson<BackupCapabilities>("/api/v1/backup/capabilities"),

  // Phase 3 Guarded Write & Network Admin APIs
  updateWifiConfig: (routerId: string, payload: WifiUpdateRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wifi`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    ),

  blockDevice: (mac: string, payload: MacFilterRequest) =>
    requestJson<WriteResult>(
      `/api/v1/devices/${encodeURIComponent(mac)}/block`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  unblockDevice: (mac: string, payload: MacFilterRequest) =>
    requestJson<WriteResult>(
      `/api/v1/devices/${encodeURIComponent(mac)}/unblock`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  setStaticLease: (routerId: string, payload: StaticLeaseRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dhcp/static`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  updateDhcpConfig: (routerId: string, payload: DhcpUpdateRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dhcp`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    ),

  getPortForwards: (routerId: string) =>
    requestJson<PortForwardRule[]>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/port-forwards`,
    ),

  setPortForward: (routerId: string, payload: PortForwardRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/port-forwards`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  getDmz: (routerId: string) =>
    requestJson<DmzConfig>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dmz`,
    ),

  setDmz: (routerId: string, payload: DmzUpdateRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dmz`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  getDns: (routerId: string) =>
    requestJson<DnsConfig>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dns`,
    ),

  setDns: (routerId: string, payload: DnsUpdateRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/dns`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  getParentalControls: (routerId: string) =>
    requestJson<ParentalControlRule[]>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/parental-controls`,
    ),

  setParentalControl: (routerId: string, payload: ParentalControlRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/parental-controls`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  rebootRouter: (routerId: string, payload: RebootRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/reboot`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  rebootAllRouters: (payload: RebootRequest) =>
    requestJson<WriteResult>("/api/v1/routers/reboot-all", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  backupConfig: (routerId: string, payload: BackupRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/backup`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  getSnapshotDiff: (snapshotId: string) =>
    requestJson<SnapshotDiffResponse>(
      `/api/v1/snapshots/${encodeURIComponent(snapshotId)}/diff`,
    ),

  getNetworkHealthAudit: () =>
    requestJson<NetworkHealthAuditResponse>("/api/v1/health/audit"),

  applySuggestedFix: (
    fix: SuggestedFix,
    guard: WriteGuard,
  ) =>
    requestJson<WriteResult>(fix.endpoint, {
      method: fix.method,
      body: JSON.stringify({ ...fix.payload, ...guard }),
    }),

  getTopology: () =>
    requestJson<NetworkTopologyResponse>("/api/v1/topology"),

  getGuestWifiTimers: () =>
    requestJson<GuestWifiTimer[]>("/api/v1/wifi/guest/timers"),

  enableGuestWifi: (routerId: string, payload: GuestWifiEnableRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wifi/guest`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  disableGuestWifi: (routerId: string, ssidIndex: number, payload: WriteGuard) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/wifi/guest/${ssidIndex}`,
      {
        method: "DELETE",
        body: JSON.stringify(payload),
      },
    ),

  getIdleReboots: () =>
    requestJson<IdleRebootJob[]>("/api/v1/routers/reboot/idle"),

  scheduleIdleReboot: (routerId: string, payload: IdleRebootRequest) =>
    requestJson<WriteResult>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/reboot/idle`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  cancelIdleReboot: (routerId: string) =>
    requestJson<IdleRebootJob>(
      `/api/v1/routers/${encodeURIComponent(routerId)}/reboot/idle`,
      {
        method: "DELETE",
      },
    ),

  getBackups: (routerId?: string) => {
    const qs = routerId ? `?router_id=${encodeURIComponent(routerId)}` : "";
    return requestJson<StoredBackupItem[]>(`/api/v1/backups${qs}`);
  },

  getAutomationConfig: () =>
    requestJson<AutomationConfig>("/api/v1/config/automation"),

  updateAutomationConfig: (payload: AutomationConfigUpdate) =>
    requestJson<AutomationConfig>("/api/v1/config/automation", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  scanWifi: (params?: { band?: "all" | "2.4GHz" | "5GHz"; refresh?: boolean }) => {
    const query = new URLSearchParams();
    if (params?.band) query.set("band", params.band);
    if (params?.refresh !== undefined) query.set("refresh", String(params.refresh));
    const qs = query.toString();
    return requestJson<WifiScanResponse>(
      `/api/v1/wifi/scan${qs ? `?${qs}` : ""}`,
    );
  },

  getWifiChannelRecommendations: (allowDfs = false) =>
    requestJson<WifiChannelRecommendationsResponse>(
      `/api/v1/wifi/channel-recommendations?allow_dfs=${allowDfs}`,
    ),

  classifyWifiBssid: (
    bssid: string,
    payload: BssidClassificationRequest,
  ) =>
    requestJson<{ bssid: string; classification: string; label?: string }>(
      `/api/v1/wifi/bssid/${encodeURIComponent(bssid)}/classification`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),
};
