from shop.checkout import CheckoutService


def test_checkout():
    service = CheckoutService()
    assert service.checkout("book", 2) is True
    assert service.checkout("book", 2) is False
