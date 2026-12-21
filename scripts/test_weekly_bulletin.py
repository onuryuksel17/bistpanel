"""Synthetic archive, downloader and parser contract checks. No test performs a network request."""
import io
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import weekly_bulletin as m

HEAD = "İŞLEM KODU;AÇILIŞ FİYATI;EN YÜKSEK FİYAT;EN DÜŞÜK FİYAT;KAPANIŞ FİYATI;A.O.F;TOPLAM İŞLEM HACMİ;TOPLAM İŞLEM ADEDİ"
ROW = "SYNTH.E;10;12;9;11;10,2;100;8"
DAY = date(2020, 1, 3)


def archive(header=HEAD, row=ROW, filename="synthetic.csv"):
    output = io.BytesIO()
    with ZipFile(output, "w") as zip_file:
        zip_file.writestr(filename, f"{header}\nEnglish headers\n{row}\n")
    return output.getvalue()


class MonitorTest(unittest.TestCase):
    def check(self, payload):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "thb202001031.zip"
            path.write_bytes(payload)
            m.check_schema(path, DAY)

    def test_eight_real_headers_are_required_not_just_padded_output_columns(self):
        self.check(archive())
        for header in HEAD.split(";"):
            with self.subTest(header=header), self.assertRaises(m.FormatFailure):
                self.check(archive(HEAD.replace(header, "UNKNOWN")))

    def test_duplicate_header_and_non_numeric_close(self):
        with self.assertRaises(m.FormatFailure):
            self.check(archive(HEAD + ";KAPANIŞ FİYATI", ROW + ";11"))
        with self.assertRaises(m.FormatFailure):
            self.check(archive(row=ROW.replace(";11;", ";bad;")))
        with self.assertRaises(m.FormatFailure):
            self.check(archive(row=ROW.replace(".E", ".F")))

    def test_invalid_payload_and_member(self):
        for payload in [b"not a zip", archive(filename="synthetic.txt")]:
            with self.subTest(), self.assertRaises(m.FormatFailure):
                self.check(payload)

    def test_official_downloader_confirms_two_missing_sessions_and_uses_friday(self):
        from bistpanel import bulletin

        seen = []
        dirs = []

        def fake_fetch(url):
            seen.append(url.rsplit("/", 1)[-1])
            return archive() if url.endswith("thb202001031.zip") else None

        def use_package(s, e, dest, **kwargs):
            dirs.append(dest)
            return bulletin.download(s, e, dest, min_wait=0, max_wait=0, fetch=fake_fetch)

        m.latest(date(2020, 1, 6), download=use_package)  # Monday: fallback to previous Friday.
        self.assertEqual(seen, ["thb202001061.zip", "thb202001062.zip", "thb202001031.zip"])
        self.assertTrue(all(not p.exists() for p in dirs))

    def test_unknown_and_broken_latest_do_not_fall_back(self):
        for error in (m.NetworkFailure, m.FormatFailure):
            calls = []

            def fail(s, e, dest, *, calls=calls, error=error, **kwargs):
                calls.append(dest)
                if error is m.FormatFailure:
                    (dest / "thb202001031.zip").write_bytes(archive(row=ROW.replace(".E", ".F")))
                    return {"downloaded": 1, "missing": 0, "failed": 0}
                return {"downloaded": 0, "missing": 0, "failed": 1}

            with self.subTest(error=error), self.assertRaises(error):
                m.latest(DAY, download=fail)
            self.assertEqual(len(calls), 1)
            self.assertFalse(calls[0].exists())

    def test_all_absent_is_bounded_and_is_not_pass(self):
        calls = []

        def absent(s, e, dest, **kwargs):
            calls.append(s)
            return {"downloaded": 0, "missing": 1, "failed": 0}

        with self.assertRaises(m.NoPublication):
            m.latest(date(2020, 1, 6), download=absent)
        self.assertEqual(len(calls), 10)

    def test_http_404_transport_and_200_non_zip_are_distinct(self):
        url = "https://example.invalid/synthetic"
        with patch.object(m.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(url, 404, "", None, None)):
            self.assertIsNone(m.fetch(url))
        with patch.object(m.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(url, 429, "", None, None)), self.assertRaises(m.NetworkFailure):
            m.fetch(url)
        with patch.object(m.urllib.request, "urlopen", side_effect=TimeoutError), self.assertRaises(m.NetworkFailure):
            m.fetch(url)
        response = io.BytesIO(b"not a zip")
        response.status = 200
        with patch.object(m.urllib.request, "urlopen", return_value=response), self.assertRaises(m.FormatFailure):
            m.fetch(url)

    def test_without_authorization_never_calls_downloader(self):
        with patch.dict(m.os.environ, {}, clear=True), patch.object(m, "latest") as reader:
            self.assertEqual(m.main(), 4)
            reader.assert_not_called()
