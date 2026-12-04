"use client";

import { useState } from "react";
import { Elements, PaymentElement, useElements, useStripe } from "@stripe/react-stripe-js";
import { loadStripe } from "@stripe/stripe-js";
import { LockKeyhole } from "lucide-react";
import { STRIPE_PUBLISHABLE_KEY } from "@/lib/config";

const stripePromise = STRIPE_PUBLISHABLE_KEY
  ? loadStripe(STRIPE_PUBLISHABLE_KEY)
  : null;

function ConfirmPayment({ onAuthorized }: { onAuthorized: () => void }) {
  const stripe = useStripe();
  const elements = useElements();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!stripe || !elements) return;
    setBusy(true);
    setError("");
    try {
      const result = await stripe.confirmPayment({
        elements,
        confirmParams: { return_url: window.location.href },
        redirect: "if_required",
      });
      if (result.error) {
        setError(result.error.message ?? "Card authorization could not be completed.");
        return;
      }
      onAuthorized();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Card authorization could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="payment-panel">
      <div className="card-title">
        <div>
          <h3>Secure card authorization</h3>
          <p>Your card is held now and charged after the trip.</p>
        </div>
        <LockKeyhole size={18} color="#7658ef" />
      </div>
      <PaymentElement />
      {error && <p className="form-error">{error}</p>}
      <button className="button button-primary button-full" disabled={!stripe || busy}>
        {busy ? "Authorizing…" : "Authorize ride"}
      </button>
    </form>
  );
}

export function PaymentForm({
  clientSecret,
  onAuthorized,
}: {
  clientSecret: string;
  onAuthorized: () => void;
}) {
  if (!STRIPE_PUBLISHABLE_KEY || !stripePromise) {
    return (
      <div className="notice">
        Add <code>NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY</code> to the frontend environment
        to enable card authorization. Configure the matching secret key and webhook
        secret on the API before processing test payments.
      </div>
    );
  }
  return (
    <Elements
      stripe={stripePromise}
      options={{
        clientSecret,
        appearance: {
          theme: "stripe",
          variables: { colorPrimary: "#7658ef", borderRadius: "10px" },
        },
      }}
    >
      <ConfirmPayment onAuthorized={onAuthorized} />
    </Elements>
  );
}
