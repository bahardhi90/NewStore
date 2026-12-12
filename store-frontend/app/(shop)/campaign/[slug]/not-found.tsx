import Link from "next/link";

export default function CampaignNotFound() {
  return (
    <div className="container-page space-y-4 py-12">
      <h1 className="text-2xl font-bold">این کمپین در دسترس نیست.</h1>
      <Link href="/" className="underline">بازگشت به صفحه اصلی</Link>
    </div>
  );
}
