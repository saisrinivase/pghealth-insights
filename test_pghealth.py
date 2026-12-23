import json
import re
import unittest
from pghealth import RULES, demo, parse_output, query, render, capability, result, ident

class HealthTests(unittest.TestCase):
    def test_unique_ids(self):
        self.assertEqual(len({r.id for r in RULES}),len(RULES))
        self.assertGreaterEqual(len(RULES),40)
    def test_queries_read_only_shape(self):
        meta={"stat_schema":"weird\"schema"}
        for r in RULES:
            sql=query(r,meta,20)
            self.assertTrue(sql.startswith("WITH candidates AS MATERIALIZED (SELECT"),r.id)
            self.assertNotRegex(r.sql,r"(?im)^\s*(?:insert|update|delete|alter|drop|create|truncate|vacuum|analyze|reindex|grant|revoke)\s")
            self.assertNotIn("{",sql,r.id)
            self.assertEqual(sql.count(";"),1)
    def test_demo(self):
        report=demo()
        self.assertEqual(report["mode"],"DEMO")
        self.assertEqual(len(report["results"]),len(RULES))
        self.assertTrue(any(r["status"]=="SKIPPED" for r in report["results"]))
        page=render(report)
        self.assertIn("Illustrative data only",page)
        for r in RULES: self.assertIn(r.id,page)
    def test_html_escape(self):
        report=demo()
        report["results"][0]["rows"]=[{"schema":"<script>alert(1)</script>"}]
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",render(report))
        self.assertNotIn("<script>alert(1)</script>",render(report))
    def test_parser_pass_high_error(self):
        rule=RULES[0]
        p={rule.id:rule}
        def parse(body,state="false 00000"):
            return parse_output(f"PGH_BEGIN {rule.id}\n{body}\nPGH_END {rule.id} {state}\n",p)[rule.id]
        self.assertEqual(parse('{"count":0,"rows":[]}')["status"],"PASS")
        self.assertEqual(parse('{"count":1,"rows":[{"pct":90}]}')["status"],"HIGH")
        self.assertEqual(parse("", "true 57014")["status"],"ERROR")
        self.assertEqual(parse("bad json")["status"],"ERROR")
    def test_capabilities(self):
        r=next(r for r in RULES if r.id=="QRY-04")
        self.assertTrue(capability(r,{"stats_visibility":False}))
        self.assertTrue(capability(r,{"stats_visibility":True,"stat_schema":None}))
        self.assertTrue(capability(r,{"stats_visibility":True,"stat_schema":"public","planning":False}))
        self.assertEqual(capability(r,{"stats_visibility":True,"stat_schema":"public","planning":True}),"")
    def test_evidence_count(self):
        r=RULES[0]
        out=parse_output(f'PGH_BEGIN {r.id}\n{{"count":100,"rows":[{{"pct":99}}]}}\nPGH_END {r.id} false 00000\n',{r.id:r})
        self.assertEqual(out[r.id]["count"],100)
        self.assertEqual(len(out[r.id]["rows"]),1)
if __name__=="__main__": unittest.main()
