import type { Metadata } from "next";
import "./globals.css";
import { FeedbackProvider } from "./components/ui/Feedback";

export const metadata: Metadata = {
  title: {
    default: "Archon Copilot",
    template: "%s · Archon Copilot",
  },
  description: "Archon local-first architecture generation, live conformance guard, and AI coding studio.",
  icons: {
    icon: "/aionlabs.svg",
    shortcut: "/aionlabs.svg",
    apple: "/aionlabs.svg",
  },
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col">
        <FeedbackProvider>{children}</FeedbackProvider>
      </body>
    </html>
  );
}
