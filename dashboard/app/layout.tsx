import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
  title: "VisionAudit | Dataset quality workspace",
  description: "Local-first computer vision dataset auditing by BlueBird.",
};
export default function RootLayout({children}: Readonly<{children: React.ReactNode}>) {
  return <html lang="en"><body>{children}</body></html>;
}
