import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer

import server


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_database = server.DATABASE
        server.DATABASE = Path(self.temp_dir.name) / "test.sqlite3"
        server.initialize_db()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.InternSafeHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever)
        self.thread.start()
        self.host, self.port = self.httpd.server_address
        self.origin = "http://{}:{}".format(self.host, self.port)
        self.cookie = None

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        server.DATABASE = self.previous_database
        self.temp_dir.cleanup()

    def request(self, method, path, payload=None, headers=None):
        request_headers = {"Origin": self.origin}
        if self.cookie:
            request_headers["Cookie"] = self.cookie
        if headers:
            request_headers.update(headers)
        body = payload
        if isinstance(payload, dict):
            body = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(self.host, self.port)
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        data = response.read()
        if response.getheader("Set-Cookie"):
            self.cookie = response.getheader("Set-Cookie").split(";", 1)[0]
        content_type = response.getheader("Content-Type", "")
        parsed = json.loads(data) if "application/json" in content_type else data
        result = response.status, parsed
        connection.close()
        return result

    def sign_up(self):
        return self.request(
            "POST",
            "/api/auth/signup",
            {"name": "Test User", "email": "test@example.com", "password": "unique-password"},
        )

    def test_account_authentication_and_history(self):
        status, response = self.sign_up()
        self.assertEqual(status, 201)
        self.assertEqual(response["user"]["email"], "test@example.com")

        status, response = self.request(
            "POST",
            "/api/checks",
            {
                "kind": "text",
                "value": "Pay a registration fee today and accept a guaranteed job offer.",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["check"]["riskLevel"], "high")
        self.assertTrue(response["check"]["signals"])

        status, response = self.request("GET", "/api/checks")
        self.assertEqual(status, 200)
        self.assertEqual(len(response["checks"]), 1)

        status, response = self.request("DELETE", "/api/checks")
        self.assertEqual(status, 200)
        self.assertEqual(self.request("GET", "/api/checks")[1]["checks"], [])

    def test_duplicate_signup_and_bad_login_are_rejected(self):
        self.assertEqual(self.sign_up()[0], 201)
        self.assertEqual(self.sign_up()[0], 409)
        self.assertEqual(
            self.request(
                "POST",
                "/api/auth/login",
                {"email": "test@example.com", "password": "incorrect-password"},
            )[0],
            401,
        )

    def test_contact_and_url_validation(self):
        status, response = self.request(
            "POST",
            "/api/contact",
            {"name": "A Student", "email": "student@example.com", "message": "Thanks for building this."},
        )
        self.assertEqual(status, 201)
        self.assertTrue(response["submitted"])

        self.sign_up()
        status, response = self.request(
            "POST", "/api/checks", {"kind": "url", "value": "javascript:alert(1)"}
        )
        self.assertEqual(status, 400)
        self.assertIn("valid", response["error"])

    def test_screenshot_upload_is_recorded_without_claiming_ocr(self):
        self.sign_up()
        boundary = "InternSafeTestBoundary"
        image = b"\x89PNG\r\n\x1a\n"
        body = (
            ("--{}\r\n".format(boundary)).encode()
            + b'Content-Disposition: form-data; name="jobImage"; filename="job.png"\r\n'
            + b"Content-Type: image/png\r\n\r\n"
            + image
            + ("\r\n--{}--\r\n".format(boundary)).encode()
        )
        status, response = self.request(
            "POST",
            "/api/checks",
            body,
            {"Content-Type": "multipart/form-data; boundary={}".format(boundary)},
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["check"]["riskLevel"], "inconclusive")
        self.assertEqual(response["check"]["analysisType"], "upload-only")

    def test_mutations_require_same_origin_and_private_files_are_not_served(self):
        status, _ = self.request(
            "POST",
            "/api/contact",
            {"name": "A Student", "email": "student@example.com", "message": "Hello there."},
            {"Origin": "http://attacker.example"},
        )
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/server.py")
        self.assertEqual(status, 404)

    def test_frontend_assets_are_served_with_font_policy(self):
        connection = http.client.HTTPConnection(self.host, self.port)
        connection.request("GET", "/")
        response = connection.getresponse()
        html = response.read().decode("utf-8")
        self.assertEqual(response.status, 200)
        self.assertIn('src="script.js"', html)

        connection.request("GET", "/style.css")
        response = connection.getresponse()
        css = response.read().decode("utf-8")
        policy_header = response.getheader("Content-Security-Policy")
        self.assertEqual(response.status, 200)
        self.assertIn("fonts.googleapis.com", css)
        self.assertIn("https://fonts.googleapis.com", policy_header)
        self.assertIn("https://fonts.gstatic.com", policy_header)
        connection.close()


if __name__ == "__main__":
    unittest.main()
