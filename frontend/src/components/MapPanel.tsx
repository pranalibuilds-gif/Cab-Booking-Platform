"use client";

import dynamic from "next/dynamic";
import type { Coordinate, RouteGeometry } from "@/lib/types";

const RideMap = dynamic(() => import("@/components/RideMap"), {
  ssr: false,
  loading: () => <div className="map-loading">Loading city map…</div>,
});

export type MapMarker = Coordinate & {
  label: string;
  kind: "pickup" | "dropoff" | "driver" | "offer";
};

export function MapPanel({
  center,
  markers,
  onPick,
  interactive = true,
  routeGeometry,
}: {
  center: Coordinate;
  markers: MapMarker[];
  onPick?: (point: Coordinate) => void;
  interactive?: boolean;
  routeGeometry?: RouteGeometry | null;
}) {
  return (
    <RideMap
      center={center}
      markers={markers}
      onPick={onPick}
      interactive={interactive}
      routeGeometry={routeGeometry}
    />
  );
}
