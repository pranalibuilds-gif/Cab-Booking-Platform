"use client";

import { useState } from "react";
import { Star } from "lucide-react";
import { api } from "@/lib/api";

export function RatingForm({
  rideId,
  person,
  onSubmitted,
}: {
  rideId: string;
  person: string;
  onSubmitted?: () => void;
}) {
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await api.submitReview(rideId, rating, comment);
      setDone(true);
      onSubmitted?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not submit rating");
    } finally {
      setSaving(false);
    }
  }

  if (done) return <p className="success-note">Thanks for rating your {person}.</p>;
  return (
    <form className="rating-form" onSubmit={submit}>
      <p className="eyebrow">HOW WAS YOUR TRIP?</p>
      <div className="rating-stars" role="radiogroup" aria-label="Ride rating">
        {[1, 2, 3, 4, 5].map((value) => (
          <button
            type="button"
            key={value}
            className={value <= rating ? "star-button selected" : "star-button"}
            aria-label={`${value} star${value === 1 ? "" : "s"}`}
            onClick={() => setRating(value)}
          >
            <Star size={23} fill={value <= rating ? "currentColor" : "none"} />
          </button>
        ))}
      </div>
      <textarea
        className="text-input"
        rows={2}
        maxLength={500}
        placeholder="Add a note (optional)"
        value={comment}
        onChange={(event) => setComment(event.target.value)}
      />
      {error && <p className="form-error">{error}</p>}
      <button className="button button-dark button-small" disabled={saving}>
        {saving ? "Sending…" : "Send rating"}
      </button>
    </form>
  );
}
