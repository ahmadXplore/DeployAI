import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "DeployAI — Ship with confidence",
  description: "Review a safe, deterministic deployment plan for your project.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
