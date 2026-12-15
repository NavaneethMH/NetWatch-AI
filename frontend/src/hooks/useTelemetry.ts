import { useState, useEffect, useRef, useCallback } from 'react';
import { apiUrl, telemetryWebSocketUrl } from '../utils/api';
import { getAuthHeaders, requestWsTicket } from '../utils/auth';
import type { 
  SystemTelemetry, 
  NetworkThroughput, 
  ConnectionState, 
  ConnectionIssue,
  MetricHistory,
  WebSocketTelemetryMessage,
  ChartDataPoint,
  LatencySnapshot,
  HealthScoreData,
  AlertSummaryData,
  DeviceSummary,
  ConnectionSummary,
  ProtocolSummary
} from '../types/telemetry';

interface UseTelemetryReturn {
  systemData: SystemTelemetry | null;
  networkData: NetworkThroughput | null;
  latencyData: LatencySnapshot | null;
  healthScore: HealthScoreData | null;
  alertsSummary: AlertSummaryData | null;
  deviceSummary: DeviceSummary | null;
  connectionSummary: ConnectionSummary | null;
  protocolSummary: ProtocolSummary | null;
  connState: ConnectionState;
  /** Why the stream is down, when it is. */
  connIssue: ConnectionIssue;
  /** Epoch ms of the next automatic reconnect attempt, if one is scheduled. */
  nextRetryAt: number | null;
  metricHistory: MetricHistory;
  lastMessageTime: number | null;
  lastSyncFormatted: string;
  liveChartPoints: ChartDataPoint[];
  reconnect: () => void;
  /** Null until telemetry names an interface that is up. */
  activeInterfaceName: string | null;
}

