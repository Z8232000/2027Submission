class Inventory:
    def __init__(self):
        self.stock = {"book": 3}

    def reserve(self, sku: str, quantity: int) -> bool:
        if self.stock.get(sku, 0) < quantity:
            return False
        self.stock[sku] -= quantity
        return True
