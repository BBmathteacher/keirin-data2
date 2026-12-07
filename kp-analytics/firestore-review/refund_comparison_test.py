"""Independent policy comparison, versus the approved JavaScript exclusion policy."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from refund_comparison import compare


def item(key, status, stake=100, payout=None):
    return dict(ticket_id=key, status=status, stake_yen=stake, published_yen_per_100=payout)


class RefundComparison(unittest.TestCase):
    def test_both_policies_and_unchanged_decisions(self):
        r = compare([item("a", "hit", 200, 300), item("b", "miss"),
                     item("c", "refund", 100, 100), item("d", "refund_scope_unknown")])
        self.assertEqual(r["hit_rate"]["exact_percent"], "50")
        self.assertEqual(r["refund_excluded_rate"]["exact_percent"], "200")
        self.assertEqual(r["refund_included_rate"]["exact_percent"], "175")
        self.assertEqual(r["counts"]["refund_scope_unknown"], 1)

    def test_missing_refund_amount_does_not_prevent_net_calculation(self):
        r = compare([item("a", "hit", 100, 300), item("b", "refund")])
        self.assertEqual(r["refund_excluded_rate"]["display_percent"], "300.00")
        self.assertIsNone(r["refund_included_rate"])
        self.assertTrue(r["missing_refund_amount"])

    def test_zero_missing_and_denominator(self):
        r = compare([item("a", "miss", 100, 0)])
        self.assertEqual(r["refund_included_rate"]["exact_percent"], "0")
        self.assertEqual(r["refund_excluded_rate"]["exact_percent"], "0")
        self.assertIsNone(compare([item("a", "refund", 100, 0)])["refund_excluded_rate"])
        self.assertIsNone(compare([item("a", "hit", None, 200)])["refund_included_rate"])
        self.assertTrue(compare([item("a", "hit", 100)])["missing_settled_amount"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            compare([item("a", "miss"), item("a", "refund")])

    @unittest.skipUnless(shutil.which("node"), "Node required for application cross-check")
    def test_javascript_refund_exclusion_matches_weighted_oracle(self):
        module = (Path(__file__).resolve().parent.parent / "statistics.mjs").as_uri()
        script = f'''
            import {{ summarize }} from {json.dumps(module)};
            const day="2026-11-25";
            const base={{ race_date: day, result_state: "final", rank: "A", model_id:"test",
                          model_version:"1", score:50 }};
            const inputs=[["hit","ワイド",300],["miss","2車複",0],["refund","2車複",100]]
              .map(([outcome,ticket_type,payout],i) => ({{...base,outcome,ticket_type,payout,race_key:String(i)}}));
            const r=summarize(inputs,[day],"week",{{}},{{status:"approved",id:"isolated",version:"test",effective_from:day,unit_yen:100,
                          stakes:{{"ワイド":200,"2車複":100}}}}).overall;
            process.stdout.write(JSON.stringify([r.returnRate,r.hitRate]));
        '''
        expected = compare([item("a", "hit", 200, 300), item("b", "miss"), item("c", "refund", 100, 100)])
        rates = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", script]))
        self.assertEqual(rates, [float(expected["refund_excluded_rate"]["display_percent"]),
                                 float(expected["hit_rate"]["display_percent"])])


if __name__ == "__main__":
    unittest.main()
