export type NavSection =
  | "overview"
  | "topology"
  | "devices"
  | "wifi"
  | "analyzer"
  | "network"
  | "audit"
  | "settings";

export type ThemePreference = "dark" | "light";

export interface ErrorDetail {
  code: string;
  message: string;
  router_id?: string | null;
  retry_after_seconds?: number | null;
  details?: Record<string, unknown>;
}

export interface ErrorResponse {
  error: ErrorDetail;
}

export interface HealthResponse {
  status: string;
  mock_mode: boolean;
  polling_paused: boolean;
  poll_interval_seconds: number;
  version: string;
  danger_zone_writes_allowed: boolean;
}

export interface SessionState {
  state: "idle" | "active" | "paused" | "locked" | "error";
  paused: boolean;
  locked_until: string | null;
  backoff_seconds: number;
  consecutive_failures: number;
  last_error_code: string | null;
  last_poll_at: string | null;
}

export interface ThroughputSample {
  timestamp: string;
  rx_bps: number;
  tx_bps: number;
  cpu_percent: number;
  ram_percent: number;
  pon_rx_dbm: number | null;
}

export interface PonMetrics {
  supported: boolean;
  rx_power_dbm: number | null;
  tx_power_dbm: number | null;
  temperature_c: number | null;
  voltage_v: number | null;
  bias_current_ma: number | null;
  onu_state: string | null;
  signal_health: "optimal" | "warning" | "critical" | "unavailable";
}

export interface RouterStatus {
  router_id: string;
  name: string;
  model: "F6600P" | "F670L";
  role: "primary_ont" | "secondary_ap";
  base_url: string;
  online: boolean;
  firmware_version: string;
  hardware_version: string | null;
  serial_number: string | null;
  uptime_seconds: number;
  cpu_percent: number;
  ram_percent: number;
  wan_ip: string | null;
  wan_status: string | null;
  rx_bytes: number;
  tx_bytes: number;
  rx_bps: number;
  tx_bps: number;
  connected_clients_count: number;
  dhcp_server_enabled: boolean | null;
  topology_warning: string | null;
  has_credentials: boolean;
  pon: PonMetrics;
  session: SessionState;
  history: ThroughputSample[];
  capabilities: Record<string, boolean>;
}

export interface RouterConfigItem {
  id: string;
  name: string;
  model: "F6600P" | "F670L";
  role: "primary_ont" | "secondary_ap";
  base_url: string;
  username: string;
  enabled: boolean;
  has_credentials: boolean;
}

export interface RouterConfigUpdate {
  name?: string | null;
  base_url?: string | null;
  username?: string | null;
  enabled?: boolean | null;
}

export interface CredentialsUpdate {
  username?: string | null;
  password: string;
}

export interface CredentialsResponse {
  router_id: string;
  has_credentials: boolean;
  backend: string;
}

export interface ConnectedDevice {
  mac: string;
  ip: string | null;
  hostname: string;
  interface_label?: string | null;
  device_role?: "client" | "router_uplink";
  vendor?: string | null;
  first_seen?: string | null;
  last_seen?: string | null;
  trusted?: boolean;
  nickname: string | null;
  tags: string[];
  router_id: string;
  router_name: string;
  connection_type: "wifi_24" | "wifi_5" | "lan";
  ssid: string | null;
  rssi_dbm: number | null;
  link_rate_mbps: number | null;
  active: boolean;
  blocked_on_routers: string[];
  seen_on_routers: string[];
  lease_expires_seconds: number | null;
}

export interface DeviceNicknameUpdate {
  nickname: string | null;
  tags: string[];
}

export interface MergedDeviceList {
  total: number;
  online_count: number;
  blocked_count: number;
  uplink_count?: number;
  unknown_count?: number;
  devices: ConnectedDevice[];
}

export interface UnknownDeviceRecord {
  mac: string;
  first_seen: string;
  last_seen: string;
  trusted: boolean;
  last_router_id: string | null;
  last_ip: string | null;
  last_hostname: string;
  vendor: string | null;
}

