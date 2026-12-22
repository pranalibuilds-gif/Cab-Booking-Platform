"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Clock3, LocateFixed, MapPin, RotateCcw, ShieldCheck, Sparkles } from "lucide-react";
import { AuthGuard } from "@/components/AuthGuard";
import { MapPanel, type MapMarker } from "@/components/MapPanel";
import { PaymentForm } from "@/components/PaymentForm";
import { RatingForm } from "@/components/RatingForm";
import { TripRoute } from "@/components/TripRoute";
import { useAuth } from "@/context/AuthContext";
import { useWebSocket } from "@/hooks/useWebSocket";
import { ApiError, api } from "@/lib/api";
import type { Coordinate, EventEnvelope, PaymentSummary, Ride, RideBooking, RideEstimate } from "@/lib/types";

const cities = [
  { name: "San Francisco", pickup: { lat: 37.7749, lng: -122.4194 }, dropoff: { lat: 37.7849, lng: -122.4094 } },
  { name: "New York", pickup: { lat: 40.7128, lng: -74.006 }, dropoff: { lat: 40.7228, lng: -73.996 } },
  { name: "Chicago", pickup: { lat: 41.8781, lng: -87.6298 }, dropoff: { lat: 41.8881, lng: -87.6198 } },
];

const progress = ["PENDING_PAYMENT", "REQUESTED", "ACCEPTED", "DRIVER_ARRIVED", "IN_PROGRESS", "COMPLETED"] as const;
const progressLabels = ["Authorize", "Finding driver", "Driver matched", "At pickup", "On the way", "Complete"];
const initialCenter = cities[0].pickup;

function coordinateLabel(point: Coordinate) {
  return `Map pin ${point.lat.toFixed(5)}, ${point.lng.toFixed(5)}`;
}

function statusClass(status: Ride["status"]) {
  if (status === "COMPLETED") return "status-pill status-live";
  if (status === "CANCELLED") return "status-pill status-danger";
  if (status === "PENDING_PAYMENT") return "status-pill status-warning";
  return "status-pill";
}

