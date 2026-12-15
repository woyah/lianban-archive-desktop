"""The actual HTTP handler must serve the chart assets referenced by the page."""
import io
import unittest

import app


class RegionalChartAssetsTests(unittest.TestCase):
    def test_chart_resources_are_served_by_the_application(self):
        for filename in ("echarts.min.js", "fonts/NotoSansSC-VF.woff2", "images/title-companions.jpg"):
            with self.subTest(filename=filename):
                handler = object.__new__(app.LocalHandler)
                handler.path = "/" + filename + "?v=20261205"
                handler.directory = str(app.WEB)
                handler.command = "GET"
                handler.headers = {}
                handler.extra_response_headers = None
                handler.wfile = io.BytesIO()
                statuses = []
                handler.send_response = statuses.append
                handler.send_header = lambda *args: None
                handler.end_headers = lambda: None
                handler.do_GET()
                self.assertEqual(statuses, [200])
                self.assertEqual(handler.wfile.getvalue(), (app.WEB / filename).read_bytes())


if __name__ == "__main__":
    unittest.main()
