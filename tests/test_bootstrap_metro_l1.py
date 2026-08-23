from __future__ import annotations

import unittest

from scripts.bootstrap_metro_l1 import parse_line_block


class MetroBootstrapParserTests(unittest.TestCase):
    def test_accepts_current_json_style_keys(self) -> None:
        line = parse_line_block(
            '{"name":"1号线","color":"#fff","st":'
            '[[121.1,31.1,1,"甲站"],[121.2,31.2,0,"乙站"]]}'
        )
        self.assertEqual(line["name"], "1号线")
        self.assertEqual([item["name"] for item in line["stations"]], ["甲站", "乙站"])

    def test_accepts_legacy_javascript_style_keys(self) -> None:
        line = parse_line_block(
            '{name:"2号线",color:"#000",st:'
            '[[121.1,31.1,1,"甲站"],[121.2,31.2,0,"乙站"]]}'
        )
        self.assertEqual(line["name"], "2号线")


if __name__ == "__main__":
    unittest.main()
