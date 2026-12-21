from masters.models import Product, ROModel

from .models import ComponentType


def seed_components():
    """Default filter/component master (idempotent). Linked to seeded spare parts where they exist."""
    prod = lambda n: Product.objects.filter(name__icontains=n).first()
    rows = [("Sediment Filter", "Sediment Filter", 180, 180, 0), ("Activated Carbon Filter", "Activated Carbon", 180, 180, 0), ("RO Membrane", "RO Membrane", 540, 540, 6),
            ("Post-Carbon Filter", "Post-Carbon", 365, 365, 0), ("UV Lamp", "UV Lamp", 365, 365, 0)]
    for name, pname, interval, usage, wm in rows:
        ct, created = ComponentType.objects.get_or_create(name=name, defaults=dict(product=prod(pname), standard_interval_days=interval, recommended_usage_days=usage, warranty_months=wm))
        if created and name == "UV Lamp":
            ct.applicable_models.set(ROModel.objects.filter(ro_type__in=["ro_uv", "ro_uv_uf"]))
