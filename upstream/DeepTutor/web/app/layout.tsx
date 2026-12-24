// Modified for DeepSteam on 2026-10-10: application metadata; upstream Apache-2.0 notices retained.
import { Suspense } from "react";
import type { Metadata } from "next";
import { PRODUCT_MARK, PRODUCT_NAME } from "@/lib/product-brand";
import { Geist, Lora } from "next/font/google";
import "./globals.css";
// Keep the installed DeepSteam theme in source so rebuilding cannot drop it.
import "./deepsteam-theme.css";
import "./scenic-themes.css";
import "./interaction-motion.css";
import ThemeScript from "@/components/ThemeScript";
import ToastViewport from "@/components/common/ToastViewport";
import ConfirmHost from "@/components/common/ConfirmHost";
import DiagnosticReporter from "@/components/common/DiagnosticReporter";
import ImeKeyGuard from "@/components/common/ImeKeyGuard";
import InteractionMotion from "@/components/common/InteractionMotion";
import PasteLimitNotice from "@/components/common/PasteLimitNotice";
import RescuedFilesNotice from "@/components/common/RescuedFilesNotice";
import MotionProvider from "@/components/common/MotionProvider";
import { PartBoundary } from "@/shared/ui/PartBoundary";
import SettingsReturnTracker from "@/components/settings/SettingsReturnTracker";
import { WorkspaceNavigation } from "@/components/workspaces/WorkspaceNavigation";
import { AppShellProvider } from "@/context/AppShellContext";
import { I18nClientBridge } from "@/i18n/I18nClientBridge";
import { DEFAULT_APP_LANGUAGE } from "@/i18n/languages";

// Geist matches the public site (deeptutor.info) and stays crisp at the
// small UI sizes the composer/toolbars use, unlike the rounder Jakarta.
const fontSans = Geist({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-sans",
});

const fontSerif = Lora({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-serif",
});

export const metadata: Metadata = {
  title: PRODUCT_NAME,
  description: "Agent-native intelligent learning companion",
  icons: {
    icon: [
      { url: PRODUCT_MARK, type: "image/svg+xml" },
    ],
    shortcut: PRODUCT_MARK,
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang={DEFAULT_APP_LANGUAGE}
      suppressHydrationWarning
      data-scroll-behavior="smooth"
      className={`dark ${fontSans.variable} ${fontSerif.variable}`}
    >
      <head>
        <ThemeScript />
      </head>
      <body
        className="font-sans bg-[var(--background)] text-[var(--foreground)]"
        suppressHydrationWarning
      >
        <AppShellProvider>
          {/* The page does without any of these helpers, so none of them may
              take it down (ADR 0066). */}
          <PartBoundary part="settings return" fallback={null}><SettingsReturnTracker /></PartBoundary>
          <PartBoundary part="workspace navigation" fallback={null}><WorkspaceNavigation /></PartBoundary>
          <MotionProvider>
            <I18nClientBridge>
              {/* Above every route group on purpose. A boundary that is already
                  on screen holds the current page until the next one is ready;
                  one created by the navigation shows its empty fallback, which
                  made the whole shell blink out. */}
              <Suspense>{children}</Suspense>
              <PartBoundary part="paste notice" fallback={null}><PasteLimitNotice /></PartBoundary>
              <PartBoundary part="rescued files" fallback={null}><RescuedFilesNotice /></PartBoundary>
              <PartBoundary part="confirmation" fallback={null}><ConfirmHost /></PartBoundary>
            </I18nClientBridge>
          </MotionProvider>
          <PartBoundary part="input method keys" fallback={null}><ImeKeyGuard /></PartBoundary>
          <PartBoundary part="motion" fallback={null}><InteractionMotion /></PartBoundary>
          <PartBoundary part="notices" fallback={null}><ToastViewport /></PartBoundary>
          <PartBoundary part="problem report" fallback={null}><DiagnosticReporter /></PartBoundary>
        </AppShellProvider>
      </body>
    </html>
  );
}
