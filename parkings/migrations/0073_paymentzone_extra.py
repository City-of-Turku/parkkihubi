from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('parkings', '0072_archived_permit'),
    ]

    operations = [
        migrations.AddField(
            model_name='paymentzone',
            name='extra',
            field=models.JSONField(
                blank=True, default=dict,
                help_text='Source system attributes, e.g. fees and charging times',
                verbose_name='extra data'),
        ),
    ]
