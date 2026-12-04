"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getAccessToken } from "@/lib/api";
import { WS_URL } from "@/lib/config";
import type { EventEnvelope, UserRole } from "@/lib/types";

type SocketStatus = "connecting" | "connected" | "disconnected";

export function useWebSocket(
  role: UserRole,
  enabled: boolean,
  onEvent: (event: EventEnvelope) => void,
) {
  const [status, setStatus] = useState<SocketStatus>("disconnected");
  const socketRef = useRef<WebSocket | null>(null);
  const callbackRef = useRef(onEvent);
  const reconnectDelay = useRef(1000);

  useEffect(() => {
    callbackRef.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    const token = getAccessToken();
    if (!enabled || !token) return;
    let disposed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
    let heartbeat: ReturnType<typeof setInterval> | undefined;

    const connect = () => {
      if (disposed) return;
      setStatus("connecting");
      const socket = new WebSocket(
        `${WS_URL}/ws/${role.toLowerCase()}?token=${encodeURIComponent(token)}`,
      );
      socketRef.current = socket;
      socket.onopen = () => {
        reconnectDelay.current = 1000;
        setStatus("connected");
        heartbeat = setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: "ping", payload: {} }));
          }
        }, 25000);
      };
      socket.onmessage = (message) => {
        try {
          const event = JSON.parse(String(message.data)) as EventEnvelope;
          if (typeof event.type === "string" && event.payload) {
            callbackRef.current(event);
          }
        } catch {
          callbackRef.current({
            type: "client.parse_error",
            timestamp: new Date().toISOString(),
            payload: { detail: "Received an unreadable real-time message" },
          });
        }
      };
      socket.onerror = () => socket.close();
      socket.onclose = () => {
        if (heartbeat) clearInterval(heartbeat);
        if (socketRef.current === socket) socketRef.current = null;
        if (disposed) return;
        setStatus("disconnected");
        reconnectTimer = setTimeout(connect, reconnectDelay.current);
        reconnectDelay.current = Math.min(reconnectDelay.current * 2, 30000);
      };
    };

    connect();
    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (heartbeat) clearInterval(heartbeat);
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [enabled, role]);

  const send = useCallback((message: unknown) => {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(message));
      return true;
    }
    return false;
  }, []);

  return { status: enabled ? status : "disconnected", send };
}
