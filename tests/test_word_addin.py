import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from streamlit.testing.v1 import AppTest

import word_addin_ui


class WordAddinTests(unittest.TestCase):
    def test_manifest_is_for_word_with_only_the_reviewed_production_endpoints(self):
        data = word_addin_ui.load_word_manifest()
        root = ElementTree.fromstring(data)
        self.assertEqual(root.tag, "{http://schemas.microsoft.com/office/appforoffice/1.1}OfficeApp")
        self.assertEqual(root.findtext("{*}Id"), "4E4651A8-424E-4C61-994A-1F7A3365874D")
        self.assertEqual(root.find("{*}DisplayName").get("DefaultValue"), "bunken Word")
        self.assertEqual(root.findtext("{*}Permissions"), "ReadWriteDocument")
        self.assertEqual([e.get("Name") for e in root.findall("{*}Hosts/{*}Host")], ["Document"])
        base = "https://word-addin-sooty.vercel.app"
        self.assertEqual([e.text for e in root.findall("{*}AppDomains/{*}AppDomain")], [base])
        taskpane = base + "/taskpane.html"
        self.assertEqual(root.find("{*}DefaultSettings/{*}SourceLocation").get("DefaultValue"), taskpane)
        urls = {e.get("id"): e.get("DefaultValue") for e in root.findall(".//{*}Url")}
        for e in root.findall(".//{*}Action/{*}SourceLocation"):
            self.assertEqual(urls[e.get("resid")], taskpane)
        self.assertEqual(urls[root.find(".//{*}FunctionFile").get("resid")], base + "/commands.html")
        self.assertEqual(
            {v for element in root.iter() for v in element.attrib.values() if "://" in v},
            {taskpane, base + "/commands.html", *(base + f"/assets/icon-{size}.png" for size in (16, 32, 80))},
        )

    def test_crlf_is_supported_but_local_or_changed_manifest_is_not_offered(self):
        xml = word_addin_ui.load_word_manifest()
        with patch.object(word_addin_ui, "_MANIFEST") as file:
            file.read_bytes.return_value = xml.replace(b"\n", b"\r\n")
            self.assertEqual(word_addin_ui.load_word_manifest(), xml)
            for unexpected in (b"", xml.replace(b"word-addin-sooty.vercel.app", b"localhost:4280"),
                               xml.replace(b"ReadWriteDocument", b"ReadDocument")):
                file.read_bytes.return_value = unexpected
                with self.assertRaises(ValueError):
                    word_addin_ui.load_word_manifest()

    def test_missing_file_blocks_only_the_download(self):
        with (patch.object(word_addin_ui, "_MANIFEST") as file, self.assertLogs("word_addin_ui", level="ERROR")):
            file.read_bytes.side_effect = FileNotFoundError()
            app = AppTest.from_string(
                "from word_addin_ui import show_word_setup\nshow_word_setup()", default_timeout=10,
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("設定ファイル" in m.value for m in app.error))
        self.assertFalse(app.get("download_button"))
        self.assertEqual([t.label for t in app.tabs], ["Windows", "Mac", "Web版"])
