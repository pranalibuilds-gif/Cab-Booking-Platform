"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CarFront, CircleHelp, Navigation, Pencil, Radio, Save, ShieldCheck, Siren, Wifi } from "lucide-react";
import { AuthGuard } from "@/components/AuthGuard";
import { MapPanel, type MapMarker } from "@/components/MapPanel";
import { RatingForm } from "@/components/RatingForm";
import { TripRoute } from "@/components/TripRoute";
import { useAuth } from "@/context/AuthContext";
import { useWebSocket } from "@/hooks/useWebSocket";
import { ApiError, api } from "@/lib/api";
import type { Coordinate, DriverProfile, EventEnvelope, Ride } from "@/lib/types";

const startLocation = { lat: 37.7749, lng: -122.4194 };

function eventRide(payload: Record<string, unknown>): Ride {
  const id = payload.ride_id ?? payload.id;
  return { ...payload, id: String(id) } as Ride;
}

function DriverDashboard() {
  const { user } = useAuth();
  const [profile, setProfile] = useState<DriverProfile | null>(null);
  const [activeRide, setActiveRide] = useState<Ride | null>(null);
  const [offers, setOffers] = useState<Ride[]>([]);
  const [location, setLocation] = useState<Coordinate>(startLocation);
  const locationRef = useRef(location);
  const [vehicle, setVehicle] = useState({
    vehicle_make: "",
    vehicle_model: "",
    vehicle_color: "",
    license_plate: "",
  });
  const [editing, setEditing] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const setCurrentLocation = useCallback((point: Coordinate) => {
    locationRef.current = point;
    setLocation(point);
  }, []);

  const onSocketEvent = useCallback((event: EventEnvelope) => {
    const payload = event.payload as Record<string, unknown>;
    if (event.type === "connection.ready") {
      const ride = payload.active_ride as Ride | null;
      if (ride) setActiveRide(ride);
    } else if (event.type === "ride.offer") {
      const offer = eventRide(payload);
      setOffers((current) => current.some((item) => item.id === offer.id) ? current : [offer, ...current]);
    } else if (event.type === "ride.offer_closed") {
      const rideId = String(payload.ride_id ?? "");
      setOffers((current) => current.filter((ride) => ride.id !== rideId));
    } else if (event.type === "ride.accepted") {
      setActiveRide(eventRide(payload));
      setOffers((current) => current.filter((ride) => ride.id !== String(payload.ride_id ?? "")));
    } else if (event.type === "ride.status_updated") {
      const ride = payload.ride as Ride | undefined;
      if (ride) setActiveRide((current) => current?.id === ride.id ? ride : current);
    }
  }, []);

  const { status: socketStatus, send: sendSocket } = useWebSocket(
    "DRIVER",
    Boolean(user && profile?.is_online),
    onSocketEvent,
  );

  useEffect(() => {
    let active = true;
    api.driverProfile()
      .then((result) => {
        if (!active) return;
        setProfile(result);
        setEditing(false);
        setVehicle({
          vehicle_make: result.vehicle_make,
          vehicle_model: result.vehicle_model,
          vehicle_color: result.vehicle_color,
          license_plate: result.license_plate,
        });
      })
      .catch((reason) => {
        if (!active) return;
        if (!(reason instanceof ApiError && reason.status === 404)) {
          setError(reason instanceof Error ? reason.message : "Could not load driver profile");
        }
      });
    api.activeRide()
      .then((ride) => {
        if (active) {
          setActiveRide(ride);
          setCurrentLocation({ lat: ride.pickup_lat, lng: ride.pickup_lng });
        }
      })
      .catch((reason) => {
        if (active && !(reason instanceof ApiError && reason.status === 404)) {
          setError(reason instanceof Error ? reason.message : "Could not load active trip");
        }
      });
    return () => { active = false; };
  }, [setCurrentLocation]);

  useEffect(() => {
    if (!activeRide || ["COMPLETED", "CANCELLED"].includes(activeRide.status)) return;
    const interval = setInterval(() => {
      api.activeRide()
        .then(setActiveRide)
        .catch((reason) => {
          if (!(reason instanceof ApiError && reason.status === 404)) {
            setError(reason instanceof Error ? reason.message : "Could not refresh active trip");
          }
        });
    }, 5000);
    return () => clearInterval(interval);
  }, [activeRide]);

  useEffect(() => {
    if (!simulating || !activeRide || !profile?.is_online) return;
    if (!["ACCEPTED", "DRIVER_ARRIVED", "IN_PROGRESS"].includes(activeRide.status)) return;
    const target = activeRide.status === "IN_PROGRESS"
      ? { lat: activeRide.dropoff_lat, lng: activeRide.dropoff_lng }
      : { lat: activeRide.pickup_lat, lng: activeRide.pickup_lng };
    const timer = setInterval(() => {
      const current = locationRef.current;
      const deltaLat = target.lat - current.lat;
      const deltaLng = target.lng - current.lng;
      const next = {
        lat: Math.abs(deltaLat) < 0.00008 ? target.lat : current.lat + deltaLat * 0.2,
        lng: Math.abs(deltaLng) < 0.00008 ? target.lng : current.lng + deltaLng * 0.2,
      };
      setCurrentLocation(next);
      sendSocket({
        type: "driver.location_update",
        payload: next,
      });
    }, 2000);
    return () => clearInterval(timer);
  }, [simulating, activeRide, profile?.is_online, sendSocket, setCurrentLocation]);

  const markers = useMemo<MapMarker[]>(() => {
    const points: MapMarker[] = [{ ...location, label: "You", kind: "driver" }];
    if (activeRide && !["COMPLETED", "CANCELLED"].includes(activeRide.status)) {
      points.push(
        { lat: activeRide.pickup_lat, lng: activeRide.pickup_lng, label: "Pickup", kind: "pickup" },
        { lat: activeRide.dropoff_lat, lng: activeRide.dropoff_lng, label: "Drop-off", kind: "dropoff" },
      );
    } else if (offers[0]) {
      points.push({ lat: offers[0].pickup_lat, lng: offers[0].pickup_lng, label: "Ride pickup", kind: "offer" });
    }
    return points;
  }, [location, activeRide, offers]);

  async function saveProfile(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = profile
        ? await api.updateDriverProfile(vehicle)
        : await api.createDriverProfile(vehicle);
      setProfile(result);
      setEditing(false);
      setMessage("Vehicle profile saved.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save vehicle profile");
    } finally {
      setBusy(false);
    }
  }

  async function toggleAvailability() {
    if (!profile) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.setAvailability(!profile.is_online, location);
      setProfile(result);
      setMessage(result.is_online ? "You’re online and ready for ride offers." : "You’re offline.");
      if (!result.is_online) setSimulating(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not update availability");
    } finally {
      setBusy(false);
    }
  }

  async function accept(ride: Ride) {
    setBusy(true);
    setError("");
    try {
      const accepted = await api.rideAction(ride.id, "accept");
      setActiveRide(accepted);
      setOffers((current) => current.filter((offer) => offer.id !== ride.id));
      setMessage("Ride accepted. Head to the pickup point.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not accept ride");
      if (reason instanceof ApiError && reason.status === 409) {
        setOffers((current) => current.filter((offer) => offer.id !== ride.id));
      }
    } finally {
      setBusy(false);
    }
  }

  async function perform(action: "arrive" | "start" | "complete") {
    if (!activeRide) return;
    setBusy(true);
    setError("");
    try {
      const updated = await api.rideAction(activeRide.id, action);
      setActiveRide(updated);
      setMessage(action === "complete" ? "Trip complete. Your rider can now leave a rating." : "Trip status updated.");
      if (action === "complete") setSimulating(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not update trip");
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!activeRide) return;
    setBusy(true);
    setError("");
    try {
      const updated = await api.cancelRide(activeRide.id, "Cancelled by driver");
      setActiveRide(updated.status === "REQUESTED" ? null : updated);
      setSimulating(false);
      setMessage(updated.status === "REQUESTED"
        ? "Ride returned to dispatch. Your availability has been restored."
        : "Trip cancelled.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not cancel trip");
    } finally {
      setBusy(false);
    }
  }

  const onPick = useCallback((point: Coordinate) => {
    setCurrentLocation(point);
    if (profile?.is_online) {
      sendSocket({ type: "driver.location_update", payload: point });
    }
  }, [profile?.is_online, setCurrentLocation, sendSocket]);

  return (
    <main className="page-wrap">
      <div className="page-heading">
        <div>
          <p className="eyebrow">DRIVER SPACE</p>
          <h1>Good morning, {user?.full_name.split(" ")[0]}.</h1>
          <p className="subtitle">Your next pickup is just around the corner.</p>
        </div>
        <span className={`connection ${socketStatus}`}><i /> {socketStatus === "connected" ? "Live connection" : profile?.is_online ? "Connecting live updates" : "Offline"}</span>
      </div>
      <div className="layout-grid">
        <section className="card card-pad">
          <div className="card-title">
            <div><h2>Driver map</h2><p>{profile?.is_online ? "Tap to update your current location." : "Go online when you’re ready to drive."}</p></div>
            <Navigation size={18} color="#7658ef" />
          </div>
          <div className="map-shell">
            <MapPanel
              center={location}
              markers={markers}
              onPick={onPick}
              interactive={Boolean(profile?.is_online)}
              routeGeometry={activeRide?.route_geometry}
            />
          </div>
          <div className="map-caption">
            <span className="legend-item"><i className="legend-dot" style={{ "--dot": "#13a985" } as React.CSSProperties} /> Your current location</span>
            <span>{location.lat.toFixed(4)}, {location.lng.toFixed(4)}</span>
          </div>
          {profile && (
            <div className="ride-card-head" style={{ marginTop: 19, marginBottom: 0 }}>
              <span className="online-toggle">
                <i className="legend-dot" style={{ "--dot": profile.is_online ? "#13a985" : "#c5c6cc" } as React.CSSProperties} />
                {profile.is_online ? "You’re online" : "You’re offline"}
              </span>
              <button
                type="button"
                className={`toggle ${profile.is_online ? "on" : ""}`}
                aria-label={profile.is_online ? "Go offline" : "Go online"}
                disabled={busy || (!profile.is_online && !profile.is_verified)}
                onClick={toggleAvailability}
              />
            </div>
          )}
        </section>

        <section className="stack">
          {!profile || editing ? (
            <article className="card card-pad">
              <div className="card-title">
                <div><h2>{profile ? "Edit vehicle" : "Set up your vehicle"}</h2><p>Share the details riders use to recognize you.</p></div>
                <CarFront size={18} color="#7658ef" />
              </div>
              <form onSubmit={saveProfile}>
                {([
                  ["vehicle_make", "Make", "e.g. Toyota"],
                  ["vehicle_model", "Model", "e.g. Prius"],
                  ["vehicle_color", "Color", "e.g. Silver"],
                  ["license_plate", "License plate", "e.g. 8WAY123"],
                ] as const).map(([field, label, placeholder]) => (
                  <div className="field" key={field}>
                    <label htmlFor={field}>{label}</label>
                    <input id={field} required className="text-input" placeholder={placeholder} value={vehicle[field]} onChange={(event) => setVehicle({ ...vehicle, [field]: event.target.value })} />
                  </div>
                ))}
                {error && <p className="form-error">{error}</p>}
                <button className="button button-primary button-full" disabled={busy}><Save size={16} /> {busy ? "Saving…" : "Save vehicle profile"}</button>
                {profile && <button type="button" className="button button-outline button-full" style={{ marginTop: 8 }} onClick={() => setEditing(false)}>Keep existing profile</button>}
              </form>
            </article>
          ) : (
            <article className="card card-pad">
              <div className="card-title">
                <div><h2>Your vehicle</h2><p>What riders will see when you accept.</p></div>
                <button className="icon-button" aria-label="Edit vehicle profile" onClick={() => setEditing(true)}><Pencil size={16} /></button>
              </div>
              <div className="ride-card">
                <div className="ride-card-head"><h3>{profile.vehicle_color} {profile.vehicle_make} {profile.vehicle_model}</h3><span className="status-pill">{profile.license_plate}</span></div>
                <p className="muted" style={{ fontSize: 12, margin: 0 }}>{profile.is_verified ? "Verified driver profile" : "Profile verification required before going online"}</p>
              </div>
              {!profile.is_verified && <p className="notice" style={{ marginTop: 12 }}><ShieldCheck size={15} /> Your account needs verification before you can receive ride requests.</p>}
              {profile.is_verified && (
                <div className="ride-card-head" style={{ marginTop: 18, marginBottom: 0 }}>
                  <span className="online-toggle"><i className="legend-dot" style={{ "--dot": profile.is_online ? "#13a985" : "#c5c6cc" } as React.CSSProperties} />{profile.is_online ? "Available for rides" : "Not accepting rides"}</span>
                  <button type="button" className={`toggle ${profile.is_online ? "on" : ""}`} aria-label={profile.is_online ? "Go offline" : "Go online"} disabled={busy} onClick={toggleAvailability} />
                </div>
              )}
            </article>
          )}

          {profile?.is_online && (
            <article className="card card-pad">
              <div className="card-title">
                <div><h2>GPS simulator</h2><p>Walk your demo trip across the map.</p></div>
                <Radio size={18} color={simulating ? "#13a985" : "#999ba6"} />
              </div>
              <div className="notice">Updates location every 2 seconds over your authenticated WebSocket. The simulator follows the pickup, then the destination.</div>
              <button
                className={simulating ? "button button-quiet button-full" : "button button-dark button-full"}
                style={{ marginTop: 12 }}
                disabled={!activeRide || !["ACCEPTED", "DRIVER_ARRIVED", "IN_PROGRESS"].includes(activeRide.status)}
                onClick={() => setSimulating((current) => !current)}
              >
                {simulating ? "Stop GPS simulation" : "Simulate GPS movement"}
              </button>
              {!activeRide && <p className="muted" style={{ fontSize: 11, marginBottom: 0 }}>Accept a ride before starting the simulator.</p>}
            </article>
          )}

          {offers.map((offer) => (
            <article className="card card-pad driver-offer" key={offer.id}>
              <div className="card-title">
                <div><p className="eyebrow">NEW RIDE OFFER</p><h2>Pickup nearby</h2></div>
                <span className="offer-fare">${Number(offer.estimated_fare).toFixed(2)}</span>
              </div>
              <TripRoute
                pickup={{ pickup_address: offer.pickup_address, pickup_lat: offer.pickup_lat, pickup_lng: offer.pickup_lng }}
                dropoff={{ dropoff_address: offer.dropoff_address, dropoff_lat: offer.dropoff_lat, dropoff_lng: offer.dropoff_lng }}
              />
              <div className="metric-row" style={{ marginTop: 15 }}>
                <div className="metric"><span>Distance</span><strong>{offer.estimated_distance_km.toFixed(1)} km</strong></div>
                <div className="metric"><span>Trip time</span><strong>{Math.round(offer.estimated_duration_mins)} min</strong></div>
              </div>
              <button className="button button-primary button-full" style={{ marginTop: 14 }} disabled={busy || !profile?.is_online || Boolean(activeRide)} onClick={() => void accept(offer)}>
                Accept ride
              </button>
            </article>
          ))}

          {activeRide && (
            <article className="card card-pad">
              <div className="card-title">
                <div><p className="eyebrow">ACTIVE TRIP</p><h2>{activeRide.status.replaceAll("_", " ")}</h2></div>
                <span className="status-pill status-live"><i className="status-dot" />LIVE</span>
              </div>
              <TripRoute
                pickup={{ pickup_address: activeRide.pickup_address, pickup_lat: activeRide.pickup_lat, pickup_lng: activeRide.pickup_lng }}
                dropoff={{ dropoff_address: activeRide.dropoff_address, dropoff_lat: activeRide.dropoff_lat, dropoff_lng: activeRide.dropoff_lng }}
              />
              <div className="metric-row" style={{ marginTop: 15 }}>
                <div className="metric"><span>Distance</span><strong>{activeRide.estimated_distance_km.toFixed(1)} km</strong></div>
                <div className="metric"><span>Fare</span><strong>${Number(activeRide.final_fare ?? activeRide.estimated_fare).toFixed(2)}</strong></div>
              </div>
              {activeRide.status === "COMPLETED" ? (
                <RatingForm rideId={activeRide.id} person="rider" />
              ) : activeRide.status === "CANCELLED" ? (
                <div className="notice" style={{ marginTop: 12 }}>This ride was cancelled.</div>
              ) : (
                <div className="stack" style={{ marginTop: 14, gap: 8 }}>
                  {activeRide.status === "ACCEPTED" && <button className="button button-primary button-full" disabled={busy} onClick={() => void perform("arrive")}>Mark arrived</button>}
                  {activeRide.status === "DRIVER_ARRIVED" && <button className="button button-primary button-full" disabled={busy} onClick={() => void perform("start")}>Start trip</button>}
                  {activeRide.status === "IN_PROGRESS" && <button className="button button-primary button-full" disabled={busy} onClick={() => void perform("complete")}>Complete trip</button>}
                  {activeRide.status !== "IN_PROGRESS" && <button className="button button-danger button-full" disabled={busy} onClick={() => void cancel()}>Cancel ride</button>}
                </div>
              )}
            </article>
          )}
          {profile?.is_online && !activeRide && offers.length === 0 && (
            <article className="card card-pad">
              <div className="empty-state" style={{ padding: "20px 10px" }}>
                <div className="empty-icon"><Wifi size={20} /></div>
                <h3>Listening for nearby rides</h3>
                <p>Keep this dashboard open. New offers arrive here in real time.</p>
              </div>
            </article>
          )}
          {message && <p className="success-note">{message}</p>}
          {error && <p className="form-error">{error}</p>}
          {!profile && <p className="notice"><CircleHelp size={15} /> Add your vehicle profile to enable driver availability.</p>}
          {profile?.is_online && <p className="muted" style={{ margin: "0 4px", fontSize: 10 }}><Siren size={13} style={{ verticalAlign: "middle" }} /> Drive safely and follow local regulations.</p>}
        </section>
      </div>
    </main>
  );
}

export default function DriverPage() {
  return <AuthGuard role="DRIVER"><DriverDashboard /></AuthGuard>;
}