export function useTelemetry(maxLivePoints = 60): UseTelemetryReturn {
  const [systemData, setSystemData] = useState<SystemTelemetry | null>(null);
  const [networkData, setNetworkData] = useState<NetworkThroughput | null>(null);
  const [latencyData, setLatencyData] = useState<LatencySnapshot | null>(null);
  const [healthScore, setHealthScore] = useState<HealthScoreData | null>(null);
  const [alertsSummary, setAlertsSummary] = useState<AlertSummaryData | null>(null);
  const [deviceSummary, setDeviceSummary] = useState<DeviceSummary | null>(null);
  const [connectionSummary, setConnectionSummary] = useState<ConnectionSummary | null>(null);
  const [protocolSummary, setProtocolSummary] = useState<ProtocolSummary | null>(null);
  const [connState, setConnState] = useState<ConnectionState>('CONNECTING');
  const [lastMessageTime, setLastMessageTime] = useState<number | null>(null);
  const [lastSyncFormatted, setLastSyncFormatted] = useState<string>('—');
  const [liveChartPoints, setLiveChartPoints] = useState<ChartDataPoint[]>([]);
  const [connIssue, setConnIssue] = useState<ConnectionIssue>(null);
  const [nextRetryAt, setNextRetryAt] = useState<number | null>(null);
  const [metricHistory, setMetricHistory] = useState<MetricHistory>({ latency: [], cpu: [] });

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectAttemptRef = useRef<number>(0);
  const reconnectTimerRef = useRef<number | null>(null);
  const connectingRef = useRef<boolean>(false);
  // Latest connectWebSocket, so the retry scheduler can call it without a
  // circular useCallback dependency.
  const connectRef = useRef<() => Promise<void>>(async () => {});

  const scheduleRetry = useCallback(() => {
    const attempt = reconnectAttemptRef.current;
    const delay = Math.min(10000, 1000 * Math.pow(2, attempt));
    reconnectAttemptRef.current += 1;
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    setNextRetryAt(Date.now() + delay);
    reconnectTimerRef.current = window.setTimeout(() => {
      setNextRetryAt(null);
      void connectRef.current();
    }, delay);
  }, []);
  
  // Strict bounded ring-buffer for sample_id deduplication (max 150 items)
  const seenIdsSet = useRef<Set<string>>(new Set());
  const seenIdsQueue = useRef<string[]>([]);
  const MAX_SAMPLE_ID_MEMORY = 150;

  const isDuplicateSample = useCallback((id: string): boolean => {
    if (!id) return false;
    if (seenIdsSet.current.has(id)) {
      return true;
    }
    seenIdsSet.current.add(id);
    seenIdsQueue.current.push(id);
    if (seenIdsQueue.current.length > MAX_SAMPLE_ID_MEMORY) {
      const oldest = seenIdsQueue.current.shift();
      if (oldest) seenIdsSet.current.delete(oldest);
    }
    return false;
  }, []);

  const fetchInitialSnapshot = useCallback(async () => {
    const headers = getAuthHeaders();
    try {
      const [sysRes, netRes, latRes, healthRes, alertRes] = await Promise.all([
        fetch(apiUrl('/api/system/current'), { headers, credentials: 'include' }),
        fetch(apiUrl('/api/network/current'), { headers, credentials: 'include' }),
        fetch(apiUrl('/api/latency/current'), { headers, credentials: 'include' }),
        fetch(apiUrl('/api/health-score'), { headers, credentials: 'include' }),
        fetch(apiUrl('/api/alerts/summary'), { headers, credentials: 'include' }),
      ]);
      if (sysRes.ok) {
        const sys: SystemTelemetry = await sysRes.json();
        setSystemData(sys);
      }
      if (netRes.ok) {
        const net: NetworkThroughput = await netRes.json();
        setNetworkData(net);
      }
      if (latRes.ok) {
        const lat: LatencySnapshot = await latRes.json();
        setLatencyData(lat);
      }
      if (healthRes.ok) {
        const health: HealthScoreData = await healthRes.json();
        setHealthScore(health);
      }
      if (alertRes.ok) {
        const alerts: AlertSummaryData = await alertRes.json();
        setAlertsSummary(alerts);
      }
    } catch (e) {
      console.warn('[useTelemetry] Initial REST bootstrap warning:', e);
    }
  }, []);

  const connectWebSocket = useCallback(async () => {
    if (connectingRef.current) return;
    if (wsRef.current && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)) {
      return;
    }

    connectingRef.current = true;
    setConnState('CONNECTING');

    // Fetch a single-use ticket so the operator key never appears in the WS URL.
    // The ticket request also tells us *why* we cannot connect: a refused
    // WebSocket handshake reaches the browser only as an anonymous close.
    const { ticket, problem } = await requestWsTicket();
    if (problem) {
      connectingRef.current = false;
      setConnState('OFFLINE');
      setConnIssue(problem);
      // Not signed in: wait for the user instead of retrying in a loop.
      if (problem === 'unreachable') scheduleRetry();
      else setNextRetryAt(null);
      return;
    }

    // A concurrent reconnect may have opened a socket while we awaited the ticket.
    if (wsRef.current && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)) {
      connectingRef.current = false;
      return;
    }

    const socket = new WebSocket(telemetryWebSocketUrl(ticket));
    wsRef.current = socket;
    connectingRef.current = false;

    socket.onopen = () => {
      setConnState('LIVE');
      setConnIssue(null);
      setNextRetryAt(null);
      reconnectAttemptRef.current = 0;
    };

    socket.onmessage = (event) => {
      try {
        const payload: WebSocketTelemetryMessage = JSON.parse(event.data);
        const now = Date.now();

        if (payload.type === 'snapshot') {
          if (payload.sample_id) isDuplicateSample(payload.sample_id);
          setSystemData(payload.system);
          setNetworkData(payload.network);
          if (payload.latency) {
            setLatencyData(payload.latency);
          }
          if (payload.health_score) {
            setHealthScore(payload.health_score);
          }
          if (payload.alerts_summary) {
            setAlertsSummary(payload.alerts_summary);
          }
          setConnState('LIVE');
          setLastMessageTime(now);
          setLastSyncFormatted(new Date().toLocaleTimeString());
          return;
        }

        if (payload.type === 'telemetry') {
          if (payload.sample_id && isDuplicateSample(payload.sample_id)) {
            return;
          }

          setSystemData(payload.system);
          setNetworkData(payload.network);
          if (payload.latency) {
            setLatencyData(payload.latency);
          }
          if (payload.health_score) {
            setHealthScore(payload.health_score);
          }
          if (payload.alerts_summary) {
            setAlertsSummary(payload.alerts_summary);
          }
          if (payload.devices) {
            setDeviceSummary(payload.devices);
          }
          if (payload.connections) {
            setConnectionSummary(payload.connections);
          }
          if (payload.protocols) {
            setProtocolSummary(payload.protocols);
          }
          setConnState('LIVE');
          setLastMessageTime(now);
          setLastSyncFormatted(new Date().toLocaleTimeString());

          const d = new Date(payload.network.timestamp * 1000);
          const newPoint: ChartDataPoint = {
            time: d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
            timestamp: payload.network.timestamp,
            download: payload.network.download_mbps,
            upload: payload.network.upload_mbps,
            status: payload.network.status
          };

          setLiveChartPoints(prev => [...prev, newPoint].slice(-maxLivePoints));

          const latencyMs = payload.latency?.latency_last_ms ?? payload.latency?.latency_avg_ms;
          const cpuPct = payload.system?.cpu?.usage_percent;
          setMetricHistory(prev => ({
            latency: typeof latencyMs === 'number' ? [...prev.latency, latencyMs].slice(-maxLivePoints) : prev.latency,
            cpu: typeof cpuPct === 'number' ? [...prev.cpu, cpuPct].slice(-maxLivePoints) : prev.cpu,
          }));
        }
      } catch (err) {
        console.error('[useTelemetry] Parsing error:', err);
      }
    };

    socket.onclose = (event) => {
      // Ignore close events from a socket that has already been replaced.
      // Without this guard, reconnect()'s explicit close would null out the new
      // socket reference and schedule a duplicate connection.
      if (wsRef.current !== socket) return;

      setConnState('OFFLINE');
      wsRef.current = null;

      // 1008 = policy violation (auth rejected). Don't hammer the server with
      // reconnect attempts when the key is missing/invalid; the user must save
      // a key (which triggers an explicit reconnect) or press reconnect.
      if (event.code === 1008) {
        setConnIssue('auth');
        setNextRetryAt(null);
        return;
      }

      setConnIssue('unreachable');
      scheduleRetry();
    };

    socket.onerror = () => {
      if (wsRef.current === socket) socket.close();
    };
  }, [isDuplicateSample, maxLivePoints, scheduleRetry]);

  useEffect(() => {
    connectRef.current = connectWebSocket;
  }, [connectWebSocket]);

  const reconnect = useCallback(() => {
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    setNextRetryAt(null);
    reconnectAttemptRef.current = 0;
    // Detach the old socket before closing so its onclose handler is ignored,
    // then refresh the REST snapshot and open a fresh authenticated stream.
    const old = wsRef.current;
    wsRef.current = null;
    if (old) old.close();
    fetchInitialSnapshot();
    void connectWebSocket();
  }, [connectWebSocket, fetchInitialSnapshot]);

  useEffect(() => {
    const watchdog = setInterval(() => {
      if (connState === 'LIVE' && lastMessageTime) {
        const elapsedMs = Date.now() - lastMessageTime;
        if (elapsedMs > 9000) {
          setConnState('OFFLINE');
        } else if (elapsedMs > 4500) {
          setConnState('DELAYED');
        }
      }
    }, 1000);
    return () => clearInterval(watchdog);
  }, [connState, lastMessageTime]);

  useEffect(() => {
    fetchInitialSnapshot();
    void connectWebSocket();

    return () => {
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (wsRef.current) wsRef.current.close();
    };
  }, [connectWebSocket, fetchInitialSnapshot]);

  const activeInterfaceName = networkData?.interfaces?.find(i => i.is_up && (i.download_mbps || i.bytes_recv > 0))?.name 
    || systemData?.interfaces?.find(i => i.is_up)?.name 
    || null;

  return {
    systemData,
    networkData,
    latencyData,
    healthScore,
    alertsSummary,
    deviceSummary,
    connectionSummary,
    protocolSummary,
    connState,
    connIssue,
    nextRetryAt,
    metricHistory,
    lastMessageTime,
    lastSyncFormatted,
    liveChartPoints,
    reconnect,
    activeInterfaceName
  };
}
