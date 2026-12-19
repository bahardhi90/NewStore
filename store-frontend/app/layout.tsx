import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import { Footer } from "@/components/layout/Footer";
import { Header } from "@/components/layout/Header";
import { Providers } from "@/components/layout/Providers";
import { M } from "@/constants/messages";
import { getSiteSettings } from "@/lib/api/catalog";
import { IS_PROD, SITE_URL } from "@/lib/env";

import "./globals.css";

const measurementId = "G-G3119LKX8R";
const analyticsEnabled = IS_PROD && /^https:\/\/(www\.)?radawear\.com$/.test(SITE_URL);

const vazirmatn = localFont({
  src: "./fonts/Vazirmatn-wght.woff2",
  variable: "--font-vazirmatn",
  weight: "100 900",
  display: "swap",
});

export async function generateMetadata(): Promise<Metadata> {
  const site = await getSiteSettings();
  // Browser tab and phone home-screen icon: the favicon from admin, otherwise the logo.
  const icon = site.favicon || site.logo;
  return {
    metadataBase: new URL(SITE_URL),
    icons: icon ? { icon, shortcut: icon, apple: icon } : undefined,
    title: { default: `${site.brand_name} | ${M.siteKind}`, template: `%s | ${site.brand_name}` },
    description: site.tagline,
    openGraph: { type: "website", locale: "fa_IR", siteName: site.brand_name },
    alternates: { canonical: "/" },
  };
}

export const viewport: Viewport = {
  themeColor: "#fbfaf8",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="fa" dir="rtl" className={vazirmatn.variable}>
      {analyticsEnabled && (
        <head>
          <script async src={`https://www.googletagmanager.com/gtag/js?id=${measurementId}`} />
          <script
            dangerouslySetInnerHTML={{
              __html: `
                window.dataLayer = window.dataLayer || [];
                function gtag(){window.dataLayer.push(arguments);}
                gtag('js', new Date());
                // GA4 Enhanced Measurement handles subsequent history changes.
                var radaGaOptions = {};
                if (location.pathname.startsWith('/payment/result')) {
                  radaGaOptions.page_location = location.origin + location.pathname;
                }
                gtag('config', '${measurementId}', radaGaOptions);
              `,
            }}
          />
        </head>
      )}
      <body className="flex min-h-dvh flex-col">
        <a
          href="#main"
          className="focus:bg-ink sr-only focus:not-sr-only focus:fixed focus:start-4 focus:top-4 focus:z-[70] focus:rounded-lg focus:px-4 focus:py-2 focus:text-white"
        >
          پرش به محتوای اصلی
        </a>
        <Providers>
          <Header />
          <main id="main" className="flex-1">
            {children}
          </main>
          <Footer />
        </Providers>
      </body>
    </html>
  );
}
