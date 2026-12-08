import { Suspense } from "react";
import BrandDetailView from "./BrandDetailView";

async function Resolved({ params }: { params: PageProps<"/brands/[id]">["params"] }) {
  const { id } = await params;
  return <BrandDetailView id={id} />;
}

export default function BrandPage({ params }: PageProps<"/brands/[id]">) {
  return (
    <Suspense fallback={<main className="mx-auto max-w-6xl p-8 text-slate-500">Loading…</main>}>
      <Resolved params={params} />
    </Suspense>
  );
}
