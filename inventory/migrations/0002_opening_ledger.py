from django.db import migrations


def backfill(apps, schema_editor):
    from core.numbering import next_number
    Product = apps.get_model("masters", "Product")
    Txn = apps.get_model("inventory", "StockTransaction")
    for p in Product.objects.filter(opening_stock__gt=0):
        key = f"opening:{p.pk}"
        if not Txn.objects.filter(idempotency_key=key).exists():
            Txn.objects.create(txn_number=next_number("stock"), product=p, txn_type="opening", reference_type="product", reference_number=p.code,
                               reference_id=p.pk, qty_in=p.opening_stock, previous_balance=0, new_balance=p.opening_stock, remarks="Opening stock", idempotency_key=key)


class Migration(migrations.Migration):
    dependencies = [("inventory", "0001_initial"), ("core", "0002_contactenquiry")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
