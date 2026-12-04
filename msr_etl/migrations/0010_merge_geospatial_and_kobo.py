"""Join the geospatial and upstream Kobo/file-import migration branches."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('msr_etl', '0006_msrgeosyncstate_and_more'),
        ('msr_etl', '0009_applicant_documents'),
    ]

    operations = [
        migrations.AlterField(
            model_name='msretlsyncunit',
            name='unit_type',
            field=models.CharField(max_length=32, choices=[
                ('DISTRICT', 'District'), ('TA', 'TA'), ('GVH', 'GVH'),
                ('VILLAGE', 'Village'), ('PERCENTILE_CHUNK', 'Percentile chunk'),
                ('FORM_NUMBERS', 'Form numbers'),
                ('GEO_DISTRICT', 'MSR district publication snapshot'),
                ('KOBO_PAGE', 'Kobo page'),
            ]),
        ),
    ]
