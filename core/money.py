from decimal import ROUND_HALF_UP, Decimal

TWO = Decimal("0.01")
ZERO = Decimal("0")


def q2(x):
    return Decimal(x).quantize(TWO, rounding=ROUND_HALF_UP)


def compute_line(qty, unit_price, discount, tax_rate):
    """gross = qty*price; taxable = gross - discount; tax = taxable*rate%; total = taxable + tax. Raises ValueError on bad discount."""
    gross = q2(Decimal(qty) * Decimal(unit_price))
    discount = q2(discount)
    if discount > gross:
        raise ValueError("Line discount cannot exceed the line amount.")
    taxable = gross - discount
    tax = q2(taxable * Decimal(tax_rate) / 100)
    return {"gross": gross, "discount": discount, "taxable": taxable, "tax": tax, "total": taxable + tax}
