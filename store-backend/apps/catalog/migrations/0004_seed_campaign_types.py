from django.db import migrations

TYPES = {
    "black_friday": "جمعه سیاه",
    "end_of_season": "پایان فصل",
    "yalda": "یلدا",
    "nowruz": "نوروز",
    "mothers_day": "روز مادر",
    "valentine": "ولنتاین",
    "flash_sale": "فروش فوری",
    "custom": "سفارشی",
}


def seed_types(apps, schema_editor):
    campaign_types = apps.get_model("catalog", "CampaignType").objects.using(schema_editor.connection.alias)
    for slug, name in TYPES.items():
        campaign_types.get_or_create(slug=slug, defaults={"name": name})


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_campaign_campaigntype_campaignproduct_and_more")]
    operations = [migrations.RunPython(seed_types, migrations.RunPython.noop)]
