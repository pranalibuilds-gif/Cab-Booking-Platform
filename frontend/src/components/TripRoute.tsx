import type { Ride } from "@/lib/types";

export function TripRoute({
  pickup,
  dropoff,
}: {
  pickup: Pick<Ride, "pickup_address" | "pickup_lat" | "pickup_lng">;
  dropoff: Pick<Ride, "dropoff_address" | "dropoff_lat" | "dropoff_lng">;
}) {
  return (
    <div>
      <div className="route-point">
        <div className="route-line"><span className="route-circle" /><span className="route-stem" /></div>
        <div className="route-copy">
          <small>PICKUP</small>
          <p>{pickup.pickup_address}</p>
          <p className="coordinates">{pickup.pickup_lat.toFixed(5)}, {pickup.pickup_lng.toFixed(5)}</p>
        </div>
      </div>
      <div className="route-point">
        <div className="route-line"><span className="route-circle end" /></div>
        <div className="route-copy">
          <small>DROP-OFF</small>
          <p>{dropoff.dropoff_address}</p>
          <p className="coordinates">{dropoff.dropoff_lat.toFixed(5)}, {dropoff.dropoff_lng.toFixed(5)}</p>
        </div>
      </div>
    </div>
  );
}