export interface WifiRadio {
  band: "2.4GHz" | "5GHz";
  enabled: boolean;
  standard: string;
  channel: string;
  channel_width_mhz: number;
  supported_widths_mhz: number[];
  tx_power_percent: number;
  country_code?: string | null;
  allowed_channels?: number[];
}

export interface WifiSsid {
  index: number;
  band: "2.4GHz" | "5GHz";
  ssid: string;
  enabled: boolean;
  is_guest: boolean;
  hidden: boolean;
  security_mode: string;
  password_masked: string;
  password_available: boolean;
  associated_clients: number;
}

export interface WifiConfig {
  router_id: string;
  router_name: string;
  model: string;
  band_steering_enabled: boolean;
  radios: WifiRadio[];
  ssids: WifiSsid[];
}

export interface WifiQrResponse {
  router_id: string;
  ssid_index: number;
  ssid: string;
  security_mode: string;
  hidden: boolean;
  wifi_qr_payload: string;
}

export interface DhcpLease {
  mac: string;
  ip: string;
  hostname: string;
  expires_seconds: number | null;
  is_static: boolean;
}

export interface DhcpConfig {
  router_id: string;
  enabled: boolean;
  start_ip: string | null;
  end_ip: string | null;
  lease_time_seconds: number | null;
  dns_servers: string[];
  leases: DhcpLease[];
  encrypted?: boolean;
  encrypted_fields?: string[];
}

export interface WanSummary {
  router_id: string;
  read_only_danger_zone: boolean;
  danger_zone_unlocked: boolean;
  connection_type: string | null;
  wan_ip: string | null;
  gateway: string | null;
  vlan_id: number | null;
  dns_servers: string[];
  tr069_enabled: boolean | null;
}

export interface AuditEntry {
  id: string;
  timestamp: string;
  actor: "ui" | "mcp" | "cli" | "system";
  router_id: string | null;
  action: string;
  status: "ok" | "dry_run" | "denied" | "error";
  dry_run: boolean;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  error_code: string | null;
  message: string | null;
}

export interface SnapshotMeta {
  id: string;
  timestamp: string;
  router_id: string;
  module: string;
  path: string;
}

export interface BackupCapabilities {
  zcu_available: boolean;
  raw_download_supported: boolean;
}

export interface PollingActionResponse {
  paused: boolean;
  routers: RouterStatus[];
}

/* ==========================================================================
   Phase 3 Guarded Write & Admin Types
   ========================================================================== */

export interface WriteGuard {
  dry_run: boolean;
  confirm: boolean;
}

export interface WriteResult {
  router_id: string | null;
  module: string;
  action: string;
  dry_run: boolean;
  applied: boolean;
  error_code?: string | null;
  snapshot_id: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  target_payload: Record<string, unknown>;
  warnings: string[];
  per_router_results: Array<Record<string, unknown>>;
}

export interface WifiUpdateRequest extends WriteGuard {
  band?: "2.4GHz" | "5GHz" | null;
  radio_enabled?: boolean | null;
  channel?: string | null;
  channel_width_mhz?: 20 | 40 | 80 | 160 | null;
  tx_power_percent?: number | null;
  band_steering_enabled?: boolean | null;
  ssid_index?: number | null;
  ssid?: string | null;
  password?: string | null;
  ssid_enabled?: boolean | null;
  hidden?: boolean | null;
}

export interface MacFilterRequest extends WriteGuard {
  router_id?: string | null;
  reason?: string | null;
}

export interface StaticLeaseRequest extends WriteGuard {
  mac: string;
  ip: string;
  hostname?: string;
  action: "add" | "delete";
}

export interface PortForwardRule {
  id: string;
  name: string;
  protocol: "TCP" | "UDP" | "TCP_UDP";
  external_port: number;
  internal_ip: string;
  internal_port: number;
  enabled: boolean;
}

export interface PortForwardRequest extends WriteGuard {
  name: string;
  protocol: "TCP" | "UDP" | "TCP_UDP";
  external_port: number;
  internal_ip: string;
  internal_port: number;
  enabled?: boolean;
  action: "add" | "delete";
}

export interface DmzConfig {
  router_id: string;
  enabled: boolean;
  internal_ip: string | null;
}

