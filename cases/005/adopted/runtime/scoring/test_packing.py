import unittest

from scoring.packing import expand_payload, pack_payload


class TextPackingTests(unittest.TestCase):
    def test_full_strings_and_lines_round_trip_exactly(self):
        line = "必须保留完整证据原文、标点、空白和行尾，不能改写或概括。" * 20 + "\r\n"
        text = "版本一\n" + line + "尾部\n"
        value = {
            "criteria": [{"id": "Q01", "anchor": text}],
            "record": [
                {"event_id": "E00001", "text": text},
                {"event_id": "E00002", "text": text},
                {"event_id": "E00003", "text": "版本二\n" + line + "不同尾部"},
            ],
            "artifacts": [{"path": "a.md", "text": text}],
        }
        result = pack_payload(value)
        self.assertEqual(expand_payload(result), value)
        self.assertEqual(result["criteria"], value["criteria"])
        self.assertEqual([x["event_id"] for x in result["record"]],
                         [x["event_id"] for x in value["record"]])
        self.assertIn("text_library", result)

    def test_small_unique_payload_is_kept_plain(self):
        value = {"criteria": [], "record": [{"event_id": "E001", "text": "短句"}]}
        self.assertEqual(pack_payload(value), value)

    def test_library_cycles_are_rejected(self):
        value = {"text_encoding": {"format": "exact_text_refs_v1"},
                 "text_library": {"T1": {"$text_ref": "T1"}},
                 "record": [{"$text_ref": "T1"}]}
        with self.assertRaises(ValueError):
            expand_payload(value)


if __name__ == "__main__":
    unittest.main()
