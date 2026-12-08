import unittest

from demo import run


class ExampleTest(unittest.TestCase):
    def test_single_payment_and_boundary(self):
        result = run()
        self.assertEqual(result["reserved_minor"], 149900)
        self.assertEqual(result["valid_order"]["nonce"], "checkout-001")
        self.assertEqual(result["replay"], "nonce already used")
        self.assertEqual(result["changed_amount"], "mandate does not bind this action")
        self.assertEqual([x["nonce"] for x in result["uncertified_orders"]], ["checkout-bypass"])


if __name__ == "__main__":
    unittest.main()
