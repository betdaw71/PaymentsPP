from django.db import migrations, models


def copy_detail_transgran_to_group(apps, schema_editor):
    PaymentDetails = apps.get_model("basics", "PaymentDetails")
    PaymentDetailsGroup = apps.get_model("basics", "PaymentDetailsGroup")
    group_ids = (
        PaymentDetails.objects.filter(transgran=True)
        .values_list("group_id", flat=True)
        .distinct()
    )
    for group in PaymentDetailsGroup.objects.filter(id__in=group_ids):
        detail = (
            PaymentDetails.objects.filter(group=group, transgran=True)
            .order_by("creation_date")
            .first()
        )
        if detail is None:
            continue
        group.transgran = True
        group.transgran_geo = detail.transgran_geo or ""
        group.bank_name = detail.bank_name
        group.save(update_fields=["transgran", "transgran_geo", "bank_name"])


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0033_paymentdetails_transgran_requisite_unique"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentdetailsgroup",
            name="transgran",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="paymentdetailsgroup",
            name="transgran_geo",
            field=models.CharField(blank=True, default="", max_length=8),
        ),
        migrations.AddField(
            model_name="paymentdetailsgroup",
            name="bank_name",
            field=models.CharField(blank=True, default=None, max_length=128, null=True),
        ),
        migrations.RunPython(copy_detail_transgran_to_group, migrations.RunPython.noop),
    ]
