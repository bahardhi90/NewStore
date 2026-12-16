import Link from "next/link";

import { EmptyState } from "@/components/ui/EmptyState";
import { SmartImage } from "@/components/ui/SmartImage";
import { M } from "@/constants/messages";
import { getCampaigns } from "@/lib/api/catalog";

export const dynamic = "force-dynamic";

export const metadata = { title: M.nav.campaigns };

export default async function CampaignsPage() {
  const campaigns = await getCampaigns();

  return (
    <div className="container-page space-y-6 py-8">
      <h1 className="text-2xl font-black">{M.nav.campaigns}</h1>
      {campaigns.length === 0 ? (
        <EmptyState title="در حال حاضر کمپین فعالی وجود ندارد." />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {campaigns.map((campaign) => {
            const banner = campaign.banner_desktop || campaign.banner_mobile;
            return (
              <li key={campaign.id}>
                <Link
                  href={`/campaign/${encodeURIComponent(campaign.slug)}`}
                  className="rounded-card border-line hover:bg-sand block overflow-hidden border"
                >
                  {banner && (
                    <div className="relative aspect-video">
                      <SmartImage src={banner} alt="" fill sizes="(min-width: 640px) 50vw, 100vw" className="object-cover" />
                    </div>
                  )}
                  <h2 className="p-4 text-lg font-bold">{campaign.title}</h2>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
