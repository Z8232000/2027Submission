from .inventory import Inventory as Stock


class CheckoutService:
    def __init__(self):
        self.inventory = Stock()

    def checkout(self, sku: str, quantity: int) -> bool:
        return self.inventory.reserve(sku, quantity)
