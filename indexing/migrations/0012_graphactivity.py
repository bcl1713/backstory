from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('indexing', '0011_path_invalidations')]
    operations = [
        migrations.CreateModel(
            name='GraphActivity',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('scope', models.CharField(max_length=64)),
                ('path', models.TextField()),
                ('revision', models.CharField(max_length=66)),
                ('live', models.BooleanField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
    ]
