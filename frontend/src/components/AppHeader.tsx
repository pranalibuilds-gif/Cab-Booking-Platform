"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { CarFront, History, LogOut, MapPinned } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

export function AppHeader() {
  const { user, logout } = useAuth();
  const pathname = usePathname();
  if (!user) return null;
  const home = user.role === "DRIVER" ? "/driver" : "/rider";
  const links = [
    { href: home, label: user.role === "DRIVER" ? "Driver desk" : "Book a ride", Icon: MapPinned },
    { href: "/history", label: "Ride history", Icon: History },
  ];
  return (
    <header className="topbar">
      <Link href={home} className="brand">
        <span className="brand-mark"><CarFront size={20} /></span>
        <span>wayfare<span className="brand-dot">.</span></span>
      </Link>
      <nav className="topnav">
        {links.map(({ href, label, Icon }) => (
          <Link className={pathname === href ? "nav-link active" : "nav-link"} href={href} key={href}>
            <Icon size={16} /> {label}
          </Link>
        ))}
      </nav>
      <div className="profile-menu">
        <span className="avatar">{user.full_name.slice(0, 1).toUpperCase()}</span>
        <span className="profile-name">{user.full_name.split(" ")[0]}</span>
        <button className="icon-button" onClick={logout} aria-label="Log out" title="Log out">
          <LogOut size={17} />
        </button>
      </div>
    </header>
  );
}