export interface DmzUpdateRequest extends WriteGuard {
  enabled: boolean;
  internal_ip: string | null;
}

export interface DnsConfig {
  router_id: string;
  dns_servers: string[];
  domain_name: string | null;
  dns_server_source?: "custom" | "isp" | "unknown" | null;
  encrypted?: boolean;
  encrypted_fields?: string[];
}

export interface DnsUpdateRequest extends WriteGuard {
  dns_servers: string[];
  domain_name?: string | null;
}

export interface DhcpUpdateRequest extends WriteGuard {
  enabled?: boolean | null;
  start_ip?: string | null;
  end_ip?: string | null;
  lease_time_seconds?: number | null;
  dns_servers?: string[] | null;
  domain_name?: string | null;
  allow_peer_ip_overlap?: boolean;
}

export interface BssidClassificationRequest {
  classification: "owned_repeater" | "neighbor";
  label?: string | null;
}

export interface ParentalControlRule {
  id: string;
  name: string;
  mac: string;
  enabled: boolean;
  schedule: string;
  days: string[];
}

export interface ParentalControlRequest extends WriteGuard {
  name: string;
  mac: string;
  enabled?: boolean;
  schedule?: string;
  days?: string[];
  action: "add" | "delete";
}

export interface RebootRequest extends WriteGuard {
  router_id?: string | null;
}

export interface BackupRequest extends WriteGuard {
  decrypt_xml?: boolean;
}

export interface BackupResult {
  backup_id: string;
  router_id: string;
  filename: string;
  size_bytes: number;
  download_url: string;
  decrypted_xml_available: boolean;
  xml_preview: string | null;
}

export interface SnapshotDiffResponse {
  snapshot_id: string;
  router_id: string;
  module: string;
  timestamp: string;
  snapshot_payload: Record<string, unknown>;
  current_payload: Record<string, unknown>;
  diff_lines: string[];
}

export interface SuggestedFix {
  label: string;
  method: "PATCH" | "PUT" | "POST";
  endpoint: string;
  router_id: string;
  module: string;
  payload: Record<string, unknown>;
}

export interface AuditFinding {
  id: string;
  category:
    | "co_channel"
    | "neighbor_overlap"
    | "unused_ssid"
    | "band_steering"
    | "dhcp_dns"
    | "weak_signal"
    | "pon_optical"
    | "summary";
  severity: "high" | "medium" | "low" | "ok";
  title: string;
  description: string;
  router_ids: string[];
  recommendation: string;
  details: Record<string, unknown>;
  suggested_fix?: SuggestedFix | null;
}

export interface NetworkHealthAuditResponse {
  generated_at: string;
  overall_status: "high" | "medium" | "low" | "ok";
  counts: Record<string, number>;
  findings: AuditFinding[];
}

export interface TopologyNode {
  id: string;
  kind: "fiber_wan" | "primary_ont" | "secondary_ap" | "client";
  label: string;
  subtitle: string;
  router_id?: string | null;
  model?: string | null;
  online: boolean;
  ip?: string | null;
  mac?: string | null;
  vendor?: string | null;
  trusted?: boolean | null;
  connection_type: "fiber" | "uplink" | "wifi_5" | "wifi_24" | "lan";
  band?: string | null;
  ssid?: string | null;
  rssi_dbm?: number | null;
  signal_quality: "good" | "fair" | "weak" | "wired" | "optical";
  metadata: Record<string, unknown>;
}

export interface TopologyEdge {
  id: string;
  source: string;
  target: string;
  link_type: "fiber" | "lan_uplink" | "wifi_5" | "wifi_24" | "lan";
  band?: string | null;
  ssid?: string | null;
  rssi_dbm?: number | null;
  signal_quality: "good" | "fair" | "weak" | "wired" | "optical";
  label: string;
}

export interface NetworkTopologyResponse {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  summary: Record<string, number>;
}

export interface GuestWifiEnableRequest extends WriteGuard {
  ssid_index?: number | null;
  duration?: "1h" | "2h" | "4h" | "8h" | null;
  duration_minutes?: number | null;
  ssid?: string | null;
  password?: string | null;
}

