def display(items):
    return "\n".join(f"{sku}: {quantity}" for sku,quantity in items)
