"""
Clientes sin número (nombres de usuario de WhatsApp): Meta puede omitir el número y mandar solo el
user_id (BSUID, hasta 128 caracteres + prefijo de país). El número del cliente pasa a ser opcional y
la cola identifica cada conversación por un "contacto" (user_id o número) en vez del teléfono.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("comandas", "0017_ecos_y_planes")]

    operations = [
        # Cliente: número opcional, user_id más largo y ambos únicos por local cuando existen
        migrations.RemoveConstraint(model_name="cliente", name="cliente_unico_por_local"),
        migrations.AlterField(
            model_name="cliente",
            name="telefono",
            field=models.CharField(blank=True, help_text="wa_id de WhatsApp", max_length=32),
        ),
        migrations.AlterField(
            model_name="cliente",
            name="whatsapp_user_id",
            field=models.CharField(blank=True, db_index=True, max_length=160),
        ),
        migrations.AddConstraint(
            model_name="cliente",
            constraint=models.UniqueConstraint(
                condition=~models.Q(telefono=""), fields=("local", "telefono"), name="cliente_unico_por_local"
            ),
        ),
        migrations.AddConstraint(
            model_name="cliente",
            constraint=models.UniqueConstraint(
                condition=~models.Q(whatsapp_user_id=""),
                fields=("local", "whatsapp_user_id"),
                name="cliente_user_id_unico_por_local",
            ),
        ),
        # Cola: telefono -> contacto (se conservan los datos)
        migrations.RemoveIndex(model_name="entradacola", name="comandas_en_local_i_f9a511_idx"),
        migrations.RenameField(model_name="entradacola", old_name="telefono", new_name="contacto"),
        migrations.AlterField(model_name="entradacola", name="contacto", field=models.CharField(max_length=160)),
        migrations.AddIndex(
            model_name="entradacola", index=models.Index(fields=["local", "contacto", "estado"], name="comandas_en_local_contacto_idx")
        ),
        migrations.RemoveConstraint(model_name="turnoconversacion", name="turno_unico_por_conversacion"),
        migrations.RenameField(model_name="turnoconversacion", old_name="telefono", new_name="contacto"),
        migrations.AlterField(model_name="turnoconversacion", name="contacto", field=models.CharField(max_length=160)),
        migrations.AddConstraint(
            model_name="turnoconversacion",
            constraint=models.UniqueConstraint(fields=("local", "contacto"), name="turno_unico_por_conversacion"),
        ),
    ]
