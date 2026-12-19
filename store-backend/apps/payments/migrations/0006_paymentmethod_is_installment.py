from django.db import migrations, models


def classify_methods(apps, schema_editor):
    methods = apps.get_model("payments", "PaymentMethod").objects.using(schema_editor.connection.alias)
    methods.filter(code__in=["torobpay", "snapppay", "digipay"]).update(is_installment=True)


class Migration(migrations.Migration):
    dependencies = [("payments", "0005_add_torobpay_settings")]
    operations = [
        migrations.AddField(
            model_name="paymentmethod",
            name="is_installment",
            field=models.BooleanField("پرداخت اقساطی", default=False),
        ),
        migrations.RunPython(classify_methods, migrations.RunPython.noop),
    ]