function RiderDashboard() {
  const { user } = useAuth();
  const router = useRouter();
  const [pickup, setPickup] = useState<Coordinate | null>(null);
  const [dropoff, setDropoff] = useState<Coordinate | null>(null);
  const [pickupAddress, setPickupAddress] = useState("");
  const [dropoffAddress, setDropoffAddress] = useState("");
  const [estimate, setEstimate] = useState<RideEstimate | null>(null);
  const [activeRide, setActiveRide] = useState<Ride | null>(null);
  const [booking, setBooking] = useState<RideBooking | null>(null);
  const [driverLocation, setDriverLocation] = useState<Coordinate | null>(null);
  const [completedPayment, setCompletedPayment] = useState<PaymentSummary | null>(null);
  const [completedPaymentError, setCompletedPaymentError] = useState("");
  const [hasRated, setHasRated] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const loadActive = useCallback(async () => {
    try {
      const ride = await api.activeRide();
      setActiveRide(ride);
      setEstimate(null);
      setPickup({ lat: ride.pickup_lat, lng: ride.pickup_lng });
      setDropoff({ lat: ride.dropoff_lat, lng: ride.dropoff_lng });
      setPickupAddress(ride.pickup_address);
      setDropoffAddress(ride.dropoff_address);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 404) {
        setActiveRide((current) =>
          current && ["COMPLETED", "CANCELLED"].includes(current.status) ? current : null,
        );
        return;
      }
      setError(reason instanceof Error ? reason.message : "Could not load active ride");
    }
  }, []);

  const onSocketEvent = useCallback((event: EventEnvelope) => {
    const payload = event.payload as Record<string, unknown>;
    if (event.type === "connection.ready") {
      const ride = payload.active_ride as Ride | null;
      if (ride) setActiveRide(ride);
      const location = payload.driver_location as Coordinate | null;
      if (location) setDriverLocation(location);
    } else if (event.type === "ride.accepted") {
      setActiveRide(payload as unknown as Ride);
      const location = payload.driver_location as Coordinate | undefined;
      if (location) setDriverLocation(location);
      setNotice("A driver accepted your ride. Live updates are on.");
    } else if (event.type === "ride.status_updated") {
      const ride = payload.ride as Ride | undefined;
      if (ride) setActiveRide(ride);
      else if (payload.status && typeof payload.status === "string") {
        setActiveRide((current) => current ? { ...current, status: payload.status as Ride["status"] } : current);
      }
    } else if (event.type === "driver.location_updated") {
      const lat = payload.lat;
      const lng = payload.lng;
      if (typeof lat === "number" && typeof lng === "number") setDriverLocation({ lat, lng });
    }
  }, []);

  const socket = useWebSocket("RIDER", Boolean(user), onSocketEvent);

  useEffect(() => {
    const timer = setTimeout(() => void loadActive(), 0);
    return () => clearTimeout(timer);
  }, [loadActive]);

  useEffect(() => {
    if (!activeRide || ["COMPLETED", "CANCELLED"].includes(activeRide.status)) return;
    const timer = setInterval(() => void loadActive(), 4000);
    return () => clearInterval(timer);
  }, [activeRide, loadActive]);

  useEffect(() => {
    if (!pickup || !dropoff || activeRide) return;
    let disposed = false;
    const timer = setTimeout(() => {
      api.estimate(pickup, dropoff)
        .then((result) => { if (!disposed) setEstimate(result); })
        .catch((reason) => { if (!disposed) setError(reason instanceof Error ? reason.message : "Estimate unavailable"); });
    }, 350);
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [pickup, dropoff, activeRide]);

  useEffect(() => {
    if (activeRide?.status !== "COMPLETED") return;
    let active = true;
    void api.payment(activeRide.id)
      .then((payment) => { if (active) setCompletedPayment(payment); })
      .catch((reason) => {
        if (active) setCompletedPaymentError(reason instanceof Error ? reason.message : "Could not load payment summary");
      });
    void api.myReview(activeRide.id)
      .then((review) => { if (active) setHasRated(review !== null); })
      .catch((reason) => {
        if (active) setError(reason instanceof Error ? reason.message : "Could not load rating status");
      });
    return () => { active = false; };
  }, [activeRide?.id, activeRide?.status]);

  const center = activeRide
    ? { lat: activeRide.pickup_lat, lng: activeRide.pickup_lng }
    : pickup ?? initialCenter;

  const markers = useMemo<MapMarker[]>(() => {
    if (activeRide) {
      const points: MapMarker[] = [
        { lat: activeRide.pickup_lat, lng: activeRide.pickup_lng, kind: "pickup", label: "Pickup" },
        { lat: activeRide.dropoff_lat, lng: activeRide.dropoff_lng, kind: "dropoff", label: "Drop-off" },
      ];
      if (driverLocation) points.push({ ...driverLocation, kind: "driver", label: "Your driver" });
      return points;
    }
    const points: MapMarker[] = [];
    if (pickup) points.push({ ...pickup, kind: "pickup", label: "Pickup" });
    if (dropoff) points.push({ ...dropoff, kind: "dropoff", label: "Drop-off" });
    return points;
  }, [activeRide, driverLocation, pickup, dropoff]);

  function choosePoint(point: Coordinate) {
    setError("");
    setEstimate(null);
    if (!pickup || dropoff) {
      setPickup(point);
      setDropoff(null);
      setPickupAddress(coordinateLabel(point));
      setDropoffAddress("");
    } else {
      setDropoff(point);
      setDropoffAddress(coordinateLabel(point));
    }
  }

  function selectCity(city: (typeof cities)[number]) {
    setPickup(city.pickup);
    setDropoff(city.dropoff);
    setPickupAddress(`${city.name} pickup`);
    setDropoffAddress(`${city.name} drop-off`);
    setEstimate(null);
    setError("");
  }

  async function book() {
    if (!pickup || !dropoff || !pickupAddress.trim() || !dropoffAddress.trim()) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.bookRide({
        pickup,
        pickup_address: pickupAddress,
        dropoff,
        dropoff_address: dropoffAddress,
      });
      setBooking(result);
      setActiveRide(result);
      setCompletedPayment(null);
      setCompletedPaymentError("");
      setHasRated(null);
      setNotice("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not create ride");
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!activeRide) return;
    setBusy(true);
    setError("");
    try {
      const cancelled = await api.cancelRide(activeRide.id, "Cancelled from rider dashboard");
      setActiveRide(cancelled);
      setBooking(null);
      setNotice("Your ride has been cancelled and the card authorization released.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not cancel ride");
    } finally {
      setBusy(false);
    }
  }

  const mapReadOnly = Boolean(activeRide);
  const progressIndex = activeRide ? progress.indexOf(activeRide.status as (typeof progress)[number]) : -1;

  return (
    <main className="page-wrap">
      <div className="page-heading">
        <div>
          <p className="eyebrow">RIDER SPACE</p>
          <h1>{activeRide ? "Your ride, in view." : "Where to today?"}</h1>
          <p className="subtitle">A little less waiting. A lot more getting there.</p>
        </div>
        <span className={`connection ${socket.status}`}><i /> {socket.status === "connected" ? "Live connection" : socket.status === "connecting" ? "Connecting live updates" : "Reconnecting"}</span>
      </div>

      <div className="layout-grid">
        <section className="card card-pad">
          <div className="card-title">
            <div><h2>{activeRide ? "Trip map" : "Choose your route"}</h2><p>{activeRide ? "Your pickup, destination, and driver updates." : "Click the map to add a pickup, then a drop-off."}</p></div>
            {!activeRide && <button className="icon-button" aria-label="Reset route" title="Reset route" onClick={() => { setPickup(null); setDropoff(null); setPickupAddress(""); setDropoffAddress(""); setEstimate(null); }}><RotateCcw size={17} /></button>}
          </div>
          <div className="map-shell">
            <MapPanel
              center={center}
              markers={markers}
              onPick={choosePoint}
              interactive={!mapReadOnly}
              routeGeometry={activeRide?.route_geometry ?? estimate?.route_geometry}
            />
          </div>
          <div className="map-caption">
            <span className="map-legend">
              <span className="legend-item"><i className="legend-dot" style={{ "--dot": "#7d5cff" } as React.CSSProperties} /> Pickup</span>
              <span className="legend-item"><i className="legend-dot" style={{ "--dot": "#ee6c4d" } as React.CSSProperties} /> Drop-off</span>
              {activeRide?.driver_id && <span className="legend-item"><i className="legend-dot" style={{ "--dot": "#13a985" } as React.CSSProperties} /> Driver</span>}
            </span>
            {!activeRide && <span><LocateFixed size={13} style={{ verticalAlign: "middle" }} /> Pin selection is approximate</span>}
          </div>
        </section>

        <section className="stack">
          {activeRide ? (
            <article className="card card-pad">
              <div className="card-title">
                <div><p className="eyebrow">RIDE TRACKER</p><h2>Ride in progress</h2></div>
                <span className={statusClass(activeRide.status)}><i className="status-dot" />{activeRide.status.replaceAll("_", " ")}</span>
              </div>
              <div className="stepper">
                {progress.map((status, index) => (
                  <div className={`step ${index < progressIndex ? "done" : ""} ${index === progressIndex ? "current" : ""}`} key={status}>
                    <span>{progressLabels[index]}</span>
                  </div>
                ))}
              </div>
              <TripRoute
                pickup={{ pickup_address: activeRide.pickup_address, pickup_lat: activeRide.pickup_lat, pickup_lng: activeRide.pickup_lng }}
                dropoff={{ dropoff_address: activeRide.dropoff_address, dropoff_lat: activeRide.dropoff_lat, dropoff_lng: activeRide.dropoff_lng }}
              />
              <div className="metric-row" style={{ marginTop: 16 }}>
                <div className="metric"><span>Estimated trip</span><strong>{activeRide.estimated_distance_km.toFixed(1)} km</strong></div>
                <div className="metric"><span>ETA</span><strong>{Math.round(activeRide.estimated_duration_mins)} min</strong></div>
                <div className="metric metric-wide"><span>{activeRide.status === "COMPLETED" ? "Final fare" : "Estimated fare"}</span><strong>${Number(activeRide.final_fare ?? activeRide.estimated_fare).toFixed(2)}</strong></div>
              </div>
              {notice && <p className="success-note">{notice}</p>}
              {activeRide.status === "PENDING_PAYMENT" && booking ? (
                <PaymentForm
                  clientSecret={booking.client_secret}
                  onAuthorized={() => {
                    setNotice("Card authorized. We’re confirming the hold and matching you with a driver.");
                    void loadActive();
                  }}
                />
              ) : activeRide.status === "PENDING_PAYMENT" ? (
                <div className="notice" style={{ marginTop: 14 }}>This ride is waiting for card authorization. Re-open the booking in this browser session to confirm payment, or cancel to release the pending hold.</div>
              ) : null}
              {activeRide.status === "COMPLETED" && (
                <section className="receipt-summary" aria-label="Trip and payment summary">
                  <p className="eyebrow">TRIP &amp; PAYMENT SUMMARY</p>
                  <div className="metric-row">
                    <div className="metric"><span>Estimated fare</span><strong>${Number(activeRide.estimated_fare).toFixed(2)}</strong></div>
                    <div className="metric"><span>Final fare</span><strong>${Number(activeRide.final_fare ?? activeRide.estimated_fare).toFixed(2)}</strong></div>
                    <div className="metric"><span>Payment status</span><strong>{completedPayment?.status ?? (completedPaymentError ? "Unavailable" : "Loading…")}</strong></div>
                    <div className="metric"><span>Rating</span><strong>{hasRated === null ? "Loading…" : hasRated ? "Submitted" : "Not submitted"}</strong></div>
                  </div>
                  {completedPaymentError && <p className="form-error">{completedPaymentError}</p>}
                </section>
              )}
              {activeRide.status === "COMPLETED" && hasRated === false && (
                <RatingForm rideId={activeRide.id} person="driver" onSubmitted={() => setHasRated(true)} />
              )}
              {activeRide.status !== "COMPLETED" && activeRide.status !== "CANCELLED" && (
                <button className="button button-danger button-full" style={{ marginTop: 16 }} onClick={cancel} disabled={busy || activeRide.status === "IN_PROGRESS"}>
                  {busy ? "Cancelling…" : "Cancel ride"}
                </button>
              )}
              {activeRide.status === "CANCELLED" && <p className="notice" style={{ marginTop: 14 }}>Ride cancelled. You can book another trip when you’re ready.</p>}
              <button className="button button-outline button-full" style={{ marginTop: 9 }} onClick={() => router.push("/history")}>View trip receipt</button>
            </article>
          ) : (
            <>
              <article className="card card-pad">
                <div className="card-title"><div><h2>Your route</h2><p>Start with a favorite city or tap the map.</p></div><MapPin size={18} color="#7658ef" /></div>
                <div className="city-buttons" style={{ marginBottom: 18 }}>
                  {cities.map((city) => <button key={city.name} className="chip-button" onClick={() => selectCity(city)}>{city.name}</button>)}
                </div>
                <TripRoute
                  pickup={{ pickup_address: pickupAddress || "Choose a pickup point", pickup_lat: pickup?.lat ?? 0, pickup_lng: pickup?.lng ?? 0 }}
                  dropoff={{ dropoff_address: dropoffAddress || "Choose a destination", dropoff_lat: dropoff?.lat ?? 0, dropoff_lng: dropoff?.lng ?? 0 }}
                />
                {pickup && <div className="field" style={{ marginTop: 16 }}><label htmlFor="pickup-address">Pickup label</label><input id="pickup-address" className="text-input" value={pickupAddress} onChange={(event) => setPickupAddress(event.target.value)} /></div>}
                {dropoff && <div className="field"><label htmlFor="dropoff-address">Destination label</label><input id="dropoff-address" className="text-input" value={dropoffAddress} onChange={(event) => setDropoffAddress(event.target.value)} /></div>}
              </article>
              <article className="card card-pad">
                <div className="card-title"><div><h2>Trip estimate</h2><p>Transparent pricing before you book.</p></div><Sparkles size={18} color="#7658ef" /></div>
                {estimate ? (
                  <>
                    <div className="fare-box">
                      <div className="fare-line"><span>Estimated fare</span><strong>{estimate.currency.toUpperCase()} {Number(estimate.estimated_fare).toFixed(2)}</strong></div>
                      <div className="metric-row" style={{ marginTop: 13 }}>
                        <div className="metric"><span>Distance</span><strong>{estimate.estimated_distance_km.toFixed(1)} km</strong></div>
                        <div className="metric"><span>Estimated time</span><strong>{Math.round(estimate.estimated_duration_mins)} min</strong></div>
                      </div>
                    </div>
                    <div className="notice" style={{ marginTop: 12 }}><ShieldCheck size={14} style={{ verticalAlign: "middle" }} /> Your card is authorized now and charged only after your trip.</div>
                    <button className="button button-primary button-full" style={{ marginTop: 14 }} onClick={book} disabled={busy || !pickupAddress.trim() || !dropoffAddress.trim()}>
                      {busy ? "Preparing secure booking…" : "Continue to card authorization"}
                    </button>
                  </>
                ) : (
                  <div className="empty-state" style={{ padding: "20px 10px" }}>
                    <div className="empty-icon"><Clock3 size={20} /></div>
                    <h3>Estimate appears here</h3>
                    <p>Select two points on the map to see distance, ETA, and fare.</p>
                  </div>
                )}
              </article>
            </>
          )}
          {error && <p className="form-error">{error}</p>}
        </section>
      </div>
    </main>
  );
}

export default function RiderPage() {
  return <AuthGuard role="RIDER"><RiderDashboard /></AuthGuard>;
}
