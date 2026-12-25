from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("basics", "0031_exchangebotsettings"),
        ("merchant", "0011_merchantsolution_xe_markup"),
        ("usermanagement", "0002_supportmember_partner_admin"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportmember",
            name="controlled_agents",
            field=models.ManyToManyField(blank=True, to="merchant.agent"),
        ),
        migrations.AddField(
            model_name="supportmember",
            name="controlled_teamleads",
            field=models.ManyToManyField(blank=True, to="basics.teamlead"),
        ),
        migrations.AlterField(
            model_name="supportmember",
            name="controlled_merchants",
            field=models.ManyToManyField(blank=True, to="merchant.merchant"),
        ),
        migrations.AlterField(
            model_name="supportmember",
            name="controlled_teams",
            field=models.ManyToManyField(blank=True, to="basics.traderteam"),
        ),
    ]