export interface GuestWifiTimer {
  router_id: string;
  ssid_index: number;
  ssid: string;
  enabled_at: string;
  expires_at: string;
  remaining_seconds: number;
  security_mode?: string | null;
  hidden: boolean;
  wifi_qr_payload?: string | null;
  active: boolean;
}

export interface IdleRebootRequest extends WriteGuard {
  threshold_kbps: number;
  sustain_seconds: number;
  max_wait_minutes: number;
}

export interface IdleRebootJob {
  router_id: string;
  status: "waiting" | "rebooting" | "completed" | "cancelled" | "timed_out";
  threshold_kbps: number;
  sustain_seconds: number;
  max_wait_minutes: number;
  created_at: string;
  expires_at: string;
  idle_since?: string | null;
  idle_elapsed_seconds: number;
  current_kbps?: number | null;
}

export interface AutomationConfig {
  webhook_url: string | null;
  auto_weekly_backup_enabled: boolean;
  backup_retention_per_router: number;
  backup_interval_days: number;
  last_backup_by_router: Record<string, string | null>;
}

export interface AutomationConfigUpdate {
  webhook_url?: string | null;
  clear_webhook?: boolean;
  auto_weekly_backup_enabled?: boolean | null;
  backup_retention_per_router?: number | null;
  backup_interval_days?: number | null;
}

export interface StoredBackupItem {
  backup_id: string;
  router_id: string;
  filename: string;
  size_bytes: number;
  created_at: string;
  download_url: string;
}

/* ==========================================================================
   Wi-Fi Analyzer (Spectrum & Neighbor Scanner) Types
   ========================================================================== */

export interface WifiAccessPoint {
  ssid: string;
  hidden: boolean;
  bssid: string;
  vendor: string | null;
  band: "2.4GHz" | "5GHz";
  frequency_mhz: number;
  channel: number;
  center_channel: number;
  channel_width_mhz: 20 | 40 | 80 | 160;
  rssi_dbm: number;
  signal_percent: number;
  standard: string;
  security: string;
  channel_utilization_pct: number | null;
  ownership: string;
  owner_router_name: string | null;
  owner_role: "primary_ont" | "secondary_ap" | null;
  is_dfs: boolean;
}

export interface WifiScanResponse {
  scanned_at: string;
  scanner_backend: "wlanapi" | "netsh" | "mock";
  interface_name: string | null;
  band_filter: "all" | "2.4GHz" | "5GHz";
  cached: boolean;
  total_aps: number;
  owned_aps: number;
  repeater_aps?: number;
  neighbor_aps: number;
  access_points: WifiAccessPoint[];
}

export interface ChannelScore {
  band: "2.4GHz" | "5GHz";
  channel: number;
  frequency_mhz: number;
  score: number;
  stars: number;
  is_dfs: boolean;
  unii_band: string | null;
  preferred: boolean;
  co_channel_aps: number;
  overlapping_aps: number;
  strongest_neighbor_dbm: number | null;
  owned_router_ids: string[];
}

export interface RouterChannelAssignment {
  router_id: string;
  router_name: string;
  model: string;
  role: "primary_ont" | "secondary_ap";
  band: "2.4GHz" | "5GHz";
  current_channel: string | null;
  recommended_channel: number;
  recommended_width_mhz: 20 | 40 | 80 | 160;
  score: number;
  stars: number;
  is_dfs: boolean;
  changed: boolean;
  reason: string;
  suggested_fix: SuggestedFix;
  mcp_payload: Record<string, unknown>;
}

export interface BandRecommendation {
  band: "2.4GHz" | "5GHz";
  channels: ChannelScore[];
  best_pair: RouterChannelAssignment[];
  summary: string;
}

export interface WifiChannelRecommendationsResponse {
  generated_at: string;
  scanner_backend: "wlanapi" | "netsh" | "mock";
  allow_dfs: boolean;
  scan_total_aps: number;
  band_24ghz: BandRecommendation;
  band_5ghz: BandRecommendation;
  suggested_fixes: SuggestedFix[];
}
