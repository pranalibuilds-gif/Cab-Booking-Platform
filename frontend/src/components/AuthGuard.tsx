"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/context/AuthContext";
import type { UserRole } from "@/lib/types";

export function AuthGuard({
  role,
  children,
}: {
  role?: UserRole;
  children: React.ReactNode;
}) {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
    else if (!loading && user && role && user.role !== role) {
      router.replace(user.role === "DRIVER" ? "/driver" : "/rider");
    }
  }, [loading, user, role, router]);

  if (loading || !user || (role && user.role !== role)) {
    return <div className="page-loading">Preparing your ride space…</div>;
  }
  return <>{children}</>;
}
