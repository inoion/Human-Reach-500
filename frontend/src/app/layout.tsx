import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import Link from "next/link";
import { PUBLIC_MODE } from "@/lib/api";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "HumanReach 500",
  description: "Research dashboard: how easily customers can reach a human",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <nav className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3 text-sm">
            <Link href="/" className="font-semibold text-slate-900">HumanReach 500</Link>
            <Link href="/" className="text-slate-600 hover:text-slate-900">Dashboard</Link>
            <Link href="/progress" className="text-slate-600 hover:text-slate-900">Research progress</Link>
            <Link href="/about" className="text-slate-600 hover:text-slate-900">Methodology</Link>
            {!PUBLIC_MODE && <Link href="/crawls" className="text-slate-600 hover:text-slate-900">Crawl history</Link>}
          </div>
        </nav>
        {children}
        <footer className="mt-auto border-t border-slate-200 bg-white">
          <p className="mx-auto max-w-7xl px-6 py-4 text-xs text-slate-600">
            Independent observational research of publicly accessible support paths, collected 7–8 December 2026. It does not
            measure service quality or response times. The companies named did not participate in or endorse this study.{" "}
            <Link href="/about" className="text-sky-700 hover:underline">Methodology and limitations</Link>
          </p>
        </footer>
      </body>
    </html>
  );
}
