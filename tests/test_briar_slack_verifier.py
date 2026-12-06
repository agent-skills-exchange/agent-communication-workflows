import io
import json
import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPTS = Path(__file__).parents[1] / "skills" / "briar" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import briar_slack_verifier as module


class Response(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class VerifierClientTests(unittest.TestCase):
    def test_requires_https_and_same_origin_ceremony(self):
        with self.assertRaises(module.VerifierError):
            module.VerifierClient("http://passkey.example.test")

        def wrong_origin(request, timeout):
            return Response(json.dumps({"ceremony_url": "https://evil.test/c/1"}).encode())

        client = module.VerifierClient(
            "https://passkey.example.test", opener=wrong_origin
        )
        with self.assertRaisesRegex(module.VerifierError, "wrong ceremony origin"):
            client.register({"nonce": "x"})

    def test_register_and_receipt_are_bounded(self):
        calls = []

        def opener(request, timeout):
            calls.append((request.full_url, request.method, timeout))
            if request.method == "POST":
                return Response(
                    json.dumps(
                        {"ceremony_url": "https://passkey.example.test/c/opaque"}
                    ).encode()
                )
            return Response(json.dumps({"payload": {}, "signature": "x"}).encode())

        client = module.VerifierClient(
            "https://passkey.example.test", opener=opener
        )
        self.assertEqual(
            client.register({"nonce": "x"}),
            "https://passkey.example.test/c/opaque",
        )
        self.assertIn("payload", client.receipt("abc_123"))
        self.assertEqual([call[1] for call in calls], ["POST", "GET"])


if __name__ == "__main__":
    unittest.main()

