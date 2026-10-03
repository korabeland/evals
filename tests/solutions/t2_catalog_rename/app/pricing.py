def basket_total(catalog,names):
    return sum(catalog.get_offering(name).price_cents for name in names)
