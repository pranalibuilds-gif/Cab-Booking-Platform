"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowDownRight, ArrowUpRight, CarTaxiFront, ReceiptText } from "lucide-react";
import { AuthGuard } from "@/components/AuthGuard";
import { RatingForm } from "@/components/RatingForm";
import { TripRoute } from "@/components/TripRoute";
import { useAuth } from "@/context/AuthContext";
import { api } from "@/lib/api";
import type { PaymentSummary, Review, Ride } from "@/lib/types";

function RideHistory() {
  const { user } = useAuth();
  const [rides, setRides] = useState<Ride[]>([]);
  const [payments, setPayments] = useState<Record<string, PaymentSummary>>({});
  const [paymentErrors, setPaymentErrors] = useState<Record<string, string>>({});
  const [reviews, setReviews] = useState<Record<string, Review | null>>({});
  const [reviewErrors, setReviewErrors] = useState<Record<string, string>>({});
  const [ratingSubmitted, setRatingSubmitted] = useState<Record<string, boolean>>({});
  const [expanded, setExpanded] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api.rideHistory()
      .then((result) => { if (active) setRides(result); })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "Could not load ride history"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  async function toggle(ride: Ride) {
    const rideId = ride.id;
    if (expanded === rideId) {
      setExpanded(null);
      return;
    }
    setExpanded(rideId);
    if (!payments[rideId] && !paymentErrors[rideId]) {
      try {
        const payment = await api.payment(rideId);
        setPayments((current) => ({ ...current, [rideId]: payment }));
      } catch (reason) {
        setPaymentErrors((current) => ({
          ...current,
          [rideId]: reason instanceof Error ? reason.message : "Payment details unavailable",
        }));
      }
    }
    if (
      ride.status === "COMPLETED" &&
      !Object.prototype.hasOwnProperty.call(reviews, rideId) &&
      !reviewErrors[rideId]
    ) {
      try {
        const review = await api.myReview(rideId);
        setReviews((current) => ({ ...current, [rideId]: review }));
      } catch (reason) {
        setReviewErrors((current) => ({
          ...current,
          [rideId]: reason instanceof Error ? reason.message : "Rating status unavailable",
        }));
      }
    }
  }

  return (
    <main className="page-wrap">
      <div className="page-heading">
        <div>
          <p className="eyebrow">YOUR WAYFARE JOURNAL</p>
          <h1>Every trip, remembered.</h1>
          <p className="subtitle">Ride details, payment summaries, and your reviews.</p>
        </div>
        <span className="status-pill">{rides.length} {rides.length === 1 ? "TRIP" : "TRIPS"}</span>
      </div>
      {error && <p className="form-error">{error}</p>}
      {loading ? (
        <div className="page-loading">Gathering your trip history…</div>
      ) : rides.length === 0 ? (
        <section className="card empty-state">
          <div className="empty-icon"><CarTaxiFront size={21} /></div>
          <h3>No rides just yet</h3>
          <p>Your completed and active trips will show up here.</p>
          {user?.role === "RIDER" && <Link className="button button-primary button-small" style={{ marginTop: 16 }} href="/rider">Book your first ride</Link>}
          {user?.role === "DRIVER" && <Link className="button button-primary button-small" style={{ marginTop: 16 }} href="/driver">Go to driver desk</Link>}
        </section>
      ) : (
        <section className="history-list">
          {rides.map((ride) => {
            const isExpanded = expanded === ride.id;
            const paid = payments[ride.id];
            const review = reviews[ride.id];
            const statusClass = ride.status === "COMPLETED"
              ? "status-pill status-live"
              : ride.status === "CANCELLED"
                ? "status-pill status-danger"
                : ride.status === "PENDING_PAYMENT"
                  ? "status-pill status-warning"
                  : "status-pill";
            return (
              <article className="history-item" key={ride.id}>
                <div className="history-item-top">
                  <div>
                    <p className="eyebrow">{new Date(ride.requested_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}</p>
                    <h3>{ride.pickup_address} <ArrowDownRight size={14} style={{ verticalAlign: "middle", color: "#999" }} /> {ride.dropoff_address}</h3>
                  </div>
                  <span className={statusClass}>{ride.status.replaceAll("_", " ")}</span>
                </div>
                <div className="history-details">
                  <div><span>Distance</span><strong>{ride.estimated_distance_km.toFixed(1)} km</strong></div>
                  <div><span>Duration</span><strong>{Math.round(ride.estimated_duration_mins)} min</strong></div>
                  <div><span>{ride.status === "COMPLETED" ? "Final fare" : "Estimated fare"}</span><strong>${Number(ride.final_fare ?? ride.estimated_fare).toFixed(2)}</strong></div>
                </div>
                <div className="history-actions">
                  <button className="button button-outline button-small" onClick={() => void toggle(ride)}>
                    <ReceiptText size={14} /> {isExpanded ? "Hide details" : "Receipt & details"}
                  </button>
                  {ride.status === "COMPLETED" && <span className="status-pill status-live"><ArrowUpRight size={13} /> Completed</span>}
                </div>
                {isExpanded && (
                  <div className="history-details" style={{ gridTemplateColumns: "1fr", gap: 16 }}>
                    <TripRoute
                      pickup={{ pickup_address: ride.pickup_address, pickup_lat: ride.pickup_lat, pickup_lng: ride.pickup_lng }}
                      dropoff={{ dropoff_address: ride.dropoff_address, dropoff_lat: ride.dropoff_lat, dropoff_lng: ride.dropoff_lng }}
                    />
                    <div className="receipt-summary">
                      <p className="eyebrow">TRIP &amp; PAYMENT SUMMARY</p>
                      <div className="metric-row">
                        <div className="metric"><span>Estimated fare</span><strong>${Number(ride.estimated_fare).toFixed(2)}</strong></div>
                        <div className="metric"><span>Final fare</span><strong>{ride.final_fare == null ? "—" : `$${Number(ride.final_fare).toFixed(2)}`}</strong></div>
                        <div className="metric"><span>Payment status</span><strong>{paid?.status ?? (paymentErrors[ride.id] ? "Unavailable" : "Loading…")}</strong></div>
                        <div className="metric"><span>Rating state</span><strong>{
                          review
                            ? `${review.rating}/5 submitted`
                            : ratingSubmitted[ride.id]
                              ? "Submitted"
                              : Object.prototype.hasOwnProperty.call(reviews, ride.id)
                                ? "Not submitted"
                                : reviewErrors[ride.id]
                                  ? "Unavailable"
                                  : ride.status === "COMPLETED" ? "Loading…" : "Not available"
                        }</strong></div>
                        <div className="metric metric-wide"><span>Charged amount</span><strong>{paid ? `${paid.currency.toUpperCase()} ${Number(paid.amount).toFixed(2)}` : "—"}</strong></div>
                      </div>
                    </div>
                    {paymentErrors[ride.id] && <p className="form-error">{paymentErrors[ride.id]}</p>}
                    {reviewErrors[ride.id] && <p className="form-error">{reviewErrors[ride.id]}</p>}
                    {ride.status === "COMPLETED" && reviews[ride.id] === null && !ratingSubmitted[ride.id] && (
                      <RatingForm
                        rideId={ride.id}
                        person={user?.role === "DRIVER" ? "rider" : "driver"}
                        onSubmitted={() => setRatingSubmitted((current) => ({ ...current, [ride.id]: true }))}
                      />
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </section>
      )}
    </main>
  );
}

export default function HistoryPage() {
  return <AuthGuard><RideHistory /></AuthGuard>;
}

