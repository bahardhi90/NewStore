import { notFound } from "next/navigation";

import { ProductCard } from "@/components/product/ProductCard";
import { Pagination } from "@/components/ui/Pagination";
import { SmartImage } from "@/components/ui/SmartImage";
import { getCampaign } from "@/lib/api/catalog";

import { CampaignWindow } from "./CampaignWindow";

const PAGE_SIZE = 12;

export default async function CampaignPage({
  params,
  searchParams,
}: {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ page?: string }>;
}) {
  const [{ slug: routeSlug }, query] = await Promise.all([params, searchParams]);
  let slug: string;
  try {
    slug = decodeURIComponent(routeSlug);
  } catch {
    notFound();
  }
  const requested = Number(query.page ?? 1);
  const page = Number.isSafeInteger(requested) && requested > 0 ? requested : 1;
  const detail = await getCampaign(slug, page, PAGE_SIZE);
  if (!detail) notFound();

  const { campaign, count, results } = detail;
  const campaignPath = `/campaign/${encodeURIComponent(campaign.slug)}`;
  const desktop = campaign.banner_desktop || campaign.banner_mobile;
  return (
    <div className="container-page space-y-8 py-8">
      <header
        className="rounded-card bg-sand overflow-hidden"
        style={{ backgroundColor: campaign.background_color || undefined, color: campaign.text_color || undefined }}
      >
        {desktop && (
          <div className="relative aspect-[4/3] sm:aspect-[3/1]">
            {campaign.banner_mobile && (
              <SmartImage src={campaign.banner_mobile} alt="" fill sizes="100vw" className="object-cover sm:hidden" />
            )}
            <SmartImage src={desktop} alt="" fill sizes="100vw" className={campaign.banner_mobile ? "object-cover max-sm:hidden" : "object-cover"} />
          </div>
        )}
        <div className="border-s-4 p-6" style={{ borderColor: campaign.accent_color || undefined }}>
          <h1 className="text-3xl font-bold">{campaign.title}</h1>
          {campaign.description && <p className="mt-3 whitespace-pre-line">{campaign.description}</p>}
        </div>
      </header>
      <CampaignWindow endAt={campaign.end_at}>
        {results.length ? (
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
            {results.map((product) => <ProductCard key={product.id} product={product} />)}
          </div>
        ) : <p>در حال حاضر محصولی در این کمپین موجود نیست.</p>}
        <Pagination
          page={page}
          totalPages={Math.ceil(count / PAGE_SIZE)}
          hrefFor={(n) => `${campaignPath}?page=${n}`}
        />
      </CampaignWindow>
    </div>
  );
}
