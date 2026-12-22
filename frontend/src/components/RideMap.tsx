"use client";

import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import type { Coordinate, RouteGeometry } from "@/lib/types";
import type { LayerGroup, Map as LeafletMap } from "leaflet";
import type { MapMarker } from "@/components/MapPanel";

export default function RideMap({
  center,
  markers,
  onPick,
  interactive,
  routeGeometry,
}: {
  center: Coordinate;
  markers: MapMarker[];
  onPick?: (point: Coordinate) => void;
  interactive: boolean;
  routeGeometry?: RouteGeometry | null;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<LeafletMap | null>(null);
  const layersRef = useRef<LayerGroup | null>(null);
  const onPickRef = useRef(onPick);
  const centerRef = useRef(center);
  const interactiveRef = useRef(interactive);
  const initializedRef = useRef(false);

  useEffect(() => {
    onPickRef.current = onPick;
    centerRef.current = center;
    interactiveRef.current = interactive;
  }, [onPick, center, interactive]);

  useEffect(() => {
    let cancelled = false;
    let clickHandler: ((event: { latlng: { lat: number; lng: number } }) => void) | null = null;
    void import("leaflet").then((L) => {
      if (cancelled || !hostRef.current || initializedRef.current) return;
      const map = L.map(hostRef.current, {
        zoomControl: false,
        scrollWheelZoom: true,
        dragging: true,
      }).setView([centerRef.current.lat, centerRef.current.lng], 13);
      L.control.zoom({ position: "bottomright" }).addTo(map);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        maxZoom: 19,
      }).addTo(map);
      const layers = L.layerGroup().addTo(map);
      clickHandler = (event) => {
        if (interactiveRef.current) onPickRef.current?.({ lat: event.latlng.lat, lng: event.latlng.lng });
      };
      map.on("click", clickHandler);
      mapRef.current = map;
      layersRef.current = layers;
      initializedRef.current = true;
    });
    return () => {
      cancelled = true;
      if (mapRef.current && clickHandler) mapRef.current.off("click", clickHandler);
      mapRef.current?.remove();
      mapRef.current = null;
      layersRef.current = null;
      initializedRef.current = false;
    };
    // The map initializes once; changing props are handled by the effects below.
  }, []);

  useEffect(() => {
    mapRef.current?.setView([center.lat, center.lng], mapRef.current.getZoom());
  }, [center.lat, center.lng]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((L) => {
      if (cancelled || !layersRef.current) return;
      const layers = layersRef.current;
      layers.clearLayers();
      const points: [number, number][] = [];
      for (const marker of markers) {
        const color = {
          pickup: "#7d5cff",
          dropoff: "#ee6c4d",
          driver: "#13a985",
          offer: "#f1ad32",
        }[marker.kind];
        const pin = L.divIcon({
          className: "map-pin-wrap",
          html: `<span class="map-pin map-pin-${marker.kind}" style="--pin-color:${color}"></span>`,
          iconSize: [24, 24],
          iconAnchor: [12, 12],
        });
        L.marker([marker.lat, marker.lng], { icon: pin })
          .bindTooltip(marker.label, { direction: "top", offset: [0, -8] })
          .addTo(layers);
        points.push([marker.lat, marker.lng]);
      }
      const routePoints = routeGeometry?.type === "LineString"
        ? routeGeometry.coordinates
          .filter(([lng, lat]) => Number.isFinite(lat) && Number.isFinite(lng))
          .map(([lng, lat]) => [lat, lng] as [number, number])
        : [];
      if (routePoints.length > 1) {
        L.polyline(routePoints, {
          color: "#7d5cff",
          weight: 4,
          opacity: 0.9,
        }).addTo(layers);
      } else if (points.length > 1) {
        L.polyline(points, {
          color: "#7d5cff",
          weight: 3,
          opacity: 0.8,
          dashArray: "7 9",
        }).addTo(layers);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [markers, routeGeometry]);

  useEffect(() => {
    mapRef.current?.getContainer().classList.toggle("map-readonly", !interactive);
  }, [interactive]);

  return <div className="map-canvas" ref={hostRef} aria-label="Interactive city map" />;
}
