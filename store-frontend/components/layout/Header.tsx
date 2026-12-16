import Link from "next/link";

import { TruckIcon } from "@/components/ui/icons";
import { getCampaigns, getCategories, getCollections, getSiteSettings } from "@/lib/api/catalog";
import type { Category, Collection } from "@/types/api";

import { HeaderActions } from "./HeaderActions";
import { Logo } from "./Logo";
import { NavDrawer } from "./NavDrawer";
import { SearchBar } from "./SearchBar";

async function loadMenu(): Promise<{ categories: Category[]; collections: Collection[] }> {
  try {
    const [categories, collections] = await Promise.all([getCategories(), getCollections()]);
    return { categories, collections };
  } catch {
    return { categories: [], collections: [] }; // header must render even if the API is down
  }
}

export async function Header() {
  const [{ categories, collections }, site, campaigns] = await Promise.all([
    loadMenu(),
    getSiteSettings(),
    getCampaigns(60).catch(() => []),
  ]);
  const activeCampaigns = campaigns.filter((campaign) => Date.parse(campaign.end_at) > Date.now());

  return (
    // Glass effect: 72% white with a 14px blur of whatever scrolls underneath
    <header id="site-header" className="border-line sticky top-0 z-40 border-b bg-white/72 backdrop-blur-[14px]">
      {(site.announcement_text || activeCampaigns.length > 0) && (
        <div className="bg-fabric border-b border-white/25 text-xs text-white" data-announcement="true">
          <div className="container-page flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-1 py-1.5">
            {site.announcement_text && (
              <p className="flex items-center gap-2 font-semibold">
                <TruckIcon className="size-4 shrink-0" />
                {site.announcement_text}
              </p>
            )}
            {activeCampaigns.length > 0 && (
              <div className="ms-auto flex max-w-full flex-wrap items-center gap-x-4 gap-y-1">
                {activeCampaigns.map((campaign) => (
                  <Link
                    key={campaign.id}
                    href={`/campaign/${encodeURIComponent(campaign.slug)}`}
                    className="font-semibold underline-offset-2 hover:underline focus-visible:underline"
                  >
                    {campaign.title}
                  </Link>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
      <div className="container-page flex h-16 items-center gap-2 sm:gap-4">
        <NavDrawer categories={categories} collections={collections} />
        <Logo site={site} />
        <div className="ms-auto hidden w-full max-w-xs md:block">
          <SearchBar />
        </div>
        <HeaderActions />
      </div>
    </header>
  );
}
